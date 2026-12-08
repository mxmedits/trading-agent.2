"""Strategy lab: a research desk that hunts, backtests and tries to kill trading strategies around the clock.

Four agents:
  Scout       proposes a strategy built from blocks (an entry, a trend filter, an exit) that has never been tested,
              steering away from families that its lessons say keep dying.
  Backtester  tests it on its market basket since each symbol's first day (Yahoo daily prices): it acts on a signal at
              the next day's open, pays costs on every buy and sell, and always has a stop.
  Critic      tries to kill it with eight tests. The first test it fails is where it died. Strategies that pass every
              test pass; ones that fail only one of the softer tests are flagged (kept, not traded).
  Forward tester  gives every passed strategy a bot with $10,000 of study money that trades it from now on with real
              prices, and retires bots whose live results fall apart.
Every death feeds the lessons, so the same mistake never costs twice: no strategy is tested twice, and families that
keep dying are tried less and less.

Files: docs/lab.json (what the page shows) and docs/lab_tested.json (every strategy tested, family records).
Runs as its own GitHub workflow (lab.yml) every hour. Paper only: bots never touch the account or a broker.
"""
import datetime as dt
import hashlib
import json
import math
import os
import random
import sys
import time
from collections import deque

import strategies as st

ROOT = os.path.dirname(os.path.abspath(__file__))
DOCS = os.environ.get("LAB_DIR") or os.path.join(ROOT, "docs")
LAB_FILE, TESTED_FILE, STATE_FILE = "lab.json", "lab_tested.json", "state.json"
BUDGET_S = float(os.environ.get("LAB_BUDGET_S", 420))       # research time per run
MAX_PER_RUN = int(os.environ.get("LAB_MAX", 160))
BOT_CASH = 10000.0
KEEP_LOG, KEEP_TRADES = 80, 120

