"""Intraday crypto strategies on BTC, SOL and SUI, on hourly prices since each coin started trading.

Data: Binance's public hourly candles (data.binance.vision) from each pair's first day (BTC/USDT Aug 2017, SOL/USDT
Aug 2020, SUI/USDT May 2023), and for Bitcoin also Bitstamp's BTC/USD hourly candles from 2011.
Every strategy is long only (Kraken doesn't offer margin to Canadians), buys and sells at prices it could have had
(the next hour's open, or a breakout level), and pays a fee plus slippage on every buy and every sell.
Parameters are the same for every coin and were not tuned to these results. Runs on GitHub; writes research/crypto/results/.
"""
import datetime as dt
import io
import json
import math
import os
import sys
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "results")
CACHE = os.environ.get("RESEARCH_CACHE")
UA = {"User-Agent": "Mozilla/5.0 (trading-agent research)"}
COINS = {"BTC": ("BTCUSDT", "2017-08"), "SOL": ("SOLUSDT", "2020-08"), "SUI": ("SUIUSDT", "2023-05")}
SLIP = {"BTC": 0.0002, "SOL": 0.0004, "SUI": 0.0006}             # per side, on top of the fee
# Kraken Pro spot fees per side (schedule from July 9, 2026): a new account starts at 0.40% maker / 0.80% taker;
# trading a $10,000 account in and out daily is $400K+ a month, which lands around 0.10% maker / 0.22% taker.
FEES = {"no fees": 0.0, "active, limit orders 0.10%": 0.0010, "active, market orders 0.22%": 0.0022,
        "new account, limit orders 0.40%": 0.0040}
MAIN_FEE = "active, market orders 0.22%"
NOTES = []


def note(s):
    print(s, flush=True)
    NOTES.append(s)


def get(url, tries=3):
    err = None
    for _ in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except Exception as e:      # noqa: BLE001
            err = e
        time.sleep(3)
    raise err


def binance_hourly(pair, first_month):
    if CACHE and os.path.exists(os.path.join(CACHE, pair + "_1h.json")):
        return json.load(open(os.path.join(CACHE, pair + "_1h.json")))
    rows = []
    y, m = map(int, first_month.split("-"))
    today = dt.datetime.now(dt.timezone.utc).date()
    base = "https://data.binance.vision/data/spot"
    while (y, m) < (today.year, today.month):
        b = get("%s/monthly/klines/%s/1h/%s-1h-%04d-%02d.zip" % (base, pair, pair, y, m))
        if b:
            rows += read_zip(b)
        m += 1
        if m > 12:
            y, m = y + 1, 1
    d = dt.date(today.year, today.month, 1)
    while d < today:
        b = get("%s/daily/klines/%s/1h/%s-1h-%s.zip" % (base, pair, pair, d.isoformat()))
        if b:
            rows += read_zip(b)
        d += dt.timedelta(days=1)
    rows = sorted({r[0]: r for r in rows}.values())
    if CACHE:
        json.dump(rows, open(os.path.join(CACHE, pair + "_1h.json"), "w"))
    return rows


