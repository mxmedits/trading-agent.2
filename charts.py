"""Trade charts: the picture of the strategy behind every trade, for the strategy dashboard (docs/charts.html).

Every chart has the same shape, so a new strategy only needs a builder here and the dashboard draws it:
  {"id", "strategy", "strategyName", "sym", "side", "tf": "1d" or "1m", "t": [...dates or epoch seconds...],
   "c": [...closes...], "overlays": [{"name", "v": [...], "dash"}], "panes": [{"name", "v": [...], "min", "max",
   "levels": [{"v", "label"}], "hl": [indexes to ring]}], "lines": [{"name", "v", "kind": "stop" | "target"}],
   "marks": [{"i", "kind": "buy" | "sell" | "short" | "cover", "price", "label"}], "checks": [{"rule", "value", "ok"}],
   "status": "open" | "closed", "opened", "closedAt", "pnlCad", "pct", "exit", "updated"}
Saved to docs/charts.json, apart from the main records, so the main page stays light.
"""
import datetime as dt

from core import FUTURES, SETUP_NAMES, yahoo_chart, epoch_to_utc, to_ny, GitHubStore, LocalStore, log
import strategies

CHARTS_PATH = "docs/charts.json"
KEEP_CLOSED = 30          # closed trades kept per strategy group
STRATEGY_NAMES = dict(SETUP_NAMES, rsi5=strategies.NAME, vwap="VWAP cross", ema50="EMA50 cross",
                      orb="Opening-range break", trend="Trend continuation")


def _r(v, dec):
    return None if v is None else round(v, dec)


def _dec(price):
    return 2 if price >= 10 else 4 if price >= 0.1 else 6


def sma(c, n):
    return strategies.sma_series(c, n)


def daily_bars(ysym, utc_days=False):
    ch = yahoo_chart(ysym, "2y", "1d")
    out = []
    for b in (ch or {}).get("bars", []):
        u = epoch_to_utc(b["t"])
        d = (u if utc_days else to_ny(u)).date().isoformat()
        if out and out[-1]["d"] == d:
            out.pop()
        out.append(dict(b, d=d))
    return out


def index_on_or_before(bars, day):
    i = None
    for j, b in enumerate(bars):
        if b["d"] <= day:
            i = j
    return i


