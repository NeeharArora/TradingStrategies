"""Prices: free Yahoo Finance bars, kept in data/prices so the app is fast and works offline.

Every file is one symbol at one bar size. Daily files are replaced whole on each refresh, because every new dividend
changes the adjusted prices of all earlier days. Intraday files are merged, because Yahoo only gives the last
weeks for free and the saved history should keep growing.
"""
import os
import re
import shutil
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from lab import config

COLUMNS = ["open", "high", "low", "close", "volume"]
SOURCE = "Yahoo Finance (free)"
NEW_YORK = "America/New_York"
OPEN, CLOSE = pd.Timedelta(hours=9, minutes=30), pd.Timedelta(hours=16)
SETTLE = pd.Timedelta(minutes=20)      # closing prices fetched sooner than this after 16:00 are fetched once more
CLOSED_WAIT = pd.Timedelta(minutes=30) # wait between tries while the market is closed, or shut for a holiday
MIN_WAIT = pd.Timedelta(minutes=2)     # shortest wait between automatic tries while the market is open
FORCED_WAIT = 30                       # seconds: a "refresh now" this soon after the last try is ignored

# Letters and digits, with an optional share class (BRK-B). No dots, slashes or colons, so a symbol is always
# safe inside a file name and a web address.
_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,5}(-[A-Z]{1,2})?")
_FILE = re.compile(r"([A-Z0-9-]+)_([0-9]+[a-z]+)\.csv")

_locks = defaultdict(threading.RLock)  # one per symbol and bar size
_locks_guard = threading.Lock()
_frames = {}                           # path -> (file stamp, DataFrame), saves re-reading unchanged files
_errors = {}                           # (symbol, interval) -> (time.monotonic(), message) of the last failed download


class DataError(ValueError):
    """A problem with prices, worded so it can be shown to the user as it is."""


# ---------------------------------------------------------------- names and files

def clean_symbol(symbol):
    """'brk.b' -> 'BRK-B'. Raises DataError for anything that is not a plain US ticker."""
    s = str(symbol if symbol is not None else "").strip().upper().replace(".", "-")
    if not _SYMBOL.fullmatch(s):
        raise DataError(f"\"{str(symbol)[:20]}\" is not a valid symbol. Use a US ticker such as SPY, AAPL or BRK-B.")
    return s


def _check_interval(interval):
    if interval not in config.INTERVALS:
        raise DataError(f"\"{str(interval)[:20]}\" is not a bar size this app knows. Use one of: {', '.join(config.INTERVALS)}.")
    return interval


def _label(interval):
    minutes = config.INTERVALS[interval]["minutes"]
    return {60: "hourly", 1440: "daily"}.get(minutes, f"{minutes}-minute")


def _path(symbol, interval):
    return config.PRICES_DIR / f"{clean_symbol(symbol)}_{_check_interval(interval)}.csv"


def _lock(symbol, interval):
    with _locks_guard:
        return _locks[(symbol, interval)]


def _retry(action):
    """Windows refuses to open or replace a file another program is using at that instant, so try a few times."""
    for attempt in range(10):
        try:
            return action()
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


def _read(symbol, interval):
    """The saved bars, or None when there are none. Do not change the returned frame: it is shared."""
    path = _path(symbol, interval)
    with _lock(symbol, interval):
        try:
            info = path.stat()
        except FileNotFoundError:
            return None
        stamp = (info.st_mtime_ns, info.st_size)
        known = _frames.get(path)
        if known and known[0] == stamp:
            return known[1]
        try:
            df = _retry(lambda: pd.read_csv(path, index_col="date", parse_dates=True))[COLUMNS].astype(float)
            if not isinstance(df.index, pd.DatetimeIndex):
                raise ValueError("dates")
        except (ValueError, KeyError):
            return None                 # damaged file: treat as missing, so it is downloaded again
        df = df[~df.index.duplicated(keep="last")].sort_index()
        if df.empty:
            return None
        _frames[path] = (stamp, df)
        return df


def _write(symbol, interval, df):
    """Write beside the real file and swap it in, so nobody ever reads a half-written file."""
    path = _path(symbol, interval)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        df.to_csv(temp, index_label="date")
        _retry(lambda: os.replace(temp, path))
    finally:
        temp.unlink(missing_ok=True)


# ---------------------------------------------------------------- the clock

def _now():
    return pd.Timestamp.now(tz=NEW_YORK).tz_localize(None)


