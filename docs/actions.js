/* Commands from this page to the agent, in one tap and without GitHub: close a trade, flip a switch.

   The first time you use it, this phone makes its own signing key (WebCrypto, P-256). The private half can't be
   copied out of the browser. Each command is signed and posted to the agent's ntfy.sh topic (a free relay); the
   agent acts on it at its next check, but only if a phone it trusts signed it. The first phone pairs by itself. */
(function(){
  "use strict";
  var DB = "agent-commands", STORE = "keys", PAIR_SENT = "agentPairSent";

  function idb(){
    return new Promise(function(res, rej){
      var r = indexedDB.open(DB, 1);
      r.onupgradeneeded = function(){ r.result.createObjectStore(STORE); };
      r.onsuccess = function(){ res(r.result); };
      r.onerror = function(){ rej(r.error); };
    });
  }
  function dbGet(k){ return idb().then(function(db){ return new Promise(function(res, rej){ var q = db.transaction(STORE).objectStore(STORE).get(k); q.onsuccess = function(){ res(q.result); }; q.onerror = function(){ rej(q.error); }; }); }); }
  function dbPut(k, v){ return idb().then(function(db){ return new Promise(function(res, rej){ var t = db.transaction(STORE, "readwrite"); t.objectStore(STORE).put(v, k); t.oncomplete = function(){ res(v); }; t.onerror = function(){ rej(t.error); }; }); }); }
  function b64(buf){ var s = "", a = new Uint8Array(buf); for (var i = 0; i < a.length; i++) s += String.fromCharCode(a[i]); return btoa(s); }
  function rand(n){ var a = new Uint8Array(n); crypto.getRandomValues(a); return Array.prototype.map.call(a, function(x){ return ("0" + x.toString(16)).slice(-2); }).join(""); }
  function deviceName(){
    var u = navigator.userAgent;
    var dev = /iPhone/.test(u) ? "iPhone" : /iPad/.test(u) ? "iPad" : /Android/.test(u) ? "Android phone" : /Mac/.test(u) ? "Mac" : /Windows/.test(u) ? "Windows PC" : /Linux/.test(u) ? "computer" : "device";
    var br = /CriOS|Chrome/.test(u) && !/Edg/.test(u) ? "Chrome" : /FxiOS|Firefox/.test(u) ? "Firefox" : /Edg/.test(u) ? "Edge" : /Safari/.test(u) ? "Safari" : "browser";
    return dev + " (" + br + ")";
  }
  var devP = null;
  function device(){
    if (devP) return devP;
    devP = dbGet("device").then(function(d){
      if (d && d.keys) return d;
      return crypto.subtle.generateKey({name: "ECDSA", namedCurve: "P-256"}, false, ["sign", "verify"]).then(function(kp){
        return crypto.subtle.exportKey("spki", kp.publicKey).then(function(spki){
          return dbPut("device", {id: rand(12), keys: kp, pub: b64(spki), name: deviceName()});
        });
      });
    });
    devP.catch(function(){ devP = null; });
    return devP;
  }
  function canon(m){ return ["v", "kind", "target", "val", "ts", "nonce", "dev"].map(function(k){ return m[k] == null ? "" : String(m[k]); }).join("|"); }
  function signed(d, kind, target, val){
    var m = {v: 1, kind: kind, target: target || "", val: val == null ? "" : String(val), ts: Date.now(), nonce: rand(12), dev: d.id};
    return crypto.subtle.sign({name: "ECDSA", hash: "SHA-256"}, d.keys.privateKey, new TextEncoder().encode(canon(m)))
      .then(function(sig){ m.sig = b64(sig); return m; });
  }
  function post(c, m){
    return fetch((c.relay || "https://ntfy.sh") + "/" + c.topic, {method: "POST", body: JSON.stringify(m)})
      .then(function(r){ return r.ok; }, function(){ return false; });
  }
  function status(state){
    var c = (state || {}).commands || {};
    return device().then(function(d){
      var paired = (c.devices || []).some(function(x){ return x.id === d.id; });
      var waiting = (c.pending || []).some(function(x){ return x.id === d.id; });
      return {device: d, paired: paired, waiting: waiting, others: c.devices || [], pending: c.pending || []};
    });
  }
  function pairSentAt(){ try { return +localStorage.getItem(PAIR_SENT) || 0; } catch (e) { return 0; } }
  var OFFLINE = "Couldn't reach the agent's relay (ntfy.sh). Check the connection and try again.";
  // send(state, "close", "QNT@2026-...", "") -> {ok, nonce, first, message}
  //   kind: close (target = trade id), switch (target = switch key, val on|off), approve / forget (target = device id), pair
  function send(state, kind, target, val){
    var c = (state || {}).commands || {};
    if (!c.topic) return Promise.resolve({ok: false, message: "The agent turns this on at its next check, in a few minutes. Try again then."});
    if (!(window.crypto && crypto.subtle && window.indexedDB)) return Promise.resolve({ok: false, message: "This browser can't sign commands. Open the page in Safari or Chrome."});
    return status(state).then(function(st){
      var d = st.device, nobody = !st.others.length, chain = Promise.resolve(true);
      if (!st.paired && !st.waiting && Date.now() - pairSentAt() > 30 * 60000){
        chain = signed(d, "pair", "", d.name).then(function(pm){ pm.pub = d.pub; return post(c, pm); })
          .then(function(ok){ if (ok){ try { localStorage.setItem(PAIR_SENT, String(Date.now())); } catch (e) {} } return ok; });
      }
      return chain.then(function(ok){
        if (!ok) return {ok: false, message: OFFLINE};
        if (kind === "pair") return {ok: true, first: nobody};
        if (!st.paired && !nobody){
          var names = st.others.map(function(x){ return x.name; }).join(" or ");
          return {ok: false, approve: true, message: "This device needs approving first. On your " + names + ", open this page and tap Approve under Strategies, then tap here again."};
        }
        return signed(d, kind, target, val).then(function(m){ return post(c, m).then(function(ok2){
          return ok2 ? {ok: true, nonce: m.nonce, first: !st.paired} : {ok: false, message: OFFLINE};
        }); });
      });
    }).catch(function(e){ return {ok: false, message: "Couldn't sign the command on this device (" + (e && e.message || e) + ")."}; });
  }
  // what the agent said about a command, once it has acted
  function result(state, nonce){
    var done = ((state || {}).commands || {}).done || [];
    for (var i = done.length - 1; i >= 0; i--) if (done[i].nonce === nonce) return done[i].text;
    return null;
  }
  window.AgentActions = {send: send, status: status, result: result, deviceName: deviceName, pairSentAt: pairSentAt};
})();