# ---------------------------------------------------------------- daily trades (RSI(5) pullback and the daily setups)
def daily_chart(p, bars, exit_day=None, exit_px=None, exit_reason=None, pnl=None, pct=None):
    """p is an agent position (open or just closed). bars: daily bars with "d"."""
    crypto = p["kind"] == "crypto"
    setup = p.get("setup")
    if not bars:
        return None
    entry_day = p.get("signalDay") or p["entryDate"]
    i_in = index_on_or_before(bars, entry_day)
    if i_in is None:
        return None
    i_out = index_on_or_before(bars, exit_day) if exit_day else None
    hi = min(len(bars) - 1, (i_out + 3) if i_out is not None else len(bars) - 1)
    lo = max(0, i_in - 60)
    c = [b["c"] for b in bars]
    dec = _dec(c[i_in])
    win = range(lo, hi + 1)
    ch = {"tf": "1d", "t": [bars[j]["d"] for j in win], "c": [_r(c[j], dec) for j in win], "dec": dec,
          "overlays": [], "panes": [], "lines": [], "marks": [], "checks": []}
    side = p.get("side", "long")
    if p["kind"] == "option":
        side = "long" if p.get("right") == "call" else "short"
    if setup == strategies.KEY:
        r, m = strategies.rsi_series(c), sma(c, strategies.MA)
        ch["overlays"].append({"name": "200-day average", "v": [_r(m[j], dec) for j in win]})
        ch["panes"].append({"name": "RSI(5)", "v": [_r(r[j], 1) for j in win], "min": 0, "max": 100,
                            "levels": [{"v": strategies.LOW, "label": "buy under 30"},
                                       {"v": strategies.PRIOR, "label": "under 60 three days before"}]
                                      + ([{"v": strategies.EXIT, "label": "sell over 50"}] if strategies.RSI_EXIT else []),
                            "hl": [k - lo for k in range(i_in - strategies.DOWN, i_in + 1) if k >= lo]})
        rr = [r[i_in - k] for k in range(strategies.DOWN, -1, -1)]
        if None not in rr and m[i_in]:
            ch["checks"] = [
                {"rule": "5-day RSI under 30", "value": "%.0f" % rr[-1], "ok": rr[-1] < strategies.LOW},
                {"rule": "Fell three days in a row", "value": " → ".join("%.0f" % x for x in rr),
                 "ok": all(rr[k + 1] < rr[k] for k in range(strategies.DOWN))},
                {"rule": "Under 60 three days before", "value": "%.0f" % rr[0], "ok": rr[0] < strategies.PRIOR},
                {"rule": "Above the 200-day average", "value": "%s vs %s" % (_fmt(c[i_in]), _fmt(m[i_in])), "ok": c[i_in] > m[i_in]},
            ]
            stp, tgt = p.get("initialStop", p.get("stopPrice")), p.get("targetPrice")
            if stp and tgt:
                ch["checks"].append({"rule": "Stop loss / take profit", "value": "%s / %s (1:%s)" % (_fmt(stp), _fmt(tgt), p.get("rr") or strategies.TARGET_R), "ok": True})
    else:
        s20, s50 = sma(c, 20), sma(c, 50)
        ch["overlays"] += [{"name": "20-day average", "v": [_r(s20[j], dec) for j in win]},
                           {"name": "50-day average", "v": [_r(s50[j], dec) for j in win]}]
        r14 = strategies.rsi_series(c, 14)
        ch["panes"].append({"name": "RSI(14)", "v": [_r(r14[j], 1) for j in win], "min": 0, "max": 100,
                            "levels": [{"v": 30, "label": "oversold"}, {"v": 70, "label": "overbought"}]})
        ch["checks"] = [{"rule": "Setup", "value": SETUP_NAMES.get(setup, setup or ""), "ok": True}]
        if p.get("thesis"):
            ch["checks"].append({"rule": "Why", "value": p["thesis"], "ok": True})
        for rule in p.get("passed") or []:
            ch["checks"].append({"rule": rule, "value": "", "ok": True})
    stop = p.get("uStop") if p["kind"] == "option" else p.get("initialStop", p.get("stopPrice"))
    target = p.get("uTarget") if p["kind"] == "option" else p.get("targetPrice")
    entry_u = c[i_in] if p["kind"] == "option" or p.get("signalDay") else p["entryPrice"]
    ch["lines"].append({"name": "Entry", "v": _r(entry_u, dec), "kind": "entry"})
    if stop:
        ch["lines"].append({"name": "Stop", "v": _r(stop, dec), "kind": "stop"})
    if p.get("exitLevel") and not exit_day:
        ch["lines"].append({"name": "Sells above", "v": _r(p["exitLevel"], dec), "kind": "target"})
    if target:
        ch["lines"].append({"name": "Target", "v": _r(target, dec), "kind": "target"})
    ch["marks"].append({"i": i_in - lo, "kind": "buy" if side == "long" else "short", "price": _r(entry_u, dec),
                        "label": "%s %s" % ("Bought" if side == "long" else "Shorted", _fmt(p["entryPrice"]))})
    if i_out is not None:
        ux = c[i_out] if p["kind"] == "option" else exit_px
        ch["marks"].append({"i": i_out - lo, "kind": "sell" if side == "long" else "cover", "price": _r(ux, dec),
                            "label": "%s %s" % ("Sold" if side == "long" else "Covered", _fmt(exit_px))})
    ch.update(_head(p, side))
    if exit_day:
        ch.update({"status": "closed", "closedAt": exit_day, "exit": exit_reason, "pnlCad": _r(pnl, 2), "pct": _r(pct, 2)})
    return ch


