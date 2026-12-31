# Strategy Lab: shared contract

A web app on http://127.0.0.1:8010. Python 3.14 (`.venv/Scripts/python.exe`), FastAPI, plain HTML/JS with no build step.
Settings are in `lab/config.py`. The strategy loader and registry are in `lab/strategy.py`. Read both first.
Paper trading only. There is no broker code and there are no real orders.
All rates are fractions (0.12 = 12%). Dates are "YYYY-MM-DD". JSON never contains NaN or Infinity: use null.

## Timing rule (most important)
A strategy returns TARGET WEIGHTS decided with data up to and including close t.
Only the engine lags: it trades at the OPEN of bar t+1. Strategies never shift their output and never look ahead.

## Prices: `lab/data.py`
- `get_prices(symbols, start=None, end=None, refresh=False) -> dict[str, DataFrame]`
  tz-naive ascending DatetimeIndex named `date`; float columns `open high low close volume`; split and dividend adjusted.
  All frames share the same index (intersection of dates). Upper-cases symbols. Raises `DataError` (a ValueError) with a plain message for a bad symbol or no data.
  Reads `data/prices/<SYM>.csv`; downloads with yfinance when missing or stale; if a refresh fails, uses the cached file.
- `validate_symbol(symbol) -> dict` `{"symbol","ok","first","last","message"}`
- `data_status() -> dict` `{"symbols":[{"symbol","first","last","rows"}],"last_date","source":"Yahoo Finance"}`
- `refresh_all() -> dict` same shape as data_status plus `"errors": []`
- Drops today's bar while the US market has not closed.

## Strategy file (preset or user)
```python
import pandas as pd
from lab.indicators import sma, closes, hold_between
META = {"id": "golden_cross", "name": "Golden Cross", "category": "Trend",
  "description": "One plain sentence.", "rules": ["Buy when ...", "Sell when ..."],
  "symbols": ["SPY"], "symbols_editable": True,   # True when generate works with any list(prices)
  "params": {"fast": {"default": 50, "min": 5, "max": 150, "step": 1, "label": "Fast average (days)"}}}
def generate(prices, params) -> pd.DataFrame:
    # index = shared price index, columns = symbols, values 0..1, row sum <= 1 (rest is cash)
    # a row of all NaN means "keep what you hold, do not trade"
```
Long only. Warm-up rows are 0, not NaN.

## Indicators: `lab/indicators.py`
Series in, Series out, backward-looking only: `sma(s,n) ema(s,n) rsi(s,n=14) atr(df,n=14) roc(s,n) highest(s,n) lowest(s,n) zscore(s,n) volatility(s,n)` (annualised),
`macd(s,fast=12,slow=26,signal=9) -> (line, signal, hist)`, `bollinger(s,n=20,k=2) -> (mid, upper, lower)`, `stochastic(df,n=14) -> k`, `adx(df,n=14)`,
`crosses_above(a,b) crosses_below(a,b)` (b may be a number) -> bool Series,
`closes(prices) -> DataFrame` of closes by symbol,
`hold_between(entry, exit, close, stop_loss=None, take_profit=None, trailing_stop=None, max_days=None) -> Series` of 0.0/1.0: 1 from the bar where `entry` is True until the bar where `exit` is True or a risk rule triggers at the close. Risk values are fractions. Exit wins if both are True on one bar. After a stop, needs a new entry signal.
`INDICATORS: dict[str, dict]` = catalog for the UI: `{"rsi": {"name","description","params"}}`.

## Engine: `lab/engine.py`
- `run_backtest(prices, weights, *, start=None, end=None, cost_bps=None, initial_cash=None, benchmark_prices=None) -> dict` (BacktestResult without the strategy fields)
  Trades at next open when the target row changed, or a holding drifted more than REBALANCE_BAND from a non-NaN target. Costs on traded value. Cash earns 0. Benchmark = buy and hold with the same first fill and cost.
- `compute_metrics(equity: Series, trades: list, weights=None, **extra) -> dict`
- `backtest_strategy(strategy, params=None, symbols=None, start=None, end=None, cost_bps=None, initial_cash=None, prices=None) -> dict`
  loads prices (full history, so indicators warm up before `start`), computes weights, runs the engine, returns the full BacktestResult. EVERYONE uses this to backtest a Strategy.
- `lookahead_check(strategy, prices, params=None, cuts=5) -> dict` `{"ok": bool, "detail": str}`: weights on truncated data must equal weights on full data.

BacktestResult:
```json
{"strategy_id":"golden_cross","name":"Golden Cross","params":{},"symbols":["SPY"],"benchmark":"SPY","start":"","end":"",
 "settings":{"cost_bps":5,"initial_cash":10000},
 "metrics":{"total_return":0,"cagr":0,"volatility":0,"sharpe":0,"sortino":0,"max_drawdown":-0.2,"calmar":0,"win_rate":0,"profit_factor":0,"num_trades":0,"avg_trade_return":0,"avg_days_held":0,"exposure":0,"turnover":0,"total_costs":0,"final_equity":0},
 "benchmark_metrics":{"same keys, null where meaningless":0},
 "series":{"dates":[],"equity":[],"benchmark":[],"drawdown":[],"benchmark_drawdown":[]},
 "yearly_returns":[{"year":2020,"strategy":0.1,"benchmark":0.1}],
 "monthly_returns":{"2020":[0.01,null,"12 values"]},
 "trades":[{"symbol":"SPY","entry_date":"","entry_price":0,"exit_date":null,"exit_price":0,"return":0,"pnl":0,"days":0,"open":true}],
 "current_weights":{"SPY":1.0},"warnings":["plain sentences"]}
```

