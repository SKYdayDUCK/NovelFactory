(() => {
  "use strict";

  const mounts = new WeakMap();
  const svgNS = "http://www.w3.org/2000/svg";
  let graphCount = 0;
  const lanes = {
    FACT: ["已接受事实", "mint"],
    STATE_ASSERTION: ["有效状态", "blue"],
    PLAN: ["计划目标", "amber"],
    OBSERVATION: ["观察", "violet"],
    INTENT: ["意图", "violet"],
  };
  const predicateNames = {
    legal_owner: "法定所有者", possessed_by: "持有者", custody: "保管者",
    located_in: "位于", contains: "包含", member_of: "成员归属",
    controlled_by: "受控于", blocked_by: "受阻于",
  };
  const entityNames = {
    CHARACTER: "人物", ITEM: "物品", REGION: "地点", ORGANIZATION: "组织",
    RESOURCE: "资源", ACCOUNT: "账户", CONTAINER: "容器", BATCH: "批次",
    KNOWLEDGE: "知识", KNOWLEDGE_CARRIER: "知识载体", PROCESS: "过程",
  };

  function html(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function svg(tag, attributes) {
    const element = document.createElementNS(svgNS, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    return element;
  }

  function button(text, activate, className) {
    const element = html("button", className, text);
    element.type = "button";
    element.addEventListener("click", activate);
    return element;
  }

  function named(labels, name) {
    return Object.hasOwn(labels, name) ? labels[name] : name;
  }

  function directory(subjects, subject) {
    const entries = new Map(subjects.map((entry) => [entry.entity_id, entry]));
    if (subject?.entity_id) entries.set(subject.entity_id, subject);
    return {
      label: (id) => entries.get(id)?.name || (id ? `实体 ${id.slice(0, 8)}` : "实体未标注"),
      kind: (id) => entries.get(id)?.entity_kind || "",
    };
  }

  const isPoint = (value) => Number.isSafeInteger(value?.tick) && Number.isSafeInteger(value?.phase);
  const timeLabel = (point) => `${point.tick}:${point.phase}`;
  const validityLabel = (time) => time.end
    ? `[${timeLabel(time.start)}, ${timeLabel(time.end)})`
    : `从 ${timeLabel(time.start)} 起 · 无结束点`;
  const compareTime = (a, b) => a.tick - b.tick || a.phase - b.phase;
  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

  function entryTime(entry) {
    const occurrence = entry.source_story_time ?? entry.target_time;
    const validity = entry.valid_time;
    if (occurrence?.kind === "EXACT" && isPoint(occurrence.at)) {
      return { start: occurrence.at, form: "point", label: timeLabel(occurrence.at) };
    }
    if (occurrence?.kind === "BOUNDED" && isPoint(occurrence.earliest) && isPoint(occurrence.latest)) {
      return { start: occurrence.earliest, end: occurrence.latest, form: "bounded",
        label: `可能发生于 ${timeLabel(occurrence.earliest)} 至 ${timeLabel(occurrence.latest)}` };
    }
    if (isPoint(validity?.start) && (validity.end === null || isPoint(validity.end))) {
      return { start: validity.start, end: validity.end, form: validity.end ? "span" : "open",
        label: validityLabel(validity) };
    }
    return { form: "unknown", label: "时间未确定" };
  }

  function summary(entry) {
    return entry.safe_summary || entry.entry_id || "未提供摘要";
  }

  function evidence(refs = []) {
    if (!refs.length) return html("p", "nv-muted", "本条记录未返回证据引用。");
    const section = html("details", "nv-evidence");
    const list = html("ul", "nv-evidence-list");
    for (const ref of refs) {
      const row = html("li");
      const event = ref.event_ref;
      const artifact = ref.artifact_ref;
      if (event) {
        row.append(html("strong", "", "事件引用"), html("div", "nv-ref", event.occurrence_id),
          html("div", "nv-ref", `事件版本 ${event.event_version_id}`));
        if (ref.world_ref?.world_revision_id) row.append(html("div", "nv-ref", `世界版本 ${ref.world_ref.world_revision_id}`));
      } else if (artifact) {
        row.append(html("strong", "", ref.kind === "RULE" ? "规则文件" : "文件引用"),
          html("div", "nv-ref", artifact.artifact_id), html("div", "nv-ref", `文件版本 ${artifact.artifact_revision_id}`),
          html("div", "nv-ref", `SHA-256 ${artifact.sha256}`));
        if (ref.span) row.append(html("div", "nv-ref", `文本区间 [${ref.span.start}, ${ref.span.end}) · Unicode 码位`));
        if (ref.span?.quote_sha256) row.append(html("div", "nv-ref", `文本 SHA-256 ${ref.span.quote_sha256}`));
      } else {
        row.append(html("strong", "", ref.kind || "证据"), html("pre", "nv-ref", JSON.stringify(ref, null, 2)));
      }
      list.append(row);
    }
    section.append(html("summary", "", `证据引用 · ${refs.length}`), list);
    return section;
  }

  function appendMeta(detail, pairs) {
    const list = html("dl", "nv-meta");
    for (const [label, value] of pairs) {
      if (value) list.append(html("dt", "", label), html("dd", "", value));
    }
    detail.append(list);
  }

  function pageLabel({ page } = {}) {
    return page ? `第 ${page} 页` : "当前查询";
  }

  function frame(title, status) {
    const wrapper = html("div", "nv-frame");
    const toolbar = html("div", "nv-toolbar");
    const caption = html("div", "nv-caption");
    caption.append(html("h3", "", title), html("p", "nv-muted", status));
    const controls = html("div", "nv-controls");
    toolbar.append(caption, controls);
    wrapper.append(toolbar);
    return { wrapper, controls };
  }

  function empty(wrapper, message) {
    wrapper.append(html("p", "nv-empty", message));
    return wrapper;
  }

  function timelineScale(points) {
    const ordered = points.toSorted(compareTime);
    // Use relative integers before converting to screen coordinates so nearby
    // phases still separate when the story's tick is a large safe integer.
    const phases = 1 + Math.max(...ordered.map((point) => point.phase));
    const units = BigInt(phases);
    const origin = BigInt(ordered[0].tick) * units + BigInt(ordered[0].phase);
    const position = (point) => Number(BigInt(point.tick) * units + BigInt(point.phase) - origin);
    const pointAt = (offset) => {
      const key = origin + BigInt(Math.round(offset));
      const phase = ((key % units) + units) % units;
      return { tick: Number((key - phase) / units), phase: Number(phase) };
    };
    const extent = position(ordered.at(-1));
    const padding = Math.max(0.5, extent * 0.06);
    const full = extent + padding * 2;
    let start = -padding;
    let width = full;
    return {
      get start() { return start; },
      get width() { return width; },
      get end() { return start + width; },
      get full() { return full; },
      get phases() { return phases; },
      pointAt,
      position,
      fraction: (offset) => (offset - start) / width,
      move: (offset) => { start = clamp(offset, -padding, extent + padding - width); },
      zoom: (factor, anchor) => {
        const fixed = start + width * anchor;
        width = clamp(width * factor, Math.min(full, 0.8), full);
        start = clamp(fixed - width * anchor, -padding, extent + padding - width);
      },
      reset: () => { start = -padding; width = full; },
    };
  }

  function paintRuler(ruler, scale) {
    const labels = document.createDocumentFragment();
    const count = clamp(Math.floor(ruler.clientWidth / 72), 3, 8);
    const ticksOnly = scale.width >= scale.phases * count;
    const stride = ticksOnly ? scale.phases : 1;
    const rawStep = Math.max(1, scale.width / count / stride);
    const magnitude = 10 ** Math.floor(Math.log10(rawStep));
    const step = magnitude * [1, 2, 5, 10].find((unit) => unit * magnitude >= rawStep) * stride;
    const atStart = scale.pointAt(scale.start);
    const boundary = ticksOnly ? Math.ceil(atStart.tick / (step / stride)) * (step / stride) : 0;
    const first = ticksOnly ? scale.position({ tick: boundary, phase: 0 }) : Math.ceil(scale.start / step) * step;
    for (let i = 0; i <= count + 1; i++) {
      const offset = first + i * step;
      const fraction = scale.fraction(offset);
      if (fraction < 0 || fraction > 1) continue;
      const point = scale.pointAt(offset);
      if (!isPoint(point)) continue;
      const tick = html("span", "nv-tick", timeLabel(point));
      tick.style.left = `${fraction * 100}%`;
      if (fraction < 0.12) tick.classList.add("nv-tick-start");
      if (fraction > 0.88) tick.classList.add("nv-tick-end");
      labels.append(tick);
    }
    if (!labels.childNodes.length) {
      const point = scale.pointAt(scale.start + scale.width / 2);
      const tick = html("span", "nv-tick", isPoint(point) ? timeLabel(point) : "—");
      tick.style.left = "50%";
      labels.append(tick);
    }
    ruler.replaceChildren(labels);
  }

  function drawTimeline(payload, context, names, stop) {
    const rows = (payload.entries ?? []).map((entry) => ({ entry, time: entryTime(entry) }));
    const groups = new Map();
    for (const row of rows) {
      const key = row.entry.entry_kind;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(row);
    }
    const { wrapper, controls } = frame("故事时间线", `${pageLabel(context.pageInfo)} · ${rows.length} 条记录`);
    if (!rows.length) return empty(wrapper, "本页未返回时间线记录。");

    const points = rows.flatMap(({ time }) => [time.start, time.end]).filter(isPoint);
    const range = isPoint(context.range?.start) && isPoint(context.range?.end) ? context.range : null;
    if (range) points.push(range.start, range.end);
    const scale = points.length ? timelineScale(points) : null;
    const board = html("div", "nv-timeline");
    const axis = html("div", "nv-time-axis");
    const axisTitle = html("span", "nv-axis-title", "刻度:阶段");
    const ruler = html("div", "nv-ruler");
    if (!scale) ruler.append(html("span", "nv-muted", "暂无可定位的时间点"));
    axis.append(axisTitle, ruler);
    board.append(axis);
    const detail = html("div", "nv-detail");
    const marks = [];
    const swatches = [];
    let active;

    function select(row) {
      if (active === row) return;
      if (active) {
        active.label.setAttribute("aria-pressed", "false");
        active.container.classList.remove("nv-selected");
      }
      active = row;
      row.label.setAttribute("aria-pressed", "true");
      row.container.classList.add("nv-selected");
      const { entry, time } = row;
      const subjects = (entry.subject_ids ?? []).map((id) => names.label(id)).join("、");
      detail.replaceChildren(html("h4", "", Object.hasOwn(lanes, entry.entry_kind) ? lanes[entry.entry_kind][0] : "时间线记录"),
        html("p", "nv-summary", summary(entry)));
      appendMeta(detail, [["故事时间", time.label], ["涉及实体", subjects], ["记录 ID", entry.entry_id]]);
      const constraints = (entry.source_story_time ?? entry.target_time)?.constraint_refs ?? [];
      detail.append(evidence([...(entry.evidence_refs ?? []),
        ...constraints.map((artifact_ref) => ({ kind: "ARTIFACT", artifact_ref }))]));
    }

    const orderedKinds = [...new Set([...Object.keys(lanes), ...groups.keys()])].filter((kind) => groups.has(kind));
    for (const kind of orderedKinds) {
      const [title, color] = Object.hasOwn(lanes, kind) ? lanes[kind] : [kind || "其他记录", "blue"];
      const lane = html("div", `nv-lane nv-${color}`);
      lane.append(html("h4", "nv-lane-title", title));
      const laneRows = groups.get(kind).sort((a, b) => {
        if (a.time.start && b.time.start) return compareTime(a.time.start, b.time.start);
        return Number(!a.time.start) - Number(!b.time.start);
      });
      for (const row of laneRows) {
        const { entry, time } = row;
        row.container = html("div", "nv-time-row");
        row.label = button(summary(entry), () => select(row), "nv-entry-label");
        row.label.setAttribute("aria-label", `${summary(entry)} · ${time.label}`);
        row.label.setAttribute("aria-pressed", "false");
        row.label.title = `${summary(entry)} · ${time.label}`;
        const track = html("div", "nv-track");
        if (range) {
          const swatch = html("span", "nv-range");
          swatch.setAttribute("aria-hidden", "true");
          swatches.push(swatch);
          track.append(swatch);
        }
        if (scale && time.start) {
          const mark = button("", () => { select(row); row.label.focus({ preventScroll: true }); }, `nv-mark nv-${time.form}`);
          mark.tabIndex = -1;
          mark.setAttribute("aria-label", `${summary(entry)} · ${time.label}`);
          mark.title = time.label;
          track.append(mark);
          marks.push({ mark, start: scale.position(time.start), end: time.end ? scale.position(time.end) : null, form: time.form });
        } else {
          track.append(html("span", "nv-unknown", time.label));
        }
        row.container.append(row.label, track);
        lane.append(row.container);
      }
      board.append(lane);
    }

    if (scale) {
      const zoom = (factor, anchor = 0.5) => { scale.zoom(factor, anchor); paint(); };
      const pan = (amount) => { scale.move(scale.start + amount * scale.width); paint(); };
      const back = button("←", () => pan(-0.25));
      back.setAttribute("aria-label", "向前平移时间线");
      const forward = button("→", () => pan(0.25));
      forward.setAttribute("aria-label", "向后平移时间线");
      const out = button("−", () => zoom(1.6));
      out.setAttribute("aria-label", "缩小时间线");
      const inside = button("+", () => zoom(0.625));
      inside.setAttribute("aria-label", "放大时间线");
      const reset = button("适应范围", () => { scale.reset(); paint(); });
      controls.append(back, forward, out, inside, reset);
      const help = html("p", "nv-hint", "拖动时间轨平移，滚动标尺缩放。点为确定时点，虚线为可能范围。");
      if (swatches.length) help.append(` 高亮为查询区间 ${validityLabel(range)}。`);
      wrapper.append(help);
      ruler.tabIndex = 0;
      ruler.setAttribute("aria-label", "时间标尺，方向键平移，加号或减号缩放");

      function paint() {
        paintRuler(ruler, scale);
        const boundary = (offset) => clamp(scale.fraction(offset), 0, 1) * 100;
        if (swatches.length) {
          const left = boundary(scale.position(range.start));
          const right = boundary(scale.position(range.end));
          for (const swatch of swatches) {
            swatch.style.left = `${left}%`;
            swatch.style.right = `${100 - right}%`;
            swatch.hidden = !(right > left);
          }
        }
        for (const { mark, start, end, form } of marks) {
          const right = form === "open" ? scale.end : end ?? start;
          mark.hidden = start > scale.end || right < scale.start;
          mark.style.left = `${boundary(start)}%`;
          mark.style.width = `${boundary(right) - boundary(start)}%`;
        }
        out.disabled = scale.width >= scale.full;
        inside.disabled = scale.width <= Math.min(scale.full, 0.8);
        back.disabled = out.disabled;
        forward.disabled = out.disabled;
        board.classList.toggle("nv-pannable", !out.disabled);
      }

      const listen = (target, type, handler, options = {}) =>
        target.addEventListener(type, handler, { ...options, signal: stop.signal });
      listen(board, "wheel", (event) => {
        if (event.ctrlKey || event.metaKey) return;
        const area = ruler.getBoundingClientRect();
        if (!area.width) return;
        const anchor = clamp((event.clientX - area.left) / area.width, 0, 1);
        const pixels = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? area.width : 1;
        if (event.target.closest(".nv-ruler") || event.shiftKey) {
          event.preventDefault();
          zoom(Math.exp(clamp((event.deltaY || event.deltaX) * pixels * 0.002, -0.8, 0.8)), anchor);
        } else if (Math.abs(event.deltaX) > Math.abs(event.deltaY) && scale.width < scale.full) {
          event.preventDefault();
          pan(event.deltaX * pixels / area.width);
        }
      }, { passive: false });
      listen(ruler, "keydown", (event) => {
        if (event.key === "ArrowLeft") pan(-0.12);
        else if (event.key === "ArrowRight") pan(0.12);
        else if (event.key === "+" || event.key === "=") zoom(0.625);
        else if (event.key === "-") zoom(1.6);
        else if (event.key === "Home") { scale.reset(); paint(); }
        else return;
        event.preventDefault();
      });

      let drag;
      listen(board, "pointerdown", (event) => {
        if (event.button !== 0 || !event.isPrimary || scale.width >= scale.full ||
            event.target.closest("button") || !event.target.closest(".nv-track,.nv-ruler")) return;
        if (!ruler.clientWidth) return;
        drag = { id: event.pointerId, x: event.clientX, start: scale.start };
        board.setPointerCapture(event.pointerId);
        board.classList.add("nv-dragging");
      });
      listen(board, "pointermove", (event) => {
        if (event.pointerId !== drag?.id) return;
        scale.move(drag.start - (event.clientX - drag.x) / ruler.clientWidth * scale.width);
        paint();
      });
      listen(board, "lostpointercapture", (event) => {
        if (event.pointerId !== drag?.id) return;
        drag = null;
        board.classList.remove("nv-dragging");
      });

      const resize = new ResizeObserver(paint);
      resize.observe(ruler);
      stop.signal.addEventListener("abort", () => resize.disconnect(), { once: true });
      paint();
    }

    wrapper.append(board, detail);
    select(rows[0]);
    return wrapper;
  }

  function graphLayout(links, subject, names) {
    const neighbors = new Map();
    if (subject) neighbors.set(subject, new Set());
    for (const { subject_id: from, object_value: { entity_id: to } } of links) {
      if (!neighbors.has(from)) neighbors.set(from, new Set());
      if (!neighbors.has(to)) neighbors.set(to, new Set());
      neighbors.get(from).add(to);
      neighbors.get(to).add(from);
    }
    const ordered = (ids) => [...ids].sort((a, b) => names.label(a).localeCompare(names.label(b), "zh-CN") || a.localeCompare(b));
    const root = subject || ordered(neighbors.keys())[0];
    const queue = [root];
    const visited = new Set(queue);
    for (const id of queue) {
      for (const neighbor of ordered(neighbors.get(id))) {
        if (!visited.has(neighbor)) { queue.push(neighbor); visited.add(neighbor); }
      }
    }
    queue.push(...ordered(neighbors.keys()).filter((id) => !visited.has(id)));
    const rings = [];
    for (let offset = 1, ring = 1; offset < queue.length; ring++) {
      rings.push(queue.slice(offset, offset + 8 * ring));
      offset += 8 * ring;
    }
    const width = Math.max(420, rings.length * 240 + 240);
    const height = Math.max(260, rings.length * 148 + 126);
    const positions = new Map([[root, [width / 2, height / 2]]]);
    rings.forEach((ids, index) => ids.forEach((id, slot) => {
      const offset = ids.length <= 2 ? 0 : -Math.PI / 2;
      const angle = slot / ids.length * Math.PI * 2 + offset + (index % 2) * 0.25;
      positions.set(id, [width / 2 + Math.cos(angle) * (index + 1) * 120,
        height / 2 + Math.sin(angle) * (index + 1) * 74]);
    }));
    return { positions, root, width, height };
  }

  function relationPath([x, y], [u, v], index, count) {
    if (x === u && y === v) {
      const reach = 20 + 6 * index;
      return `M${x - 6} ${y - 6} C${x - reach} ${y - reach - 18} ${x + reach} ${y - reach - 18} ${x + 6} ${y - 6}`;
    }
    const length = Math.hypot(u - x, v - y);
    const dx = (u - x) / length;
    const dy = (v - y) / length;
    const curve = 13 * (index - (count - 1) / 2);
    const endGap = dy < -0.35 ? 27 : 11;
    return `M${x + dx * 8} ${y + dy * 8} Q${(x + u) / 2 - dy * curve} ${(y + v) / 2 + dx * curve} ${u - dx * endGap} ${v - dy * endGap}`;
  }

  function filter(title, all, options, change) {
    const label = html("label", "nv-filter");
    label.append(html("span", "", title));
    const select = html("select");
    select.append(new Option(all, ""), ...options.map(([value, name]) => new Option(name, value)));
    select.addEventListener("change", change);
    label.append(select);
    return { label, select };
  }

  function drawGraph(payload, context, names, stop) {
    const links = (payload.relations ?? []).filter((rel) => rel.subject_id &&
      rel.object_value?.kind === "ENTITY" && rel.object_value.entity_id);
    const { wrapper, controls } = frame("实体关系图", `${pageLabel(context.pageInfo)} · ${links.length} 条关系`);
    if (!links.length) return empty(wrapper, "本页未返回实体关系。");

    const subject = context.subject?.entity_id ?? context.subject;
    const { positions, root, width, height } = graphLayout(links, subject, names);
    const body = html("div", "nv-network");
    const viewport = html("div", "nv-graph-viewport");
    viewport.tabIndex = 0;
    viewport.setAttribute("aria-label", "关系图，可滚动查看节点");
    const stage = html("div", "nv-graph-stage");
    stage.style.minWidth = `${width}px`;
    stage.style.height = `${height}px`;
    const diagram = svg("svg", { viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true", preserveAspectRatio: "none" });
    const markerId = `nv-arrow-${++graphCount}`;
    const defs = svg("defs", {});
    const arrow = svg("marker", { id: markerId, viewBox: "0 0 8 8", markerWidth: 7, markerHeight: 7,
      refX: 7, refY: 4, orient: "auto", markerUnits: "userSpaceOnUse" });
    arrow.append(svg("path", { d: "M0 0 L8 4 L0 8 Z" }));
    defs.append(arrow);
    diagram.append(defs);
    stage.append(diagram);
    viewport.append(stage);
    const detail = html("div", "nv-detail nv-node-detail");
    body.append(viewport, detail);
    wrapper.append(body);

    const linkFields = (rel) => [rel.subject_id, rel.object_value.entity_id];
    const predicate = (rel) => named(predicateNames, rel.predicate) || "关系";
    const description = (rel) => `${names.label(rel.subject_id)} → ${predicate(rel)} → ${names.label(rel.object_value.entity_id)}`;
    const pairs = new Map();
    for (const rel of links) {
      const key = linkFields(rel).sort().join("/");
      if (!pairs.has(key)) pairs.set(key, []);
      pairs.get(key).push(rel);
    }
    const paths = new Map();
    for (const group of pairs.values()) {
      group.sort((a, b) => a.relation_id.localeCompare(b.relation_id));
      group.forEach((rel, index) => {
        const [from, to] = linkFields(rel);
        const indexInDirection = from <= to ? index : group.length - index - 1;
        const path = svg("path", { class: "nv-edge", "marker-end": `url(#${markerId})`,
          d: relationPath(positions.get(from), positions.get(to), indexInDirection, group.length) });
        paths.set(rel, path);
        diagram.append(path);
      });
    }

    let active = root;
    const nodes = new Map();
    for (const [id, [x, y]] of positions) {
      const label = names.label(id);
      const kind = names.kind(id);
      const node = button("", () => { if (active !== id) { active = id; render(); } }, "nv-node");
      node.append(html("span", "nv-node-label", label));
      node.style.left = `${x / width * 100}%`;
      node.style.top = `${y / height * 100}%`;
      node.title = `${label}${kind ? ` · ${named(entityNames, kind)}` : ""} · ${id}`;
      node.setAttribute("aria-label", node.title);
      if (id === root) node.classList.add("nv-graph-root");
      nodes.set(id, node);
      stage.append(node);
    }

    const predicates = [...new Set(links.map(({ predicate }) => predicate))].sort();
    const types = [...new Set([...positions.keys()].map(names.kind))].sort();
    const relationFilter = filter("关系", "所有关系", predicates.map((value) => [value, named(predicateNames, value)]), render);
    const typeFilter = filter("实体类型", "所有实体类型", types.map((value) => [value || "unknown", named(entityNames, value) || "类型未标注"]), render);
    controls.append(relationFilter.label, typeFilter.label);

    function render() {
      const selectedPredicate = relationFilter.select.value;
      const selectedType = typeFilter.select.value;
      const visible = new Set(links.filter((rel) => (!selectedPredicate || rel.predicate === selectedPredicate) &&
        (!selectedType || linkFields(rel).some((id) => (names.kind(id) || "unknown") === selectedType))));
      const endpoints = new Set([root, ...[...visible].flatMap(linkFields)]);
      if (!endpoints.has(active)) active = root;
      const connected = new Set([active]);
      const selected = [];
      for (const [rel, path] of paths) {
        const [from, to] = linkFields(rel);
        const relevant = visible.has(rel) && (from === active || to === active);
        if (relevant) { selected.push(rel); connected.add(from); connected.add(to); }
        path.style.display = visible.has(rel) ? "" : "none";
        path.classList.toggle("nv-active-edge", relevant);
      }
      for (const [id, node] of nodes) {
        node.hidden = !endpoints.has(id);
        node.setAttribute("aria-pressed", String(id === active));
        node.classList.toggle("nv-dim", !connected.has(id));
      }
      const kind = names.kind(active);
      detail.replaceChildren(html("h4", "", names.label(active)),
        html("p", "nv-muted", `${kind ? `${named(entityNames, kind)} · ` : ""}${selected.length} 条相连关系`),
        html("p", "nv-ref", active));
      if (!selected.length) detail.append(html("p", "nv-muted", "当前筛选下没有相连的关系。"));
      for (const rel of selected) {
        const panel = html("details", "nv-relation");
        panel.append(html("summary", "", description(rel)));
        appendMeta(panel, [["有效时间", isPoint(rel.valid_time?.start) ? validityLabel(rel.valid_time) : null],
          ["关系 ID", rel.relation_id]]);
        panel.append(evidence(rel.evidence_refs));
        detail.append(panel);
      }
    }

    render();
    const center = new ResizeObserver(() => {
      if (!viewport.clientWidth) return;
      viewport.scrollLeft = (stage.clientWidth - viewport.clientWidth) / 2;
      viewport.scrollTop = (stage.clientHeight - viewport.clientHeight) / 2;
      center.disconnect();
    });
    center.observe(viewport);
    stop.signal.addEventListener("abort", () => center.disconnect(), { once: true });
    return wrapper;
  }

  function mount(element) {
    if (mounts.has(element)) return mounts.get(element);
    let current;
    const controller = {
      clear() {
        current?.abort();
        current = null;
        element.replaceChildren();
      },
      draw(payload, context = {}) {
        controller.clear();
        if (!payload) return;
        current = new AbortController();
        const names = directory(context.subjects ?? [], context.subject);
        if (payload.kind === "TIMELINE") element.append(drawTimeline(payload, context, names, current));
        if (payload.kind === "NEIGHBORHOOD") element.append(drawGraph(payload, context, names, current));
      },
    };
    mounts.set(element, controller);
    return controller;
  }

  window.NovelWorldVisual = { mount };
})();
