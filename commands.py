"""Commands from your page, in one tap and without GitHub: close a trade, flip a switch.

The page posts each command to a topic on ntfy.sh (a free message relay that needs no account). The topic is public,
so every command is signed with a key made on your phone the first time you use it (WebCrypto, P-256). The private
half never leaves the phone. The agent acts only on commands signed by a phone it trusts:
  - the first phone that pairs is trusted automatically, and the agent says so in the alerts;
  - a later phone waits until you approve it from a trusted one (or from GitHub with "switch" style issues);
  - commands older than 6 hours, from the future, or seen before are refused.
The agent reads the topic at the start of every check (every 5 minutes in market hours, 10 otherwise).
"""
import base64
import datetime as dt
import json
import secrets

from core import http, log

RELAY = "https://ntfy.sh"
MAX_AGE = 6 * 3600
KEEP_DONE = 40


def book(state):
    c = state.setdefault("commands", {})
    if not c.get("topic"):
        c["topic"] = "mx-agent-" + secrets.token_hex(12)
    for k in ("devices", "pending", "nonces", "done"):
        c.setdefault(k, [])
    c["relay"] = RELAY
    return c


def canon(m):
    """What a phone signs: the same fields in the same order on both sides."""
    return "|".join(str(m.get(k, "")) for k in ("v", "kind", "target", "val", "ts", "nonce", "dev"))


def verify(pub_b64, m):
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        from cryptography.hazmat.primitives.serialization import load_der_public_key
        key = load_der_public_key(base64.b64decode(pub_b64))
        raw = base64.b64decode(m.get("sig") or "")
        if len(raw) != 64:
            return False
        sig = utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        key.verify(sig, canon(m).encode(), ec.ECDSA(hashes.SHA256()))
        return True
    except ImportError:
        log("Commands not checked: the cryptography library is missing")
        return False
    except Exception:
        return False


def poll(c):
    url = "%s/%s/json?poll=1&since=%s" % (RELAY, c["topic"], c.get("since") or "12h")
    try:
        s, b = http(url, {"Accept": "application/x-ndjson"}, tries=2, timeout=20)
    except ConnectionError as e:
        log("Commands not read: %s" % e)
        return []
    if s != 200:
        log("Commands not read: the relay answered %s" % s)
        return []
    out = []
    for line in b.decode("utf-8", "replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("event") != "message":
            continue
        c["since"] = e.get("id") or c.get("since")
        try:
            m = json.loads(e.get("message") or "")
        except ValueError:
            continue
        if isinstance(m, dict):
            out.append(m)
    return out[-100:]


def handle(state, now, on_close, on_switch):
    """Act on new signed commands. Returns plain-words lines of what happened."""
    c = book(state)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    now_s = (now - dt.datetime(1970, 1, 1)).total_seconds()
    c["pending"] = [p for p in c["pending"] if p.get("until", "") > stamp]
    results = []
    for m in poll(c):
        nonce = str(m.get("nonce", ""))[:48]
        if not nonce or nonce in c["nonces"]:
            continue
        try:
            ts = float(m.get("ts", 0)) / 1000
        except (TypeError, ValueError):
            continue
        if not (-600 < now_s - ts < MAX_AGE):
            continue
        dev, kind = str(m.get("dev", ""))[:48], m.get("kind")
        if kind == "pair":
            pub = str(m.get("pub", ""))
            if not verify(pub, m):
                continue
            c["nonces"].append(nonce)
            if any(d["id"] == dev for d in c["devices"]):
                continue
            name = str(m.get("val", ""))[:40] or "a phone"
            if not c["devices"]:
                c["devices"].append({"id": dev, "pub": pub, "name": name, "added": stamp})
                results.append(("Paired %s: closes and switches from it now act directly" % name, nonce))
            elif not any(p["id"] == dev for p in c["pending"]):
                until = (now + dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
                c["pending"].append({"id": dev, "pub": pub, "name": name, "asked": stamp, "until": until})
                results.append(("%s asked to pair: approve it on your paired device" % name, nonce))
            continue
        d = next((d for d in c["devices"] if d["id"] == dev), None)
        if not d or not verify(d["pub"], m):
            continue
        c["nonces"].append(nonce)
        target = str(m.get("target", ""))[:120]
        if kind == "close":
            text = on_close(target)
        elif kind == "switch":
            text = on_switch(target, str(m.get("val")) == "on")
        elif kind == "approve":
            p = next((p for p in c["pending"] if p["id"] == target), None)
            if p:
                c["pending"].remove(p)
                c["devices"].append({"id": p["id"], "pub": p["pub"], "name": p["name"], "added": stamp})
                text = "Paired %s" % p["name"]
            else:
                text = "That phone isn't waiting any more"
        elif kind == "forget":
            before = len(c["devices"])
            c["devices"] = [x for x in c["devices"] if x["id"] != target]
            c["pending"] = [x for x in c["pending"] if x["id"] != target]
            text = "Removed that device" if len(c["devices"]) < before else "Removed that request"
        else:
            continue
        results.append((text, nonce))
    c["nonces"] = c["nonces"][-300:]
    for text, nonce in results:
        c["done"].append({"nonce": nonce, "at": stamp, "text": text})
    c["done"] = c["done"][-KEEP_DONE:]
    return [t for t, _ in results]
