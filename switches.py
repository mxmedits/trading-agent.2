"""Strategy switches you flip from the page, and the rules every strategy has to pass to trade the account.

Switching from the page: a tap signs the change on your device and sends it straight to the agent (commands.py), with
no GitHub step. The older way still works as a backup: an issue written by the repository's owner with
"switch: rsi5=off" or "close: QNT" in it (or a title like "Turn off RSI(5) pullback", "Close QNT"), and
"Reset phones" to forget every paired device. The agent applies it, replies "Done" and closes the issue.
Issues from anyone else are ignored. No password or key is ever stored in the page.

Every strategy also has to earn its place:
  - its backtest, after costs, must beat simply holding the S&P 500 over the same years, or it doesn't trade the account;
  - it risks 2% a trade until it has 50 closed live trades with a positive average result, then the account's 5%.
The intraday bots trade their own study money, never the account.
"""
import json
import re

from core import http, log, SETUP_NAMES

SETUPS = ["breakout", "pullback", "news", "earnings", "breakdown", "rally_short", "news_short", "earnings_short"]
BOT_KEYS = ["options", "stocks", "etfs", "futures", "commodities", "crypto"]
BOT_NAMES = {"options": "Options bot", "stocks": "Stocks bot", "etfs": "ETFs bot", "futures": "Futures bot",
             "commodities": "Commodities bot", "crypto": "Crypto bot"}

NAMES = {"daily": "Daily setups", "rsi5": "RSI(5) pullback", "bots": "Intraday bots", "lab": "Strategy lab research",
         "labacct": "Strategy lab on the account"}
NAMES.update({"setup:" + s: SETUP_NAMES.get(s, s) for s in SETUPS})
NAMES.update({"bot:" + b: BOT_NAMES[b] for b in BOT_KEYS})
DEFAULTS = {k: True for k in NAMES}
DEFAULTS["setup:pullback"] = False      # switched off by the two-year backtest (it lost money in both years)

PROVING_RISK = 0.02                     # risk a trade until a strategy has proved itself live
PROVE_TRADES = 50


def settings(state):
    s = state.setdefault("settings", {})
    for k, v in DEFAULTS.items():
        s.setdefault(k, v)
    for k in list(s):
        if k not in DEFAULTS and not k.startswith(("lab:", "labacct:")):   # one lab bot, or one lab strategy on the account
            s.pop(k)
    return s


def on(state, key):
    return bool(settings(state).get(key, DEFAULTS.get(key, True)))


LINE = re.compile(r"^\s*switch:\s*([a-z0-9_:]+)\s*=\s*(on|off)\s*$", re.I | re.M)
CLOSE = re.compile(r"^\s*close:\s*(\S+)\s*$", re.I | re.M)
# The same requests written only in the title, for when an app drops the body: "Close BJ [BJ@2026-...]", "Turn off Options bot [bot:options]"
T_CLOSE = re.compile(r"^\s*close\s+(.+?)\s*(?:\[(\S+)\])?\s*$", re.I)
T_SWITCH = re.compile(r"^\s*turn\s+(on|off)\s+(.+?)\s*(?:\[([a-z0-9_:]+)\])?\s*$", re.I)
RESET = re.compile(r"^\s*reset\s+(phones|devices)\s*$", re.I)
ALIASES = {"options": "bot:options", "stocks": "bot:stocks", "etfs": "bot:etfs", "futures": "bot:futures",
           "commodities": "bot:commodities", "crypto": "bot:crypto", "intraday bots": "bots", "bots": "bots",
           "daily setups": "daily", "rsi(5) pullback": "rsi5", "rsi5": "rsi5", "breakout": "setup:breakout",
           "pullback": "setup:pullback", "news": "setup:news", "earnings": "setup:earnings", "breakdown (short)": "setup:breakdown",
           "failed rally (short)": "setup:rally_short", "bad news (short)": "setup:news_short", "weak earnings (short)": "setup:earnings_short"}


def name_to_key(name):
    n = name.strip().lower()
    for k, v in NAMES.items():
        if v.lower() == n:
            return k
    return ALIASES.get(n) or ALIASES.get(n.replace(" bot", "")) or ("setup:" + n.split(" (")[0].replace(" ", "_") if
                                                                    "setup:" + n.split(" (")[0].replace(" ", "_") in DEFAULTS else None)


def read_requests(state, repo, token, dry=False, on_close=None):
    """Apply switch and close requests from open issues written by the owner. Returns plain-words lines.
    on_close(position id) closes or queues a trade and returns what happened, in words."""
    if not repo or not token:
        return []
    h = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "trading-agent", "Content-Type": "application/json"}
    base = "https://api.github.com/repos/%s/issues" % repo
    try:
        s, b = http(base + "?state=open&per_page=50&sort=created&direction=asc", h, tries=1)
    except ConnectionError as e:
        log("Switch requests not read: %s" % e)
        return []
    if s != 200:
        log("Switch requests not read: GitHub answered %s" % s)
        return []
    seen = state.setdefault("switchSeen", [])
    done = []
    for i in json.loads(b):
        if "pull_request" in i or i["number"] in seen:
            continue
        found = LINE.findall(i.get("body") or "")
        closes = CLOSE.findall(i.get("body") or "")
        title = i.get("title") or ""
        reset = bool(RESET.match(title))
        if not found and not closes and not reset:
            m = T_CLOSE.match(title)
            if m:
                closes = [m.group(2) or m.group(1)]
            m = T_SWITCH.match(title)
            if m:
                key = (m.group(3) or name_to_key(m.group(2)) or "").lower()
                if key:
                    found = [(key, m.group(1))]
        if not found and not closes and not reset:
            continue
        seen.append(i["number"])
        if i.get("author_association") != "OWNER":
            log("Switch request #%d ignored: not from the owner" % i["number"])
            continue
        applied = []
        cur = settings(state)
        for key, val in found:
            key = key.lower()
            if key not in DEFAULTS:
                applied.append("%s isn't a switch I know" % key)
                continue
            cur[key] = val.lower() == "on"
            applied.append("%s is now %s" % (NAMES[key], "on" if cur[key] else "off"))
        for ident in closes:
            applied.append(on_close(ident) if on_close else "%s: closing isn't available here" % ident)
        if reset:
            c = state.setdefault("commands", {})
            c["devices"], c["pending"] = [], []
            applied.append("Forgot every paired device. The next device that closes a trade or flips a switch pairs itself")
        if found:
            msg = "Done: " + "; ".join(applied) + ". It applies from this check on." if applied else "Nothing to change."
        else:
            msg = " ".join(a.rstrip(".") + "." for a in applied) if applied else "Nothing to close."
        done.append(msg)
        if dry:
            continue
        try:
            http("%s/%d/comments" % (base, i["number"]), h, data=json.dumps({"body": msg}).encode(), method="POST", tries=1)
            http("%s/%d" % (base, i["number"]), h, data=json.dumps({"state": "closed", "state_reason": "completed"}).encode(),
                 method="PATCH", tries=1)
        except ConnectionError as e:
            log("Switch request #%d applied but not closed: %s" % (i["number"], e))
    state["switchSeen"] = seen[-200:]
    return done
