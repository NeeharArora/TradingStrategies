"""Indicators for strategies. Every value at bar t uses data up to and including bar t, never later.

Definitions follow TradingView's Pine built-ins, so the Python and Pine versions of a strategy agree:
- rsi, atr and adx use Wilder smoothing seeded with a simple average (ta.rma)
- bollinger and zscore use the population standard deviation (ta.stdev)
- roc, rsi, stochastic and adx are in percent points (5 means 5%), as in Pine
"""
import numpy as np
import pandas as pd

from . import config

SESSION_OPEN_MINUTE = 9 * 60 + 30     # 09:30 New York


# ---------- smoothing ----------

def _recursive_average(s: pd.Series, n: int, alpha: float) -> pd.Series:
    """Exponential smoothing seeded with the simple average of the first n valid values."""
    x = np.asarray(s, dtype=float)
    out = np.full(len(x), np.nan)
    seed, prev = [], None
    for i, v in enumerate(x):
        if prev is None:
            if v == v:
                seed.append(v)
                if len(seed) == n:
                    prev = sum(seed) / n
                    out[i] = prev
        else:
            if v == v:
                prev = alpha * v + (1 - alpha) * prev
            out[i] = prev
    return pd.Series(out, index=s.index)


def _length(n) -> int:
    n = int(n)
    if n < 1:
        raise ValueError("An indicator length must be at least 1")
    return n


def _rma(s: pd.Series, n: int) -> pd.Series:
    return _recursive_average(s, _length(n), 1 / _length(n))


def sma(s: pd.Series, n: int) -> pd.Series:
    """Simple average of the last n bars."""
    return s.rolling(_length(n)).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    """Average that gives recent bars more weight."""
    return _recursive_average(s, _length(n), 2 / (_length(n) + 1))


# ---------- momentum and volatility ----------

def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    """0 to 100. Low = fell a lot recently, high = rose a lot recently."""
    change = s.diff()
    up, down = _rma(change.clip(lower=0), n), _rma((-change).clip(lower=0), n)
    out = 100 - 100 / (1 + up / down.where(down > 0))
    return out.mask((down <= 0) & up.notna(), 100.0)