def read_zip(b):
    out = []
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        for name in z.namelist():
            for line in z.read(name).decode().splitlines():
                p = line.split(",")
                if not p[0].isdigit():
                    continue
                t = int(p[0])
                t = t // 1000 if t > 10 ** 14 else t          # Binance moved to microseconds in 2025
                out.append([t // 1000, float(p[1]), float(p[2]), float(p[3]), float(p[4])])
    return out


def bitstamp_hourly():
    if CACHE and os.path.exists(os.path.join(CACHE, "bitstamp_btcusd_1h.json")):
        return json.load(open(os.path.join(CACHE, "bitstamp_btcusd_1h.json")))
    rows, start = [], int(dt.datetime(2011, 8, 18, tzinfo=dt.timezone.utc).timestamp())
    end = int(time.time())
    while start < end:
        b = get("https://www.bitstamp.net/api/v2/ohlc/btcusd/?step=3600&limit=1000&start=%d" % start)
        data = json.loads(b)["data"]["ohlc"]
        if not data:
            start += 1000 * 3600
            continue
        for x in data:
            rows.append([int(x["timestamp"]), float(x["open"]), float(x["high"]), float(x["low"]), float(x["close"])])
        start = int(data[-1]["timestamp"]) + 3600
        time.sleep(0.25)
    rows = sorted({r[0]: r for r in rows}.values())
    if CACHE:
        json.dump(rows, open(os.path.join(CACHE, "bitstamp_btcusd_1h.json"), "w"))
    return rows


# ---------------------------------------------------------------- indicators
def ema(x, n):
    out, k, e = [], 2 / (n + 1), None
    for v in x:
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return out


def rsi(x, n):
    out, ag, al = [None] * len(x), None, None
    for i in range(1, len(x)):
        ch = x[i] - x[i - 1]
        g, l = max(ch, 0), max(-ch, 0)
        if ag is None:
            ag, al = g, l
        else:
            ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
        out[i] = 100 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def stdev(x, n, m):
    out = [None] * len(x)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        out[i] = math.sqrt(sum((v - m[i]) ** 2 for v in w) / n)
    return out


# ---------------------------------------------------------------- strategies: each returns trades [(i_in, px_in, i_out, px_out)]
class Bars:
    def __init__(self, rows):
        self.t = [r[0] for r in rows]
        self.o = [r[1] for r in rows]
        self.h = [r[2] for r in rows]
        self.l = [r[3] for r in rows]
        self.c = [r[4] for r in rows]
        self.hour = [dt.datetime.fromtimestamp(t, dt.timezone.utc).hour for t in self.t]
        self.day = [t // 86400 for t in self.t]
        self.days = []                 # (first index, last index) per UTC day
        s = 0
        for i in range(1, len(rows) + 1):
            if i == len(rows) or self.day[i] != self.day[s]:
                self.days.append((s, i - 1))
                s = i
        self.dO = [self.o[a] for a, b in self.days]
        self.dH = [max(self.h[a:b + 1]) for a, b in self.days]
        self.dL = [min(self.l[a:b + 1]) for a, b in self.days]
        self.dC = [self.c[b] for a, b in self.days]


def vol_breakout(B, k=0.5, ma=None):
    """Larry Williams: buy when price rises k x yesterday's range above today's open; sell at the day's close."""
    out, dma = [], sma(B.dC, ma) if ma else None
    for d in range(1, len(B.days)):
        a, b = B.days[d]
        if b - a < 20:
            continue
        if ma and (dma[d - 1] is None or B.dO[d] <= dma[d - 1]):
            continue
        target = B.dO[d] + k * (B.dH[d - 1] - B.dL[d - 1])
        for i in range(a, b + 1):
            if B.h[i] >= target:
                px = max(target, B.o[i])
                if i < b:
                    out.append((i, px, b, B.c[b]))
                break
    return out


def opening_range(B, hours=4):
    """Buy a break above the first `hours` hours' high (UTC day), stop at that range's low, sell at the day's close."""
    out = []
    for a, b in B.days:
        if b - a < 20:
            continue
        rh, rl = max(B.h[a:a + hours]), min(B.l[a:a + hours])
        for i in range(a + hours, b + 1):
            if B.h[i] >= rh:
                px = max(rh, B.o[i])
                j, ex = i, None
                for j in range(i + 1, b + 1):
                    if B.l[j] <= rl:
                        ex = (j, min(rl, B.o[j]))
                        break
                ex = ex or (b, B.c[b])
                if ex[0] > i:
                    out.append((i, px, ex[0], ex[1]))
                break
    return out


def hold_hours(B, start, end):
    """Own the coin from `start` to `end` o'clock UTC every day."""
    out = []
    for a, b in B.days:
        ia = next((i for i in range(a, b + 1) if B.hour[i] == start), None)
        ib = next((i for i in range(a, b + 1) if B.hour[i] == end), None)
        if ia is not None and ib is not None and ib > ia:
            out.append((ia, B.o[ia], ib, B.o[ib]))
    return out


def signal_trades(B, want, max_bars=None):
    """want(i) at bar i's close -> own from the next open. Exits at the next open after want turns false (or max_bars)."""
    out, inpos, i_in = [], False, 0
    n = len(B.c)
    for i in range(n - 1):
        w = want(i, inpos, i - i_in if inpos else 0)
        if not inpos and w:
            inpos, i_in = True, i + 1
        elif inpos and (not w or (max_bars and i + 1 - i_in >= max_bars)):
            out.append((i_in, B.o[i_in], i + 1, B.o[i + 1]))
            inpos = False
    if inpos:
        out.append((i_in, B.o[i_in], n - 1, B.c[n - 1]))
    return [t for t in out if t[2] > t[0]]


def strategies(B):
    c = B.c
    e20, e50, e100, e200 = ema(c, 20), ema(c, 50), ema(c, 100), ema(c, 200)
    r2 = rsi(c, 2)
    m20 = sma(c, 20)
    sd20 = stdev(c, 20, m20)
    hi48 = [max(B.h[max(0, i - 47):i + 1]) for i in range(len(c))]
    lo24 = [min(B.l[max(0, i - 23):i + 1]) for i in range(len(c))]
    # daily trend reference (not intraday): own while the daily close is above its 20-day average, checked at 00 UTC
    dma20 = sma(B.dC, 20)
    day_ok = {}
    for d in range(len(B.days)):
        day_ok[B.day[B.days[d][0]]] = dma20[d - 1] is not None and B.dC[d - 1] > dma20[d - 1] if d else False

    S = {
        "Volatility breakout (k 0.5), out at day's end": lambda: vol_breakout(B, 0.5),
        "Volatility breakout (k 0.5) above 10-day average": lambda: vol_breakout(B, 0.5, 10),
        "Volatility breakout (k 0.3) above 10-day average": lambda: vol_breakout(B, 0.3, 10),
        "Opening-range breakout (first 4h UTC), stop at range low": lambda: opening_range(B, 4),
        "EMA 20/100 hourly trend": lambda: signal_trades(B, lambda i, p, h: e20[i] > e100[i]),
        "EMA 20/100 hourly trend, only above 200-hour EMA": lambda: signal_trades(B, lambda i, p, h: e20[i] > e100[i] and c[i] > e200[i]),
        "48-hour breakout, out on 24-hour low": lambda: signal_trades(
            B, lambda i, p, h: (c[i] >= hi48[i - 1] if i else False) if not p else c[i] > lo24[i - 1]),
        "RSI(2) dip below 10 in uptrend, out above 70 or 24h": lambda: signal_trades(
            B, lambda i, p, h: (r2[i] is not None and r2[i] < 10 and c[i] > e200[i]) if not p else (r2[i] is None or r2[i] < 70), 24),
        "Bollinger dip below lower band in uptrend, out at middle or 48h": lambda: signal_trades(
            B, lambda i, p, h: (sd20[i] is not None and c[i] < m20[i] - 2 * sd20[i] and c[i] > e200[i]) if not p else c[i] < m20[i], 48),
        "Own 00-08 UTC (Asia)": lambda: hold_hours(B, 0, 8),
        "Own 08-16 UTC (Europe)": lambda: hold_hours(B, 8, 16),
        "Own 13-21 UTC (US)": lambda: hold_hours(B, 13, 21),
        "Daily trend (not intraday): own while above 20-day average": lambda: signal_trades(
            B, lambda i, p, h: day_ok.get(B.day[i + 1] if i + 1 < len(B.day) else B.day[i], False) if B.hour[i] == 23 else p),
        # bought after the first 24 hours: a listing's first prints (SUI opened at $0.10 for a moment) can't be bought in size
        "Buy and hold": lambda: [(24, B.o[24], len(c) - 1, c[-1])],
    }
    return {k: f() for k, f in S.items()}


# ---------------------------------------------------------------- results
def evaluate(B, trades, cost, a=0, b=None):
    """Hourly mark-to-market equity, all-in on each trade, between bar indices a and b."""
    last = len(B.c) - 1
    b = last if b is None else b
    if len(trades) == 1 and trades[0][2] == last and (a or b < last):          # buy and hold over a sub-period
        s0 = max(a, trades[0][0])
        tr = [(s0, B.o[s0], b, B.c[b])]
    else:
        tr = [t for t in trades if t[0] >= a and t[2] <= b]
    r = [0.0] * (b - a + 1)
    wins, gross = 0, []
    for i0, p0, i1, p1 in tr:
        prev = p0
        for j in range(i0, i1 + 1):
            px = p1 if j == i1 else B.c[j]
            r[j - a] = (1 + r[j - a]) * (px / prev) - 1
            prev = px
        r[i0 - a] = (1 + r[i0 - a]) * (1 - cost) - 1
        r[i1 - a] = (1 + r[i1 - a]) * (1 - cost) - 1
        g = p1 / p0 - 1
        gross.append(g)
        wins += (1 + g) * (1 - cost) ** 2 > 1
    eq, pk, mdd = 1.0, 1.0, 0.0
    yearly = {}                        # account value at each year's end, winnings reinvested (start = 1)
    for j, x in enumerate(r):
        eq *= 1 + x
        pk = max(pk, eq)
        mdd = min(mdd, eq / pk - 1)
        yearly[dt.datetime.fromtimestamp(B.t[a + j], dt.timezone.utc).year] = eq
    yrs = (B.t[b] - B.t[a]) / (365.25 * 86400)
    mu = sum(r) / len(r)
    sd = math.sqrt(sum((x - mu) ** 2 for x in r) / len(r))
    n = len(gross)
    return {"cagr": eq ** (1 / yrs) - 1 if eq > 0 and yrs > 0 else -1.0, "total": eq - 1, "worst_drop": mdd,
            "sharpe": mu / sd * math.sqrt(8766) if sd else 0, "trades": n, "trades_per_year": n / yrs if yrs else 0,
            "win": wins / n if n else None, "avg_gross": sum(gross) / n if n else None,
            "time_in_market": sum(t[2] - t[0] for t in tr) / max(1, b - a), "yearly": yearly}


def main():
    os.makedirs(OUT, exist_ok=True)
    data = {}
    for coin, (pair, first) in COINS.items():
        try:
            rows = binance_hourly(pair, first)
            data[coin] = rows
            note("%s: %d hourly candles from Binance %s, %s to %s" % (coin, len(rows), pair,
                 dt.datetime.fromtimestamp(rows[0][0], dt.timezone.utc).date(), dt.datetime.fromtimestamp(rows[-1][0], dt.timezone.utc).date()))
        except Exception as e:      # noqa: BLE001
            note("%s: Binance data not available: %s" % (coin, e))
    try:
        rows = bitstamp_hourly()
        if len(rows) > 10000:
            data["BTC since 2011 (Bitstamp)"] = rows
            note("BTC since 2011: %d hourly candles from Bitstamp BTC/USD, %s to %s" % (
                len(rows), dt.datetime.fromtimestamp(rows[0][0], dt.timezone.utc).date(), dt.datetime.fromtimestamp(rows[-1][0], dt.timezone.utc).date()))
    except Exception as e:          # noqa: BLE001
        note("Bitstamp BTC history not available: %s" % e)

    report = {"notes": NOTES, "fees": FEES, "slippage": SLIP, "main_fee": MAIN_FEE, "coins": {}}
    lines = ["Intraday crypto strategies, hourly prices since each coin started (run %s UTC)" %
             dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M"), ""] + NOTES + [""]
    for coin, rows in data.items():
        B = Bars(rows)
        trades = strategies(B)
        slip = SLIP.get(coin.split()[0], 0.0004)
        res = {}
        half = len(B.c) // 2
        for name, tr in trades.items():
            res[name] = {f: evaluate(B, tr, fee + slip) for f, fee in FEES.items()}
            res[name]["halves"] = [evaluate(B, tr, FEES[MAIN_FEE] + slip, 0, half), evaluate(B, tr, FEES[MAIN_FEE] + slip, half + 1, len(B.c) - 1)]
        report["coins"][coin] = res
        y0 = dt.datetime.fromtimestamp(B.t[0], dt.timezone.utc).date()
        lines.append("== %s, %s to %s, fees %s + %.2f%% slippage a side ==" % (coin, y0, dt.datetime.fromtimestamp(B.t[-1], dt.timezone.utc).date(), MAIN_FEE, slip * 100))
        lines.append("  %-66s %8s %7s %6s %7s %5s %7s | %7s %9s %9s | %8s %8s" % ("strategy", "per yr", "worst", "Sharpe", "trades/y", "win", "avg", "no fees", "lim 0.10%", "new 0.40%", "1st half", "2nd half"))
        for name, r in sorted(res.items(), key=lambda kv: -kv[1][MAIN_FEE]["cagr"]):
            m = r[MAIN_FEE]
            lines.append("  %-66s %7.1f%% %6.0f%% %6.2f %7.0f %4s %6s%% | %6.1f%% %8.1f%% %8.1f%% | %7.1f%% %7.1f%%" % (
                name, m["cagr"] * 100, m["worst_drop"] * 100, m["sharpe"], m["trades_per_year"],
                ("%.0f%%" % (m["win"] * 100)) if m["win"] is not None else "-", ("%.2f" % (m["avg_gross"] * 100)) if m["avg_gross"] is not None else "-",
                r["no fees"]["cagr"] * 100, r["active, limit orders 0.10%"]["cagr"] * 100, r["new account, limit orders 0.40%"]["cagr"] * 100,
                r["halves"][0]["cagr"] * 100, r["halves"][1]["cagr"] * 100))
        lines.append("")
        # year by year: $10,000 at the start, winnings reinvested, value at each year's end
        cols = ["Buy and hold", "Daily trend (not intraday): own while above 20-day average", "EMA 20/100 hourly trend",
                "48-hour breakout, out on 24-hour low", "Volatility breakout (k 0.5), out at day's end",
                "Bollinger dip below lower band in uptrend, out at middle or 48h"]
        short = ["Buy & hold", "Daily trend", "Hourly EMA", "48h breakout", "Vol breakout", "Bollinger"]
        lines.append("  Year by year, $10,000 at the start, winnings reinvested, value at year end (and that year's %)")
        lines.append("  %-6s" % "Year" + "".join("%26s" % h for h in short))
        prev = {c: 1.0 for c in cols}
        for y in sorted(res[cols[0]][MAIN_FEE]["yearly"]):
            row = "  %-6s" % y
            for c in cols:
                v = res[c][MAIN_FEE]["yearly"].get(y, prev[c])
                row += "%26s" % ("$%s (%+.0f%%)" % (format(round(10000 * v), ","), (v / prev[c] - 1) * 100 if prev[c] > 0 else 0))
                prev[c] = v
            lines.append(row)
        lines.append("")
    json.dump(report, open(os.path.join(OUT, "report.json"), "w"), indent=1, default=str)
    open(os.path.join(OUT, "report.txt"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
