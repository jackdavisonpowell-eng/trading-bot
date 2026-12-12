# trading-bot

A nightly paper-trading test of [TradingAgents](https://github.com/TauricResearch/TradingAgents) on a local model.
Paper only: nothing here places a trade.

## Why the naive version lies

1. **It only said "Underweight."** TradingAgents asks for structured output as an *optional* tool on
   OpenAI-compatible backends. The local model answered in prose, every manager step fell back to free text, and
   every call came out the same. Fix: force `json_schema` structured output (the server enforces it).
2. **Beating SPY proves nothing by itself.** Ten big stocks can beat SPY with no skill at all. So there are three lines:
   the bot's portfolio, SPY held, and **hold**: each stock bought at the bot's first call and never traded.
   Bot above hold = the timing of its ratings helped. Hold above SPY = it's just the stock picks.
3. **A backtest on old dates is cheating** if the model already knows what happened. The backfill only uses dates
   after the model's release, and its results live apart from the live record.

## Pieces

- `nightly.py`: rates every ticker in `watchlist.txt`, scores settled calls (5-day alpha vs SPY, signed by the call), one Telegram line.
- `portfolio.py`: turns ratings into a pretend $10,000 portfolio (Buy 100% of a slot ... Sell 0%), plus SPY and hold. `--backtest` scores the backfill.
- `backfill.py`: rates past days so there is a score now instead of in three months.
- `run_one.py`: one ticker, one date.

## Setup

Copy `env.example` to `env` and fill it in (model endpoint, optional FRED key for macro data). `systemd/` has the timers.
