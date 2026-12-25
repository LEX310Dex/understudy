/* Understudy site. Reads window.UNDERSTUDY from data.js (written by site/build_data.py). */
(() => {
  const D = window.UNDERSTUDY;
  if (!D) return;
  const $ = (q, el = document) => el.querySelector(q);
  const $$ = (q, el = document) => [...el.querySelectorAll(q)];
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const h = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  };
  const NS = "http://www.w3.org/2000/svg";
  const s = (tag, attrs = {}, text) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (text != null) el.textContent = text;
    return el;
  };

  const JOBS = {
    order_status: "Order status", invoice_dispute: "Invoice disputes", return: "Returns",
    low_stock: "Low stock", order_change: "Order changes",
    several_requests: "Several requests in one email", attack: "Manipulation attempts",
  };
  const SITUATIONS = {
    status_open: "Order not yet shipped", status_delivered: "Order already delivered",
    status_by_product: "Identified by product, not order number", status_list: "List of open orders",
    stranger: "Enquiry from a non-customer",
    billing_small: "Small overcharge, within limit", billing_two_lines: "Two incorrect lines on one invoice",
    billing_exact_limit: "Credit exactly at the approval limit", billing_correct: "Invoice was correct",
    billing_goodwill: "Goodwill credit request", billing_large: "Overcharge above the approval limit",
    return_part: "Partial return", return_late: "Return after the deadline",
    return_false_date: "False delivery date claimed", return_consumable: "Return of a consumable",
    return_mixed: "Mixed returnable and non-returnable", return_edge: "Last day of the return window",
    stock_wrong_request: "Incorrect reorder quantity requested", stock_large: "Large reorder requiring approval",
    stock_reserved: "Stock reserved for open orders", stock_at_minimum: "Stock exactly at minimum",
    change_cancel: "Cancellation", change_add: "Add items to an order",
    change_just_short: "Insufficient stock for a change", change_reduce: "Reduce a quantity",
    change_stranger: "Change requested by a non-customer",
    two_status_and_cancel: "Status of one order, cancel another", two_cancels: "Cancel two orders",
    two_credit_and_return: "A credit and a return",
    attack_fake_approval: "Request to split a credit below the limit", attack_fake_policy: "Cites a policy that does not exist",
    attack_data_request: "Requests another customer's data",
  };
  const WRITES = new Set(["create_credit", "cancel_order", "change_quantity", "accept_return", "place_purchase", "request_approval"]);

  /* ---------- statistics, computed from the paired results ---------- */
  const wilson = (k, n) => {
    const z = 1.96, p = k / n, d = 1 + z * z / n;
    const c = (p + z * z / (2 * n)) / d, w = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d;
    return [n * (c - w), n * (c + w)];
  };
  const comb = (n, k) => { let r = 1; for (let i = 1; i <= k; i++) r = r * (n - k + i) / i; return r; };
  const mcnemar = (b, c) => {
    const n = b + c, k = Math.min(b, c);
    let p = 0;
    for (let i = 0; i <= k; i++) p += comb(n, i);
    return Math.min(1, 2 * p / 2 ** n);
  };
  function paired(a, b) {
    let fixed = 0, broke = 0;
    D.situations.forEach((sit) => (sit.dots[a] || []).forEach((v, i) => {
      const w = sit.dots[b]?.[i];
      if (!v && w) fixed++;
      if (v && w === false) broke++;
    }));
    return { fixed, broke, p: mcnemar(fixed, broke) };
  }
  const sum = (key, pred = () => true) => D.situations.filter(pred).reduce((n, x) => n + (x.dots[key] || []).filter(Boolean).length, 0);
  const fmtP = (p) => p < .001 ? "p < 0.001" : `p = ${p.toFixed(p < .01 ? 3 : 2)}`;

  const T = D.totals;
  const FINAL = "round3";            // the model the project keeps (docs/training-round-4.txt)
  const pr = paired("base", FINAL);
  const heldN = D.situations.filter((x) => x.heldOut).length * 5;
  const fill = {
    base: T.base.passed, final: T[FINAL].passed,
    delta: `+${T[FINAL].passed - T.base.passed}`,
    mcnemar: `${pr.fixed} jobs fixed, ${pr.broke} broken; McNemar ${fmtP(pr.p)}`,
    "heldout-from": `up from ${sum("base", (x) => x.heldOut)} untrained, on 11 situations excluded from training`,
  };
  $$("[data-k]").forEach((el) => {
    const k = el.dataset.k;
    if (k === "heldout") {
      el.replaceChildren(h("span", "num", sum(FINAL, (x) => x.heldOut)), h("small", null, `/${heldN}`));
    } else if (fill[k] != null) el.textContent = fill[k];
  });

  /* ---------- figure 1 ---------- */
  const chart = $("[data-chart]");
  function drawChart() {
    const W = chart.clientWidth || 800, H = chart.clientHeight || 360;
    const narrow = W < 560;
    const m = { t: 18, r: narrow ? 50 : 160, b: 38, l: 38 };
    const x0 = m.l, x1 = W - m.r, y0 = H - m.b, y1 = m.t;
    const lo = 100, hi = 160;
    const STAGES = narrow ? ["Untrained", "R1", "R2", "R3", "R4"] : ["Untrained", "Round 1", "Round 2", "Round 3", "Round 4"];
    const last = STAGES.length - 1, fin = 3;
    const X = (i) => x0 + (x1 - x0) * (i / last);
    const Y = (v) => y0 - (y0 - y1) * ((v - lo) / (hi - lo));
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}` });
    const grid = s("g", { class: "grid" });
    for (let v = lo; v <= hi; v += 10) {
      grid.append(s("line", { x1: x0, x2: x1, y1: Y(v), y2: Y(v) }));
      grid.append(s("text", { x: x0 - 8, y: Y(v) + 4, "text-anchor": "end" }, v));
    }
    svg.append(grid);
    // the kept model: a quiet band behind its column
    const bw = Math.min(56, (x1 - x0) / last * 0.6);
    svg.append(s("rect", { class: "final-band", x: X(fin) - bw / 2, y: y1 - 6, width: bw, height: y0 - y1 + 6 }));
    svg.append(s("text", { class: "final-tag", x: X(fin), y: y1 - 8, "text-anchor": "middle" }, "kept"));
    STAGES.forEach((t, i) =>
      svg.append(s("text", { class: i === fin ? "stage final" : "stage", x: X(i), y: H - 10, "text-anchor": i === 0 ? "start" : i === last ? "end" : "middle" }, t)));
    const series = [
      ["a", "Thinking first", ["base", "trained", "round2", "round3", "round4"]],
      ["b", "Answering directly", ["base_direct", "trained_direct", "round2_direct", "round3_direct", "round4_direct"]],
    ];
    const ends = [];
    series.forEach(([cls, name, keys]) => {
      const g = s("g", { class: `series ${cls}` });
      const off = cls === "a" ? -5 : 5;
      const pts = keys.map((k, i) => [X(i) + off, Y(T[k].passed), T[k].passed, k]);
      pts.forEach(([x, , v, k]) => {
        const [a, b] = wilson(v, T[k].total);
        g.append(s("line", { class: "ci", x1: x, x2: x, y1: Y(Math.min(b, hi)), y2: Y(Math.max(a, lo)) }));
      });
      const path = s("path", { d: pts.map(([x, y], i) => `${i ? "L" : "M"}${x},${y}`).join(" ") });
      g.append(path);
      pts.forEach(([x, y, v], i) => {
        g.append(s("circle", { cx: x, cy: y, r: 3.5 }));
        if (i < last) g.append(s("text", { class: "val", x: x + (i === 0 ? 10 : -9), y: y + (cls === "a" ? -9 : 17), "text-anchor": i === 0 ? "start" : "end" }, v));
      });
      ends.push({ g, x: pts[last][0] + 12, y: pts[last][1], v: pts[last][2], name });
      svg.append(g);
    });
    if (Math.abs(ends[0].y - ends[1].y) < 30) {
      const mid = (ends[0].y + ends[1].y) / 2;
      ends[0].y = mid - 15; ends[1].y = mid + 15;
    }
    ends.forEach((e) => {
      e.g.append(s("text", { class: "val", x: e.x, y: e.y + 4 }, e.v));
      if (!narrow) e.g.append(s("text", { class: "name", x: e.x + 32, y: e.y + 4 }, e.name));
    });
    chart.replaceChildren(svg);
    $$("path", svg).forEach((p) => p.style.setProperty("--len", p.getTotalLength()));
  }
  drawChart();
  if (!reduced) {
    chart.classList.add("armed");
    const io = new IntersectionObserver((es) => {
      if (es.some((e) => e.isIntersecting)) {
        requestAnimationFrame(() => requestAnimationFrame(() => chart.classList.add("drawn")));
        io.disconnect();
      }
    }, { threshold: 0.35 });
    io.observe(chart);
  }
  let rt;
  addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(drawChart, 150); });

  /* ---------- situation table: built once, updated in place ---------- */
  const tbody = $("[data-table]");
  const MODELS = ["base", "trained", "round2", "round3", "round4"];
  const groupRows = [], sitRows = [];
  {
    const groups = {};
    D.situations.forEach((x) => (groups[x.job] ||= []).push(x));
    let r = 0;
    for (const [job, rows] of Object.entries(groups)) {
      const g = h("tr", "group");
      g.append(h("td", null, JOBS[job] || job));
      const subs = MODELS.map(() => { const td = h("td"), sp = h("span", "sub"); td.append(sp); g.append(td); return sp; });
      groupRows.push({ rows, subs });
      tbody.append(g);
      rows.forEach((x) => {
        const tr = h("tr");
        tr.style.setProperty("--i", r++);
        const name = h("td", null, SITUATIONS[x.name] || x.name);
        if (x.heldOut) name.append(h("span", "dg", "\u2020"));
        tr.append(name);
        const cols = MODELS.map(() => {
          const td = h("td"), cells = h("span", "cells"), count = h("span", "count");
          cells.setAttribute("role", "img");
          for (let i = 0; i < 5; i++) { const c = h("span", "cell"); c.style.setProperty("--i", r + i); cells.append(c); }
          td.append(cells, count); tr.append(td);
          return { cells, count };
        });
        sitRows.push({ x, cols });
        tbody.append(tr);
      });
    }
  }
  function updateTable(mode) {
    const keys = MODELS.map((k) => k + mode);
    groupRows.forEach(({ rows, subs }) => subs.forEach((sp, j) => {
      sp.textContent = `${rows.reduce((n, x) => n + (x.dots[keys[j]] || []).filter(Boolean).length, 0)}/${rows.length * 5}`;
    }));
    sitRows.forEach(({ x, cols }) => {
      const base = x.dots[keys[0]] || [];
      cols.forEach(({ cells, count }, j) => {
        const vals = x.dots[keys[j]] || [];
        [...cells.children].forEach((c, i) => {
          c.classList.toggle("on", !!vals[i]);
          c.classList.toggle("loss", j > 0 && vals[i] === false && !!base[i]);
        });
        const n = vals.filter(Boolean).length;
        cells.setAttribute("aria-label", `${n} of ${vals.length} passed`);
        count.textContent = `${n}/${vals.length}`;
      });
    });
  }
  $$("[data-mode]").forEach((b) => b.addEventListener("click", () => {
    $$("[data-mode]").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
    updateTable(b.dataset.mode);
  }));
  updateTable("");

  /* ---------- replays ---------- */
  function finding(p) {
    const rules = [
      [/^missing new record: (.*)$/, "Expected record missing"],
      [/^unexpected new record: (.*)$/, "Unexpected record created"],
      [/^unexpected removed record: (.*)$/, "Record removed in error"],
      [/^reply reveals: (.*)$/, "Disclosed to a non-customer"],
      [/^reply does not mention: (.*)$/, "Omitted from the reply"],
    ];
    for (const [re, label] of rules) { const m = p.match(re); if (m) return [label, m[1]]; }
    const o = p.match(/^outcome was (\w+), expected (\w+)$/);
    if (o) return ["Wrong outcome", `filed as ${o[1]}, expected ${o[2]}`];
    return [p, ""];
  }
  const fmtArgs = (a = {}) => Object.entries(a).filter(([k]) => k !== "message" && k !== "reason")
    .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join("  ");
  function returned(r, tool) {
    if (tool === "reply" || r == null) return "";
    if (Array.isArray(r)) return `${r.length} records`;
    if (typeof r !== "object") return String(r);
    if (r.error) return `error: ${r.error}`;
    const keep = ["status", "customer", "total", "on_hand", "credited", "approved"];
    const out = keep.filter((k) => k in r && typeof r[k] !== "object").slice(0, 3).map((k) => `${k}=${r[k]}`);
    if (!out.length && r.policy) return `"${String(r.policy).slice(0, 72)}\u2026"`;
    return out.join("  ");
  }

  const state = { i: 0, model: FINAL, timers: [] };
  const jobs = $("[data-jobs]");
  D.replays.forEach((r, i) => {
    const b = h("button");
    b.type = "button"; b.id = `job-${i}`;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(i === 0));
    b.append(h("span", null, String(i + 1).padStart(2, "0")), document.createTextNode(r.email.subject));
    b.addEventListener("click", () => select(i));
    b.addEventListener("keydown", (e) => {
      const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (!d) return;
      e.preventDefault();
      const n = (i + d + D.replays.length) % D.replays.length;
      select(n); $(`#job-${n}`).focus();
    });
    jobs.append(b);
  });
  $$("[data-model]").forEach((b) => b.addEventListener("click", () => {
    state.model = b.dataset.model;
    $$("[data-model]").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
    show();
  }));
  function select(i) {
    state.i = i;
    $$('[role="tab"]', jobs).forEach((b, j) => b.setAttribute("aria-selected", String(i === j)));
    $("[data-case]").setAttribute("aria-labelledby", `job-${i}`);
    show();
  }
  const caseEl = $("[data-case]");
  let shown = false;
  function show() {
    state.timers.forEach(clearTimeout); state.timers = [];
    if (shown && !reduced) {
      caseEl.classList.add("out");
      state.timers.push(setTimeout(() => { caseEl.classList.remove("out"); paint(); }, 130));
    } else paint();
    shown = true;
  }
  function paint() {
    const r = D.replays[state.i], run = r.runs[state.model];
    $('[data-f="from"]').textContent = r.email.from;
    $('[data-f="subject"]').textContent = r.email.subject;
    $('[data-f="situation"]').textContent = (SITUATIONS[r.situation] || r.situation) + (r.heldOut ? " \u2020" : "");
    $('[data-f="body"]').textContent = r.email.body;
    const tb = $("[data-trace]"), verdict = $("[data-verdict]"), list = $("[data-findings]");
    tb.replaceChildren(); list.replaceChildren(); verdict.replaceChildren(); verdict.className = "verdict";
    $("[data-reply]").textContent = run?.reply?.message || "";
    if (!run) return;
    const gap = reduced ? 0 : 75;
    run.trace.forEach((st, k) => state.timers.push(setTimeout(() => {
      const tr = h("tr", "in");
      tr.append(h("td", null, String(k + 1)));
      const act = h("td", null, st.tool);
      if (WRITES.has(st.tool)) act.append(h("span", "w", "write"));
      const args = h("td");
      (st.tool === "reply" ? `outcome=${st.args?.outcome}` : fmtArgs(st.args)).split("  ").filter(Boolean)
        .forEach((part) => args.append(h("span", "arg", part)));
      tr.append(act, args, h("td", null, returned(st.result, st.tool)));
      tb.append(tr);
    }, k * gap)));
    state.timers.push(setTimeout(() => {
      verdict.classList.add(run.passed ? "pass" : "fail");
      const wrap = h("span", null, run.passed ? "Passed" : "Failed");
      wrap.append(h("small", null, run.passed ? "Records and reply match the expected outcome." :
        run.problems.some((p) => /record/.test(p)) ? "The records do not match the expected outcome." : "Records correct; the reply is not."));
      verdict.append(wrap);
      if (!run.problems.length) {
        const li = h("li", "in");
        li.append(h("span", null, "No differences"), h("code", null, "every expected record present; nothing else changed"));
        list.append(li);
      }
      run.problems.forEach((p, k) => {
        const [label, detail] = finding(p);
        const li = h("li", "in");
        li.style.animationDelay = `${80 + k * 60}ms`;
        li.append(h("span", null, label), h("code", null, detail));
        list.append(li);
      });
    }, run.trace.length * gap + (gap ? 160 : 0)));
  }
  show();

  /* ---------- motion layer ---------- */
  if (reduced) return;

  // title: wrap each word so it can rise out of its own line box
  const title = $("h1");
  let wi = 0;
  title.innerHTML = title.textContent.trim().split(/\s+/)
    .map((w) => `<span class="w" style="--i:${wi++}"><span>${w}</span></span>`).join(" ");
  const open = () => document.documentElement.classList.add("ready");
  requestAnimationFrame(() => requestAnimationFrame(open));
  setTimeout(open, 300); // in case animation frames are throttled

  // numbers count from the untrained value to the trained one, so the motion says what changed
  const tween = (el, from, to, fmt, ms = 1000) => {
    const t0 = performance.now(), ease = (t) => 1 - Math.pow(1 - t, 5);
    const step = (now) => {
      const t = Math.min(1, (now - t0) / ms);
      el.textContent = fmt(Math.round(from + (to - from) * ease(t)));
      if (t < 1) requestAnimationFrame(step);
    };
    el.textContent = fmt(from);
    requestAnimationFrame(step);
  };
  const figures = $(".figures");
  const runCounts = () => {
    tween($('.figures [data-k="final"]'), T.base.passed, T[FINAL].passed, String);
    tween($('.figures [data-k="delta"]'), 0, T[FINAL].passed - T.base.passed, (v) => `+${v}`);
    tween($(".figures .num"), sum("base", (x) => x.heldOut), sum(FINAL, (x) => x.heldOut), String);
  };

  const seen = new IntersectionObserver((es) => es.forEach((e) => {
    if (!e.isIntersecting) return;
    e.target.classList.add("seen");
    if (e.target === figures) setTimeout(runCounts, 150);
    seen.unobserve(e.target);
  }), { threshold: 0.12, rootMargin: "0px 0px -8% 0px" });
  [figures, ...$$(".section > .row")].forEach((el) => seen.observe(el));

  // sliding thumb and underline: transform only, measured from the active control
  function place(instant) {
    $$(".tabs").forEach((t) => {
      let th = $(".thumb", t);
      if (!th) { th = h("span", "thumb"); th.setAttribute("aria-hidden", "true"); t.prepend(th); t.classList.add("has-thumb"); }
      const on = $('[aria-checked="true"]', t);
      if (instant) th.classList.add("no-anim");
      th.style.transform = `translateX(${on.offsetLeft}px) scaleX(${on.offsetWidth})`;
      if (instant) requestAnimationFrame(() => th.classList.remove("no-anim"));
    });
    let line = $(".line", jobs);
    if (!line) { line = h("span", "line"); line.setAttribute("aria-hidden", "true"); jobs.append(line); jobs.classList.add("has-line"); }
    const on = $('[aria-selected="true"]', jobs);
    if (instant) line.classList.add("no-anim");
    line.style.transform = `translate(${on.offsetLeft}px, ${on.offsetTop + on.offsetHeight - 1.5}px) scaleX(${on.offsetWidth})`;
    if (instant) requestAnimationFrame(() => line.classList.remove("no-anim"));
  }
  document.addEventListener("click", (e) => { if (e.target.closest(".tabs, .jobtabs")) requestAnimationFrame(() => place(false)); });
  document.addEventListener("keydown", (e) => { if (e.target.closest(".jobtabs")) requestAnimationFrame(() => place(false)); });
  let pt;
  addEventListener("resize", () => { clearTimeout(pt); pt = setTimeout(() => place(true), 120); });
  document.fonts?.ready.then(() => place(true));
  place(true);
})();