GROUPS = {
    "us_index": ("US index ETFs", "etf", ["SPY", "QQQ", "IWM", "DIA"]),
    "us_sector": ("US sector ETFs", "etf", ["XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "XLB"]),
    "us_stocks": ("Large US stocks", "stock", ["AAPL", "MSFT", "AMZN", "GOOGL", "NVDA", "JPM", "XOM", "JNJ", "PG", "KO", "WMT", "HD"]),
    "crypto": ("Crypto", "crypto", ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "ADA-USD", "DOGE-USD"]),
    "real_assets": ("Gold, oil and bonds", "etf", ["GLD", "SLV", "USO", "TLT", "IEF"]),
    "canada": ("Canadian stocks and ETFs", "tsx", ["XIU.TO", "RY.TO", "TD.TO", "ENB.TO", "CNR.TO", "SU.TO"]),
}

# building blocks: name -> list of parameter value lists
ENTRIES = {"rsi_low": [[2, 3, 5, 14], [5, 10, 15, 20, 25, 30]], "down_days": [[2, 3, 4, 5]], "n_low": [[5, 10, 20]],
           "ibs_low": [[0.1, 0.2, 0.3]], "boll_low": [[1.5, 2.0, 2.5]], "gap_down": [],
           "breakout": [[20, 50, 100, 200]], "ma_cross": [[10, 20, 50]], "roc_up": [[20, 60, 120]], "nr7": []}
FILTERS = {"none": [], "above_sma": [[50, 100, 200]]}
EXITS = {"hold": [[1, 2, 3, 5, 10, 20]], "rsi_high": [[2, 5], [50, 65, 80]], "prev_high": [], "above_ma": [[5, 10]],
         "trail": [[5, 10, 20]], "atr": [[1.5, 2.0, 3.0], [1.0, 2.0, 3.0]]}
DIP = {"rsi_low", "down_days", "n_low", "ibs_low", "boll_low", "gap_down"}
QUICK_EXITS = {"rsi_high", "prev_high", "above_ma", "atr"}
MAX_DAYS = {"rsi_high": 20, "prev_high": 10, "above_ma": 20, "trail": 120, "atr": 20}

TESTS = [("few_trades", "Too few trades", True), ("loses", "Loses money after costs", True),
         ("luck", "Could be luck", True), ("out_of_sample", "Fails on the years it wasn't built on", True),
         ("one_market", "Works on too few markets", True), ("costs", "Dies if costs double", False),
         ("buy_and_hold", "Buy and hold does better", False), ("fragile", "Breaks when settings move a notch", False)]
TEST_NAMES = {k: n for k, n, _ in TESTS}


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def stamp(t=None):
    return (t or now_utc()).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- data and indicators
class Sym:
    def __init__(self, ysym, kind, bars):
        self.ysym, self.kind = ysym, kind
        self.d = [b["d"] for b in bars]
        self.o = [b["o"] for b in bars]
        self.h = [b["h"] for b in bars]
        self.l = [b["l"] for b in bars]
        self.c = [b["c"] for b in bars]
        self.n = len(bars)
        self._m = {}
        self.year = 365 if kind == "crypto" else 252

    def ind(self, name, *a):
        k = (name,) + a
        if k not in self._m:
            self._m[k] = getattr(self, "_" + name)(*a)
        return self._m[k]

    def _rsi(self, n):
        return st.rsi_series(self.c, n)

    def _sma(self, n):
        return st.sma_series(self.c, n)

    def _sd(self, n):
        m, out = self.ind("sma", n), [None] * self.n
        for i in range(n - 1, self.n):
            w = self.c[i - n + 1:i + 1]
            out[i] = math.sqrt(sum((x - m[i]) ** 2 for x in w) / n)
        return out

    def _atr(self):
        return st.atr_series([{"h": h, "l": l, "c": c} for h, l, c in zip(self.h, self.l, self.c)])

    def _roll(self, src, n, big):
        out, q = [None] * self.n, deque()
        for i, x in enumerate(src):
            while q and ((src[q[-1]] <= x) if big else (src[q[-1]] >= x)):
                q.pop()
            q.append(i)
            if q[0] <= i - n:
                q.popleft()
            if i >= n - 1:
                out[i] = src[q[0]]
        return out

    def _hh(self, n):
        return self._roll(self.c, n, True)

    def _ll(self, n):
        return self._roll(self.c, n, False)

    def _lowlow(self, n):
        return self._roll(self.l, n, False)

    def _bh(self, start):
        return curve_stats([self.c[i] / self.c[i - 1] - 1 for i in range(start, self.n)], self.year)

    def _rng7(self):
        r = [h - l for h, l in zip(self.h, self.l)]
        return self._roll(r, 7, False)


def complete_bars(bars, kind, now=None):
    """Drop today's bar while it is still forming."""
    if not bars:
        return bars
    now = now or now_utc()
    if kind == "crypto":
        today = now.date().isoformat()
    else:
        ny = now - dt.timedelta(hours=5)                     # Eastern time, close enough for a 16:30 cut-off
        today = ny.date().isoformat()
        if ny.hour * 60 + ny.minute >= 16 * 60 + 30:
            today = (ny.date() + dt.timedelta(days=1)).isoformat()
    return [b for b in bars if b["d"] < today]


def load_market(log=print):
    syms = {}
    for g, (_, kind, tickers) in GROUPS.items():
        for t in tickers:
            if t in syms:
                continue
            try:
                bars = complete_bars(st.history(t, kind == "crypto"), kind)
            except Exception as e:   # noqa: BLE001
                log("No prices for %s: %s" % (t, e))
                bars = []
            if len(bars) > 300:
                syms[t] = Sym(t, kind, bars)
    return syms


# ---------------------------------------------------------------- strategies as data
def spec_id(spec):
    return "L-" + hashlib.sha1(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:7]


def family(spec):
    return "%s|%s|%s" % (spec["g"], spec["e"][0], spec["x"][0])


def lookback(spec):
    e, f, x = spec["e"], spec["f"], spec["x"]
    lb = 30
    for blk in (e, f, x):
        for p in blk[1:]:
            if isinstance(p, int) and p > lb:
                lb = p
    return lb + 25


def entry_ok(s, spec, i):
    t, p = spec["e"][0], spec["e"][1:]
    c, h, l, o = s.c, s.h, s.l, s.o
    if t == "rsi_low":
        r = s.ind("rsi", p[0])[i]
        return r is not None and r < p[1]
    if t == "down_days":
        return i > p[0] and all(c[i - k] < c[i - k - 1] for k in range(p[0]))
    if t == "n_low":
        v = s.ind("ll", p[0])[i]
        return v is not None and c[i] <= v
    if t == "ibs_low":
        return h[i] > l[i] and (c[i] - l[i]) / (h[i] - l[i]) < p[0]
    if t == "boll_low":
        m, sd = s.ind("sma", 20)[i], s.ind("sd", 20)[i]
        return m is not None and sd is not None and c[i] < m - p[0] * sd
    if t == "gap_down":
        return i > 0 and o[i] < l[i - 1]
    if t == "breakout":
        v = s.ind("hh", p[0])[i]
        return v is not None and c[i] >= v
    if t == "ma_cross":
        m = s.ind("sma", p[0])
        return i > 0 and m[i] is not None and m[i - 1] is not None and c[i] > m[i] and c[i - 1] <= m[i - 1]
    if t == "roc_up":
        n = p[0]
        return i > n and c[i] > c[i - n] and c[i - 1] <= c[i - 1 - n]
    if t == "nr7":
        v = s.ind("rng7")[i]
        return v is not None and h[i] - l[i] <= v and c[i] > (h[i] + l[i]) / 2
    return False


def filter_ok(s, spec, i):
    t = spec["f"][0]
    if t == "above_sma":
        m = s.ind("sma", spec["f"][1])[i]
        return m is not None and s.c[i] > m
    return True


def exit_now(s, spec, i, held):
    t, p = spec["x"][0], spec["x"][1:]
    if t == "hold":
        return held >= p[0]
    if held >= MAX_DAYS[t]:
        return True
    c = s.c
    if t == "rsi_high":
        r = s.ind("rsi", p[0])[i]
        return r is not None and r > p[1]
    if t == "prev_high":
        return i > 0 and c[i] > s.h[i - 1]
    if t == "above_ma":
        m = s.ind("sma", p[0])[i]
        return m is not None and c[i] > m
    if t == "trail":
        v = s.ind("lowlow", p[0])[i - 1] if i > 0 else None
        return v is not None and c[i] < v
    return False                       # atr: only its stop, target and time limit


def levels(s, spec, i, px):
    """(stop, target) for a buy filled at px after a signal on bar i."""
    a = s.ind("atr")[i] or 0
    if spec["x"][0] == "atr":
        k, r = spec["x"][1], spec["x"][2]
        dist = k * a if a else 0.1 * px
        return px - dist, px + r * dist
    dist = min(3 * a, 0.15 * px) if a else 0.15 * px
    return px - dist, None


def backtest_sym(s, spec, cost):
    """Trades and daily returns for one symbol. Signals at the close, fills at the next open."""
    start = max(lookback(spec), 205 if spec["f"][0] == "above_sma" else 0)
    if s.n < start + 60:
        return None
    trades, rets = [], []
    pos = None            # [entry index, entry px, stop, target]
    pend_in = pend_out = False
    sig_i = None
    for i in range(start, s.n):
        o, h, l, c = s.o[i], s.h[i], s.l[i], s.c[i]
        r = 0.0
        if pend_out and pos:
            px = o * (1 - cost)
            r += (px / s.c[i - 1]) - 1
            trades.append((pos[0], i, px / pos[1] - 1))
            pos, pend_out = None, False
        if pend_in and not pos:
            fill = o * (1 + cost)
            stop, tgt = levels(s, spec, sig_i, o)
            pos = [i, fill, stop, tgt]
            pend_in = False
            prev = fill
        else:
            prev = s.c[i - 1]
        if pos:
            ex = None
            if l <= pos[2]:
                ex = min(o, pos[2]) if pos[0] != i else pos[2]
            elif pos[3] is not None and h >= pos[3]:
                ex = max(o, pos[3]) if pos[0] != i else pos[3]
            if ex is not None:
                px = ex * (1 - cost)
                r = (1 + r) * (px / prev) - 1
                trades.append((pos[0], i, px / pos[1] - 1))
                pos = None
            else:
                r = (1 + r) * (c / prev) - 1
                if exit_now(s, spec, i, i - pos[0] + 1):
                    pend_out = True
        if not pos and not pend_in and i < s.n - 1:
            if entry_ok(s, spec, i) and filter_ok(s, spec, i):
                pend_in, sig_i = True, i
        rets.append(r)
    return {"trades": trades, "rets": rets, "start": start}


def stats_of(rets_list):
    n = len(rets_list)
    if not n:
        return {"n": 0, "pf": 0.0, "avg": 0.0, "t": 0.0, "win": 0.0}
    pos = sum(x for x in rets_list if x > 0)
    neg = -sum(x for x in rets_list if x < 0)
    mu = sum(rets_list) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in rets_list) / (n - 1)) if n > 1 else 0
    return {"n": n, "pf": round(pos / neg, 3) if neg > 0 else (9.99 if pos > 0 else 0.0), "avg": mu,
            "t": mu / (sd / math.sqrt(n)) if sd > 0 else 0.0, "win": sum(1 for x in rets_list if x > 0) / n}


