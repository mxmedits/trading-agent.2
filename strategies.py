"""Daily rule-based strategies, tested on every market since each symbol's first day.

RSI(5) pullback (from quantifiedstrategies.com): buy short dips inside a long-term uptrend.
  Buy at the close when
    - the 5-day RSI is below 30,
    - the 5-day RSI has fallen three days in a row,
    - the 5-day RSI was below 60 three trading days ago,
    - the close is above the 200-day average.
  Sell at the close when the 5-day RSI is above 50.
The original has no stop. The agent adds a far-away safety stop (it never trades without one) and a time limit,
both checked against the backtest below.

The live agent works it out the same way as the backtest: each morning it reads a year of daily closes for every
liquid symbol, keeps those two down days into a pullback, and near the close it checks them with the live price.
"""
import datetime as dt
import time
import urllib.parse

from core import get_json, epoch_to_utc, to_ny

KEY = "rsi5"
NAME = "RSI(5) pullback"
RULE_LINES = ["Buy when the 5-day RSI is under 30", "after falling three days in a row",
              "from under 60 three days earlier", "with the price above its 200-day average",
              "Stop 3 daily ranges under the entry (never more than 15%)",
              "Take profit at twice the risk (1:2), or sell after 20 trading days"]
N, LOW, PRIOR, EXIT, MA, DOWN = 5, 30.0, 60.0, 50.0, 200, 3
STOP_ATR = 3.0              # stop 3 average daily ranges under the entry...
STOP = 0.15                 # ...but never more than 15% away
TARGET_R = 2                # take profit at 2x the risk (Dec 2 2026 test: 1:2 beat 1:3 and 1:4 since 2015)
RSI_EXIT = False            # the original sells when the RSI is back over 50; with a 1:2 take profit it doesn't
MAX_DAYS = 20               # time limit in trading days
VERSION = 2                 # rules version: 1 = RSI exit and a 15% stop (Nov 30 2026), 2 = 3-range stop and 1:2 take profit
SLOTS = 6                   # positions at once in the portfolio test, like the agent's six stock/ETF slots
COST = {"stock": 0.001, "etf": 0.001, "tsx": 0.001, "crypto": 0.008, "future": 0.0002}
KIND_NAMES = {"stock": "US stocks", "etf": "US ETFs", "tsx": "Canadian stocks and ETFs", "crypto": "Crypto",
              "future": "Futures and commodities"}


# ---------------------------------------------------------------- indicators
def rsi_series(c, n=N):
    out = [None] * len(c)
    g = l = 0.0
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        up, dn = max(d, 0.0), max(-d, 0.0)
        if i <= n:
            g += up / n
            l += dn / n
            if i < n:
                continue
        else:
            g = (g * (n - 1) + up) / n
            l = (l * (n - 1) + dn) / n
        out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return out


