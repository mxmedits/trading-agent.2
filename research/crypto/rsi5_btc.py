"""The agent's RSI(5) pullback (strategies.py, rules unchanged) on Bitcoin since 2011: $10,000, every gain reinvested.

Daily bars are built from Bitstamp's hourly BTC/USD candles (UTC days), so the test starts in 2011 instead of
Yahoo's September 2014. Costs are the agent's own for crypto (0.8% a side) unless stated.
"""
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import run as cr            # noqa: E402  (research/crypto/run.py: the Bitstamp download)
import strategies as st     # noqa: E402


def daily(rows):
    out = []
    for t, o, h, l, c in rows:
        d = dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat()
        if out and out[-1]["d"] == d:
            b = out[-1]
            b["h"], b["l"], b["c"] = max(b["h"], h), min(b["l"], l), c
        else:
            out.append({"d": d, "o": o, "h": h, "l": l, "c": c})
    return out


def compound(bars, cost, agent_sizing=False):
    trades = st.trades_for("BTC", "crypto", bars, cost=cost)
    c = [b["c"] for b in bars]
    a = st.atr_series(bars)
    eq, peak, mdd, yearly = 10000.0, 10000.0, 0.0, {bars[0]["d"][:4]: 10000.0}
    by_i = {t["i"]: t for t in trades}
    i = 0
    while i < len(bars):
        t = by_i.get(i)
        if t:
            dist = min(st.STOP_ATR * a[i], st.STOP * c[i]) if a[i] else st.STOP * c[i]
            f = min(0.02 / (dist / c[i]), 0.40) if agent_sizing else 1.0
            base, entry = eq, c[i] * (1 + cost)
            for j in range(i + 1, t["j"] + 1):
                v = base * (1 - f) + base * f * ((c[j] / entry) if j < t["j"] else (1 + t["ret"]))
                peak = max(peak, v)
                mdd = min(mdd, v / peak - 1)
                yearly[bars[j]["d"][:4]] = v
            eq = base * (1 - f) + base * f * (1 + t["ret"])
            i = t["j"] + 1
            continue
        yearly[bars[i]["d"][:4]] = eq
        i += 1
    return trades, eq, mdd, yearly


def main():
    os.makedirs(cr.OUT, exist_ok=True)
    rows = cr.bitstamp_hourly()
    bars = daily(rows)
    lines = ["RSI(5) pullback (agent rules v%d) on Bitcoin, Bitstamp BTC/USD daily from %s to %s, $10,000 with every gain reinvested"
             % (st.VERSION, bars[0]["d"], bars[-1]["d"]), ""]
    yrs = (dt.date.fromisoformat(bars[-1]["d"]) - dt.date.fromisoformat(bars[0]["d"])).days / 365.25
    res = {}
    for label, cost, ags in (("agent's costs 0.8% a side, whole account in each trade", 0.008, False),
                             ("limit orders 0.3% a side, whole account", 0.003, False),
                             ("no fees, whole account", 0.0, False),
                             ("agent's costs, agent's sizing (2% risk a trade, at most 40%)", 0.008, True)):
        tr, eq, mdd, yearly = compound(bars, cost, ags)
        w = sum(1 for t in tr if t["ret"] > 0)
        res[label] = {"eq": eq, "mdd": mdd, "yearly": yearly, "n": len(tr), "win": w / len(tr) if tr else 0,
                      "trades": [{k: t[k] for k in ("in", "out", "days", "ret", "exit")} for t in tr]}
        lines.append("%-62s %3d trades, won %4.1f%%, $10,000 -> $%s (%+.1f%%/yr), worst drop %.0f%%" % (
            label, len(tr), w / len(tr) * 100 if tr else 0, format(round(eq), ","), ((eq / 10000) ** (1 / yrs) - 1) * 100, mdd * 100))
    hold = 10000 * bars[-1]["c"] / bars[0]["c"]
    lines.append("%-62s $10,000 -> $%s" % ("buy and hold from the first day", format(round(hold), ",")))
    lines += ["", "Year by year (agent's costs):  whole account | agent's sizing | buy and hold | trades (won)"]
    main_, ag = res["agent's costs 0.8% a side, whole account in each trade"], res["agent's costs, agent's sizing (2% risk a trade, at most 40%)"]
    yc = {}
    for b in bars:
        yc[b["d"][:4]] = b["c"]
    p1 = p2 = 10000.0
    for y in sorted(main_["yearly"]):
        n = sum(1 for t in main_["trades"] if t["out"][:4] == y)
        w = sum(1 for t in main_["trades"] if t["out"][:4] == y and t["ret"] > 0)
        v1, v2 = main_["yearly"][y], ag["yearly"][y]
        lines.append("  %s  $%s (%+.0f%%) | $%s (%+.0f%%) | $%s | %d (%d)" % (y, format(round(v1), ","), (v1 / p1 - 1) * 100, format(round(v2), ","),
                                                                     (v2 / p2 - 1) * 100, format(round(10000 * yc[y] / bars[0]["c"]), ","), n, w))
        p1, p2 = v1, v2
    lines += ["", "Every trade (agent's costs):"]
    for t in main_["trades"]:
        lines.append("  bought %s, sold %s after %2d days (%s): %+.1f%%" % (t["in"], t["out"], t["days"], t["exit"], t["ret"] * 100))
    json.dump(res, open(os.path.join(cr.OUT, "rsi5_btc.json"), "w"), indent=1)
    open(os.path.join(cr.OUT, "rsi5_btc.txt"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
