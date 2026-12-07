"""SPY call diagonals and their relatives, priced from the VIX term structure and checked against Cboe's real prices.

Each option's volatility comes from VIX9D (9 days), VIX (30 days) and VIX3M (93 days) by its time left, times a factor
(M_SHORT up to 10 days, M_LONG beyond), less a skew so strikes above the price cost less volatility and strikes below
cost more. run.py sets those factors and the bid-ask costs from Cboe: today's SPY chain, and Cboe's buy-write and
put-write indexes, which are built from real historical option prices.
One spread at a time, one contract per leg. Trading days, with an option expiring on any day.
"""
import math
from math import log, sqrt, exp, erf

Q = 0.013               # SPY dividend yield
M_SHORT = 0.95
M_LONG = 0.95
SKEW = 0.17
HS_SHORT = 0.00004      # half the bid-ask spread, as a fraction of SPY's price, for a weekly at-the-money option
HS_LONG = 0.0004        # ... for a deep in-the-money 6-month call
FEE = 0.0075            # per share per leg ($0.75 a contract)
F = 1.0                 # fraction of the account in the trade, for the % results
DATA = {}               # days, S, V9, V30, V93, R


def load(days, s, v9, v30, v93, r):
    DATA.update(days=days, S=s, V9=v9, V30=v30, V93=v93, R=r)


def ncdf(x):
    return 0.5 * (1 + erf(x / sqrt(2)))


def bs(s, k, td, vol, r, call=True, q=None):
    q = Q if q is None else q
    if td <= 0:
        return max(0.0, s - k) if call else max(0.0, k - s)
    t = td / 252
    d1 = (log(s / k) + (r - q + vol * vol / 2) * t) / (vol * sqrt(t))
    d2 = d1 - vol * sqrt(t)
    if call:
        return s * exp(-q * t) * ncdf(d1) - k * exp(-r * t) * ncdf(d2)
    return k * exp(-r * t) * ncdf(-d2) - s * exp(-q * t) * ncdf(-d1)


def implied(px, s, k, td, r, call=True, q=None):
    lo, hi = 0.005, 3.0
    if px <= (max(0.0, s - k) if call else max(0.0, k - s)) + 1e-6:
        return None
    for _ in range(80):
        m = (lo + hi) / 2
        if bs(s, k, td, m, r, call, q) < px:
            lo = m
        else:
            hi = m
    return (lo + hi) / 2


def delta(s, k, td, vol, r):
    t = max(td, 0.25) / 252
    d1 = (log(s / k) + (r - Q + vol * vol / 2) * t) / (vol * sqrt(t))
    return exp(-Q * t) * ncdf(d1)


def base_vol(v9, v30, v93, td):
    cal = td * 365 / 252
    if cal <= 9:
        return v9
    if cal <= 30:
        return v9 + (v30 - v9) * (cal - 9) / 21
    if cal <= 93:
        return v30 + (v93 - v30) * (cal - 30) / 63
    return v93


def vol_at(v9, v30, v93, td, k, s, m_short=None, m_long=None, skew=None):
    m = (M_SHORT if m_short is None else m_short) if td * 365 / 252 <= 10 else (M_LONG if m_long is None else m_long)
    sk = SKEW if skew is None else skew
    return max(0.04, base_vol(v9, v30, v93, td) / 100 * m - sk * log(k / s) / sqrt(max(td, 0.25) / 252))


def iv(i, td, k, s=None):
    d = DATA
    s = s or d["S"][i]
    return vol_at(d["V9"][i], d["V30"][i], d["V93"][i], td, k, s)


def price(i, k, exp_i):
    td = exp_i - i
    s = DATA["S"][i]
    return bs(s, k, td, iv(i, td, k), DATA["R"][i]) if td > 0 else max(0.0, s - k)


def cost(i, td):
    """Half the bid-ask spread plus the fee, per share, one leg one way."""
    frac = HS_SHORT if td <= 10 else HS_LONG if td >= 60 else HS_SHORT + (HS_LONG - HS_SHORT) * (td - 10) / 50
    return max(0.01, frac * DATA["S"][i]) + FEE


def strike_for_delta(i, td, target):
    s = DATA["S"][i]
    k = round(s)
    for _ in range(600):
        d = delta(s, k, td, iv(i, td, k), DATA["R"][i])
        if abs(d - target) < 0.015:
            break
        k += 1 if d > target else -1
    return k


