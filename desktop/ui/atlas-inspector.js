const AtlasInspector = (() => {
  const d = AtlasData;
  const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
  const point = (time) => time?.at ?? time?.start ?? time?.earliest ?? time;
  const at = (time) => d.time(point(time)?.tick, point(time)?.phase);
  const keyAt = (time) => `${time.tick}:${time.phase ?? 0}`;
  const compare = (left, right) => left.tick - right.tick || left.phase - right.phase;
  const modeNames = { OBSERVED: "亲历", HEARD: "听闻", INFERRED: "推断", DECIDED: "决定" };
  const stateNames = {
    LIFECYCLE: "存续变化", RELATION_OPEN: "关系建立", RELATION_CLOSE: "关系终止",
    STATE_OVERRIDE: "状态修订", RESOURCE: "资源变化", CREATED: "创建", ACTIVE: "存续",
    TERMINATED: "终止", DESTROYED: "毁坏", CONSUMED: "耗尽", RETIRED: "退役",
    KNOWN: "已确定", VALUE: "赋值", UNRESOLVED: "尚未确定", ABSENT: "不存在",
    NONE: "无", NOT_APPLICABLE: "不适用",
  };
  const effects = { RELATION_TRANSITION: "关系变动", RELATION_SET: "关系设定", LIFECYCLE_SET: "实体存续变化",
    RESOURCE_MUTATION: "资源变化", RESOURCE_DELTA: "资源增减", RESOURCE_TRANSFER: "资源转移",
    TRANSFER: "转移", ADJUDICATION: "裁定", ENTITY_REGISTER: "实体登记",
    COGNITIVE_RECORD_ADD: "记录认知", COGNITION_UPDATE: "记录认知", EPISTEMIC_UPDATE: "记录认知" };
  const predicates = { possessed_by: "持有者", member_of: "所属势力", located_in: "所在地点", legal_owner: "所有者",
    custody: "保管方", contains: "包含项", controlled_by: "控制方", blocked_by: "阻碍来源", allied_with: "盟友",
    opposes: "对立方", trusts: "信任对象", mentored_by: "师承", partner_of: "伴侣", about: "涉及对象",
    reported_by: "传述者", governed_by: "适用规则", vital_state: "状态", ability_state: "能力状态",
    on_duty: "在岗状态", message_content_ref: "消息正文引用", attributed_reading_ref: "署名解读引用",
    message_authentic: "消息真伪" };
  const nameOf = (id, names) => names.get(id) ?? (id ? `实体 ${String(id).slice(0, 8)}` : "—");
  const namesOf = (subjects = []) => new Map([
    ...d.nodes.map((n) => [n.entityId ?? n.id, n.rawName ?? n.name]),
    ...subjects.map((subject) => [subject.entity_id, subject.name]),
  ]);
  const control = (title, action, value = "1") => `<button data-${action}="${esc(value)}">${title}</button>`;
  const notice = (status) => status.loading ? '<p role="status">正在查阅这个世界版本…</p>' :
    status.error ? `<p role="status" class="atlas-read-error">${esc(status.error)}</p>` : "";

  function sources(refs, fallback) {
    const items = [...new Map(refs.filter(Boolean).map((ref) => [JSON.stringify(ref), ref])).values()];
    const rows = items.map((ref) => {
      const artifact = ref.artifact_ref ?? ref.record_ref ?? ref.payload_ref;
      const id = ref.event_ref?.event_version_id ?? artifact?.artifact_revision_id ?? artifact?.artifact_id ??
        ref.plan_manifest_ref?.artifact_revision_id ?? ref.annotation_id;
      const span = ref.span;
      const label = ref.label || { EVENT: "已接受事件", ARTIFACT: "文档片段", PLAN: "规划版本", INLINE: "记录" }[ref.kind] || "记录";
      return `<li><strong>${esc(label)}</strong> ${id ? `<code title="${esc(id)}">${esc(id)}</code>` : ""}
        ${span ? `<small>${esc(span.kind ?? "片段")} ${esc(span.start ?? span.start_offset ?? "")}–${esc(span.end ?? span.end_offset ?? "")}</small>` : ""}</li>`;
    }).join("");
    return `<footer class="atlas-evidence"><h4>来源依据</h4>${rows ? `<ul>${rows}</ul>` : fallback ||
      "<p>当前记录没有附带可查阅的来源。</p>"}</footer>`;
  }

  const valueOf = (value, names) => {
    if (!value) return "";
    if (value.entity_id != null) return nameOf(value.entity_id, names);
    if ("value" in value) return typeof value.value === "object" ? JSON.stringify(value.value) : String(value.value);
    return typeof value === "object" ? JSON.stringify(value) : String(value);
  };

  function effectText(effect, names) {
    const id = effect.entity?.entity_id ?? effect.entity_id ?? effect.subject_id ?? effect.account_id;
    const who = effect.entity?.name ?? (id ? nameOf(id, names) : "");
    if (effect.kind === "ENTITY_REGISTER") return `登记实体「${who}」`;
    if (effect.kind === "LIFECYCLE_SET") return `${who}的存续状态变为${stateNames[effect.lifecycle] ?? effect.lifecycle}`;
    if (effect.kind === "RESOURCE_DELTA") {
      return `${who}的${nameOf(effect.resource_id, names)}变动 ${effect.quantity} ${effect.unit}`.trim();
    }
    if (!effect.predicate) return [who, effects[effect.kind] ?? "已记录变化"].filter(Boolean).join(" · ");
    const field = predicates[effect.predicate] ?? effect.predicate;
    const raw = effect.object_value?.value;
    const value = effect.object_id ? nameOf(effect.object_id, names) :
      typeof raw === "boolean" ? (raw ? "是" : "否") : valueOf(effect.object_value, names);
    if (effect.operation === "CLOSE") return `${who}的${field}记录终止${value ? `（${value}）` : ""}`;
    if (value) return `${who}的${field}${effect.operation === "OPEN" ? "记为" : "更新为"}「${value}」`;
    return `${who}的${field}变为${stateNames[effect.value_status] ?? "未记载"}`;
  }

  function eventOption(entry, formatTime) {
    const entity = d.nodes[entry.subject];
    const fact = entry.rawSummary?.match(/^已接受事件；效果类型：(.*)$/);
    const label = fact ? fact[1].split(",").map((kind) => effects[kind] ?? "已记录变化").join("、") :
      entry.rawSummary || entry.summary || entry.title;
    const summary = label?.length > 48 ? label.slice(0, 47) + "…" : label;
    return [formatTime?.(entry), entity?.rawName, summary].filter(Boolean).join(" · ");
  }

  function eventContent(entry, status, filter, formatTime, group = [], links = "") {
    if (!entry) return '<div class="atlas-empty"><h2>事件详情</h2><p>从时间线或记录索引选一条记录，也可以拖动标尺去其他故事时点。</p></div>';
    const groupList = group.length > 1 ? `<div class="atlas-event-cluster"><label for="atlas-cluster">邻近记录（${group.length}）</label>
      <select id="atlas-cluster">${group.map((row, index) => `<option value="${esc(row.id)}"${row.id === entry.id ? " selected" : ""}>
        ${index + 1}. ${esc(eventOption(row, formatTime))}</option>`).join("")}</select></div>` : "";
    if (!entry.plane) {
      const same = d.events.filter((row) => row.lane === 1 && row.t === entry.t);
      return `<div class="atlas-event-head"><div><small>${formatTime(entry)}　·　${d.lanes[entry.lane]}</small>
        <h2>${esc(entry.title)}</h2></div>${links}</div><p>${esc(entry.summary)}</p>${groupList}
        <section class="atlas-cognition"><h3>角色认知</h3>${same.length ? same.map((row) =>
          `<table><caption>${esc(d.people[row.actor])}</caption><thead><tr><th>获知时点</th><th>认知内容</th></tr></thead>
          <tbody><tr><td>${formatTime(row)}</td><td>${esc(row.summary)}</td></tr></tbody></table>`).join("") :
          "<p>这条演示记录暂无关联的角色认知。</p>"}</section>
        ${sources([], `<p>${esc(entry.chapterTitle)} · ${esc(entry.version)} · 段落 ${esc(entry.anchor)}</p><blockquote>${esc(entry.quote)}</blockquote>`)}`;
    }
    const reply = status.data;
    const event = reply?.event, selection = reply?.cognition;
    const names = namesOf(reply?.subjects);
    const participants = (event?.participants ?? entry.subjectIds ?? []).map((person) => {
      const id = typeof person === "string" ? person : person.entity_id ?? person.actor_id ?? person.subject_id;
      const role = typeof person === "object" ? person.role : null;
      return id ? { name: nameOf(id, names), role } : null;
    }).filter(Boolean);
    const groups = reply?.cognitions_by_actor ?? [];
    const recorded = groups.flatMap((actor) => actor.entries.filter((row) => row.association === "RECORDED"));
    const authoredChanges = event?.effects ?? [];
    const firstChange = authoredChanges.length ? effectText(authoredChanges[0], names) : "";
    const actor = selection ? nameOf(selection.actor_id, names) : entry.actor !== null ? d.rawPeople?.[entry.actor] : null;
    const participant = participants[0]?.name;
    const category = event?.effects?.length ? event.summary : recorded.length ? "记录角色认知" : entry.rawTitle;
    const headline = entry.plane === "BELIEF" ? [actor, modeNames[selection?.epistemic_mode] ?? entry.rawTitle].filter(Boolean).join(" · ") :
      event?.title || (authoredChanges.length === 1 && firstChange.length <= 42 ? firstChange :
        [participant, category].filter(Boolean).join(" · "));
    const description = selection?.statement || event?.description ||
      (recorded.length === 1 && !firstChange ? `${nameOf(recorded[0].actor_id, names)}记录了这项认知：${recorded[0].statement}` : "") ||
      (event ? "" : entry.plane === "BELIEF" || !entry.source?.event_ref ? entry.rawSummary : "");
    const times = event?.occurrence_time;
    const when = entry.plane === "BELIEF" ? formatTime(entry) :
      times?.kind === "BOUNDED" ? `${at(times.earliest)} 至 ${at(times.latest)}` : times ? at(times) : formatTime(entry);
    const changes = authoredChanges
      .map((effect) => ({ text: effectText(effect, names), time: effect.at ? at(effect.at) : "" }))
      .filter(({ text, time }) => text !== headline || (time && time !== when))
      .map(({ text, time }) => `<li>${esc(text)}${time ? ` <small>（${esc(time)}）</small>` : ""}</li>`).join("");
    const cognition = groups.filter((actor) => !filter || actor.actor_id === filter).map((actor) => {
      const who = actor.actor_name ?? nameOf(actor.actor_id, names);
      return `<table><caption>${esc(who)}</caption>
        <thead><tr><th scope="col">获知时点</th><th scope="col">方式</th><th scope="col">认知内容</th><th scope="col">关联</th></tr></thead>
        <tbody>${actor.entries.map((record) => `<tr><td>${at(record.acquired_at)}</td>
          <td>${esc(modeNames[record.epistemic_mode] || record.record_kind || "记录")}</td><td>${esc(record.statement)}</td>
          <td>${record.association === "EVIDENCE" ? "引用此事件" : "此事件写入"}</td></tr>`).join("")}</tbody></table>`;
    }).join("");
    const filterMenu = groups.length ? `<label>按角色筛选 <select id="cognition-actor"><option value="">所有角色</option>
      ${groups.map((actor) => `<option value="${esc(actor.actor_id)}"${filter === actor.actor_id ? " selected" : ""}>
      ${esc(actor.actor_name ?? nameOf(actor.actor_id, names))}</option>`).join("")}</select></label>` : "";
    const refs = [...(event?.source_refs ?? []), ...(selection?.evidence_refs ?? []), ...(entry.evidenceRefs ?? []),
      ...groups.flatMap((actor) => actor.entries.flatMap((row) => row.evidence_refs ?? []))];
    if (entry.source?.event_ref) refs.push(entry.source);
    return `<div class="atlas-event-content"><div class="atlas-event-head"><div><small>${esc(when)}　·　${d.lanes[entry.lane]}</small>
      <h2>${esc(headline)}</h2></div>${links}</div>
      ${description && description !== headline ? `<p class="event-description">${esc(description)}</p>` : ""}
      ${changes ? `<h3>${selection ? "来源事件涉及的变化" : "发生的变化"}</h3><ul class="event-changes">${changes}</ul>` : ""}
      ${groupList}
      ${participants.length ? `<h3>涉及实体</h3><div class="atlas-participants">${participants.map(({ name, role }) =>
        `<span>${esc(name)}${role ? " · " + esc(role) : ""}</span>`).join("")}</div>` : ""}
      <section class="atlas-cognition"><header><h3>角色认知</h3>${filterMenu}</header>${notice(status)}
      ${cognition || (reply ? "<p>当前权限范围内暂无与此事件关联的角色认知。</p>" : "")}
      ${reply?.next_cursor != null ? control("载入更多认知", "cognition-more") : ""}</section>
      ${sources(refs)}</div>`;
  }

  function stateLabel(entry, names) {
    if (entry.summary) return entry.summary;
    if (entry.relation) {
      const r = entry.relation;
      const subject = nameOf(r.subject_id, names);
      const object = valueOf(r.object_value, names);
      return `${subject} · ${predicates[r.predicate] ?? r.predicate}${object ? " · " + object : ""}`;
    }
    const lifecycle = typeof entry.lifecycle === "string" ? entry.lifecycle : entry.lifecycle?.status;
    if (lifecycle) return stateNames[lifecycle] ?? lifecycle;
    if (entry.kind === "RESOURCE") return [nameOf(entry.resource_id, names), entry.quantity, entry.unit].filter((x) => x != null).join(" ");
    return [entry.predicate, stateNames[entry.value_status] ?? entry.value_status, valueOf(entry.object_value ?? entry.value, names)].filter(Boolean).join(" · ");
  }

  function entityTrack(entries, current) {
    const flags = new Map();
    for (const entry of entries) {
      const p = point(entry.story_time);
      if (!Number.isSafeInteger(p?.tick)) continue;
      const key = keyAt(p);
      const flag = flags.get(key) ?? { p: { tick: p.tick, phase: p.phase ?? 0 }, count: 0 };
      flag.count++;
      flags.set(key, flag);
    }
    const moments = [...flags.values()].sort((a, b) => compare(a.p, b.p));
    if (!moments.length) return "<p>暂无可定位的状态时点。</p>";
    const selected = moments.reduce((last, item) => current && compare(item.p, current) <= 0 ? item : last, null);
    const first = moments[0].p.tick, last = moments.at(-1).p.tick;
    const locator = selected ? moments.indexOf(selected) : 0;
    const markerPosition = (position) => {
      if (last === first) return 100 * position / Math.max(1, moments.length - 1);
      return 0.92 * (100 * (moments[position].p.tick - first) / (last - first)) +
        0.08 * (100 * position / Math.max(1, moments.length - 1));
    };
    return `<div class="entity-track" aria-label="实体状态时间线"><div class="entity-track-ruler" aria-hidden="true"></div>
      <div class="entity-track-labels"><span>${at(moments[0].p)}</span><output>${selected ? at(selected.p) : "该时点早于现有记录"}</output><span>${at(moments.at(-1).p)}</span></div>
      <div class="entity-track-markers">${moments.map(({ p, count }, index) => `<button type="button" aria-label="${at(p)}，${count} 项变化"
        class="entity-marker" style="--marker:${markerPosition(index).toFixed(3)}%" data-entity-point="${keyAt(p)}"
        ${selected?.p === p ? 'data-current-state' : ''} aria-pressed="${Boolean(current && compare(p, current) === 0)}"></button>`).join("")}</div>
      <input id="entity-time" type="range" min="0" max="${moments.length - 1}" value="${locator}" step="1" aria-label="沿实体记录时点查阅"
        aria-valuetext="${at(moments[locator].p)}" data-points="${moments.map(({ p }) => keyAt(p)).join(",")}"${moments.length < 2 ? " disabled" : ""}>
    </div>`;
  }

  function entityContent(node, status, current, network, edition, worldHistory = true, temporalNavigation = "") {
    const response = status.data;
    const entity = response?.entity;
    const entries = response?.entries ?? [];
    const names = namesOf(response?.subjects);
    const active = new Map();
    const availableThrough = point(entries.at(-1)?.story_time);
    const coversCurrent = current && response && (response.next_cursor == null || (availableThrough && compare(availableThrough, current) > 0));
    if (coversCurrent) for (const entry of entries) {
      const p = point(entry.story_time);
      if (!p || compare(p, current) > 0) continue;
      if (entry.kind === "RELATION_OPEN" && entry.relation.subject_id === node.entityId) {
        active.delete("STATE_OVERRIDE/" + entry.relation.predicate);
      }
      if (entry.kind.startsWith("RELATION")) continue;
      const key = entry.kind === "RESOURCE" ? `${entry.kind}/${entry.account_id}/${entry.resource_id}/${entry.unit}` :
        entry.kind === "STATE_OVERRIDE" ? `${entry.kind}/${entry.predicate}` : entry.kind;
      if (!active.has(key) || compare(point(active.get(key).story_time), p) <= 0) active.set(key, entry);
    }
    const currentState = [...active.values()].map((item) =>
      `<li>${esc(stateNames[item.kind] ?? item.kind)} · ${esc(stateLabel(item, names))} <small>${at(item.story_time)}</small></li>`).join("");
    const rows = entries.map((entry) => {
      const p = point(entry.story_time);
      const when = Number.isSafeInteger(p?.tick) ? control(at(p), "entity-point", keyAt(p)) : "时点未明确";
      return `<tr><td>${when}</td><td>${esc(stateNames[entry.kind] ?? entry.kind)}</td>
        <td>${esc(stateLabel(entry, names))}${entry.evidence_refs?.length ?
          `<details><summary>查阅依据（${entry.evidence_refs.length}）</summary>${sources(entry.evidence_refs)}</details>` : ""}</td></tr>`;
    }).join("");
    return `<small>${d.kinds[node.kind]}　·　世界版本 ${edition}</small><h3>${node.name}</h3>
      ${entity?.description || node.note ? `<p>${esc(entity?.description || node.note)}</p>` : ""}
      ${entity?.created_at ? `<p>最早登记于 <strong>${at(entity.created_at)}</strong></p>` : ""}${notice(status)}
      <h4>故事时点 ${current ? at(current) : "—"}</h4>${entityTrack(entries, current)}
      <h4>此时点的实体状态</h4>${coversCurrent ? (currentState ? `<ul class="event-changes">${currentState}</ul>` :
        "<p>此时点暂无已收录的状态。</p>") : response?.next_cursor != null ?
        "<p>状态记录还未载入到这个时点。</p>" : ""}
      ${response?.next_cursor != null ? control("载入更多状态", "entity-more") : ""}
      <h4>此时点的关系</h4>${network}${temporalNavigation}
      ${rows ? `<h4>实体状态记录</h4><div class="atlas-table-scroll"><table><thead><tr><th scope="col">故事时点</th><th scope="col">变化</th><th scope="col">内容</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}
      ${worldHistory ? `<p>${control("查看世界历史版本", "show-world-versions")}</p>` : ""}${entity ? sources(entity.source_refs ?? []) : ""}`;
  }

  function previewEntity(node) {
    const related = new Map(d.related(node.id).map((entry) => [entry.id, entry]));
    const relations = [];
    for (const edge of d.edges) {
      const event = edge.source == null ? null : d.events[edge.source];
      if (!event || (edge.a !== node.id && edge.b !== node.id)) continue;
      related.set(event.id, event);
      const created = { tick: event.t, phase: 0 };
      relations.push({ kind: "RELATION_OPEN", story_time: created,
        relation: { kind: edge.kind, subject_id: edge.a, predicate: d.relations[edge.kind],
          object_value: { entity_id: edge.b }, valid_time: { start: created, end: null } } });
    }
    const entries = [...related.values()].map((entry) => ({
      kind: d.lanes[entry.lane], story_time: { tick: entry.t, phase: 0 }, summary: entry.summary,
    }));
    return { entity: { description: node.note }, relations: relations.map((entry) => entry.relation),
      entries: [...entries, ...relations].sort((a, b) => compare(a.story_time, b.story_time)) };
  }

  return { eventContent, eventOption, entityContent, notice, previewEntity };
})();
