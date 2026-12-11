"""One-off backfill: rate the watchlist on past days so there is a score now instead of in 3 months.

Dates are kept after Qwen4's likely training cutoff (released 2026-12-04, cutoff unpublished) so the model can't
already know what happened next. Results go to their own log (backtest/), never mixed with the live paper record.
Waits while the live nightly run is going. One Telegram at the end with the score.

Usage: backfill.py YYYY-MM-DD [YYYY-MM-DD ...]
"""
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

BT = Path("/srv/trading/backtest")
BT.mkdir(exist_ok=True)
os.environ["TRADINGAGENTS_MEMORY_LOG_PATH"] = str(BT / "trading_memory.md")
os.environ["TRADINGAGENTS_RESULTS_DIR"] = str(BT / "logs")

import nightly  # noqa: E402  (after the env: the config reads it at import)


def nightly_running() -> bool:
    return subprocess.run(["systemctl", "is-active", "--quiet", "trading-nightly.service"]).returncode == 0


def main():
    days = sys.argv[1:]
    tickers = [t.strip().upper() for t in nightly.WATCHLIST.read_text().split() if t.strip() and not t.startswith("#")]
    mem = nightly.TradingMemoryLog(nightly.DEFAULT_CONFIG)
    done = failed = 0
    for day in days:
        for t in tickers:
            if nightly.already_done(mem, t, day):
                continue
            while nightly_running():
                time.sleep(60)
            for attempt in range(1, nightly.TRIES + 1):
                start = time.time()
                try:
                    rating = nightly.run_ticker(t, day)
                    nightly.log(f"backfill {t} {day}: {rating} ({(time.time() - start) / 60:.0f} min, try {attempt})")
                    done += 1
                    break
                except Exception as e:
                    nightly.log(f"backfill {t} {day}: try {attempt} failed: {type(e).__name__}: {e}")
                    traceback.print_exc()
                    if attempt == nightly.TRIES:
                        failed += 1
                    else:
                        time.sleep(nightly.RETRY_WAIT_S)
    msg = (f"Trading bot BACKTEST done ({days[0]} to {days[-1]}, {done} calls, {failed} failed). "
           + nightly.scoreboard(nightly.TradingMemoryLog(nightly.DEFAULT_CONFIG))
           + " Calls still settling fill in over the next week.")
    nightly.log("telegram: " + msg)
    nightly.tg_send(msg)


if __name__ == "__main__":
    main()