def curve_stats(rets, year):
    if not rets:
        return 0.0, 0.0, 0.0
    eq, pk, mdd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= 1 + r
        pk = max(pk, eq)
        mdd = min(mdd, eq / pk - 1)
    yrs = len(rets) / year
    mu = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - mu) ** 2 for x in rets) / len(rets))
    return (eq ** (1 / yrs) - 1 if eq > 0 and yrs > 0 else -1.0), (mu / sd * math.sqrt(year) if sd else 0.0), mdd


def evaluate(spec, syms, cost_mult=1.0, detail=False):
    g = GROUPS[spec["g"]]
    cost = st.COST.get(g[1], 0.001) * cost_mult
    pooled, first, second, per = [], [], [], {}
    for t in g[2]:
        s = syms.get(t)
        if not s:
            continue
        res = backtest_sym(s, spec, cost)
        if not res:
            continue
        rr = [x[2] for x in res["trades"]]
        pooled += rr
        cut = res["start"] + int((s.n - res["start"]) * 0.6)
        first += [x[2] for x in res["trades"] if x[0] < cut]
        second += [x[2] for x in res["trades"] if x[0] >= cut]
        if detail:
            cg, sh, dd = curve_stats(res["rets"], s.year)
            bcg, bsh, bdd = s.ind("bh", res["start"])
            ps = stats_of(rr)
            per[t] = {"n": ps["n"], "pf": ps["pf"], "win": round(ps["win"], 3), "cagr": round(cg, 4), "sharpe": round(sh, 2),
                      "drop": round(dd, 3), "bh_cagr": round(bcg, 4), "bh_sharpe": round(bsh, 2), "bh_drop": round(bdd, 3),
                      "from": s.d[res["start"]], "in_market": round(sum(1 for r in res["rets"] if r != 0) / max(1, len(res["rets"])), 3)}
    return {"all": stats_of(pooled), "first": stats_of(first), "second": stats_of(second), "per": per}


def neighbours(spec):
    out = []
    for key, table in (("e", ENTRIES), ("f", FILTERS), ("x", EXITS)):
        blk = spec[key]
        vals = table[blk[0]]
        for j, choices in enumerate(vals):
            cur = blk[1 + j]
            if cur not in choices:
                continue
            k = choices.index(cur)
            for kk in (k - 1, k + 1):
                if 0 <= kk < len(choices):
                    nb = json.loads(json.dumps(spec))
                    nb[key][1 + j] = choices[kk]
                    out.append(nb)
    return out


def critic(spec, syms):
    """Try to kill the strategy. Returns (verdict, cause, numbers)."""
    ev = evaluate(spec, syms, detail=True)
    a, f1, f2 = ev["all"], ev["first"], ev["second"]
    num = {"n": a["n"], "pf": a["pf"], "avg": round(a["avg"], 5), "t": round(a["t"], 2), "win": round(a["win"], 3),
           "pf_first": f1["pf"], "pf_second": f2["pf"], "n_first": f1["n"], "n_second": f2["n"], "per": ev["per"]}
    soft = []
    if a["n"] < 30:
        return "dead", "few_trades", num
    if a["pf"] < 1.1 or a["avg"] <= 0:
        return "dead", "loses", num
    if a["t"] < 2.0:
        return "dead", "luck", num
    if a["t"] < 2.5:
        soft.append("luck")
    if f1["n"] < 10 or f2["n"] < 10 or f1["pf"] < 1.0 or f2["pf"] < 1.0:
        return "dead", "out_of_sample", num
    markets = [p for p in ev["per"].values() if p["n"] >= 5]
    num["markets_ok"] = round(sum(1 for p in markets if p["pf"] > 1.0) / len(markets), 2) if markets else 0
    if not markets or num["markets_ok"] < 0.6:
        return "dead", "one_market", num
    dbl = evaluate(spec, syms, cost_mult=2.0)["all"]
    num["pf_double_costs"] = dbl["pf"]
    if dbl["pf"] < 1.0:
        soft.append("costs")
    beats = [p for p in ev["per"].values() if p["n"] >= 5]
    num["beats_hold"] = round(sum(1 for p in beats if p["sharpe"] >= p["bh_sharpe"]) / len(beats), 2) if beats else 0
    if num["beats_hold"] < 0.5:
        soft.append("buy_and_hold")
    if len(soft) < 2:
        nbs = neighbours(spec)
        good = sum(1 for nb in nbs if evaluate(nb, syms)["all"]["pf"] > 1.1)
        num["neighbours_ok"] = round(good / len(nbs), 2) if nbs else 1.0
        if nbs and num["neighbours_ok"] < 0.6:
            soft.append("fragile")
    num["soft"] = soft
    order = [k for k, _, _ in TESTS]
    soft.sort(key=order.index)
    if not soft:
        return "passed", None, num
    if len(soft) == 1:
        return "flagged", soft[0], num
    return "dead", soft[0], num


