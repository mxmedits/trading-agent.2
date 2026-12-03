/* Sending a request to the agent from the page: close a trade, flip a switch.
   With a GitHub token saved on this device, the request is sent in one tap (a GitHub issue, then a run of the
   agent so it acts within about a minute). Without one, GitHub's new-issue form opens filled in: tap Submit. */
(function(){
  "use strict";
  var KEY = "agentGithubToken";
  function slug(){
    var parts = location.pathname.split("/"), host = location.hostname.match(/^([^.]+)\.github\.io$/);
    return host ? host[1] + "/" + parts[1] : "mxmedits/trading-agent.2";
  }
  function token(){ try { return localStorage.getItem(KEY) || ""; } catch (e) { return ""; } }
  function save(t){ try { if (t) localStorage.setItem(KEY, t); else localStorage.removeItem(KEY); } catch (e) {} }
  function link(title, body){
    return "https://github.com/" + slug() + "/issues/new?title=" + encodeURIComponent(title) + "&body=" + encodeURIComponent(body);
  }
  function openLink(url){
    var a = document.createElement("a"); a.href = url; a.target = "_blank"; a.rel = "noopener";
    document.body.appendChild(a); a.click(); a.remove();
  }
  function headers(t){
    return {"Authorization": "Bearer " + t, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"};
  }
  function why(status){
    if (status === 401) return "GitHub didn't accept the saved token (expired or mistyped). Connect again.";
    if (status === 403 || status === 404) return "The saved token can't open issues on this repository. Give it Issues: Read and write for trading-agent.2.";
    return "GitHub answered " + status + ". Try again in a minute.";
  }
  // Returns a promise of {ok, via: "api" | "link", fast, message}
  function send(title, body){
    var t = token();
    if (!t){ openLink(link(title, body)); return Promise.resolve({ok: true, via: "link"}); }
    var api = "https://api.github.com/repos/" + slug();
    return fetch(api + "/issues", {method: "POST", headers: headers(t), body: JSON.stringify({title: title, body: body})})
      .then(function(r){
        if (r.status !== 201) return {ok: false, via: "api", message: why(r.status)};
        return fetch(api + "/actions/workflows/agent.yml/dispatches", {method: "POST", headers: headers(t),
                     body: JSON.stringify({ref: "main", inputs: {command: "run"}})})
          .then(function(d){ return {ok: true, via: "api", fast: d.status === 204}; })
          .catch(function(){ return {ok: true, via: "api", fast: false}; });
      })
      .catch(function(){ return {ok: false, via: "api", message: "Couldn't reach GitHub. Check the connection and try again."}; });
  }
  function check(t){
    return fetch("https://api.github.com/repos/" + slug(), {headers: headers(t)})
      .then(function(r){ return r.status === 200 ? r.json().then(function(j){ return {ok: true, push: !!(j.permissions || {}).push}; }) : {ok: false, message: why(r.status)}; })
      .catch(function(){ return {ok: false, message: "Couldn't reach GitHub."}; });
  }
  window.AgentActions = {send: send, token: token, save: save, link: link, slug: slug, check: check};
})();
