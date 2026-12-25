/* "In the inbox": plays a recorded run over the n8n workflow it went through.
   Reads window.UNDERSTUDY_INBOX (written by site/build_inbox.py). Loads before app.js, which
   positions the sliding thumb of every .tabs group once the run radios exist. */
(() => {
  const D = window.UNDERSTUDY_INBOX;
  const root = document.querySelector("[data-inbox]");
  if (!root) return;
  if (!D || !D.runs || !D.runs.length) { root.remove(); return; }
  root.hidden = false;

  const NS = "http://www.w3.org/2000/svg";
  const API = "Understudy handles it";
  const GLYPH = { gmailTrigger: "@", gmail: "@", telegram: "tg", if: "?", set: "=",
                  executeWorkflow: "api", httpRequest: "→", wait: "ǁ", splitOut: "⋔" };
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const $ = (q, el = root) => el.querySelector(q);
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const svg = (tag, attrs = {}, text) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (text != null) n.textContent = text;
    return n;
  };

  const runsEl = $("[data-runs]"), canvas = $("[data-canvas]"), list = $("[data-steps]");
  const now = $("[data-now]"), playBtn = $('[data-act="play"]');
  const state = { run: 0, i: 0, playing: false, timer: 0, started: false, frame: 0 };
  let view = null; // { nodes: Map(name -> {g, x, y, badge}), edges: Map("a>b" -> path), tools }

  if (D.sample) $("[data-sample]").hidden = false;

  // ---------- run radios (same markup as the Replays model radios) ----------
  // app.js adds a sliding .thumb span inside every .tabs group: count buttons, not children.
  const buttons = () => [...runsEl.querySelectorAll("button")];
  D.runs.forEach((r, k) => {
    const b = el("button", null, r.label);
    b.type = "button";
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", k === 0 ? "true" : "false");
    b.addEventListener("click", () => chooseRun(k));
    runsEl.append(b);
  });
  runsEl.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    e.preventDefault();
    const k = (state.run + (e.key === "ArrowRight" ? 1 : D.runs.length - 1)) % D.runs.length;
    chooseRun(k);
    buttons()[k].focus();
  });

  // ---------- time ----------
  const run = () => D.runs[state.run];
  const clock = (iso, t) => new Date(Date.parse(iso) + t * 1000).toISOString().slice(11, 19);
  const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const span = (s) => s >= 60 ? `${Math.floor(s / 60)} min ${Math.round(s % 60)} s` : `${s.toFixed(1)} s`;
  function hold(k) { // playback seconds for step k: compressed, but never too short to read
    const steps = run().steps, s = steps[k];
    if (s.kind === "wait") return 1.2;
    const gap = k + 1 < steps.length ? steps[k + 1].t - s.t : 1.2;
    return Math.min(1.6, Math.max(0.5, gap));
  }

  // ---------- drawing ----------
  function wrap(text, max) {
    const lines = [""];
    for (const w of text.split(" ")) {
      const cur = lines[lines.length - 1];
      if (cur && (cur + " " + w).length > max) lines.push(w); else lines[lines.length - 1] = cur ? cur + " " + w : w;
    }
    return lines;
  }

  function layout(width) {
    const r = run();
    if (width < 800) { // under ~80 px a column the full graph is unreadable: the run's own path
      const names = r.path, gapY = 62;
      return { mode: "path", width, height: names.length * gapY + 8,
               pos: new Map(names.map((n, k) => [n, { x: 22, y: 26 + k * gapY }])),
               nodes: D.graph.nodes.filter((n) => names.includes(n.name)),
               edges: names.slice(1).map((n, k) => ({ from: names[k], to: n, branch: null })) };
    }
    const xs = [...new Set(D.graph.nodes.map((n) => n.x))].sort((a, b) => a - b);
    const ys = [...new Set(D.graph.nodes.map((n) => n.y))].sort((a, b) => a - b);
    const colW = width / xs.length, rowH = colW < 80 ? 74 : 66;
    const pos = new Map(D.graph.nodes.map((n) => [n.name,
      { x: colW * (xs.indexOf(n.x) + 0.5), y: 24 + rowH * ys.indexOf(n.y) }]));
    return { mode: "graph", width, height: 24 + rowH * (ys.length - 1) + 64, colW, pos,
             nodes: D.graph.nodes, edges: D.graph.edges };
  }

  function draw() {
    const width = Math.round(canvas.clientWidth);
    if (!width) return;
    const L = layout(width), on = new Set(run().path), half = 15;
    const s = svg("svg", { class: L.mode, viewBox: `0 0 ${width} ${L.height}`, width, height: L.height,
                           role: "img", "aria-label": `n8n workflow, ${run().label}: ${run().path.join(", ")}` });
    const gEdges = svg("g", { class: "edges" }), gNodes = svg("g", { class: "nodes" });
    s.append(gEdges, gNodes);
    view = { nodes: new Map(), edges: new Map(), badges: new Map(), tools: null, mode: L.mode, svg: s };

    for (const e of L.edges) {
      const a = L.pos.get(e.from), b = L.pos.get(e.to);
      if (!a || !b) continue;
      let d;
      if (L.mode === "path") d = `M${a.x} ${a.y + half} L${b.x} ${b.y - half}`;
      else {
        const x1 = a.x + half, x2 = b.x - half, dx = Math.max(24, (x2 - x1) / 2);
        d = `M${x1} ${a.y} C${x1 + dx} ${a.y} ${x2 - dx} ${b.y} ${x2} ${b.y}`;
      }
      const taken = on.has(e.from) && on.has(e.to);
      const p = svg("path", { d, class: "edge" + (taken ? "" : " off") });
      gEdges.append(p);
      view.edges.set(`${e.from}>${e.to}`, p);
      // item counts only where they fit: straight connections without a branch label
      const straight = L.mode === "path" || (a.y === b.y && !e.branch && b.x - a.x - 2 * half >= 48);
      const mid = p.getPointAtLength(p.getTotalLength() / 2);
      const badge = svg("text", L.mode === "path"
        ? { x: mid.x + 10, y: mid.y + 4, class: "badge" }
        : { x: mid.x, y: mid.y - 7, class: "badge mid" }, "");
      gEdges.append(badge);
      if (straight) view.badges.set(`${e.from}>${e.to}`, { el: badge, from: e.from, to: e.to });
      if (e.branch && L.mode === "graph") {
        gEdges.append(svg("text", { x: a.x + half + 6, y: a.y + (b.y > a.y ? 14 : -6),
                                    class: "branch" + (taken ? "" : " off") }, e.branch === "true" ? "yes" : "no"));
      }
    }
    for (const n of L.nodes) {
      const p = L.pos.get(n.name);
      const g = svg("g", { class: "node" + (on.has(n.name) ? "" : " off"), transform: `translate(${p.x} ${p.y})` });
      const trigger = n.kind.endsWith("Trigger");
      g.append(svg("rect", { class: "ring", x: -half - 5, y: -half - 5, width: 40, height: 40, rx: trigger ? 14 : 8 }));
      g.append(svg("rect", { class: "box", x: -half, y: -half, width: 30, height: 30, rx: trigger ? 11 : 5 }));
      g.append(svg("text", { class: "glyph", y: 4 }, GLYPH[n.kind] || "·"));
      const label = svg("text", { class: "name" });
      if (L.mode === "path") {
        label.setAttribute("x", 28); label.setAttribute("y", 4);
        label.textContent = n.name;
      } else {
        wrap(n.name, Math.max(8, Math.floor((L.colW - 8) / 6.4))).forEach((line, k) =>
          label.append(svg("tspan", { x: 0, y: half + 15 + k * 14 }, line)));
      }
      g.append(label);
      gNodes.append(g);
      view.nodes.set(n.name, { g, x: p.x, y: p.y });
    }
    const api = view.nodes.get(API);
    if (api && L.mode === "graph") {
      // right-aligned under the node, into the empty space below the nodes before it
      const lines = api.g.querySelectorAll(".name tspan").length;
      view.tools = svg("g", { class: "tools", transform: `translate(${api.x + 8} ${api.y + half + 22 + lines * 14})` });
      gNodes.append(view.tools);
    }
    view.marker = svg("circle", { class: "marker", r: 4, cx: -20, cy: -20 });
    s.append(view.marker);
    canvas.replaceChildren(s);
  }

  // ---------- timeline ----------
  function fillList() {
    const r = run();
    list.replaceChildren();
    r.steps.forEach((st, k) => {
      const li = el("li", `st ${st.kind}${st.ok === false ? " bad" : ""}`);
      const head = el("button", "st-head");
      head.type = "button";
      head.append(el("time", null, clock(r.date, st.t)), el("span", "st-title", st.title));
      if (st.kind === "wait") head.append(el("span", "st-took", `waited ${span(st.seconds)}`));
      if (st.kind === "think") head.append(el("span", "st-took", span(st.seconds)));
      head.addEventListener("click", () => { pause(); go(k, true); });
      li.append(head);
      if (st.detail) li.append(el("p", "st-detail", st.detail));
      list.append(li);
    });
  }

  // ---------- state ----------
  function travel(from, to) {
    const p = view && view.edges.get(`${from}>${to}`);
    if (!p || reduced) return;
    cancelAnimationFrame(state.frame);
    const len = p.getTotalLength(), t0 = performance.now(), dur = 420, m = view.marker;
    m.classList.add("on");
    const tick = (t) => {
      const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      const pt = p.getPointAtLength(len * e);
      m.setAttribute("cx", pt.x); m.setAttribute("cy", pt.y);
      if (k < 1) state.frame = requestAnimationFrame(tick); else m.classList.remove("on");
    };
    state.frame = requestAnimationFrame(tick);
  }

  function go(k, jump) {
    const steps = run().steps, prev = state.i;
    state.i = Math.max(0, Math.min(steps.length - 1, k));
    const st = steps[state.i];
    const before = new Set(steps.slice(0, state.i).map((s) => s.node));
    if (view) {
      for (const [name, n] of view.nodes) {
        const active = name === st.node, done = before.has(name) && !active;
        n.g.classList.toggle("active", active);
        n.g.classList.toggle("done", done);
      }
      const reached = new Set(steps.slice(0, state.i + 1).map((s) => s.node));
      for (const b of view.badges.values())
        b.el.textContent = reached.has(b.from) && reached.has(b.to) ? "1 item" : "";
      if (view.tools) {
        const calls = steps.slice(0, state.i + 1).filter((s) => s.kind === "tool");
        const lines = calls.map((c, j) =>
          svg("text", { y: j * 16, class: "call" + (j === calls.length - 1 && st.kind === "tool" ? " now" : "") }, c.title));
        if (st.kind === "think") lines.push(svg("text", { y: calls.length * 16, class: "call now thinking" }, "thinking…"));
        view.tools.replaceChildren(...lines);
      }
      const from = steps[prev] && steps[prev].node;
      if (!jump && from && from !== st.node) travel(from, st.node);
      else if (view.marker) view.marker.classList.remove("on");
    }
    [...list.children].forEach((li, j) => {
      li.classList.toggle("past", j < state.i);
      li.classList.toggle("future", j > state.i);
      if (j === state.i) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
    });
    const cur = list.children[state.i];
    if (cur && list.scrollHeight > list.clientHeight + 1) {
      const top = cur.offsetTop;
      if (top < list.scrollTop || top + cur.offsetHeight > list.scrollTop + list.clientHeight)
        list.scrollTo({ top: Math.max(0, top - 8), behavior: reduced ? "auto" : "smooth" });
    }
    const total = steps[steps.length - 1].t;
    now.textContent = `Step ${state.i + 1} of ${steps.length} · ${st.title} · ${mmss(st.t)} of ${mmss(total)} real time`;
    if (state.i === steps.length - 1 && state.playing) pause(true);
  }

  function schedule() {
    clearTimeout(state.timer);
    if (!state.playing) return;
    state.timer = setTimeout(() => {
      if (state.i >= run().steps.length - 1) return pause(true);
      go(state.i + 1);
      schedule();
    }, hold(state.i) * 1000);
  }
  function play() {
    state.started = true;
    if (state.i >= run().steps.length - 1) go(0, true);
    state.playing = true;
    playBtn.textContent = "Pause"; playBtn.setAttribute("aria-label", "Pause");
    root.classList.add("playing");
    schedule();
  }
  function pause(finished) {
    state.started = true;
    state.playing = false;
    clearTimeout(state.timer);
    const label = finished === true ? "Replay" : "Play";
    playBtn.textContent = label; playBtn.setAttribute("aria-label", label);
    root.classList.remove("playing");
  }
  function chooseRun(k) {
    const was = state.playing;
    pause();
    state.run = k;
    buttons().forEach((b, j) => b.setAttribute("aria-checked", j === k ? "true" : "false"));
    draw(); fillList(); go(0, true);
    if (was) play();
  }

  playBtn.addEventListener("click", () => (state.playing ? pause() : play()));
  $('[data-act="back"]').addEventListener("click", () => { pause(); go(state.i - 1, true); });
  $('[data-act="next"]').addEventListener("click", () => { pause(); go(state.i + 1); });
  document.addEventListener("visibilitychange", () => { if (document.hidden && state.playing) pause(); });

  const note = $("[data-attempts]");
  const notes = D.runs.filter((r) => r.note).map((r) => `${r.label}: ${r.note}`);
  if (note && notes.length) note.textContent = " " + notes.join(" ");

  draw(); fillList(); go(0, true);
  let rt;
  addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { draw(); go(state.i, true); }, 150); });
  document.fonts?.ready.then(() => { draw(); go(state.i, true); });

  if (!reduced && "IntersectionObserver" in window) {
    const io = new IntersectionObserver((es) => {
      if (!es.some((e) => e.isIntersecting)) return;
      io.disconnect();
      setTimeout(() => { if (!state.started) play(); }, 700);
    }, { threshold: 0.35 });
    io.observe(canvas);
  }
})();
