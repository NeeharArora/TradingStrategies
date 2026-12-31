from lab.indicators import bar_of_day, hold_between, opening_range, signal_frame, vwap

META = {
    "id": "opening_range_breakout", "name": "Opening Range Breakout", "category": "Breakout", "style": "Scalping",
    "description": "Watches the first 30 minutes of the day, then trades in the direction the price breaks out. Never holds overnight.",
    "rules": [
        "Mark the highest and lowest price of the first 30 minutes after the market opens at 9:30 New York time.",
        "Buy when the price closes above that high and is also above today's average price (VWAP).",
        "Short when the price closes below that low and is also below today's average price (VWAP).",
        "Take at most one buy and one short per day, and start no new trade after 12:00.",
        "Get out with a small loss if the price moves against the trade by the size of the opening range.",
        "Take the profit if the price moves in favour of the trade by twice the size of the opening range.",
        "Close everything before the market closes.",
    ],
    "symbols": ["SPY", "QQQ"], "symbols_editable": True, "interval": "5m", "intervals": ["5m", "15m"],
    "direction": "both", "flat_at_close": True,
    "params": {
        "range_minutes": {"default": 30, "min": 15, "max": 60, "step": 15, "label": "Opening range (minutes)"},
        "last_entry_hour": {"default": 12, "min": 11, "max": 15, "step": 1, "label": "No new trades after (hour, New York time)"},
        "stop_ranges": {"default": 1.0, "min": 0.25, "max": 3.0, "step": 0.25, "label": "Stop-loss distance (x opening range)"},
        "target_ranges": {"default": 2.0, "min": 0.5, "max": 6.0, "step": 0.5, "label": "Profit target distance (x opening range)"},
    },
}


def first_today(condition):
    """True only on the first bar of each day where the condition is True."""
    return condition & (condition.astype(int).groupby(condition.index.normalize()).cumsum() == 1)


def generate(prices, params):
    out = {}
    for sym, df in prices.items():
        close, average = df["close"], vwap(df)
        high, low = opening_range(df, params["range_minutes"])
        early = df.index.hour < params["last_entry_hour"]
        new_day = bar_of_day(df) == 0          # yesterday's position is already closed, so start the day with none
        signal = hold_between(
            long_entry=first_today((close > high) & (close > average) & early), long_exit=new_day,
            short_entry=first_today((close < low) & (close < average) & early), short_exit=new_day)
        size = (high - low) / close
        out[sym] = signal_frame(signal, stop_pct=params["stop_ranges"] * size, target_pct=params["target_ranges"] * size)
    return out
