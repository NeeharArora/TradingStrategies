"""Every assumption the app makes lives here, so it is easy to change."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PRICES_DIR = DATA / "prices"      # one CSV per symbol
RESULTS_DIR = DATA / "results"    # saved backtest results, one JSON per strategy id
PAPER_DIR = DATA / "paper"        # one JSON per paper account
CHATS_DIR = DATA / "chats"        # one JSON per chat
PRESETS_DIR = ROOT / "lab" / "strategies" / "presets"
USER_DIR = ROOT / "lab" / "strategies" / "user"
WEB_DIR = ROOT / "web"
ENV_FILE = ROOT / ".env"

HOST = "127.0.0.1"
PORT = 8010

HISTORY_START = "2005-01-01"      # first day downloaded
BENCHMARK = "SPY"                 # buy-and-hold comparison
INITIAL_CASH = 10_000.0
COST_BPS = 5.0                    # charged on traded value, each side (5 = 0.05%)
REBALANCE_BAND = 0.05             # re-trade when a holding drifts this far from target
TRADING_DAYS = 252
HOLDOUT_FRACTION = 0.30           # last 30% of history is the "unseen" period
DEFAULT_SYMBOLS = ["SPY", "QQQ", "IWM", "DIA", "EFA", "EEM", "TLT", "IEF", "SHY", "GLD",
                   "XLK", "XLF", "XLE", "XLV", "XLP", "XLY", "XLI", "XLU"]