def _file_time(path):
    """When a file was last written, in New York time, or None."""
    try:
        return pd.Timestamp(path.stat().st_mtime, unit="s", tz="UTC").tz_convert(NEW_YORK).tz_localize(None)
    except FileNotFoundError:
        return None


def _tried_path(symbol, interval):
    # An empty file whose time is the last download attempt. It is on disk, not in memory, so that a restart or the
    # separate process that tests chat drafts does not ask Yahoo again.
    return config.PRICES_DIR / ".tried" / _path(symbol, interval).stem


def _last_session(now):
    """Date of the last US session that has closed. Holidays are not known here; CLOSED_WAIT covers them."""
    day = now.normalize()
    if now < day + CLOSE:
        day -= pd.Timedelta(days=1)
    while day.weekday() >= 5:
        day -= pd.Timedelta(days=1)
    return day


def _bar(interval):
    return pd.Timedelta(minutes=config.INTERVALS[interval]["minutes"])


def _drop_forming(df, interval, now):
    """Remove bars that are not finished at `now`. An hourly bar that starts at 15:30 ends at the 16:00 close."""
    days = df.index.normalize()
    ends = days + CLOSE
    if interval != "1d":
        starts = df.index + _bar(interval)
        ends = starts.where(starts < ends, ends)
    return df[ends <= now]


