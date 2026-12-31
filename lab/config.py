"""Every assumption the app makes lives here, so it is easy to change."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("LAB_DATA_DIR", ROOT / "data"))   # tests point this somewhere else
PRICES_DIR = DATA / "prices"      # one CSV per symbol
RESULTS_DIR = DATA / "results"    # saved backtest results, one JSON per strategy id
PAPER_DIR = DATA / "paper"        # one JSON per paper account
CHATS_DIR = DATA / "chats"        # one JSON per chat
PRESETS_DIR = ROOT / "lab" / "strategies" / "presets"
USER_DIR = Path(os.environ.get("LAB_USER_DIR", ROOT / "lab" / "strategies" / "user"))
WEB_DIR = ROOT / "web"
ENV_FILE = ROOT / ".env"

AUTH_FILE = DATA / "auth.json"     # hash of the login password, never committed

# Saved strategies are sent here as pull requests (lab/publish.py)
GITHUB_REPO = "NeeharArora/TradingStrategies"
GITHUB_NAME = "Neehar"
GITHUB_EMAIL = "87153647+NeeharArora@users.noreply.github.com"   # GitHub's own no-reply address, so no private email is published

HOST = "127.0.0.1"
PORT = 8010

# Account rules
INITIAL_CASH = 1_000.0
RISK_PER_TRADE = 0.01             # most one trade may lose at its stop, fees included (1% of the account)
MAX_OPEN_RISK = 0.05              # most all open trades together may lose at their stops (5%)
MAX_EXPOSURE = 1.0                # total position value / account value; 1.0 = no borrowing
COST_BPS = 10.0                   # fee on the value of every buy and every sell (10 = 0.1%)
DEFAULT_STOP_PCT = 0.02           # used when a strategy gives no stop
ALLOW_SHORT = True

# Data
HISTORY_START = "2005-01-01"      # first daily bar downloaded (extra years warm up indicators)
TEST_YEARS = 10                   # default test length for daily bars
DEFAULT_SYMBOLS = ["SPY", "QQQ", "GLD",
                   "AAPL", "GOOGL", "MSFT", "NVDA", "AMZN", "AVGO", "META", "TSLA", "BRK-B", "LLY"]
SYMBOL_NAMES = {"SPY": "S&P 500 (SPY)", "QQQ": "Nasdaq 100 (QQQ)", "GLD": "Gold (GLD)", "AAPL": "Apple",
                "GOOGL": "Alphabet (Google)", "MSFT": "Microsoft", "NVDA": "Nvidia", "AMZN": "Amazon", "AVGO": "Broadcom",
                "META": "Meta", "TSLA": "Tesla", "BRK-B": "Berkshire Hathaway", "LLY": "Eli Lilly"}
FUNDS = {"SPY", "QQQ", "GLD"}     # everything else is a company picked because it is big today (hindsight bias)
# How far back Yahoo's free data goes, measured 2026-12-30. "period" is what to ask yfinance for.
INTERVALS = {"1m": {"label": "1 minute", "period": "8d", "minutes": 1},
             "5m": {"label": "5 minutes", "period": "60d", "minutes": 5},
             "15m": {"label": "15 minutes", "period": "60d", "minutes": 15},
             "30m": {"label": "30 minutes", "period": "60d", "minutes": 30},
             "60m": {"label": "1 hour", "period": "730d", "minutes": 60},
             "1d": {"label": "1 day", "period": None, "minutes": 1440}}
TRADING_DAYS = 252
HOLDOUT_FRACTION = 0.30           # last 30% of history is the later, held-back period
MIN_TRADES = 30                   # fewer trades than this is too few to judge
