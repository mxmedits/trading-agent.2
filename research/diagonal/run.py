"""Backtest: keep a 6-month SPY call and sell a weekly call against it, with Cboe's real prices.

Cboe doesn't give away past option quotes, so its data is used two ways:
  1. Today's SPY option chain (cdn.cboe.com delayed quotes): how expensive weekly and 6-month options really are
     compared with the VIX indexes, the shape of the skew, and the real bid-ask spreads.
  2. Cboe's put-write and buy-write indexes (WPUT: sell a 1-week at-the-money S&P 500 put every week; BXM: own the
     S&P 500 and sell a 1-month at-the-money call every month; BXY: the same 2% out of the money). They are computed
     from real option prices since the 1980s, so fitting the model to them calibrates it on real history.
Then the strategy is backtested on SPY since 2011 with those settings. Runs on GitHub, where Cboe is reachable;
writes research/diagonal/results/.
"""
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sim  # noqa: E402

OUT = os.path.join(HERE, "results")
CACHE = os.environ.get("RESEARCH_CACHE")
UA = {"User-Agent": "Mozilla/5.0 (trading-agent research)", "Accept": "*/*"}
HOLIDAYS = {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
            "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"}
NOTES = []


def note(s):
    print(s, flush=True)
    NOTES.append(s)


def fetch(name, url):
    if CACHE and os.path.exists(os.path.join(CACHE, name)):
        return open(os.path.join(CACHE, name), "rb").read()
    err = None
    for _ in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                b = r.read()
            if CACHE:
                open(os.path.join(CACHE, name), "wb").write(b)
            return b
        except Exception as e:      # noqa: BLE001
            err = e
            time.sleep(4)
    raise err


def yahoo(sym):
    u = "https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=1262304000&period2=%d&interval=1d" % (
        urllib.request.quote(sym), int(time.time()))
    j = json.loads(fetch("y_%s.json" % sym.strip("^"), u))["chart"]["result"][0]
    q = j["indicators"]["quote"][0]
    out = {}
    for t, c in zip(j["timestamp"], q["close"]):
        if c is not None:
            out[dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat()] = c
    return out, j["meta"].get("regularMarketPrice")


def cboe_index(name):
    try:
        raw = fetch("cboe_%s.csv" % name, "https://cdn.cboe.com/api/global/us_indices/daily_prices/%s_History.csv" % name)
    except Exception as e:      # noqa: BLE001
        note("Cboe %s history not available: %s" % (name, e))
        return {}
    out = {}
    for row in csv.reader(io.StringIO(raw.decode("utf-8", "replace"))):
        if not row:
            continue
        d = None
        for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
            try:
                d = dt.datetime.strptime(row[0].strip(), fmt).date().isoformat()
                break
            except ValueError:
                pass
        if not d:
            continue
        vals = []
        for x in row[1:]:
            try:
                vals.append(float(x.replace(",", "")))
            except ValueError:
                pass
        if vals and vals[-1] > 0:
            out[d] = vals[-1]
    return out


def trading_days_between(d0, d1):
    """Trading days in (d0, d1]."""
    n, d = 0, d0
    while d < d1:
        d += dt.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in HOLIDAYS:
            n += 1
    return n


def cagr(series, d0, d1):
    ks = [d for d in sorted(series) if d0 <= d <= d1]
    if len(ks) < 2:
        return None
    yrs = (dt.date.fromisoformat(ks[-1]) - dt.date.fromisoformat(ks[0])).days / 365.25
    return (series[ks[-1]] / series[ks[0]]) ** (1 / yrs) - 1


def yearly(series):
    out, last = {}, {}
    for d in sorted(series):
        last[d[:4]] = series[d]
    prev = None
    for y in sorted(last):
        if prev:
            out[y] = last[y] / prev - 1
        prev = last[y]
    return out