def pick(i, td, sel):
    kind, val = sel
    s = DATA["S"][i]
    if kind == "atm":
        return math.ceil(s)
    if kind == "itm_pct":
        return round(s * (1 - val))
    if kind == "delta":
        return strike_for_delta(i, td, val)
    raise ValueError(kind)


def run(p, start="2011-01-04", end="2099"):
    """p: long_td, long_sel, hold_long, long_roll_td, short_td, short_sel, filt(i), cover (short never below the long)"""
    days, S = DATA["days"], DATA["S"]
    i0 = next(j for j, d in enumerate(days) if d >= start)
    i1 = max(j for j, d in enumerate(days) if d <= end)
    cash = 0.0
    long = short = None
    cycles, equity = [], []
    cyc_start = None
    i = i0

    def mark(j):
        return cash + (price(j, *long) if long else 0) - (price(j, *short) if short else 0)

    while i <= i1:
        if short is None and i + p["short_td"] <= i1:
            ok = p.get("filt", lambda j: True)(i)
            pre = mark(i)
            if long and long[1] - i <= p["long_roll_td"] + p["short_td"]:
                cash += price(i, *long) - cost(i, long[1] - i)
                long = None
            if ok:
                if long is None:
                    long = (pick(i, p["long_td"], p["long_sel"]), i + p["long_td"])
                    cash -= price(i, *long) + cost(i, p["long_td"])
                if p["short_sel"][0] != "none":
                    sk = long[0] if p["short_sel"][0] == "same" else pick(i, p["short_td"], p["short_sel"])
                    if p.get("cover", True):
                        sk = max(sk, long[0])        # never sell a call below the strike of the call you own
                    short = (sk, i + p["short_td"])
                    cash += price(i, *short) - cost(i, p["short_td"])
                    cyc_start = pre
        pv = (price(i, *long) if long else 0) - (price(i, *short) if short else 0)
        equity.append((days[i], mark(i), pv))
        if short and i >= short[1]:
            sv = price(i, *short)
            cash -= sv + (cost(i, 0) if sv > 0.005 else 0)
            short = None
            if not p["hold_long"]:
                cash += price(i, *long) - cost(i, long[1] - i)
                long = None
            cycles.append((days[i], mark(i) - cyc_start))
            continue                                   # open the next one on this same close
        if not short and long and not p["hold_long"]:
            cash += price(i, *long) - cost(i, long[1] - i)
            long = None
        i += 1
    if short:
        cash -= price(i1, *short) + cost(i1, short[1] - i1)
    if long:
        cash += price(i1, *long) - cost(i1, long[1] - i1)
    return summarize(equity, cycles, cash, days[i0], days[i1])


def summarize(equity, cycles, cash, d0, d1):
    import datetime as dt
    acct, pk, mdd, rets, yr_acct, prev_e, prev_pv = 1.0, 1.0, 0.0, [], {}, None, 0
    for d, e, pv in equity:
        if prev_e is not None and prev_pv > 0.01:
            r = (e - prev_e) / prev_pv
            acct *= max(0.0, 1 + F * r)
            rets.append(F * r)
        pk = max(pk, acct)
        mdd = min(mdd, acct / pk - 1)
        yr_acct[d[:4]] = acct
        prev_e, prev_pv = e, pv
    yrs = (dt.date.fromisoformat(d1) - dt.date.fromisoformat(d0)).days / 365.25
    n = len(cycles)
    mu = sum(rets) / len(rets) if rets else 0
    sd = (sum((x - mu) ** 2 for x in rets) / len(rets)) ** 0.5 if rets else 0
    years, prev = {}, 1.0
    for y in sorted(yr_acct):
        years[y] = yr_acct[y] / prev - 1
        prev = yr_acct[y]
    return {"cycles": n, "win": sum(1 for _, x in cycles if x > 0) / n if n else None,
            "cagr": acct ** (1 / yrs) - 1 if acct > 0 else -1.0, "worst_drop": mdd,
            "sharpe": mu / sd * 252 ** 0.5 if sd else 0, "years": years,
            "up_years": sum(1 for v in years.values() if v > 0), "n_years": len(years),
            "pnl_per_spread_today": None}
