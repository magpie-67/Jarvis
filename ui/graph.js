// graph.js: canvas force-directed graph. No libraries.
//
// Canvas, not SVG: one draw call per frame instead of one DOM node per element.
// Repulsion uses a spatial grid with a distance cutoff, so cost stays near-linear.
// Labels are placed most-connected first; any label that would overlap one already
// placed is skipped.
(() => {
  "use strict";

  // ── tunables ──────────────────────────────────────────────────────────────
  const REPULSE_CUTOFF = 150;      // world units; pairs further apart ignore each other
  const REPULSE_STRENGTH = 900;
  const SPRING = 0.05;
  const GRAVITY = 0.006;
  const FRICTION = 0.62;
  const ALPHA_DECAY = 0.982;
  const ALPHA_SLEEP = 0.008;
  const PRESETTLE_TICKS = 80;      // run before first paint so the load looks calm
  const LABEL_MIN_SCREEN_R = 4.4;  // node must be this big on screen to earn a label
  const LABEL_MAX = 260;
  const DIM_ALPHA = 0.1;           // everything not highlighted drops to ~10%
  const PULSE_EVERY_MS = 3200;
  const PULSE_TRAVEL_MS = 1400;
  const BREATH_AMPLITUDE = 1.4;    // world units of idle drift

  const TYPE_COLORS = {
    client: "#5fd4a0", lead: "#4fb6e6", person: "#e8f4ff", company: "#ffffff",
    offer: "#f0b45a", goal: "#e8c27a", playbook: "#9fd0ff", industry: "#9b8cff",
    suburb: "#4f627a", meeting: "#6f8dff", review: "#59d0c8", log: "#2f6c8c",
    idea: "#7fa3c4", clipping: "#ff7a59", memory: "#c9a2ff", note: "#8aa0b8", pdf: "#b7c4d0",
  };
  const FALLBACK = ["#8aa0b8", "#7fc8c0", "#a59bd8", "#c0a080", "#80a8d8"];

  function typeColor(t) {
    if (TYPE_COLORS[t]) return TYPE_COLORS[t];
    let h = 0;
    for (const c of t) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    return FALLBACK[h % FALLBACK.length];
  }

  function rgba(hex, a) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
  }

  function mulberry32(a) {
    return () => {
      a |= 0; a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  class Graph {
    constructor(canvas, opts = {}) {
      this.c = canvas;
      this.ctx = canvas.getContext("2d");
      this.on = { select: () => {}, path: () => {}, hover: () => {}, ...opts };
      this.nodes = []; this.edges = []; this.adj = []; this.byId = new Map();
      this.hidden = new Set();
      this.cam = { x: 0, y: 0, k: 1 }; this.camTo = null;
      this.hover = -1; this.focus = -1; this.pathIdx = []; this.pathEdges = new Set(); this.cited = [];
      this.alpha = 1;
      this.lastInteract = 0; this.pulse = null; this.nextPulse = performance.now() + 1500;
      this.reserve = { left: 0, right: 0, top: 0, bottom: 0 };
      this.frameMs = 0;
      this._bind();
      this._resize();
      new ResizeObserver(() => this._resize()).observe(document.documentElement);
      requestAnimationFrame((t) => this._frame(t));
    }

    // ── data ────────────────────────────────────────────────────────────────
    setData({ nodes, edges }) {
      const rand = mulberry32(67);
      const order = nodes.map((n, i) => i).sort((a, b) => nodes[b].degree - nodes[a].degree);
      const golden = Math.PI * (3 - Math.sqrt(5));
      this.nodes = nodes.map((n) => ({ ...n, x: 0, y: 0, vx: 0, vy: 0, fixed: false,
        r: 2.4 + Math.sqrt(n.degree) * 1.55, color: typeColor(n.type),
        phase: rand() * Math.PI * 2, tw: 0 }));
      order.forEach((idx, rank) => {   // hubs start near the middle: faster, stable settle
        const n = this.nodes[idx], rad = 14 * Math.sqrt(rank + 1);
        n.x = Math.cos(rank * golden) * rad + (rand() - 0.5) * 6;
        n.y = Math.sin(rank * golden) * rad + (rand() - 0.5) * 6;
      });
      this.byId = new Map(this.nodes.map((n, i) => [n.id, i]));
      this.adj = this.nodes.map(() => []);
      this.edges = [];
      for (const [a, b] of edges) {
        const i = this.byId.get(a), j = this.byId.get(b);
        if (i === undefined || j === undefined) continue;
        this.edges.push([i, j]); this.adj[i].push(j); this.adj[j].push(i);
      }
      this.labelOrder = order;
      this.hover = this.focus = -1; this.cited = []; this._setPath([]);   // indices from old data are meaningless now
      this.alpha = 1;
      for (let t = 0; t < PRESETTLE_TICKS; t++) this._tick();
      this.fit(false);
    }

    setHidden(types) { this.hidden = new Set(types); this.lastInteract = performance.now(); }
    visible(i) { return !this.hidden.has(this.nodes[i].type); }
    typeColor(t) { return typeColor(t); }

    // ── simulation ──────────────────────────────────────────────────────────
    _tick() {
      const N = this.nodes, n = N.length, a = this.alpha;
      const fx = new Float32Array(n), fy = new Float32Array(n);
      // repulsion via spatial grid
      const cell = REPULSE_CUTOFF, cut2 = cell * cell, grid = new Map();
      for (let i = 0; i < n; i++) {
        const key = (Math.floor(N[i].x / cell) + 4096) * 8192 + (Math.floor(N[i].y / cell) + 4096);
        let b = grid.get(key); if (!b) grid.set(key, (b = [])); b.push(i);
      }
      for (let i = 0; i < n; i++) {
        const p = N[i], gx = Math.floor(p.x / cell) + 4096, gy = Math.floor(p.y / cell) + 4096;
        const ci = 1 + Math.sqrt(p.degree) * 0.35;
        for (let ox = -1; ox <= 1; ox++) for (let oy = -1; oy <= 1; oy++) {
          const b = grid.get((gx + ox) * 8192 + gy + oy); if (!b) continue;
          for (const j of b) {
            if (j <= i) continue;
            const q = N[j]; let dx = p.x - q.x, dy = p.y - q.y, d2 = dx * dx + dy * dy;
            if (d2 > cut2) continue;
            if (d2 < 1) { dx = (i % 7) - 3 + 0.5; dy = (j % 5) - 2 + 0.5; d2 = dx * dx + dy * dy; }
            const f = (REPULSE_STRENGTH * ci * (1 + Math.sqrt(q.degree) * 0.35) * a) / d2;
            const d = Math.sqrt(d2), ux = dx / d, uy = dy / d;
            fx[i] += ux * f; fy[i] += uy * f; fx[j] -= ux * f; fy[j] -= uy * f;
          }
        }
      }
      // springs
      for (const [i, j] of this.edges) {
        const p = N[i], q = N[j];
        const dx = q.x - p.x, dy = q.y - p.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
        const L = 26 + 3.2 * (Math.sqrt(p.degree) + Math.sqrt(q.degree));
        const f = (d - L) * SPRING * a / d;
        const wi = q.degree / (p.degree + q.degree), wj = 1 - wi;
        fx[i] += dx * f * wi; fy[i] += dy * f * wi; fx[j] -= dx * f * wj; fy[j] -= dy * f * wj;
      }
      // gravity + integrate
      for (let i = 0; i < n; i++) {
        const p = N[i];
        if (p.fixed) { p.vx = p.vy = 0; continue; }
        p.vx = (p.vx + fx[i] - p.x * GRAVITY * a) * FRICTION;
        p.vy = (p.vy + fy[i] - p.y * GRAVITY * a) * FRICTION;
        const s = Math.hypot(p.vx, p.vy); if (s > 40) { p.vx *= 40 / s; p.vy *= 40 / s; }
        p.x += p.vx; p.y += p.vy;
      }
      this.alpha *= ALPHA_DECAY;
    }

    reheat(to = 0.3) { this.alpha = Math.max(this.alpha, to); }

    // ── camera ──────────────────────────────────────────────────────────────
    _resize() {
      const dpr = window.devicePixelRatio || 1;
      this.W = window.innerWidth; this.H = window.innerHeight; this.dpr = dpr;
      this.c.width = Math.round(this.W * dpr); this.c.height = Math.round(this.H * dpr);
      this._reticle = null;
    }

    setReserve(r) { this.reserve = { ...this.reserve, ...r }; this._reticle = null; }

    center() {
      const r = this.reserve;
      return { x: r.left + (this.W - r.left - r.right) / 2, y: r.top + (this.H - r.top - r.bottom) / 2,
               w: this.W - r.left - r.right, h: this.H - r.top - r.bottom };
    }

    // On-screen radius: linear when zoomed out, square-root when zoomed in, so close-ups
    // spread nodes apart instead of inflating them.
    sr(n) { const k = this.cam.k; return Math.max(1.2, n.r * (k <= 1 ? k : Math.sqrt(k))); }

    toScreen(x, y) { const c = this.center(); return [(x - this.cam.x) * this.cam.k + c.x, (y - this.cam.y) * this.cam.k + c.y]; }
    toWorld(sx, sy) { const c = this.center(); return [(sx - c.x) / this.cam.k + this.cam.x, (sy - c.y) / this.cam.k + this.cam.y]; }

    fit(animate = true) {
      const vis = this.nodes.filter((n) => !this.hidden.has(n.type));
      if (!vis.length) return;
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const n of vis) { x0 = Math.min(x0, n.x); y0 = Math.min(y0, n.y); x1 = Math.max(x1, n.x); y1 = Math.max(y1, n.y); }
      const c = this.center(), radius = Math.min(c.w, c.h) * 0.42;
      const span = Math.max(x1 - x0, y1 - y0, 1) / 2;
      const target = { x: (x0 + x1) / 2, y: (y0 + y1) / 2, k: Math.min(3, Math.max(0.12, radius / span)) };
      if (animate) this.camTo = { ...target, t0: performance.now(), from: { ...this.cam } };
      else this.cam = target;
    }

    panTo(i, k) {
      const n = this.nodes[i];
      this.camTo = { x: n.x, y: n.y, k: k ?? Math.max(this.cam.k, 1.1), t0: performance.now(), from: { ...this.cam } };
    }

    // ── selection ───────────────────────────────────────────────────────────
    focusId(id, pan = true) {
      const i = this.byId.get(id); if (i === undefined) return;
      if (!this.visible(i)) { this.hidden.delete(this.nodes[i].type); this.on.unhide?.(this.nodes[i].type); }
      this.focus = i; this._setPath([]);
      if (pan) this.panTo(i);
      this.on.select(this.nodes[i]);
    }

    clear() { this.focus = -1; this.cited = []; this._setPath([]); this.on.select(null); }

    // Nodes an answer drew on: lit together (everything else dims) until the next click.
    setCited(ids) {
      this.cited = ids.map((id) => this.byId.get(id)).filter((i) => i !== undefined);
      for (const i of this.cited) if (!this.visible(i)) { this.hidden.delete(this.nodes[i].type); this.on.unhide?.(this.nodes[i].type); }
      this.focus = -1; this._setPath([]);
      if (this.cited.length) this.panTo(this.cited[0]);
    }

    shortestPath(a, b) {
      const prev = new Int32Array(this.nodes.length).fill(-1); prev[a] = a;
      const q = [a];
      for (let h = 0; h < q.length; h++) {
        const x = q[h]; if (x === b) break;
        for (const y of this.adj[x]) if (prev[y] === -1 && this.visible(y)) { prev[y] = x; q.push(y); }
      }
      if (prev[b] === -1) return [];
      const path = [b]; while (path[path.length - 1] !== a) path.push(prev[path[path.length - 1]]);
      return path.reverse();
    }

    _setPath(p) {
      this.pathIdx = p; this.pathEdges = new Set();
      for (let k = 1; k < p.length; k++) this.pathEdges.add(Math.min(p[k - 1], p[k]) + ":" + Math.max(p[k - 1], p[k]));
    }

    _highlight() {
      if (this.pathIdx.length) return new Set(this.pathIdx);
      const c = this.hover >= 0 ? this.hover : this.focus;
      if (c < 0) return this.cited.length ? new Set(this.cited) : null;
      return new Set([c, ...this.adj[c].filter((j) => this.visible(j))]);
    }

    // ── input ───────────────────────────────────────────────────────────────
    _hit(sx, sy) {
      let best = -1, bd = Infinity;
      for (let i = 0; i < this.nodes.length; i++) {
        if (!this.visible(i)) continue;
        const n = this.nodes[i], [x, y] = this.toScreen(n.x, n.y), d = Math.hypot(x - sx, y - sy);
        if (d < this.sr(n) + 4 && d < bd) { bd = d; best = i; }
      }
      return best;
    }

    _bind() {
      const c = this.c; let down = null;
      c.addEventListener("pointerdown", (e) => {
        c.setPointerCapture(e.pointerId);
        down = { x: e.clientX, y: e.clientY, node: this._hit(e.clientX, e.clientY), moved: false, cam: { ...this.cam } };
        this.camTo = null; this.lastInteract = performance.now();
      });
      c.addEventListener("pointermove", (e) => {
        this.lastInteract = performance.now();
        if (!down) {
          const h = this._hit(e.clientX, e.clientY);
          if (h !== this.hover) { this.hover = h; this.on.hover(h >= 0 ? this.nodes[h] : null); }
          c.classList.toggle("over-node", h >= 0);
          return;
        }
        const dx = e.clientX - down.x, dy = e.clientY - down.y;
        if (!down.moved && Math.hypot(dx, dy) < 4) return;
        down.moved = true; c.classList.add("dragging");
        if (down.node >= 0) {
          const n = this.nodes[down.node], [wx, wy] = this.toWorld(e.clientX, e.clientY);
          n.fixed = true; n.x = wx; n.y = wy; this.hover = down.node; this.reheat(0.12);
        } else {
          this.cam.x = down.cam.x - dx / this.cam.k; this.cam.y = down.cam.y - dy / this.cam.k;
        }
      });
      const up = (e) => {
        if (!down) return;
        c.classList.remove("dragging");
        if (down.node >= 0) this.nodes[down.node].fixed = false;
        if (!down.moved) {
          const i = down.node;
          if (i < 0) this.clear();
          else if (e.shiftKey && this.focus >= 0 && i !== this.focus) {
            const p = this.shortestPath(this.focus, i);
            this._setPath(p);
            this.on.path(p.map((k) => this.nodes[k]), this.nodes[this.focus], this.nodes[i]);
          } else { this.focus = i; this.cited = []; this._setPath([]); this.on.select(this.nodes[i]); }
        }
        down = null;
      };
      c.addEventListener("pointerup", up);
      c.addEventListener("pointercancel", up);
      c.addEventListener("pointerleave", () => { if (!down && this.hover >= 0) { this.hover = -1; this.on.hover(null); } });
      c.addEventListener("wheel", (e) => {
        e.preventDefault(); this.camTo = null; this.lastInteract = performance.now();
        const [wx, wy] = this.toWorld(e.clientX, e.clientY);
        const k = Math.min(6, Math.max(0.08, this.cam.k * Math.exp(-e.deltaY * 0.0015)));
        const c0 = this.center();
        this.cam.k = k; this.cam.x = wx - (e.clientX - c0.x) / k; this.cam.y = wy - (e.clientY - c0.y) / k;
      }, { passive: false });
      c.addEventListener("dblclick", (e) => { if (this._hit(e.clientX, e.clientY) < 0) this.fit(); });
    }

    // ── render ──────────────────────────────────────────────────────────────
    _frame(t) {
      const t0 = performance.now();
      if (this.alpha > ALPHA_SLEEP) this._tick();
      if (this.camTo) {
        const u = Math.min(1, (t - this.camTo.t0) / 450), e = 1 - Math.pow(1 - u, 3), f = this.camTo.from;
        this.cam = { x: f.x + (this.camTo.x - f.x) * e, y: f.y + (this.camTo.y - f.y) * e, k: f.k + (this.camTo.k - f.k) * e };
        if (u >= 1) this.camTo = null;
      }
      this._draw(t);
      this.frameMs = this.frameMs * 0.9 + (performance.now() - t0) * 0.1;
      requestAnimationFrame((tt) => this._frame(tt));
    }

    _drawReticle(ctx) {
      const c = this.center(), R = Math.min(c.w, c.h) * 0.46;
      if (!this._reticle || this._reticle.R !== R) {
        const off = document.createElement("canvas"), s = Math.ceil(R * 2 + 60), d = this.dpr;
        off.width = s * d; off.height = s * d;
        const g = off.getContext("2d"); g.scale(d, d); g.translate(s / 2, s / 2);
        g.strokeStyle = "rgba(92,200,255,0.30)"; g.lineWidth = 1;
        g.shadowColor = "rgba(92,200,255,0.35)"; g.shadowBlur = 8;
        g.beginPath(); g.arc(0, 0, R, 0, Math.PI * 2); g.stroke();
        g.shadowBlur = 0;
        g.strokeStyle = "rgba(92,200,255,0.10)";
        g.beginPath(); g.arc(0, 0, R - 14, 0, Math.PI * 2); g.stroke();
        for (let deg = 0; deg < 360; deg += 5) {
          const a = (deg - 90) * Math.PI / 180, long = deg % 30 === 0, l = long ? 9 : 4;
          g.strokeStyle = long ? "rgba(92,200,255,0.45)" : "rgba(92,200,255,0.18)";
          g.beginPath(); g.moveTo(Math.cos(a) * R, Math.sin(a) * R);
          g.lineTo(Math.cos(a) * (R + l), Math.sin(a) * (R + l)); g.stroke();
          if (long) {
            g.fillStyle = "rgba(111,138,160,0.75)"; g.font = "9px " + getComputedStyle(document.body).fontFamily;
            g.textAlign = "center"; g.textBaseline = "middle";
            g.fillText(String(deg).padStart(3, "0"), Math.cos(a) * (R + 20), Math.sin(a) * (R + 20));
          }
        }
        this._reticle = { canvas: off, R, s };
      }
      const r = this._reticle;
      ctx.drawImage(r.canvas, c.x - r.s / 2, c.y - r.s / 2, r.s, r.s);
    }

    _draw(t) {
      const ctx = this.ctx, N = this.nodes, k = this.cam.k;
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, this.W, this.H);
      this._drawReticle(ctx);
      if (!N.length) return;

      const hl = this._highlight(), dim = !!hl;
      const c = this.center(), breath = t * 0.0006;
      const sx = new Float32Array(N.length), sy = new Float32Array(N.length);
      for (let i = 0; i < N.length; i++) {
        const n = N[i];
        const bx = n.fixed ? 0 : Math.sin(breath + n.phase) * BREATH_AMPLITUDE;
        const by = n.fixed ? 0 : Math.cos(breath * 0.8 + n.phase) * BREATH_AMPLITUDE;
        sx[i] = (n.x + bx - this.cam.x) * k + c.x; sy[i] = (n.y + by - this.cam.y) * k + c.y;
      }
      const on = (i) => sx[i] > -50 && sx[i] < this.W + 50 && sy[i] > -50 && sy[i] < this.H + 50;

      // edges
      ctx.lineWidth = 1;
      ctx.strokeStyle = dim ? "rgba(120,180,220,0.025)" : "rgba(120,180,220,0.13)";
      ctx.beginPath();
      const strong = [];
      for (const [i, j] of this.edges) {
        if (!this.visible(i) || !this.visible(j) || (!on(i) && !on(j))) continue;
        if (dim && hl.has(i) && hl.has(j) &&
            (!this.pathIdx.length || this.pathEdges.has(Math.min(i, j) + ":" + Math.max(i, j)))) { strong.push([i, j]); continue; }
        ctx.moveTo(sx[i], sy[i]); ctx.lineTo(sx[j], sy[j]);
      }
      ctx.stroke();
      if (strong.length) {
        ctx.strokeStyle = this.pathIdx.length ? "rgba(92,200,255,0.95)" : "rgba(150,210,245,0.55)";
        ctx.lineWidth = this.pathIdx.length ? 2 : 1.2;
        ctx.beginPath();
        for (const [i, j] of strong) { ctx.moveTo(sx[i], sy[i]); ctx.lineTo(sx[j], sy[j]); }
        ctx.stroke(); ctx.lineWidth = 1;
      }

      // idle pulse along a random link
      this._pulse(ctx, t, sx, sy, on, dim);

      // nodes
      const lifted = this.hover >= 0 ? this.hover : -1;
      for (let i = 0; i < N.length; i++) {
        if (!this.visible(i) || !on(i) || i === lifted) continue;
        const n = N[i], r = this.sr(n);
        ctx.fillStyle = dim && !hl.has(i) ? rgba(n.color, DIM_ALPHA) : n.color;
        ctx.beginPath(); ctx.arc(sx[i], sy[i], r, 0, Math.PI * 2); ctx.fill();
      }
      for (const i of [this.focus, ...this.pathIdx, ...this.cited]) {
        if (i < 0 || !this.visible(i)) continue;
        ctx.strokeStyle = "rgba(92,200,255,0.9)";
        ctx.beginPath(); ctx.arc(sx[i], sy[i], this.sr(N[i]) + 4, 0, Math.PI * 2); ctx.stroke();
      }
      if (lifted >= 0) {   // hover lifts the node
        const n = N[lifted], r = Math.max(2, this.sr(n)) * 1.35;
        ctx.save(); ctx.shadowColor = n.color; ctx.shadowBlur = 14;
        ctx.fillStyle = n.color; ctx.beginPath(); ctx.arc(sx[lifted], sy[lifted], r, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }

      this._labels(ctx, sx, sy, on, hl, lifted);
    }

    _pulse(ctx, t, sx, sy, on, dim) {
      if (!this.pulse && t > this.nextPulse && !dim && performance.now() - this.lastInteract > 2000 && this.edges.length) {
        for (let tries = 0; tries < 20; tries++) {
          const e = this.edges[(Math.random() * this.edges.length) | 0];
          if (this.visible(e[0]) && this.visible(e[1]) && on(e[0]) && on(e[1])) { this.pulse = { e, t0: t }; break; }
        }
        this.nextPulse = t + PULSE_EVERY_MS;
      }
      if (!this.pulse) return;
      const u = (t - this.pulse.t0) / PULSE_TRAVEL_MS;
      if (u >= 1 || dim) { this.pulse = null; return; }
      const [i, j] = this.pulse.e, fade = Math.sin(u * Math.PI);
      const x = sx[i] + (sx[j] - sx[i]) * u, y = sy[i] + (sy[j] - sy[i]) * u;
      const tail = Math.max(0, u - 0.18), tx = sx[i] + (sx[j] - sx[i]) * tail, ty = sy[i] + (sy[j] - sy[i]) * tail;
      const g = ctx.createLinearGradient(tx, ty, x, y);
      g.addColorStop(0, "rgba(92,200,255,0)"); g.addColorStop(1, `rgba(92,200,255,${0.55 * fade})`);
      ctx.strokeStyle = g; ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.moveTo(tx, ty); ctx.lineTo(x, y); ctx.stroke(); ctx.lineWidth = 1;
      ctx.fillStyle = `rgba(200,240,255,${0.7 * fade})`;
      ctx.beginPath(); ctx.arc(x, y, 1.8, 0, Math.PI * 2); ctx.fill();
    }

    _labels(ctx, sx, sy, on, hl, lifted) {
      const N = this.nodes, k = this.cam.k, placed = new Map(), B = 80;
      const fam = getComputedStyle(document.body).fontFamily;
      const collides = (x0, y0, x1, y1) => {
        for (let gx = Math.floor(x0 / B); gx <= Math.floor(x1 / B); gx++)
          for (let gy = Math.floor(y0 / B); gy <= Math.floor(y1 / B); gy++) {
            const b = placed.get(gx * 10000 + gy); if (!b) continue;
            for (const r of b) if (x0 < r[2] && x1 > r[0] && y0 < r[3] && y1 > r[1]) return true;
          }
        return false;
      };
      const put = (x0, y0, x1, y1) => {
        for (let gx = Math.floor(x0 / B); gx <= Math.floor(x1 / B); gx++)
          for (let gy = Math.floor(y0 / B); gy <= Math.floor(y1 / B); gy++) {
            const key = gx * 10000 + gy; let b = placed.get(key); if (!b) placed.set(key, (b = [])); b.push([x0, y0, x1, y1]);
          }
      };
      // priority: hovered, focus, path, other highlighted, then everyone by degree
      const first = [lifted, this.focus, ...this.pathIdx, ...this.cited].filter((i) => i >= 0);
      const rest = hl ? this.labelOrder.filter((i) => hl.has(i)) : this.labelOrder;
      const seen = new Set(); let count = 0;
      ctx.textBaseline = "middle";
      for (const i of [...first, ...rest]) {
        if (seen.has(i) || count >= LABEL_MAX) continue; seen.add(i);
        if (!this.visible(i) || !on(i)) continue;
        const n = N[i], r = this.sr(n) * (i === lifted ? 1.35 : 1);
        const forced = first.includes(i);
        if (!forced && r < LABEL_MIN_SCREEN_R) continue;
        const big = n.degree >= 20 || forced;
        const font = `${big ? 11 : 10}px ${fam}`;
        ctx.font = font;
        const text = n.title.length > 30 ? n.title.slice(0, 29) + "…" : n.title;
        if (n.twFont !== font || n.twText !== text) { n.tw = ctx.measureText(text).width; n.twFont = font; n.twText = text; }
        const x0 = sx[i] + r + 4, y0 = sy[i] - 7, x1 = x0 + n.tw + 2, y1 = sy[i] + 7;
        if (!forced && collides(x0, y0, x1, y1)) continue;
        put(x0, y0, x1, y1); count++;
        ctx.fillStyle = forced ? "#ffffff" : big ? "rgba(220,238,250,0.92)" : "rgba(170,195,215,0.72)";
        ctx.fillText(text, x0, sy[i]);
      }
    }
  }

  window.Graph = Graph;
  window.typeColor = typeColor;
})();