def _is_stale(interval, last, now, tried=None, saved=None):
    """Should we ask Yahoo again? `last` = newest saved bar, `tried` = last attempt, `saved` = last success."""
    def waited(wait, since):
        """True when never tried, when `wait` has passed, or when the last try was before `since` (new data is due)."""
        return tried is None or now - tried >= wait or (tried < since and now - tried >= MIN_WAIT)

    today = now.normalize()
    if interval != "1d" and now.weekday() < 5 and today + OPEN + _bar(interval) <= now < today + CLOSE:
        bar, opened = _bar(interval), today + OPEN
        newest = opened + ((now - opened) // bar - 1) * bar      # start of the newest finished bar
        if last >= newest:
            return False
        if last < opened and saved is not None and saved >= opened + bar + pd.Timedelta(minutes=5):
            return tried is None or now - tried >= CLOSED_WAIT   # Yahoo answered but has no bars today: a holiday
        return waited(max(MIN_WAIT, bar), newest + bar)

    session = _last_session(now)
    closed, settled = session + CLOSE, session + CLOSE + SETTLE
    if interval == "1d":
        complete = last >= session
    else:
        bars = -(-(CLOSE - OPEN) // _bar(interval))              # bars in a day, rounded up
        # A half day never gets its 15:55 bar, so bars from that day plus a download after the close is enough.
        complete = last >= session + OPEN + (bars - 1) * _bar(interval) or (last >= session and saved is not None and saved >= settled)
    if complete:
        return saved is not None and saved < settled <= now and waited(CLOSED_WAIT, settled)
    return waited(CLOSED_WAIT, closed)


# ---------------------------------------------------------------- downloading

def _tidy(df, interval, now):
    """Yahoo's table -> our columns, New York time, regular hours, finished bars, no broken rows."""
    df = df.rename(columns=str.lower)[COLUMNS].astype(float)
    if df.index.tz is not None:
        df.index = df.index.tz_convert(NEW_YORK).tz_localize(None)
    df.index = pd.DatetimeIndex(df.index).as_unit("us").rename("date")
    if interval == "1d":
        df.index = df.index.normalize()
    else:
        since_open = df.index - df.index.normalize() - OPEN
        # The remainder test removes the live quote Yahoo adds as an extra row at an odd time such as 11:43:27.
        df = df[(since_open >= pd.Timedelta(0)) & (since_open < CLOSE - OPEN) & (since_open % _bar(interval) == pd.Timedelta(0))]
    df = df[(df[COLUMNS[:4]] > 0).all(axis=1)]                    # also drops rows with missing prices
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df["volume"] = df["volume"].fillna(0.0)
    df["high"], df["low"] = df[COLUMNS[:4]].max(axis=1), df[COLUMNS[:4]].min(axis=1)   # rounding can leave close above high
    return _drop_forming(df, interval, now)


def _download(symbol, interval):
    """Bars from Yahoo, or DataError. Uses Ticker.history: yf.download shares one table between threads."""
    import yfinance as yf                                         # slow to import, so only when needed
    yf.config.debug.hide_exceptions = False                       # raise the reason instead of returning nothing
    period = config.INTERVALS[interval]["period"]
    span = {"period": period} if period else {"start": config.HISTORY_START}
    try:
        raw = yf.Ticker(symbol).history(interval=interval, auto_adjust=True, actions=False, timeout=10, **span)
    except Exception as e:
        kind = type(e).__name__
        if "RateLimit" in kind:
            raise DataError("Yahoo Finance is limiting downloads right now. Please try again in a few minutes.") from e
        if "Missing" in kind:
            raise DataError(f"Yahoo Finance has no {_label(interval)} prices for {symbol}. Check the spelling of the symbol.") from e
        raise DataError(f"Could not download {symbol} from Yahoo Finance. Check the internet connection and try again.") from e
    df = _tidy(raw, interval, _now()) if len(raw) else raw
    if df.empty:
        raise DataError(f"Yahoo Finance has no {_label(interval)} prices for {symbol}. Check the spelling of the symbol.")
    return df


def _merge(old, new):
    """Add freshly downloaded intraday bars to the saved ones. New values win where both have a bar.

    Yahoo rewrites its history after a stock split: a 10-for-1 split divides every earlier price by 10. Bars we saved
    before the split are too old to download again, so they would stay 10 times too high and look like a 90% crash.
    The bars both tables have show the change. If the oldest shared bars moved by the same factor, the saved bars are
    multiplied by it (and volume divided by it). If many moved by over 20% but not by one factor, the two cannot be
    joined honestly and only the new download is kept. A few odd bars are just Yahoo correcting a mistake.
    """
    kept = old[~old.index.isin(new.index)]
    if kept.empty:
        return new
    shared = old.index.intersection(new.index)[:50]               # the oldest ones: they touch the bars being kept
    if len(shared):
        ratios = new.close[shared] / old.close[shared]
        factor = ratios.median()
        agree = ((ratios / factor - 1).abs() < 0.02).mean()
        if max(factor, 1 / factor) > 1.02 and agree >= 0.8:
            kept = kept[kept.index < new.index[0]].copy()
            kept[COLUMNS[:4]] *= factor
            kept["volume"] /= factor
        elif ((ratios > 1.2) | (ratios < 1 / 1.2)).mean() >= 0.1:
            return new
    else:
        # The app was not used for so long that no bar is shared. A jump over 20% could be a split: start again.
        jump = new.open.iloc[0] / old.close.iloc[-1]
        if max(jump, 1 / jump) > 1.2:
            return new
    return pd.concat([kept, new]).sort_index().rename_axis("date")


def _update(symbol, interval, force=False):
    """Bring one file up to date if needed. Returns None, or a plain message when the download failed."""
    path, key = _path(symbol, interval), (symbol, interval)
    with _lock(symbol, interval):
        old = _read(symbol, interval)
        failed = _errors.get(key)
        if failed and time.monotonic() - failed[0] < FORCED_WAIT:
            return failed[1]                                      # just failed: give the same answer without asking again
        if old is not None:
            saved = _file_time(path)
            tried = max(_file_time(_tried_path(symbol, interval)) or saved, saved)
            if force:
                if tried is not None and _now() - tried < pd.Timedelta(seconds=FORCED_WAIT):
                    return None
            elif not _is_stale(interval, old.index[-1], _now(), tried, saved):
                return None
            marker = _tried_path(symbol, interval)
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        try:
            new = _download(symbol, interval)
            if old is not None and interval == "1d" and (new.index[-1] < old.index[-1] or len(new) < len(old) / 2):
                raise DataError(f"Yahoo Finance sent incomplete daily prices for {symbol}, so the saved prices were kept.")
            merged = new if old is None or interval == "1d" else _merge(old, new)
            if interval != "1d" and old is not None and merged.index[0] > old.index[0]:
                # Starting again after a mismatch. Yahoo will not give these old bars a second time, so keep a copy.
                shutil.copyfile(path, path.with_suffix(".csv.old"))
            _write(symbol, interval, merged)
            _errors.pop(key, None)
            return None
        except DataError as e:
            message = str(e)
        except OSError:
            message = f"Could not save the prices for {symbol}. Check that the data folder can be written to."
        _errors[key] = (time.monotonic(), message)
        return message


def _update_many(pairs, force=False):
    """Update several files, four at a time. Returns {(symbol, interval): message} for the ones that failed."""
    pairs = list(pairs)
    if len(pairs) < 2:
        results = [_update(*p, force=force) for p in pairs]
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda p: _update(*p, force=force), pairs))
    return {p: r for p, r in zip(pairs, results) if r}