## Real-life check: `lab/reality.py`
- `check_strategy(strategy, params=None, symbols=None) -> dict`
```json
{"strategy_id":"","name":"","verdict":"passed|mixed|failed|not_enough_data","headline":"one plain sentence","passed":4,"total":6,
 "checks":[{"id":"holdout","name":"Works on later data","status":"pass|warn|fail","summary":"plain sentence with numbers","why":"why this matters"}],
 "split":{"date":"","before":{"metrics":0},"after":{"metrics":0},"benchmark_after":{"metrics":0}},
 "series":{"same as BacktestResult.series":[]},"disclaimer":""}
```
- `lab/paper.py`: `start_paper(strategy, params=None, symbols=None, cash=None) -> dict`, `list_paper() -> list`, `get_paper(id) -> dict`, `stop_paper(id) -> dict`. Stores only the start date and settings, then recomputes on new daily bars each time it is read, so it needs no scheduler.
```json
{"id":"","strategy_id":"","name":"","params":{},"symbols":[],"started":"","status":"active|stopped","cash":10000,"equity":10000,"return":0,"benchmark_return":0,"days":0,
 "series":{"dates":[],"equity":[],"benchmark":[]},"positions":[{"symbol":"SPY","weight":1,"value":0}],"next_action":"plain sentence: what the strategy would do at the next open","trades":[],"note":""}
```

## Chat: `lab/chat/` and `lab/safety.py`
- `from lab.chat import start_chat, send_message, save_chat_strategy, get_chat, list_chats, chat_mode`
- `start_chat() -> ChatState`, `send_message(chat_id, text) -> ChatState`, `get_chat(chat_id)`, `list_chats() -> [{"chat_id","title","stage","updated"}]`, `save_chat_strategy(chat_id, name=None) -> {"strategy_id","chat":ChatState}`, `chat_mode() -> "guided"|"claude"`
- `lab.safety.check_code(source) -> list[str]` problems, empty when fine. AST allowlist: imports only from pandas, numpy, math, lab.indicators; no dunder access, no open/exec/eval/getattr/__import__ and similar, no file or network functions such as pd.read_*, to_csv, np.load.
- `lab.safety.run_isolated(source, timeout=60) -> dict` `{"ok","error","result": BacktestResult|null,"lookahead":{"ok","detail"}}` runs the draft in a subprocess with a timeout.
```json
{"chat_id":"","mode":"guided","title":"","stage":"asking|ready|saved|error",
 "messages":[{"role":"assistant|user","text":"","options":["quick reply buttons"],"multi":false}],
 "spec":{},"draft":null,"saved_strategy_id":null}
draft = {"name":"","code":"","meta":{},"result":"BacktestResult or null","lookahead":{"ok":true,"detail":""},"problems":[]}
```

## HTTP API (`server.py`, owned by the manager)
Errors: status 4xx/5xx with `{"detail":"plain sentence"}`.
- GET `/api/health` -> `{"ok":true,"chat_mode":"guided","data":data_status,"config":{"cost_bps","initial_cash","benchmark","history_start"}}`
- GET `/api/strategies` -> list of `Strategy.public()` + `"summary": metrics|null, "benchmark_summary": metrics|null, "period": {"start","end"}|null, "spark": [~60 numbers]`
- GET `/api/strategies/{id}` -> the same + `"code"`, `"result": BacktestResult|null` (saved result with default settings)
- DELETE `/api/strategies/{id}` (user strategies only)
- POST `/api/backtest` `{"strategy_id","params"?,"symbols"?,"start"?,"end"?,"cost_bps"?,"initial_cash"?}` -> BacktestResult
- POST `/api/reality-check` `{"strategy_id","params"?,"symbols"?}` -> check result
- GET `/api/paper`; POST `/api/paper` `{"strategy_id","params"?,"symbols"?,"cash"?}`; GET `/api/paper/{id}`; POST `/api/paper/{id}/stop`
- GET `/api/chats`; POST `/api/chat` -> ChatState; GET `/api/chat/{id}`; POST `/api/chat/{id}/message` `{"text"}`; POST `/api/chat/{id}/save` `{"name"?}`
- GET `/api/indicators`; GET `/api/data/status`; POST `/api/data/refresh`
- `/` serves `web/index.html`; `/web/*` serves the static files.

## Rules for every builder
- Touch only the files you own. No git, no pip install, no subagents, no messages to the user.
- Do not start anything on port 8010.
- At each step overwrite `status/<your name>.txt` with ONE line: what you are doing now, or `DONE: ...`, or `BLOCKED: ...`.
- Wording in the app is plain English for a non-programmer. Results are described as tests passed or failed, never as advice to trade.
- Every check or script you run finishes in about a minute. Run independent checks at the same time.
