# Strategy Lab: shared contract

A web app on http://127.0.0.1:8010, on this PC only. Python 3.14 (`.venv/Scripts/python.exe`), FastAPI, plain HTML/JS with no build step.
Settings are in `lab/config.py`. The strategy loader and registry are in `lab/strategy.py`. READ BOTH FIRST.
Fake money only. There is no broker code and there are no real orders.

What the user asked for: S&P 500, Nasdaq 100, gold and the 10 largest US companies; scalping and swing trading (bars from minutes to a day);
buy AND short; a $1,000 account; one trade loses at most 1% of the account, all open trades together at most 5%; automatic stop-losses and profit targets;
0.1% fee on each buy and each sell; 3 popular starter strategies; a chat that asks questions, builds a strategy, tests it and saves it;
code AND plain English shown; Pine Script export; alerts on signals; all measures shown side by side with a plain explanation of each.

Conventions: rates are fractions (0.12 = 12%). Times are "YYYY-MM-DD" for daily bars and "YYYY-MM-DDTHH:MM" (New York time) for intraday bars. JSON never contains NaN or Infinity: use null.

## Timing rule (most important)
A strategy decides at the CLOSE of bar t using data up to and including t. Only the engine lags: it trades at the OPEN of bar t+1.
Strategies never shift their output and never look ahead.

## Prices: `lab/data.py`
- `get_prices(symbols, interval="1d", start=None, end=None, refresh=False) -> dict[str, DataFrame]`
  tz-naive ascending DatetimeIndex named `date` (intraday = bar START in New York time, regular hours only); float columns `open high low close volume`; split and dividend adjusted.
  All frames share one index (intersection). Upper-cases symbols, accepts BRK.B as BRK-B. Raises `DataError` (a ValueError) with a plain message for a bad symbol or no data.
  Cache: `data/prices/<SYM>_<interval>.csv`. Downloads with yfinance when missing or stale (use `config.INTERVALS[interval]["period"]`; daily uses HISTORY_START). If a refresh fails, uses the cached file.
  Intraday refreshes MERGE into the cache, so the free history grows over time.
- `validate_symbol(symbol) -> dict` `{"symbol","ok","first","last","message"}`
- `data_status() -> dict` `{"symbols":[{"symbol","interval","first","last","rows"}],"last_date","source":"Yahoo Finance (free)"}`
- `refresh_all(symbols=None, intervals=None) -> dict` same shape plus `"errors": []`
- Drops the bar that is still forming.

## Strategy file (preset or user) plus optional `<id>.pine` beside it
```python
import pandas as pd
from lab.indicators import ema, atr, hold_between, signal_frame
META = {"id": "ema_cross", "name": "EMA Crossover", "category": "Trend", "style": "Swing",   # style: "Scalping" or "Swing"
  "description": "One plain sentence.", "rules": ["Buy when ...", "Short when ...", "Get out when ..."],
  "symbols": ["SPY"], "symbols_editable": True, "interval": "1d", "intervals": ["60m", "1d"],  # interval = default, intervals = allowed
  "direction": "both",          # "both", "long" or "short"
  "flat_at_close": False,       # True = the engine closes everything on the last bar of each day
  "params": {"fast": {"default": 9, "min": 3, "max": 50, "step": 1, "label": "Fast average (bars)"}}}
def generate(prices, params) -> dict[str, pd.DataFrame]:
    out = {}
    for sym, df in prices.items():
        ...
        out[sym] = signal_frame(signal, stop_pct=2 * atr(df, 14) / df.close, target_pct=None)
    return out
```
Each frame has the price index and columns `signal` (1 long, -1 short, 0 flat = the position wanted), `stop_pct` (distance from entry to stop, fraction > 0), `target_pct` (distance to profit target, NaN = none). Warm-up rows have signal 0.
The strategy does not size positions: the engine does.

