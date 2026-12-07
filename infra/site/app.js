// The ask page: send a question, show the checked answer and its working.
// Everything shown comes from the API's JSON. Nothing is computed or invented here, and
// every value is inserted with textContent, never as HTML.
(function () {
  "use strict";
  var form = document.getElementById("ask-form");
  var input = document.getElementById("q");
  var btn = document.getElementById("ask-btn");
  var box = document.getElementById("answer");
  var budget = document.getElementById("budget");
  var STATUS = { answered: "Answered", clarify: "Asks back", refused: "Refused",
                 not_understood: "Not found", unavailable: "Unavailable", error: "Error" };
  var ROUTE = { sql: "from the warehouse (one read-only SQL query)",
                documents: "from product documents",
                forecast: "from the forecast store (one forecast tool, over MCP)",
                graph: "from the knowledge graph (one read-only Cypher query, Amazon Neptune)" };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  function num(v) {
    if (typeof v !== "number") return v === null || v === undefined ? "" : String(v);
    return Number.isInteger(v) ? v.toLocaleString("en-US")
      : v.toLocaleString("en-US", { maximumFractionDigits: 2 });
  }

  function health() {
    fetch("/api/health").then(function (r) { return r.json(); }).then(function (h) {
      if (!h.enabled) { budget.textContent = "Paused by the owner."; return; }
      var t = h.today || {};
      var parts = [];
      if (typeof t.calls === "number") parts.push("Today: " + t.calls + " of " + t.call_cap + " questions used.");
      var fs = h.forecast_store;
      if (fs && fs.have_copy === false && fs.checked_seconds_ago !== null) parts.push("No forecast store loaded yet.");
      parts.push('Data runs from Dec 2010 to Jan 2014, so "this quarter" means the latest quarter in the data.');
      budget.textContent = parts.join(" ");
    }).catch(function () {});
  }

  function ask(question, metric) {
    btn.disabled = true;
    box.hidden = false;
    box.textContent = "";
    var w = el("p", "route"); w.appendChild(el("span", "spin"));
    w.appendChild(document.createTextNode(" Working: understanding the question, one query or one tool, checking the numbers…"));
    box.appendChild(w);
    var body = { question: question };
    if (metric) body.metric = metric;
    fetch("/api/ask", { method: "POST", headers: { "content-type": "application/json" },
                        body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { code: r.status, j: j }; }); })
      .then(function (res) { show(question, res.code, res.j); })
      .catch(function () { show(question, 0, { message: "Could not reach the API. Try again in a moment." }); })
      .finally(function () { btn.disabled = false; health(); });
  }

  function table(columns, rows) {
    var wrap = el("div", "scroll"), t = el("table"), thead = el("thead"), tr = el("tr");
    columns.forEach(function (c) { tr.appendChild(el("th", null, c)); });
    thead.appendChild(tr); t.appendChild(thead);
    var tb = el("tbody");
    rows.forEach(function (r) {
      var row = el("tr");
      r.forEach(function (v) { row.appendChild(el("td", typeof v === "number" ? "num" : null, num(v))); });
      tb.appendChild(row);
    });
    t.appendChild(tb); wrap.appendChild(t);
    return wrap;
  }

  // One line per forecast row: the middle forecast and its 80% range, all read from the row.
  function ranges(a) {
    var c = a.columns || [], i50 = c.indexOf("p50"), i10 = c.indexOf("p10"), i90 = c.indexOf("p90");
    if (i50 < 0 || i10 < 0 || i90 < 0) return null;
    var list = el("div");
    (a.rows || []).slice(0, 12).forEach(function (r) {
      var labels = r.filter(function (v) { return typeof v === "string"; });
      var p = el("p", "range");
      p.appendChild(document.createTextNode(labels.join(", ") + ": expected "));
      p.appendChild(el("b", null, num(r[i50]) + " units"));
      p.appendChild(document.createTextNode(", 80% range " + num(r[i10]) + " to " + num(r[i90])));
      list.appendChild(p);
    });
    return list;
  }

  // "Understood as": how each word group was read, before any model call. Every line comes
  // from the API (chat.understood); the source says where the meaning came from.
  var SOURCE = { "governed metric": "Governed metric", "knowledge graph": "Knowledge graph",
                 "time rule": "Time rule" };
  function understoodBox(lines) {
    var d = el("div", "understood");
    d.appendChild(el("p", "ulabel", "Understood as"));
    var ul = el("ul");
    lines.forEach(function (u) {
      var li = el("li");
      if (u.words) li.appendChild(el("span", "uwords", "“" + u.words + "”"));
      li.appendChild(el("b", null, u.meaning));
      li.appendChild(el("span", "usrc " + (u.source || "").replace(/ /g, "-"), SOURCE[u.source] || u.source));
      if (u.detail) li.appendChild(el("span", "udetail", u.detail));
      ul.appendChild(li);
    });
    d.appendChild(ul);
    return d;
  }

  function provenance(a) {
    var line = (a.assumptions || []).filter(function (s) { return s.indexOf("provenance: ") === 0; })[0];
    return line ? line.slice("provenance: ".length) : null;
  }

  function show(question, code, a) {
    render(box, question, code, a, function (o) {
      if (o.rephrase) input.value = o.rephrase;
      ask(o.rephrase || question, o.metric);
    });
  }

  // Draw one answer into "box". Shared with web.js (the signed-in chat): "onOption" is
  // what a click on a clarifying option does.
  function render(box, question, code, a, onOption) {
    box.textContent = "";
    if (code !== 200) {
      var h = el("div", "head"); h.appendChild(el("span", "pill error", code === 429 ? "Budget" : "Unavailable"));
      box.appendChild(h);
      box.appendChild(el("p", "atext", a.message || "Something went wrong."));
      return;
    }
    var head = el("div", "head");
    head.appendChild(el("span", "pill " + a.status, STATUS[a.status] || a.status));
    if (ROUTE[a.route]) head.appendChild(el("span", "route", ROUTE[a.route]));
    box.appendChild(head);
    box.appendChild(el("p", "qtext", question));
    box.appendChild(el("p", "atext", a.text));
    if (a.understood && a.understood.length) box.appendChild(understoodBox(a.understood));

    if (a.options && a.options.length) {
      var opts = el("div", "options");
      a.options.forEach(function (o) {
        var b = el("button", "btn", o.label); b.type = "button";
        b.addEventListener("click", function () { onOption(o); });
        opts.appendChild(b);
      });
      box.appendChild(opts);
    }

    if (a.route === "forecast" && a.status === "answered") {
      var r = ranges(a);
      if (r) box.appendChild(r);
      var prov = provenance(a);
      if (prov) box.appendChild(el("p", "prov", "Made by: " + prov));
    }

    if (a.rows && a.columns && a.columns.length && (a.rows.length > 1 || a.route === "forecast")) {
      box.appendChild(table(a.columns, a.rows));
      if (a.rows_truncated) box.appendChild(el("p", "hint", "First 50 rows shown."));
    }

    if (a.citations && a.citations.length) {
      var cs = el("ul", "list");
      a.citations.forEach(function (c) { cs.appendChild(el("li", null, "Source: " + c.title)); });
      box.appendChild(cs);
    }

    var work = el("details"); work.appendChild(el("summary", null, "Show the work"));
    if (a.tool) {
      work.appendChild(el("p", "route", "The forecast tool the model picked (code checked it" +
        (a.tool.repaired ? ", after one repair" : "") + "):"));
      work.appendChild(el("pre", null, a.tool.name + " " + JSON.stringify(a.tool.arguments)));
    }
    if (a.sql) {
      work.appendChild(el("p", "route", "The read-only query" + (a.sql_repaired ? " (repaired once)" : "") + ":"));
      work.appendChild(el("pre", null, a.sql));
    }
    if (a.cypher) {
      work.appendChild(el("p", "route", "The read-only graph query" + (a.sql_repaired ? " (repaired once)" : "") + ":"));
      work.appendChild(el("pre", null, a.cypher));
    }
    if (a.compare && a.compare.second_sql) {
      work.appendChild(el("p", "route", "The second period, " + a.compare.second_range.start + " to " +
        a.compare.second_range.end + ": the same query, dates swapped by code:"));
      work.appendChild(el("pre", null, a.compare.second_sql));
    }
    if (a.assumptions && a.assumptions.length) {
      work.appendChild(el("p", "route", "Assumptions:"));
      var ul = el("ul", "list");
      a.assumptions.forEach(function (s) { ul.appendChild(el("li", null, s)); });
      work.appendChild(ul);
    }
    if (a.check) {
      work.appendChild(el("p", "route", a.check.ok ? "Number check: " + (a.check.numbers_checked || 0) + " number(s), all traced to the rows."
        : "Number check failed: " + (a.check.unsupported || []).join(", ")));
    }
    if (a.data_as_of) work.appendChild(el("p", "route", "Data as of " + a.data_as_of + "."));
    box.appendChild(work);

    var meta = el("div", "meta");
    if (a.model) meta.appendChild(el("span", null, "Model: " + a.model));
    if (a.input_tokens || a.output_tokens) meta.appendChild(el("span", null, "Tokens: " + a.input_tokens + " in / " + a.output_tokens + " out"));
    meta.appendChild(el("span", null, "Cost: $" + (a.cost_usd || 0).toFixed(6)));
    if (a.latency_ms) meta.appendChild(el("span", null, "Time: " + a.latency_ms + " ms"));
    box.appendChild(meta);
  }

  window.ArAnswer = { render: render, el: el };

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var q = input.value.trim();
    if (q) ask(q);
  });
  document.querySelectorAll("#chips button").forEach(function (b) {
    b.addEventListener("click", function () { input.value = b.getAttribute("data-q"); ask(input.value); });
  });
  health();
  var preset = new URLSearchParams(window.location.search).get("q");
  if (preset && preset.length <= 300) { input.value = preset; ask(preset); }
})();
