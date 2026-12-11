"""Nightly TradingAgents run on CT 110: every ticker in watchlist.txt, through the AUTOGOD pool on pascal,
then one Telegram message (AutogodATL2bot) with tonight's calls and the running score against SPY.

Paper only. Nothing here places a trade.

Score: a settled call is worth its 5-day alpha vs SPY, signed by the call (Buy/Overweight +alpha,
Sell/Underweight -alpha, Hold 0). The sum is how far the bot is ahead of just holding SPY.

Usage: nightly.py [YYYY-MM-DD]   (default: the last weekday before today, New York time)
"""
import json
import sys
import time
import traceback
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph.trading_graph import TradingAgentsGraph
from tradingagents.llm_clients import openai_client
from tradingagents.memory.log import TradingMemoryLog

HOME = Path("/srv/trading")
WATCHLIST = HOME / "watchlist.txt"
TG_ENV = Path("/etc/autogod/telegram.env")  # AutogodATL2bot; read by reference, never copied or logged
TRIES = 4
RETRY_WAIT_S = 180  # farm-whisper takes pascal's Qwen down 3-5 min at a time
SIGN = {"buy": 1, "overweight": 1, "hold": 0, "underweight": -1, "sell": -1}

HEADERS = {"X-Autogod-Class": "agent", "X-Autogod-Priority": "low"}
POOL_STATUS = "http://127.0.0.1:11540/pool/status"
FARM_WAIT_MAX_S = 1800
_orig_init = openai_client.LocalCompatibleChatOpenAI.__init__


def farm_holds_pascal() -> list[str]:
    """pascal cards the farm is draining/holding. The pool lets a seated chat keep going through a drain, so without
    this the bot keeps pascal busy and farm-whisper waits the pool's full 5 min drain cap every job."""
    with urllib.request.urlopen(POOL_STATUS, timeout=10) as r:
        cards = json.load(r)["cards"]
    return [c["name"] for c in cards if c["box"] == "pascal"
            and (c["draining"] or c["drained"] or c["lease"] or c["handoff"])]


def _yield_to_farm(request):
    waited = 0
    while busy := farm_holds_pascal():
        if waited == 0:
            log(f"farm holds {','.join(busy)}: waiting")
        if waited >= FARM_WAIT_MAX_S:
            raise RuntimeError(f"pascal held for the farm over {FARM_WAIT_MAX_S // 60} min")
        time.sleep(15)
        waited += 15
    if waited:
        log(f"farm let go after {waited} s, going on")


def _init_with_pool_headers(self, **kw):
    # the pool reads class/priority/session from headers; low priority = any human turn cuts ahead
    kw["default_headers"] = {**(kw.get("default_headers") or {}), **HEADERS}
    kw["http_client"] = httpx.Client(event_hooks={"request": [_yield_to_farm]}, timeout=httpx.Timeout(900, connect=10))
    _orig_init(self, **kw)


openai_client.LocalCompatibleChatOpenAI.__init__ = _init_with_pool_headers
_orig_wso = openai_client.LocalCompatibleChatOpenAI.with_structured_output


def _wso_json_schema(self, schema, *, method=None, **kw):
    # the default binds the schema as an optional tool; Qwen answers in prose instead and every structured step
    # fell back to free text. json_schema makes llama.cpp enforce the shape (tested 2026-12-11: all 3 schemas parse)
    return _orig_wso(self, schema, method=method or "json_schema", **kw)


openai_client.LocalCompatibleChatOpenAI.with_structured_output = _wso_json_schema


def log(msg):
    print(f"{datetime.now():%Y-%m-%d %I:%M:%S %p} {msg}", flush=True)


def last_weekday() -> str:
    d = datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def already_done(mem: TradingMemoryLog, ticker: str, day: str) -> bool:
    return any(e["ticker"] == ticker and e["date"] == day for e in mem.load_entries())


def run_ticker(ticker: str, day: str) -> str:
    HEADERS["X-Autogod-Session"] = f"trading-{ticker}-{day}"
    config = DEFAULT_CONFIG.copy()
    config["checkpoint_enabled"] = True  # a retry resumes from the last finished step
    ta = TradingAgentsGraph(debug=False, config=config)
    _, decision = ta.propagate(ticker, day)
    return str(decision).strip()


def pct(s: str | None) -> float | None:
    try:
        return float(s.rstrip("%")) if s else None
    except ValueError:
        return None


def scoreboard(mem: TradingMemoryLog) -> str:
    settled = [e for e in mem.load_entries() if not e["pending"] and e["ticker"] != "SPY"]  # SPY vs SPY is noise
    if not settled:
        return "Score: nothing settled yet (calls settle after 5 trading days)."
    total, right, counted = 0.0, 0, 0
    for e in settled:
        a = pct(e["alpha"])
        s = SIGN.get(e["rating"].strip("* ").lower())
        if a is None or s is None or s == 0:
            continue
        counted += 1
        total += s * a
        right += (s * a) > 0
    return (f"Score: {total:+.1f}% vs SPY over {counted} settled buy/sell calls, "
            f"{right}/{counted} right ({len(settled) - counted} holds or unscored).")


def tg_send(text: str) -> bool:
    env = dict(l.split("=", 1) for l in TG_ENV.read_text().splitlines() if "=" in l and not l.startswith("#"))
    token, chat = env["AUTOGOD_TG_TOKEN"].strip(), env["AUTOGOD_TG_CHAT"].strip()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                 json.dumps({"chat_id": chat, "text": text[:4000]}).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return bool(json.load(r).get("ok"))


def main():
    day = sys.argv[1] if len(sys.argv) > 1 else last_weekday()
    date.fromisoformat(day)
    tickers = [t.strip().upper() for t in WATCHLIST.read_text().split() if t.strip() and not t.startswith("#")]
    mem = TradingMemoryLog(DEFAULT_CONFIG)
    calls, failed = [], []
    for t in tickers:
        if already_done(mem, t, day):
            log(f"{t} {day}: already in the log, skipped")
            continue
        for attempt in range(1, TRIES + 1):
            start = time.time()
            try:
                rating = run_ticker(t, day)
                mins = (time.time() - start) / 60
                log(f"{t} {day}: {rating} ({mins:.0f} min, try {attempt})")
                calls.append(f"{t}: {rating}")
                break
            except Exception as e:
                log(f"{t} {day}: try {attempt} failed: {type(e).__name__}: {e}")
                traceback.print_exc()
                if attempt == TRIES:
                    failed.append(f"{t} ({type(e).__name__})")
                else:
                    time.sleep(RETRY_WAIT_S)
    lines = [f"Trading bot, {day} (paper)"]
    lines += calls or ["No new calls."]
    if failed:
        lines.append("FAILED: " + ", ".join(failed) + " (see /srv/trading/nightly.log on CT 110)")
    lines.append(scoreboard(TradingMemoryLog(DEFAULT_CONFIG)))
    msg = "\n".join(lines)
    log("telegram: " + msg.replace("\n", " / "))
    if not tg_send(msg):
        raise SystemExit("Telegram did not answer ok")
    if failed:
        raise SystemExit(f"{len(failed)} ticker(s) failed")


if __name__ == "__main__":
    main()
