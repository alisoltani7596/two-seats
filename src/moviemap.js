// The movie map: every title laid out by similarity (tools/build_map.py), with
// the two tastes drawn on top. Rated titles carry their seat's colour, and the
// pair's best joint picks are white — agreement stays achromatic, as everywhere
// else in the app.
//
// Drawn on one canvas rather than 14,000 DOM nodes. A uniform grid index makes
// hover and click lookups constant-time, and frames are only drawn when
// something changes.
(function () {
  "use strict";

  let api = null, data = null, canvas = null, ctx = null, tip = null;
  let W = 0, H = 0, DPR = 1;
  let k = 1, tx = 0, ty = 0;                 // screen = world * k + t
  let fit = 1;                               // world units → CSS px at k = 1
  let raf = 0, hoverI = -1, focusI = -1, focusAt = 0, picks = new Set();
  let layers = { rated: true, picks: true };
  let index = null, CELL = 64;

  // ---------------------------------------------------------------- data
  function decode(m) {
    const n = m.r.length, xy = new Float32Array(m.xy);
    index = new Map();
    for (let i = 0; i < n; i++) {
      const key = ((xy[2 * i] / CELL) | 0) * 1000 + ((xy[2 * i + 1] / CELL) | 0);
      let cell = index.get(key);
      if (!cell) index.set(key, cell = []);
      cell.push(i);
    }
    return { n, xy, r: m.r, regions: m.regions, nb: m.nb, k: m.k, grid: m.grid };
  }
  let loading = null;
  function load() {
    if (data) return Promise.resolve(data);
    if (!loading) {
      const url = (window.TS_ASSETS && window.TS_ASSETS.map) || "data/map.json";
      loading = fetch(url).then(r => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
        .then(m => (data = decode(m))).catch(e => { loading = null; throw e; });
    }
    return loading;
  }
  // The k nearest titles to row i, for "More like this".
  function neighbours(i) {
    if (!data) return null;
    const out = [];
    for (let j = 0; j < data.k; j++) out.push(data.nb[i * data.k + j]);
    return out;
  }

  // ---------------------------------------------------------------- geometry
  const sx = i => data.xy[2 * i] * fit * k + tx;
  const sy = i => data.xy[2 * i + 1] * fit * k + ty;
  function resize() {
    const box = canvas.parentElement.getBoundingClientRect();
    DPR = Math.min(window.devicePixelRatio || 1, 2);
    W = box.width; H = Math.max(360, Math.min(window.innerHeight * 0.72, box.width * 0.75));
    canvas.style.height = H + "px";
    canvas.width = Math.round(W * DPR); canvas.height = Math.round(H * DPR);
    const was = fit;
    fit = Math.min(W, H) / data.grid * 0.94;
    if (!was) home(); else { tx = tx / was * fit; ty = ty / was * fit; }
    draw();
  }
  function home() {
    k = 1;
    tx = (W - data.grid * fit) / 2; ty = (H - data.grid * fit) / 2;
  }
  function zoomAt(f, cx, cy) {
    const nk = Math.max(0.8, Math.min(40, k * f));
    tx = cx - (cx - tx) * (nk / k); ty = cy - (cy - ty) * (nk / k); k = nk;
    draw();
  }
  function flyTo(i, targetK) {
    const k1 = targetK || Math.max(k, 7), x = data.xy[2 * i] * fit, y = data.xy[2 * i + 1] * fit;
    const k0 = k, tx0 = tx, ty0 = ty, tx1 = W / 2 - x * k1, ty1 = H / 2 - y * k1, t0 = performance.now();
    const step = now => {
      const p = Math.min(1, (now - t0) / 650), e = 1 - Math.pow(1 - p, 3);
      k = k0 + (k1 - k0) * e; tx = tx0 + (tx1 - tx0) * e; ty = ty0 + (ty1 - ty0) * e;
      draw(true);
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  function nearest(px, py, maxPx) {
    const wx = (px - tx) / (fit * k), wy = (py - ty) / (fit * k), rw = maxPx / (fit * k);
    let best = -1, bd = maxPx * maxPx;
    for (let cx = Math.floor((wx - rw) / CELL); cx <= Math.floor((wx + rw) / CELL); cx++) {
      for (let cy = Math.floor((wy - rw) / CELL); cy <= Math.floor((wy + rw) / CELL); cy++) {
        const cell = index.get(cx * 1000 + cy);
        if (!cell) continue;
        for (const i of cell) {
          if (!api.visible(i)) continue;
          const dx = sx(i) - px, dy = sy(i) - py, d = dx * dx + dy * dy;
          if (d < bd) { bd = d; best = i; }
        }
      }
    }
    return best;
  }

  // ---------------------------------------------------------------- drawing
  function colour(hue, a) {
    return api.isDark() ? `hsla(${hue} 62% 62% / ${a})` : `hsla(${hue} 58% 44% / ${a})`;
  }
  function draw(now) {
    if (now === true) return paint();
    if (raf) return;
    raf = requestAnimationFrame(() => { raf = 0; paint(); });
  }
  function paint() {
    if (!ctx || !data) return;
    const dark = api.isDark();
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const titles = api.titles, seats = api.seats(), ink = dark ? "#edf2f4" : "#0d161b";
    const css = getComputedStyle(document.documentElement);
    const seatColour = { a: css.getPropertyValue("--a").trim(), b: css.getPropertyValue("--b").trim() };
    const base = Math.min(5.5, 1.3 + Math.log2(k + 1) * 0.9);
    // plain dots first, then everything with an overlay on top
    const marked = [];
    for (let i = 0; i < data.n; i++) {
      const x = sx(i), y = sy(i);
      if (x < -10 || y < -10 || x > W + 10 || y > H + 10) continue;
      const vis = api.visible(i);
      const t = titles[i];
      const r = base * (0.75 + 0.55 * api.reach(t)) * (vis ? 1 : 0.6);
      const hue = data.regions[data.r[i]].hue;
      ctx.fillStyle = colour(hue, vis ? (k > 3 ? 0.85 : 0.7) : 0.12);
      ctx.beginPath(); ctx.arc(x, y, r, 0, 6.2832); ctx.fill();
      if (!vis) continue;
      const e = api.entry(t.id), who = seats.filter(s => e.w[s]);
      if ((layers.rated && who.length) || (layers.picks && picks.has(i))) marked.push([i, x, y, r, who]);
    }
    for (const [i, x, y, r, who] of marked) {
      if (layers.picks && picks.has(i)) {
        ctx.fillStyle = ink; ctx.beginPath(); ctx.arc(x, y, r + 2.2, 0, 6.2832); ctx.fill();
        ctx.strokeStyle = dark ? "rgba(237,242,244,.35)" : "rgba(13,22,27,.25)"; ctx.lineWidth = 4;
        ctx.beginPath(); ctx.arc(x, y, r + 5, 0, 6.2832); ctx.stroke();
      }
      if (layers.rated && who.length) {
        ctx.lineWidth = 2.2;
        who.forEach((s, n) => {
          ctx.strokeStyle = seatColour[s];
          ctx.beginPath(); ctx.arc(x, y, r + 2.5 + n * 3, 0, 6.2832); ctx.stroke();
        });
      }
    }
    // labels: region names when zoomed out, title names when zoomed in
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const halo = dark ? "rgba(11,15,19,.85)" : "rgba(242,244,243,.9)";
    if (k < 3.2) {
      ctx.font = `700 ${k < 1.6 ? 11 : 12.5}px "Bricolage Grotesque", system-ui, sans-serif`;
      const placed = [];
      const regs = data.regions.map((g, j) => [g, j]).sort((a, b) => b[0].n - a[0].n);
      for (const [g] of regs) {
        const x = g.x * fit * k + tx, y = g.y * fit * k + ty;
        if (x < 0 || y < 0 || x > W || y > H) continue;
        const w = ctx.measureText(g.name).width + 10, box = [x - w / 2, y - 9, x + w / 2, y + 9];
        if (placed.some(b => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
        placed.push(box);
        ctx.lineWidth = 4; ctx.strokeStyle = halo; ctx.strokeText(g.name, x, y);
        ctx.fillStyle = colour(g.hue, 1); ctx.fillText(g.name, x, y);
        if (placed.length > (k < 1.6 ? 14 : 26)) break;
      }
    } else {
      ctx.font = `500 11.5px Geist, system-ui, sans-serif`;
      const cand = [];
      for (let i = 0; i < data.n; i++) {
        if (!api.visible(i)) continue;
        const x = sx(i), y = sy(i);
        if (x < 0 || y < 0 || x > W || y > H) continue;
        cand.push([api.reach(titles[i]) + (picks.has(i) ? 2 : 0) + (i === focusI ? 9 : 0), i, x, y]);
      }
      cand.sort((a, b) => b[0] - a[0]);
      const placed = [];
      for (const [, i, x, y] of cand) {
        const label = titles[i].title.length > 28 ? titles[i].title.slice(0, 26) + "…" : titles[i].title;
        const w = ctx.measureText(label).width + 6, box = [x - w / 2, y - 18, x + w / 2, y - 6];
        if (placed.some(b => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
        placed.push(box);
        ctx.lineWidth = 3.5; ctx.strokeStyle = halo; ctx.strokeText(label, x, y - 12);
        ctx.fillStyle = ink; ctx.fillText(label, x, y - 12);
        if (placed.length > 140) break;
      }
    }
    // the searched-for title pulses for a few seconds
    if (focusI >= 0) {
      const age = (performance.now() - focusAt) / 1000;
      if (age < 4) {
        const x = sx(focusI), y = sy(focusI), p = (age % 1);
        ctx.strokeStyle = ink; ctx.lineWidth = 2;
        ctx.globalAlpha = 1 - p; ctx.beginPath(); ctx.arc(x, y, 8 + p * 22, 0, 6.2832); ctx.stroke(); ctx.globalAlpha = 1;
        draw();
      }
    }
  }

  // ---------------------------------------------------------------- tooltip
  function showTip(i, x, y) {
    if (i < 0) { tip.hidden = true; canvas.style.cursor = "grab"; return; }
    const t = api.titles[i], g = data.regions[data.r[i]];
    tip.innerHTML = `<b>${api.esc(t.title)}</b><span>${t.t === "movie" ? "Film" : "Series"} · ${api.year(t)}${t.rt != null ? ` · RT ${t.rt}%` : ""}</span><em style="color:${colour(g.hue, 1)}">${api.esc(g.name)}</em>`;
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    tip.style.left = Math.min(W - r.width - 8, Math.max(8, x + 14)) + "px";
    tip.style.top = Math.max(8, y - r.height - 10) + "px";
    canvas.style.cursor = "pointer";
  }

  // ---------------------------------------------------------------- input
  function wire() {
    const pts = new Map();
    let moved = 0, pinch = null;
    canvas.addEventListener("pointerdown", ev => {
      canvas.setPointerCapture(ev.pointerId);
      pts.set(ev.pointerId, [ev.offsetX, ev.offsetY]); moved = 0;
      if (pts.size === 2) {
        const [a, b] = [...pts.values()];
        pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), k };
      }
      canvas.style.cursor = "grabbing";
    });
    canvas.addEventListener("pointermove", ev => {
      const prev = pts.get(ev.pointerId);
      if (!prev) { const i = nearest(ev.offsetX, ev.offsetY, 10); if (i !== hoverI) { hoverI = i; } showTip(i, ev.offsetX, ev.offsetY); return; }
      const cur = [ev.offsetX, ev.offsetY];
      pts.set(ev.pointerId, cur);
      if (pts.size === 2 && pinch) {
        const [a, b] = [...pts.values()];
        const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        zoomAt(pinch.k * d / pinch.d / k, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
        moved += 10;
        return;
      }
      tx += cur[0] - prev[0]; ty += cur[1] - prev[1];
      moved += Math.abs(cur[0] - prev[0]) + Math.abs(cur[1] - prev[1]);
      tip.hidden = true;
      draw();
    });
    const end = ev => {
      const wasTap = pts.size === 1 && moved < 6;
      pts.delete(ev.pointerId);
      if (pts.size < 2) pinch = null;
      canvas.style.cursor = "grab";
      if (wasTap && ev.type === "pointerup") {
        const i = nearest(ev.offsetX, ev.offsetY, ev.pointerType === "touch" ? 18 : 10);
        if (i >= 0) api.open(api.titles[i].id);
      }
    };
    canvas.addEventListener("pointerup", end);
    canvas.addEventListener("pointercancel", end);
    canvas.addEventListener("pointerleave", () => { tip.hidden = true; });
    canvas.addEventListener("wheel", ev => { ev.preventDefault(); zoomAt(Math.exp(-ev.deltaY * 0.0018), ev.offsetX, ev.offsetY); }, { passive: false });
    canvas.addEventListener("dblclick", ev => zoomAt(2, ev.offsetX, ev.offsetY));
    window.addEventListener("resize", () => { if (canvas.offsetParent) resize(); });
  }

  // ---------------------------------------------------------------- public
  window.TSMovieMap = {
    load, neighbours,
    // Mount into a container the first time; afterwards just redraw.
    async show(container, providedApi) {
      api = providedApi;
      await load();
      if (!canvas || !container.contains(canvas)) {
        container.innerHTML = `<canvas class="mm-canvas" aria-label="Map of every title, grouped by similarity"></canvas><div class="mm-tip" hidden></div>`;
        canvas = container.querySelector("canvas"); tip = container.querySelector(".mm-tip");
        ctx = canvas.getContext("2d");
        fit = 0;
        wire();
      }
      picks = new Set(api.picks());
      resize();
    },
    redraw() { if (canvas && data) { picks = new Set(api.picks()); draw(); } },
    setLayer(name, on) { layers[name] = on; draw(); },
    layers: () => Object.assign({}, layers),
    regions: () => (data ? data.regions : []),
    regionOf: i => (data ? data.regions[data.r[i]] : null),
    focus(i) { focusI = i; focusAt = performance.now(); flyTo(i); },
    flyRegion(j) { const g = data.regions[j]; const kk = 3.5; const x = g.x * fit, y = g.y * fit; tx = W / 2 - x * kk; ty = H / 2 - y * kk; k = kk; draw(); },
    zoom(f) { zoomAt(f, W / 2, H / 2); },
    home() { home(); draw(); }
  };
})();
