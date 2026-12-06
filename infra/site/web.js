// Sign-in, and the signed-in panels: your chat, your memory, and the report gate (ADR-0025).
//
// Sign-in: Cognito's hosted page, the authorization code flow with PKCE. The page makes a
// random secret (the "verifier"), sends only its SHA-256 hash to the sign-in page, and later
// proves it knows the secret when it swaps the one-time code for tokens. A stolen code is
// useless without the secret. There is no client secret: a browser cannot keep one.
// "Continue with Google" (ADR-0028) is the same flow plus identity_provider=Google: Cognito
// sends the browser straight to Google, with no Cognito form. Shown only if config.json says
// google: true. The name shown comes from the server (/api/reports "you"), never the e-mail.
//
// Tokens live in sessionStorage, never localStorage: they last only while this tab is open,
// other tabs and sites cannot read them, and nothing stays on the computer after the tab is
// closed. The refresh token is not kept at all: after 60 minutes you sign in again.
//
// Roles shown here (who sees the approve button) are read from the token for display only.
// The server checks the role again on every decision; hiding a button is not security.
// Every value is inserted with textContent, never as HTML. A report page is shown inside a
// sandboxed iframe (its own origin, so it cannot read this page or its tokens).
(function () {
  "use strict";
  var KEY = "aref.auth", PKCE = "aref.pkce";
  var cfg = null, tok = null, thread = null, openReport = null, poll = null;
  var A = window.ArAnswer;

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) { return A.el(tag, cls, text); }
  function show(id, on) { $(id).hidden = !on; }

  // --- PKCE and tokens -----------------------------------------------------------------------
  function b64url(bytes) {
    var s = ""; bytes.forEach(function (b) { s += String.fromCharCode(b); });
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function random(n) { var a = new Uint8Array(n); crypto.getRandomValues(a); return b64url(a); }
  function sha256(text) {
    return crypto.subtle.digest("SHA-256", new TextEncoder().encode(text))
      .then(function (h) { return b64url(new Uint8Array(h)); });
  }
  function claims(jwt) {        // display only: the server verifies, the page just reads
    try { return JSON.parse(atob(jwt.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))); }
    catch (e) { return {}; }
  }
  function home() { return window.location.origin + "/"; }

  function signIn(provider) {    // provider "Google", or nothing for the test-account form
    var verifier = random(48), state = random(16);
    sessionStorage.setItem(PKCE, JSON.stringify({ verifier: verifier, state: state }));
    sha256(verifier).then(function (challenge) {
      var q = new URLSearchParams({ response_type: "code", client_id: cfg.client_id,
        redirect_uri: home(), scope: cfg.scope, state: state,
        code_challenge_method: "S256", code_challenge: challenge });
      if (provider) q.set("identity_provider", provider);
      window.location.assign(cfg.domain + "/oauth2/authorize?" + q.toString());
    });
  }

  function finishSignIn(code, state) {
    var saved = JSON.parse(sessionStorage.getItem(PKCE) || "null");
    sessionStorage.removeItem(PKCE);
    window.history.replaceState(null, "", "/");          // the code is single-use: drop it
    if (!saved || saved.state !== state) return Promise.resolve(false);
    return fetch(cfg.domain + "/oauth2/token", { method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "authorization_code", client_id: cfg.client_id,
        code: code, redirect_uri: home(), code_verifier: saved.verifier }).toString() })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        if (!j || !j.access_token) return false;
        tok = { access: j.access_token, exp: Date.now() + (j.expires_in - 60) * 1000 };
        sessionStorage.setItem(KEY, JSON.stringify(tok));
        return true;
      });
  }

  function signOut() {
    sessionStorage.removeItem(KEY); tok = null;
    window.location.assign(cfg.domain + "/logout?" +
      new URLSearchParams({ client_id: cfg.client_id, logout_uri: home() }).toString());
  }

  function api(method, path, body) {
    if (!tok || Date.now() > tok.exp) { signedOut("Your sign-in has expired. Please sign in again."); return Promise.reject(); }
    var opt = { method: method, headers: { authorization: "Bearer " + tok.access } };
    if (body !== undefined) { opt.headers["content-type"] = "application/json"; opt.body = JSON.stringify(body); }
    return fetch(path, opt).then(function (r) {
      if (r.status === 401) { signedOut("Please sign in again."); throw new Error("401"); }
      return r.json().then(function (j) { return { code: r.status, j: j }; });
    });
  }

  // --- what a signed-in person sees ---------------------------------------------------------
  var GOOGLE = ["google-in", "google-in-hero", "google-cap"];
  var PANELS = ["hello", "me", "memory-sec", "reports-sec", "sign-out", "who"];
  function signedOut(msg) {
    sessionStorage.removeItem(KEY); tok = null;
    PANELS.forEach(function (id) { show(id, false); });
    show("ask", true); show("sign-in", true); show("sign-in-hero", true);
    GOOGLE.forEach(function (id) { show(id, cfg.google === true); });
    show("invite-cap", cfg.google !== true);     // Google off: only invited test users
    if (msg) $("who-note").textContent = msg;
  }

  function isApprover() { return (claims(tok.access)["cognito:groups"] || []).indexOf("approver") >= 0; }

  function who(name) {          // header: initial, name, role badge; the workspace greeting
    var approver = isApprover();
    $("who").title = "Signed in as " + name + (approver ? " (approver)" : "");
    $("who-name").textContent = name;
    $("who-av").textContent = (name.match(/[A-Za-z0-9]/) || ["?"])[0].toUpperCase();
    show("who-role", approver);
    var h = new Date().getHours();
    $("greet").textContent = (h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening") +
      (/^(a Google user|you)$/.test(name) ? "" : ", " + name);
    $("role-line").textContent = approver
      ? "You are an approver: you can publish or reject reports that someone else started."
      : "You can ask questions and start report runs. An approver publishes them.";
  }

  function signedIn() {
    var u = claims(tok.access).username || "";
    who(/^google_/i.test(u) ? "a Google user" : (u || "you"));   // the server sends the first name
    $("who-note").textContent = "";
    PANELS.forEach(function (id) { show(id, true); });
    show("ask", false); show("sign-in", false); show("sign-in-hero", false);
    GOOGLE.forEach(function (id) { show(id, false); });
    loadThreads(); loadMemory(); loadReports();
  }

  // --- your chat ----------------------------------------------------------------------------
  function loadThreads() {
    api("GET", "/api/me/threads").then(function (res) {
      var ul = $("threads"); ul.textContent = "";
      (res.j.threads || []).forEach(function (t) {
        var b = el("button", "linkish" + (t.id === thread ? " on" : ""),
          t.title + " · " + t.turns + (t.turns === 1 ? " turn" : " turns"));
        b.type = "button";
        b.addEventListener("click", function () { openThread(t.id); });
        var li = el("li"); li.appendChild(b); ul.appendChild(li);
      });
      $("k-threads").textContent = String((res.j.threads || []).length);
      if (!ul.children.length) ul.appendChild(el("li", "hint", "No threads yet."));
    }).catch(function () {});
  }

  function openThread(id) {
    thread = id; $("me-answer").hidden = true; $("read-as").hidden = true;
    api("GET", "/api/me/threads/" + encodeURIComponent(id)).then(function (res) {
      var box = $("turns"); box.textContent = "";
      $("thread-label").textContent = res.code === 200 ? "Thread: " + res.j.title : "New thread";
      (res.j.turns || []).forEach(function (t) {        // your question on the right, the answer on the left
        var d = el("div", "turn");
        var q = el("div", "bubble you"); q.appendChild(el("p", "qtext", t.message)); d.appendChild(q);
        if (t.standalone && t.standalone !== t.message) d.appendChild(el("p", "readas", "Read as: " + t.standalone));
        var a = el("div", "bubble bot");
        a.appendChild(el("span", "pill " + (PILL[t.status] || "unavailable"), t.status));
        a.appendChild(el("p", null, t.text || "")); d.appendChild(a);
        box.appendChild(d);
      });
      show("starters", !(res.j.turns || []).length);
      loadThreads();
    }).catch(function () {});
  }

  function newThread() {
    thread = null; $("turns").textContent = ""; $("thread-label").textContent = "New thread"; show("starters", true);
    $("me-answer").hidden = true; $("read-as").hidden = true; loadThreads();
  }

  function meAsk(message) {
    var box = $("me-answer"); $("me-btn").disabled = true;
    box.hidden = false; box.textContent = "Working: rewriting, one query or one tool, checking the numbers…";
    var body = { message: message }; if (thread) body.thread = thread;
    api("POST", "/api/me/ask", body).then(function (res) {
      var t = res.j;
      if (res.code !== 200) { A.render(box, message, res.code, t, function () {}); return; }
      thread = t.thread || thread; show("starters", false);
      $("read-as").hidden = !t.read_as;
      $("read-as").textContent = t.read_as ? "Read as: " + t.read_as : "";
      A.render(box, message, 200, t.answer, function (o) { meAsk(o.rephrase || message); });
      loadThreads(); loadMemory();
    }).catch(function () {}).finally(function () { $("me-btn").disabled = false; });
  }

  // --- your memory --------------------------------------------------------------------------
  function loadMemory() {
    api("GET", "/api/me/memory").then(function (res) { $("memory").textContent = res.j.text || ""; })
      .catch(function () {});
  }

  // --- reports ------------------------------------------------------------------------------
  var LABEL = { queued: "Queued", running: "Drafting", paused: "Waiting for an approver",
                approved: "Published", rejected: "Rejected", failed: "Failed", stopped: "Stopped" };
  // colour of a status pill: report statuses and chat statuses (answered, clarify, refused, ...)
  var PILL = { approved: "answered", answered: "answered", paused: "wait", clarify: "clarify",
               queued: "busy", running: "busy", rejected: "refused", failed: "refused", refused: "refused",
               not_understood: "refused", error: "refused", stopped: "unavailable" };
  var MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function when(iso) {          // "5 Dec 2026, 13:21" in UTC, as the column says
    var d = new Date(iso); if (isNaN(d)) return iso || "";
    function two(n) { return (n < 10 ? "0" : "") + n; }
    return d.getUTCDate() + " " + MON[d.getUTCMonth()] + " " + d.getUTCFullYear() + ", " +
      two(d.getUTCHours()) + ":" + two(d.getUTCMinutes());
  }
  function person(name) {       // a small initial, then the name
    var s = el("span", "person"); s.appendChild(el("span", "av sm", (String(name).match(/[A-Za-z0-9]/) || ["?"])[0].toUpperCase()));
    s.appendChild(el("span", null, name)); return s;
  }

  function loadReports() {
    api("GET", "/api/reports").then(function (res) {
      var j = res.j, sel = $("skill");
      if (j.you && j.you.name) who(j.you.name);      // a Google user's first name, from the server
      if (!sel.options.length) (j.skills || []).forEach(function (s) { sel.appendChild(el("option", null, s)); });
      var tb = $("runs-body"); tb.textContent = "";
      var rs = j.reports || [];
      $("k-runs").textContent = String(rs.length);
      $("k-wait").textContent = String(rs.filter(function (r) { return r.status === "paused"; }).length);
      $("k-pub").textContent = String(rs.filter(function (r) { return r.status === "approved"; }).length);
      rs.forEach(function (r) {
        var tr = el("tr"); if (r.thread === openReport) tr.className = "on";
        var b = el("button", "linkish mono", r.thread); b.type = "button";
        b.addEventListener("click", function () { openRun(r.thread); });
        var td = el("td"); td.appendChild(b); tr.appendChild(td);
        td = el("td"); td.appendChild(el("span", "pill " + (PILL[r.status] || "unavailable"), LABEL[r.status] || r.status));
        tr.appendChild(td);
        td = el("td"); td.appendChild(person(r.mine ? "you" : (r.started_by_name || r.started_by))); tr.appendChild(td);
        td = el("td", "num", when(r.started_at)); td.title = r.started_at || ""; tr.appendChild(td);
        tb.appendChild(tr);
      });
      $("runs").hidden = !(j.reports || []).length;
    }).catch(function () {});
  }

  function startRun(e) {
    e.preventDefault();
    $("run-msg").textContent = "Starting…";
    api("POST", "/api/reports/run", { skill: $("skill").value }).then(function (res) {
      $("run-msg").textContent = res.code === 202
        ? "Queued. A report takes about a minute: it drafts each section, then checks every number."
        : (res.j.message || "Could not start.");
      loadReports();
      if (res.code === 202) openRun(res.j.thread);
    }).catch(function () {});
  }

  function openRun(id) {
    openReport = id; if (poll) { clearTimeout(poll); poll = null; }
    api("GET", "/api/reports/" + encodeURIComponent(id)).then(function (res) {
      if (openReport !== id) return;
      var r = res.j, box = $("report"); box.hidden = false; box.textContent = "";
      if (res.code !== 200) { box.appendChild(el("p", "atext", r.message || "Not found.")); return; }
      var head = el("div", "head");
      head.appendChild(el("span", "pill " + (PILL[r.status] || "unavailable"), LABEL[r.status] || r.status));
      head.appendChild(el("span", "route", r.skill + " · started by " + (r.mine ? "you" : (r.started_by_name || r.started_by))));
      box.appendChild(head);
      var s = r.summary;
      if (s) box.appendChild(el("p", "route", s.sections + " sections · " + s.numbers_checked +
        " numbers checked · " + s.unverified + " unverified · " + s.llm_calls + " model calls · $" +
        Number(s.usd || 0).toFixed(5)));
      if (r.error) box.appendChild(el("p", "route", "Why: " + r.error));
      if (r.decided_by) box.appendChild(el("p", "route", "Decided by " + (r.decided_by_name || r.decided_by)));
      if (r.status === "paused") box.appendChild(gate(r));
      if (r.html) {
        var f = el("iframe", "preview"); f.title = "Report page";
        f.setAttribute("sandbox", "allow-scripts");       // scripts run, but in their own origin
        f.srcdoc = r.html; box.appendChild(f);
      }
      if (r.status === "queued" || r.status === "running") {
        box.appendChild(el("p", "hint", "Checking again in 5 seconds…"));
        poll = setTimeout(function () { openRun(id); loadReports(); }, 5000);
      }
    }).catch(function () {});
  }

  function gate(r) {
    var d = el("div", "gate");
    if (!isApprover()) {
      d.appendChild(el("p", "hint", "Only an approver can publish or reject this report."));
      return d;
    }
    var note = el("input"); note.type = "text"; note.maxLength = 500; note.placeholder = "A note for the audit (optional)";
    var ok = el("button", "btn primary", "Approve and publish"), no = el("button", "btn", "Reject");
    ok.type = no.type = "button";
    function decide(what) {
      ok.disabled = no.disabled = true;
      api("POST", "/api/reports/" + encodeURIComponent(r.thread) + "/decision", { decision: what, note: note.value })
        .then(function (res) {
          if (res.code !== 200) d.appendChild(el("p", "refusal", res.j.message || "Refused."));
          else { openRun(r.thread); loadReports(); }
        }).catch(function () {}).finally(function () { ok.disabled = no.disabled = false; });
    }
    ok.addEventListener("click", function () { decide("approve"); });
    no.addEventListener("click", function () { decide("reject"); });
    d.appendChild(note); d.appendChild(ok); d.appendChild(no);
    return d;
  }

  // --- start --------------------------------------------------------------------------------
  function signInTest() { signIn(); }
  function signInGoogle() { signIn("Google"); }
  $("sign-in").addEventListener("click", signInTest);
  $("sign-in-hero").addEventListener("click", signInTest);   // the same sign-in, offered in the hero
  $("google-in").addEventListener("click", signInGoogle);
  $("google-in-hero").addEventListener("click", signInGoogle);
  $("sign-out").addEventListener("click", signOut);
  $("new-thread").addEventListener("click", newThread);
  $("me-form").addEventListener("submit", function (e) {
    e.preventDefault(); var q = $("me-q").value.trim(); if (q) meAsk(q);
  });
  $("run-form").addEventListener("submit", startRun);
  // suggestion chips in the chat and memory panels only fill the chat box; Ask sends it
  document.querySelectorAll("#starters button, #mem-chips button").forEach(function (b) {
    b.addEventListener("click", function () { var q = $("me-q"); q.value = b.getAttribute("data-q"); q.focus(); });
  });

  fetch("/config.json").then(function (r) { return r.ok ? r.json() : {}; }).catch(function () { return {}; })
    .then(function (c) {
      if (c && c.env) {                              // dev or prod, from Terraform
        $("env-tag").textContent = c.env;
        if (c.env === "prod") $("env-word").textContent = "Production";
      }
      cfg = c && c.auth;
      if (!cfg) return;                              // sign-in is off here: the public page only
      var q = new URLSearchParams(window.location.search);
      var done = q.get("code") ? finishSignIn(q.get("code"), q.get("state")) : Promise.resolve(false);
      done.then(function () {
        tok = tok || JSON.parse(sessionStorage.getItem(KEY) || "null");
        if (tok && Date.now() < tok.exp) signedIn(); else signedOut();
      });
    });
})();
