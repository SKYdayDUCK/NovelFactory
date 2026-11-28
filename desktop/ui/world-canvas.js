/* Paint only after data, camera, size, or focus changes. No idle animation loop. */
const atlasNodeColors = ["#71efd0", "#ffcc78", "#8d9cff", "#c691f6", "#63c8ff", "#b9eb7a", "#ff84b2", "#5bddd6", "#ff986e", "#d9c0ff", "#a9d5ff", "#b6c5ce"];

function atlasCanvas(canvas, state, selected, onChange, onDock, expand, scrub, getGraph) {
  const d = AtlasData,
    palette = [
      "#85edcf",
      "#c5a7ff",
      "#83baff",
      "#e5b67f",
      "#a3c5ec",
      "#88cbbb",
    ];
  const g = canvas.getContext("2d");
  let frame = 0,
    w,
    h,
    hits = [],
    hover = null,
    drag = null;
  const pad = 90,
    end = 32;
  const span = () => Math.max(1, w - pad - end);
  const fmt = (t) => d.time(window.NovelHost ? Math.round(t) : Math.max(0, Math.round(t)));
  function line(x1, y1, x2, y2, color, width = 1) {
    g.beginPath();
    g.strokeStyle = color;
    g.lineWidth = width;
    g.moveTo(x1, y1);
    g.lineTo(x2, y2);
    g.stroke();
  }
  const labelFont = (size, bold) => `${bold ? "600 " : ""}${size}px Consolas, 'Microsoft YaHei', sans-serif`;
  function label(str, x, y, color, size = 11, bold = false) {
    g.font = labelFont(size, bold);
    g.fillStyle = color;
    g.fillText(str, x, y);
  }
  function shape(x, y, r, lane) {
    g.beginPath();
    if (lane === 1) {
      g.moveTo(x, y - r);
      g.lineTo(x + r, y);
      g.lineTo(x, y + r);
      g.lineTo(x - r, y);
      g.closePath();
    } else if (lane === 2) {
      g.rect(x - r * 0.75, y - r * 0.75, 1.5 * r, 1.5 * r);
    } else g.arc(x, y, r, 0, Math.PI * 2);
  }
  function dot(x, y, r, col, lane = 0) {
    shape(x, y, r, lane);
    g.fillStyle = col;
    g.fill();
  }
  function outline(x, y, r, col, lane = 0, width = 1) {
    shape(x, y, r, lane);
    g.strokeStyle = col;
    g.lineWidth = width;
    g.stroke();
  }
  function hitAt(x, y) {
    let hit = null, distance = Infinity;
    for (let i = hits.length - 1; i >= 0; i--) {
      const point = hits[i];
      const hitX = point.x0 == null ? point.x : Math.max(point.x0, Math.min(point.x1, x));
      const near = (hitX - x) ** 2 + (point.y - y) ** 2;
      if (near <= (point.radius ?? 17) ** 2 && near < distance) {
        hit = point;
        distance = near;
      }
    }
    return hit;
  }
  function highlight(x, y, color, radius) {
    g.beginPath();
    g.arc(x, y, radius, 0, Math.PI * 2);
    g.strokeStyle = color;
    g.lineWidth = 1;
    g.stroke();
  }
  const anchors = new WeakMap();
  const halos = new Map();
  function halo(x, y, radius, color, focus) {
    const key = color + (focus ? "80" : "50");
    let sprite = halos.get(key);
    if (!sprite) {
      sprite = document.createElement("canvas");
      sprite.width = sprite.height = 64;
      const context = sprite.getContext("2d");
      const gradient = context.createRadialGradient(32, 32, 5, 32, 32, 32);
      gradient.addColorStop(0, key);
      gradient.addColorStop(1, color + "00");
      context.fillStyle = gradient;
      context.fillRect(0, 0, 64, 64);
      halos.set(key, sprite);
    }
    g.drawImage(sprite, x - radius, y - radius, radius * 2, radius * 2);
  }
  function nodeAnchor(node) {
    if (anchors.has(node)) return anchors.get(node);
    const key = node.entityId || String(node.id * 2654435761 >>> 0).padStart(10, "0");
    const fraction = (start) => parseInt(key.slice(start, start + 4), 16) / 65536;
    const angle = (node.cluster ?? node.kind * 1.7) * 2.399963;
    const latitude = 0.54 * Math.sin(node.kind * 3.1 + angle);
    const scatter = 0.42 * Math.sqrt(fraction(4));
    const spin = fraction(0) * Math.PI * 2;
    const depth = node.entityId ? parseInt(key.slice(-4), 16) / 65536 : fraction(6);
    const anchor = [Math.cos(angle) * 0.63 + Math.cos(spin) * scatter,
      latitude + Math.sin(spin) * scatter,
      Math.sin(angle) * 0.57 + (depth - 0.5) * 0.65];
    anchors.set(node, anchor);
    return anchor;
  }
  const ruler = () => Math.min(h * 0.42, Math.min(160, Math.max(62, h * 0.19)));
  function timeline() {
    const dx = span() / state.width,
      x = (t) => pad + (t - state.start) * dx,
      compact = document.body.classList.contains("compact-time"),
      rows = [0.24, 0.50, 0.78].map((part) => ruler() + (h - ruler() - 15) * part);
    const interval = Math.max(1, 68 / dx);
    const order = 10 ** Math.floor(Math.log10(interval));
    const step = [1, 2, 5, 10].find((multiple) => multiple * order >= interval) * order;
    const playhead = state.timePoint ? x(state.timePoint.tick) : -1;
    const showPlayhead = playhead >= pad && playhead <= w - end;
    const timeText = showPlayhead ? d.time(state.timePoint.tick, state.timePoint.phase) : "";
    g.font = labelFont(11, true);
    const timeWidth = g.measureText(timeText).width + 10;
    const timeLeft = playhead + timeWidth + 7 <= w - 6 ? playhead + 7 : playhead - timeWidth - 7;
    for (
      let t = Math.ceil(state.start / step) * step;
      t <= state.start + state.width;
      t += step
    ) {
      const xx = x(t);
      line(xx, ruler() + 9, xx, h - 16, "#27414d", 0.7);
      if (!showPlayhead || (Math.abs(xx - playhead) > 18 && (xx + 19 < timeLeft || xx - 16 > timeLeft + timeWidth))) {
        label(fmt(t), xx - 13, ruler(), "#a2becc", 11);
      }
    }
    label("故事时间", 12, ruler(), "#85a6b5");
    if (showPlayhead) {
      line(playhead, ruler() + 10, playhead, h - 15, "#8df4d385", 1.2);
      dot(playhead, ruler() + 10, 3.3, "#baffec", 1);
      g.fillStyle = "#1b383f";
      g.beginPath();
      g.roundRect(timeLeft, ruler() - 11, timeWidth, 16, 4);
      g.fill();
      label(timeText, timeLeft + 5, ruler(), "#cbfff1", 11, true);
    }
    rows.forEach((y, i) => {
      const wash = g.createLinearGradient(pad, 0, w, 0);
      wash.addColorStop(0, palette[i] + "0a");
      wash.addColorStop(0.7, palette[i] + "04");
      wash.addColorStop(1, palette[i] + "00");
      g.fillStyle = wash;
      g.fillRect(pad, y - 11, w - pad - end, 22);
      label(d.lanes[i], 12, y + 4, palette[i], 12, true);
      line(
        pad - 10,
        y,
        w - end + 15,
        y,
        ["#387268", "#584674", "#405d76"][i],
        1.5,
      );
      line(pad - 10, y + 3, w - end + 15, y + 3, "#1d333d", 0.8);
    });
    const visible = d.timeline({
      from: state.start,
      to: state.start + state.width,
    }).filter((event) => Number.isFinite(event.t));
    const traces = new Map();
    for (const event of visible) {
      if (event.sourceStoryTime?.kind === "BOUNDED") continue;
      for (const actor of event.participants) {
        if (!traces.has(actor)) traces.set(actor, []);
        traces.get(actor).push(event);
      }
    }
    const filtering = state.actor !== null;
    const actors = window.NovelHost ? traces.keys() : [0, 1, 2];
    for (const actor of actors) {
      const seq = traces.get(actor) || [];
      const own = !filtering || state.actor === actor;
      g.beginPath();
      seq.forEach((e, i) => {
        const xx = x(e.t),
          yy = rows[e.lane];
        if (!i) {
          g.moveTo(xx, yy);
          return;
        }
        const prev = seq[i - 1],
          xm = (x(prev.t) + xx) / 2;
        g.bezierCurveTo(xm, rows[prev.lane], xm, yy, xx, yy);
      });
      g.strokeStyle = own ? ["#548c83", "#726291", "#796e58"][actor % 3] : "#263844";
      g.lineWidth = filtering && own ? 2 : 1.3;
      g.stroke();
    }
    // A marker needs room for its shape and count. Group adjacent points in each lane.
    const groups = [], lastByLane = [];
    for (const event of visible) {
      const position = x(event.t);
      const last = lastByLane[event.lane];
      if (event.sourceStoryTime?.kind === "BOUNDED") {
        groups.push({ position, entries: [event], interval: event.sourceStoryTime });
      } else if (last && Math.abs(position - last.position) <= 34) {
        last.entries.push(event);
      } else {
        const group = { position, entries: [event] };
        groups.push(group);
        lastByLane[event.lane] = group;
      }
    }
    const lastLabel = [-999, -999, -999];
    for (const { position, entries: rowsAtTime, interval } of groups) {
      const matching = rowsAtTime.filter((event) => state.actor === null || event.participants.includes(state.actor));
      const e = matching.find((event) => event.id === state.event) ?? matching[0] ?? rowsAtTime[0];
      const from = Math.max(pad, position);
      const to = interval ? Math.min(w - end, x(interval.latest.tick)) : from;
      const xx = interval ? (from + to) / 2 : position,
        yy = rows[e.lane],
        lit = matching.length !== 0,
        focus = e.id === state.event;
      const col = lit ? palette[e.lane] : "#415462";
      if (focus && lit && !interval) {
        line(x(e.t), ruler() + 8, x(e.t), h - 16, "#83edcc65");
        g.beginPath();
        g.arc(xx, yy, 13, 0, Math.PI * 2);
        g.strokeStyle = col;
        g.stroke();
      }
      if (interval) {
        g.lineCap = "round";
        line(from, yy, to, yy, col + "55", focus ? 11 : 8);
        line(from, yy, to, yy, col, hover === e.id ? 2.5 : 1.6);
        g.lineCap = "butt";
        line(from, yy - 5, from, yy + 5, col);
        line(to, yy - 5, to, yy + 5, col);
      } else {
        dot(xx, yy, lit ? 6 : 3, col, e.lane);
        if (lit && filtering) outline(xx, yy, 9.5, col + "b3", e.lane, 1.4);
        if (lit && hover === e.id) outline(xx, yy, 12, col, e.lane);
      }
      if (lit) {
        const group = matching.length > 1 ? matching.map((item) => item.id) : null;
        hits.push({ x: xx, y: yy, x0: interval ? from : null, x1: to, id: e.id, group });
        if (matching.length > 1) {
          const count = String(matching.length);
          g.font = labelFont(10, true);
          const badgeWidth = g.measureText(count).width + 9;
          const badge = xx + 10 + badgeWidth <= w - 8 ? xx + 10 : xx - badgeWidth - 10;
          g.fillStyle = "#1a3542";
          g.beginPath();
          g.roundRect(badge, yy - 8, badgeWidth, 16, 5);
          g.fill();
          label(count, badge + 4, yy + 4, col, 10, true);
          hits.push({ x: badge + badgeWidth / 2, y: yy, radius: Math.max(8, badgeWidth / 2), id: e.id, group });
        }
        if (!group && (xx - lastLabel[e.lane] > 65 || focus)) {
          const tx = Math.min(w - 72, Math.max(pad - 6, xx - 21));
          label(
            e.rawTitle ?? e.title ?? e.name ?? e.label,
            tx,
            yy - 17,
            col,
            12,
            true,
          );
          const actor = (d.rawPeople ?? d.people)[e.actor];
          if (!compact && (actor !== undefined || !window.NovelHost))
            label(actor, tx, yy + 24, "#9bb3c0", 10);
          lastLabel[e.lane] = xx;
        }
      }
    }
  }
  function graph() {
    const data = getGraph();
    const points = new Map();
    const cy = Math.cos(state.yaw), sy = Math.sin(state.yaw);
    const cp = Math.cos(state.pitch), sp = Math.sin(state.pitch);
    const scale = Math.min(w * 0.46, h * 0.63) * state.zoom;
    for (const n of data.nodes) {
      const [x, y, z] = nodeAnchor(n);
      const horizontal = x * cy + z * sy, depth = z * cy - x * sy;
      const vertical = y * cp - depth * sp, rotatedDepth = y * sp + depth * cp;
      const perspective = 3.1 / (3.1 - rotatedDepth);
      points.set(n.id, { x: w * 0.5 + state.gx + horizontal * scale * perspective,
        y: h * 0.51 + state.gy + vertical * scale * perspective, z: rotatedDepth, perspective,
        color: atlasNodeColors[n.kind % atlasNodeColors.length] });
    }
    const focusId = points.has(state.node) ? state.node : null, linked = new Set([focusId]);
    const active = [];
    const faded = focusId !== null;
    for (const e of data.edges) {
      const a = points.get(e.a), b = points.get(e.b);
      const on = e.a === focusId || e.b === focusId;
      if (on) linked.add(e.a === focusId ? e.b : e.a);
      if (Math.max(a.x, b.x) < 0 || Math.min(a.x, b.x) > w || Math.max(a.y, b.y) < 0 || Math.min(a.y, b.y) > h) continue;
      if (on) active.push([a, b, e.a === focusId ? b.color : a.color]);
      else line(a.x, a.y, b.x, b.y, faded ? "#7e8b9228" : e.source !== null ? "#94c8d696" : "#7395b45c", 0.8);
    }
    for (const [a, b, color] of active) {
      line(a.x, a.y, b.x, b.y, color + "26", 5);
      line(a.x, a.y, b.x, b.y, color + "95", 1.4);
    }
    const labels = [];
    const sparse = data.nodes.length <= 16;
    for (const n of [...data.nodes].sort((a, b) => points.get(a.id).z - points.get(b.id).z)) {
      const { x, y, z, perspective, color } = points.get(n.id);
      if (x < 0 || x > w || y < 0 || y > h) continue;
      const root = n.id < 12,
        focus = n.id === focusId,
        hovered = n.id === hover,
        r = (focus ? 7 : root || sparse ? 5 : 3.5) * perspective,
        lit = linked.has(n.id), ghost = data.ghosts?.get(n.id);
      if (lit) halo(x, y, r + (focus ? 14 : 8), color, focus);
      if (ghost) {
        highlight(x, y, "#84949d", r + 1.5);
        dot(x, y, Math.max(1.5, r * 0.46), "#83919b");
      } else dot(x, y, r, faded && !lit ? "#687980" : color);
      if (hovered || focus) highlight(x, y, focus ? color : "#a5bac3", r + 4);
      if (state.expandedNode === n.id && focus) highlight(x, y, color + "99", r + 7);
      const priority = focus ? 4 : hovered ? 3 : lit ? 2 : ghost ? 1 : 0;
      if (state.showNodeNames && (!faded || priority)) labels.push({ n, x, y, z, priority, ghost });
      hits.push({ x, y, id: n.id, radius: Math.max(7, r + 4), ghost });
    }
    if (!labels.length) return;
    const labelLimit = Math.max(5, Math.min(32, Math.floor(w * h / 48000)));
    const used = [];
    const cells = new Map();
    const cell = (value) => Math.floor(value / 32);
    for (const point of hits) {
      const key = cell(point.x) + "/" + cell(point.y);
      const bucket = cells.get(key);
      if (bucket) bucket.push(point);
      else cells.set(key, [point]);
    }
    const coversPoint = (l, t, r, b) => {
      for (let row = cell(t - 3); row <= cell(b + 3); row++)
        for (let col = cell(l - 3); col <= cell(r + 3); col++)
          if (cells.get(col + "/" + row)?.some((p) => p.x > l - 3 && p.x < r + 3 && p.y > t - 3 && p.y < b + 3)) return true;
      return false;
    };
    g.font = labelFont(11, true);
    for (const { n, x, y, ghost } of labels.sort((a, b) => b.priority - a.priority || b.z - a.z).slice(0, labelLimit * 2)) {
      if (used.length >= labelLimit) break;
      const name = n.rawName ?? n.name;
      const width = Math.ceil(g.measureText(name).width) + 6;
      for (const [dx, dy] of [
        [9, -9],
        [9, 17],
        [-width - 7, -9],
        [-width - 7, 17],
      ]) {
        const l = x + dx,
          t = y + dy - 12,
          r = l + width,
          b = t + 15;
        if (
          l < 2 ||
          r > w - 2 ||
          t < 2 ||
          b > h - 2 ||
          used.some((box) => l < box.r && r > box.l && t < box.b && b > box.t) ||
          coversPoint(l, t, r, b)
        )
          continue;
        used.push({ l, t, r, b });
        g.fillStyle = "#0b1822d9";
        g.fillRect(l - 1, t, width, 15);
        label(name, l, t + 12, ghost ? "#a7b3ba" : "#d6e8ea", 11, true);
        break;
      }
    }
  }
  function paint() {
    frame = 0;
    w = canvas.clientWidth;
    h = canvas.clientHeight;
    if (!w || !h) return;
    const dpi = Math.min(devicePixelRatio || 1, 2);
    if (
      canvas.width !== Math.round(w * dpi) ||
      canvas.height !== Math.round(h * dpi)
    ) {
      canvas.width = Math.round(w * dpi);
      canvas.height = Math.round(h * dpi);
    }
    g.setTransform(dpi, 0, 0, dpi, 0, 0);
    g.clearRect(0, 0, w, h);
    hits = [];
    g.fillStyle = "#506c783b";
    for (let x = 17; x < w; x += 22)
      for (let y = 16; y < h; y += 22) {
        g.fillRect(x, y, 1, 1);
      }
    if (state.mode === "time") timeline();
    else graph();
    onChange();
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(paint);
  }
  function bound() {
    const desktop = Boolean(window.NovelHost);
    const first = desktop ? Number.MIN_SAFE_INTEGER : 0;
    const last = desktop ? Number.MAX_SAFE_INTEGER - 2 : 360;
    state.start = Math.max(first, Math.min(last - state.width, state.start));
  }
  function zoomAt(factor, x = w / 2, y = h / 2) {
    if (state.mode === "time") {
      const ratio = Math.max(0, Math.min(1, (x - pad) / span())),
        anchor = state.start + state.width * ratio;
      state.width = Math.max(1, Math.min(state.maxWidth, state.width * factor));
      state.start = anchor - state.width * ratio;
      bound();
    } else {
      const old = state.zoom;
      state.zoom = Math.max(0.6, Math.min(5, old / factor));
      const ratio = state.zoom / old;
      state.gx = x - w * 0.5 - (x - w * 0.5 - state.gx) * ratio;
      state.gy = y - h * 0.51 - (y - h * 0.51 - state.gy) * ratio;
    }
    schedule();
  }
  function local(e) {
    const b = canvas.getBoundingClientRect();
    return [e.clientX - b.left, e.clientY - b.top];
  }
  let lastWheel = -Infinity,
    mode = null;
  function onWheel(e) {
    if (e.ctrlKey) return;
    const bench = e.target.closest?.("#event-bench .bench-inner");
    if (bench) {
      if (state.dock && e.deltaY < 0 && Math.abs(e.deltaY) >= Math.abs(e.deltaX) && bench.scrollTop <= 1) {
        e.preventDefault();
        lastWheel = -Infinity;
        mode = null;
        onDock?.(e.deltaY);
      }
      return;
    }
    if (e.target !== canvas) return;
    const now = performance.now();
    const [x, y] = local(e),
      delta = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? h : 1);
    if (now - lastWheel >= 160) {
      mode =
        state.mode === "graph" || e.shiftKey || Math.abs(y - ruler()) <= 20
          ? "zoom"
          : Math.abs(e.deltaX) > Math.abs(e.deltaY)
            ? "pan"
            : "dock";
    }
    lastWheel = now;
    e.preventDefault();
    if (mode === "dock") {
      onDock?.(delta);
      return;
    }
    if (mode === "pan") {
      state.start += (e.deltaX / span()) * state.width;
      bound();
      schedule();
      return;
    }
    zoomAt(Math.exp(Math.max(-500, Math.min(500, delta)) * 0.002), x, y);
  }
  document.addEventListener("wheel", onWheel, {
    capture: true,
    passive: false,
  });
  const onRuler = (x, y) => x >= pad && x <= w - end && Math.abs(y - ruler()) <= 16;
  // A right-button gesture owns its context menu even when released outside the canvas.
  let menuUntil = 0;
  function blockMenu(e) {
    if (performance.now() > menuUntil) return;
    menuUntil = 0;
    e.preventDefault();
  }
  document.addEventListener("contextmenu", blockMenu, true);
  canvas.onpointerdown = (e) => {
    const [x, y] = local(e);
    menuUntil = 0;
    if (e.button !== 0 && e.button !== 2) return;
    const right = e.button === 2;
    const atRuler = state.mode === "time" && onRuler(x, y);
    if (right && state.mode === "time" && !atRuler) return;
    if (right) menuUntil = Infinity;
    drag = {
      x,
      y,
      start: state.start,
      width: state.width,
      gx: state.gx,
      gy: state.gy,
      yaw: state.yaw,
      pitch: state.pitch,
      action: state.mode === "graph" ? (right ? "rotate" : "pan-graph") : right ? "zoom" : atRuler ? "scrub" : "pan-time",
      moved: false,
      right,
      center: pad + span() / 2,
    };
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.oncontextmenu = (e) => {
    if (state.mode === "graph" || onRuler(...local(e))) e.preventDefault();
  };
  const setCursorPoint = (x) => scrub?.(Math.round(state.start + state.width * Math.max(0, Math.min(1, (x - pad) / span()))));
  let lastClick = null, doubleClickId = null;
  canvas.onpointermove = (e) => {
    const [x, y] = local(e);
    if (!drag) {
      const hit = hitAt(x, y);
      const next = hit?.id ?? null;
      if (hit?.ghost) canvas.title = `关系在 ${d.time(hit.ghost.at.tick, hit.ghost.at.phase)} 生效，单击跳转`;
      else if (hit?.group) canvas.title = `${hit.group.length} 条邻近记录，单击逐条查阅`;
      else canvas.removeAttribute("title");
      if (next !== hover) {
        hover = next;
        canvas.style.cursor = hover === null ? "" : "pointer";
        schedule();
      }
      return;
    }
    const dx = x - drag.x,
      dy = y - drag.y;
    // Right-drag zoom ignores vertical wobble and starts after a small horizontal dead zone.
    if (drag.action === "zoom" ? Math.abs(dx) > 4 : Math.hypot(dx, dy) > 3) drag.moved = true;
    if (!drag.moved) return;
    canvas.style.cursor = drag.action === "zoom" ? "ew-resize" : drag.action === "scrub" ? "crosshair" : "grabbing";
    if (drag.action === "zoom") {
      // Distance from the fixed view centre: farther zooms in, closer zooms out, on either side.
      const outward = Math.abs(x - drag.center) - Math.abs(drag.x - drag.center);
      state.width = Math.max(1, Math.min(state.maxWidth, drag.width * Math.exp(-outward / 185)));
      state.start = drag.start + (drag.width - state.width) / 2;
      bound();
    } else if (drag.action === "rotate") {
      state.yaw = drag.yaw + dx * 0.009;
      state.pitch = drag.pitch + dy * 0.008;
    } else if (drag.action === "scrub") {
      setCursorPoint(x);
    } else if (drag.action === "pan-time") {
      state.start = drag.start - (dx / span()) * state.width;
      bound();
    } else {
      state.gx = drag.gx + dx;
      state.gy = drag.gy + dy;
    }
    schedule();
  };
  canvas.onpointerup = (e) => {
    if (!drag) return;
    const [x, y] = local(e);
    if (drag.right && menuUntil === Infinity) menuUntil = performance.now() + 400;
    if (!drag.moved && !drag.right) {
      if (drag.action === "scrub") setCursorPoint(x);
      else {
        const hit = hitAt(x, y);
        const id = hit?.id ?? null;
        doubleClickId = lastClick === id ? id : null;
        lastClick = id;
        if (hit || state.mode === "graph") selected(id, hit?.group);
      }
    } else if (drag.moved) {
      lastClick = doubleClickId = null;
    }
    drag = null;
    canvas.style.cursor = hitAt(x, y) ? "pointer" : "";
  };
  canvas.ondblclick = (e) => {
    if (state.mode !== "graph" || doubleClickId === null) return;
    const hit = hitAt(...local(e));
    if (hit?.id === doubleClickId) {
      expand?.(doubleClickId);
      e.preventDefault();
    }
    lastClick = doubleClickId = null;
  };
  canvas.onpointercancel = () => {
    if (drag?.right && menuUntil === Infinity) menuUntil = performance.now() + 400;
    drag = null;
  };
  canvas.onpointerleave = () => {
    canvas.removeAttribute("title");
    if (hover === null) return;
    hover = null;
    canvas.style.cursor = "";
    schedule();
  };
  canvas.onkeydown = (e) => {
    if (e.key === "+" || e.key === "=") zoomAt(0.75);
    else if (e.key === "-") zoomAt(1.3);
    else if (
      ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)
    ) {
      if (state.mode === "time") {
        state.start += (e.key === "ArrowLeft" ? -1 : 1) * state.width * 0.12;
        bound();
      } else {
        state.gx +=
          e.key === "ArrowLeft" ? 30 : e.key === "ArrowRight" ? -30 : 0;
        state.gy += e.key === "ArrowUp" ? 30 : e.key === "ArrowDown" ? -30 : 0;
      }
      schedule();
    } else return;
    e.preventDefault();
  };
  const ro = new ResizeObserver(schedule);
  ro.observe(canvas);
  schedule();
  return {
    schedule,
    zoomAt,
    dispose() {
      document.removeEventListener("wheel", onWheel, true);
      document.removeEventListener("contextmenu", blockMenu, true);
      ro.disconnect();
      cancelAnimationFrame(frame);
    },
  };
}