## Indicators: `lab/indicators.py`
Series in, Series out, backward-looking only: `sma(s,n) ema(s,n) rsi(s,n=14) atr(df,n=14) roc(s,n) highest(s,n) lowest(s,n) zscore(s,n) volatility(s,n)`,
`macd(s,fast=12,slow=26,signal=9) -> (line, signal, hist)`, `bollinger(s,n=20,k=2) -> (mid, upper, lower)`, `stochastic(df,n=14) -> k`, `adx(df,n=14)`,
`vwap(df)` (resets each day), `opening_range(df, minutes=30) -> (high, low)` (NaN until the range is complete each day), `bar_of_day(df) -> Series int from 0`,
`crosses_above(a,b) crosses_below(a,b)` (b may be a number) -> bool Series,
`signal_frame(signal, stop_pct=None, target_pct=None) -> DataFrame` (scalars or Series),
`hold_between(long_entry=None, long_exit=None, short_entry=None, short_exit=None, max_bars=None) -> Series` of 1/0/-1: takes a position on an entry bar and keeps it until its exit bar, an opposite entry, or max_bars. Exit wins if both are True on one bar.
`INDICATORS: dict[str, dict]` = catalog for the UI: `{"rsi": {"name","description","params"}}`.

## Engine: `lab/engine.py`
- `run_backtest(prices, signals, *, interval="1d", start=None, end=None, flat_at_close=False, settings=None) -> dict` (BacktestResult without the strategy fields)
  `settings` overrides: `cost_bps, initial_cash, risk_per_trade, max_open_risk, max_exposure, allow_short`.
  - Entry: when `signal` changes to 1 or -1, fill at the next open. Exit or reversal: when it changes, at the next open.
  - Size: shares (fractional) = account * risk_per_trade / (entry * (stop_pct + 2 * fee)), so a stop-out including fees loses 1%. Then scale down so open risk <= max_open_risk and total position value <= max_exposure * account. Skip a trade that has no room left and count it.
  - Stops and targets are checked inside each bar, including the entry bar. If a bar opens past the stop, fill at that open (a gap can lose more than 1%: report it). If one bar touches both stop and target, assume the stop. After a stop or target exit, wait for the signal to change before entering again.
  - Fees on every fill. Cash earns 0. Shorts are fully cash-backed; borrowing cost is ignored and stated in warnings.
  - Benchmark = buying and holding the same symbols equally over the same period with the same fee.
- `compute_metrics(equity: Series, trades: list, **extra) -> dict` from DAILY closing equity for every bar size. `cagr` is null under 180 days and `sharpe`/`sortino` null under 20 trading days.
- `backtest_strategy(strategy, params=None, symbols=None, interval=None, start=None, end=None, settings=None, prices=None) -> dict`
  loads full price history (so indicators warm up before `start`), makes signals, runs the engine, returns the full BacktestResult. Default start: TEST_YEARS back for daily, all available for intraday. EVERYONE uses this to backtest a Strategy.
- `lookahead_check(strategy, prices, params=None, cuts=5) -> dict` `{"ok": bool, "detail": str}`: signals on truncated data must equal signals on full data.
- `METRIC_INFO: list[dict]` `{"key","label","format":"percent|number|money|int","good":"high|low|none","explain":"one plain sentence"}` in display order.

BacktestResult:
```json
{"strategy_id":"ema_cross","name":"","params":{},"symbols":["SPY"],"interval":"1d","start":"","end":"","days":3650,"bars":2516,
 "period_text":"10.0 years of daily bars, 84 trades",
 "settings":{"cost_bps":10,"initial_cash":1000,"risk_per_trade":0.01,"max_open_risk":0.05,"max_exposure":1.0,"allow_short":true},
 "metrics":{"total_return":0,"final_equity":0,"max_drawdown":-0.2,"cagr":null,"sharpe":null,"sortino":null,"calmar":null,"volatility":0,"win_rate":0,"profit_factor":0,"num_trades":0,"avg_trade":0,"avg_win":0,"avg_loss":0,"largest_loss":0,"avg_hold_text":"3 days","exposure":0,"total_fees":0,"return_before_fees":0,"long_trades":0,"short_trades":0,"long_pnl":0,"short_pnl":0,"skipped_trades":0,"losses_over_limit":0},
 "benchmark_metrics":{"total_return":0,"final_equity":0,"max_drawdown":0,"cagr":0,"sharpe":0,"sortino":0,"calmar":0,"volatility":0},
 "series":{"dates":[],"equity":[],"benchmark":[],"drawdown":[],"benchmark_drawdown":[]},
 "yearly_returns":[{"year":2020,"strategy":0.1,"benchmark":0.1}],
 "monthly_returns":{"2020":[0.01,null,"12 values"]},
 "trades":[{"symbol":"SPY","side":"long|short","entry_time":"","entry_price":0,"exit_time":null,"exit_price":0,"shares":0,"value":0,"stop_price":0,"target_price":null,"return":0,"pnl":0,"account_pct":0,"fees":0,"bars":0,"reason":"signal|stop|target|end of day|open"}],
 "open_positions":[{"symbol":"","side":"","entry_time":"","entry_price":0,"shares":0,"stop_price":0,"target_price":null,"value":0,"pnl":0}],
 "warnings":["plain sentences, e.g. short test period, few trades, hindsight bias for companies, gap losses"]}
```
`avg_trade`, `avg_win`, `avg_loss`, `largest_loss` and trade `account_pct` are fractions of the account. `series` holds at most 2000 points (thin it evenly, keep the last point and the worst drawdown).

