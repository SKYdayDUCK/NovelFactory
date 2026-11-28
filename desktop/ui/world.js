const World = (() => {
  const d = AtlasData,
    lib = AtlasLibrary,
    live = window.NovelHost,
    html = window.LiveAtlas?.escape ?? ((value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[char])),
    q = (s) => document.querySelector(s);
  const state = {
    mode: "time",
    dock: 0,
    cognitionActor: "",
    actor: null,
    start: 0,
    width: 336,
    maxWidth: live ? 1000000000 : 360,
    node: null,
    expandedNode: null,
    graphPoint: null,
    timePoint: null,
    syncTime: true,
    showNodeNames: true,
    subjectId: null,
    event: live ? null : "K017",
    eventGroup: [],
    types: d.kinds.map((_, i) => i),
    links: d.relations.map((_, i) => i),
    zoom: 1,
    gx: 0,
    gy: 0,
    yaw: -0.22,
    pitch: 0.19,
    query: "",
    readMode: "events",
    readItem: 0,
    series: "",
    genre: "",
    order: "read",
    entry: 0,
    detailKind: "node",
    version: 1,
  };
  let paint,
    fold = true,
    z = 16;
  let scope = null, loadingScope = false, activityError = false, activityTimer, comparison = "";
  let refreshStatus = "", refreshingFrom = null, connection = 0;
  const windows = {
    detail: { title: "来源与细节" },
    history: { title: "世界历史版本" },
    version: { title: "稿件版本对照" },
    ai: { title: "AI 活动", status: "open" },
  };
  const renderedBodies = new WeakMap();
  if (live) windows.catalog = { title: "书库管理" };
  const savedKey = "nf.mist-harbor.layout.4";
  let localKey = live ? null : savedKey;
  function loadPreferences() {
    let data = {};
    try { data = JSON.parse((localKey && localStorage.getItem(localKey)) || "{}"); } catch {}
    fold = data?.fold ?? true;
    state.syncTime = data?.syncTime ?? true;
    state.showNodeNames = data?.showNodeNames ?? true;
    for (const [name, win] of Object.entries(windows)) {
      win.status = data?.windows?.[name]?.status ?? (name === "ai" ? "open" : "close");
      win.compact = data?.windows?.[name]?.compact;
    }
  }
  loadPreferences();
  const save = () => {
    try {
      if (localKey) localStorage.setItem(localKey, JSON.stringify({ fold, windows, syncTime: state.syncTime, showNodeNames: state.showNodeNames }));
    } catch {}
  };
  function bindWorkspace(identity) {
    const next = identity ? savedKey + "." + identity : null;
    if (localKey === next) return;
    localKey = next;
    loadPreferences();
    Object.assign(state, { query: "", readMode: "events", readItem: 0, series: "", genre: "", order: "read" });
  }
  const button = (label, attr, value, pressed) =>
    `<button ${attr}="${value}" ${pressed === undefined ? "" : 'aria-pressed="' + pressed + '"'}>${label}</button>`;
  const edition = () => live ? (d.snapshot.slice(0, 8) || scope?.world_ref.world_revision_id.slice(0, 8) || "未连接") : "042";
  const workTitle = () => html(scope?.work_title || "小说工作台");
  let eventDetail = {}, entityDetail = {}, history = {}, detailTimer;
  let temporalNeighbors = null, temporalTimer;
  const selectionHistory = [];
  const selectedEvent = () => d.evidence(state.event) ?? (eventDetail.entry?.id === state.event ? eventDetail.entry : null);
  const comparePoints = (left, right) => left.tick - right.tick || left.phase - right.phase;
  const currentPoint = (mode) => (mode === "graph" ? state.graphPoint : state.timePoint) ??
    { tick: Math.floor(state.start), phase: 0 };
  function worldRange() {
    const point = currentPoint("graph");
    const bounds = history.storyRange;
    const min = Math.min(bounds?.start.tick ?? 0, point.tick);
    const max = Math.max(bounds?.end.tick ?? 360, point.tick);
    return min === max ? { min: min === Number.MAX_SAFE_INTEGER ? min - 1 : min, max: max === Number.MAX_SAFE_INTEGER ? max : max + 1 } : { min, max };
  }
  function placeTimeInView(tick) {
    if (tick >= state.start && tick <= state.start + state.width) return;
    state.start = Math.min((live ? Number.MAX_SAFE_INTEGER - 2 : 360) - state.width,
      Math.max(live ? Number.MIN_SAFE_INTEGER : 0, tick - state.width * 0.32));
  }
  function updateTimeControls() {
    const point = currentPoint(state.mode);
    const slider = q("#world-time");
    if (slider) {
      const range = worldRange();
      const label = d.time(point.tick, point.phase);
      slider.min = range.min;
      slider.max = range.max;
      slider.value = point.tick;
      slider.setAttribute("aria-valuetext", label);
      const value = q("#world-time-value");
      value.value = value.title = label;
    }
    for (const [selector, number] of [["#atlas-point", point.tick], ["#atlas-phase", point.phase]]) {
      const input = q(selector);
      if (input && input !== document.activeElement) input.value = number;
    }
  }
  function clearLiveGraph() {
    querySig = null;
    clearTimeout(atlasTimer);
    LiveAtlas.invalidate();
    LiveAtlas.clearGraph();
  }
  function setStoryPoint(point, mode, { refresh = true, locate = true } = {}) {
    const previous = currentPoint("graph");
    if (mode === "time" || state.syncTime) {
      state.timePoint = point;
      if (locate) placeTimeInView(point.tick);
    }
    if (mode === "graph" || state.syncTime) {
      state.graphPoint = point;
      if (live && comparePoints(previous, point)) {
        clearLiveGraph();
        scheduleTemporalNeighbors();
        relationDetail = null;
        if (state.detailKind === "relation") state.detailKind = "node";
      }
    }
    updateTimeControls();
    if (refresh && state.mode === "graph") mountWindow("detail");
    paint?.schedule();
  }
  function timeFromKey(key) {
    const [tick, phase = 0] = key.split(":").map(Number);
    if (Number.isSafeInteger(tick) && Number.isInteger(phase) && phase >= 0 && phase <= 2147483647) return { tick, phase };
    return null;
  }

  function mergeActors(old, next) {
    const actors = new Map(old.map((actor) => [actor.actor_id, actor]));
    for (const actor of next) {
      const previous = actors.get(actor.actor_id);
      actors.set(actor.actor_id, previous ? { ...previous, entries: [...previous.entries, ...actor.entries] } : actor);
    }
    return [...actors.values()];
  }
  async function loadEventDetail(entry, append = false) {
    const ref = entry?.plane === "WORLD" ? entry.source?.event_ref : null;
    const args = ref ? { event_ref: ref } : entry?.plane === "BELIEF" ? { entry_id: entry.entryId, actor_id: entry.actorId } : null;
    if (!append) {
      eventDetail = { entry, loading: Boolean(args && live && scope) };
      state.cognitionActor = "";
    }
    const result = eventDetail;
    if (!args || !live || !scope || (append && (result.loading || result.data?.next_cursor == null))) {
      renderEventSurface();
      return;
    }
    const fixed = d.snapshot;
    result.loading = true;
    result.error = "";
    renderEventSurface(!append);
    try {
      let cursor = append ? result.data.next_cursor : null;
      do {
        const page = await LiveAtlas.atlasDetail("event", cursor == null ? args : { ...args, cursor });
        if (eventDetail !== result || d.snapshot !== fixed || !page) return;
        const first = !result.data;
        result.data = first ? page : { ...page, cognitions_by_actor: mergeActors(result.data.cognitions_by_actor, page.cognitions_by_actor) };
        cursor = page.next_cursor;
        if (first && cursor != null) renderEventSurface();
      } while (cursor != null && page === "world" && state.mode === "time");
    } catch (error) {
      result.error = error.message;
    } finally {
      result.loading = false;
      if (eventDetail === result && d.snapshot === fixed) renderEventSurface();
    }
  }
  async function loadEntityDetail(id, append = false) {
    const entity = d.nodes[id];
    if (!entity?.entityId || !live || !scope) return;
    if (!append) entityDetail = { id, loading: true };
    const result = entityDetail;
    if (append && (result.loading || result.data?.next_cursor == null)) return;
    const fixed = d.snapshot;
    result.loading = true;
    result.error = "";
    mountWindow("detail");
    try {
      const cursor = append ? result.data.next_cursor : null;
      const page = await LiveAtlas.atlasDetail("entity", { entity_id: entity.entityId, ...(cursor == null ? {} : { cursor }) });
      if (entityDetail !== result || d.snapshot !== fixed || !page) return;
      result.data = append ? { ...page, entries: [...result.data.entries, ...page.entries],
        subjects: [...new Map([...result.data.subjects, ...page.subjects].map((item) => [item.entity_id, item])).values()] } : page;
    } catch (error) {
      result.error = error.message;
    } finally {
      result.loading = false;
      if (entityDetail === result && d.snapshot === fixed) {
        renderEntitySurface(id);
        paint?.schedule();
      }
    }
  }
  function temporalKey(id) {
    const { tick, phase } = currentPoint("graph");
    return [id, tick, phase, ...[...state.links].sort((a, b) => a - b)].join(":");
  }
  function scheduleTemporalNeighbors() {
    clearTimeout(temporalTimer);
    const id = state.node;
    if (!live || id === null || id !== state.expandedNode || temporalNeighbors?.key === temporalKey(id)) return;
    temporalTimer = setTimeout(() => {
      if (state.node === id && state.expandedNode === id) void readTemporalNeighbors(id);
    }, 125);
  }
  async function readTemporalNeighbors(id, cursor = 0) {
    const node = d.nodes[id];
    if (!node?.entityId || !scope) return;
    const key = temporalKey(id);
    const prior = temporalNeighbors?.key === key ? temporalNeighbors : null;
    const scan = { ...prior, id, key, loading: true, error: "" };
    temporalNeighbors = scan;
    paint?.schedule();
    try {
      const reply = state.links.length
        ? await LiveAtlas.temporalNeighbors(node.entityId, currentPoint("graph"), state.links, cursor)
        : { peers: [], total: 0, next_cursor: null };
      if (!reply || temporalNeighbors !== scan || key !== temporalKey(id)) return;
      Object.assign(scan, { cursor, peers: reply.peers, total: reply.total, next: reply.next_cursor });
    } catch (error) {
      scan.error = error.message;
      scan.failedCursor = cursor;
    } finally {
      scan.loading = false;
      if (temporalNeighbors === scan) {
        renderEntitySurface(id);
        paint?.schedule();
      }
    }
  }
  async function loadVersions(append = false) {
    if (!live || !scope || !d.snapshot || history.loading || (append && history.next == null)) return;
    const result = history;
    result.loading = true;
    result.error = "";
    mountWindow("history");
    try {
      const reply = await LiveAtlas.atlasDetail("versions", append ? { cursor: result.next } : {});
      if (history !== result || !reply) return;
      if (reply.current_world_ref?.work_id !== scope.world_ref.work_id || reply.current_world_ref?.branch_id !== scope.world_ref.branch_id) {
        throw Error("世界版本不属于当前作品分支");
      }
      result.versions = append ? [...result.versions, ...reply.versions] : reply.versions;
      result.storyRange = reply.story_range ?? result.storyRange;
      result.rangeFor = d.snapshot;
      result.next = reply.next_cursor;
      updateTimeControls();
    } catch (error) {
      result.error = error.message;
    } finally {
      result.loading = false;
      if (history === result) mountWindow("history");
    }
  }

  function historyHTML() {
    const rows = history.versions ?? [];
    if (!live) return "<p>雾港档案当前只有演示版本 042。</p>";
    return `<div class="atlas-versions">${AtlasInspector.notice(history)}${rows.map((row) => {
      const id = row.world_ref.world_revision_id;
      return `<button data-world-version="${html(id)}" aria-current="${id === d.snapshot}"><strong>版本 ${row.branch_seq}</strong>
        <small>${html(new Date(row.created_at).toLocaleString())}</small><code>${html(id.slice(0, 8))}</code>
        ${id === d.snapshot ? "<span>当前查看</span>" : ""}</button>`;
    }).join("")}${history.next == null ? "" : '<button data-versions-more>载入更多版本</button>'}</div>`;
  }
  function eventTime(entry) {
    const range = entry.sourceStoryTime;
    const point = (at) => d.time(at?.tick, at?.phase);
    return range?.kind === "BOUNDED" ? `${point(range.earliest)} 至 ${point(range.latest)}` : d.time(entry.t, entry.phase);
  }
  function title(k, name, desc) {
    return `<div class="atlas-intro"><div><div class="atlas-key">${k}</div><h1>${name}</h1><p>${desc}</p></div></div>`;
  }
  function stats() {
    return `<div class="atlas-metrics"><div><b>${d.events.length}</b><span>有据事件</span></div><div><b>${d.nodes.length}</b><span>世界实体</span></div><div><b>${d.edges.length}</b><span>关联记录</span></div></div>`;
  }
  function getEvents() {
    const entries = d.timeline({
      actor: state.actor,
      from: state.start,
      to: state.start + state.width,
    });
    return state.subjectId ? entries.filter((entry) =>
      entry.subjectIds?.includes(state.subjectId) || entry.actorId === state.subjectId) : entries;
  }
  function applyTimelineFilter(actor, subjectId = null) {
    state.actor = actor;
    state.subjectId = subjectId;
    state.eventGroup = [];
    const entry = selectedEvent();
    if ((actor !== null && !entry?.participants.includes(actor)) ||
        (subjectId && !entry?.subjectIds?.includes(subjectId) && entry?.actorId !== subjectId)) {
      state.event = getEvents()[0]?.id ?? null;
      void loadEventDetail(selectedEvent());
    } else {
      renderBench();
    }
    if (live) scheduleLive();
  }
  function workbench() {
    const entry = selectedEvent();
    const group = state.eventGroup.map((id) => d.evidence(id)).filter(Boolean);
    const entity = entry && d.nodes[entry.subject];
    const links = entry ? `<div class="atlas-event-links">${button("纯文本查阅 ↗", "data-wread", entry.id)}
      ${entity ? button("在关系网定位 ↗", "data-bnode", entity.id) : ""}${live ? "" : button("对照版本", "data-ver", entry.chapter)}</div>` : "";
    return AtlasInspector.eventContent(entry, eventDetail, state.cognitionActor, eventTime, group, links);
  }
  function renderBench(resetScroll = false) {
    const body = q("#event-bench .bench-inner");
    if (!body) return;
    paintEventText(body, workbench());
    if (resetScroll) body.scrollTop = 0;
  }
  function paintEventText(body, content) {
    if (content !== renderedBodies.get(body)) {
      const focused = document.activeElement;
      const menu = body.contains(focused) && focused.matches("#atlas-cluster,#cognition-actor") ? focused.id : null;
      body.innerHTML = content;
      renderedBodies.set(body, content);
      if (menu) q("#" + menu)?.focus({ preventScroll: true });
    }
  }
  function renderEventSurface(resetScroll = false) {
    if (page === "reader" && state.readMode === "events") {
      const paper = q(".reader-paper");
      const entry = selectedEvent();
      if (!paper || !entry || paper.dataset.event !== entry.id) return;
      const status = eventDetail.entry?.id === entry.id ? eventDetail : {};
      const links = Number.isFinite(entry.t) ? `<div class="atlas-event-links">${button("在时间线定位", "data-locate", entry.id)}</div>` : "";
      paintEventText(paper, AtlasInspector.eventContent(entry, status, state.cognitionActor, eventTime, [], links));
      if (resetScroll) paper.scrollTop = 0;
    } else renderBench(resetScroll);
  }
  let dockTimer;
  function updateDock(value, immediate = false) {
    state.dock = value ? 1 : 0;
    const docked = state.mode === "time" && state.dock === 1 && page === "world";
    const bench = q("#event-bench");
    if (!immediate && document.body.classList.contains("compact-time") === docked) return;
    document.body.classList.toggle("atlas-no-transition", immediate);
    clearTimeout(dockTimer);
    if (bench && docked) {
      const wasHidden = bench.hidden;
      bench.hidden = false;
      bench.inert = false;
      renderBench();
      if (wasHidden && !immediate) void bench.offsetHeight;
    }
    document.body.classList.toggle("compact-time", docked);
    if (bench && !docked) {
      bench.inert = true;
      if (immediate) bench.hidden = true;
      else dockTimer = setTimeout(() => { if (bench.isConnected) bench.hidden = true; }, 360);
    }
    if (immediate) requestAnimationFrame(() => document.body.classList.remove("atlas-no-transition"));
  }
  function wheelDock(dy) {
    if (state.mode !== "time" || page !== "world" || !dy) return;
    if (dy > 0 && !selectedEvent()) {
      const entry = getEvents()[0];
      if (entry) {
        select(entry.id);
        return;
      }
    }
    updateDock(dy > 0);
  }

  function screen() {
    const isTime = state.mode === "time";
    const point = currentPoint(state.mode);
    const range = worldRange();
    const actor = `<label>角色 <select id="atlas-actor"${live ? ' aria-describedby="atlas-role-help"' : ""}><option value="">全部角色</option>${d.people.map((p, i) => `<option value="${i}" ${state.actor === i ? "selected" : ""}>${p}</option>`).join("")}</select></label>${live ? '<small id="atlas-role-help">选择角色，查看其参与的事件和个人认知。</small>' : ""}`;
    const graphFilters = `<div class="atlas-filters">${d.kinds.map((k, i) => `<button data-type="${i}" aria-pressed="${state.types.includes(i)}"><i style="--node-color:${atlasNodeColors[i]}"></i>${k}</button>`).join("")}</div>
      <div class="atlas-filters">${d.relations.map((k, i) => button(k, "data-rel", i, state.links.includes(i))).join("")}</div>
      <div class="atlas-filter-actions"><button data-show-world-versions>世界历史版本</button></div>
      <label class="atlas-names-setting"><input id="atlas-node-names" type="checkbox"${state.showNodeNames ? " checked" : ""}> 显示近处节点名称</label>`;
    const phase = `<label>阶段 <input id="atlas-phase" aria-label="同一故事时点内的阶段" type="number" min="0" max="2147483647" step="1" value="${point.phase}"></label>`;
    return `<div class="atlas-shell world-stage"><div class="atlas-figure"><canvas tabindex="0" aria-label="${isTime ? "故事时间线，右键拖动标尺缩放，左键拖动标尺定位" : "关系网，右键拖动旋转，双击实体切换展开"}"></canvas></div>
    <section class="glass lens" data-surface="lens" aria-label="世界控制窗">
      <div class="atlas-toolbar"><div class="atlas-drag-handle" data-grip tabindex="0" aria-label="拖动世界控制窗" title="拖动，或用方向键移动"><i aria-hidden="true"></i></div>
      <div class="atlas-view-tabs" role="group" aria-label="世界视图">
        ${button('<span aria-hidden="true">⌁</span>时间线', "data-mode", "time", isTime)}
        ${button('<span aria-hidden="true">✣</span>关系网', "data-mode", "graph", !isTime)}</div>
      <div class="atlas-view-actions" role="group" aria-label="当前视图操作">
        <button id="filter-toggle" aria-controls="graph-filter-body" aria-expanded="false"><span aria-hidden="true">▽</span>筛选</button>
        ${button('<span aria-hidden="true">↺</span>复位', "data-zoom", "reset")}</div></div>
      ${isTime ? "" : `<div class="atlas-world-time"><label for="world-time">世界时点</label>
        <input id="world-time" type="range" min="${range.min}" max="${range.max}" step="1" value="${point.tick}" aria-valuetext="${d.time(point.tick, point.phase)}">
        <output id="world-time-value" for="world-time" title="${d.time(point.tick, point.phase)}">${d.time(point.tick, point.phase)}</output></div>`}
      <div id="graph-filter-body" class="atlas-filter-popover" hidden>${isTime ? actor : graphFilters}
        <div class="atlas-time-location"><label>故事时点 <input id="atlas-point" type="number" step="1" value="${point.tick}"></label>${phase}<button data-atlas-go>定位</button></div></div>
    </section>
    <div class="canvas-corner"><span>${live ? workTitle() : "雾港档案"}　/　${edition()}</span><b>${isTime ? "世界时间线" : "世界关系网"}</b><small>${isTime ? "下滚阅读事件 · 右键拖动标尺缩放" : "右键旋转 · 双击实体切换展开"}</small></div>
    <section id="record-drawer" class="glass" data-surface="records" aria-label="记录抽屉"><header class="desk-grip" data-grip tabindex="0"><span class="grip-sign">⠿</span><strong>记录索引</strong><output id="atlas-count"></output><button id="record-toggle" data-swipe aria-label="展开或收起记录抽屉">⌃</button></header>
    <div id="record-body" hidden><div class="atlas-footer"><label>定位 <select id="atlas-list" aria-label="通过列表查看条目"></select></label> ${button("查看详情", "data-show", "detail")}</div>${live ? `<div class="atlas-footer"><button data-atlas-latest ${refreshingFrom ? "disabled" : ""}>读取最新版本</button><small id="atlas-refresh-status" role="status">${html(refreshStatus)}</small></div><div class="atlas-footer"><label>查找实体 <input id="atlas-subject" type="search" placeholder="按实体名称查找"></label><button data-atlas-subject>搜索</button></div><div id="atlas-subject-list" class="atlas-log"></div><div class="atlas-footer"><small id="atlas-live-status" role="status"></small><button data-atlas-more hidden>加载下一页</button></div>` : ""}<div id="atlas-record-preview" class="atlas-log"></div></div></section>
    <section id="event-bench" class="bench" aria-label="事件详情" hidden><div class="bench-inner" tabindex="0"></div></section></div>`;
  }

  function reader() {
    return `<div class="reader-box"><div class="reader-head">${title("FIELD NOTES　/　" + edition(), "纯文本查阅", live ? "按作品、实体和来源查阅固定世界版本中的记录。" : "按人物、事件或原文查找，每一条记录都保留版本和段落位置。")}<label>查阅内容　<select id="read-mode"><option value="events">${live ? "事件与来源" : "事件与原文"}</option><option value="nodes">实体与关系</option><option value="canon">世界设定</option><option value="books">作品与系列</option></select></label>　<label>查找记录　<input id="atlas-find" type="search" placeholder="${live ? "查找已载入的记录" : "例如：沈砚、停航、K017"}"></label></div><br><div class="reader-grid"><nav class="reader-toc" aria-label="记录目录"></nav><article class="reader-paper"></article></div></div>`;
  }
  function connections(id, graph) {
    return graph.edges.filter((e) => e.a === id || e.b === id);
  }
  let ghostGraphCache;
  function rememberGhosts(base, history, current, ghosts) {
    const present = new Set(base.nodes.map((node) => node.id));
    const view = {
      nodes: [...base.nodes, ...[...ghosts.values()].map(({ node }) => node).filter((node) => !present.has(node.id))],
      edges: base.edges.filter((edge) => !ghosts.has(edge.a) && !ghosts.has(edge.b)),
      ghosts,
    };
    ghostGraphCache = { base, history, current, view };
    return view;
  }
  function visibleGraph() {
    const base = d.graph({ types: state.types, links: state.links, point: state.graphPoint });
    const root = d.nodes[state.node];
    if (!root || root.id !== state.expandedNode) return base;
    const history = live ? (temporalNeighbors?.key === temporalKey(root.id) ? temporalNeighbors.peers : null) :
      entityDetail.data?.relations;
    if (!history) return base;
    const current = currentPoint("graph");
    if (ghostGraphCache?.base === base && ghostGraphCache.history === history &&
        comparePoints(ghostGraphCache.current, current) === 0) return ghostGraphCache.view;

    const rootId = root.entityId ?? root.id;
    const ids = new Map(d.nodes.map((node) => [node.entityId ?? node.id, node]));
    const ghosts = new Map();
    if (live) {
      for (const peer of history) {
        const node = ids.get(peer.entity_id);
        if (node && state.types.includes(node.kind)) ghosts.set(node.id, { node, at: peer.at });
      }
      return rememberGhosts(base, history, current, ghosts);
    }
    const active = new Set(connections(root.id, base).map((edge) => edge.a === root.id ? edge.b : edge.a));
    for (const r of history) {
      const other = ids.get(r.subject_id === rootId ? r.object_value?.entity_id : r.subject_id);
      const kind = r.kind;
      if (!other || other.id === root.id || !state.types.includes(other.kind) || !state.links.includes(kind)) continue;
      const { start, end } = r.valid_time;
      if (!start) continue;
      const future = comparePoints(start, current) > 0;
      if (!future && (!end || comparePoints(current, end) < 0)) {
        active.add(other.id);
        continue;
      }
      const boundary = future ? start : end;
      const delta = (BigInt(boundary.tick) - BigInt(current.tick)) * 2147483648n +
        BigInt(boundary.phase) - BigInt(current.phase);
      const distance = future ? delta : -delta;
      const previous = ghosts.get(other.id);
      if (!previous || distance < previous.distance) {
        ghosts.set(other.id, { node: other, at: start, distance });
      }
    }
    for (const id of active) ghosts.delete(id);
    return rememberGhosts(base, history, current, ghosts);
  }
  function networkList(id, graph) {
    const list = connections(id, graph);
    return list.length
      ? `<ul class="relation-list">${list
          .map((e) => {
            const out = e.a === id,
              target = out ? e.b : e.a,
              ref = e.source == null ? null : d.events[e.source];
            const proof = live ? button("关系依据 ↗", "data-relation-proof", e.id) : ref ? button(ref.id, "data-wread", ref.id) : "";
            return `<li><span>${out ? "→" : "←"} ${d.relations[e.kind]}</span> ${button(d.nodes[target].name, "data-neighbor", target)} ${proof}</li>`;
          })
          .join("")}</ul>`
      : "<p>当前筛选下没有邻接关系。</p>";
  }
  function renderDossiers() {
    const input = state.query.trim().toLowerCase(),
      mode = state.readMode;
    const entity = mode === "nodes",
      canon = mode === "canon";
    const matches = entity
      ? d.nodes.filter((n) =>
          ((n.rawName ?? n.name) + n.note + d.kinds[n.kind]).toLowerCase().includes(input),
        )
      : canon
        ? lib.entries.filter((e) =>
            (e.name + e.text + e.group).toLowerCase().includes(input),
          )
        : lib.books.filter((b) =>
            (
              b.name +
              b.genres.join(" ") +
              b.series.map((i) => lib.series[i]).join(" ")
            )
              .toLowerCase()
              .includes(input),
          );
    const key = (x) =>
      entity ? x.id : canon ? lib.entries.indexOf(x) : lib.books.indexOf(x);
    if (matches.length && !matches.some((x) => key(x) === state.readItem))
      state.readItem = key(matches[0]);
    const chosen = matches.find((x) => key(x) === state.readItem);
    const list = q(".reader-toc");
    list.innerHTML = matches
      .map(
        (n) =>
          `<button data-read-item="${key(n)}" aria-current="${chosen === n}">${live && !entity ? html(n.name) : n.name}</button>`,
      )
      .join("");
    const paper = q(".reader-paper");
    if (!chosen) {
      paper.innerHTML = "<h2>没有符合条件的记录</h2>";
      return;
    }
    if (entity && live) {
      if (entityDetail.id !== chosen.id) void loadEntityDetail(chosen.id);
      renderEntitySurface(chosen.id);
      scheduleLive();
    } else if (entity) {
      const ev = d.related(chosen.id);
      paper.innerHTML = `<small>${d.kinds[chosen.kind]}　/　世界版本 ${edition()}</small><h2>${chosen.name}</h2><p>${chosen.note}</p><h3>${live ? "来源依据" : "原文依据"}</h3>${ev.map((e) => button(e.title + " ↗", "data-wread", e.id)).join(" ") || (live ? "<small>已载入的范围内暂无关联事件。</small>" : "<small>尚无绑定段落</small>")}<h3>有方向的关联</h3>${networkList(chosen.id, d.graph())}${live ? button("在关系网中定位 ↗", "data-live-graph", chosen.id) : ""}`;
    } else if (live && canon) {
      paper.innerHTML = canonDetail(chosen, state.readItem);
      void readCanon(state.readItem);
    } else if (live) {
      paper.innerHTML = `<small>${html(chosen.role)}　/　${html(chosen.branch)}</small><h2>${html(chosen.name)}</h2><p>${html(chosen.series.map((i) => lib.series[i]).join("、"))}　·　${html(chosen.genres.join(" × "))}</p><p>故事顺序 ${chosen.chron ?? "—"}　出版顺序 ${chosen.pub ?? "—"}　推荐阅读 ${chosen.read ?? "—"}</p><p>采用世界版本 ${html(chosen.pin)}</p>${button("查阅设定集", "data-action", "library")}`;
    } else if (canon) {
      paper.innerHTML = `<small>${chosen.group}　/　${chosen.version}</small><h2>${chosen.name}</h2><p>${chosen.text}</p><small>${chosen.scope}</small><p>${button("打开引用原文", "data-wread", chosen.source)}</p>`;
    } else {
      paper.innerHTML = `<small>${chosen.role}　/　${chosen.branch}</small><h2>${chosen.name}</h2><p>${chosen.series.map((i) => lib.series[i]).join("、")}　·　${chosen.genres.join(" × ")}</p><p>故事顺序 ${chosen.chron}　出版顺序 ${chosen.pub}　推荐阅读 ${chosen.read}</p><p>采用双印规则 ${chosen.pin}。</p>${button("查阅设定集", "data-action", "library")}`;
    }
  }

  function populateReader() {
    if (state.readMode !== "events") {
      renderDossiers();
      return;
    }
    const search = state.query.trim().toLowerCase();
    const current = selectedEvent();
    const events = current && !d.events.some((event) => event.id === current.id) ? [...d.events, current] : d.events;
    const list = events.filter(
        (e) =>
          [
            e.title,
            e.summary,
            e.quote,
            e.id,
            d.people[e.actor],
            d.chapters[e.chapter],
          ]
            .join(" ")
            .toLowerCase()
            .includes(search) &&
          (state.actor === null || e.participants.includes(state.actor)),
      );
    if (list.length && !list.some((e) => e.id === state.event))
      state.event = list[0].id;
    const slices = live ? LiveAtlas.snapshot().slices : {};
    const next = slices.WORLD?.next_cursor || slices.BELIEF?.next_cursor;
    q(".reader-toc").innerHTML = list
      .map(
        (e) =>
          `<button data-reading="${e.id}" aria-current="${state.event === e.id}">${live ? html(AtlasInspector.eventOption(e)) : e.title}<br><small>${live ? eventTime(e) + " · " + d.lanes[e.lane] : e.id + " · " + d.time(e.t)}</small></button>`,
      )
      .join("") + (next ? '<button type="button" data-atlas-more data-mode="time">加载下一页记录</button>' : "");
    const e = list.length ? selectedEvent() : null;
    const paper = q(".reader-paper");
    paper.dataset.event = e?.id ?? "";
    if (live && e) {
      if (eventDetail.entry?.id !== e.id) void loadEventDetail(e);
      renderEventSurface();
      return;
    }
    renderedBodies.delete(paper);
    paper.innerHTML = e
      ? `<small>${e.chapterTitle}　/　${e.version}　/　段落 ${e.anchor}</small><h2>${e.title}</h2><p>${e.summary}</p><blockquote>${e.quote}</blockquote><small>${d.people[e.actor]} · ${d.lanes[e.lane]} · 世界版本 042</small><p>${button("在时间线定位", "data-locate", e.id)}　${button("比较本章版本", "data-ver", e.chapter)}</p>`
      : "<h2>没有符合条件的记录</h2><p>试试其他关键词，或清除角色筛选。</p>";
  }
  function renderEntitySurface(id) {
    if (page === "reader" && state.readMode === "nodes" && state.readItem === id) {
      const paper = q(".reader-paper");
      const node = d.nodes[id];
      if (!paper || !node) return;
      const changes = AtlasInspector.entityContent(node, entityDetail.id === id ? entityDetail : {}, currentPoint("graph"),
        networkList(id, d.graph()), edition(), false);
      const content = button("在关系网中定位 ↗", "data-live-graph", id) + changes;
      if (renderedBodies.get(paper) !== content) {
        paper.innerHTML = content;
        renderedBodies.set(paper, content);
      }
    } else if (state.node === id && state.mode === "graph") mountWindow("detail");
  }
  function library() {
    const label = live ? html : (value) => value;
    const shelf = live ? window.LiveLibrary.snapshot() : null;
    return `<div class="atlas-shell">${title("CANON LIBRARY　/　" + (live ? workTitle() : "雾港宇宙"), "设定集与系列", live ? "按系列查阅作品世界版本及已发布的设定。" : "从一条公共设定，追到采用它的作品、版本和正文。")}<section class="atlas-board"><div class="atlas-strip"><strong>作品书架</strong><div class="atlas-tools">
    ${scope ? button("管理书库 ↗", "data-open-catalog", "1") : ""}
    ${shelf?.universes.length > 1 ? `<label>宇宙 <select id="s-universe">${shelf.universes.map((item) => `<option value="${item.universe_id}" ${item === shelf.universe ? "selected" : ""}>${html(item.title)}</option>`).join("")}</select></label>` : ""}
    <label>系列 <select id="s-series"><option value="">全部系列</option>${lib.series.map((s, i) => `<option value="${i}">${label(s)}</option>`).join("")}</select></label>
    <label>类型 <select id="s-genre"><option value="">全部类型</option>${[...new Set(lib.books.flatMap((b) => b.genres))].map((s) => `<option>${label(s)}</option>`).join("")}</select></label>
    <label>顺序 <select id="s-order"><option value="read">推荐阅读</option><option value="chron">故事时间</option><option value="pub">出版顺序</option></select></label></div></div><div class="atlas-shelf"></div></section><br>
    <div class="reader-grid"><nav class="reader-toc" aria-label="设定目录">${lib.entries.map((e, i) => button(label(e.name), "data-entry", i)).join("")}${shelf?.settingsCursor ? button("更多设定", "data-library-more", "settings") : ""}</nav><article class="reader-paper" id="canon-entry"></article></div></div>`;
  }
  function canonDetail(entry, index) {
    if (!entry) return "<h2>暂无可查阅的已发布设定</h2>";
    const selected = entry.pin ? entry.pin.settingVersionId === entry.settingVersionId ?
      "<p>当前作品已采用此版。</p>" : `<p>${button("查看当前作品采用的版本", "data-canon-pin", index)}</p><div data-pinned-canon></div>` : "";
    return `<small>${html(entry.group)}　/　${html(entry.version)}</small><h2>${html(entry.name)}</h2><p data-canon-content="${index}">${html(entry.text || "正在读取设定内容…")}</p><small>${html(entry.scope)}</small>${selected}`;
  }
  async function readCanon(index) {
    const target = q(`[data-canon-content="${index}"]`);
    if (!target) return;
    try {
      const entry = await window.LiveLibrary.loadEntry(index);
      if (target.isConnected && entry) target.textContent = entry.error || entry.text || "该设定暂无可查阅内容。";
    } catch (error) {
      if (target.isConnected) target.textContent = error.message;
    }
  }
  function showLibrary() {
    for (const [tag, key] of [
      ["series", "series"],
      ["genre", "genre"],
      ["order", "order"],
    ])
      q("#s-" + tag).value = state[key];
    const books = lib.shelf({
      seriesId: state.series,
      genre: state.genre,
      order: state.order,
    });
    q(".atlas-shelf").innerHTML =
      books
        .map(
          (b) => live
            ? `<div class="shelf-volume" data-series="${b.series[0]}"><small>${html(b.series.map((i) => lib.series[i]).join(" / "))}　·　${html(b.role)}</small><h3>${html(b.name)}</h3><p>${html(b.genres.join(" × "))}</p><small>世界版本 ${html(b.pin)}　·　序 ${b[state.order] ?? "—"}</small>${button("查作品档案 ↗", "data-book", lib.books.indexOf(b))}</div>`
            : `<div class="shelf-volume" data-series="${b.series[0]}"><small>${b.series.map((i) => lib.series[i]).join(" / ")}　·　${b.role}</small><h3>${b.name}</h3><p>${b.genres.join(" × ")}</p><small>双印规则 ${b.pin}　·　序 ${b[state.order]}</small>${button("查作品档案 ↗", "data-book", lib.books.indexOf(b))}</div>`,
        )
        .join("") || "<p>没有符合条件的作品。</p>";
    const e = lib.entries[state.entry];
    if (live) {
      q("#canon-entry").innerHTML = canonDetail(e, state.entry);
      void readCanon(state.entry);
      const snapshot = window.LiveLibrary?.snapshot();
      if (snapshot?.booksCursor) q(".atlas-shelf").insertAdjacentHTML("beforeend", button("更多作品", "data-library-more", "books"));
      for (const message of [snapshot?.error, snapshot?.booksError, snapshot?.settingsError].filter(Boolean)) {
        const status = document.createElement("p");
        status.setAttribute("role", "status");
        status.textContent = message;
        q(".atlas-shelf").append(status);
      }
    } else {
    q("#canon-entry").innerHTML =
      `<small>${e.group}　/　${e.scope}　/　${e.version}</small><h2>${e.name}</h2><p>${e.text}</p>${e.old ? `<blockquote>旧版 v2　·　${e.old}</blockquote><p>《灯塔旧历》沿用 v2。其他两部作品已采纳 v3。</p>` : ""}${button("查阅原文依据 ↗", "data-wread", e.source)}`;
    }
    document
      .querySelectorAll("[data-entry]")
      .forEach((b) =>
        b.setAttribute("aria-current", +b.dataset.entry === state.entry),
      );
  }
  function openReading(id) {
    const entry = d.evidence(id) ?? (eventDetail.entry?.id === id ? eventDetail.entry : null);
    if (!entry) return;
    state.readMode = "events";
    if (
      state.actor !== null &&
      !entry.participants.includes(state.actor)
    )
      state.actor = null;
    state.query = "";
    state.event = id;
    if (Number.isFinite(entry.t)) placeTimeInView(entry.t);
    go("reader");
  }
  let relationDetail;
  function showRelationEvidence(id) {
    const edge = d.edges.find((item) => item.id === id);
    if (!edge) return;
    const sourceScope = scope;
    const proof = { edge, loading: true, node: page === "reader" ? state.readItem : state.node };
    relationDetail = proof;
    state.detailKind = "relation";
    show("detail");
    void Promise.allSettled([LiveAtlas.relationEvent(edge, "start"), LiveAtlas.relationEvent(edge, "end")])
      .then(([start, end]) => {
        proof.start = start.value;
        proof.end = end.value;
        proof.error = [start, end].find((result) => result.status === "rejected")?.reason.message;
        proof.loading = false;
        if (scope === sourceScope && state.detailKind === "relation" && relationDetail === proof) mountWindow("detail");
      });
  }
  function relationEvidenceHTML({ edge, loading, start, end, error, node }) {
    const point = (time) => `${time.tick}:${time.phase}`;
    const opening = LiveAtlas.relationEventRef(edge, "start")?.event_version_id;
    const closing = LiveAtlas.relationEventRef(edge, "end")?.event_version_id;
    const source = edge.origin.payload_ref?.artifact_revision_id;
    return `<small title="${html(edge.worldRevision)}">世界版本 ${html(edge.worldRevision.slice(0, 8))}</small><h3>${d.nodes[edge.a].name} → ${d.relations[edge.kind]} → ${d.nodes[edge.b].name}</h3>` +
      `<p>生效时点 ${point(edge.validTime.start)}${edge.validTime.end ? "　·　终止时点 " + point(edge.validTime.end) : ""}</p>` +
      `<p>关系修订 <code>${html(edge.relationVersion)}</code></p>` +
      (opening ? `<p>建立事件修订 <code>${html(opening)}</code></p>` : source ? `<p>设定来源 <code>${html(source)}</code></p>` : "") +
      (closing ? `<p>结束事件修订 <code>${html(closing)}</code></p>` : "") +
      (start || end ? '<p>来源为已接受事件</p>' : "") +
      (start ? button(end ? "定位建立事件 ↗" : "在时间线定位 ↗", "data-relation-timeline", "start") + " " : "") +
      (end ? button("定位结束事件 ↗", "data-relation-timeline", "end") + " " : "") +
      (loading ? '<p role="status">正在查阅来源…</p>' : error ? `<p>${html(error)}</p>` : "") +
      button("返回实体详情", "data-neighbor", node);
  }
  function windowHTML(k) {
    if (k === "catalog") return '<iframe src="library.html" title="系列、作品及设定管理" tabindex="0" sandbox="allow-scripts allow-same-origin allow-modals allow-forms"></iframe>';
    if (k === "history") return historyHTML();
    if (live && k === "version") return comparison || "<p>从稿件页选择两份修订进行对照。</p>";
    if (live && k === "ai") {
      if (activityError) return "<p>暂时无法读取活动记录。</p>";
      const entries = LiveAtlas.snapshot().activity;
      return entries.length ? entries.map((entry) =>
        `<p><b title="会话 ${html(entry.principal_id.slice(0, 8))}">${html(activityAuthor(entry))}</b>　${html(activityState(entry.state))}<br>${html(activityAction(entry))}<br><small>${html(new Date(entry.started_at).toLocaleString())}</small></p>`).join("")
        : "<p>最近 15 分钟没有记录到授权 Agent 的访问。</p>";
    }
    if (k === "ai")
      return '<strong class="atlas-live">审读助手　·　读取中</strong><p>正在核对《潮汐时刻》v02</p><small>演示会话 · 快照内最后心跳 10:38</small>';
    if (k === "version") {
      const i = state.version,
        v = d.versions[i],
        rec = d.events.find((e) => e.chapter === i && e.quote === v[3]);
      const old = v[2];
      return `<small>${d.chapters[i]}　·　示例修订</small><h3>段落 ${rec.anchor}</h3><div class="atlas-changes"><section><b>上一稿 ${v[0]}</b><p>${old}</p></section><section><b>${v[1]}</b><p>${rec.quote}</p></section></div>${button("查看这一段", "data-wread", rec.id)}`;
    }
    if (live && state.detailKind === "relation" && relationDetail) return relationEvidenceHTML(relationDetail);
    const node = d.nodes[state.node];
    if (!node) return "<p>在关系网或实体列表选择一项。</p>";
    const data = visibleGraph();
    const scan = live && state.expandedNode === node.id && temporalNeighbors?.key === temporalKey(node.id)
      ? temporalNeighbors : null;
    const temporalPages = scan && (scan.next != null || scan.cursor) ?
      `<small>跨时间实体 ${scan.cursor + 1}–${scan.cursor + scan.peers.length} / ${scan.total}</small>
        ${scan.cursor ? button("上一组", "data-temporal-page", Math.max(0, scan.cursor - 100)) : ""}
        ${scan.next != null ? button("下一组", "data-temporal-page", scan.next) : ""}` : "";
    const temporalError = scan?.error
      ? `<small role="status">读取跨时间实体失败。</small>${button("重试", "data-temporal-page", scan.failedCursor)}` : "";
    const temporalNavigation = temporalPages || temporalError
      ? `<div class="atlas-event-links" aria-label="跨时间实体分页">${temporalPages}${temporalError}</div>` : "";
    return AtlasInspector.entityContent(node, entityDetail.id === node.id ? entityDetail : {},
      currentPoint("graph"), networkList(node.id, data), edition(), true, temporalNavigation);
  }
  function windowAvailable(k) {
    if (k === "detail") return (page === "world" && state.mode === "graph" && state.node !== null) ||
      (page === "reader" && state.detailKind === "relation" && Boolean(relationDetail));
    if (k === "history") return page === "world" && state.mode === "graph";
    return true;
  }
  function mountWindow(k, raise = false) {
    if (k === "catalog" && !scope) return;
    const win = windows[k];
    let el = q('[data-window="' + k + '"]');
    if (win.status !== "open" || !windowAvailable(k)) {
      if (k === "catalog" && win.status === "hide" && el) {
        el.hidden = true;
        return;
      }
      el?.remove();
      return;
    }
    if (!el) {
      el = document.createElement("section");
      el.className = "atlas-float";
      el.dataset.window = k;
      el.setAttribute("aria-label", win.title);
      el.innerHTML = `<header tabindex="0" title="拖动或用方向键移动"><strong>${win.title}</strong>${k === "ai" ? button("▾", "data-ai-size", "toggle") : ""}<button data-wop="hide" aria-label="隐藏${win.title}">−</button><button data-wop="close" aria-label="关闭${win.title}">×</button></header><article></article>`;
      document.body.append(el);
      el.dataset.surface = "win-" + k;
      el.firstElementChild.dataset.grip = "";
    }
    el.hidden = false;
    const article = el.querySelector("article");
    if (k !== "catalog" || !article.firstChild) {
      const body = windowHTML(k);
      if (body !== renderedBodies.get(article) || !article.firstChild) {
        article.innerHTML = body;
        renderedBodies.set(article, body);
      }
    }
    if (k === "ai") {
      const compact = win.compact ?? true;
      el.classList.toggle("ai-small", compact);
      const heading = el.querySelector("strong");
      heading.textContent = compact
        ? live ? activitySummary() : "AI · 审读助手正在核稿"
        : win.title;
      heading.title = heading.textContent;
      const toggle = el.querySelector("[data-ai-size]");
      toggle.setAttribute(
        "aria-label",
        compact ? "展开 AI 活动" : "折叠 AI 活动",
      );
      toggle.setAttribute("aria-expanded", !compact);
      toggle.textContent = compact ? "▴" : "▾";
    }
    if (!el.classList.contains("detached")) Panels.placeFloating(el);
    Desk.restore();
    if (raise) {
      Desk.top(el);
      Panels.openChild(el);
      el.firstChild.focus({ preventScroll: true });
    }
  }
  function show(k) {
    windows[k].status = "open";
    mountWindow(k, true);
    save();
  }
  function compare(i) {
    state.version = i;
    show("version");
  }
  function showComparison(content) {
    comparison = content;
    show("version");
  }
  function rememberSelection() {
    selectionHistory.push({
      node: state.node, graphPoint: state.graphPoint, timePoint: state.timePoint,
      start: state.start, width: state.width, expandedNode: state.expandedNode,
      detailKind: state.detailKind, detail: entityDetail, relation: relationDetail, temporal: temporalNeighbors,
      window: windows.detail.status,
    });
    if (selectionHistory.length > 64) selectionHistory.shift();
  }
  function enableNodeType(node) {
    if (!node || state.types.includes(node.kind)) return;
    state.types = [...state.types, node.kind];
    q(`[data-type="${node.kind}"]`)?.setAttribute("aria-pressed", "true");
  }
  function undoSelection() {
    const previous = selectionHistory.pop();
    if (!previous) return false;
    clearTimeout(detailTimer);
    const current = currentPoint("graph");
    const { detail, relation, temporal, window: windowStatus, ...earlier } = previous;
    Object.assign(state, earlier);
    enableNodeType(d.nodes[state.node]);
    entityDetail = detail;
    relationDetail = relation;
    temporalNeighbors = temporal;
    windows.detail.status = windowStatus;
    if (live && comparePoints(current, currentPoint("graph"))) clearLiveGraph();
    if (live && state.node !== null && state.node === state.expandedNode &&
        !temporalNeighbors?.peers && !temporalNeighbors?.loading) void readTemporalNeighbors(state.node);
    if (state.mode === "graph" && state.node !== null &&
        !entityDetail.data && !entityDetail.loading) {
      void loadEntityDetail(state.node);
    }
    updateTimeControls();
    mountWindow("detail");
    save();
    paint?.schedule();
    return true;
  }
  function select(id, group = null, pointer = false) {
    if (state.mode === "graph") {
      clearTimeout(detailTimer);
      const node = id === null ? null : d.nodes[Number(id)];
      if (!node) {
        if (state.node !== null) rememberSelection();
        state.node = null;
        windows.detail.status = "close";
        entityDetail = {};
        relationDetail = null;
        mountWindow("detail");
        save();
        paint?.schedule();
        return;
      }
      const changed = state.node !== node.id;
      if (changed) {
        const ghost = visibleGraph().ghosts?.get(node.id);
        rememberSelection();
        if (ghost) setStoryPoint(ghost.at, "graph", { refresh: false });
      }
      enableNodeType(node);
      state.node = node.id;
      state.detailKind = "node";
      if (changed) entityDetail = {};
      if (pointer && !q('[data-window="detail"]')) {
        detailTimer = setTimeout(() => {
          if (state.node === node.id && state.mode === "graph" && page === "world") show("detail");
        }, 550);
      } else show("detail");
      if (!live) {
        entityDetail = { id: node.id, data: AtlasInspector.previewEntity(node) };
        mountWindow("detail");
      } else if (changed || entityDetail.id !== node.id || (!entityDetail.data && !entityDetail.loading)) void loadEntityDetail(node.id);
    } else {
      const entry = d.evidence(id) ?? (eventDetail.entry?.id === id ? eventDetail.entry : null);
      if (!entry) return;
      const record = document.activeElement?.closest("#record-drawer");
      if (record && Panels.isFull(record)) Panels.exitFull(false);
      state.event = entry.id;
      state.eventGroup = group ?? [];
      if (Number.isSafeInteger(entry.t) && entry.sourceStoryTime?.kind !== "BOUNDED") {
        setStoryPoint({ tick: entry.t, phase: entry.phase ?? 0 }, "time");
      }
      updateDock(1);
      void loadEventDetail(entry);
    }
    paint?.schedule();
  }
  function expandNode(id) {
    clearTimeout(temporalTimer);
    state.expandedNode = state.expandedNode === id ? null : id;
    temporalNeighbors = null;
    if (live && state.expandedNode !== null) void readTemporalNeighbors(id);
    clearTimeout(detailTimer);
    if (state.node === id) show("detail");
    paint?.schedule();
  }
  function changeMode(mode) {
    if (state.mode === mode) return;
    clearTimeout(detailTimer);
    if (mode === "graph" && !state.graphPoint) {
      const latest = getEvents().filter((entry) => entry.lane === 0 && Number.isSafeInteger(entry.t) &&
        entry.sourceStoryTime?.kind !== "BOUNDED").at(-1);
      const point = state.syncTime && state.timePoint ? state.timePoint :
        latest ? { tick: latest.t, phase: latest.phase ?? 0 } : history.storyRange?.end ?? currentPoint("time");
      setStoryPoint(point, "graph", { refresh: false });
    }
    if (mode === "time" && state.timePoint) placeTimeInView(state.timePoint.tick);
    state.mode = mode;
    render(false);
  }
  let oldSig = "";
  function sync() {
    if (!q("#atlas-count")) return;
    if (loadingScope) {
      q("#atlas-count").textContent = "正在校验世界版本…";
      return;
    }
    if (live) scheduleLive();
    const isTime = state.mode === "time";
    const graph = isTime ? null : visibleGraph();
    const items = isTime ? getEvents() : graph.nodes;
    const count = q("#atlas-count");
    const caption = isTime
      ? d.time(Math.round(state.start)) +
        " – " +
        d.time(Math.round(state.start + state.width)) +
        "　·　" +
        items.length +
        " 条"
      : items.length +
        " 个实体 · " +
        graph.edges.length +
        " 条关系" + (graph.ghosts?.size ? " · " + graph.ghosts.size + " 个跨时间实体" : "");
    if (count.textContent !== caption) count.textContent = caption;
    if (!isTime) {
      const hint = q(".canvas-corner small");
      const opened = state.node !== null && state.expandedNode === state.node;
      const waiting = live && (temporalNeighbors?.key !== temporalKey(state.node) || temporalNeighbors?.loading);
      const note = !opened ? "右键旋转 · 双击查看跨时间关系" : waiting ?
        "正在读取跨时间关系…" : temporalNeighbors?.error ? "跨时间关系读取失败 · 可在详情中重试" : graph.ghosts?.size ?
        `${graph.ghosts.size} 个跨时间实体 · 单击灰点跳转 · Ctrl+Z 撤销` : "已展开跨时间关系 · 再双击收起";
      if (hint.textContent !== note) hint.textContent = note;
    }
    const id = isTime ? state.event : state.node,
      sig = state.mode + ":" + id + ":" + items.map((e) => e.id + (graph?.ghosts?.has(e.id) ? "*" : "")).join();
    if (sig === oldSig) return;
    oldSig = sig;
    const placeholder = id == null || !items.some((entry) => entry.id === id)
      ? `<option value="" disabled selected>${isTime ? "选择事件" : "选择实体"}</option>` : "";
    const recordLabel = (item) => isTime && live ? html(AtlasInspector.eventOption(item)) : item.title ?? item.name;
    q("#atlas-list").innerHTML = placeholder + items
      .map(
        (e) =>
          `<option value="${e.id}" ${e.id === id ? "selected" : ""}>${recordLabel(e)}${graph?.ghosts?.has(e.id) ? " · 其他时段" : ""}</option>`,
      )
      .join("");
    q("[data-show=detail]").disabled = Boolean(placeholder);
    q("#atlas-record-preview").innerHTML = (
      isTime && !live ? items.filter((e) => e.lane !== 0) : items
    )
      .slice(0, 3)
      .map(
        (e) =>
          `<button data-pick="${e.id}"><small>${isTime ? eventTime(e) + "　·　" + d.lanes[e.lane] : d.kinds[e.kind]}</small>${recordLabel(e)}　↗</button>`,
      )
      .join("");
  }
  const activityState = (state) => ({ STARTED: "已开始，等待回执", UNCONFIRMED: "状态未确认", OK: "已完成", ERROR: "失败" })[state] || state;
  const activityAuthor = (entry) => entry.agent_label || ("作者 " + entry.principal_id.slice(0, 8));
  const activityTool = (tool) => ({
    nf_world_draft_read: "读取世界设定",
    nf_world_draft_submit: "提交世界设定",
    nf_world_draft_activity: "查看作者活动",
    nf_world_draft_workflow: "查看制作任务",
    nf_world_draft_query: "查阅时间线或关系",
    nf_world_draft_subjects: "检索世界实体",
    nf_world_draft_history: "查阅创作日志",
    nf_world_draft_evidence: "查看日志依据",
    nf_world_draft_compare: "对照世界设定",
    nf_world_draft_plan_preview: "检查规划冲突",
    nf_world_draft_plan_submit: "提交规划候选",
    nf_scene_draft_list: "浏览章场",
    nf_scene_draft_read: "读取章场与批注",
    nf_scene_draft_submit: "提交章场修订",
    nf_scene_draft_compare: "对照章场修订",
    nf_library_list: "浏览作品与系列",
    nf_library_update: "提交书库修订",
    nf_library_settings: "浏览设定版本",
    nf_library_setting_read: "查阅设定原件",
    nf_library_setting_impacts: "核对设定引用",
    nf_library_setting_usage_record: "登记设定的正文引用",
    nf_library_setting_impact_review: "提交设定一致性核对",
    nf_library_search: "检索跨书记录",
    nf_library_search_read: "查阅跨书原文",
  })[tool] || tool;
  const activityAction = (entry) => activityTool(entry.tool_name) + (entry.scene_title ? ` · 《${entry.scene_title}》` : "");
  function activitySummary() {
    if (activityError) return "AI · 暂无法读取";
    const entries = LiveAtlas.snapshot().activity;
    const entry = entries.find((item) => item.state === "STARTED") ?? entries[0];
    if (!entry) return "AI · 暂无近期活动";
    const action = activityAction(entry);
    const state = { STARTED: "正在", OK: "已完成", ERROR: "失败", UNCONFIRMED: "待确认" }[entry.state];
    return `${activityAuthor(entry)} · ${entry.state === "STARTED" ? state + action : action + " " + state}`;
  }
  async function pollActivity(serial) {
    if (serial !== connection) return;
    if (!document.hidden && windows.ai.status === "open") {
      let failed = false;
      try {
        await LiveAtlas.refreshActivity();
      } catch {
        failed = true;
      }
      if (serial !== connection) return;
      activityError = failed;
      mountWindow("ai");
    }
    activityTimer = setTimeout(() => void pollActivity(serial), 8000);
  }

  let querySig, atlasTimer, libraryPromise, pendingAtlas;
  let readingAtlas = false;
  let firstAtlas = true;
  function scheduleLive() {
    if (!scope || loadingScope || (page !== "world" && page !== "reader")) return;
    const mode = page === "reader" && state.readMode === "nodes" ? "graph" : page === "reader" ? "time" : state.mode;
    const input = mode === "graph" ? { mode, focus: page === "reader" ? state.readItem : state.node, point: currentPoint("graph"),
      links: [...state.links].sort((a, b) => a - b) } :
      { mode, start: Math.min(Number.MAX_SAFE_INTEGER - Math.ceil(state.width) - 1, Math.floor(state.start)),
        width: Math.ceil(state.width) + 1, actor: state.actor, subjectId: state.subjectId };
    const key = JSON.stringify(input);
    if (querySig === key) return;
    querySig = key;
    LiveAtlas.invalidate();
    clearTimeout(atlasTimer);
    atlasTimer = setTimeout(() => void reloadAtlas(input, key), firstAtlas ? 0 : 100);
  }
  async function reloadAtlas(input, key = querySig) {
    if (key !== querySig || !scope) return;
    if (readingAtlas) {
      pendingAtlas = { input, key };
      return;
    }
    const currentScope = scope;
    readingAtlas = true;
    setAtlasStatus("正在读取固定世界版本…");
    try {
      const result = await LiveAtlas.load(input);
      if (currentScope !== scope || key !== querySig || result.stale) return;
      const slices = input.mode === "graph" ? [result.slices.GRAPH, result.slices.NEIGHBOR] : [result.slices.WORLD, result.slices.BELIEF];
      const more = slices.some((slice) => slice?.next_cursor);
      const partial = slices.some((slice) => slice?.coverage === "PARTIAL" || slice?.truncated || slice?.unresolved_ranges?.length);
      setAtlasStatus(Object.values(result.errors).join(" / ") || (partial ? "当前显示已收录的部分范围" : "固定世界版本已读取"), more, input.mode);
      firstAtlas = false;
      refreshAtlas();
      if (input.mode === "graph" && history.rangeFor !== d.snapshot) void loadVersions();
    } catch (error) {
      if (currentScope === scope && key === querySig) setAtlasStatus(error.message);
    } finally {
      readingAtlas = false;
      const pending = pendingAtlas;
      pendingAtlas = null;
      if (pending) void reloadAtlas(pending.input, pending.key);
    }
  }
  function setAtlasStatus(message, more = false, mode) {
    const status = q("#atlas-live-status"), next = q("[data-atlas-more]");
    if (!status || !next) return;
    status.textContent = message;
    next.hidden = !more;
    next.dataset.mode = mode ?? state.mode;
  }
  function refreshAtlas() {
    const actors = `<option value="">全部角色</option>${d.people.map((name, i) => `<option value="${i}">${name}</option>`).join("")}`;
    for (const id of ["#atlas-actor", "#reader-actor"]) {
      const select = q(id);
      if (!select) continue;
      if (select.innerHTML !== actors) select.innerHTML = actors;
      select.value = state.actor ?? "";
    }
    if (state.event === null && (state.actor !== null || state.subjectId) && q("#event-bench:not([hidden])")) {
      state.event = getEvents()[0]?.id ?? null;
    }
    const entry = selectedEvent();
    if (entry && state.mode === "time" && q("#event-bench:not([hidden])") && eventDetail.entry?.id !== entry.id) {
      void loadEventDetail(entry);
    } else renderBench();
    updateTimeControls();
    if (page === "reader") populateReader();
    mountWindow("detail");
    oldSig = "";
    sync();
    paint?.schedule();
  }
  const needsLibrary = () => page === "library" || (page === "reader" && ["canon", "books"].includes(state.readMode));
  function loadLibrary(requestedUniverse) {
    if (!scope || (!requestedUniverse && libraryPromise) || !window.LiveLibrary) return;
    const current = scope;
    libraryPromise = LiveLibrary.load(current, requestedUniverse).then(() => {
      if (scope === current && page === "library") render(false);
      if (scope === current && page === "reader" && needsLibrary()) populateReader();
    });
  }
  window.addEventListener("nf:libraryUpdated", () => {
    const universe = window.LiveLibrary?.snapshot().universe?.universe_id;
    libraryPromise = null;
    if (needsLibrary()) loadLibrary(universe);
  });
  async function connect(read, { keepRange = false, versionRef } = {}) {
    const serial = ++connection;
    clearTimeout(activityTimer);
    clearTimeout(temporalTimer);
    const focus = keepRange ? {
      node: d.nodes[state.node]?.entityId,
      subject: state.subjectId,
      actor: d.nodes.find((node) => state.actor !== null && node.actorIndex === state.actor)?.entityId,
      event: state.event,
    } : {};
    const next = LiveAtlas.connect({ read, worldRef: versionRef ?? (keepRange ? read.world_ref : undefined), preserve: keepRange,
      focusIds: [focus.node, focus.subject, focus.actor] });
    if (keepRange) {
      try {
        await next;
      } catch (error) {
        if (serial !== connection) return false;
        void pollActivity(serial);
        throw error;
      }
      if (serial !== connection) return false;
    } else {
      refreshingFrom = null;
      refreshStatus = "";
    }
    clearTimeout(atlasTimer);
    querySig = null;
    firstAtlas = true;
    pendingAtlas = null;
    libraryPromise = null;
    scope = read;
    q('[data-window="catalog"]')?.remove();
    loadingScope = !keepRange;
    activityError = false;
    comparison = "";
    relationDetail = null;
    eventDetail = {};
    entityDetail = {};
    temporalNeighbors = null;
    selectionHistory.length = 0;
    if (!keepRange) history = {};
    else history = { ...history, loading: false, error: "" };
    const remap = (id) => id ? d.nodes.find((node) => node.entityId === id) : null;
    const node = remap(focus.node);
    Object.assign(state, { start: keepRange ? state.start : 0, width: keepRange ? state.width : 336,
      mode: keepRange ? state.mode : "time", dock: keepRange ? state.dock : 0,
      node: node?.id ?? null, expandedNode: null,
      graphPoint: keepRange ? state.graphPoint : null, timePoint: keepRange ? state.timePoint : null,
      event: focus.event ?? null, eventGroup: [],
      actor: remap(focus.actor)?.actorIndex ?? null, subjectId: remap(focus.subject)?.entityId ?? null, entry: 0 });
    render(false);
    try {
      await next;
    } catch (error) {
      if (serial !== connection) return false;
      loadingScope = false;
      render(false);
      setAtlasStatus(error.message);
      void pollActivity(serial);
      return false;
    }
    if (serial !== connection) return false;
    if (loadingScope) {
      loadingScope = false;
      render(false);
    }
    if (state.node !== null) void loadEntityDetail(state.node);
    void pollActivity(serial);
    return true;
  }
  function foldNav() {
    document.body.classList.toggle("fold", fold);
    q("#navfold").setAttribute("aria-expanded", !fold);
    q("#navfold").setAttribute("aria-label", fold ? "展开导航" : "收起导航");
  }
  function captureWorkspace(panels, full) {
    for (const [name, win] of Object.entries(windows)) {
      const key = "win-" + name;
      panels[key].state = full === key ? "fullscreen" : ({ open: "normal", hide: "hidden" })[win.status] ?? "closed";
      if (name === "ai") panels[key].compact = win.compact ?? true;
    }
    const { world_ref: ref, world_access: access } = LiveAtlas.snapshot();
    const entry = selectedEvent();
    const selection = access.world && entry?.plane === "WORLD" && entry.source?.event_ref ? { event_ref: entry.source.event_ref }
      : access.belief && entry?.plane === "BELIEF" ? { entry_id: entry.entryId, actor_id: entry.actorId } : null;
    const node = access.world && d.nodes[page === "reader" && state.readMode === "nodes" ? state.readItem : state.node];
    return {
      display: { rail_folded: fold, sync_time: state.syncTime, node_names: state.showNodeNames },
      timeline: { mode: state.mode, docked: Boolean(state.dock), start: Math.round(state.start),
        span: Math.max(1, Math.round(state.width)), time_point: currentPoint("time"), graph_point: currentPoint("graph") },
      reader_mode: state.readMode,
      location: access.world || access.belief ?
        { world_ref: ref, ...(selection ? { selection } : {}), ...(node?.entityId ? { entity_id: node.entityId } : {}) } : null,
    };
  }
  async function restoreWorkspace(view, geometry, session, locationUnavailable) {
    const alive = () => NovelHost.current() === session;
    const read = await NovelHost.request("world.read");
    if (!alive()) return false;
    const { world_ref: current, world_access: cached } = LiveAtlas.snapshot();
    const access = read.world_access;
    const target = view.location?.world_ref;
    const clear = locationUnavailable || cached.world !== access.world || cached.belief !== access.belief ||
      cached.graph !== access.graph || cached.actorId !== access.actor_id;
    if (clear || (target && current.world_revision_id !== target.world_revision_id)) {
      if (!await connect(read, { keepRange: !clear, versionRef: target ?? (locationUnavailable ? undefined : current) }) || !alive()) return false;
    }
    const selection = view.location?.selection, entity = view.location?.entity_id;
    const [detail, entityPage] = await Promise.all([
      selection && LiveAtlas.atlasDetail("event", selection),
      entity && LiveAtlas.atlasDetail("entity", { entity_id: entity }),
    ]);
    if (!alive() || (selection && !detail) || (entity && !entityPage)) return false;
    const entry = detail && LiveAtlas.readingEntry(selection, detail);
    const node = entityPage && d.nodes.find((item) => item.entityId === entity);
    const panels = view.panels ?? {};
    const previous = Panels.workspaceFull();
    Panels.beginNavigation();
    if (view.display) {
      fold = view.display.rail_folded;
      state.syncTime = view.display.sync_time;
      state.showNodeNames = view.display.node_names;
    }
    if (view.timeline) {
      const { mode, docked, start, span, time_point, graph_point } = view.timeline;
      Object.assign(state, { mode, dock: Number(docked), start, width: span,
        timePoint: time_point, graphPoint: state.syncTime ? time_point : graph_point });
    }
    if (view.location !== undefined) {
      eventDetail = entry ? { entry, data: detail } : {};
      entityDetail = node ? { id: node.id, data: entityPage } : {};
      relationDetail = null;
      Object.assign(state, { event: entry?.id ?? null, eventGroup: [], cognitionActor: "", query: "", actor: null,
        subjectId: null, node: node?.id ?? null, expandedNode: null, detailKind: "node", readItem: node?.id ?? 0 });
      if (node) enableNodeType(node);
    }
    if (view.reader_mode) state.readMode = view.reader_mode;
    for (const [name, win] of Object.entries(windows)) {
      const panel = panels["win-" + name];
      if (!panel) continue;
      win.status = ({ normal: "open", fullscreen: "open", hidden: "hide", closed: "close" })[panel.state];
      if (name === "ai" && "compact" in panel) win.compact = panel.compact;
    }
    save();
    const full = Object.keys(panels).find((key) => panels[key].state === "fullscreen") ?? (view.panels ? null : previous);
    let next = full?.startsWith("work-") ? full.slice(5) : view.page ?? page;
    if (["hidden", "closed"].includes(panels["work-" + next]?.state)) next = "world";
    if (next !== page) window.history.pushState(null, "", "#" + next);
    route();
    if (panels.settings && ["normal", "fullscreen"].includes(panels.settings.state)) q("#desk-settings").hidden = false;
    if (panels.windows) q("#wmenu").hidden = !["normal", "fullscreen"].includes(panels.windows.state);
    geometry(view);
    Panels.afterRender(full);
    return true;
  }
  function mount(p) {
    foldNav();
    const reset = q('[data-zoom="reset"]');
    reset.title = "恢复画布视角与范围";
    const timeToggle = q("#atlas-sync-time");
    if (timeToggle) timeToggle.checked = state.syncTime;
    oldSig = "";
    updateDock(state.dock, true);
    paint = atlasCanvas(
      q(".atlas-figure canvas"),
      state,
      (id, group) => select(id, group, true),
      sync,
      wheelDock,
      expandNode,
      (tick) => setStoryPoint({ tick, phase: 0 }, "time", { locate: false }),
      visibleGraph,
    );
    if (p === "reader") {
      q("#read-mode").value = state.readMode;
      q("#atlas-find").value = state.query;
      q(".reader-head").insertAdjacentHTML(
        "beforeend",
        `　<label>角色　<select id="reader-actor"><option value="">全部角色</option>${d.people.map((a, i) => `<option value="${i}">${a}</option>`).join("")}</select></label>`,
      );
      q("#reader-actor").value = state.actor ?? "";
      q("#reader-actor").closest("label").hidden = state.readMode !== "events";
      populateReader();
    }
    if (p === "library") showLibrary();
    if (live && needsLibrary()) loadLibrary();
    for (const k of Object.keys(windows)) mountWindow(k);
    if (p === "world" && live) {
      if (state.mode === "graph" && state.node !== null) {
        if (entityDetail.id !== state.node) void loadEntityDetail(state.node);
      }
      if (state.mode === "time" && state.dock && eventDetail.data?.next_cursor != null &&
          !eventDetail.loading && !eventDetail.error) void loadEventDetail(selectedEvent(), true);
    }
  }
  function unmount() {
    paint?.dispose();
    paint = null;
  }
  document.addEventListener("keydown", (event) => {
    if (page !== "world" || !event.ctrlKey || event.shiftKey ||
        event.key.toLowerCase() !== "z" || event.target.closest?.("input,textarea,[contenteditable]")) return;
    if (undoSelection()) event.preventDefault();
  });
  document.addEventListener("change", (e) => {
    const b = e.target;
    if (b.id === "atlas-sync-time") {
      state.syncTime = b.checked;
      if (state.syncTime) setStoryPoint(currentPoint(state.mode), state.mode);
      save();
    }
    if (b.id === "atlas-node-names") {
      state.showNodeNames = b.checked;
      save();
      paint?.schedule();
    }
    if (b.id === "cognition-actor") {
      state.cognitionActor = b.value;
      renderEventSurface();
      q("#cognition-actor")?.focus({ preventScroll: true });
    }
    if (b.id === "atlas-cluster") {
      select(b.value, state.eventGroup);
      q("#atlas-cluster")?.focus({ preventScroll: true });
    }
    if (b.id === "entity-time") {
      const point = timeFromKey(b.dataset.points.split(",")[Number(b.value)]);
      if (point) setStoryPoint(point, "graph");
      if (page === "reader") renderEntitySurface(state.readItem);
      q("#entity-time")?.focus({ preventScroll: true });
    }
    if (b.id === "read-mode") {
      state.readMode = b.value;
      state.query = "";
      q("#atlas-find").value = "";
      q("#reader-actor").closest("label").hidden = b.value !== "events";
      populateReader();
      if (live) {
        if (needsLibrary()) loadLibrary();
        scheduleLive();
      }
    }
    if (["atlas-actor", "reader-actor"].includes(b.id)) {
      applyTimelineFilter(b.value === "" ? null : +b.value);
      if (page === "reader") populateReader();
      paint?.schedule();
    }
    if (b.id === "atlas-list" && b.value) select(b.value);
    if (["s-series", "s-genre", "s-order"].includes(b.id)) {
      state[b.id.slice(2)] = b.value;
      showLibrary();
    }
    if (live && b.id === "s-universe") {
      Object.assign(state, { series: "", genre: "", entry: 0, readItem: 0 });
      loadLibrary(b.value);
    }
  });
  document.addEventListener("input", (e) => {
    if (e.target.id === "world-time") {
      const tick = Number(e.target.value);
      const bounds = history.storyRange;
      const phase = tick === bounds?.end.tick ? bounds.end.phase : tick === bounds?.start.tick ? bounds.start.phase : 0;
      setStoryPoint({ tick, phase }, "graph");
    }
    if (e.target.id === "entity-time") {
      const point = timeFromKey(e.target.dataset.points.split(",")[Number(e.target.value)]);
      if (point) e.target.setAttribute("aria-valuetext", d.time(point.tick, point.phase));
    }
    if (e.target.id === "atlas-find") {
      state.query = e.target.value;
      populateReader();
    }
  });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    const menu = q("#wmenu");
    if (
      !e.target.closest(".bar-end,#wmenu") ||
      b?.hasAttribute("data-menu-close")
    ) {
      menu.hidden = true;
      q("#windows").setAttribute("aria-expanded", "false");
      if (b?.hasAttribute("data-menu-close")) q("#windows").focus();
    }
    if (!b) return;
    const a = b.dataset;
    if (live && a.openCatalog && scope) show("catalog");
    if (b.id === "navfold") {
      fold = !fold;
      foldNav();
      save();
    }
    if (b.id === "windows") {
      menu.hidden = !menu.hidden;
      b.setAttribute("aria-expanded", !menu.hidden);
      menu.querySelector(".window-list").innerHTML =
        Object.keys(windows).filter(windowAvailable)
          .map((k) =>
            button(
              windows[k].title +
                ({ hide: " · 已隐藏", close: " · 已关闭", open: " · 已打开" }[
                  windows[k].status
                ] || ""),
              "data-open",
              k,
            ),
          )
          .join("") + button("恢复默认布局", "data-reset", "1");
      if (!menu.hidden) {
        Desk.restore();
        Desk.top(menu);
        menu.querySelector("[data-grip]").focus();
      }
    }
    if (a.open) {
      show(a.open);
      menu.hidden = true;
      q("#windows").setAttribute("aria-expanded", "false");
    }
    if (a.reset) {
      Desk.reset();
      fold = true;
      foldNav();
      for (const [k, v] of Object.entries(windows)) {
        delete v.x;
        delete v.y;
        delete v.compact;
        v.status = k === "ai" ? "open" : "close";
        mountWindow(k);
      }
      save();
      menu.hidden = true;
      q("#windows").setAttribute("aria-expanded", "false");
    }
    if (a.aiSize) {
      windows.ai.compact = !(windows.ai.compact ?? true);
      mountWindow("ai");
      save();
    }
    if (a.wop) {
      const k = b.closest("[data-window]").dataset.window;
      windows[k].status = a.wop;
      mountWindow(k);
      q("#windows").focus();
      save();
    }
    const detailNode = page === "reader" && state.readMode === "nodes" ? state.readItem : state.node;
    if (b.hasAttribute("data-entity-more") && detailNode !== null) void loadEntityDetail(detailNode, true);
    if (a.temporalPage !== undefined && state.node !== null && state.node === state.expandedNode && !temporalNeighbors?.loading) {
      void readTemporalNeighbors(state.node, Number(a.temporalPage));
    }
    if (b.hasAttribute("data-cognition-more")) void loadEventDetail(selectedEvent(), true);
    if (a.entityPoint !== undefined) {
      const point = timeFromKey(a.entityPoint);
      if (point) setStoryPoint(point, "graph");
      if (page === "reader") renderEntitySurface(state.readItem);
    }
    if (b.hasAttribute("data-show-world-versions")) {
      show("history");
      if (history.rangeFor !== d.snapshot || !history.versions?.length) void loadVersions();
    }
    if (b.hasAttribute("data-versions-more")) void loadVersions(true);
    if (live && a.worldVersion && a.worldVersion !== d.snapshot && !history.loading) {
      const row = history.versions?.find((item) => item.world_ref.world_revision_id === a.worldVersion);
      if (row) {
        const versionList = history;
        versionList.loading = true;
        mountWindow("history");
        void connect(scope, { keepRange: true, versionRef: row.world_ref }).catch((error) => {
          if (history === versionList) versionList.error = error.message;
        }).finally(() => {
          if (history === versionList) {
            versionList.loading = false;
            mountWindow("history");
          }
        });
      }
    }
    if (a.bnode !== undefined) {
      changeMode("graph");
      select(Number(a.bnode));
    }
    if (a.mode) changeMode(a.mode);
    if (live && a.liveGraph !== undefined) {
      state.mode = "graph";
      go("world");
      select(Number(a.liveGraph));
    }
    if (b.hasAttribute("data-atlas-go")) {
      const value = q("#atlas-point").valueAsNumber;
      const phase = q("#atlas-phase")?.valueAsNumber ?? 0;
      if (Number.isSafeInteger(value) && Number.isInteger(phase) && phase >= 0 && phase <= 2147483647) {
        setStoryPoint({ tick: value, phase }, state.mode);
      }
    }
    if (live && b.hasAttribute("data-atlas-latest")) {
      const source = scope;
      if (!source || refreshingFrom) return;
      refreshingFrom = source;
      const showStatus = (message) => {
        refreshStatus = message;
        const notice = q("#atlas-refresh-status");
        if (notice) notice.textContent = message;
      };
      b.disabled = true;
      showStatus("正在读取世界版本…");
      void NovelHost.request("world.read").then(async (read) => {
        if (scope !== source) return;
        if (read.world_ref.world_revision_id === LiveAtlas.snapshot().world_ref?.world_revision_id) {
          showStatus("已在查阅最新世界版本。");
          return;
        }
        if (await connect(read, { keepRange: true })) showStatus("已切换到最新世界版本。");
      }).catch((error) => { if (scope === source) showStatus(error.message); })
        .finally(() => {
          if (refreshingFrom !== source) return;
          refreshingFrom = null;
          const latest = q("[data-atlas-latest]");
          if (latest) latest.disabled = false;
        });
    }
    if (live && b.hasAttribute("data-atlas-more")) void reloadAtlas({ append: true, mode: b.dataset.mode });
    if (live && b.hasAttribute("data-atlas-subject")) {
      const list = q("#atlas-subject-list");
      const search = q("#atlas-subject").value;
      void LiveAtlas.findSubjects(search).then((result) => {
        if (!list.isConnected || !result || result.stale) return;
        const matches = LiveAtlas.snapshot().subjects;
        list.innerHTML = matches.map((item) => {
          const node = d.nodes.find((n) => n.entityId === item.entity_id);
          return node ? button(node.name, "data-live-subject", node.id) : "";
        }).join("") || "<small>没有符合条件的实体。</small>";
        refreshAtlas();
      }).catch((error) => { if (list.isConnected) list.textContent = error.message; });
    }
    if (live && a.liveSubject !== undefined) {
      const node = d.nodes[+a.liveSubject];
      if (state.mode === "graph") {
        select(node.id);
      }
      else {
        applyTimelineFilter(node.actorIndex ?? null, node.entityId);
      }
      refreshAtlas();
    }
    if (a.zoom === "reset") {
      if (state.mode === "graph") {
        Object.assign(state, { gx: 0, gy: 0, zoom: 1, yaw: -0.22, pitch: 0.19 });
      } else {
        Object.assign(state, { start: 0, width: 336 });
        if (state.timePoint) placeTimeInView(state.timePoint.tick);
      }
      paint?.schedule();
    }
    for (const [key, field] of [
      ["type", "types"],
      ["rel", "links"],
    ])
      if (a[key] !== undefined) {
        const v = +a[key],
          old = state[field];
        state[field] = old.includes(v)
          ? old.filter((i) => i !== v)
          : [...old, v];
        if (key === "rel") scheduleTemporalNeighbors();
        b.setAttribute("aria-pressed", state[field].includes(v));
        if (key === "type" && state.mode === "graph" && d.nodes[state.node]?.kind === v && !state.types.includes(v)) select(null);
        else if (state.detailKind === "node" && windows.detail.status === "open") mountWindow("detail");
        paint.schedule();
      }
    if (a.pick !== undefined) select(a.pick);
    if (a.show) {
      const list = q("#atlas-list");
      if (list?.value) select(list.value);
    }
    if (a.book !== undefined) {
      state.readMode = "books";
      state.readItem = Number(a.book);
      state.query = "";
      go("reader");
    }
    if (a.readItem !== undefined) {
      state.readItem = +a.readItem;
      populateReader();
    }
    if (a.neighbor !== undefined) {
      if (page === "reader" && !b.closest("[data-window]")) {
        state.query = "";
        q("#atlas-find").value = "";
        state.readItem = +a.neighbor;
        populateReader();
      } else {
        changeMode("graph");
        select(Number(a.neighbor));
      }
    }
    if (a.wread) openReading(a.wread);
    if (a.relationProof) showRelationEvidence(a.relationProof);
    if (a.relationTimeline && Number.isSafeInteger(relationDetail?.[a.relationTimeline]?.t)) {
      const { edge } = relationDetail, event = relationDetail[a.relationTimeline];
      const start = Math.max(Number.MIN_SAFE_INTEGER, Math.min(Number.MAX_SAFE_INTEGER - 121, event.t - 60));
      Object.assign(state, { mode: "time", start, width: 120,
        actor: null, subjectId: d.nodes[edge.a].entityId, event: event.id, eventGroup: [] });
      go("world");
      if (event.sourceStoryTime?.kind !== "BOUNDED") setStoryPoint({ tick: event.t, phase: event.phase ?? 0 }, "time");
      updateDock(1);
      void loadEventDetail(event);
    }
    if (a.ver !== undefined) compare(+a.ver);
    if (a.reading) {
      state.event = a.reading;
      populateReader();
    }
    if (a.locate) {
      const entry = d.evidence(a.locate) ?? (eventDetail.entry?.id === a.locate ? eventDetail.entry : null);
      if (!entry || !Number.isFinite(entry.t)) return;
      state.event = a.locate;
      state.mode = "time";
      state.width = 120;
      state.start = Math.min(live ? Number.MAX_SAFE_INTEGER - 122 : 240,
        Math.max(live ? Number.MIN_SAFE_INTEGER : 0, entry.t - 60));
      go("world");
      select(a.locate);
    }
    if (a.entry !== undefined) {
      state.entry = +a.entry;
      showLibrary();
    }
    if (live && a.libraryMore) {
      b.disabled = true;
      void LiveLibrary.loadMore(a.libraryMore).then(() => {
        if (b.isConnected) render(false);
      }).catch((error) => {
        if (b.isConnected) {
          b.disabled = false;
          b.insertAdjacentText("afterend", error.message);
        }
      });
    }
    if (live && a.canonPin !== undefined) {
      const box = b.closest(".reader-paper").querySelector("[data-pinned-canon]");
      b.disabled = true;
      void LiveLibrary.loadPinnedEntry(+a.canonPin).then((detail) => {
        if (!box.isConnected || !detail) return;
        box.innerHTML = `<small>作品采用 v${html(detail.version)}　·　来源世界版本 ${html(detail.sourceWorldRef.world_revision_id.slice(0, 8))}</small><blockquote>${html(detail.content)}</blockquote>`;
      }).catch((error) => { if (box.isConnected) box.textContent = error.message; }).finally(() => { b.disabled = false; });
    }
  });
  return { screen, reader, library, mount, unmount, compare, connect, showComparison, bindWorkspace, captureWorkspace, restoreWorkspace };
})();
