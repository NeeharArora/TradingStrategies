"""What each practising strategy's rules say right now, for the alerts. See CONTRACT.md.

Uses the same calculation as the practice account itself, so an alert and the account never disagree.
Texts report what a rule says. They are never advice.
"""
import pandas as pd

from . import config, paper
from .reality import clean_json

STALE = pd.Timedelta(days=5)   # a bar older than this is not news, even if it is the latest one saved


def _row(account, symbol, action, time, price, text, *, stop=None, target=None, shares=0.0, is_new=False):
    return {"id": f"{account['id']}:{symbol}:{time}:{action}", "strategy_id": account["strategy_id"], "name": account["name"],
            "symbol": symbol, "interval": account["interval"], "action": action, "time": time, "price": price, "stop_price": stop,
            "target_price": target, "suggested_shares": shares, "text": text, "is_new": is_new}


def _when(state, interval, now):
    """Words for the bar a new order would fill at."""
    due = paper.bar_open(paper.next_bar(state.last, interval), interval)
    if interval != "1d":
        return "at the open of the next bar"
    if due <= now:
        return f"at the {due:%Y-%m-%d} open, which has already passed"
    return f"at the next market open (about {due:%Y-%m-%d %H:%M} New York time)"


def _entry(account, state, symbol, last, when, fresh):
    trade, price = state.entries[symbol], float(state.prices[symbol]["close"].iloc[-1])
    long = trade["side"] == "long"
    action, fee = "BUY" if long else "SHORT", config.COST_BPS / 10_000
    shares, stop, target = float(trade["shares"]), float(trade["stop_price"]), trade.get("target_price")
    distance = abs(price - stop) / price
    risk = shares * (abs(price - stop) + fee * (price + stop))   # the same sum as the engine: the loss at the stop with both fees
    equity = float(state.result["metrics"]["final_equity"]) if state.result else account["cash"]
    text = f"The strategy's rule says {action} {symbol} {when}."
    if symbol in state.positions:
        text += " The open position in the other direction is closed first."
    text += (f" Last price ${price:,.2f}, stop-loss ${stop:,.2f} ({distance:.1%} away)"
             + (f", profit target ${target:,.2f}" if target is not None else "")
             + f". The practice account would use {shares:,.4f} shares (${shares * price:,.2f}); at the stop, with fees, that loses about "
               f"${risk:,.2f} ({risk / equity:.1%} of the account). The real fill price can differ.")
    return _row(account, symbol, action, last, price, text, stop=stop, target=target, shares=shares, is_new=fresh)


def _symbol_signal(account, state, symbol, now):
    interval = account["interval"]
    last, price = paper.bar_text(state.last, interval), float(state.prices[symbol]["close"].iloc[-1])
    fresh, when = now - state.last <= STALE, _when(state, interval, now)
    held = state.positions.get(symbol)
    if symbol in state.entries:
        return _entry(account, state, symbol, last, when, fresh)
    if held and symbol in state.exits:
        text = f"The strategy's rule says CLOSE the {held['side']} position in {symbol} {when}. Last price ${price:,.2f}."
        return _row(account, symbol, "CLOSE", last, price, text, shares=float(held["shares"]), is_new=fresh)
    if held:
        labels = [paper.bar_text(t, interval) for t in state.index]
        at = labels.index(held["entry_time"]) if held["entry_time"] in labels else 0
        text = (f"The strategy's rule says HOLD the {held['side']} position in {symbol}, opened at ${held['entry_price']:,.2f} "
                f"with a stop-loss at ${held['stop_price']:,.2f}.")
        return _row(account, symbol, "HOLD", labels[max(0, at - 1)], price, text, stop=held["stop_price"], target=held.get("target_price"),
                    shares=float(held["shares"]))
    for t in (state.result or {}).get("trades", []):   # closed inside the latest bar, without a rule asking for it
        if t["symbol"] == symbol and t.get("exit_time") == last and t["reason"] in ("stop", "target", "end of day"):
            cause = {"stop": "its stop-loss was reached", "target": "its profit target was reached",
                     "end of day": "this strategy never holds overnight"}[t["reason"]]
            text = f"The {t['side']} position in {symbol} was closed at ${t['exit_price']:,.2f} because {cause}."
            return _row(account, symbol, "CLOSE", last, price, text, shares=float(t["shares"]), is_new=fresh)
    if symbol in state.waiting:
        old = "long" if state.waiting[symbol] > 0 else "short"
        text = f"{symbol}: the strategy was already {old} when this practice account began, so it waits for the next fresh signal."
    elif state.wants_new(symbol):
        text = f"{symbol}: the strategy's rule gave a new signal, but the account has no room for another trade, so nothing is opened."
    else:
        text = f"{symbol}: the strategy's rule gives no new signal."
    return _row(account, symbol, "NONE", last, price, text)


def current_signals(refresh=False):
    now, rows = pd.Timestamp(paper._now()), []
    for account in paper.accounts():
        if account["status"] != "active":
            continue
        try:
            state = paper.evaluate(account, refresh=refresh)
            rows += [_symbol_signal(account, state, s, now) for s in state.prices]
        except Exception as error:   # one broken account must not silence the others
            print(f"[signals] {account['id']}: {type(error).__name__}: {error}")
    order = {"BUY": 0, "SHORT": 0, "CLOSE": 1, "HOLD": 2, "NONE": 3}
    rows.sort(key=lambda r: (not r["is_new"], order[r["action"]]))
    return clean_json({"checked": now.strftime("%Y-%m-%dT%H:%M"), "signals": rows})