# ---------------------------------------------------------------- plain words
def _n(x):
    return ("%g" % x)


def describe(spec):
    e, f, x = spec["e"], spec["f"], spec["x"]
    t, p = e[0], e[1:]
    ent = {"rsi_low": lambda: "the %s-day RSI closes under %s" % (p[0], _n(p[1])) if p else "",
           "down_days": lambda: "the price has closed lower %s days in a row" % p[0],
           "n_low": lambda: "the close is the lowest of the last %s days" % p[0],
           "ibs_low": lambda: "the close is in the bottom %d%% of the day's range" % round(p[0] * 100),
           "boll_low": lambda: "the close is %s standard deviations under its 20-day average" % _n(p[0]),
           "gap_down": lambda: "the day opened below the previous day's low",
           "breakout": lambda: "the close is the highest of the last %s days" % p[0],
           "ma_cross": lambda: "the close crosses above its %s-day average" % p[0],
           "roc_up": lambda: "the price turns higher than %s days ago" % p[0],
           "nr7": lambda: "the day's range is the narrowest in 7 days and it closes in the top half"}[t]()
    lines = ["Buy at the next open when " + ent]
    if f[0] == "above_sma":
        lines.append("only while the price is above its %s-day average" % f[1])
    xt, xp = x[0], x[1:]
    if xt == "hold":
        lines.append("Sell at the open %s day%s later" % (xp[0], "" if xp[0] == 1 else "s"))
    elif xt == "rsi_high":
        lines.append("Sell at the next open after the %s-day RSI closes over %s (or after %d days)" % (xp[0], _n(xp[1]), MAX_DAYS[xt]))
    elif xt == "prev_high":
        lines.append("Sell at the next open after a close above the previous day's high (or after %d days)" % MAX_DAYS[xt])
    elif xt == "above_ma":
        lines.append("Sell at the next open after a close above the %s-day average (or after %d days)" % (xp[0], MAX_DAYS[xt]))
    elif xt == "trail":
        lines.append("Sell at the next open after a close below the lowest low of the last %s days" % xp[0])
    elif xt == "atr":
        lines.append("Stop %s daily ranges under the entry, take profit at %s times that, or sell after %d days" % (_n(xp[0]), _n(xp[1]), MAX_DAYS[xt]))
    if xt != "atr":
        lines.append("Safety stop 3 daily ranges under the entry (never more than 15%)")
    return lines


def short_name(spec):
    e, x = spec["e"], spec["x"]
    ent = {"rsi_low": "RSI(%s) under %s", "down_days": "%s down days", "n_low": "%s-day low", "ibs_low": "close in bottom %s",
           "boll_low": "%s SD band dip", "gap_down": "gap down", "breakout": "%s-day high", "ma_cross": "cross over %s-day avg",
           "roc_up": "%s-day momentum turn", "nr7": "NR7"}[e[0]]
    try:
        ent = ent % tuple(_n(v) for v in e[1:])
    except TypeError:
        pass
    ex = {"hold": "hold %s days", "rsi_high": "out on RSI(%s) over %s", "prev_high": "out above prior high", "above_ma": "out above %s-day avg",
          "trail": "trail %s-day low", "atr": "stop %s ATR, %sR target"}[x[0]]
    try:
        ex = ex % tuple(_n(v) for v in x[1:])
    except TypeError:
        pass
    filt = ", above %s-day avg" % spec["f"][1] if spec["f"][0] == "above_sma" else ""
    return "Buy %s%s, %s" % (ent, filt, ex)


# ---------------------------------------------------------------- the scout
def all_params(table, name):
    vals = table[name]
    if not vals:
        return [[]]
    out = [[]]
    for choices in vals:
        out = [o + [c] for o in out for c in choices]
    return out


def propose(tested, fams, rng, banned_groups=()):
    """Pick an untested strategy. Families are weighted by how they have done; ones the lessons gave up on rarely."""
    weights = []
    for g in GROUPS:
        if g in banned_groups:
            continue
        for e in ENTRIES:
            for x in EXITS:
                key = "%s|%s|%s" % (g, e, x)
                fs = fams.get(key, {})
                if fs.get("full"):
                    continue
                n, good = fs.get("t", 0), fs.get("p", 0) + 0.5 * fs.get("f", 0)
                w = (good + 1) / (n + 3)
                if (e in DIP) != (x in QUICK_EXITS | {"hold"}):
                    w *= 0.6                        # a dip buy with a slow exit, or a breakout with a quick one
                if n >= 12 and good == 0:
                    w *= 0.15                       # lesson learned: this family keeps dying
                weights.append((w, g, e, x))
    rng.shuffle(weights)
    for _ in range(40):
        tot = sum(w for w, *_ in weights)
        if not tot:
            return None
        pick, acc = rng.random() * tot, 0.0
        for w, g, e, x in weights:
            acc += w
            if acc >= pick:
                break
        cands = []
        for ep in all_params(ENTRIES, e):
            for ft in FILTERS:
                for fp in all_params(FILTERS, ft):
                    for xp in all_params(EXITS, x):
                        spec = {"g": g, "e": [e] + ep, "f": [ft] + fp, "x": [x] + xp}
                        if spec_id(spec) not in tested:
                            cands.append(spec)
        if cands:
            return rng.choice(cands)
        fams.setdefault("%s|%s|%s" % (g, e, x), {})["full"] = True
        weights = [w for w in weights if (w[1], w[2], w[3]) != (g, e, x)]
    return None


