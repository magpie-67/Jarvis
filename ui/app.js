// app.js: panels, ask bar, clock, reactor. Talks only to the local server.
(() => {
  "use strict";

  const EXAMPLE_PROMPTS = [
    "Who's hot this week?",
    "What did we last say to a pest control lead?",
    "What's our setup fee, and is it final?",
    "Which suburbs have the most leads?",
    "Show me the cold call script",
    "What's still open on pricing?",
  ];
  const PROMPT_ROTATE_MS = 4500;

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const titleToId = new Map();
  let graphData = null;

  // ── degrade loudly ────────────────────────────────────────────────────────
  function warn(msgs) {
    const el = $("#warnings");
    const list = (Array.isArray(msgs) ? msgs : [msgs]).filter(Boolean);
    el.hidden = !list.length;
    el.innerHTML = list.map((m) => "⚠ " + esc(m)).join("<br>");
  }

  async function api(path, opts) {
    const r = await fetch(path, opts);
    if (!r.ok) throw new Error(`${path} → ${r.status}`);
    return r.json();
  }

  // ── graph ─────────────────────────────────────────────────────────────────
  const graph = new Graph($("#graph"), {
    select: (n) => (n ? openNote(n.id) : resetInspector()),
    path: (nodes, a, b) => showPath(nodes, a, b),
    unhide: (t) => { hidden.delete(t); renderFilters(); },
  });
  window.jarvisGraph = graph;

  function layoutReserve() {
    const L = $("#left").getBoundingClientRect(), R = $("#right").getBoundingClientRect();
    graph.setReserve({ left: L.right + 8, right: window.innerWidth - R.left + 8,
                       top: $("#top").offsetHeight, bottom: $("#bottom").offsetHeight });
  }
  window.addEventListener("resize", layoutReserve);

  // ── filters ───────────────────────────────────────────────────────────────
  const hidden = new Set();
  function renderFilters() {
    const counts = {};
    for (const n of graphData.nodes) counts[n.type] = (counts[n.type] || 0) + 1;
    const types = Object.keys(counts).sort((a, b) => counts[b] - counts[a]);
    $("#filters").innerHTML = types.map((t) => `
      <li data-type="${esc(t)}" class="${hidden.has(t) ? "off" : ""}">
        <span class="dot" style="background:${graph.typeColor(t)}"></span>
        <span class="name">${esc(t)}</span><span class="n">${counts[t]}</span></li>`).join("");
    const shown = graphData.nodes.filter((n) => !hidden.has(n.type)).length;
    $("#filter-total").textContent = `${shown}/${graphData.nodes.length}`;
    graph.setHidden(hidden);
  }
  $("#filters").addEventListener("click", (e) => {
    const li = e.target.closest("li"); if (!li) return;
    const t = li.dataset.type; hidden.has(t) ? hidden.delete(t) : hidden.add(t);
    renderFilters();
  });
  $("#f-all").onclick = () => { hidden.clear(); renderFilters(); };
  $("#f-none").onclick = () => { graphData.nodes.forEach((n) => hidden.add(n.type)); renderFilters(); };

  // ── hubs ──────────────────────────────────────────────────────────────────
  function renderHubs() {
    const top = [...graphData.nodes].sort((a, b) => b.degree - a.degree || a.title.localeCompare(b.title)).slice(0, 10);
    $("#hubs").innerHTML = top.map((n) => `<li><a data-id="${esc(n.id)}">
      <span class="dot" style="background:${graph.typeColor(n.type)}"></span>${esc(n.title)}
      <span class="deg">${n.degree}</span></a></li>`).join("");
  }

  // ── inspector ─────────────────────────────────────────────────────────────
  function resetInspector() {
    $("#insp-type").textContent = "";
    $("#insp-body").className = "insp-empty";
    $("#insp-body").innerHTML = "Click a node to open it.<br>Shift-click a second node to trace a path.";
  }

  function wikilinks(html) {
    return html.replace(/\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]/g, (_, t, alias) => {
      const id = titleToId.get(t.trim().toLowerCase());
      const label = alias || t;
      return id ? `<span class="wl" data-id="${esc(id)}">${label}</span>` : `<span class="wl missing">${label}</span>`;
    });
  }

  function markdown(src) {
    const lines = esc(src).split(/\r?\n/);
    let out = "", inList = false;
    const inline = (s) => wikilinks(s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/(^|\s)\*(\S.*?)\*/g, "$1<em>$2</em>"));
    for (const raw of lines) {
      const l = raw.trimEnd();
      const li = l.match(/^\s*(?:[-*]|\d+\.)\s+(.*)/);
      if (li) { if (!inList) { out += "<ul>"; inList = true; } out += `<li>${inline(li[1])}</li>`; continue; }
      if (inList) { out += "</ul>"; inList = false; }
      const h = l.match(/^(#{1,3})\s+(.*)/);
      if (h) { out += `<h3>${inline(h[2])}</h3>`; continue; }
      if (l.startsWith("&gt;")) { out += `<p style="color:var(--muted)">${inline(l.replace(/^&gt;\s?/, ""))}</p>`; continue; }
      if (l.trim()) out += `<p>${inline(l)}</p>`;
    }
    return out + (inList ? "</ul>" : "");
  }

  const STATUS_COLORS = { new: "#6f8aa0", contacted: "#4fb6e6", "follow-up": "#f0b45a", hot: "#ff7a59", closed: "#5fd4a0" };

  async function openNote(id) {
    let n;
    try { n = await api(`/api/note?id=${encodeURIComponent(id)}`); }
    catch (e) { warn(`Couldn't open note: ${e.message}`); return; }
    $("#insp-type").innerHTML = `<span style="color:${graph.typeColor(n.type)}">${esc(n.type)}</span> · ${n.degree} links`;
    let body = `<div class="insp-title">${esc(n.title)}</div><div class="insp-src">${esc(n.source)}</div>`;
    if (n.flag) body += `<div class="flag">⚠ ${esc(n.flag)}</div>`;
    if (n.crm) {
      const c = n.crm, d = (s) => (s ? esc(String(s).slice(0, 10)) : "—");
      body += `<dl class="kv">
        <dt>Status</dt><dd><span class="status" style="color:${STATUS_COLORS[c.status] || "#ccc"}">${esc(c.status)}</span></dd>
        <dt>Contact</dt><dd>${esc(c.contact_person || "—")}</dd>
        <dt>Phone</dt><dd>${esc(c.phone || "—")}</dd>
        <dt>Email</dt><dd>${esc(c.email || "—")}</dd>
        <dt>Suburb</dt><dd>${c.location ? wikilinks(`[[${esc(c.location)}]]`) : "—"}</dd>
        <dt>Website</dt><dd>${esc(c.website_status || "—")}</dd>
        <dt>Last call</dt><dd>${d(c.last_call)} ${c.call_outcome ? "· " + esc(c.call_outcome) : ""}</dd>
        <dt>Follow-up</dt><dd>${d(c.next_follow_up)}</dd></dl>`;
      const hist = n.text.split("\n").filter((l) => l.startsWith("- "));
      body += `<div class="sec-title">Call history · ${hist.length}</div>` +
              (hist.length ? `<div class="insp-text">${markdown(hist.reverse().join("\n"))}</div>` : `<div class="insp-empty">No calls logged.</div>`);
    } else {
      body += `<div class="insp-text">${markdown(n.text.replace(/^\s*#\s+.*\n/, ""))}</div>`;
    }
    if (n.neighbours.length) {
      const shown = n.neighbours.slice(0, 40);
      body += `<div class="neigh"><div class="neigh-title">Linked · ${n.neighbours.length}</div>` +
        shown.map((m) => `<a data-id="${esc(m.id)}"><span class="dot" style="background:${graph.typeColor(m.type)}"></span>${esc(m.title)}</a>`).join("") +
        (n.neighbours.length > shown.length ? `<div class="insp-empty">+${n.neighbours.length - shown.length} more</div>` : "") + "</div>";
    }
    $("#insp-body").className = "";
    $("#insp-body").innerHTML = body;
    $("#inspector").scrollTop = 0;
  }

  function showPath(nodes, a, b) {
    $("#insp-type").textContent = nodes.length ? `path · ${nodes.length - 1} hops` : "path";
    $("#insp-body").className = "";
    $("#insp-body").innerHTML = nodes.length
      ? `<div class="insp-title">${esc(a.title)} → ${esc(b.title)}</div><div class="insp-src">shortest path through visible nodes</div>
         <div class="path"><ol>${nodes.map((n) => `<li><a data-id="${esc(n.id)}"><span class="dot" style="background:${graph.typeColor(n.type)}"></span>${esc(n.title)}</a></li>`).join("")}</ol></div>`
      : `<div class="insp-title">${esc(a.title)} → ${esc(b.title)}</div><div class="insp-empty">No connection between these two through the visible nodes.</div>`;
  }

  // any [data-id] link in the side panels focuses that node
  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-id]");
    if (a && (a.closest("#left") || a.closest("#right"))) graph.focusId(a.dataset.id);
  });

  // ── conversation ──────────────────────────────────────────────────────────
  let promptIdx = 0;
  const input = $("#ask-input");
  const setPlaceholder = () => { input.placeholder = `Try: “${EXAMPLE_PROMPTS[promptIdx++ % EXAMPLE_PROMPTS.length]}”`; };
  setPlaceholder();
  setInterval(() => { if (!input.value && document.activeElement !== input) setPlaceholder(); }, PROMPT_ROTATE_MS);

  const SESSION = sessionStorage.jarvisSession || (sessionStorage.jarvisSession = Math.random().toString(36).slice(2, 12));
  const TRANSCRIPT_KEEP = 2;       // exchanges kept on screen; the server holds the last 10 turns
  let busy = false;

  function routeLabel(r) {
    if (r.route === "model") return { text: `model · ${r.model}`, cls: "model" };
    return { text: "keyword routing · no model", cls: "" };
  }

  function addExchange(q) {
    const t = $("#ex-list");
    const ex = document.createElement("div");
    ex.className = "ex";
    ex.innerHTML = `<div class="you"><span class="who">you</span><div class="tx">${esc(q)}</div></div><div class="jarvis thinking"><span class="who">jarvis</span><div class="tx"><span class="dots">…</span></div></div>`;
    t.appendChild(ex);
    while (t.children.length > TRANSCRIPT_KEEP) t.firstElementChild.remove();
    return ex.querySelector(".jarvis");
  }

  function renderCard(c, r) {
    if (!c || !c.title) return;
    $("#insp-type").textContent = r.tool.replace("_", " ");
    let h = `<div class="insp-title">${esc(c.title)}</div>`;
    if (c.subtitle) h += `<div class="insp-src">${esc(c.subtitle)}</div>`;
    for (const sec of c.sections || []) {
      h += `<div class="sec-title">${esc(sec.heading)}</div><div class="card-rows">`;
      for (const row of sec.rows || []) {
        const tag = row.id ? `a data-id="${esc(row.id)}"` : "div";
        h += `<${tag} class="crow ${esc(row.tone || "")}"><div class="ct">${esc(row.text)}</div>` +
             (row.meta ? `<div class="cm">${esc(row.meta)}</div>` : "") +
             (row.excerpt ? `<div class="cx">${esc(row.excerpt)}</div>` : "") + `</${tag.split(" ")[0]}>`;
      }
      h += "</div>";
    }
    if (c.footer) h += `<div class="card-foot">${esc(c.footer)}</div>`;
    $("#insp-body").className = "";
    $("#insp-body").innerHTML = h;
    $("#inspector").scrollTop = 0;
  }

  async function ask(q, opts = {}) {
    q = q.trim(); if (!q || busy) return;
    Voice.pause();   // typing cuts in too; standby stays on and resumes after the answer
    busy = true; input.value = "";
    const line = addExchange(q);
    Voice.setState("thinking");
    let r;
    try {
      const res = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
                                            body: JSON.stringify({ text: q, session: SESSION }) });
      r = await res.json();
      if (!res.ok || r.error) throw new Error(r.error || res.status);
    } catch (e) {
      line.className = "jarvis err";
      line.innerHTML = `<span class="who">jarvis</span><div class="tx">I couldn't answer: ${esc(e.message)}</div>`;
      warn(`Ask failed: ${e.message}`);
      busy = false; Voice.rest(); return;
    }
    const rl = routeLabel(r);
    const badge = $("#ask-mode");
    badge.textContent = r.route === "model" ? "model" : "keyword";
    badge.className = "badge " + rl.cls;
    line.className = "jarvis" + (r.urgent ? " urgent" : "");
    line.innerHTML = `<span class="who">jarvis</span><div class="tx"><span class="spoken">${esc(r.spoken)}</span>` +
      `<span class="route ${rl.cls}" title="${esc(r.why || "")}">${esc(rl.text)} · ${esc(r.tool.replace("_", " "))}</span>` +
      (r.pending ? `<span class="yn"><button data-say="yes">Yes</button><button data-say="no">No</button></span>` : "") + `</div>`;
    if (r.warning) warn(r.warning);
    if (r.graph_changed) await reloadGraph();   // a memory was written or moved
    renderCard(r.card, r);
    // light up the files the answer used (first card section), not the "also related" list
    const first = (r.card?.sections?.[0]?.rows || []).map((x) => x.id).filter(Boolean);
    const ids = first.length ? first : (r.items || []).map((x) => x.id).filter(Boolean);
    if (ids.length) graph.setCited(ids.slice(0, 12));
    busy = false;
    Voice.setState("idle");
    await Voice.say(r.spoken, line.querySelector(".spoken"));
    Voice.after(q, opts);   // voice: listen once more (closes quietly after NO_SPEECH_MS); else back to standby/idle
  }
  window.jarvisAsk = ask;

  async function reloadGraph() {
    try { graphData = await api("/api/graph"); } catch (e) { warn(`Couldn't refresh the graph: ${e.message}`); return; }
    for (const n of graphData.nodes) if (!titleToId.has(n.title.toLowerCase())) titleToId.set(n.title.toLowerCase(), n.id);
    graph.setData(graphData); renderFilters(); renderHubs();
  }

  // ── voice: ElevenLabs both ways, through the local server (the key never reaches this page) ──
  //
  // States: idle · standby (waiting for "Wake up Jarvis") · listening (a turn) · thinking · speaking.
  // The mic track is switched off during thinking and speaking, in every mode.
  const Voice = (() => {
    const SILENCE_MS = 900;        // this much quiet after speech ends a turn
    const LEVEL_MS = 50;           // level loop period: setInterval, not RAF (RAF stalls in background tabs)
    const NO_SPEECH_MS = 7000;     // turn open and nothing said: close it quietly
    const MAX_TURN_MS = 30000;     // hard cap on one recording
    const MIN_SPEECH_MS = 200;     // louder-than-room for less than this is a knock, not a word
    const SPEECH_RMS = 0.018;      // never count quieter than this as speech
    const BANDS = 20;              // level bars
    // standby: only short phrases ever leave this computer
    const WAKE_MAX_PHRASE_MS = 4000;   // first sound to last, longer than this is conversation, not the wake phrase: dropped locally
    const WAKE_ROLL_MS = 2500;         // quiet this long: start a fresh recording so clips stay short
    const WAKE_CHECKS_PER_MIN = 6;     // cap on phrases sent for checking, so a TV can't burn the allowance
    const WAKE_QUIET_BEFORE_MS = 300;  // a phrase must start after quiet: the tail of a long chat is not a phrase
    const WAKE_RX = /\bwake[\s,-]*up\b[\s,.!-]*(jarvis|jarvis's|jervis|javis|jarvas|jarves|travis|garvis|harvis)\b[\s,.!-]*/i;
    const SLEEP_RX = /\b(go to sleep|that'?s all|stand ?by|good ?bye|bye|good ?night|done for (today|now))\b/i;

    let state = "idle", ready = false, muted = localStorage.jarvisMuted === "1", standby = localStorage.jarvisStandby === "1";
    let ctx = null, stream = null, micAn = null, outAn = null, rec = null, chunks = [], turn = null;
    let audio = null, endSpeech = null, reveal = null, checks = [];
    const wakeLog = [];   // last standby decisions, for troubleshooting: jarvisVoice.wakeLog
    const cap = $("#caption");

    function caption(text, cls = "") { cap.hidden = !text; cap.className = cls; cap.textContent = text || ""; }
    function setState(s) {
      state = s; Reactor.set(s);
      const mic = $("#btn-mic");
      mic.classList.toggle("on", s === "listening");
      mic.textContent = s === "listening" ? "Stop" : s === "speaking" ? "Cut in" : "Mic";
      if (s === "standby") caption("Standby · say “Wake up Jarvis”", "standby");
      else if (cap.className === "standby") caption("");
    }
    async function audioCtx() {
      ctx = ctx || new AudioContext();
      if (ctx.state === "suspended") await ctx.resume();
      return ctx;
    }
    async function mic() {
      if (stream) return;
      const want = localStorage.jarvisMic || "";
      const opts = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };
      try { stream = await navigator.mediaDevices.getUserMedia({ audio: want ? { ...opts, deviceId: { exact: want } } : opts }); }
      catch (e) {
        if (!want || e.name === "NotAllowedError") throw e;
        localStorage.jarvisMic = "";                     // the chosen mic is gone: fall back to the default
        stream = await navigator.mediaDevices.getUserMedia({ audio: opts });
      }
      micAn = ctx.createAnalyser(); micAn.fftSize = 1024; micAn.smoothingTimeConstant = 0.6;
      ctx.createMediaStreamSource(stream).connect(micAn);
      silentMs = 0; silentWarned = false;
      listMics();
    }
    // Which mic is in use, and a picker for the others (labels only appear once access is allowed).
    let silentMs = 0, silentWarned = false;
    const micName = () => stream?.getAudioTracks()[0]?.label || "your mic";
    async function listMics() {
      const sel = $("#mic-pick");
      let devs = [];
      try { devs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "audioinput"); } catch { return; }
      sel.innerHTML = `<option value="">Windows default</option>` + devs.filter((d) => d.deviceId && d.deviceId !== "default" && d.deviceId !== "communications")
        .map((d, i) => `<option value="${esc(d.deviceId)}">${esc(d.label || `Microphone ${i + 1}`)}</option>`).join("");
      sel.value = localStorage.jarvisMic && [...sel.options].some((o) => o.value === localStorage.jarvisMic) ? localStorage.jarvisMic : "";
      sel.title = `Listening with: ${micName()}`;
    }
    // Switch mic: close the old one; the next recording opens the new one.
    async function pickMic(id) {
      localStorage.jarvisMic = id;
      const was = state;
      if (rec && rec.state !== "inactive") stopRec(true);
      stream?.getTracks().forEach((t) => t.stop()); stream = null; micAn = null;
      if (was === "standby" || was === "listening") setTimeout(() => record(was === "standby" ? "wake" : "turn"), 100);
      else { try { await audioCtx(); await mic(); deafen(); } catch {} }
    }
    // Deaf means deaf: the track is switched off, not just ignored.
    const deafen = () => stream?.getAudioTracks().forEach((t) => (t.enabled = false));
    const hear = () => stream?.getAudioTracks().forEach((t) => (t.enabled = true));

    function rms(an) {
      const b = new Float32Array(an.fftSize); an.getFloatTimeDomainData(b);
      let s = 0; for (const v of b) s += v * v; return Math.sqrt(s / b.length);
    }
    function bands(an) {
      const f = new Uint8Array(an.frequencyBinCount); an.getByteFrequencyData(f);
      // log-spaced bands over the voice range, ~90 Hz to ~4 kHz
      const hz = ctx.sampleRate / an.fftSize, lo = 90 / hz, hi = 4000 / hz, out = [];
      for (let i = 0; i < BANDS; i++) {
        const a = Math.floor(lo * Math.pow(hi / lo, i / BANDS)), z = Math.max(a + 1, Math.floor(lo * Math.pow(hi / lo, (i + 1) / BANDS)));
        let m = 0; for (let k = a; k < z; k++) m = Math.max(m, f[k]); out.push(m / 255);
      }
      return out;
    }

    // Start a recording. mode "turn": a question. mode "wake": standby, listening for the wake phrase.
    async function record(mode) {
      try { await audioCtx(); await mic(); }
      catch (e) { warn(`Microphone unavailable (${e.message}). Type instead.`); setState("idle"); return false; }
      if (ctx.state !== "running") {   // browsers need one click or key after a reload before audio runs
        caption("Click anywhere or press a key to start listening", "standby");
        const go = () => { removeEventListener("pointerdown", go, true); removeEventListener("keydown", go, true); record(mode); };
        addEventListener("pointerdown", go, true); addEventListener("keydown", go, true);
        return false;
      }
      if (!window.MediaRecorder) { warn("This browser can't record audio. Type instead."); return false; }
      const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"].find((m) => MediaRecorder.isTypeSupported(m));
      hear();
      const r = new MediaRecorder(stream, mime ? { mimeType: mime } : {});
      const t = { mode, t0: performance.now(), heard: 0, loudMs: 0, lastLoud: 0, floor: turn?.floor || 0.008, cancel: false, chunks: [] };
      r.ondataavailable = (e) => e.data.size && t.chunks.push(e.data);
      r.onstop = () => finished(r, t);
      rec = r; turn = t;
      r.start(250);
      if (mode === "turn") { setState("listening"); caption("Listening…", "live"); }
      else setState("standby");
      return true;
    }
    function stopRec(cancel) {
      if (!rec || rec.state === "inactive") return;
      turn.cancel = cancel; rec.stop();
    }

    async function finished(r, t) {
      const blob = new Blob(t.chunks, { type: (r.mimeType || "audio/webm").split(";")[0] });
      if (t.mode === "wake") return wakeCheck(blob, t);
      deafen();
      if (t.cancel) return;                                   // whoever cancelled decides what's next
      if (t.loudMs < MIN_SPEECH_MS || !blob.size) { caption(""); return rest(); }
      setState("thinking"); caption("Transcribing…", "live");
      let text = "";
      try { text = await transcribe(blob); }
      catch (e) { warn(`Couldn't transcribe: ${e.message}`); caption(""); return rest(); }
      caption("");
      if (!text) { caption("Didn't catch that."); setTimeout(() => cap.textContent === "Didn't catch that." && caption(""), 2500); return rest(); }
      setState("idle");
      ask(text, { voice: true });
    }
    async function transcribe(blob) {
      const r = await fetch("/api/listen", { method: "POST", headers: { "Content-Type": blob.type }, body: blob });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.status);
      return j.text || "";
    }

    // Standby: a short phrase was heard. Check it for the wake phrase; anything else is dropped.
    async function wakeCheck(blob, t) {
      if (!standby || t.cancel) return;                       // paused or switched off meanwhile
      const now = performance.now();
      checks = checks.filter((x) => now - x < 60000);
      const sendable = t.heard && t.heard - t.t0 >= WAKE_QUIET_BEFORE_MS && t.loudMs >= MIN_SPEECH_MS &&
                       t.lastLoud - t.heard <= WAKE_MAX_PHRASE_MS && checks.length < WAKE_CHECKS_PER_MIN;
      wakeLog.push({ at: Math.round(now), quietBefore: t.heard ? Math.round(t.heard - t.t0) : null,
                     phraseMs: t.heard ? Math.round(t.lastLoud - t.heard) : 0, sent: !!sendable });
      if (wakeLog.length > 20) wakeLog.shift();
      if (!sendable) return record("wake");                   // silence, a knock, a long chat, or over the cap
      checks.push(now);
      record("wake");                                          // keep listening while this one is checked
      let text = "";
      try { text = await transcribe(blob); }
      catch (e) { warn(`Standby couldn't check a phrase: ${e.message}. Turning standby off.`); setStandby(false); return; }
      const m = text.match(WAKE_RX);
      if (!m || !standby || busy || state !== "standby") return;
      stopRec(true); deafen();
      const rest_ = text.slice(m.index + m[0].length).replace(/^[\s,.!?-]+/, "").trim();
      // "Wake up Jarvis, brief me" goes straight to the question.
      ask(rest_.length > 2 ? rest_ : "wake up jarvis", { voice: true });
    }

    // One loop drives both directions: mic level + silence detection while recording,
    // JARVIS's own output level while speaking. Bars are real analyser bands, not decoration.
    setInterval(() => {
      if ((state === "listening" || state === "standby") && micAn && turn && rec?.state === "recording") {
        const now = performance.now(), r = rms(micAn), t = turn;
        const loud = r > Math.max(SPEECH_RMS, t.floor * 3);
        if (!loud && !t.heard) t.floor = t.floor * 0.95 + r * 0.05;   // learn the room
        if (loud) { t.heard = t.heard || now; t.lastLoud = now; t.loudMs += LEVEL_MS; }
        if (t.heard && now - t.lastLoud >= SILENCE_MS) {
          if (t.loudMs >= MIN_SPEECH_MS) stopRec(false);
          else { t.heard = 0; t.loudMs = 0; }                             // a knock: keep going
        } else if (t.mode === "turn" && !t.heard && now - t.t0 > NO_SPEECH_MS) stopRec(false);   // nothing said: rest
        else if (t.mode === "turn" && now - t.t0 > MAX_TURN_MS) stopRec(false);
        else if (t.mode === "wake" && !t.heard && now - t.t0 > WAKE_ROLL_MS) stopRec(false);      // roll over
        else if (t.mode === "wake" && t.heard && now - t.heard > WAKE_MAX_PHRASE_MS) { t.heard = 0; stopRec(false); } // too long: drop
        // A mic that sends pure silence (blocked by Windows, muted, or the wrong device) says so.
        silentMs = r < 0.0004 ? silentMs + LEVEL_MS : 0;
        if (silentMs >= 4000 && !silentWarned) {
          silentWarned = true;
          warn(`“${micName()}” is sending no sound at all. Pick another mic under Core, or check Windows Settings → Privacy & security → Microphone, and that the mic isn't muted.`);
        }
        Reactor.level(Math.min(1, r * 8) * (state === "standby" ? 0.4 : 1), bands(micAn));
      } else if (state === "speaking" && outAn) {
        Reactor.level(Math.min(1, rms(outAn) * 6), bands(outAn));
      } else {
        Reactor.level(0, null);
      }
    }, LEVEL_MS);

    async function say(text, el) {
      if (muted || !ready || !text) return;
      deafen();
      let blob;
      try {
        await audioCtx();
        const r = await fetch("/api/speak", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
        blob = await r.blob();
      } catch (e) { warn(`Voice output failed: ${e.message}. The answer is on screen.`); return; }
      audio = new Audio(URL.createObjectURL(blob));
      const src = ctx.createMediaElementSource(audio);
      outAn = ctx.createAnalyser(); outAn.fftSize = 1024; src.connect(outAn); outAn.connect(ctx.destination);
      // live caption: the words light up as they're said
      const words = text.split(/(\s+)/);
      if (el) {
        reveal = setInterval(() => {
          const d = audio.duration, k = d ? Math.ceil(words.length * Math.min(1, audio.currentTime / d)) : 0;
          el.innerHTML = `${esc(words.slice(0, k).join(""))}<span class="unsaid">${esc(words.slice(k).join(""))}</span>`;
        }, 80);
      }
      setState("speaking");
      await new Promise((res) => {
        endSpeech = res; audio.onended = res; audio.onerror = res;
        audio.play().catch((e) => { warn(`Couldn't play audio (${e.message}).`); res(); });
      });
      clearInterval(reveal); if (el) el.textContent = text;
      URL.revokeObjectURL(audio.src); audio = null; outAn = null; endSpeech = null;
      if (state === "speaking") setState("idle");
    }
    function stopSpeaking() { if (audio) { audio.pause(); endSpeech?.(); } }

    // Where to go when nothing is happening: standby if it's on, otherwise idle.
    function rest() {
      if (standby && ready) record("wake");
      else { deafen(); setState("idle"); }
    }
    // After an answer: a spoken turn keeps the conversation open (once), unless it was goodbye.
    function after(q, opts) {
      if (state !== "idle" && state !== "thinking") return;
      if (opts.voice && !SLEEP_RX.test(q)) record("turn");
      else rest();
    }
    // Before a typed question or a cut-in: stop speaking and recording, keep the standby setting.
    function pause() {
      stopSpeaking();
      if (rec && rec.state !== "inactive") stopRec(true);
      deafen(); caption("");
    }

    function setStandby(on) {
      standby = on; localStorage.jarvisStandby = on ? "1" : "0";
      const b = $("#btn-standby"); b.classList.toggle("on", on); b.textContent = on ? "Standby on" : "Standby";
      chip();
      if (on && (state === "idle")) rest();
      if (!on && state === "standby") { stopRec(true); deafen(); setState("idle"); }
    }
    function setMuted(m) {
      muted = m; localStorage.jarvisMuted = m ? "1" : "0";
      if (m && state === "speaking") stopSpeaking();
      $("#btn-mute").classList.toggle("on", m);
      $("#btn-mute").textContent = m ? "Unmute" : "Mute";
      chip();
    }
    let quota = null;
    function chip() {
      const c = $("#chip-voice");
      if (!ready) { c.textContent = "Voice off"; c.className = "chip warn"; return; }
      c.textContent = standby ? "Standby" : muted ? "Voice muted" : "Voice on";
      c.className = "chip " + (muted && !standby ? "dim" : "live");
      c.title = "ElevenLabs, through the local server." +
        (standby ? " Standby: the mic is open; only short phrases are sent, to check for “Wake up Jarvis”." : "") +
        (quota ? ` ${quota.used.toLocaleString()} of ${quota.limit.toLocaleString()} characters used this month.` : "");
    }
    async function init() {
      let v;
      try { v = await api("/api/voice"); } catch (e) { v = { ready: false }; }
      ready = !!v.ready; quota = v.quota;
      const why = ready ? "" : "No ELEVENLABS_API_KEY in .env, so voice is off. Typing works.";
      for (const id of ["#btn-mic", "#btn-mute", "#btn-standby"]) { $(id).disabled = !ready; $(id).title = why || $(id).dataset.title; }
      if (!navigator.mediaDevices?.getUserMedia) {
        for (const id of ["#btn-mic", "#btn-standby"]) { $(id).disabled = true; $(id).title = "No microphone access here. Open http://127.0.0.1:7777 in Chrome or Edge."; }
      }
      if (!ready) warn(why);
      else if (quota && quota.limit && quota.used / quota.limit > 0.9) warn(`ElevenLabs: ${quota.used} of ${quota.limit} characters used this month. Mute to save the rest.`);
      setMuted(muted); setStandby(standby && ready);
      $("#mic-pick").onchange = (e) => { pickMic(e.target.value); e.target.blur(); };
      listMics();
    }
    // Space or the Mic button: listen now; while listening, end the turn; while speaking, cut in.
    function toggle() {
      if (state === "listening") stopRec(false);
      else if (state === "thinking") return;
      else { pause(); record("turn"); }
    }
    // Esc: stop whatever is happening (standby stays on). Returns false if nothing was.
    function cancel() {
      if (state === "speaking" || state === "listening") { pause(); rest(); return true; }
      return false;
    }
    return { init, say, toggle, cancel, pause, after, rest, setState, setMuted, setStandby,
             get state() { return state; }, get muted() { return muted; }, get standby() { return standby; }, get wakeLog() { return wakeLog; },
             // true if anything could be capturing sound right now (used by the deaf-while-speaking test)
             get micLive() { return !!(stream?.getAudioTracks().some((t) => t.enabled) || rec?.state === "recording"); } };
  })();
  window.jarvisVoice = Voice;

  $("#ask").addEventListener("submit", (e) => { e.preventDefault(); ask(input.value); });
  $("#transcript").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-say]");
    if (b) { b.parentElement.remove(); ask(b.dataset.say); }
  });
  $("#btn-brief").addEventListener("click", () => ask("brief me"));
  $("#btn-plan").addEventListener("click", () => ask("plan my day"));
  $("#btn-memory").addEventListener("click", () => ask("what do you remember?"));
  $("#btn-mic").addEventListener("click", () => Voice.toggle());
  $("#btn-mute").addEventListener("click", () => Voice.setMuted(!Voice.muted));
  $("#btn-standby").addEventListener("click", () => Voice.setStandby(!Voice.standby));
  // card rows in the inspector focus their node without replacing the card
  $("#insp-body").addEventListener("click", (e) => {
    const a = e.target.closest(".crow[data-id]");
    if (a) { e.stopPropagation(); const i = graph.byId.get(a.dataset.id); if (i !== undefined) { graph.focus = i; graph.panTo(i); } }
  });

  document.addEventListener("keydown", (e) => {
    const typing = document.activeElement === input || e.target.closest?.("input, textarea, [contenteditable]");
    if (e.key === "Escape") { if (!Voice.cancel()) graph.clear(); input.blur(); return; }
    if (typing) return;
    // Space always means "talk", even right after clicking a button (which would otherwise press it again)
    if (e.code === "Space" && !e.repeat && (!e.target.closest("button") || e.target.closest(".actions"))) { e.preventDefault(); Voice.toggle(); }
    if (e.key === "/") { e.preventDefault(); input.focus(); }
  });

  // ── clock (Brisbane) ──────────────────────────────────────────────────────
  const tz = "Australia/Brisbane";
  const fmtT = new Intl.DateTimeFormat("en-AU", { timeZone: tz, hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  const fmtD = new Intl.DateTimeFormat("en-AU", { timeZone: tz, weekday: "short", day: "2-digit", month: "short", year: "numeric" });
  function tick() {
    const p = Object.fromEntries(fmtT.formatToParts(new Date()).map((x) => [x.type, x.value]));
    $("#clock-hm").textContent = `${p.hour}:${p.minute}`;
    $("#clock-s").textContent = p.second;
    $("#clock-date").textContent = fmtD.format(new Date()).replace(/,/g, "").toUpperCase() + " · AEST";
  }
  tick(); setInterval(tick, 1000);

  // ── reactor HUD (state only; voice drives it in step 4) ────────────────────
  const Reactor = (() => {
    const cv = $("#reactor"), g = cv.getContext("2d"), S = cv.width, C = S / 2;
    let state = "idle", level = 0;
    const COLORS = { idle: "92,200,255", standby: "95,212,160", listening: "95,212,160", thinking: "240,180,90", speaking: "92,200,255" };
    for (let i = 0; i < 20; i++) $("#bars").appendChild(document.createElement("i"));
    function draw(t) {
      g.clearRect(0, 0, S, S);
      const col = COLORS[state], s = t / 1000;
      const speed = { idle: 0.15, standby: 0.1, listening: 0.4, thinking: 1.6, speaking: 0.6 }[state];
      g.lineWidth = 1.5;
      for (let ring = 0; ring < 3; ring++) {
        const R = 40 + ring * 22, segs = 3 + ring * 2, rot = s * speed * (ring % 2 ? -1 : 1);
        g.strokeStyle = `rgba(${col},${0.55 - ring * 0.14})`;
        for (let k = 0; k < segs; k++) {
          const a0 = rot + (k / segs) * Math.PI * 2;
          g.beginPath(); g.arc(C, C, R, a0, a0 + (Math.PI * 2 / segs) * 0.62); g.stroke();
        }
      }
      const breathe = state === "idle" || state === "standby" ? 0.5 + 0.5 * Math.sin(s * 1.2) : level;
      const r = 20 + breathe * 10;
      const grd = g.createRadialGradient(C, C, 2, C, C, r + 14);
      grd.addColorStop(0, `rgba(${col},0.9)`); grd.addColorStop(0.45, `rgba(${col},0.35)`); grd.addColorStop(1, `rgba(${col},0)`);
      g.fillStyle = grd; g.beginPath(); g.arc(C, C, r + 14, 0, Math.PI * 2); g.fill();
      requestAnimationFrame(draw);
    }
    requestAnimationFrame(draw);
    return {
      set(s) { state = s; $("#reactor-label").textContent = s; },
      level(v, bands) {
        level = v;
        const bars = $("#bars").children;
        for (let i = 0; i < bars.length; i++) bars[i].style.height = `${2 + (bands ? bands[i] || 0 : 0) * 24}px`;
      },
    };
  })();
  window.Reactor = Reactor;

  // ── goals (day / week / month) ─────────────────────────────────────────────
  const GOALS_REFRESH_MS = 60_000;
  let goalPeriod = "day";
  const num = (v, money) => (money ? "$" : "") + Math.round(v).toLocaleString("en-AU");
  const DOW = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"];
  function when(iso, period) {
    const d = iso.slice(0, 10), t = iso.slice(11, 16);
    if (period === "day") return t;
    const dt = new Date(d + "T12:00:00");
    return period === "week" ? `${DOW[dt.getDay()]} ${t}` : `${d.slice(8, 10)}/${d.slice(5, 7)} ${t}`;
  }
  function leadLinks(rows, max) {
    return rows.slice(0, max).map((r) => `<a data-id="${esc(r.id)}"><span class="dot" style="background:${STATUS_COLORS[r.status] || "#888"}"></span>${esc(r.name)}<span class="deg">${esc(r.status)}</span></a>`).join("") +
      (rows.length > max ? `<div class="insp-empty" style="font-size:10.5px">+${rows.length - max} more in the CRM</div>` : "");
  }
  function renderGoals(r) {
    $("#goals-label").textContent = r.label;
    let h = r.warnings.map((w) => `<div class="gwarn">⚠ ${esc(w)}</div>`).join("");
    if (!r.goals.length) h += `<div class="insp-empty">No ${r.period === "day" ? "daily" : r.period + "ly"} goals yet. Add them in ${esc(r.file)}.</div>`;
    for (const g of r.goals) {
      if (g.manual) {
        h += `<div class="goal check ${g.done ? "done" : ""}" data-goal="${esc(g.id)}" data-done="${g.done ? 1 : 0}" role="checkbox" aria-checked="${!!g.done}" tabindex="0">
                <span class="box"></span><span class="txt">${esc(g.text)}</span></div>`;
      } else if (g.value === null || g.value === undefined) {
        h += `<div class="goal"><div class="row"><span class="txt">${esc(g.text)}</span><span class="val">—</span></div><div class="q">${esc(g.note || "")}</div></div>`;
      } else {
        const pct = g.pct ?? 0;
        h += `<div class="goal ${pct >= 1 ? "hit" : ""}"><div class="row"><span class="txt">${esc(g.text)}</span>
                <span class="val">${num(g.value, g.money)}<small> / ${g.target ? num(g.target, g.money) : "?"}</small></span></div>
                <div class="bar"><i style="width:${(pct * 100).toFixed(1)}%"></i></div><div class="q">${esc(g.note)}</div></div>`;
      }
    }
    h += `<div class="gsec"><span>Catch-ups</span><span>${r.catchups.length}</span></div>` +
      (r.catchups.length ? r.catchups.map((c) => `<div class="cu"><span class="t">${when(c.when, r.period)}</span><span>${esc(c.title)}</span></div>`).join("")
                         : `<div class="insp-empty" style="font-size:11px">Nothing in the calendar.</div>`);
    const f = r.followups;
    if (f.overdue.length) h += `<div class="gsec"><span>Follow-ups overdue</span><span class="bad">${f.overdue.length}</span></div><div class="fu">${leadLinks(f.overdue, 5)}</div>`;
    h += `<div class="gsec"><span>Follow-ups due</span><span>${f.due.length}</span></div>` +
      (f.due.length ? `<div class="fu">${leadLinks(f.due, 6)}</div>` : `<div class="insp-empty" style="font-size:11px">None due.</div>`);
    $("#goals-body").innerHTML = h;
    $("#goals-body").dataset.period = r.period;
  }
  async function loadGoals() {
    try { renderGoals(await api(`/api/goals?period=${goalPeriod}`)); }
    catch (e) { $("#goals-body").innerHTML = `<div class="gwarn">⚠ Goals unavailable: ${esc(e.message)}</div>`; }
  }
  document.querySelector("#goals-panel .tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-period]"); if (!b) return;
    goalPeriod = b.dataset.period;
    document.querySelectorAll("#goals-panel .tabs button").forEach((x) => x.classList.toggle("on", x === b));
    loadGoals();
  });
  async function toggleGoal(el) {
    try {
      renderGoals(await api("/api/goals/toggle", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ period: goalPeriod, id: el.dataset.goal, done: el.dataset.done !== "1" }) }));
    } catch (e) { warn(`Couldn't save that goal: ${e.message}`); }
  }
  $("#goals-body").addEventListener("click", (e) => { const g = e.target.closest(".goal.check"); if (g) toggleGoal(g); });
  $("#goals-body").addEventListener("keydown", (e) => { const g = e.target.closest(".goal.check"); if (g && (e.key === " " || e.key === "Enter")) { e.preventDefault(); toggleGoal(g); } });
  setInterval(loadGoals, GOALS_REFRESH_MS);

  // ── boot ──────────────────────────────────────────────────────────────────
  async function boot() {
    let status;
    try {
      [status, graphData] = await Promise.all([api("/api/status"), api("/api/graph")]);
    } catch (e) {
      warn(`JARVIS server not reachable (${e.message}). Is agent/main.py running?`);
      return;
    }
    const stress = +new URLSearchParams(location.search).get("stress");
    if (stress > 0) graphData = synth(graphData, stress);
    $("#company").textContent = status.company;
    const mode = $("#chip-mode");
    mode.textContent = status.mode === "demo" ? "Demo data" : "Live data";
    mode.className = "chip " + (status.mode === "demo" ? "warn" : "live");
    const chip = $("#chip-model");
    if (status.model !== "missing") {
      chip.textContent = "Model on"; chip.className = "chip live";
      chip.title = `Language model ${status.model}. Paid per use; web lookups ask first.`;
    } else {
      chip.title = "No language model connected. Answers come from keyword routing over your files, and say so.";
    }
    warn(status.warnings);
    for (const n of graphData.nodes) if (!titleToId.has(n.title.toLowerCase())) titleToId.set(n.title.toLowerCase(), n.id);
    layoutReserve();
    graph.setData(graphData);
    renderFilters(); renderHubs(); loadGoals(); Voice.init();
  }

  // ?stress=3000 adds synthetic nodes to prove the graph holds up past 1,500.
  function synth(d, n) {
    const nodes = [...d.nodes], edges = [...d.edges];
    let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    for (let i = 0; i < n; i++) {
      const id = `synth:${i}`; nodes.push({ id, title: `Synthetic ${i}`, type: "note", degree: 0 });
      const links = 1 + Math.floor(rnd() * 3);
      for (let k = 0; k < links; k++) edges.push([id, nodes[Math.floor(rnd() * (nodes.length - 1))].id]);
    }
    const deg = new Map(); for (const [a, b] of edges) { deg.set(a, (deg.get(a) || 0) + 1); deg.set(b, (deg.get(b) || 0) + 1); }
    nodes.forEach((x) => (x.degree = deg.get(x.id) || 0));
    return { ...d, nodes: nodes.map((x) => ({ ...x })), edges };
  }

  boot();
})();
