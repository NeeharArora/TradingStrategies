"""A second, deliberately simple backtest for ONE symbol, written separately from lab/engine.py.

If both give the same trades and the same final money, a mistake would have to be made twice in the same way.
"""


def simulate(df, frame, cash=1000.0, fee=0.001, risk=0.01, max_exposure=1.0, max_open_risk=0.05, flat_at_close=False):
    o, h, l, c = (df[k].tolist() for k in ("open", "high", "low", "close"))
    sig, stop, target = (frame[k].tolist() for k in ("signal", "stop_pct", "target_pct"))
    day = [t.date() for t in df.index]
    account, pos, trades = cash, None, []        # account = money when flat

    def close(price, i, reason):
        nonlocal account, pos
        side, entry, shares, entry_fee, *_ = pos
        pnl = side * shares * (price - entry) - entry_fee - shares * price * fee
        account += pnl
        trades.append((pos[6], i, side, shares, entry, price, pnl, reason))
        pos = None

    for i in range(1, len(o)):
        want, before = sig[i - 1], sig[i - 2] if i >= 2 else 0
        last_of_day = flat_at_close and (i == len(o) - 1 or day[i + 1] != day[i])
        if pos and want != pos[0]:
            close(o[i], i, "signal")
        if pos is None and want != 0 and want != before and not last_of_day:
            s = stop[i - 1]
            loss = o[i] * (s + fee + fee * (1 - want * s))      # per share: the move to the stop plus both fees
            shares = min(account * risk / loss, account * max_open_risk / loss, account * max_exposure / (o[i] * (1 + fee)))
            t = target[i - 1]
            pos = (want, o[i], shares, shares * o[i] * fee, o[i] * (1 - want * s),
                   o[i] * (1 + want * t) if t == t else None, i)
        if pos:
            side, _, _, _, sl, tp, _ = pos
            if side * (o[i] - sl) <= 0:
                close(o[i], i, "stop")
            elif side * ((l[i] if side > 0 else h[i]) - sl) <= 0:
                close(sl, i, "stop")
            elif tp is not None and side * (o[i] - tp) >= 0:
                close(o[i], i, "target")
            elif tp is not None and side * ((h[i] if side > 0 else l[i]) - tp) >= 0:
                close(tp, i, "target")
            elif last_of_day:
                close(c[i], i, "end of day")
    equity = account
    if pos:
        equity += pos[0] * pos[2] * (c[-1] - pos[1]) - pos[3]
    return equity, trades