# ---------------------------------------------------------------- lessons
def update_lessons(lab, fams, spec, verdict, cause):
    key = family(spec)
    fs = fams.setdefault(key, {"t": 0, "p": 0, "f": 0, "k": {}})
    fs["t"] += 1
    if verdict == "passed":
        fs["p"] += 1
    elif verdict == "flagged":
        fs["f"] += 1
    if cause:
        fs["k"][cause] = fs["k"].get(cause, 0) + 1
    g, e, x = key.split("|")
    if fs["t"] >= 12 and fs["p"] + fs["f"] == 0 and not fs.get("lesson"):
        top = max(fs["k"].items(), key=lambda kv: kv[1])
        text = "%s: buying on %s and selling on %s died %d of %d times, mostly at \"%s\". Tried far less from now on." % (
            GROUPS[g][0], ENTRY_WORDS[e], EXIT_WORDS[x], fs["t"], fs["t"], TEST_NAMES[top[0]].lower())
        fs["lesson"] = stamp()
        lab["lessons"].insert(0, {"at": stamp(), "text": text, "family": key})
        lab["lessons"] = lab["lessons"][:60]
    if verdict == "passed" and fs["p"] == 1:
        text = "%s: buying on %s and selling on %s produced a survivor. The scout will look harder there." % (
            GROUPS[g][0], ENTRY_WORDS[e], EXIT_WORDS[x])
        lab["lessons"].insert(0, {"at": stamp(), "text": text, "family": key, "good": True})


ENTRY_WORDS = {"rsi_low": "RSI dips", "down_days": "down streaks", "n_low": "new short-term lows", "ibs_low": "closes near the day's low",
               "boll_low": "band dips", "gap_down": "gap downs", "breakout": "new highs", "ma_cross": "average crossovers",
               "roc_up": "momentum turns", "nr7": "quiet days"}
EXIT_WORDS = {"hold": "a fixed number of days", "rsi_high": "an RSI bounce", "prev_high": "a close above the prior high",
              "above_ma": "a close above a short average", "trail": "a trailing low", "atr": "a range-based stop and target"}


# ---------------------------------------------------------------- forward-test bots
def new_bot(spec, sid, syms):
    last = {}
    for t in GROUPS[spec["g"]][2]:
        s = syms.get(t)
        if s:
            last[t] = s.d[-2] if s.n > 1 else s.d[-1]      # the latest completed day is read on the first step
    return {"id": sid, "name": short_name(spec), "spec": spec, "group": spec["g"], "start": stamp(), "cash": BOT_CASH,
            "equity": BOT_CASH, "pos": {}, "pend": {}, "last": last, "trades": [], "n": 0, "wins": 0, "gain": 0.0,
            "loss": 0.0, "curve": [], "status": "trading"}


def step_bot(bot, syms, on=True):
    """Feed the bot every completed day it hasn't seen yet. Signals at the close, fills at the next open."""
    spec = bot["spec"]
    g = GROUPS[spec["g"]]
    cost = st.COST.get(g[1], 0.001)
    tickers = [t for t in g[2] if t in syms]
    events = []
    for t in tickers:
        s = syms[t]
        last = bot["last"].get(t, s.d[-2] if s.n > 1 else "")
        for i in range(s.n):
            if s.d[i] <= last:
                continue
            o, h, l, c = s.o[i], s.h[i], s.l[i], s.c[i]
            pend = bot["pend"].pop(t, None)
            p = bot["pos"].get(t)
            if pend and pend["do"] == "sell" and p:
                cash = p["units"] * o * (1 - cost)
                bot["cash"] += cash
                events.append(close_trade(bot, t, p, o * (1 - cost), s.d[i], pend.get("why", "exit rule")))
                p = None
            if pend and pend["do"] == "buy" and not p and on:
                eq = bot["equity"]
                size = min(eq / len(tickers), bot["cash"])
                if size > 50:
                    fill = o * (1 + cost)
                    stop, tgt = pend["stop_dist"], pend.get("tgt_mult")
                    p = {"d": s.d[i], "px": fill, "units": size / fill, "stop": o - stop,
                         "tgt": (o + tgt * stop) if tgt else None, "i0": i, "held": 0, "last": c}
                    bot["cash"] -= size
                    bot["pos"][t] = p
                    events.append("%s bought %s at %.4g" % (bot["id"], t, fill))
            if p:
                p["held"] += 1
                ex = None
                if l <= p["stop"]:
                    ex = (min(o, p["stop"]) if p["d"] != s.d[i] else p["stop"], "stop")
                elif p["tgt"] is not None and h >= p["tgt"]:
                    ex = (max(o, p["tgt"]) if p["d"] != s.d[i] else p["tgt"], "take profit")
                if ex:
                    bot["cash"] += p["units"] * ex[0] * (1 - cost)
                    events.append(close_trade(bot, t, p, ex[0] * (1 - cost), s.d[i], ex[1]))
                    p = None
                else:
                    p["last"] = c
                    if not on:
                        bot["pend"][t] = {"do": "sell", "why": "bot switched off", "signal": s.d[i]}
                    elif exit_now(s, spec, i, p["held"]):
                        bot["pend"][t] = {"do": "sell", "why": "exit rule", "signal": s.d[i]}
            if not p and on and i < s.n and entry_ok(s, spec, i) and filter_ok(s, spec, i) and t not in bot["pend"]:
                a = s.ind("atr")[i] or 0
                if spec["x"][0] == "atr":
                    dist, mult = (spec["x"][1] * a if a else 0.1 * c), spec["x"][2]
                else:
                    dist, mult = (min(3 * a, 0.15 * c) if a else 0.15 * c), None
                bot["pend"][t] = {"do": "buy", "stop_dist": dist, "stop_pct": round(dist / c, 5), "tgt_mult": mult, "signal": s.d[i]}
            bot["last"][t] = s.d[i]
    bot["equity"] = bot["cash"] + sum(p["units"] * p["last"] for p in bot["pos"].values())
    day = max(bot["last"].values()) if bot["last"] else stamp()[:10]
    if not bot["curve"] or bot["curve"][-1][0] != day:
        bot["curve"].append([day, round(bot["equity"], 2)])
    else:
        bot["curve"][-1][1] = round(bot["equity"], 2)
    bot["curve"] = bot["curve"][-400:]
    return events