def _fmt(v):
    if v is None:
        return ""
    a = abs(v)
    return "$%s" % ("{:,.0f}".format(v) if a >= 1000 else "%.2f" % v if a >= 1 else "%.6f" % v)


def _head(p, side):
    setup = p.get("setup")
    return {"strategy": "rsi5" if setup == strategies.KEY else "lab" if setup == "lab" else "daily",
            "strategyName": ("Strategy lab: " + p["labName"]) if setup == "lab" and p.get("labName") else STRATEGY_NAMES.get(setup, setup or ""),
            "setup": setup, "sym": p.get("underlying") or p["symbol"], "symbol": p["symbol"], "kind": p["kind"], "side": side,
            "opened": p.get("entryTime") or p["entryDate"], "status": "open", "entryPrice": p.get("entryPrice"),
            "units": p.get("units"), "thesis": p.get("thesis"), "pid": p.get("pid"), "passedRules": p.get("passed") or []}


def position_ysym(p):
    if p["kind"] == "future":
        return FUTURES[p["underlying"]][0]
    if p["kind"] == "option":
        return p["underlying"]
    return p.get("yahoo") or p["underlying"]


def chart_id(pid, p):
    return "%s@%s" % (pid, p.get("entryTime") or p.get("entryDate"))


# ---------------------------------------------------------------- intraday bot trades
def minute_chart(p, bars, ind, tr=None):
    """An intraday bot trade on its 1-minute chart: EMAs 9/21/50, VWAP, RSI(14), the stop and quick target."""
    import intraday
    t_in = p["inT"] - 60
    i_in = next((j for j in range(len(bars)) if bars[j]["t"] >= t_in), None)
    if i_in is None:
        return None
    i_out = None
    if tr:
        t_out = tr["outT"] - 60
        i_out = next((j for j in range(i_in, len(bars)) if bars[j]["t"] >= t_out), len(bars) - 1)
    hi = min(len(bars) - 1, (i_out + 10) if i_out is not None else len(bars) - 1)
    lo = max(0, i_in - 45, hi - 220)
    dec = _dec(bars[i_in]["c"])
    win = range(lo, hi + 1)
    d = p["dir"]
    side_word = intraday.side_word(p["inst"], d)
    t0 = bars[lo]["t"]
    ch = {"tf": "1m", "t0": t0, "m": [(bars[j]["t"] - t0) // 60 for j in win], "c": [_r(bars[j]["c"], dec) for j in win], "dec": dec,
          "overlays": [{"name": "EMA 9", "v": [_r(ind["e9"][j], dec) for j in win]},
                       {"name": "EMA 21", "v": [_r(ind["e21"][j], dec) for j in win]},
                       {"name": "EMA 50", "v": [_r(ind["e50"][j], dec) for j in win]},
                       {"name": "VWAP", "v": [_r(ind["vw"][j], dec) for j in win], "dash": True}],
          "panes": [{"name": "RSI(14)", "v": [_r(ind["rsi"][j], 1) for j in win], "min": 0, "max": 100,
                     "levels": [{"v": 25, "label": "no shorts under 25"}, {"v": 75, "label": "no buys over 75"}]}],
          "lines": [{"name": "Entry", "v": _r(p["uIn"], dec), "kind": "entry"},
                    {"name": "Stop", "v": _r(p["stop0"], dec), "kind": "stop"}], "marks": [], "checks": []}
    if p.get("target"):
        ch["lines"].append({"name": "Quick target", "v": _r(p["target"], dec), "kind": "target"})
    ch["marks"].append({"i": i_in - lo, "kind": "buy" if d > 0 else "short", "price": _r(p["uIn"], dec),
                        "label": "%s at %s" % (side_word, _fmt(p["uIn"]))})
    w = p.get("why") or {}
    ch["checks"] = [{"rule": "Signal", "value": intraday.SETUP_NAMES.get(p["setup"], p["setup"]), "ok": True},
                    {"rule": "Risk : reward", "value": "1:%s" % p["rr"] if p.get("rr") else "no fixed target", "ok": True},
                    {"rule": "EMAs", "value": w.get("stack", ""), "ok": True},
                    {"rule": "VWAP", "value": "%s by %s" % ("above" if (w.get("gap") or 0) >= 0 else "below", _fmt(abs(w.get("gap") or 0))), "ok": True},
                    {"rule": "RSI 14", "value": str(w.get("rsi", "")), "ok": True},
                    {"rule": "Stop", "value": "%s, %.1f one-minute ranges away" % (_fmt(p["stop0"]), intraday.STOP_ATR), "ok": True}]
    head = {"strategy": "bots", "strategyName": "%s bot · %s" % (intraday.BOTS.get(p["bot"], {}).get("name", p["bot"]),
                                                                  intraday.SETUP_NAMES.get(p["setup"], p["setup"])),
            "setup": p["setup"], "bot": p["bot"], "sym": p["sym"], "symbol": intraday.describe(p), "kind": p["inst"],
            "side": "long" if d > 0 else "short", "opened": p["inT"], "status": "open", "entryPrice": p.get("inPx"),
            "units": p.get("units"), "pid": "%s:%s" % (p["bot"], p["sym"])}
    ch.update(head)
    if tr:
        ch["marks"].append({"i": i_out - lo, "kind": "sell" if d > 0 else "cover", "price": _r(tr["uOut"], dec),
                            "label": "%s at %s" % ("Sold" if d > 0 else "Covered", _fmt(tr["uOut"]))})
        ch.update({"status": "closed", "closedAt": tr["outT"], "exit": tr["exit"], "pnlCad": tr["pnlCad"], "pct": tr["pct"]})
    return ch


# ---------------------------------------------------------------- storage
class ChartBook:
    """docs/charts.json: loaded only when a chart changes, saved after the main records."""

    def __init__(self, store=None):
        self.store = store
        self.data = None
        self.version = None
        self.changed = False

    def _sub(self):
        s = self.store
        if isinstance(s, GitHubStore):
            return GitHubStore(s.repo, s.token, path=CHARTS_PATH, branch=s.branch, compact=True)
        if isinstance(s, LocalStore):
            import os
            return LocalStore(os.path.join(os.path.dirname(os.path.abspath(s.path)), "charts.json"), compact=True)
        return None

    def load(self):
        if self.data is not None:
            return self.data
        self.data = {"charts": {}}
        sub = self._sub()
        if sub:
            try:
                d, v = sub.load()
                if isinstance(d, dict) and isinstance(d.get("charts"), dict):
                    self.data, self.version = d, v
            except Exception as e:
                log("Charts file unreadable, starting a new one: %s" % e)
        return self.data

    def get(self, cid):
        return self.load()["charts"].get(cid)

    def put(self, cid, ch, now):
        if not ch:
            return
        ch["id"] = cid
        ch["updated"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.load()["charts"][cid] = ch
        self.changed = True

    def prune(self, open_ids):
        ch = self.load()["charts"]
        keep = {k for k, c in ch.items() if k in open_ids and c.get("status") != "closed"}
        groups = {}
        for k, c in ch.items():
            if k not in keep:
                groups.setdefault(c.get("strategy"), []).append(c)
        for g in groups.values():
            g.sort(key=lambda c: str(c.get("updated")), reverse=True)
            keep |= {c["id"] for c in g[:KEEP_CLOSED]}
        for k in list(ch):
            if k not in keep:
                ch.pop(k)
                self.changed = True

    def save(self, message):
        if not self.changed or self.data is None:
            return True, "charts unchanged"
        sub = self._sub()
        if not sub:
            return False, "no chart store"
        self.data["savedAt"] = dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        ok, msg = sub.save(self.data, self.version, message)
        return ok, "charts: " + msg