# ---------------------------------------------------------------- what the rest of the app uses

def _when(value, what):
    try:
        t = pd.Timestamp(value)
        if pd.isna(t):
            raise ValueError
        return t.tz_convert(NEW_YORK).tz_localize(None) if t.tzinfo else t
    except (ValueError, TypeError) as e:
        raise DataError(f"The {what} date \"{str(value)[:30]}\" is not a date. Use the form 2024-01-31.") from e


def get_prices(symbols, interval="1d", start=None, end=None, refresh=False):
    """{symbol: bars}, all on one shared index. Downloads what is missing or out of date; see CONTRACT.md."""
    _check_interval(interval)
    names = list(dict.fromkeys(clean_symbol(s) for s in ([symbols] if isinstance(symbols, str) else symbols or [])))
    if not names:
        raise DataError("Pick at least one symbol.")
    first = _when(start, "start") if start else None
    last = _when(end, "end") if end else None

    failed = _update_many([(s, interval) for s in names], force=refresh)
    frames, now = {}, _now()
    for s in names:
        df = _read(s, interval)
        if df is None:
            raise DataError(failed.get((s, interval)) or f"There are no {_label(interval)} prices for {s}.")
        frames[s] = _drop_forming(df, interval, now)

    index = frames[names[0]].index
    for df in frames.values():
        index = index.intersection(df.index)
    if len(index) == 0:
        raise DataError(f"{', '.join(names)} have no days in common, so they cannot be tested together.")
    if first is not None:
        index = index[index >= first]
    if last is not None:                                          # a plain date includes that whole day
        index = index[index < last + pd.Timedelta(days=1)] if last == last.normalize() else index[index <= last]
    if len(index) == 0:
        raise DataError(f"There are no {_label(interval)} prices for {', '.join(names)} in that period.")
    index = index.rename("date")
    return {s: df.loc[index].copy() for s, df in frames.items()}


def _text(t, interval):
    return t.strftime("%Y-%m-%d" if interval == "1d" else "%Y-%m-%dT%H:%M")


def validate_symbol(symbol):
    """Check that a symbol exists and has daily prices. Never raises."""
    result = {"symbol": str(symbol)[:20], "ok": False, "first": None, "last": None, "message": ""}
    try:
        result["symbol"] = s = clean_symbol(symbol)
        index = get_prices([s])[s].index
    except DataError as e:
        return result | {"message": str(e)}
    first, last = _text(index[0], "1d"), _text(index[-1], "1d")
    return result | {"ok": True, "first": first, "last": last, "message": f"{s} has daily prices from {first} to {last}."}


def _saved():
    """(symbol, interval) of every saved file, the app's own symbols first."""
    order = {s: i for i, s in enumerate(config.DEFAULT_SYMBOLS)}
    sizes = {k: i for i, k in enumerate(config.INTERVALS)}
    found = [m.groups() for p in config.PRICES_DIR.glob("*.csv") if (m := _FILE.fullmatch(p.name))]
    found = [(s, i) for s, i in found if i in sizes and _SYMBOL.fullmatch(s)]
    return sorted(found, key=lambda f: (order.get(f[0], len(order)), f[0], sizes[f[1]]))


def data_status():
    """What is saved. Reads the cache only, never downloads."""
    rows = []
    for symbol, interval in _saved():
        df = _read(symbol, interval)
        if df is not None:
            rows.append({"symbol": symbol, "interval": interval, "first": _text(df.index[0], interval),
                         "last": _text(df.index[-1], interval), "rows": len(df)})
    return {"symbols": rows, "last_date": max((r["last"][:10] for r in rows), default=None), "source": SOURCE}


def refresh_all(symbols=None, intervals=None):
    """Download now. Without arguments: everything already saved, plus daily bars for the app's own symbols."""
    errors, pairs = [], []
    if symbols is None and intervals is None:
        pairs = _saved() + [(s, "1d") for s in config.DEFAULT_SYMBOLS]
    else:
        saved = _saved()
        for i in intervals or dict.fromkeys(["1d"] + [i for _, i in saved]):
            for s in symbols or dict.fromkeys(config.DEFAULT_SYMBOLS + [s for s, _ in saved]):
                try:
                    pairs.append((clean_symbol(s), _check_interval(i)))
                except DataError as e:
                    errors.append(str(e))
    errors += _update_many(dict.fromkeys(pairs), force=True).values()
    return data_status() | {"errors": list(dict.fromkeys(errors))}