## Real-life check, practice trading and alerts
- `lab/reality.py`: `check_strategy(strategy, params=None, symbols=None, interval=None) -> dict`
```json
{"strategy_id":"","name":"","verdict":"passed|mixed|failed|not_enough_data","headline":"one plain sentence","passed":4,"total":6,"period_text":"",
 "checks":[{"id":"holdout","name":"Works on later data","status":"pass|warn|fail","summary":"plain sentence with numbers","why":"why this matters"}],
 "split":{"date":"","before":{"metrics":0},"after":{"metrics":0},"benchmark_after":{"metrics":0}},
 "series":{"same as BacktestResult.series":[]},"disclaimer":""}
```
- `lab/paper.py`: `start_paper(strategy, params=None, symbols=None, interval=None, cash=None) -> dict`, `list_paper() -> list`, `get_paper(id) -> dict`, `stop_paper(id) -> dict`. Stores the start time and settings in `data/paper/<id>.json`, then recomputes on new bars each time it is read, so it needs no scheduler. Only trades opened after `started` count.
```json
{"id":"","strategy_id":"","name":"","params":{},"symbols":[],"interval":"1d","started":"","status":"active|stopped","cash":1000,"equity":1000,"return":0,"benchmark_return":0,"days":0,
 "series":{"dates":[],"equity":[],"benchmark":[]},"open_positions":[],"trades":[],"next_action":"plain sentence: what the strategy wants at the next open","note":""}
```
- `lab/signals.py`: `current_signals(refresh=False) -> dict` for every active practice account:
  `{"checked":"","signals":[{"id":"stable unique id","strategy_id","name","symbol","interval","action":"BUY|SHORT|CLOSE|HOLD|NONE","time":"bar the signal formed on","price":0,"stop_price":0,"target_price":null,"suggested_shares":0,"text":"plain sentence","is_new":true}]}`. `is_new` = formed on the latest finished bar and it is BUY, SHORT or CLOSE.