def _true_range(df: pd.DataFrame) -> pd.Series:
    prev = df["close"].shift(1)
    return pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Average distance the price covers in one bar, in dollars."""
    return _rma(_true_range(df), n)


def roc(s: pd.Series, n: int) -> pd.Series:
    """Percent change over n bars (5 means 5%)."""
    before = s.shift(_length(n))
    return 100 * (s - before) / before


def highest(s: pd.Series, n: int) -> pd.Series:
    """Highest value of the last n bars, this bar included. For a breakout compare with highest(...).shift(1)."""
    return s.rolling(_length(n)).max()


def lowest(s: pd.Series, n: int) -> pd.Series:
    """Lowest value of the last n bars, this bar included. For a breakout compare with lowest(...).shift(1)."""
    return s.rolling(_length(n)).min()


def zscore(s: pd.Series, n: int) -> pd.Series:
    """How many standard deviations the value is from its n-bar average."""
    r = s.rolling(_length(n))
    sd = r.std(ddof=0)
    return (s - r.mean()) / sd.where(sd > 0)


def volatility(s: pd.Series, n: int) -> pd.Series:
    """Standard deviation of the bar-to-bar change over n bars, as a fraction per bar (not annualised)."""
    return (s / s.shift(1) - 1).rolling(_length(n)).std(ddof=0)


def macd(s: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[pd.Series, pd.Series, pd.Series]:
    """(line, signal line, histogram)."""
    line = ema(s, fast) - ema(s, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def bollinger(s: pd.Series, n: int = 20, k: float = 2) -> tuple[pd.Series, pd.Series, pd.Series]:
    """(middle, upper, lower)."""
    mid = sma(s, n)
    width = k * s.rolling(_length(n)).std(ddof=0)
    return mid, mid + width, mid - width


def stochastic(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """0 to 100: where the close sits between the lowest low and the highest high of the last n bars."""
    lo, hi = lowest(df["low"], n), highest(df["high"], n)
    return 100 * (df["close"] - lo) / (hi - lo).where(hi > lo)


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """0 to 100: how strong the trend is, whichever way it points. Above 25 is usually called a trend."""
    up, down = df["high"].diff(), -df["low"].diff()
    known = up.notna()
    plus_dm = up.where((up > down) & (up > 0), 0.0).where(known)
    minus_dm = down.where((down > up) & (down > 0), 0.0).where(known)
    tr = _rma(_true_range(df).where(known), n)
    tr = tr.where(tr > 0)
    plus, minus = (100 * _rma(plus_dm, n) / tr).ffill(), (100 * _rma(minus_dm, n) / tr).ffill()
    total = plus + minus
    return 100 * _rma((plus - minus).abs() / total.mask(total == 0, 1.0), n)


# ---------- within the day ----------

def _day(df: pd.DataFrame) -> pd.DatetimeIndex:
    return df.index.normalize()


def vwap(df: pd.DataFrame) -> pd.Series:
    """Average price paid so far today, weighted by volume. Starts again each day."""
    typical = (df["high"] + df["low"] + df["close"]) / 3
    day = _day(df)
    money, volume = (typical * df["volume"]).groupby(day).cumsum(), df["volume"].groupby(day).cumsum()
    return money / volume.where(volume > 0)


def opening_range(df: pd.DataFrame, minutes: int = 30) -> tuple[pd.Series, pd.Series]:
    """(high, low) of the first minutes after 09:30. Empty until the first bar that starts after the range is complete."""
    since_open = pd.Series(df.index.hour * 60 + df.index.minute - SESSION_OPEN_MINUTE, index=df.index)
    inside, after = (since_open >= 0) & (since_open < minutes), since_open >= minutes
    day = _day(df)
    high = df["high"].where(inside).groupby(day).cummax().groupby(day).ffill()
    low = df["low"].where(inside).groupby(day).cummin().groupby(day).ffill()
    return high.where(after), low.where(after)


def bar_of_day(df: pd.DataFrame) -> pd.Series:
    """0 for the first bar of each day, then 1, 2, ..."""
    return pd.Series(1, index=df.index).groupby(_day(df)).cumsum().astype(int) - 1


# ---------- signals ----------

def _pair(a: pd.Series, b) -> tuple[pd.Series, pd.Series]:
    return a, (b if isinstance(b, pd.Series) else pd.Series(float(b), index=a.index))


def crosses_above(a: pd.Series, b) -> pd.Series:
    """True on the bar where a moves from at or below b to above b."""
    a, b = _pair(a, b)
    return (a > b) & (a.shift(1) <= b.shift(1))


def crosses_below(a: pd.Series, b) -> pd.Series:
    """True on the bar where a moves from at or above b to below b."""
    a, b = _pair(a, b)
    return (a < b) & (a.shift(1) >= b.shift(1))


def signal_frame(signal: pd.Series, stop_pct=None, target_pct=None) -> pd.DataFrame:
    """The frame a strategy returns. A bar without a usable stop distance gets signal 0."""
    idx = signal.index
    out = pd.DataFrame(index=idx)
    stop = config.DEFAULT_STOP_PCT if stop_pct is None else stop_pct
    out["stop_pct"] = pd.Series(stop, index=idx, dtype=float) if np.isscalar(stop) else stop.astype(float)
    target = np.nan if target_pct is None else target_pct
    out["target_pct"] = pd.Series(target, index=idx, dtype=float) if np.isscalar(target) else target.astype(float)
    out[["stop_pct", "target_pct"]] = out[["stop_pct", "target_pct"]].replace([np.inf, -np.inf], np.nan)
    out["signal"] = np.sign(signal.astype(float).fillna(0)).where(out["stop_pct"] > 0, 0).astype(int)
    return out[["signal", "stop_pct", "target_pct"]]


def hold_between(long_entry=None, long_exit=None, short_entry=None, short_exit=None, max_bars=None) -> pd.Series:
    """Turn entry and exit moments into a held position: 1 long, -1 short, 0 none.

    A position starts on its entry bar and stays until its own exit, an entry the other way, or max_bars bars later.
    If the entry and the exit of the same side are True on one bar, the exit wins. If a buy and a short are both True
    on one bar they cancel out.
    """
    given = [c for c in (long_entry, long_exit, short_entry, short_exit) if c is not None]
    if not given:
        raise ValueError("hold_between needs at least one condition")
    idx = given[0].index

    def flags(c):
        if c is None:
            return np.zeros(len(idx), dtype=bool)
        return np.array([v is not pd.NA and v == v and bool(v) for v in c.reindex(idx)], dtype=bool)

    le, lx, se, sx = flags(long_entry), flags(long_exit), flags(short_entry), flags(short_exit)
    go_long, go_short = le & ~lx, se & ~sx
    both = go_long & go_short
    go_long, go_short = go_long & ~both, go_short & ~both
    limit = int(max_bars) if max_bars else 0
    out = np.zeros(len(idx), dtype=int)
    pos = held = 0
    for i in range(len(idx)):
        held += 1
        if go_long[i] and pos != 1:
            pos, held = 1, 0
        elif go_short[i] and pos != -1:
            pos, held = -1, 0
        elif (pos == 1 and lx[i]) or (pos == -1 and sx[i]) or (pos and limit and held >= limit):
            pos = 0
        out[i] = pos
    return pd.Series(out, index=idx)


# ---------- catalog for the app ----------

INDICATORS: dict[str, dict] = {
    "sma": {"name": "Simple moving average", "description": "The average price of the last few bars. Smooths out noise to show the direction.", "params": {"n": 20}},
    "ema": {"name": "Exponential moving average", "description": "An average that reacts faster because recent bars count more.", "params": {"n": 20}},
    "rsi": {"name": "RSI (relative strength index)", "description": "A 0 to 100 score. Low means the price fell a lot recently, high means it rose a lot.", "params": {"n": 14}},
    "atr": {"name": "Average true range", "description": "How far the price usually moves in one bar. Often used to place stop-losses.", "params": {"n": 14}},
    "macd": {"name": "MACD", "description": "The gap between a fast and a slow average, and whether that gap is growing or shrinking.", "params": {"fast": 12, "slow": 26, "signal": 9}},
    "bollinger": {"name": "Bollinger Bands", "description": "An average with a band above and below it. The bands widen when the price gets jumpy.", "params": {"n": 20, "k": 2}},
    "stochastic": {"name": "Stochastic", "description": "A 0 to 100 score of where the price sits between its recent low and recent high.", "params": {"n": 14}},
    "adx": {"name": "ADX (trend strength)", "description": "A 0 to 100 score of how strong the trend is, up or down. Above 25 is usually called a trend.", "params": {"n": 14}},
    "roc": {"name": "Rate of change", "description": "How many percent the price moved over the last few bars.", "params": {"n": 10}},
    "highest": {"name": "Highest price", "description": "The highest price of the last few bars. Used to spot breakouts upwards.", "params": {"n": 20}},
    "lowest": {"name": "Lowest price", "description": "The lowest price of the last few bars. Used to spot breakouts downwards.", "params": {"n": 20}},
    "zscore": {"name": "Distance from average", "description": "How unusual the price is compared with its recent average. Beyond 2 or -2 is unusual.", "params": {"n": 20}},
    "volatility": {"name": "Volatility", "description": "How jumpy the price has been from bar to bar.", "params": {"n": 20}},
    "vwap": {"name": "VWAP (today's average price)", "description": "The average price paid today, counting busy moments more. Starts again every day.", "params": {}},
    "opening_range": {"name": "Opening range", "description": "The highest and lowest price of the first minutes after the market opens.", "params": {"minutes": 30}},
    "bar_of_day": {"name": "Bar of the day", "description": "Counts the bars since the market opened, starting at 0.", "params": {}},
}
