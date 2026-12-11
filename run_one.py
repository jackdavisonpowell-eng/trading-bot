import sys, time
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph.trading_graph import TradingAgentsGraph
ticker, date = sys.argv[1], sys.argv[2]
t = time.time()
ta = TradingAgentsGraph(debug=False, config=DEFAULT_CONFIG.copy())
_, decision = ta.propagate(ticker, date)
print("DECISION", ticker, date, decision)
print("SECONDS", round(time.time() - t))