def close_trade(bot, t, p, px_net, day, why):
    r = px_net / p["px"] - 1
    pnl = p["units"] * (px_net - p["px"])
    bot["pos"].pop(t, None)
    bot["n"] += 1
    bot["wins"] += r > 0
    if pnl > 0:
        bot["gain"] += pnl
    else:
        bot["loss"] -= pnl
    bot["trades"].insert(0, {"sym": t, "in": p["d"], "out": day, "ret": round(r, 4), "pnl": round(pnl, 2), "why": why})
    bot["trades"] = bot["trades"][:KEEP_TRADES]
    return "%s sold %s: %+.1f%% (%s)" % (bot["id"], t, r * 100, why)


PROVE_N, PROVE_PF = 30, 1.2


def check_proven(bot):
    """A bot that has made money over 30+ live trades with a profit factor of 1.2 or more has proved itself."""
    if bot["status"] != "trading" or bot.get("proven"):
        return None
    pf = bot["gain"] / bot["loss"] if bot["loss"] > 0 else (9.99 if bot["gain"] > 0 else 0)
    if bot["n"] >= PROVE_N and pf >= PROVE_PF and bot["equity"] > BOT_CASH:
        bot["proven"] = stamp()
        return "%s proved itself live: %d trades, profit factor %.2f, $%s. It may now trade the account." % (
            bot["id"], bot["n"], pf, format(round(bot["equity"]), ","))
    return None


def account_orders(lab):
    """Orders from proven bots for the account: the agent acts on them through its own checks (agent.lab_account)."""
    orders, proven, retired = [], [], []
    for bot in lab["bots"]:
        if bot["status"] == "retired":
            retired.append(bot["id"])
            continue
        if not bot.get("proven"):
            continue
        proven.append(bot["id"])
        kind = GROUPS[bot["group"]][1]
        for t, o in bot["pend"].items():
            orders.append({"id": bot["id"], "name": bot["name"], "sym": t, "kind": kind, "do": o["do"], "signal": o.get("signal"),
                           "stopPct": o.get("stop_pct"), "tgtMult": o.get("tgt_mult"), "why": o.get("why", "")})
    return {"orders": orders, "proven": proven, "retired": retired, "updated": stamp(), "rules": {"trades": PROVE_N, "pf": PROVE_PF}}


# ---------------------------------------------------------------- market mood, checked every morning
MOOD_EXTRA = ["^VIX", "^VIX9D", "HYG", "UUP", "^TNX"]