# ---------------------------------------------------------------- 1. today's chain
def live_chain(live):
    raw = fetch("cboe_SPY_chain.json", "https://cdn.cboe.com/api/global/delayed_quotes/options/SPY.json")
    data = json.loads(raw)["data"]
    spot = float(data.get("current_price") or data.get("close"))
    now = dt.datetime.now(dt.timezone.utc)
    if CACHE and os.path.exists(os.path.join(CACHE, "now.txt")):
        now = dt.datetime.fromisoformat(open(os.path.join(CACHE, "now.txt")).read().strip())
    et = now - dt.timedelta(hours=5)                      # Eastern standard time (December)
    today = et.date()
    mins = et.hour * 60 + et.minute - 15                  # quotes are 15 minutes delayed
    frac = min(1.0, max(0.0, (16 * 60 - mins) / 390.0)) if today.weekday() < 5 else 0.0
    v9, v30, v93, r = live["v9"], live["v30"], live["v93"], live["r"]
    rows = []
    for o in data.get("options") or []:
        m = re.match(r"^SPY(\d{6})([CP])(\d{8})$", str(o.get("option", "")))
        if not m:
            continue
        exp = dt.datetime.strptime(m.group(1), "%y%m%d").date()
        if exp < today:
            continue
        bid, ask = float(o.get("bid") or 0), float(o.get("ask") or 0)
        if bid <= 0 or ask <= bid:
            continue
        td = trading_days_between(today, exp) + frac
        if td <= 0.2:
            continue
        k = int(m.group(3)) / 1000.0
        call = m.group(2) == "C"
        mid = (bid + ask) / 2
        vol = sim.implied(mid, spot, k, td, r, call)
        if vol is None:
            continue
        rows.append({"exp": exp.isoformat(), "td": round(td, 2), "k": k, "call": call, "bid": bid, "ask": ask, "mid": mid,
                     "iv": vol, "cboe_iv": o.get("iv"), "delta": sim.delta(spot, k, td, vol, r) if call else None})
    if not rows:
        raise RuntimeError("Cboe chain had no usable quotes")
    exps = sorted({(x["exp"], x["td"]) for x in rows}, key=lambda e: e[1])

    def nearest(td_target):
        return min(exps, key=lambda e: abs(e[1] - td_target))

    def fit_skew(exp, width):
        pts = [x for x in rows if x["exp"] == exp and abs(math.log(x["k"] / spot)) <= width and
               ((x["call"] and x["k"] >= spot) or (not x["call"] and x["k"] < spot))]
        if len(pts) < 5:
            return None, None, 0
        t = pts[0]["td"] / 252
        xs = [math.log(p["k"] / spot) / math.sqrt(t) for p in pts]
        ys = [p["iv"] for p in pts]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        b = sum((a - mx) * (c - my) for a, c in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs)
        return -b, my - b * mx, len(pts)       # skew, at-the-money vol, points

    wk_exp, wk_td = nearest(5)
    mo_exp, mo_td = nearest(21)
    lg_exp, lg_td = nearest(126)
    skew_w, atm_w, n_w = fit_skew(wk_exp, 0.04)
    skew_m, atm_m, n_m = fit_skew(mo_exp, 0.07)
    skew_l, atm_l, n_l = fit_skew(lg_exp, 0.15)
    skew = skew_w if skew_w and 0.02 < skew_w < 0.6 else sim.SKEW

    def m_for(x):          # the volatility factor that makes the model price this option exactly
        base = sim.base_vol(v9, v30, v93, x["td"]) / 100
        return (x["iv"] + skew * math.log(x["k"] / spot) / math.sqrt(x["td"] / 252)) / base

    wk_atm = [x for x in rows if x["exp"] == wk_exp and x["call"] and abs(x["k"] / spot - 1) <= 0.004]
    mo_atm = [x for x in rows if x["exp"] == mo_exp and x["call"] and abs(x["k"] / spot - 1) <= 0.004]
    lg_80 = [x for x in rows if x["exp"] == lg_exp and x["call"] and 0.76 <= (x["delta"] or 0) <= 0.84]
    a_exp, a_td = nearest(23)
    a_itm = [x for x in rows if x["exp"] == a_exp and x["call"] and abs(x["k"] / spot - 0.969) <= 0.006]

    def med(v):
        v = sorted(v)
        return v[len(v) // 2] if v else None

    out = {"fetched": now.isoformat(), "spot": spot, "vix9d": v9, "vix": v30, "vix3m": v93, "tbill": r,
           "skew_fit": {"weekly": [skew_w, n_w], "monthly": [skew_m, n_m], "six_month": [skew_l, n_l]},
           "skew_used": skew,
           "weekly": {"exp": wk_exp, "td": wk_td, "atm_iv": med([x["iv"] for x in wk_atm]),
                      "m": med([m_for(x) for x in wk_atm]), "half_spread": med([(x["ask"] - x["bid"]) / 2 for x in wk_atm]),
                      "quotes": [(x["k"], x["bid"], x["ask"]) for x in wk_atm]},
           "monthly": {"exp": mo_exp, "td": mo_td, "atm_iv": med([x["iv"] for x in mo_atm]),
                       "m": med([m_for(x) for x in mo_atm]), "half_spread": med([(x["ask"] - x["bid"]) / 2 for x in mo_atm])},
           "six_month": {"exp": lg_exp, "td": lg_td, "iv_80delta": med([x["iv"] for x in lg_80]),
                         "m": med([m_for(x) for x in lg_80]), "half_spread": med([(x["ask"] - x["bid"]) / 2 for x in lg_80]),
                         "quotes": [(x["k"], x["bid"], x["ask"], round(x["delta"], 2)) for x in lg_80]},
           "one_month_3pct_itm": {"exp": a_exp, "td": a_td, "half_spread": med([(x["ask"] - x["bid"]) / 2 for x in a_itm]),
                                  "quotes": [(x["k"], x["bid"], x["ask"]) for x in a_itm]},
           "expiries": len(exps), "quotes_used": len(rows)}
    return out


# ---------------------------------------------------------------- 2. fit the model to Cboe's indexes
def index_model(kind, days, spx, tr, v9, v30, v93, r, m, skew):
    """Model WPUT (weekly at-the-money puts on cash) or BXM / BXY (S&P 500 plus a monthly call)."""
    if kind == "WPUT":
        rolls = [i for i in range(len(days) - 1) if dt.date.fromisoformat(days[i + 1]).isocalendar()[1] !=
                 dt.date.fromisoformat(days[i]).isocalendar()[1]]
    else:
        rolls = []
        for i in range(len(days)):
            d = dt.date.fromisoformat(days[i])
            third = 15 + (4 - dt.date(d.year, d.month, 15).weekday()) % 7     # third Friday
            nxt = dt.date.fromisoformat(days[i + 1]) if i + 1 < len(days) else None
            if d.day <= third and (nxt is None or nxt.month != d.month or nxt.day > third):
                rolls.append(i)
    val, series = 1.0, {days[rolls[0]]: 1.0}
    for a, b in zip(rolls, rolls[1:]):
        s0, s1, td = spx[a], spx[b], b - a
        cal = (dt.date.fromisoformat(days[b]) - dt.date.fromisoformat(days[a])).days
        if kind == "WPUT":
            k = math.floor(s0 / 5) * 5
            vol = sim.vol_at(v9[a], v30[a], v93[a], td, k, s0, m_short=m, m_long=m, skew=skew)
            p0 = sim.bs(s0, k, td, vol, r[a], call=False, q=0.016)
            val *= 1 + (p0 * (1 + r[a] * cal / 360) - max(0.0, k - s1)) / k + r[a] * cal / 360
        else:
            k = math.ceil(s0 * (1.02 if kind == "BXY" else 1.0) / 5) * 5
            vol = sim.vol_at(v9[a], v30[a], v93[a], td, k, s0, m_short=m, m_long=m, skew=skew)
            c0 = sim.bs(s0, k, td, vol, r[a], call=True, q=0.016)
            g = tr[b] / tr[a]
            val *= (s0 * g - max(0.0, s1 - k)) / (s0 - c0)
        series[days[b]] = val
    return series


def fit_index(kind, real, days, spx, tr, v9, v30, v93, r, skew):
    d0 = max(days[0], min(real))
    d1 = min(days[-1], max(real))
    real_c = cagr(real, d0, d1)
    best = None
    for k in range(60, 141):
        m = k / 100
        mod = index_model(kind, days, spx, tr, v9, v30, v93, r, m, skew)
        c = cagr(mod, d0, d1)
        if c is not None and (best is None or abs(c - real_c) < abs(best[1] - real_c)):
            best = (m, c, mod)
    m, c, mod = best
    ry, my = yearly({d: v for d, v in real.items() if d0 <= d <= d1}), yearly(mod)
    ys = [y for y in ry if y in my]
    diffs = [my[y] - ry[y] for y in ys]
    xr, xm = [ry[y] for y in ys], [my[y] for y in ys]
    mr, mm = sum(xr) / len(xr), sum(xm) / len(xm)
    corr = sum((a - mr) * (b - mm) for a, b in zip(xr, xm)) / math.sqrt(sum((a - mr) ** 2 for a in xr) * sum((b - mm) ** 2 for b in xm))
    return {"m": m, "real_cagr": real_c, "model_cagr": c, "from": d0, "to": d1, "yearly_corr": corr,
            "yearly_rms_gap": math.sqrt(sum(x * x for x in diffs) / len(diffs)),
            "years": {y: [round(ry[y], 4), round(my[y], 4)] for y in ys}}


# ---------------------------------------------------------------- 3. the backtest
VARIANTS = {
    "as_placed": ("As placed: new ~1-month 3% in-the-money call + 2-day at-the-money call, closed together, repeated",
                  dict(long_td=23, long_sel=("itm_pct", 0.031), hold_long=False, long_roll_td=0, short_td=2, short_sel=("atm", 0))),
    "keep_long_atm": ("Better version: keep a 6-month 0.80-delta call, sell a weekly at-the-money call against it",
                      dict(long_td=126, long_sel=("delta", 0.80), hold_long=True, long_roll_td=42, short_td=5, short_sel=("delta", 0.50))),
    "keep_long_30d": ("Same, weekly 0.30-delta calls",
                      dict(long_td=126, long_sel=("delta", 0.80), hold_long=True, long_roll_td=42, short_td=5, short_sel=("delta", 0.30))),
    "keep_long_20d": ("Same, weekly 0.20-delta calls",
                      dict(long_td=126, long_sel=("delta", 0.80), hold_long=True, long_roll_td=42, short_td=5, short_sel=("delta", 0.20))),
    "long_only": ("The 6-month call alone, no calls sold",
                  dict(long_td=126, long_sel=("delta", 0.80), hold_long=True, long_roll_td=42, short_td=5, short_sel=("none", 0))),
}


def spy_stats(days, s, f=1.0):
    acct, pk, mdd, rets, yr = 1.0, 1.0, 0.0, [], {}
    for i in range(1, len(s)):
        rr = f * (s[i] / s[i - 1] - 1 + sim.Q / 252)
        rets.append(rr)
        acct *= 1 + rr
        pk = max(pk, acct)
        mdd = min(mdd, acct / pk - 1)
        yr[days[i][:4]] = acct
    yrs = (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[0])).days / 365.25
    mu = sum(rets) / len(rets)
    sd = (sum((x - mu) ** 2 for x in rets) / len(rets)) ** 0.5
    years, prev = {}, 1.0
    for y in sorted(yr):
        years[y] = yr[y] / prev - 1
        prev = yr[y]
    return {"cagr": acct ** (1 / yrs) - 1, "worst_drop": mdd, "sharpe": mu / sd * 252 ** 0.5, "years": years}