## Chat: `lab/chat/` and `lab/safety.py`
- `from lab.chat import start_chat, send_message, save_chat_strategy, get_chat, list_chats, chat_mode`
- `start_chat(mode=None) -> ChatState` ("guided" forces the guided chat), `send_message(chat_id, text) -> ChatState`, `get_chat(chat_id)`, `list_chats() -> [{"chat_id","title","stage","updated"}]`, `save_chat_strategy(chat_id, name=None) -> {"strategy_id","chat":ChatState}`, `chat_mode() -> "guided"|"claude"`. Chats are stored in `data/chats/<id>.json`.
- Two swappable providers behind one interface: `guided` (default, needs no key: understands plain English with rules, asks questions one at a time, fills a structured spec, then renders Python AND Pine Script from that same spec) and `claude` (`claude_provider.py`, on when `.env` has ANTHROPIC_API_KEY, unless CHAT_PROVIDER in `.env` or LAB_CHAT in the environment says `guided`; tests set LAB_CHAT so they never make paid calls). A chat keeps the version it started with.
- `lab.safety.check_code(source) -> list[str]` problems, empty when fine. AST allowlist: imports only from pandas, numpy, math, lab.indicators; no dunder access, no open/exec/eval/getattr/__import__ and similar, no file or network functions such as pd.read_*, to_csv, np.load.
- `lab.safety.run_isolated(source, timeout=60) -> dict` `{"ok","error","result": BacktestResult|null,"lookahead":{"ok","detail"}}` runs the draft in a subprocess with a timeout. A draft that fails the look-ahead check cannot be saved.
- Saving uses `lab.strategy.save_user_strategy(source, name, pine)`.
- `lab/publish.py`: `publish(id) -> {"state":"sent|failed","url","message"} | None` sends a saved strategy to GitHub as a pull request, without touching the open checkout. Off unless `server.py` runs with no `LAB_*` settings, so tests and copies never open pull requests. It never raises. The result is `ChatState.github` after a save and `github` in GET `/api/strategies/{id}`; POST `/api/strategies/{id}/github` tries again.
```json
{"chat_id":"","mode":"guided","title":"","stage":"asking|ready|saved|error",
 "messages":[{"role":"assistant|user","text":"","options":["quick reply buttons"],"multi":false}],
 "spec":{},"draft":null,"saved_strategy_id":null}
draft = {"name":"","code":"","pine":"","meta":{},"rules":["plain English"],"result":"BacktestResult or null","lookahead":{"ok":true,"detail":""},"problems":[]}
```

## HTTP API (`server.py`, owned by the manager)
Errors: status 4xx/5xx with `{"detail":"plain sentence"}`. 401 on any /api call = not logged in, show the login screen.
- GET `/api/auth` -> `{"setup_needed":bool,"logged_in":bool}`; POST `/api/setup` `{"password"}` (first run only); POST `/api/login` `{"password"}`; POST `/api/logout`. Session is a cookie.
- GET `/api/health` -> `{"ok":true,"chat_mode":"guided","data":data_status,"config":{"cost_bps","initial_cash","risk_per_trade","max_open_risk","allow_short","symbols":[{"symbol","name"}],"intervals":[{"id","label"}]},"metric_info":METRIC_INFO}`
- GET `/api/strategies` -> list of `Strategy.public()` + `"summary": metrics|null, "benchmark_summary": metrics|null, "period_text": ""|null, "spark": [~60 numbers]`
- GET `/api/strategies/{id}` -> the same + `"code"`, `"pine"`, `"result": BacktestResult|null` (saved result with default settings)
- DELETE `/api/strategies/{id}` (user strategies only)
- POST `/api/backtest` `{"strategy_id","params"?,"symbols"?,"interval"?,"start"?,"end"?,"settings"?}` -> BacktestResult
- POST `/api/reality-check` `{"strategy_id","params"?,"symbols"?,"interval"?}` -> check result
- GET `/api/paper`; POST `/api/paper` `{"strategy_id","params"?,"symbols"?,"interval"?,"cash"?}`; GET `/api/paper/{id}`; POST `/api/paper/{id}/stop`
- GET `/api/signals` (the page polls it every 60 s while open and shows a browser notification for each new id)
- GET `/api/chats`; POST `/api/chat` `{"mode"?}` -> ChatState; GET `/api/chat/{id}`; POST `/api/chat/{id}/message` `{"text"}`; POST `/api/chat/{id}/save` `{"name"?}`
- GET `/api/indicators`; GET `/api/data/status`; POST `/api/data/refresh`
- `/` serves `web/index.html`; `/web/*` serves the static files.

## Rules for every builder
- Touch only the files you own. No git, no pip install, no subagents. Do not use any mcp__hearthbot__ tool or message the user.
- Do not start anything on port 8010.
- At each step overwrite `status/<your name>.txt` with ONE line: what you are doing now, or `DONE: ...`, or `BLOCKED: ...`.
- Write a working first version within about 6 minutes, then improve it. Others are waiting for your functions.
- Wording in the app is plain English for a non-programmer. Results are described as tests passed or failed, never as advice to trade.
- Every check or script you run finishes in about a minute. Run independent checks at the same time.