def market_mood(syms, prev=None, log=print):
    def closes(t, crypto=False):
        s = syms.get(t)
        if s:
            return s.d, s.c
        try:
            bars = complete_bars(st.history(t, crypto), "crypto" if crypto else "etf")
        except Exception as e:   # noqa: BLE001
            log("Mood: no prices for %s (%s)" % (t, e))
            return [], []
        return [b["d"] for b in bars], [b["c"] for b in bars]

    def sma(x, n):
        return sum(x[-n:]) / n if len(x) >= n else None

    sig = []

    def add(name, reading, value, why):
        sig.append({"name": name, "reading": reading, "value": value, "why": why})

    d, spy = closes("SPY")
    if spy:
        m50, m200 = sma(spy, 50), sma(spy, 200)
        r = "bullish" if spy[-1] > m50 and spy[-1] > m200 else "bearish" if spy[-1] < m200 else "neutral"
        add("Stock trend", r, "S&P 500 %+.1f%% vs its 200-day average" % ((spy[-1] / m200 - 1) * 100),
            {"bullish": "Above its 50- and 200-day averages", "bearish": "Below its 200-day average", "neutral": "Between its averages"}[r])
    _, vix = closes("^VIX")
    if vix:
        v = vix[-1]
        r = "bullish" if v < 16 else "bearish" if v > 22 else "neutral"
        add("Fear (VIX)", r, "%.1f" % v, "Calm" if v < 16 else "Panic" if v > 30 else "Nervous" if v > 22 else "Normal")
    _, v9 = closes("^VIX9D")
    if vix and v9:
        ratio = v9[-1] / vix[-1]
        r = "bearish" if ratio > 1.05 else "bullish" if ratio < 0.92 else "neutral"
        add("Fear curve", r, "%.2f" % ratio, "Short-term fear above longer-term: stress now" if r == "bearish" else
            "Short-term fear well below longer-term" if r == "bullish" else "Normal shape")
    dh, hyg = closes("HYG")
    di, ief = closes("IEF")
    if hyg and ief:
        ie = dict(zip(di, ief))
        rat = [h / ie[x] for x, h in zip(dh, hyg) if x in ie]
        if len(rat) > 50:
            dev = rat[-1] / (sum(rat[-50:]) / 50) - 1
            r = "bullish" if dev > 0.005 else "bearish" if dev < -0.01 else "neutral"
            add("Credit", r, "%+.1f%% vs 50-day" % (dev * 100), "Junk bonds beating Treasuries: lenders relaxed" if r == "bullish" else
                "Junk bonds lagging Treasuries: lenders nervous" if r == "bearish" else "Steady")
    secs = GROUPS["us_sector"][2]
    above = [1 if syms[t].c[-1] > sum(syms[t].c[-50:]) / 50 else 0 for t in secs if t in syms and syms[t].n > 50]
    if above:
        share = sum(above) / len(above)
        r = "bullish" if share >= 0.7 else "bearish" if share <= 0.3 else "neutral"
        add("Breadth", r, "%d of %d sectors above their 50-day" % (sum(above), len(above)), "Most of the market is rising" if r == "bullish" else
            "Most of the market is falling" if r == "bearish" else "Mixed")
    _, uup = closes("UUP")
    if len(uup) > 21:
        ch = uup[-1] / uup[-21] - 1
        r = "bearish" if ch > 0.02 else "bullish" if ch < -0.02 else "neutral"
        add("Dollar", r, "%+.1f%% in a month" % (ch * 100), "A fast-rising dollar drains liquidity" if r == "bearish" else
            "A falling dollar eases money worldwide" if r == "bullish" else "Steady")
    _, tnx = closes("^TNX")
    if len(tnx) > 21:
        ch = tnx[-1] - tnx[-21]
        r = "bearish" if ch > 0.25 else "bullish" if ch < -0.25 else "neutral"
        add("Rates", r, "10-year %.2f%% (%+.2f in a month)" % (tnx[-1], ch), "Yields jumping" if r == "bearish" else
            "Yields falling" if r == "bullish" else "Steady")
    _, btc = closes("BTC-USD", True)
    if btc:
        m50, m200 = sma(btc, 50), sma(btc, 200)
        r = "bullish" if btc[-1] > m50 and btc[-1] > m200 else "bearish" if btc[-1] < m200 else "neutral"
        add("Bitcoin trend", r, "%+.1f%% vs its 200-day" % ((btc[-1] / m200 - 1) * 100), "Crypto risk appetite " + {"bullish": "strong", "bearish": "weak", "neutral": "mixed"}[r])
    _, gld = closes("GLD")
    if len(gld) > 21 and spy:
        g = gld[-1] / gld[-21] - 1
        r = "bearish" if g > 0.04 and spy[-1] < sma(spy, 50) else "neutral"
        add("Gold", r, "%+.1f%% in a month" % (g * 100), "Money running to safety" if r == "bearish" else "No rush to safety")
    score = sum(1 if x["reading"] == "bullish" else -1 if x["reading"] == "bearish" else 0 for x in sig)
    rd = {x["name"]: x["reading"] for x in sig}
    if score >= 4:
        regime, line = "Risk-on", "Trends up, fear low, credit healthy."
    elif score >= 1:
        regime, line = "Calm", "More signals green than red."
    elif score >= -1:
        regime, line = "Thin ice", "Mixed signals: trends are fragile."
    elif score >= -3:
        regime, line = "Risk-off", "Most signals point down."
    else:
        regime, line = "Stress", "Fear, falling trends and nervous credit together. Lab strategies open no new account trades."
    if all(rd.get(k) == "bearish" for k in ("Dollar", "Rates", "Credit")) and score <= 0:
        regime, line = "Liquidity squeeze", "Dollar and yields up while credit weakens: money is getting tight."
    ny = now_utc() - dt.timedelta(hours=5)
    hist = list((prev or {}).get("history") or [])
    day = ny.date().isoformat()
    hist = [h for h in hist if h[0] != day] + [[day, score, regime]]
    return {"day": day, "at": stamp(), "score": score, "regime": regime, "line": line, "signals": sig, "history": hist[-90:]}


def review_bot(bot):
    """The critic keeps watching survivors: after 20 live trades a bot losing badly is retired."""
    if bot["status"] != "trading" or bot["n"] < 20:
        return None
    pf = bot["gain"] / bot["loss"] if bot["loss"] > 0 else 9.99
    if pf < 0.8 or bot["equity"] < 0.7 * BOT_CASH:
        bot["status"] = "retired"
        return "%s retired after %d live trades (profit factor %.2f, $%s)" % (bot["id"], bot["n"], pf, format(round(bot["equity"]), ","))
    return None


# ---------------------------------------------------------------- the run
def load_json(name, default):
    p = os.path.join(DOCS, name)
    try:
        return json.load(open(p))
    except (OSError, ValueError):
        return default


def save_json(name, obj, compact=False):
    p = os.path.join(DOCS, name)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":") if compact else (",", ": "), indent=None if compact else 1, default=str)
    os.replace(tmp, p)


def fresh_lab():
    return {"version": 1, "started": stamp(), "updated": None, "funnel": {"tested": 0, "dead": 0, "flagged": 0, "passed": 0},
            "deaths": {k: 0 for k, _, _ in TESTS}, "agents": {a: {"done": 0, "last": None} for a in ("scout", "backtester", "critic", "forward")},
            "flags": {}, "passed": [], "flagged": [], "lessons": [], "log": [], "bots": [], "runs": 0,
            "tests": [{"key": k, "name": n, "hard": h} for k, n, h in TESTS],
            "groups": {g: {"name": v[0], "symbols": v[2]} for g, v in GROUPS.items()}}