def main():
    os.makedirs(OUT, exist_ok=True)
    ser, live = {}, {}
    for key, sym in (("spy", "SPY"), ("spx", "^GSPC"), ("tr", "^SP500TR"), ("v9", "^VIX9D"), ("v30", "^VIX"),
                     ("v93", "^VIX3M"), ("irx", "^IRX")):
        ser[key], live[key] = yahoo(sym)
    live = {"v9": live["v9"], "v30": live["v30"], "v93": live["v93"], "r": live["irx"] / 100}
    report = {"notes": NOTES}

    # 1. today's chain
    try:
        report["live"] = live_chain(live)
        lc = report["live"]
        note("Cboe chain: SPY %.2f, %d quotes over %d expiries; weekly ATM vol %.1f%%, factor %.3f; 6-month 0.80-delta vol %.1f%%, factor %.3f"
             % (lc["spot"], lc["quotes_used"], lc["expiries"], (lc["weekly"]["atm_iv"] or 0) * 100, lc["weekly"]["m"] or 0,
                (lc["six_month"]["iv_80delta"] or 0) * 100, lc["six_month"]["m"] or 0))
    except Exception as e:      # noqa: BLE001
        note("Cboe chain not used: %s" % e)
        report["live"] = None
    lc = report["live"] or {}
    skew = lc.get("skew_used") or sim.SKEW

    # 2. calibrate on Cboe's indexes (real option prices)
    days = sorted(set(ser["spx"]) & set(ser["tr"]) & set(ser["v9"]) & set(ser["v30"]) & set(ser["v93"]) & set(ser["irx"]))
    cols = [[ser[k][d] for d in days] for k in ("spx", "tr", "v9", "v30", "v93")]
    rr = [ser["irx"][d] / 100 for d in days]
    fits = {}
    for name in ("WPUT", "BXM", "BXY"):
        real = cboe_index(name)
        if len(real) > 100:
            fits[name] = fit_index(name, real, days, *cols, rr, skew)
            f = fits[name]
            note("%s %s to %s: real %.2f%%/yr, model %.2f%%/yr with factor %.2f; yearly correlation %.2f, typical yearly gap %.1f%%"
                 % (name, f["from"], f["to"], f["real_cagr"] * 100, f["model_cagr"] * 100, f["m"], f["yearly_corr"], f["yearly_rms_gap"] * 100))
    report["index_fits"] = fits

    # settings: the weekly factor from WPUT (real weekly option prices since 2011), the long's from BXM scaled by how
    # today's 6-month call compares with today's 1-month call; costs from today's real spreads
    m_week = fits.get("WPUT", {}).get("m") or lc.get("weekly", {}).get("m") or 0.95
    m_month = fits.get("BXM", {}).get("m") or lc.get("monthly", {}).get("m") or 0.95
    ratio = 1.0
    if lc.get("six_month", {}).get("m") and lc.get("monthly", {}).get("m"):
        ratio = lc["six_month"]["m"] / lc["monthly"]["m"]
    m_long = m_month * ratio
    spot = lc.get("spot")
    hs_short = (lc["weekly"]["half_spread"] / spot) if lc.get("weekly", {}).get("half_spread") else sim.HS_SHORT
    hs_long = (lc["six_month"]["half_spread"] / spot) if lc.get("six_month", {}).get("half_spread") else sim.HS_LONG
    settings = {"m_short": m_week, "m_long": m_long, "skew": skew, "hs_short_frac": hs_short, "hs_long_frac": hs_long,
                "hs_short_today": hs_short * (spot or 0), "hs_long_today": hs_long * (spot or 0), "fee_per_contract": 0.75}
    report["settings"] = settings
    note("Settings: weekly factor %.2f, long factor %.2f, skew %.3f, half-spreads today $%.3f weekly / $%.3f 6-month"
         % (m_week, m_long, skew, settings["hs_short_today"], settings["hs_long_today"]))

    # 3. backtest on SPY
    sdays = sorted(set(ser["spy"]) & set(ser["v9"]) & set(ser["v30"]) & set(ser["v93"]) & set(ser["irx"]))
    sim.load(sdays, [ser["spy"][d] for d in sdays], [ser["v9"][d] for d in sdays], [ser["v30"][d] for d in sdays],
             [ser["v93"][d] for d in sdays], [ser["irx"][d] / 100 for d in sdays])
    sim.M_SHORT, sim.M_LONG, sim.SKEW, sim.HS_SHORT, sim.HS_LONG = m_week, m_long, skew, hs_short, hs_long
    res = {}
    for f in (0.25, 1.0):
        sim.F = f
        res[str(f)] = {k: dict(sim.run(p), name=n) for k, (n, p) in VARIANTS.items()}
    sens = {}
    sim.F = 0.25
    for dm in (-0.05, 0.05):
        sim.M_SHORT = m_week + dm
        sens["%+.2f" % dm] = {k: sim.run(VARIANTS[k][1]) for k in ("as_placed", "keep_long_atm", "long_only")}
    sim.M_SHORT = m_week
    sim.HS_SHORT, sim.HS_LONG = hs_short * 2, hs_long * 2
    sens["costs_x2"] = {k: sim.run(VARIANTS[k][1]) for k in ("as_placed", "keep_long_atm")}
    sim.HS_SHORT, sim.HS_LONG = hs_short, hs_long
    report["results"] = res
    report["sensitivity"] = sens
    report["spy"] = {"0.25": spy_stats(sdays, [ser["spy"][d] for d in sdays], 0.25), "1.0": spy_stats(sdays, [ser["spy"][d] for d in sdays], 1.0)}
    report["period"] = [sdays[0], sdays[-1]]

    json.dump(report, open(os.path.join(OUT, "report.json"), "w"), indent=1, default=str)
    lines = ["SPY diagonal backtest with Cboe prices, %s to %s (run %s UTC)" % (sdays[0], sdays[-1], dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")), ""]
    lines += NOTES + [""]
    sp = report["spy"]["1.0"]
    lines.append("SPY buy-and-hold with the whole account: %.1f%%/yr, worst drop %.0f%%, Sharpe %.2f" % (sp["cagr"] * 100, sp["worst_drop"] * 100, sp["sharpe"]))
    lines.append("")
    for f in ("0.25", "1.0"):
        lines.append("With %s of the account in the trade (the rest in cash earning nothing)" % ("a quarter" if f == "0.25" else "all"))
        for k, r in res[f].items():
            lines.append("  %-100s win %s  %6.1f%%/yr  worst %5.0f%%  Sharpe %5.2f  up years %d/%d" % (
                r["name"], ("%3.0f%%" % (r["win"] * 100)) if r["win"] is not None else "  - ", r["cagr"] * 100,
                r["worst_drop"] * 100, r["sharpe"], r["up_years"], r["n_years"]))
        lines.append("")
    lines.append("Sensitivity (a quarter of the account):")
    for k, v in sens.items():
        lines.append("  %-9s " % k + "  ".join("%s %.1f%%/yr Sharpe %.2f" % (n, r["cagr"] * 100, r["sharpe"]) for n, r in v.items()))
    lines.append("")
    lines.append("Year by year:  better version with a quarter of the account | SPY with the whole account")
    bv, sp = res["0.25"]["keep_long_atm"]["years"], report["spy"]["1.0"]["years"]
    for y in sorted(bv):
        lines.append("  %s  %6.1f%% | %6.1f%%" % (y, bv[y] * 100, sp.get(y, 0) * 100))
    open(os.path.join(OUT, "report.txt"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
