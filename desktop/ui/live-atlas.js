(() => {
  "use strict";
  if (!("__novelDesktop" in window)) return;

  const data = AtlasData;
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const kinds = new Map([
    ["CHARACTER", "人物"], ["ITEM", "道具"], ["ORGANIZATION", "组织"], ["KNOWLEDGE", "知识"],
    ["REGION", "地点"], ["RESOURCE", "资源"], ["ACCOUNT", "账户"], ["CONTAINER", "容器"],
    ["BATCH", "批次"], ["KNOWLEDGE_CARRIER", "信息载体"], ["PROCESS", "过程"], ["UNKNOWN", "未标注实体"],
  ]);
  const predicates = new Map([
    ["possessed_by", "占有"], ["member_of", "隶属"], ["located_in", "位于"], ["legal_owner", "所有"],
    ["custody", "保管"], ["contains", "包含"], ["controlled_by", "受控"], ["blocked_by", "受阻"],
    ["allied_with", "结盟"], ["opposes", "对立"], ["trusts", "信任"], ["mentored_by", "师承"],
    ["partner_of", "伴侣"], ["about", "涉及"], ["reported_by", "由此人或势力传述"], ["governed_by", "受此设定约束"],
  ]);
  const labels = {
    FACT: "已接受事件", STATE_ASSERTION: "状态断言", OBSERVATION: "角色认知", INTENT: "角色私下决定",
  };
  const cognitionLabels = { OBSERVED: "角色亲见或亲历", HEARD: "角色听闻", INFERRED: "角色推断", DECIDED: "角色作出决定" };
  const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
  const isId = (value) => typeof value === "string" && uuid.test(value);
  const idOf = (value) => isId(value) ? value.toLowerCase() : null;
  const authorPoint = (value) => value && Number.isSafeInteger(value.tick) && Number.isInteger(value.phase) &&
    value.phase >= 0 && value.phase <= 2147483647;
  const pointBefore = (left, right) => left.tick < right.tick || (left.tick === right.tick && left.phase < right.phase);
  const time = (tick, phase) => !Number.isFinite(tick) ? "时点未明确" : `${tick}${phase == null ? "" : `:${phase}`}`;
  const slotOf = (collection, id) => collection.indexOf(id);
  const kindCodes = [...kinds.keys()];
  const predicateCodes = [...predicates.keys()];
  const nodeIds = new Map();
  const actorIds = [];
  const buffers = {};
  const isGraphSlot = (slot) => slot === "GRAPH" || slot === "NEIGHBOR";
  const graphSlots = () => Object.keys(buffers).filter(isGraphSlot);
  let worldRef, worldAccess = {}, listed = [], baseSubjects = [], moreSubjects = false, activity = [],
    connectSerial = 0, scopeSerial = 0, loadSerial = 0, subjectsSerial = 0, activitySerial = 0, graphCache;

  Object.assign(data, {
    snapshot: "", kinds: [...kinds.values()], relations: [...predicates.values()], people: [], rawPeople: [],
    nodes: [], edges: [], events: [], chapters: [], versions: [], lanes: ["世界事实", "角色认知", "读者披露"],
    time, timeline, graph, evidence, related,
  });

  function request(operation, args = {}) {
    if (typeof window.NovelHost?.request !== "function") throw Error("DESKTOP_HOST_UNAVAILABLE");
    return window.NovelHost.request(operation, args);
  }

  function validRef(ref) {
    if (![ref?.work_id, ref?.branch_id, ref?.world_revision_id].every(isId)) throw Error("INVALID_WORLD_REF");
    return { work_id: idOf(ref.work_id), branch_id: idOf(ref.branch_id), world_revision_id: idOf(ref.world_revision_id) };
  }

  function assertRef(actual, expected) {
    const ref = validRef(actual);
    if (Object.keys(expected).some((key) => ref[key] !== expected[key])) throw Error("WORLD_REF_MISMATCH");
  }

  function initialRef(current, selected) {
    const url = new URLSearchParams(window.location.search);
    const inScope = idOf(url.get("work")) === current.work_id && idOf(url.get("branch")) === current.branch_id;
    const requested = selected ?? (inScope && url.has("revision")
      ? { ...current, world_revision_id: url.get("revision") }
      : current);
    const ref = validRef(requested);
    if (ref.work_id !== current.work_id || ref.branch_id !== current.branch_id) throw Error("WORLD_REF_SCOPE_MISMATCH");
    return ref;
  }

  function resetData() {
    nodeIds.clear();
    actorIds.length = data.people.length = data.rawPeople.length = 0;
    data.events.length = data.edges.length = data.nodes.length = 0;
    for (const key of Object.keys(buffers)) delete buffers[key];
    listed = [];
    baseSubjects = [];
    moreSubjects = false;
    activity = [];
    graphCache = null;
    data.snapshot = "";
  }

  function registerSubject(base, unknownId) {
    const id = idOf(base?.entity_id ?? unknownId);
    if (!id) return null;
    let index = nodeIds.get(id);
    const existing = index === undefined ? null : data.nodes[index];
    if (existing && !base) return index;
    if (index === undefined) {
      index = data.nodes.length;
      nodeIds.set(id, index);
    }
    const rawName = typeof base?.name === "string" && base.name.trim() ? base.name : (existing?.rawName ?? `实体 ${id.slice(0, 8)}`);
    const kind = kinds.has(base?.entity_kind) ? base.entity_kind : (existing?.entityKind ?? "UNKNOWN");
    if (existing?.rawName === rawName && existing.entityKind === kind) return index;
    graphCache = null;
    data.nodes[index] = { id: index, entityId: id, entityKind: kind, kind: slotOf(kindCodes, kind), name: escape(rawName), rawName, note: "" };
    if (kind === "CHARACTER") {
      let actor = slotOf(actorIds, id);
      if (actor < 0) {
        actor = actorIds.length;
        actorIds.push(id);
      }
      data.people[actor] = escape(rawName);
      data.rawPeople[actor] = rawName;
      data.nodes[index].actorIndex = actor;
    }
    return index;
  }

  function installSubjects(reply, filter) {
    listed = reply.subjects.filter((item) => idOf(item.entity_id));
    if (!filter) baseSubjects = listed;
    moreSubjects = reply.more === true;
    for (const subject of listed) registerSubject(subject);
  }

  async function findSubjects(search = "") {
    if (!worldRef || !worldAccess.world) return snapshot();
    const serial = ++subjectsSerial, scope = scopeSerial;
    const filter = String(search).trim();
    const reply = await request("world.subjects", { world_ref: worldRef, ...(filter ? { search: filter } : {}) });
    if (serial !== subjectsSerial || scope !== scopeSerial) return { ...snapshot(), stale: true };
    assertRef(reply.world_ref, worldRef);
    installSubjects(reply, filter);
    return snapshot();
  }

  async function connect({ worldRef: selected, read, search = "", preserve = false, focusIds = [] } = {}) {
    const serial = ++connectSerial;
    if (!preserve) {
      ++scopeSerial;
      worldRef = null;
      worldAccess = {};
      resetData();
    }
    const reply = read ?? await request("world.read");
    if (serial !== connectSerial) return { ...snapshot(), stale: true };
    const ref = initialRef(validRef(reply.world_ref), selected);
    const access = { world: reply.world_access?.world === true, belief: reply.world_access?.belief === true,
      graph: reply.world_access?.graph === true, actorId: idOf(reply.world_access?.actor_id) };
    const filter = String(search).trim();
    const subjects = access.world
      ? await request("world.subjects", { world_ref: ref, ...(filter ? { search: filter } : {}) })
      : null;
    if (serial !== connectSerial) return { ...snapshot(), stale: true };
    const focused = [];
    if (subjects) {
      assertRef(subjects.world_ref, ref);
      const present = new Set(subjects.subjects.map((item) => idOf(item.entity_id)));
      const extras = await Promise.all([...new Set(focusIds)].filter((id) => isId(id) && !present.has(id))
        .map(async (id) => {
          const match = await request("world.subjects", { world_ref: ref, search: id });
          assertRef(match.world_ref, ref);
          return match.subjects.find((item) => idOf(item.entity_id) === id);
        }));
      focused.push(...extras.filter(Boolean));
    }
    if (serial !== connectSerial) return { ...snapshot(), stale: true };
    ++scopeSerial;
    resetData();
    worldRef = ref;
    worldAccess = access;
    data.snapshot = worldRef.world_revision_id;
    if (subjects) installSubjects(subjects, filter);
    for (const subject of focused) registerSubject(subject);
    if (access.belief && access.actorId && !nodeIds.has(access.actorId)) {
      registerSubject({ entity_id: access.actorId, name: `角色 ${access.actorId.slice(0, 8)}`, entity_kind: "CHARACTER" });
    }
    return snapshot();
  }

  function storyTime(state, relations) {
    const startTick = Math.floor(state.start ?? 0);
    const at = state.point ?? { tick: startTick, phase: 0 };
    const chosen = state.subjectTime ?? (relations || state.point
      ? { kind: "POINT", at }
      : { kind: "INTERVAL", interval: { start: at, end: { tick: Math.ceil((state.start ?? 0) + (state.width ?? 336)), phase: 0 }, bounds: "[)" } });
    if (chosen.kind === "POINT" && authorPoint(chosen.at)) return chosen;
    if (!relations && chosen.kind === "INTERVAL" && chosen.interval?.bounds === "[)" &&
        authorPoint(chosen.interval.start) && authorPoint(chosen.interval.end) && pointBefore(chosen.interval.start, chosen.interval.end)) return chosen;
    throw Error("INVALID_STORY_TIME");
  }

  function plansFor(state) {
    const relations = state.mode === "graph";
    const actorId = idOf(state.actorId) ?? actorIds[state.actor];
    const subjectId = idOf(state.subjectId);
    const pageSize = state.pageSize ?? 100;
    const allowed = relations ? worldAccess.world && worldAccess.graph : worldAccess.world || worldAccess.belief;
    if (!allowed) return [];
    const subjectTime = storyTime(state, relations);
    const args = { world_ref: worldRef, subject_time: subjectTime, page_size: pageSize };
    if (relations) {
      const seeds = subjectId ? [subjectId] : baseSubjects.map((item) => idOf(item.entity_id)).filter(Boolean);
      if (!seeds.length) return [];
      const filter = state.links ? state.links.map((index) => predicateCodes[index]) : predicateCodes;
      if (!filter.length) return [];
      const plan = (ids, hops) => ({ ...args, knowledge_cut: { plane: "WORLD" }, query: {
        kind: "NEIGHBORHOOD", seed_ids: ids, predicates: filter, direction: "BOTH", max_hops: hops, max_edges: 1000,
      } });
      const plans = [["GRAPH", plan(seeds, 1)]];
      const focus = data.nodes[state.focus]?.entityId;
      if (focus) plans.push(["NEIGHBOR", { world_ref: worldRef, entity_id: focus,
        at: subjectTime.at, predicates: filter, limit: 100 }]);
      return plans;
    }
    const plans = [];
    const timeline = (ids, entryKinds) => ({ kind: "TIMELINE", subject_ids: ids,
      entry_kinds: entryKinds, time_axis: "RELEVANT", include_inactive: false });
    const ids = [subjectId ?? actorId].filter(Boolean);
    if (!ids.length) ids.push(...new Set(baseSubjects.map((item) => idOf(item.entity_id))));
    if (worldAccess.world && state.plane !== "BELIEF" && ids.length) {
      plans.push(["WORLD", { ...args, knowledge_cut: { plane: "WORLD" }, query: timeline(ids, ["FACT", "STATE_ASSERTION"]) }]);
    }
    const selectedActor = actorId ?? (state.plane === "BELIEF" ? subjectId : null) ?? worldAccess.actorId;
    const actor = data.nodes[nodeIds.get(selectedActor)];
    if (worldAccess.belief && state.plane !== "WORLD" && selectedActor &&
        (!worldAccess.actorId || selectedActor === worldAccess.actorId) && (!actor || actor.entityKind === "CHARACTER")) {
      const knownAt = state.knownAt ?? subjectTime.at ?? subjectTime.interval.end;
      if (!authorPoint(knownAt)) throw Error("INVALID_KNOWLEDGE_TIME");
      plans.push(["BELIEF", { ...args, knowledge_cut: { plane: "BELIEF", actor_id: selectedActor, known_at: knownAt },
        query: timeline([selectedActor], ["OBSERVATION", "INTENT"]) }]);
    }
    return plans;
  }

  function adaptEvent(row, plane, actorId) {
    const entryId = idOf(row.entry_id);
    if (!entryId) return null;
    const occurred = row.source_story_time;
    const at = occurred?.kind === "EXACT" ? occurred.at : occurred?.kind === "BOUNDED" ? occurred.earliest : row.valid_time?.start;
    const subjectIds = row.subject_ids.map(idOf).filter(Boolean);
    const nodes = plane === "WORLD" ? subjectIds.map((id) => registerSubject(null, id))
      : subjectIds.filter((id) => id === actorId).map((id) => nodeIds.get(id));
    const actorIndex = plane === "BELIEF" ? slotOf(actorIds, actorId) : -1;
    const participants = plane === "BELIEF" ? [actorIndex].filter((index) => index >= 0)
      : subjectIds.map((id) => slotOf(actorIds, id)).filter((index) => index >= 0);
    const rawTitle = cognitionLabels[row.epistemic_mode] ?? labels[row.entry_kind] ?? row.entry_kind;
    let rawSummary = row.safe_summary;
    if (row.entry_kind === "STATE_ASSERTION") {
      const separator = rawSummary.indexOf(":");
      const relation = separator > 0 ? predicates.get(rawSummary.slice(0, separator)) : null;
      if (relation) {
        const value = JSON.parse(rawSummary.slice(separator + 1));
        if (isId(value?.entity_id)) {
          const other = data.nodes[nodeIds.get(idOf(value.entity_id))];
          const name = data.nodes[nodes[0]]?.rawName;
          rawSummary = [name, relation, other?.rawName ?? `实体 ${value.entity_id.slice(0, 8)}`].filter(Boolean).join(" ");
        }
      }
    }
    return {
      id: `${plane}_${entryId}`, entryId, plane, lane: plane === "BELIEF" ? 1 : 0,
      t: authorPoint(at) ? at.tick : null, phase: authorPoint(at) ? at.phase : null,
      actor: actorIndex < 0 ? null : actorIndex, actorId: actorId ?? null, participants: [...new Set(participants)],
      subject: nodes.find((index) => Number.isInteger(index)) ?? null, subjectIds,
      title: escape(rawTitle), rawTitle, summary: escape(rawSummary), rawSummary,
      sourceStoryTime: occurred, validTime: row.valid_time, evidenceRefs: row.evidence_refs, source: row.source,
      chapter: null, chapterTitle: "", quote: "", anchor: "", version: "", snapshot: worldRef.world_revision_id,
    };
  }

  function adaptRelation(row) {
    const from = idOf(row.subject_id), to = idOf(row.object_value?.entity_id), id = idOf(row.relation_id);
    const kind = slotOf(predicateCodes, row.predicate);
    if (!from || !to || !id || row.object_value?.kind !== "ENTITY" || kind < 0) return null;
    return { id, a: registerSubject(null, from), b: registerSubject(null, to), kind, predicate: row.predicate,
      validTime: row.valid_time, evidenceRefs: row.evidence_refs, origin: row.origin,
      relationVersion: row.relation_version_id, worldRevision: row.world_ref.world_revision_id, source: null };
  }

  function relationEventRef(edge, boundary) {
    const opening = edge.origin.event_ref;
    if (boundary === "start") return opening ?? null;
    if (!edge.validTime.end) return null;
    return edge.evidenceRefs.findLast((ref) => ref.kind === "EVENT" &&
      ref.event_ref.event_version_id !== opening?.event_version_id)?.event_ref ?? null;
  }

  async function relationEvent(edge, boundary) {
    const eventRef = relationEventRef(edge, boundary);
    if (!eventRef) return null;
    const sameEvent = (source) => source.event_ref?.occurrence_id === eventRef.occurrence_id &&
      source.event_ref.event_version_id === eventRef.event_version_id;
    const cached = edge.source == null ? null : data.events[edge.source];
    if (cached && sameEvent(cached.source)) return cached;
    const fixed = worldRef;
    const args = {
      world_ref: fixed, knowledge_cut: { plane: "WORLD" }, subject_time: { kind: "POINT", at: edge.validTime[boundary] },
      query: { kind: "TIMELINE", subject_ids: [data.nodes[edge.a].entityId], entry_kinds: ["FACT"],
        time_axis: "SOURCE", include_inactive: false }, page_size: 100,
    };
    let cursor;
    do {
      const reply = await request("world.query", cursor ? { ...args, cursor } : args);
      if (fixed !== worldRef) return null;
      assertRef(reply.world_ref, fixed);
      const hit = reply.payload.entries.find(({ source }) => sameEvent(source));
      if (hit) return adaptEvent(hit, "WORLD", null);
      cursor = reply.payload.next_cursor;
    } while (cursor);
    return null;
  }

  function sortEvents(left, right) {
    return (left.t ?? Infinity) - (right.t ?? Infinity) || (left.phase ?? 0) - (right.phase ?? 0) || left.id.localeCompare(right.id);
  }

  function redrawData() {
    data.events.splice(0, data.events.length, ...[...(buffers.WORLD?.items ?? []), ...(buffers.BELIEF?.items ?? [])].sort(sortEvents));
    const eventPositions = new Map(data.events.flatMap((entry, index) => {
      const ref = entry.plane === "WORLD" ? entry.source?.event_ref : null;
      return ref ? [[`${ref.occurrence_id}/${ref.event_version_id}`, index]] : [];
    }));
    const connections = new Map(graphSlots().flatMap((slot) => buffers[slot].items.map((edge) => [edge.id, edge])));
    const nextEdges = [...connections.values()].map((edge) => ({ ...edge, source: (edge.evidenceRefs ?? [])
      .map(({ event_ref }) => event_ref && eventPositions.get(`${event_ref.occurrence_id}/${event_ref.event_version_id}`))
      .find((index) => index != null) ?? null }));
    data.edges.splice(0, data.edges.length, ...nextEdges);
    graphCache = null;
  }

  function applyReply(slot, args, reply, append) {
    assertRef(reply.world_ref, worldRef);
    const payload = slot === "NEIGHBOR" ? reply : reply.payload;
    const graphQuery = isGraphSlot(slot);
    if (slot !== "BELIEF") {
      for (const subject of reply.subjects ?? []) registerSubject(subject);
    } else if (reply.actor?.entity_id === args.knowledge_cut.actor_id) {
      registerSubject(reply.actor);
    } else if (payload.entries.length && !nodeIds.has(args.knowledge_cut.actor_id)) {
      const id = args.knowledge_cut.actor_id;
      registerSubject({ entity_id: id, name: `角色 ${id.slice(0, 8)}`, entity_kind: "CHARACTER" });
    }
    const items = graphQuery ? payload.relations.map(adaptRelation) : payload.entries.map((entry) => adaptEvent(entry, slot, args.knowledge_cut.actor_id));
    const previous = append ? buffers[slot]?.items ?? [] : [];
    const merged = [...new Map([...previous, ...items.filter(Boolean)].map((item) => [item.id, item])).values()];
    buffers[slot] = { items: merged, args, coverage: payload.coverage ?? "COMPLETE", nextCursor: payload.next_cursor ?? null,
      truncated: payload.truncated === true, unresolvedRanges: payload.unresolved_ranges ?? [] };
  }

  const queryPage = (slot, args, cursor) => request(slot === "NEIGHBOR" ? "world.atlas_neighbors" : "world.query",
    cursor != null ? { ...args, cursor } : args);

  async function load(state = {}) {
    if (!worldRef) throw Error("WORKSPACE_NOT_CONNECTED");
    const serial = ++loadSerial, scope = scopeSerial;
    const isGraph = state.mode === "graph";
    const modeSlots = isGraph ? graphSlots() : ["WORLD", "BELIEF"];
    const plans = state.append ? [] : plansFor(state);
    if (isGraph && !state.append) {
      for (const slot of modeSlots) {
        const requested = plans.find(([name]) => name === slot)?.[1];
        if (JSON.stringify(requested) !== JSON.stringify(buffers[slot]?.args)) delete buffers[slot];
      }
    }
    const requests = state.append
      ? modeSlots.filter((slot) => buffers[slot]?.nextCursor).map((slot) => [slot, buffers[slot].args])
      : plans.filter(([slot]) => !isGraph || !buffers[slot]);
    const replies = await Promise.allSettled(requests.map(([slot, args]) => Promise.resolve().then(() => {
      const cursor = state.append ? buffers[slot].nextCursor : (typeof state.cursor === "string" && requests.length === 1 ? state.cursor : state.cursor?.[slot]);
      return queryPage(slot, args, cursor);
    })));
    if (serial !== loadSerial || scope !== scopeSerial) return { ...snapshot(), stale: true };
    if (!state.append && !isGraph) for (const slot of modeSlots) delete buffers[slot];
    const errors = {};
    for (let i = 0; i < requests.length; i += 1) {
      const [slot, args] = requests[i];
      const reply = replies[i];
      try {
        if (reply.status === "rejected") throw reply.reason;
        applyReply(slot, args, reply.value, state.append);
      } catch (error) {
        errors[slot] = error?.message ?? String(error);
      }
    }
    while (isGraph && !state.append && buffers.NEIGHBOR?.nextCursor) {
      const { args, nextCursor } = buffers.NEIGHBOR;
      try {
        const reply = await queryPage("NEIGHBOR", args, nextCursor);
        if (serial !== loadSerial || scope !== scopeSerial) return { ...snapshot(), stale: true };
        applyReply("NEIGHBOR", args, reply, true);
      } catch (error) {
        errors.NEIGHBOR = error?.message ?? String(error);
        break;
      }
    }
    redrawData();
    return { ...snapshot(), errors };
  }

  async function refreshActivity() {
    const serial = ++activitySerial, scope = scopeSerial;
    const result = await request("world.activity");
    if (serial !== activitySerial || scope !== scopeSerial) return activity.slice();
    return setActivity(result);
  }

  function setActivity(value) {
    activity = [...(Array.isArray(value) ? value : value.entries)];
    return activity.slice();
  }

  function snapshot() {
    const slices = Object.fromEntries(Object.entries(buffers).map(([slot, value]) => [slot, {
      coverage: value.coverage, next_cursor: value.nextCursor, truncated: value.truncated, unresolved_ranges: value.unresolvedRanges,
    }]));
    const counts = { subjects: listed.length, world_entries: buffers.WORLD?.items.length ?? 0,
      belief_entries: buffers.BELIEF?.items.length ?? 0, graph_edges: buffers.GRAPH?.items.length ?? 0 };
    return { world_ref: worldRef, world_access: { ...worldAccess }, subjects: listed.slice(), more_subjects: moreSubjects,
      slices, counts, activity: activity.slice() };
  }

  function timeline({ actor = null, from = -Infinity, to = Infinity, lane = null } = {}) {
    return data.events.filter((entry) => {
      const end = entry.sourceStoryTime?.kind === "BOUNDED" ? entry.sourceStoryTime.latest.tick : entry.t;
      return (entry.t == null || (entry.t <= to && end >= from)) &&
        (actor === null || entry.participants.includes(actor)) && (lane === null || lane === entry.lane);
    });
  }

  function graph({ types = kindCodes.map((_, i) => i), links = predicateCodes.map((_, i) => i) } = {}) {
    const key = types.join(",") + "/" + links.join(",");
    if (graphCache?.key === key) return graphCache.value;
    const ids = new Set();
    const edges = data.edges.filter((edge) => {
      if (!links.includes(edge.kind) || !types.includes(data.nodes[edge.a]?.kind) || !types.includes(data.nodes[edge.b]?.kind)) return false;
      ids.add(edge.a);
      ids.add(edge.b);
      return true;
    });
    for (const seed of graphSlots().flatMap((slot) => slot === "NEIGHBOR" ? [buffers[slot].args.entity_id] : buffers[slot].args.query.seed_ids)) {
      const id = nodeIds.get(seed);
      if (types.includes(data.nodes[id]?.kind)) ids.add(id);
    }
    const value = { nodes: [...ids].sort((a, b) => a - b).map((id) => data.nodes[id]), edges };
    graphCache = { key, value };
    return value;
  }

  function evidence(id) { return data.events.find((entry) => entry.id === id) ?? null; }
  function related(id) {
    const subjectId = data.nodes[id]?.entityId;
    return subjectId ? data.events.filter((entry) => entry.subjectIds.includes(subjectId)) : [];
  }

  function clearGraph() {
    for (const slot of graphSlots()) delete buffers[slot];
    data.edges.length = 0;
    graphCache = null;
  }

  const atlasOperations = { versions: "world.atlas_versions", entity: "world.atlas_entity",
    event: "world.atlas_event", neighbors: "world.atlas_neighbors" };

  async function atlasDetail(kind, args = {}) {
    if (!worldRef) throw Error("WORKSPACE_NOT_CONNECTED");
    const ref = worldRef;
    const result = await request(atlasOperations[kind], { world_ref: ref, ...args });
    if (ref !== worldRef) return null;
    if (kind !== "versions") assertRef(result.world_ref, ref);
    if (kind !== "versions") for (const subject of result.subjects ?? []) registerSubject(subject);
    return result;
  }

  function readingEntry(selection, detail) {
    const { event, cognition } = detail;
    if (selection.entry_id && cognition) {
      return data.events.find((entry) => entry.plane === "BELIEF" && entry.entryId === selection.entry_id) ??
        adaptEvent({ entry_id: cognition.entry_id, subject_ids: [cognition.actor_id], entry_kind: cognition.record_kind,
          epistemic_mode: cognition.epistemic_mode, safe_summary: cognition.statement || "",
          valid_time: { start: cognition.acquired_at }, evidence_refs: [], source: null }, "BELIEF", cognition.actor_id);
    }
    if (!event) return null;
    const { occurrence_id, event_version_id } = event.event_ref;
    return data.events.find((entry) => entry.plane === "WORLD" && entry.source?.event_ref?.occurrence_id === occurrence_id &&
      entry.source.event_ref.event_version_id === event_version_id) ?? adaptEvent({ entry_id: occurrence_id,
      subject_ids: event.participants, entry_kind: "EVENT", safe_summary: event.summary,
      source_story_time: event.occurrence_time, evidence_refs: [], source: { event_ref: event.event_ref } }, "WORLD");
  }

  const invalidate = () => { loadSerial++; };
  function temporalNeighbors(entityId, at, linkTypes, cursor) {
    return atlasDetail("neighbors", { entity_id: entityId, at, temporal: true, limit: 100,
      predicates: linkTypes.map((type) => predicateCodes[type]), cursor });
  }
  window.LiveAtlas = { connect, load, findSubjects, refreshActivity, setActivity, snapshot, escape, invalidate,
    relationEvent, relationEventRef, atlasDetail, readingEntry, temporalNeighbors, clearGraph, relationKind: (code) => slotOf(predicateCodes, code) };
})();