def run(seed=None, log=print):
    t0 = time.time()
    lab = load_json(LAB_FILE, None) or fresh_lab()
    reg = load_json(TESTED_FILE, None) or {"tested": {}, "families": {}}
    state = load_json(STATE_FILE, {})
    settings = (state or {}).get("settings") or {}
    research_on = settings.get("lab", True)
    lab["runs"] = lab.get("runs", 0) + 1
    if "flags" not in lab:                       # flagged counts by the test that flagged them
        lab["flags"] = {}
        for v in reg["tested"].values():
            if v[0] == "f" and v[1]:
                lab["flags"][v[1]] = lab["flags"].get(v[1], 0) + 1
    rng = random.Random(seed if seed is not None else time.time())

    def note(agent, text):
        lab["log"].insert(0, {"at": stamp(), "agent": agent, "text": text})
        lab["log"] = lab["log"][:KEEP_LOG]
        log("[%s] %s" % (agent, text))

    syms = load_market(log)
    log("Prices for %d symbols" % len(syms))

    # forward tester first: bots act on the newest completed day
    for bot in lab["bots"]:
        if bot["status"] != "trading":
            continue
        on = settings.get("lab:" + bot["id"], True)
        for ev in step_bot(bot, syms, on):
            note("forward", ev)
            lab["agents"]["forward"]["done"] += 1
        msg = review_bot(bot)
        if msg:
            note("critic", msg)
            lab["lessons"].insert(0, {"at": stamp(), "text": "Live results killed %s (%s) after it passed the backtest." % (bot["id"], bot["name"]), "family": family(bot["spec"])})
    for bot in lab["bots"]:
        msg = check_proven(bot)
        if msg:
            note("critic", msg)
            lab["lessons"].insert(0, {"at": stamp(), "text": msg, "family": family(bot["spec"]), "good": True})
    lab["account"] = account_orders(lab)
    lab["agents"]["forward"]["last"] = stamp()

    # market mood: checked every morning (and on the first run)
    ny = now_utc() - dt.timedelta(hours=5)
    mood = lab.get("mood") or {}
    if mood.get("day") != ny.date().isoformat() and (ny.hour >= 8 or not mood):
        try:
            lab["mood"] = market_mood(syms, mood, log)
            lab["agents"].setdefault("mood", {"done": 0, "last": None})
            lab["agents"]["mood"]["done"] += 1
            lab["agents"]["mood"]["last"] = stamp()
            note("mood", "Morning check: %s (%+d). %s" % (lab["mood"]["regime"], lab["mood"]["score"], lab["mood"]["line"]))
        except Exception as e:   # noqa: BLE001
            log("Mood check failed: %s" % e)

    # research: scout -> backtester -> critic until the time budget is spent
    done = 0
    while research_on and time.time() - t0 < BUDGET_S and done < MAX_PER_RUN:
        spec = propose(reg["tested"], reg["families"], rng)
        if not spec:
            note("scout", "Every combination of the current building blocks has been tested.")
            break
        sid = spec_id(spec)
        lab["agents"]["scout"]["done"] += 1
        lab["agents"]["backtester"]["done"] += 1
        verdict, cause, num = critic(spec, syms)
        lab["agents"]["critic"]["done"] += 1
        done += 1
        lab["funnel"]["tested"] += 1
        lab["funnel"][verdict] += 1
        if verdict == "dead":
            lab["deaths"][cause] = lab["deaths"].get(cause, 0) + 1
        elif verdict == "flagged":
            lab["flags"][cause] = lab["flags"].get(cause, 0) + 1
        reg["tested"][sid] = [verdict[0], cause or "", num.get("n", 0), num.get("pf", 0)]
        update_lessons(lab, reg["families"], spec, verdict, cause)
        if verdict in ("passed", "flagged"):
            if verdict == "flagged":
                num = {k: v for k, v in num.items() if k != "per"}      # keeps the page light; survivors keep theirs
            entry = {"id": sid, "name": short_name(spec), "rules": describe(spec), "group": spec["g"],
                     "group_name": GROUPS[spec["g"]][0], "spec": spec, "found": stamp(), "stats": num, "cause": cause}
            lab[verdict].insert(0, entry)
            if verdict == "passed":
                lab["bots"].append(new_bot(spec, sid, syms))
                note("critic", "%s passed all eight tests: %s. A bot starts forward testing it with $10,000 of study money." % (sid, entry["name"]))
            else:
                note("critic", "%s flagged (%s): %s" % (sid, TEST_NAMES[cause].lower(), entry["name"]))
        elif done <= 3 or done % 25 == 0:
            note("critic", "%s killed: %s (%s)" % (sid, TEST_NAMES[cause].lower(), short_name(spec)))
    if done:
        lab["agents"]["scout"]["last"] = lab["agents"]["backtester"]["last"] = lab["agents"]["critic"]["last"] = stamp()
        note("backtester", "Tested %d new strategies this hour (%d in all)." % (done, lab["funnel"]["tested"]))
    lab["flagged"] = lab["flagged"][:60]
    lab["updated"] = stamp()
    lab["research_on"] = research_on
    lab["space"] = {"total": space_size(), "tested": len(reg["tested"])}
    # for the knowledge map: every family tried, and the words for each block
    lab["families"] = {k: [v.get("t", 0), v.get("p", 0), v.get("f", 0)] for k, v in reg["families"].items() if v.get("t")}
    lab["blocks"] = {"entries": ENTRY_WORDS, "exits": EXIT_WORDS}
    pv = [b for b in lab["bots"] if b["status"] == "trading"]
    lab["portfolio"] = {"bots": len(pv), "start": BOT_CASH * len(pv), "equity": round(sum(b["equity"] for b in pv), 2),
                        "trades": sum(b["n"] for b in pv), "open": sum(len(b["pos"]) for b in pv)}
    save_json(TESTED_FILE, reg, compact=True)
    save_json(LAB_FILE, lab)
    log("Lab run done in %.0fs: %d tested, funnel %s" % (time.time() - t0, done, lab["funnel"]))
    return lab


def space_size():
    n = 0
    for e in ENTRIES:
        ne = len(all_params(ENTRIES, e))
        for f in FILTERS:
            nf = len(all_params(FILTERS, f))
            for x in EXITS:
                n += ne * nf * len(all_params(EXITS, x))
    return n * len(GROUPS)


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else None)