def sma_series(c, n=MA):
    out = [None] * len(c)
    s = 0.0
    for i, x in enumerate(c):
        s += x
        if i >= n:
            s -= c[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def atr_series(bars, n=14):
    """Average true range: the plain average of the last 14 daily ranges, as the agent's daily view does."""
    tr = [None] + [max(b["h"], p["c"]) - min(b["l"], p["c"]) for p, b in zip(bars, bars[1:])]
    out = [None] * len(bars)
    for i in range(n, len(bars)):
        out[i] = sum(tr[i - n + 1:i + 1]) / n
    return out


def levels(price, atr):
    """(stop, take profit) for a buy at `price`: stop 3 ranges under (at most 15%), take profit at 2x that risk."""
    dist = min(STOP_ATR * atr, STOP * price) if atr else STOP * price
    return price - dist, price + TARGET_R * dist


def entry_at(c, r, m, i):
    if i < MA + DOWN + 1 or None in (r[i], r[i - DOWN], m[i]):
        return False
    return (r[i] < LOW and all(r[i - k] < r[i - k - 1] for k in range(DOWN)) and r[i - DOWN] < PRIOR and c[i] > m[i])


def history(ysym, utc_days=False):
    """Every daily bar Yahoo has for one symbol, adjusted for splits and dividends."""
    q = urllib.parse.urlencode({"period1": 0, "period2": int(time.time()) + 86400, "interval": "1d", "events": "div,split"})
    res = None
    for host in ("query2", "query1"):
        d, err = get_json("https://%s.finance.yahoo.com/v8/finance/chart/%s?%s" % (host, urllib.parse.quote(ysym), q))
        res = ((d or {}).get("chart") or {}).get("result")
        time.sleep(0.15)
        if res:
            break
    if not res:
        return []
    r = res[0]
    ts = r.get("timestamp") or []
    qd = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    adj = ((r.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose")
    out = []
    for i, t in enumerate(ts):
        try:
            o, h, l, c = qd["open"][i], qd["high"][i], qd["low"][i], qd["close"][i]
        except (KeyError, IndexError, TypeError):
            continue
        if None in (o, h, l, c) or c <= 0:
            continue
        f = (adj[i] / c) if adj and adj[i] else 1.0
        u = epoch_to_utc(t)
        day = (u if utc_days else to_ny(u)).date().isoformat()
        if out and out[-1]["d"] == day:
            out.pop()
        out.append({"d": day, "o": o * f, "h": h * f, "l": l * f, "c": c * f})
    return out


# ---------------------------------------------------------------- the backtest
def trades_for(sym, kind, bars, stop=STOP, max_days=MAX_DAYS, cost=None, rsi_exit=RSI_EXIT, target_r=TARGET_R, stop_atr=STOP_ATR):
    """Every trade the rules would have taken in one symbol: bought at the close, sold at the stop or take profit
    (checked against each day's low and high, the stop first) or at the close on the time limit."""
    cost = COST.get(kind, 0.001) if cost is None else cost
    c = [b["c"] for b in bars]
    r, m, a = rsi_series(c), sma_series(c), atr_series(bars)
    out, pos = [], None
    for i in range(len(bars)):
        if pos:
            b = bars[i]
            hit = None
            if pos["stop"] and b["l"] <= pos["stop"]:
                hit = (min(b["o"], pos["stop"]), "stop")
            elif pos["tp"] and b["h"] >= pos["tp"]:
                hit = (max(b["o"], pos["tp"]), "take profit")
            elif rsi_exit and r[i] is not None and r[i] > EXIT:
                hit = (c[i], "RSI back over 50")
            elif max_days and i - pos["i"] >= max_days:
                hit = (c[i], "time limit")
            if hit:
                px = hit[0] * (1 - cost)
                out.append({"sym": sym, "kind": kind, "in": pos["d"], "out": b["d"], "days": i - pos["i"],
                            "ret": px / pos["px"] - 1, "exit": hit[1], "rsi": pos["rsi"], "i": pos["i"], "j": i})
                pos = None
            continue
        if entry_at(c, r, m, i):
            dist = min(stop_atr * a[i], stop * c[i]) if (stop_atr and a[i]) else (stop * c[i] if stop else 0)
            pos = {"d": bars[i]["d"], "px": c[i] * (1 + cost), "i": i, "stop": c[i] - dist if dist else 0,
                   "tp": c[i] + target_r * dist if (target_r and dist) else 0, "rsi": r[i]}
    return out


def block(ts):
    if not ts:
        return {"n": 0}
    rets = [t["ret"] for t in ts]
    w = sum(1 for x in rets if x > 0)
    return {"n": len(ts), "win": round(w / len(ts) * 100, 1), "avg": round(sum(rets) / len(ts) * 100, 2),
            "worst": round(min(rets) * 100, 1), "best": round(max(rets) * 100, 1),
            "days": round(sum(t["days"] for t in ts) / len(ts), 1)}


def portfolio(data, trades, slots=SLOTS, start=None, equity0=10000.0):
    """The whole market at once with the agent's limits: at most `slots` positions, each 1/slots of the account's
    value, the most oversold (lowest RSI) first when more signals come than free slots. Marked to market daily."""
    trades = [t for t in trades if not start or t["in"] >= start]
    if not trades:
        return {"trades": 0}
    by_in = {}
    for t in trades:
        by_in.setdefault(t["in"], []).append(t)
    first = min(by_in)
    days = sorted(set(b["d"] for x in data.values() for b in x["bars"] if b["d"] >= first))
    closes = {}

    def cl(sym, d):
        if sym not in closes:
            closes[sym] = {b["d"]: b["c"] for b in data[sym]["bars"]}
        return closes[sym].get(d)
    cash, open_, taken, curve = equity0, [], [], []
    peak, dd, eq = equity0, 0.0, equity0
    for d in days:
        for o in [o for o in open_ if o["t"]["out"] == d]:
            cash += o["size"] * (1 + o["t"]["ret"])
            open_.remove(o)
        for o in open_:
            c = cl(o["t"]["sym"], d)
            if c:
                o["last"] = c
        eq = cash + sum(o["size"] * o["last"] / o["base"] for o in open_)
        free = slots - len(open_)
        for t in sorted(by_in.get(d, []), key=lambda x: x["rsi"]):
            if free <= 0:
                break
            if any(o["t"]["sym"] == t["sym"] for o in open_) or t["out"] == d:
                continue
            size = min(cash, eq / slots)
            base = cl(t["sym"], d)
            if size <= 0 or not base:
                continue
            cash -= size
            open_.append({"t": t, "size": size, "base": base, "last": base})
            taken.append(t)
            free -= 1
        peak = max(peak, eq)
        dd = max(dd, 1 - eq / peak)
        curve.append((d, round(eq, 2)))
    for o in open_:
        cash += o["size"] * o["last"] / o["base"]
    eq = cash
    years = max(0.5, (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[0])).days / 365.25)
    out = {"trades": len(taken), "win": block(taken).get("win"), "avg": block(taken).get("avg"), "end": round(eq, 2),
           "cagr": round(((eq / equity0) ** (1 / years) - 1) * 100, 1), "maxDD": round(dd * 100, 1),
           "from": days[0], "to": days[-1], "curve": curve[::max(1, len(curve) // 150)] + curve[-1:]}
    spy = data.get("SPY")
    if spy:
        b = [x for x in spy["bars"] if x["d"] >= days[0]]
        if len(b) > 200:
            pk, sd = b[0]["c"], 0.0
            for x in b:
                pk = max(pk, x["c"])
                sd = max(sd, 1 - x["c"] / pk)
            yrs = max(0.5, (dt.date.fromisoformat(b[-1]["d"]) - dt.date.fromisoformat(b[0]["d"])).days / 365.25)
            out["spy"] = {"cagr": round(((b[-1]["c"] / b[0]["c"]) ** (1 / yrs) - 1) * 100, 1), "maxDD": round(sd * 100, 1),
                          "from": b[0]["d"]}
    return out


def backtest(data, spy=None):
    """data: {symbol: {"kind", "bars": [{"d", "o", "h", "l", "c"}, ...]}} with as much history as Yahoo has."""
    every = []
    for sym, x in data.items():
        if len(x["bars"]) > MA + 20:
            every += trades_for(sym, x["kind"], x["bars"])
    out = {"strategy": NAME, "rules": RULE_LINES, "stopPct": STOP * 100, "maxDays": MAX_DAYS, "symbols": len(data),
           "version": VERSION, "targetR": TARGET_R, "stopAtr": STOP_ATR,
           "all": block(every), "kinds": {}, "decades": {}, "exits": {}, "symbolsTop": [], "symbolsWorst": []}
    for k in KIND_NAMES:
        ks = [t for t in every if t["kind"] == k]
        if ks:
            out["kinds"][k] = dict(block(ks), symbols=len(set(t["sym"] for t in ks)),
                                   since2015=block([t for t in ks if t["in"] >= "2015-01-01"]))
    for t in every:
        dec = t["in"][:3] + "0s"
        out["decades"].setdefault(dec, []).append(t)
    out["decades"] = {k: block(v) for k, v in sorted(out["decades"].items())}
    for e in set(t["exit"] for t in every):
        out["exits"][e] = block([t for t in every if t["exit"] == e])
    first = min((t["in"] for t in every), default=None)
    out["firstTrade"] = first
    by_sym = {}
    for t in every:
        by_sym.setdefault(t["sym"], []).append(t)
    rows = sorted(((s, block(v)) for s, v in by_sym.items() if len(v) >= 10), key=lambda r: -r[1]["avg"])
    out["symbolsTop"] = [[s, b["n"], b["win"], b["avg"]] for s, b in rows[:8]]
    out["symbolsWorst"] = [[s, b["n"], b["win"], b["avg"]] for s, b in rows[-8:]]
    if "SPY" in data:
        out["spy"] = block([t for t in every if t["sym"] == "SPY"])
    first_spy = (data.get("SPY") or {}).get("bars", [{}])
    out["portfolio"] = portfolio(data, every, start="1994-01-01")
    out["portfolio2015"] = {k: v for k, v in portfolio(data, every, start="2015-01-01").items() if k != "curve"}
    return out, every


# ---------------------------------------------------------------- live: the morning list and the close check
def prep(closes):
    """From completed daily closes: what's needed to judge today's close with one live price.
    Returns None when there's too little history."""
    if len(closes) < MA + 30:
        return None
    r = rsi_series(closes)
    m = sma_series(closes)
    # Wilder averages as of the last completed close, rebuilt the same way rsi_series does
    g = l = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        up, dn = max(d, 0.0), max(-d, 0.0)
        if i <= N:
            g += up / N
            l += dn / N
        else:
            g = (g * (N - 1) + up) / N
            l = (l * (N - 1) + dn) / N
    i = len(closes) - 1
    return {"prev": closes[-1], "ag": g, "al": l, "r1": r[i], "r2": r[i - 1], "r3": r[i - 2], "r4": r[i - 3],
            "sum199": sum(closes[-(MA - 1):]), "sma": m[i],
            "ySignal": entry_at(closes, r, m, i), "yExit": r[i] is not None and r[i] > EXIT}


def today_rsi(p, price):
    d = price - p["prev"]
    g = (p["ag"] * (N - 1) + max(d, 0.0)) / N
    l = (p["al"] * (N - 1) + max(-d, 0.0)) / N
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)


def live_entry(p, price):
    """(signal, today's RSI, today's 200-day average) if today closed at `price`."""
    rt = today_rsi(p, price)
    sma = (p["sum199"] + price) / MA
    ok = rt < LOW and rt < p["r1"] < p["r2"] < p["r3"] and p["r3"] < PRIOR and price > sma
    return ok, rt, sma


def exit_level(p):
    """The close that would put the 5-day RSI over 50: above prev + 4 x (average loss - average gain)."""
    return p["prev"] + (N - 1) * (p["al"] - p["ag"])


def near(p):
    """Worth checking at today's close: two down days already, from under 60, near or above the 200-day average."""
    if not p or None in (p.get("r1"), p.get("r2"), p.get("r3")):
        return False
    return p["r1"] < p["r2"] < p["r3"] and p["r3"] < PRIOR and p["r1"] < 50 and p["prev"] > 0.97 * (p["sma"] or 0)


def compact(p):
    return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in p.items()}
