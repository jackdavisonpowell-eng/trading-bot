"""Paper portfolio for the TradingAgents bot (Jack 2026-12-11: "a small graph of the portfolio").

The bot only rates stocks; this turns its ratings into a pretend $10,000 portfolio so there is something to graph.
  - The money is split evenly across watchlist.txt, one slot per stock.
  - Each stock's latest rating sets how much of its slot is in the stock; the rest of the slot is cash:
      Buy 100%, Overweight 75%, Hold 50%, Underweight 25%, Sell 0%.
  - A new call is traded at the next market open after its date (the bot rates a day after that day's close).
  - Next to it: the same $10,000 put in SPY on the first trading day, and held.
  - And the fair test ("hold"): each slot fully in its stock from the bot's first call on it, never traded.
    Bot above hold = the ratings' timing helped; hold above SPY = it's just the stock picks.
Nothing here places a trade. Prices from Yahoo (yfinance), daily.

Usage: portfolio.py              (writes /srv/trading/portfolio.json; the farm dash reads it for the rack screen)
       portfolio.py --backtest   (the backfilled calls in backtest/ -> backtest/portfolio.json)
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path

import yfinance as yf

import sys

HOME = Path("/srv/trading")
SRC = HOME / "backtest" if "--backtest" in sys.argv else HOME
START_CASH = 10_000.0
INVESTED = {"buy": 1.0, "overweight": 0.75, "hold": 0.5, "underweight": 0.25, "sell": 0.0}
CALL = re.compile(r"^\[(\d{4}-\d\d-\d\d) \| ([^|\]]+) \| ([^|\]]+) \| [^\]]+\]", re.M)


def calls() -> dict[str, list[tuple[str, str]]]:
    """ticker -> [(date, rating)] oldest first, from the bot's memory log."""
    out: dict[str, list[tuple[str, str]]] = {}
    for f in sorted((SRC / "memory" if SRC == HOME else SRC).glob("*.md")):
        for m in CALL.finditer(f.read_text()):
            out.setdefault(m[2].strip(), []).append((m[1], m[3].strip().lower()))
    for v in out.values():
        v.sort()
    return out


def main() -> None:
    watch = [w.strip() for w in (HOME / "watchlist.txt").read_text().split() if w.strip()]
    allc = calls()
    firsts = [c[0][0] for t, c in allc.items() if t in watch and c]
    if not firsts:
        print("no calls yet")
        return
    first = date.fromisoformat(min(firsts))
    px = yf.download(watch + ["SPY"], start=(first - timedelta(days=10)).isoformat(), auto_adjust=True,
                     progress=False, group_by="ticker")
    px = px.dropna(how="all").ffill()            # a stock with no print yet today keeps its last known price
    for t in watch + ["SPY"]:
        px[(t, "Open")] = px[(t, "Open")].fillna(px[(t, "Close")])
    px = px.dropna()                             # a day some stock has never had a price is left out
    px = px[[d.date() > first for d in px.index]]   # the earlier days were only there to carry prices forward
    days = [d.date() for d in px.index]
    if not days:
        print("no trading day after the first call yet")
        return
    slot = START_CASH / len(watch)
    shares = {t: 0.0 for t in watch}
    cash = START_CASH
    spy_shares = START_CASH / float(px["SPY"]["Open"].iloc[0])
    rows, held = [], {t: "none" for t in watch}
    hold_shares, hold_cash = {t: 0.0 for t in watch}, START_CASH
    for i, d in enumerate(days):
        # trade at today's open on every call dated before today that isn't in effect yet
        for t in watch:
            todays = [r for cd, r in allc.get(t, []) if date.fromisoformat(cd) < d]
            want = todays[-1] if todays else "none"
            if want != held[t]:
                o = float(px[t]["Open"].iloc[i])
                value_now = shares[t] * o
                target = slot * INVESTED.get(want, 0.0) if want != "none" else 0.0
                # a slot's own money: what it holds plus its share of cash it never invested
                cash += value_now - target
                shares[t] = target / o
                if held[t] == "none":
                    hold_shares[t] = slot / o
                    hold_cash -= slot
                held[t] = want
        close = {t: float(px[t]["Close"].iloc[i]) for t in watch}
        value = cash + sum(shares[t] * close[t] for t in watch)
        hold = hold_cash + sum(hold_shares[t] * close[t] for t in watch)
        rows.append({"date": d.isoformat(), "value": round(value, 2), "hold": round(hold, 2),
                     "spy": round(spy_shares * float(px["SPY"]["Close"].iloc[i]), 2)})
    last = {t: float(px[t]["Close"].iloc[-1]) for t in watch}
    out = {"start_cash": START_CASH, "first_call": first.isoformat(), "rows": rows,
           "positions": [{"ticker": t, "rating": held[t], "value": round(shares[t] * last[t], 2)} for t in watch],
           "cash": round(cash, 2), "rules": "Buy 100%, Overweight 75%, Hold 50%, Underweight 25%, Sell 0% of an "
                                             "even slot per stock; traded at the next open"}
    tmp = SRC / "portfolio.json.tmp"
    tmp.write_text(json.dumps(out, indent=1, allow_nan=False))
    tmp.replace(SRC / "portfolio.json")
    r = rows[-1]
    print(f"{r['date']}: bot ${r['value']:,.2f} vs hold ${r['hold']:,.2f} vs SPY ${r['spy']:,.2f} "
          f"({len(rows)} trading days)")


if __name__ == "__main__":
    main()
