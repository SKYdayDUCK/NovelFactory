"use strict";

window.LivePages = (() => {
  const names = {
    overview: "作品总览",
    manuscript: "稿件与审核",
    queue: "调度台",
  };
  const states = {
    READY: "就绪", RUNNING: "运行中", IDLE: "空闲",
    WAITING: "等待依赖", BLOCKED: "受阻", WAITING_REVIEW: "等待审核",
    NEEDS_ATTENTION: "待处理", PAUSED: "已暂停", INTAKE_PAUSED: "暂停领取", FAILED: "失败",
    STALE: "已过期", CANCELLED: "已取消", CANCELED: "已取消",
    RESULT_STORED: "结果已保存", VALIDATING: "校验中", PROCESSING_RESULTS: "处理结果中",
    SUCCEEDED: "已完成", COMPLETED: "已完成",
  };
  const reasons = {
    RUNTIME_CAPACITY_LIMIT: "等待运行容量", DEPENDENCY_WAIT: "等待依赖任务",
    AUTHOR_DECISION_REQUIRED: "等待作者决定", REVIEW_REQUIRED: "等待审核",
    CALL_RECONCILIATION_REQUIRED: "调用结果待对账", WAIT_DEADLINE: "超过等待期限",
    PREREQUISITE_CLOSED: "前置任务已关闭", DEADLINE_EXCEEDED: "超出期限",
    UNSPECIFIED: "未记录具体原因",
  };
  const stages = {
    plan: ["规划", 0], reassessment: ["重新规划", 0], draft: ["写作", 2],
    epistemic: ["角色认知核对", 3], facts: ["事实核对", 3], review: ["审阅", 3],
    internal_verification: ["内部校验", 3], book_review: ["全书审读", 3],
    editorial: ["编辑处理", 3], frozen_editing: ["冻结修订", 4],
  };
  const fields = { scene_text: "正文", editor_note: "编辑备注", placement: "场景位置" };
  const worldFields = { premise: "作品前提", geography: "地理", history: "历史", factions: "势力",
    cultivation: "修炼体系", belief: "认知约定", outline: "提纲", editor_note: "编辑备注", resource_plan: "资源计划 JSON" };
  const draftTopic = "author.draft_submitted";
  const checkStates = { CLEAR: "核对通过", BLOCKED: "核对受阻" };
  const errors = {
    VIEW_DENIED: "当前连接没有读取或操作权限。",
    NOT_CONNECTED: "请先连接作品分支。",
    HEAD_CONFLICT: "世界版本已有变化。",
    DRAFT_VERSION_CONFLICT: "场景已有新修订。",
    WORLD_DRAFT_VERSION_CONFLICT: "世界草稿已有新修订。",
    DRAFT_WORLD_REVIEW_REQUIRED: "请先核对新的世界版本。",
    IMPORT_PREVIEW_CONFLICT: "来源、场次或世界版本已有变化。请重新预览。",
    IMPORT_CHECKPOINT_CONFLICT: "导入进度已有变化。请重新读取批次。",
    IMPORT_PLACEMENT_CONFLICT: "有目标场次已被占用。移开该场后可以接着导入。",
    IMPORT_WITHDRAW_UNAVAILABLE: "此批次当前无法撤回。",
    EXTRACTION_VERSION_CONFLICT: "这项设定候选已有人处理，请刷新批次。",
    PUBLICATION_EPOCH_CONFLICT: "这项渠道排期已有新版本。请重新读取。",
    PUBLICATION_VERSION_CONFLICT: "发表回执与这份定稿导出的内容不符。",
    REPLACEMENT_PREVIEW_CONFLICT: "有场次或来源已更新。请重新预览替换。",
    REPLACEMENT_ALREADY_UNDONE: "此替换批次已撤销。",
    STRUCTURE_PREVIEW_CONFLICT: "来源场景或批注已变化。请重新预览。",
    SCENE_HAS_DEPENDENCIES: "待合并场次仍被引用。请先处理依赖。",
    SCENE_PLACEMENT_CONFLICT: "新场次的位置已被占用。",
    RELEASE_INCOMPLETE: "整书仍有未冻结或未选入的规划卷。",
    CONTINUITY_CONFLICT: "所选定稿的卷序或退役记录与现行卷间审阅不一致。",
    RELEASE_SELECTION_CONFLICT: "定稿或终审清单已有变化。请核对现行版本。",
    READING_COVERAGE_INCOMPLETE: "审读报告须逐场提供阅读依据。",
    INVALID_EVIDENCE: "审读报告所引的原文或来源与清单不符。",
    GENRE_PROFILE_CONFLICT: "作品类型已有新版本。请重新读取后核对。",
    GENRE_FIELD_CONFLICT: "请先为冲突字段选择来源，或给同名字段改名。",
  };
  const pendingEdits = new Map();
  const pendingNotes = new Map();
  const time = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "short" });
  let targetScene = null;
  let worldEdit = null;
  let connectionEpoch = 0;
  let backupSession = null;

  const html = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]
  ));
  const short = (value) => value ? String(value).slice(0, 8) : "—";
  const refId = (ref) => ref?.artifact_revision_id;
  const asText = (value) => typeof value === "string" ? value : value == null ? "" : JSON.stringify(value, null, 2);
  const inputText = (value) => asText(value).replace(/\r\n?/g, "\n");
  const moment = (value) => {
    const date = new Date(value);
    return value && Number.isFinite(date.getTime()) ? time.format(date) : "—";
  };
  const textPanel = (text) => '<div class="compact">' + html(text) + "</div>";
  const prose = (text) => '<div style="white-space:pre-wrap;overflow-wrap:anywhere">' + html(text) + "</div>";
  const slot = (key, loading = "正在读取…") => '<div data-live-slot="' + key + '">' + textPanel(loading) + "</div>";
  const click = (label, action, data = "", classes = "", disabled = false, pressed = false) =>
    '<button type="button" class="' + classes + '" data-live-action="' + action + '" data-live-key="' +
    html(data) + '"' + (disabled ? " disabled" : "") +
    (pressed ? ' aria-current="true"' : "") + ">" + label + "</button>";
  const toolbar = (buttons) => '<div class="section toolbar">' + buttons + "</div>";
  const detailRows = (values) => pairs(values.map(([label, value]) => [label, html(value ?? "—")]));
  const statusTitle = (value) => states[value] || value || "未返回状态";
  const taskState = (task) => task.blocker_reason === "RUNTIME_CAPACITY_LIMIT"
    ? reasons.RUNTIME_CAPACITY_LIMIT : statusTitle(task.state);
  const stageTitle = (task) => stages[task.stage]?.[0] || task.task_kind || task.stage || "未标明类型";
  const errorText = (error) => {
    const code = error?.code || error?.message;
    return errors[code] || (error?.code ? "读取或提交失败（" + error.code + "）" :
      error?.message || "暂时无法完成请求。");
  };

  function ask(operation, input) {
    if (!window.NovelHost?.request) throw Object.assign(Error("NOT_CONNECTED"), { code: "NOT_CONNECTED" });
    return window.NovelHost.request(operation, input);
  }
  const active = (context) => context.root.isConnected && context.epoch === connectionEpoch;
  function content(context, name, value) {
    if (!active(context)) return;
    const target = context.root.querySelector('[data-live-slot="' + name + '"]');
    if (target) target.innerHTML = value;
  }
  function feedback(context, text) {
    const output = context.root.querySelector("[data-live-status]");
    if (output && active(context)) {
      output.hidden = !text;
      output.textContent = text;
    }
  }
  function focus(context, selector) {
    if (active(context)) context.root.querySelector(selector)?.focus({ preventScroll: true });
  }

  function screen(name) {
    endBackup(backupSession);
    if (!names[name]) return "";
    const refresh = click("刷新", "refresh");
    let markup;
    if (name === "overview") {
      markup = title("作品管理 / 当前分支", names[name], "查看世界版本、场景与生产进度。",
        btn("打开调度台 ↗", "queue", "attention-action")) +
        slot("stats") +
        grid(
          panel("生产阶段", slot("stages")) +
          panel("世界线概览", slot("world"), btn("打开世界线 ↗", "world", "link")) + genrePanel() +
          panel("章节与场景", slot("scenes"), btn("打开稿件 ↗", "manuscript", "link")),
          panel("当前阻塞", slot("blockers")) + panel("最近活动", slot("history") + slot("evidence", "")),
        );
    } else if (name === "manuscript") {
      markup = title("正文档案 / 当前分支", names[name], "沿章节查看场景草稿、历史修订和分支审核记录。", refresh) +
        (window.NovelHost?.current() ? '<form class="section toolbar" data-live-draft-search>' +
          '<label>搜索当前分支 <input type="search" name="keyword" maxlength="100" required></label>' +
          '<button type="submit">搜索</button></form>' + slot("draft-search", "") + replacementsPanel() +
          '<details class="section"><summary>收藏位置</summary>' + toolbar(click("读取收藏", "bookmark-list")) +
          slot("bookmarks", "") + "</details>" : "") +
        grid(
          panel("章节与场景", row("章节 / 场景", "现行版本", "记录", "hd") + slot("scenes") + importPanel()) +
          panel("版本历史", slot("versions", "选择一个场景。") + slot("comparison", "") + branchForkPanel()),
          panel("选中场景", slot("scene", "选择一个场景。")) +
          panel("规划、审稿与正文记录", toolbar('<label>记录类型　<select data-live-history-filter>' +
            '<option value="">全部记录</option><option value="planning.world_reviewed">设定审阅</option>' +
            '<option value="planning.selected">卷纲采纳</option><option value="narrative.scene_planned">章场规划</option>' +
            '<option value="author.draft_submitted">稿件修订</option><option value="author.branch_scene_adopted">分支转稿</option>' +
            '<option value="narrative.accepted">采纳正文</option><option value="editorial.review_submitted">审稿报告</option>' +
            '<option value="continuity.reviewed">卷间审阅</option><option value="continuity.published">卷间采纳</option>' +
            '<option value="release.frozen">冻结定稿</option><option value="story.external_completion.decided">全书独审判定</option>' +
            '</select></label>') + slot("history") + slot("evidence", "")) +
          publicationPanel(),
        );
    } else {
      markup = title("生产控制 / 任务队列", names[name], "查看任务状态、受阻原因和已登记的生产记录。", refresh) +
        grid(
          panel("任务队列", row("任务 / 更新时间", "状态", "处理角色", "hd") + slot("tasks"), slot("queue-state", "")) +
          panel("最近生产记录", slot("history") + slot("evidence", "")),
          panel("任务详情", slot("task", "选择一个任务。")) + panel("调度摘要", slot("summary") +
            slot("queue-intake", "") + resumePanel()) + completionPanel() + planPanel() + backupPanel(),
        );
    }
    return '<div data-live-page="' + name + '">' +
      '<p class="compact" role="status" aria-atomic="true" data-live-status hidden></p>' + markup + "</div>";
  }

  function resumePanel() {
    if (!window.NovelHost?.current()) return "";
    return '<details class="in"><summary>恢复当前分支调度</summary><form data-live-resume>' +
      '<label>调度凭据<input name="token" type="password" minlength="16" maxlength="256" autocomplete="off" required></label>' +
      toolbar('<button class="primary" type="submit">确认恢复</button>') + '</form>' + slot("resume-result", "仅执行当前作品分支的调度恢复。") + '</details>';
  }

  const genreAxes = { primary: "主类型", secondary: "次类型", subgenres: "子类型", forms: "叙事形式",
    media: "媒介", audiences: "目标读者", styles: "风格", content_notes: "内容提醒" };

  function genrePanel() {
    return window.NovelHost?.current() ? panel("作品类型", toolbar(click("读取类型配置", "genre-read")) +
      slot("genre", "")) : "";
  }

  async function readGenre(context) {
    const base = await ask("world.genreRead", {});
    if (!active(context)) return;
    context.genre = { base, custom: {}, choices: {}, history: new Map(), cursor: null };
    const { profile, templates } = base;
    const classified = Object.entries(genreAxes).map(([key, label]) => [label, [profile.classification[key]].flat().filter(Boolean).join("、") || "—"]);
    const grouped = Object.groupBy(templates, (item) => item.template_id);
    const selected = new Map(profile.templates.map((item) => [item.template_id, item.version]));
    const axes = Object.entries(genreAxes).map(([key, label]) => {
      const value = profile.classification[key];
      const control = key === "primary" ? `<input name="${key}" value="${html(value)}" maxlength="48">` :
        `<textarea name="${key}" rows="1" maxlength="587">${html(value.join("\n"))}</textarea>`;
      return `<label>${label}${control}</label>`;
    }).join("");
    const templateFields = Object.entries(grouped).map(([id, versions]) =>
      `<label>${html(versions[0].title)}<select data-genre-template="${html(id)}"><option value="">未选用</option>` +
      versions.map(({ version }) => `<option value="${version}"${selected.get(id) === version ? " selected" : ""}>v${version}</option>`).join("") +
      "</select></label>").join("");
    const edit = base.can_submit ? `<details class="in"><summary>编辑分类和组合模板</summary>
      <form data-live-genre-form>${textPanel("各分类中每行填写一项。")}<div class="section">${axes}</div>
        <fieldset class="section"><legend>采用的模板版本</legend>${templateFields}</fieldset>
        ${slot("genre-fields", "")}
        <label>新自定义字段名称<input name="custom_label" maxlength="48"></label>
        ${toolbar(click("添加字段", "genre-add") + '<button type="submit">预览差异</button>')}
      </form>
      ${toolbar(click("读取版本历史", "genre-history"))}
      <label>回滚到旧配置<select data-genre-history><option value="">请选择版本</option>
        ${base.current_ref ? '<option value="initial">首次配置前</option>' : ""}</select></label>
      ${toolbar(click("预览回滚", "genre-restore"))}</details>` : "";
    content(context, "genre", detailRows(classified) + genreChecks(base, profile) +
      (!base.can_submit ? prose(Object.values(profile.fields).map((field) => `${field.label}　${field.value}`).join("\n")) : "") +
      edit + slot("genre-preview", ""));
    if (base.can_submit) drawGenreFields(context, profile);
  }

  function genreChecks(base, profile) {
    const active = base.templates.filter((template) => profile.templates.some((ref) =>
      ref.template_id === template.template_id && ref.version === template.version));
    return active.length ? `<details class="in"><summary>采用的模板与核查清单</summary>${active.map((template) =>
      `<h4>${html(template.title)} · v${template.version}</h4><ul>${template.checks.map((check) =>
        `<li>${html(check)}</li>`).join("")}</ul>`).join("")}</details>` : "";
  }

  function drawGenreFields(context, profile, change = {}) {
    const { base, custom } = context.genre;
    const added = Object.fromEntries(Object.entries(custom).map(([key, label]) => [key, { label, value: "" }]));
    const fields = { ...base.profile.fields, ...added, ...profile.fields };
    content(context, "genre-fields", Object.entries(fields).map(([key, field]) => {
      const original = base.profile.fields[key];
      const toggle = original ? original.source ? "detach" : "remove" : "";
      const label = toggle === "detach" ? "与模板脱钩" : "移除自定义字段";
      const customName = !field.source ? `<label>自定义字段名称
        <input data-genre-custom-label="${html(key)}" maxlength="48" value="${html(change.custom_fields?.[key] ?? field.label)}"></label>` : "";
      return `<section class="section">${customName}<label>${html(field.label)}
        <textarea data-genre-value="${html(key)}" rows="2" maxlength="1000">\n${html(change.values?.[key] ?? field.value)}</textarea></label>
        ${field.prompt ? `<div class="compact">${html(field.prompt)}</div>` : ""}
        ${toggle ? `<label><input type="checkbox" data-genre-${toggle}="${html(key)}"${change[toggle]?.includes(key) ? " checked" : ""}>${label}</label>` : ""}
        ${Object.hasOwn(custom, key) ? click("取消添加", "genre-remove-custom", key, "link") : ""}</section>`;
    }).join(""));
  }

  function genreChange(context) {
    const { base, custom } = context.genre;
    const form = context.root.querySelector("[data-live-genre-form]");
    const classification = Object.fromEntries(Object.keys(genreAxes).map((key) => [key, key === "primary" ?
      form.elements[key].value.trim() || null : [...new Set(form.elements[key].value.split("\n").map((value) => value.trim()).filter(Boolean))]]));
    const templateValues = new Map([...form.querySelectorAll("[data-genre-template]")].filter((select) => select.value)
      .map((select) => [select.dataset.genreTemplate, Number(select.value)]));
    const order = new Set([...base.profile.templates.map((ref) => ref.template_id), ...templateValues.keys()]);
    const templates = [...order].filter((id) => templateValues.has(id))
      .map((template_id) => ({ template_id, version: templateValues.get(template_id) }));
    const choices = { ...context.genre.choices };
    for (const select of context.root.querySelectorAll("[data-genre-choice]")) {
      if (select.value) choices[select.dataset.genreChoice] = select.value;
      else delete choices[select.dataset.genreChoice];
    }
    const checked = (action) => [...form.querySelectorAll(`[data-genre-${action}]:checked`)].map((item) => item.getAttribute(`data-genre-${action}`));
    const remove = checked("remove");
    const values = Object.fromEntries([...form.querySelectorAll("[data-genre-value]")].map((item) => [item.dataset.genreValue, item.value])
      .filter(([key, value]) => !remove.includes(key) && value !== inputText(base.profile.fields[key]?.value)));
    const detach = checked("detach");
    const custom_fields = Object.fromEntries([...form.querySelectorAll("[data-genre-custom-label]")]
      .map((item) => [item.dataset.genreCustomLabel, item.value.trim()]).filter(([key, label]) =>
        !remove.includes(key) && (Object.hasOwn(custom, key) || label !== base.profile.fields[key]?.label) &&
        (!base.profile.fields[key]?.source || detach.includes(key))));
    return { kind: "edit", classification, templates, custom_fields, choices, values, detach, remove };
  }

  async function previewGenre(context, change) {
    const { base } = context.genre;
    const input = { world_ref: base.world_ref, expected_ref: base.current_ref, change };
    const preview = await ask("world.genrePreview", input);
    if (!active(context)) return;
    const conflicts = Object.entries(preview.conflicts);
    const pendingFields = Object.fromEntries(conflicts.map(([key, options]) => [key, {
      label: options.map((item) => item.label).join(" / "), source: options[0].source,
      value: base.profile.fields[key]?.value || "", prompt: "",
    }]));
    const display = { ...preview.profile, fields: { ...preview.profile.fields, ...pendingFields } };
    context.genre.preview = { input, hash: preview.preview_sha256, profile: display };
    if (change.kind === "edit") {
      context.genre.choices = change.choices;
      drawGenreFields(context, display, change);
    }
    const blocked = conflicts.length || preview.label_conflicts.length;
    const conflictFields = conflicts.map(([key, fields]) => `<label>选择字段来源<select data-genre-choice="${html(key)}">
      <option value="">请选择</option>${fields.map((field) => {
        const source = base.templates.find((item) => item.template_id === field.source.template_id && item.version === field.source.version);
        return `<option value="${html(source.template_id)}">${html(source.title)} v${source.version} · ${html(field.label)}</option>`;
      }).join("")}</select></label>`).join("");
    const duplicateLabels = preview.label_conflicts.map((group) =>
      textPanel("字段同名　" + group.map((item) => item.label).join("、") + "。请修改自定义字段的名称。")).join("");
    const resultFields = preview.changes.fields.map(({ before, after }) => [before?.label || after?.label,
      (!before ? "新增" : !after ? "移除" : before.source && !after.source ? "转为自定义" : "调整") +
      (before && after && before.label !== after.label ? " · " + after.label : "")]);
    const changes = Object.values(preview.changes).some((value) => Array.isArray(value) ? value.length : value);
    const labels = preview.changes.classification.map((key) => genreAxes[key]);
    content(context, "genre-preview", '<section class="in"><h4>版本差异</h4>' +
      (preview.changes.templates ? textPanel("模板版本组合将更新。") : "") +
      (labels.length ? textPanel("调整分类维度　" + labels.join("、")) : "") + detailRows(resultFields) +
      conflictFields + duplicateLabels + genreChecks(base, preview.profile) +
      (blocked ? textPanel("解决冲突后重新预览。") : changes ?
        toolbar(click(change.kind === "restore" ? "确认回滚" : "保存配置", "genre-apply", "", "primary")) : textPanel("当前配置没有变化。")) + "</section>");
    if (!blocked && change.kind === "edit") context.genre.formSignature = JSON.stringify(genreChange(context));
  }

  async function genreHistory(context) {
    const state = context.genre;
    if (!state) return;
    const { entries, next_cursor } = await ask("world.history", { topic: "author.genre_profile_saved", limit: 25,
      ...(state.cursor ? { cursor: state.cursor } : {}) });
    if (!active(context)) return;
    const select = context.root.querySelector("[data-genre-history]");
    for (const entry of entries) {
      const id = refId(entry.revision_ref);
      if (!id || id === refId(state.base.current_ref) || state.history.has(id)) continue;
      state.history.set(id, entry.revision_ref);
      select.add(new Option(`${moment(entry.created_at)} · ${short(id)}`, id));
    }
    state.cursor = next_cursor;
    context.root.querySelector('[data-live-action="genre-history"]').textContent = next_cursor ? "读取下一页" : "刷新版本历史";
    if (!state.history.size) feedback(context, "暂无早期类型配置。");
  }

  async function applyGenre(context) {
    const { preview, formSignature } = context.genre;
    const { input, hash } = preview;
    if (input.change.kind === "edit" && formSignature !== JSON.stringify(genreChange(context))) {
      throw Error("表单已修改，请重新预览。");
    }
    if (input.change.kind === "restore" && (refId(input.change.revision_ref) || "initial") !==
        context.root.querySelector("[data-genre-history]").value) throw Error("回滚目标已修改，请重新预览。");
    const args = { ...input, preview_sha256: hash };
    await ask("world.genreApply", { ...args, idempotency_key: actionRequestKey(context, args) });
    await readGenre(context);
    feedback(context, input.change.kind === "restore" ? "已回滚模板配置，并保留作者字段。" : "作品类型配置已保存。");
    await readHistory(context);
  }

  const completionTopics = {
    release: "release.frozen", continuity: "continuity.published", assignment: "story.external_completion.assigned",
  };
  const completionToken = '<label>正史审批凭据<input name="token" type="password" ' +
    'minlength="16" maxlength="256" autocomplete="off" required></label>';

  function completionPanel() {
    if (!window.NovelHost?.current()) return "";
    const picker = (kind, label) => `<label>${label}<select name="${kind}">
      <option value="">请选择</option></select></label>`;
    return panel("整书终审", `<details class="in"><summary>分派独立终审</summary>
      <form data-live-completion-prepare>
        <p>采用经审阅的整书卷序，或按阅读顺序选入全部定稿卷。</p>
        ${picker("continuity", "经审阅的卷序")}
        ${toolbar(click("读取卷序", "completion-load", "continuity"))}
        ${picker("release", "冻结定稿卷")}
        ${toolbar(click("读取定稿卷", "completion-load", "release") + click("加入卷序", "completion-add"))}
        ${slot("completion-order", "")}
        ${completionToken}${toolbar('<button type="submit">生成审读清单</button>')}
      </form>
      ${slot("completion-assignment", "")}</details>
      <details class="in"><summary>导入独立评审原件</summary>
        <form data-live-completion-decide>
          ${picker("assignment", "审读清单")}
          ${toolbar(click("读取已分派清单", "completion-load", "assignment") +
            click("下载所选清单", "completion-export", "selected"))}
          <label>独立评审者<input name="reviewer" maxlength="80" required></label>
          <label>原始回复文件<input name="report" type="file" accept=".json,.txt,.md" required></label>
          ${completionToken}${toolbar('<button type="submit">核验并登记终审</button>')}
        </form>${slot("completion-receipt", "")}</details>`);
  }

  function completionChoices(context, kind) {
    context.completion ??= { choices: {}, order: [], requests: {} };
    return context.completion.choices[kind] ??= { entries: new Map(), cursor: null };
  }

  function addCompletionChoice(context, kind, entry, title) {
    const state = completionChoices(context, kind);
    const id = refId(entry.revision_ref);
    if (state.entries.has(id)) return;
    state.entries.set(id, { ...entry, title });
    context.root.querySelector(`select[name="${kind}"]`).add(new Option(title, id));
  }

  async function loadCompletionChoices(context, kind, more = false) {
    const state = completionChoices(context, kind);
    const input = { section: "MANUSCRIPT", topic: completionTopics[kind], limit: 24 };
    if (kind === "release") input.scope = "CANON_LINEAGE";
    if (more && state.cursor) input.cursor = state.cursor;
    const { entries, next_cursor } = await ask("world.history", input);
    if (!active(context)) return;
    for (const entry of entries) {
      if (!entry.can_read_evidence) continue;
      const count = kind === "continuity" && entry.volume_count ? ` · ${entry.volume_count} 卷` : "";
      addCompletionChoice(context, kind, entry, `${moment(entry.created_at)}${count} · ${short(refId(entry.revision_ref))}`);
    }
    state.cursor = next_cursor;
    const button = context.root.querySelector(`[data-live-action="completion-load"][data-live-key="${kind}"]`);
    if (button) {
      button.dataset.next = next_cursor ? "yes" : "";
      button.textContent = next_cursor ? "读取下一页" : "刷新列表";
    }
    if (!state.entries.size) feedback(context, "没有可查阅的匹配记录。");
  }

  function drawCompletionOrder(context) {
    const releases = completionChoices(context, "release").entries;
    const order = context.completion.order;
    content(context, "completion-order", order.length ? '<ol class="in">' + order.map((id, index) =>
      `<li>${html(releases.get(id).title)} ${index > 0 ? click("上移", "completion-up", id, "link") : ""}
        ${index + 1 < order.length ? click("下移", "completion-down", id, "link") : ""}
        ${click("移除", "completion-remove", id, "link")}</li>`).join("") + "</ol>" : "");
  }

  function changeCompletionOrder(context, action, id) {
    const form = context.root.querySelector("[data-live-completion-prepare]");
    const releases = completionChoices(context, "release").entries;
    const order = context.completion.order;
    if (action === "completion-add") {
      id = form.elements.release.value;
      if (!releases.has(id) || order.includes(id)) return;
      if (order.length === 100) throw Error("每次终审最多选择 100 卷。");
      form.elements.continuity.value = "";
      order.push(id);
    } else {
      const index = order.indexOf(id);
      const next = index + (action === "completion-up" ? -1 : 1);
      if (index < 0) return;
      if (action === "completion-remove") order.splice(index, 1);
      else if (next >= 0 && next < order.length) [order[index], order[next]] = [order[next], order[index]];
    }
    drawCompletionOrder(context);
  }

  async function completionRequest(context, operation, input, token, report) {
    const digest = async (value) => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", value)),
      (byte) => byte.toString(16).padStart(2, "0")).join("");
    const reportHash = report ? await digest(report) : null;
    const { world_ref, ...selection } = input;
    const signature = await digest(new TextEncoder().encode(JSON.stringify([selection, reportHash])));
    const { requests } = context.completion;
    const store = `nf.completion.${operation}.${world_ref.work_id}.${world_ref.branch_id}`;
    let saved = requests[operation];
    try { saved ||= JSON.parse(localStorage.getItem(store)); } catch { /* session fallback */ }
    const pending = saved?.signature === signature ? saved : { signature, world_ref, key: crypto.randomUUID() };
    requests[operation] = pending;
    try { localStorage.setItem(store, JSON.stringify(pending)); } catch { /* session fallback */ }
    const clear = () => {
      delete requests[operation];
      try { localStorage.removeItem(store); } catch { /* session fallback */ }
    };
    const payload = { ...selection, world_ref: pending.world_ref, token, idempotency_key: pending.key };
    if (report) {
      const chunks = [];
      for (let offset = 0; offset < report.length; offset += 24576) {
        chunks.push(btoa(String.fromCharCode(...report.subarray(offset, offset + 24576))));
      }
      payload.report_base64 = chunks.join("");
    }
    if (!active(context)) return;
    try {
      const result = await ask(operation, payload);
      clear();
      return result;
    } catch (error) {
      if (["HEAD_CONFLICT", "CONTINUITY_CONFLICT", "RELEASE_SELECTION_CONFLICT", "RELEASE_INCOMPLETE"].includes(error.code)) clear();
      throw error;
    }
  }

  async function prepareCompletion(context, form, token) {
    const { world_ref } = await ask("world.read", {});
    const selected = completionChoices(context, "continuity").entries.get(form.elements.continuity.value);
    const releases = completionChoices(context, "release").entries;
    const input = { world_ref, release_refs: context.completion.order.map((id) => releases.get(id).revision_ref), summary_only: true };
    if (selected) {
      const evidence = await ask("world.evidence", { event_id: selected.event_id });
      input.continuity_ref = selected.revision_ref;
      input.release_refs = evidence.content.release_refs;
    }
    if (!input.release_refs.length) throw Error("请选择经审阅的卷序，或加入冻结定稿卷。");
    const assignment = await completionRequest(context, "production.completionPrepare", input, token);
    if (!active(context) || !assignment) return;
    context.completion.assignment = assignment;
    addCompletionChoice(context, "assignment", { revision_ref: assignment.assignment_ref,
      world_ref: assignment.world_ref, event_id: assignment.event_id },
      `${moment(assignment.recorded_at)} · ${short(assignment.assignment_id)}`);
    context.root.querySelector('select[name="assignment"]').value = refId(assignment.assignment_ref);
    content(context, "completion-assignment", detailRows([["定稿卷数", assignment.volume_count],
      ["审读章场数", assignment.scene_count], ["整书校验值", assignment.edition_sha256]]) +
      toolbar(click("下载审读清单", "completion-export", "", "primary")));
    feedback(context, "终审清单已登记，可以交给独立评审者。");
  }

  async function decideCompletion(context, form, token) {
    const { assignment, reviewer, report } = form.elements;
    const entry = completionChoices(context, "assignment").entries.get(assignment.value);
    if (!entry) throw Error("请先选择历史或刚生成的审读清单。");
    const file = report.files[0];
    if (!file?.size || file.size > 16 * 1024 * 1024) throw Error("请选择不超过 16 MiB 的原始评审回复。");
    const input = { world_ref: entry.world_ref, assignment_ref: entry.revision_ref, reviewer: reviewer.value.trim() };
    const receipt = await completionRequest(context, "production.completionDecide", input, token,
      new Uint8Array(await file.arrayBuffer()));
    if (!active(context) || !receipt) return;
    report.value = "";
    content(context, "completion-receipt", detailRows([["裁决版本", refId(receipt.decision_ref)],
      ["审读证据", refId(receipt.review_ref)], ["整书校验值", receipt.edition_sha256]]));
    feedback(context, "原始审读和终审裁决已登记。");
    await readHistory(context);
  }

  async function exportCompletion(context, selected) {
    const id = selected ? context.root.querySelector('select[name="assignment"]').value :
      refId(context.completion?.assignment?.assignment_ref);
    const entry = completionChoices(context, "assignment").entries.get(id);
    if (!entry?.event_id) throw Error("请先读取并选择一份审读清单。");
    const input = { event_id: entry.event_id, view: "assignment_manifest", limit: 500 };
    let manifest;
    do {
      const { content: { manifest: page, next_offset } } = await ask("world.evidence", input);
      if (!active(context)) return;
      if (!manifest) manifest = page;
      else {
        manifest.edition.passages.push(...page.edition.passages);
        manifest.edition.commitments.push(...page.edition.commitments);
      }
      input.offset = next_offset;
      if (next_offset !== null) feedback(context, `已读取 ${next_offset} 项审读依据。`);
    } while (input.offset !== null);
    download(asText(manifest), `NF-终审-${manifest.assignment_id}.json`, "application/json");
    feedback(context, "已发起下载审读清单。");
  }

  const backupOperations = { CREATE: "在线备份", VERIFY: "备份校验", RESTORE: "隔离恢复",
    CATALOG: "作品与系列清单", PREVIEW: "恢复预检", RESTORE_SELECTION: "选择性恢复" };
  const backupActions = { CREATE: "创建在线备份", VERIFY: "校验已完成备份", RESTORE: "恢复到隔离目标",
    CATALOG: "读取作品与系列", PREVIEW: "预检选定范围", RESTORE_SELECTION: "恢复已预检范围" };
  const backupStates = { RUNNING: "运行中", COMPLETE: "已完成", FAILED: "失败", INTERRUPTED: "已中断" };
  const backupResults = [["object_count", "对象数"], ["table_count", "数据表数"],
    ["tables_verified", "已校验数据表"], ["fenced_tasks", "已更新代际的任务数"]];
  const backupTitle = (job) => (backupOperations[job.operation] || job.operation) + " · " +
    (backupStates[job.status] || job.status);
  const restoreConflicts = {
    RESTORE_TARGET_NOT_EMPTY: "隔离目标已有数据。请使用新的空数据库。",
    DATABASE_VERSION_UNSUPPORTED: "隔离目标需要 PostgreSQL 17。",
    RESTORE_SCOPE_CONFLICT: "部分记录依赖当前范围之外的数据。",
  };
  const backupCurrent = (context, state, seq) =>
    active(context) && context.backup === state && Boolean(state.token) && state.seq === seq;

  function backupPanel() {
    if (!window.NovelHost?.current()) return "";
    return panel("工作区备份", `<div data-live-backup>
      <form class="section toolbar" data-live-backup-auth>
        <label>备份操作员凭据<input name="token" type="password" autocomplete="off" required></label>
        <button type="submit">读取备份记录</button>
      </form>${slot("backup", "")}</div>`);
  }

  function backupDetail(job) {
    const rows = [["回执", job.job_id], ["作业", backupTitle(job)], ["来源备份", short(job.backup_job_id)],
      ["尝试次数", job.attempt], ["排队", moment(job.queued_at)], ["开始", moment(job.started_at)],
      ["结束", moment(job.finished_at)]];
    if (job.error_code) rows.push(["错误代码", job.error_code]);
    if (job.status === "COMPLETE") {
      for (const [key, label] of backupResults) {
        if (job.result?.[key] != null) rows.push([label, asText(job.result[key])]);
      }
      if (job.result?.snapshot_equal_before_fencing) rows.push(["恢复前比对", "快照一致"]);
      if (job.result?.work_ids) rows.push(["恢复作品数", job.result.work_ids.length]);
    }
    return rows;
  }

  const matchingBackupJob = (state, archive, operation) => state.jobs.find((job) =>
    job.operation === operation && job.backup_job_id === archive && job.status === "COMPLETE");
  const backupScope = (state, archive) => state.scopes.get(archive) ?? { work_ids: [], series_ids: [] };
  const previewFor = (state, archive) => {
    const scope = backupScope(state, archive);
    return state.jobs.find((job) => job.operation === "PREVIEW" && job.backup_job_id === archive &&
      job.status === "COMPLETE" && Object.keys(scope).every((key) => job.result.selection[key].join() === scope[key].join()));
  };

  function selectionBackupPanel(state, archive, start, open) {
    if (!state.restore || !archive) return "";
    const catalog = matchingBackupJob(state, archive, "CATALOG")?.result;
    const scope = backupScope(state, archive);
    const preview = previewFor(state, archive)?.result;
    const options = (rows, key, title, selected) => rows.map((item) =>
      `<option value="${html(item[key])}"${selected.includes(item[key]) ? " selected" : ""}>${html(title(item))}</option>`).join("");
    const choose = catalog ? `<div class="toolbar">
      <label>作品 <select name="work_ids" multiple size="4" aria-label="选择需要恢复的作品">
        ${options(catalog.works, "work_id", (item) => item.name, scope.work_ids)}</select></label>
      <label>系列 <select name="series_ids" multiple size="4" aria-label="选择需要恢复的系列">
        ${options(catalog.series, "series_id", (item) => item.universe_title + " / " + item.title, scope.series_ids)}</select></label>
      </div>` : "";
    const works = preview ? new Map(preview.works.map((item) => [item.work_id, item.name])) : null;
    const reasons = { PINNED_SETTING: "设定版本", TASK_PREREQUISITE: "前置任务",
      LINKED_ARTIFACT: "来源文档", LINKED_RECORD: "关联记录", LIBRARY_HISTORY: "历史来源" };
    const dependencyList = preview?.dependencies.map((item) => `<li>${html(works.get(item.work_id))}需要
      ${html(works.get(item.required_work_id))}的${html(reasons[item.kind] ?? "来源")}「${html(item.title)}」</li>`).join("");
    const review = preview ? `<section class="in"><h4>本次恢复范围</h4><ul>${preview.works.map((item) =>
      `<li>${html(item.name)}${preview.requested_work_ids.includes(item.work_id) ? "" : " · 随依赖恢复"}</li>`).join("")}</ul>
      ${dependencyList ? "<h4>需要一并恢复的依赖</h4><ul>" + dependencyList + "</ul>" : ""}</section>` : "";
    const conflicts = (preview ?? catalog)?.target_conflicts ?? [];
    return `<details class="in" data-live-backup-scope${(open ?? Boolean(catalog)) ? " open" : ""}><summary>按作品或系列恢复</summary>
      ${toolbar(start("CATALOG", false))}${choose}
      ${catalog ? toolbar(start("PREVIEW", !scope.work_ids.length && !scope.series_ids.length) +
        (preview && !preview.target_conflicts.length ? start("RESTORE_SELECTION", false) : "")) : ""}
      ${review}${conflicts.map((code) => textPanel(restoreConflicts[code] ?? code)).join("")}</details>`;
  }

  function drawBackup(context) {
    const state = context.backup;
    if (!state?.token) return content(context, "backup", "");
    const slot = context.root.querySelector('[data-live-slot="backup"]');
    const focused = document.activeElement;
    const action = slot?.contains(focused) ? focused.dataset.liveAction : null;
    const focusedValue = action ? focused.dataset.liveKey : null;
    const focusedName = slot?.contains(focused) && focused.matches("select") ? focused.name : null;
    const scrollTop = focusedName ? focused.scrollTop : 0;
    const scopeOpen = context.root.querySelector("[data-live-backup-scope]")?.open;
    const choice = context.root.querySelector("[data-live-backup-start]")?.elements.backup?.value;
    const done = [...state.archives.values()];
    const chosen = done.some((job) => job.job_id === choice) ? choice : done[0]?.job_id;
    const choices = done.map((job) => `<option value="${html(job.job_id)}"${job.job_id === chosen ? " selected" : ""}>` +
      html(moment(job.finished_at) + " · " + short(job.job_id)) + "</option>").join("");
    const pick = done.length ? `<label>已完成备份 <select name="backup">${choices}</select></label>`
      : textPanel("暂无可校验或恢复的已完成备份。");
    const running = state.jobs.some((job) => job.status === "RUNNING");
    const start = (operation, disabled) => `<button type="submit" value="${operation}"${running || disabled ? " disabled" : ""}>` +
      backupActions[operation] + "</button>";
    const receipts = state.jobs.map((job) => click(html(backupTitle(job) + " · " + moment(job.queued_at)),
      "backup-read", job.job_id, "link", false, job.job_id === state.job?.job_id)).join("");
    content(context, "backup", toolbar(click("刷新", "backup-refresh") + click("结束授权", "backup-end") +
      (state.archiveCursor ? click("加载较早的备份", "backup-archives-more") : "") +
      (state.job?.status === "INTERRUPTED" ? click("继续中断作业", "backup-resume", state.job.job_id) : "")) +
      `<form data-live-backup-start>${pick}` + toolbar(start("CREATE", false) + start("VERIFY", !done.length) +
        (state.restore ? start("RESTORE", !done.length) : "")) +
      selectionBackupPanel(state, chosen, start, scopeOpen) + "</form>" +
      (state.job ? detailRows(backupDetail(state.job)) : "") +
      (receipts ? toolbar(receipts) : textPanel("还没有备份记录。")));
    if (action) {
      [...slot.querySelectorAll("[data-live-action]")].find((button) =>
        button.dataset.liveAction === action && button.dataset.liveKey === focusedValue)?.focus({ preventScroll: true });
    } else if (focusedName) {
      const selection = context.root.querySelector("[data-live-backup-start]")?.elements[focusedName];
      selection?.focus({ preventScroll: true });
      if (selection) selection.scrollTop = scrollTop;
    }
  }

  function watchBackup(context, state) {
    clearTimeout(state.timer);
    if (!state.token || !state.jobs.some((job) => job.status === "RUNNING")) return;
    state.timer = setTimeout(() => {
      if (!active(context) || context.backup !== state) return endBackup(state);
      if (context.busy || document.hidden || document.activeElement?.matches("[data-live-backup-start] select")) {
        return watchBackup(context, state);
      }
      listBackups(context, state).catch((error) => {
        if (active(context) && context.backup === state) feedback(context, errorText(error));
      });
    }, 2500);
  }

  function endBackup(state) {
    if (!state) return;
    clearTimeout(state.timer);
    state.token = "";
    state.seq += 1;
    if (backupSession === state) backupSession = null;
  }

  async function openBackup(context, form) {
    const token = form.elements.token.value;
    form.elements.token.value = "";
    endBackup(backupSession);
    const state = backupSession = context.backup =
      { token, seq: 0, timer: 0, jobs: [], restore: false, job: null, scopes: new Map(), archives: new Map() };
    try {
      await listArchives(context);
      await listBackups(context, state);
    } catch (error) {
      endBackup(state);
      drawBackup(context);
      throw error;
    }
  }

  async function listBackups(context, state = context.backup) {
    if (!state?.token) return;
    const seq = ++state.seq;
    const data = await ask("backup.list", { token: state.token, limit: 25 });
    if (!backupCurrent(context, state, seq)) return;
    const changed = state.job === null || state.restore !== data.restore_configured ||
      JSON.stringify(state.jobs) !== JSON.stringify(data.jobs);
    state.jobs = data.jobs;
    state.restore = data.restore_configured;
    rememberArchives(state, data.jobs.filter((job) => job.operation === "CREATE" && job.status === "COMPLETE"));
    state.job = state.jobs.find((job) => job.job_id === state.job?.job_id) || state.jobs[0] || null;
    if (changed) drawBackup(context);
    watchBackup(context, state);
  }

  function rememberArchives(state, jobs) {
    for (const job of jobs) state.archives.set(job.job_id, job);
    state.archives = new Map([...state.archives.values()].sort((left, right) => right.queued_at.localeCompare(left.queued_at))
      .map((job) => [job.job_id, job]));
  }

  async function listArchives(context, after) {
    const state = context.backup;
    if (!state?.token) return;
    const seq = ++state.seq;
    const result = await ask("backup.list", { token: state.token, archives_only: true, ...(after ? { after } : {}) });
    if (!backupCurrent(context, state, seq)) return;
    rememberArchives(state, result.jobs);
    state.archiveCursor = result.next_cursor;
    if (after) {
      drawBackup(context);
      watchBackup(context, state);
    }
  }

  async function readBackup(context, jobId) {
    const state = context.backup;
    if (!state?.token) return;
    const seq = ++state.seq;
    const job = await ask("backup.read", { token: state.token, job_id: jobId });
    if (!backupCurrent(context, state, seq)) return;
    state.job = job;
    state.jobs = state.jobs.map((item) => item.job_id === job.job_id ? job : item);
    if (job.operation === "CREATE" && job.status === "COMPLETE") rememberArchives(state, [job]);
    drawBackup(context);
    watchBackup(context, state);
  }

  async function resumeBackup(context, jobId) {
    const state = context.backup;
    const seq = ++state.seq;
    const job = await ask("backup.resume", { token: state.token, job_id: jobId });
    if (!backupCurrent(context, state, seq)) return;
    state.job = job;
    await listBackups(context, state);
  }

  async function startBackup(context, form, operation) {
    const state = context.backup;
    if (!state?.token || !backupActions[operation]) return;
    const input = { operation };
    if (operation !== "CREATE") {
      const source = state.archives.get(form.elements.backup?.value);
      if (!source || (operation !== "VERIFY" && !state.restore)) return;
      input.backup_job_id = source.job_id;
      if (operation === "PREVIEW") Object.assign(input, backupScope(state, source.job_id));
      if (operation === "RESTORE_SELECTION") {
        const preview = previewFor(state, source.job_id);
        if (!preview || preview.result.target_conflicts.length) return;
        input.preview_job_id = preview.job_id;
      }
    }
    const signature = JSON.stringify(input);
    if (context.backupRetry?.signature !== signature) context.backupRetry = { signature, key: crypto.randomUUID() };
    const seq = ++state.seq;
    const job = await ask("backup.start", { ...input, token: state.token, idempotency_key: context.backupRetry.key });
    context.backupRetry = null;
    if (!backupCurrent(context, state, seq)) return;
    state.job = job;
    state.jobs = [job, ...state.jobs.filter((item) => item.job_id !== job.job_id)];
    drawBackup(context);
    watchBackup(context, state);
    feedback(context, backupActions[operation] + "：" + (backupStates[job.status] || job.status) + "。");
  }

  function branchForkPanel() {
    if (!window.NovelHost?.current()) return "";
    return `<details class="in"><summary>建立试稿分支</summary>
      <form data-live-branch-fork>
        <label>分支名称<input name="title" maxlength="120" required></label>
        ${operatorToken}${toolbar('<button type="submit">以当前版本建立</button>')}
      </form>${slot("branch-fork-result", "")}</details>`;
  }

  async function createFork(context, form) {
    const token = form.elements.token.value;
    form.elements.token.value = "";
    const { world_ref } = await ask("world.read", {});
    const input = { world_ref, title: form.elements.title.value.trim() };
    const fork = await ask("production.branchFork", { ...input, token,
      idempotency_key: actionRequestKey(context, input) });
    content(context, "branch-fork-result", textPanel("试稿分支已建立。分支 ID " + fork.branch_id));
  }

  async function resumeQueue(context, form) {
    const token = form.elements.token.value;
    form.elements.token.value = "";
    content(context, "resume-result", textPanel("正在核验分支调度权限…"));
    try {
      await ask("production.resume", { token });
      content(context, "resume-result", textPanel("已执行分支调度恢复。"));
      await readQueue(context);
    } catch (error) {
      content(context, "resume-result", textPanel(errorText(error)));
    }
  }

  function planPanel() {
    const permissions = window.NovelHost?.current();
    if (!permissions?.world_access?.plan_check) return "";
    return panel("规划冲突检查", '<div class="in"><label>规划 JSON<textarea rows="6" data-live-plan aria-label="规划 JSON"></textarea></label>' +
      toolbar(click("预检规划", "plan-preview") + (permissions.can_submit ? click("登记候选规划", "plan-submit") : "")) +
      slot("plan-review", "粘贴 PlanRevision 后可查看世界前提和依赖节点。") + "</div>");
  }

  function planCheckText(condition, names) {
    const name = (id) => names?.[id] || short(id);
    const time = (at) => at ? ` · 故事刻度 ${at.tick}:${at.phase}` : "";
    const expected = condition.expected_value;
    const value = expected?.kind === "ENTITY" ? name(expected.entity_id) : expected?.value ?? "";
    const subject = name(condition.subject_id);
    switch (condition.kind) {
      case "EVENT_BEFORE": return "事件 " + short(condition.event_ref.occurrence_id) + " 须早于故事刻度 " + condition.before.tick + ":" + condition.before.phase;
      case "EVENT_SELECTED": return "需采用事件 " + short(condition.event_ref.occurrence_id) + " 的指定修订";
      case "BELIEF_EQUALS": return name(condition.actor_id) + " 认为 " + subject + " 的 " + condition.predicate + " 为 " + value + time(condition.at);
      case "RULE_IN_FORCE": return name(condition.rule_id) + " 须对 " + subject + " 生效" + time(condition.at);
      case "STATE_EQUALS": return subject + " 的 " + ({ location: "所在位置", located_in: "所在位置" }[condition.predicate] || condition.predicate) + " 须为 " + value + time(condition.at);
      case "RESOURCE_AT_LEAST": return name(condition.account_id) + " 的 " + name(condition.resource_id) + " 至少 " + condition.quantity + " " + condition.unit + time(condition.at);
      case "ENTITY_ACTIVE": return subject + " 须处于有效状态";
      default: return condition.kind;
    }
  }

  async function checkPlan(context, submit) {
    const text = context.root.querySelector("[data-live-plan]").value;
    let plan;
    try {
      plan = JSON.parse(text);
    } catch {
      content(context, "plan-review", textPanel("请输入有效的 PlanRevision JSON。"));
      return;
    }
    let result, review;
    if (submit) {
      if (context.planRequest?.text !== text) context.planRequest = { text, key: crypto.randomUUID() };
      result = await ask("world.planSubmit", { plan, idempotency_key: context.planRequest.key });
      review = result.review;
    } else {
      review = await ask("world.planPreview", { plan });
    }
    const notes = [
      review.head_moved && "作品的世界版本已更新。",
      review.selection_moved && "现行规划已变更。",
      review.invalid_viability_claims?.length ? `有 ${review.invalid_viability_claims.length} 项标记可行的节点缺少前提。` : null,
    ].filter(Boolean);
    const decisions = { CONFLICT: "明确冲突", EVIDENCE_GAP: "证据缺口",
      INTENTIONAL_MISBELIEF: "有意误信", SUPPORTED: "满足前提" };
    const checks = review.checks || review.findings.map((entry) => ({
      ...entry, outcome: entry.status === "BROKEN" ? "CONFLICT" : "EVIDENCE_GAP",
    }));
    const findings = checks.map((entry) => `<li data-plan-outcome="${html(entry.outcome)}">
      <strong>${html(decisions[entry.outcome])} · ${html(review.node_titles?.[entry.node_id] || short(entry.node_id))}</strong>
      <div>${html(planCheckText(entry.condition, review.subject_names))}</div>
      <details><summary>核对条件</summary>${prose(asText(entry.condition))}</details></li>`).join("");
    const required = new Set(review.impact.required_review || []);
    const impact = [
      ["阻塞", review.impact.blocked],
      ["等待硬前提证据", review.impact.required_review],
      ["建议复核", review.impact.review?.filter((id) => !required.has(id))],
    ].filter(([, ids]) => ids?.length).map(([label, ids]) =>
      "<li><strong>" + label + "</strong> · " + ids.map((id) => html(review.node_titles?.[id] || short(id))).join("、") + "</li>").join("");
    const status = result?.status === "SAVED_CANDIDATE" ? "候选已登记 " + refId(result.artifact_ref) : result?.status === "CHECK_FAILED" ? "候选遇到硬冲突，登记未成功。" : "规划预检已返回。";
    const ready = result?.status === "SAVED_CANDIDATE" && !review.head_moved && !review.selection_moved;
    context.planCandidate = ready ? { world_ref: review.world_ref, plan_ref: result.artifact_ref,
      expected_plan_ref: review.selected_plan_ref } : null;
    content(context, "plan-review", textPanel(status) + notes.map(textPanel).join("") +
      (findings ? '<h4>硬前提核对</h4><ul class="plan-checks">' + findings + "</ul>" : textPanel("暂无需展示的硬前提。")) +
      (impact ? "<h4>受影响节点</h4><ul>" + impact + "</ul>" : "") +
      (ready ? `<details><summary>采纳已核对候选</summary><form data-live-plan-adoption>
        <label>分支批准凭据<input name="token" type="password" minlength="16" maxlength="256" autocomplete="off" required></label>
        <label>滚动规划审阅引用（如适用）<textarea name="rolling" rows="2"></textarea></label>
        ${toolbar('<button type="submit">确认采纳此版本</button>')}</form></details>` : ""));
  }

  async function adoptPlan(context, form) {
    const token = form.elements.token.value;
    form.elements.token.value = "";
    const input = { ...context.planCandidate };
    const review = form.elements.rolling.value.trim();
    if (review) {
      try { input.rolling_review_ref = JSON.parse(review); }
      catch { throw Error("请输入有效的滚动规划审阅引用。"); }
    }
    await ask("production.planAdopt", { ...input, idempotency_key: actionRequestKey(context, input), token });
    content(context, "plan-review", textPanel("已采纳候选 " + refId(input.plan_ref)));
    await readHistory(context);
  }

  function importPanel() {
    if (!window.NovelHost?.current()?.can_submit) return "";
    return `<details class="in manuscript-import" data-live-import><summary>接管旧稿</summary>
      <form data-live-import-form>
        <label>读取 UTF-8 稿件<input type="file" name="file" accept=".txt,.md,text/plain,text/markdown"></label>
        <label>或粘贴正文<textarea name="source" rows="5" maxlength="500000"></textarea></label>
        <div class="import-start">
          <label>起始卷<input type="number" name="start_volume" min="1" max="99999" value="1" required></label>
          <label>起始章<input type="number" name="start_chapter" min="1" max="99999" value="1" required></label>
        </div>
        ${toolbar('<button type="submit">预览卷章场</button>')}
        ${slot("import-preview", "识别独立行的编号卷、章、场。可以在预览中调整每场的位置和标题。")}
      </form>
      <form data-live-import-resume>
        <label>批次 ID<input name="batch" autocomplete="off" maxlength="36" required></label>
        ${toolbar('<button type="submit">读取批次</button>')}
      </form>
      ${slot("import-progress", "")}
    </details>`;
  }

  function importBatchKey() {
    const ref = window.NovelHost.current().world_ref;
    return `nf.import.${ref.work_id}.${ref.branch_id}`;
  }

  function drawImportPreview(context, preview) {
    const problemLabels = { PLACEMENT_OCCUPIED: "位置已被占用", SCENE_TOO_LONG: "正文超过 8,000 字符",
      INVALID_TITLE: "标题须有内容且最多 128 字符" };
    const problems = new Map();
    for (const { index, code } of preview.problems) {
      const labels = problems.get(index) || [];
      labels.push(problemLabels[code] || code);
      problems.set(index, labels);
    }
    const rows = preview.entries.map((entry, index) => `<fieldset data-import-entry="${index}">
      <legend>场次 ${index + 1} · ${entry.end - entry.start} 字符</legend>
      <div class="import-placement">${[["volume", "卷"], ["chapter", "章"], ["position", "场"]].map(([field, title]) =>
        `<label>${title}<input type="number" name="${field}" value="${entry[field]}" min="1" max="99999" required></label>`
      ).join("")}</div>
      <label>标题<input name="title" value="${html(entry.title)}" maxlength="128" required></label>
      ${problems.has(index) ? textPanel(problems.get(index).join(" · ")) : ""}
    </fieldset>`).join("");
    content(context, "import-preview", textPanel(`预览共 ${preview.entries.length} 场。`) +
      `<div class="import-entries">${rows}</div>` +
      toolbar(click("确认并准备导入", "import-stage", "", "primary", problems.size > 0)));
  }

  async function previewImport(context, form) {
    if (!form.reportValidity()) return;
    const file = form.elements.file.files[0];
    let source = form.elements.source.value;
    if (file) {
      if (file.size > 2_000_000) throw Error("稿件过长，请按卷拆成多个批次。");
      try {
        source = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(await file.arrayBuffer());
      } catch {
        throw Error("请选用 UTF-8 编码的稿件。");
      }
    }
    if (!source.trim()) throw Error("请先选择稿件或粘贴正文。");
    const options = {
      source, start_volume: form.elements.start_volume.valueAsNumber, start_chapter: form.elements.start_chapter.valueAsNumber,
    };
    const prior = context.importPreview;
    if (prior && Object.keys(options).every((key) => options[key] === prior.input[key])) {
      options.placements = [...form.querySelectorAll("[data-import-entry]")].map((row) => ({
        index: Number(row.dataset.importEntry),
        ...Object.fromEntries([...row.querySelectorAll("input")].map((field) =>
          [field.name, field.type === "number" ? field.valueAsNumber : field.value])),
      }));
    }
    const { world_ref } = await ask("world.read", {});
    const input = { world_ref, ...options };
    const preview = await ask("world.importPreview", input);
    context.importPreview = { input, hash: preview.preview_sha256 };
    drawImportPreview(context, preview);
  }

  function showImportProgress(context, state) {
    if (!active(context)) return;
    context.importBatch = state;
    const batch = context.root.querySelector("[data-live-import-resume]").elements.batch;
    batch.value = state.batch_id;
    try { localStorage.setItem(importBatchKey(), state.batch_id); } catch {}
    const finished = state.next_index === state.total;
    content(context, "import-progress",
      textPanel(`已导入 ${state.next_index} / ${state.total} 场`) +
      `<progress aria-label="旧稿导入进度" value="${state.next_index}" max="${state.total}"></progress>` +
      (state.withdrawn ? textPanel("此批次已撤回，仍可查阅原始来源。") :
        finished ? textPanel("导入完成。草稿和原始来源已保存。") :
        toolbar(click("继续导入下一批", "import-apply", "", "primary") +
          click("核对世界版本", "import-world-check"))) +
      (state.withdrawn ? "" : toolbar(click("预览撤回", "import-withdraw-preview"))) +
      toolbar(click("查阅设定候选", "import-extractions")) +
      slot("import-world", "") + slot("import-withdraw", "") + slot("import-extractions", ""));
  }

  async function stageImport(context) {
    const preview = context.importPreview;
    if (!preview) return;
    const state = await ask("world.importStage", { ...preview.input, preview_sha256: preview.hash });
    showImportProgress(context, state);
    content(context, "import-preview", textPanel("已保存来源与场次预览。"));
    context.importPreview = null;
  }

  async function applyImport(context) {
    const { batch_id, next_index: expected_index, world_ref } = context.importBatch;
    let state;
    try {
      state = await ask("world.importApply", { batch_id, expected_index, world_ref });
    } catch (error) {
      if (error.code === "HEAD_CONFLICT") await checkImportWorld(context);
      throw error;
    }
    showImportProgress(context, state);
    if (active(context)) await readScenes(context);
  }

  async function checkImportWorld(context) {
    const { batch_id, next_index: expected_index, world_ref: prior_world_ref } = context.importBatch;
    const { world_ref } = await ask("world.read", {});
    context.importRebase = sameWorld(world_ref, prior_world_ref) ? null :
      { batch_id, expected_index, prior_world_ref, world_ref };
    content(context, "import-world", context.importRebase ? detailRows([
      ["批次使用的世界版本", prior_world_ref.world_revision_id],
      ["作品现行世界版本", world_ref.world_revision_id],
    ]) + textPanel("请在世界时间线核对版本差异。确认后，剩余场次将关联现行版本。") +
      toolbar(click("确认剩余场次使用现行版本", "import-rebase")) : textPanel("批次使用的世界版本仍是现行版。"));
  }

  async function readImportSource(context) {
    const scene = context.scene;
    const { batch_id, entry_index } = scene.view.draft.import_source;
    const { source_excerpt } = await ask("world.importStatus", { batch_id, entry_index });
    if (context.scene !== scene) return;
    content(context, "import-source", detailRows([
      ["批次", batch_id], ["原文跨度", `${source_excerpt.start}–${source_excerpt.end}`],
    ]) + prose(source_excerpt.text));
  }

  async function withdrawImport(context, confirm) {
    const { batch_id } = context.importBatch;
    const labels = { READY: "将从场次列表移除", EDITED: "有后续编辑，保留",
      REFERENCED: "有依赖，保留", MISSING: "已不在场次列表" };
    let plan;
    if (confirm) {
      plan = await ask("world.importWithdraw", { batch_id, preview_sha256: context.withdrawalHash });
      showImportProgress(context, plan);
      await readScenes(context);
    } else {
      plan = await ask("world.importWithdrawPreview", { batch_id });
      context.withdrawalHash = plan.preview_sha256;
    }
    content(context, "import-withdraw", (plan.items.length ? detailRows(plan.items.map((item) =>
      [item.title, [labels[item.status], ...item.dependencies].join(" · ")])) : textPanel("此批次尚未导入场次。")) +
      (confirm ? "" : textPanel("撤回后批次停止续跑。原文件、历史修订和标为保留的场次仍然可查。") +
        toolbar(click("确认撤回批次", "import-withdraw"))));
  }

  async function listImportExtractions(context, after) {
    const { batch_id } = context.importBatch;
    const { items, next_cursor } = await ask("world.importExtractions", { batch_id, after });
    if (!active(context)) return;
    context.importExtractions = { items, next_cursor, after };
    const status = { PENDING: "待审核", CONFIRMED: "确认保留", RETURNED: "已退回" };
    const categories = { CHARACTER: "人物", LOCATION: "地点", FACTION: "势力", ITEM: "道具",
      RULE: "规则", LORE: "设定", RELATION: "关系", OPEN_QUESTION: "待核实" };
    const markup = items.map((item) => `<details><summary>${html(item.title)} · ${status[item.status]}</summary>
       <p>${html(categories[item.category])} · 原稿场次 ${item.entry_index + 1} · 字符 ${item.start}–${item.end}</p>
       ${prose(item.summary)}<blockquote>${prose(item.quote)}</blockquote>
       ${item.status === "PENDING" ? `<form data-live-extraction="${item.candidate_id}">
          <label>审阅意见<textarea name="reason" rows="2" required></textarea></label>
          ${toolbar('<button type="submit" name="decision" value="CONFIRMED">收为设定参考</button>' +
            '<button type="submit" name="decision" value="RETURNED">退回</button>')}
       </form>` : textPanel(item.review_reason)}</details>`).join("");
    content(context, "import-extractions", markup || textPanel("此批次还没有收到主创 Agent 的设定提取。"));
    if (after || next_cursor) context.root.querySelector('[data-live-slot="import-extractions"]').insertAdjacentHTML(
      "beforeend", toolbar(click("首页", "import-extractions", "", "", !after) +
        click("下一页", "import-extractions-next", "", "", !next_cursor)));
  }

  async function reviewImportExtraction(context, form, decision) {
    const item = context.importExtractions.items.find((row) => row.candidate_id === form.dataset.liveExtraction);
    await ask("world.importExtractionReview", {
      batch_id: item.batch_id, candidate_id: item.candidate_id, expected_ref: item.revision_ref,
      decision, reason: form.elements.reason.value.trim(),
    });
    await listImportExtractions(context, context.importExtractions.after);
  }

  async function searchDrafts(context, keyword, after) {
    const { results, next_cursor } = await ask("world.search", { keyword, after });
    if (!active(context)) return;
    context.draftSearch = { keyword, after, results, next_cursor };
    content(context, "draft-search", (results.length ? dates(results.map((result, index) => [
      html(result.scene_id ? position(result.placement) : "设定草稿"),
      click(html(result.placement?.title || worldFields[result.field] || "查阅修订"), "draft-search-hit", index, "link") +
        " <small>" + html(fields[result.field] || worldFields[result.field] || (result.field === "annotation" ? "批注" : "")) +
        "</small>" + prose(result.excerpt),
    ])) : textPanel("当前分支没有匹配的稿件、设定草案或批注。")) +
      (after || next_cursor ? toolbar(click("首页", "draft-search-first", "", "", !after) +
        click("下一页", "draft-search-next", "", "", !next_cursor)) : ""));
  }

  async function openDraftSearchHit(context, index) {
    const result = context.draftSearch.results[index];
    if (result.scene_id) return readScene(context, result.scene_id, result.revision_ref);
    const reply = await ask("world.read", { revision_ref: result.revision_ref });
    if (active(context)) World.showComparison('<div class="in"><h3>' +
      html(worldFields[result.field] || "设定修订") + "</h3>" + prose(asText(reply.draft.fields[result.field])) + "</div>");
  }

  async function listBookmarks(context, after) {
    const { bookmarks, next_cursor } = await ask("scene.bookmarkList", { after });
    context.bookmarks = { bookmarks, next_cursor };
    content(context, "bookmarks", (bookmarks.length ? dates(bookmarks.map((bookmark, index) => [
      html(position(bookmark.placement)), click(html(bookmark.placement.title), "bookmark-open", index, "link") +
        (bookmark.paragraph == null ? "" : textPanel("第 " + (bookmark.paragraph + 1) + " 段 · " + bookmark.excerpt)) +
        click("取消收藏", "bookmark-remove", bookmark.bookmark_id, "link"),
    ])) : textPanel("暂无收藏位置。")) + (after || next_cursor ?
      toolbar(click("首页", "bookmark-list", "", "", !after) + click("下一页", "bookmark-next", "", "", !next_cursor)) : ""));
  }

  async function saveBookmark(context, form) {
    const { id, view } = context.scene;
    const index = form.elements.paragraph.value;
    await ask("scene.bookmarkSave", { scene_id: id, revision_ref: view.revision_ref,
      ...(index !== "" ? { paragraph: Number(index) } : {}) });
    await listBookmarks(context);
    feedback(context, "已收藏此版本的阅读位置。");
  }

  function bookmarkEditor(view) {
    return `<form class="section toolbar" data-live-bookmark><label>收藏位置<select name="paragraph">
      <option value="">整场</option>${(view.paragraphs || []).map((paragraph, index) =>
        `<option value="${index}">${index + 1} · ${html(paragraph.slice(0, 35))}</option>`).join("")}
      </select></label><button type="submit">收藏</button></form>`;
  }

  function replacementsPanel() {
    if (!window.NovelHost?.current()?.can_submit) return "";
    return `<details class="section"><summary>批量替换正文</summary>
      <form data-live-replacement>
        <div class="toolbar"><label>范围卷号 <input name="volume" type="number" min="1" max="99999"></label>
           <label>范围章号 <input name="chapter" type="number" min="1" max="99999"></label></div>
        <label>精确查找<textarea name="find" rows="2" required maxlength="8000"></textarea></label>
        <label>替换内容<textarea name="replacement" rows="2" maxlength="8000"></textarea></label>
        <label>修改原因 <input name="reason" maxlength="10000"></label>
        ${toolbar('<button type="submit">预览替换</button>')}
        ${slot("replacement-preview", "")}
      </form>
      <form data-live-replacement-undo class="section toolbar">
        <label>替换批次 <input name="batch" maxlength="36" required></label>
        <label>撤销原因 <input name="reason" maxlength="10000" required></label>
        <button type="submit">撤销整批替换</button>
      </form>${slot("replacement-result", "")}
    </details>`;
  }

  async function previewReplacements(context, form, useSelection = false) {
    const { world_ref } = await ask("world.read", {});
    const { volume, chapter, find, replacement } = form.elements;
    const input = { world_ref, find: find.value, replace: replacement.value };
    if (volume.value) input.volume = volume.valueAsNumber;
    if (chapter.value) input.chapter = chapter.valueAsNumber;
    if (useSelection) {
      input.scene_ids = [...form.querySelectorAll("[data-replacement-target]:checked")].map((target) => target.value);
      if (!input.scene_ids.length) throw Error("请选择至少一个目标场次。");
    }
    const review = await ask("scene.replacePreview", input);
    context.replacement = { input, preview_sha256: review.preview_sha256 };
    const rows = review.items.map((item) => '<fieldset><legend>' + html(item.title) +
      ' · ' + item.occurrences + ' 处</legend><label><input type="checkbox" data-replacement-target checked value="' +
      html(item.scene_id) + '"> 纳入本批</label>' +
      (item.valid ? '<h4>原文</h4>' + prose(item.before) + '<h4>替换后</h4>' + prose(item.after) :
        textPanel("替换后正文为空或超过场次字数上限。")) + "</fieldset>").join("");
    content(context, "replacement-preview", rows ? '<div class="import-entries">' + rows + "</div>" +
      (review.has_more ? textPanel("还有其他匹配。请缩小范围，或先预览勾选的场次。") : "") +
      toolbar(click("按勾选重新预览", "replacement-selected") +
        click("应用所预览的替换", "replacement-apply", "", "primary", review.has_more || review.items.some((row) => !row.valid))) :
      textPanel("没有找到与输入完全匹配的正文。"));
  }

  async function applyReplacements(context) {
    const { input, preview_sha256 } = context.replacement;
    const form = context.root.querySelector("[data-live-replacement]");
    const reason = form.elements.reason.value.trim();
    if (!reason) throw Error("请填写修改原因。");
    const args = { ...input, preview_sha256, reason };
    const result = await ask("scene.replaceApply", { ...args, idempotency_key: actionRequestKey(context, args) });
    if (!active(context)) return;
    context.root.querySelector("[data-live-replacement-undo]").elements.batch.value = result.batch_id;
    content(context, "replacement-preview", "");
    if (context.scene) await readScene(context, context.scene.id);
    await readScenes(context);
    content(context, "replacement-result", textPanel(`已修改 ${result.items.length} 场 · 批次 ${result.batch_id}`));
  }

  async function undoReplacements(context, form) {
    const { batch, reason } = form.elements;
    const { world_ref } = await ask("world.read", {});
    const result = await ask("scene.replaceUndo", { batch_id: batch.value.trim(), world_ref, reason: reason.value.trim() });
    if (context.scene) await readScene(context, context.scene.id);
    await readScenes(context);
    content(context, "replacement-result", textPanel(`已恢复 ${result.items.length} 场的原文。`));
  }

  function structureEditor(context, id, placement) {
    const others = (context.scenePage?.scenes || []).filter((scene) => scene.scene_id !== id);
    const option = others.map((scene) => `<option value="${html(scene.scene_id)}">${html(position(scene) + " " + scene.title)}</option>`).join("");
    return `<details class="in"><summary>拆分或合并场次</summary><form data-live-structure>
      <label>操作<select name="action"><option value="SPLIT">拆分当前场</option><option value="MERGE">合并到当前场</option></select></label>
      <div data-structure-split>
        <label>从原文第几行拆开<input type="number" min="2" name="line" value="2"></label>
        <div class="import-placement">
          ${[["volume", "卷"], ["chapter", "章"], ["position", "场"]].map(([field, label]) =>
            `<label>新${label}号<input name="${field}" type="number" min="1" max="99999"
              value="${field === "position" ? Math.min(99999, placement[field] + 1) : placement[field]}"></label>`).join("")}
        </div>
        <label>新场标题<input name="title" maxlength="128"></label>
      </div>
      <div data-structure-merge hidden>
        <label>追加其正文的场次<select name="second"><option value="">选择当前列表中的场景</option>${option}</select></label>
      </div>
      <label>操作原因<input name="reason" maxlength="10000"></label>
      ${toolbar('<button type="submit">预览调整</button>')}
      ${slot("scene-structure", "")}</form></details>`;
  }

  function structureNotes(review) {
    return review.annotations.length ? "<h4>原批注定位</h4>" + detailRows(review.annotations.map((note) =>
      [note.anchor.excerpt, note.target ? `结果第 ${note.target.result_index + 1} 场，第 ${note.target.paragraph + 1} 段` :
        "需重新选择段落"])) : "";
  }

  async function previewStructure(context, form) {
    const { id, view } = context.scene;
    const { action, line, volume, chapter, position: slot, title, second } = form.elements;
    const args = { world_ref: view.world_ref, action: action.value,
      first: { scene_id: id, revision_ref: view.revision_ref } };
    if (action.value === "SPLIT") {
      const lines = view.draft.fields.scene_text.split("\n");
      if (!line.valueAsNumber || line.valueAsNumber < 2 || line.valueAsNumber > lines.length || !title.value.trim()) {
        throw Error("请填写有效的拆分行和新场标题。");
      }
      args.split_offset = [...(lines.slice(0, line.valueAsNumber - 1).join("\n") + "\n")].length;
      args.new_placement = { volume: volume.valueAsNumber, chapter: chapter.valueAsNumber,
        position: slot.valueAsNumber, title: title.value.trim() };
    } else {
      if (!second.value) throw Error("请选择要合并的另一场。");
      const { revision_ref } = await ask("scene.read", { scene_id: second.value });
      args.second = { scene_id: second.value, revision_ref };
    }
    const review = await ask("scene.structurePreview", args);
    context.sceneStructure = { args, preview_sha256: review.preview_sha256 };
    content(context, "scene-structure", review.result_bodies.map((body, i) =>
      `<h4>结果第 ${i + 1} 场</h4>` + prose(body)).join("") + structureNotes(review) +
      (review.dependencies.length ? textPanel("此场仍被引用 · " + review.dependencies.join(" · ")) :
        toolbar(click("确认调整章场", "structure-apply", "", "primary"))));
  }

  async function applyStructure(context) {
    const { args, preview_sha256 } = context.sceneStructure;
    const reason = context.root.querySelector("[data-live-structure]").elements.reason.value.trim();
    if (!reason) throw Error("请填写操作原因。");
    const input = { ...args, preview_sha256, reason };
    const result = await ask("scene.structureApply", { ...input, idempotency_key: actionRequestKey(context, input) });
    if (!active(context)) return;
    await readScenes(context);
    await readScene(context, result.outputs[0].scene_id);
    await readHistory(context);
    feedback(context, result.action === "SPLIT" ? "已拆分。可在记录里核对原稿与批注。" : "已合并。旧场次可按历史修订查阅。");
  }

  async function showStructureRecord(context, operation_id) {
    const result = await ask("scene.structureRead", { operation_id });
    if (!active(context)) return;
    context.structureRecord = result;
    content(context, "evidence", '<div class="in"><h3>' + (result.action === "SPLIT" ? "场景拆分" : "场景合并") +
      "</h3>" + toolbar(result.sources.map((_, i) => click(`查阅原稿 ${i + 1}`, "structure-source", i)).join("")) +
      structureNotes(result) + "</div>");
  }

  function publicationPanel() {
    const permissions = window.NovelHost?.current();
    if (!permissions?.world_access?.plan_check) return "";
    const schedule = permissions.can_submit ? `<details class="in"><summary>登记或调整排期</summary>
      <form data-live-publication-schedule>
        <label>渠道<input name="channel" maxlength="128" required></label>
        <label>交付单元<input name="unit" placeholder="第 41 章" maxlength="128" required></label>
        <label>计划发表时间<input type="datetime-local" name="planned_at" required></label>
        <label>冻结版本<select name="release" required><option value="">请选择</option></select></label>
        <label>冻结目录中的场次序号<input name="indices" value="1" required placeholder="例如 1,2"></label>
        ${toolbar('<button type="submit" class="primary">保存排期</button>' +
          click("重新选填", "publication-new") + click("更多冻结版本", "publication-releases"))}
      </form></details>` : "";
    return panel("渠道交付", schedule + slot("publication-list", "读取本分支的渠道排期。") + slot("publication-detail", ""));
  }

  async function listPublications(context) {
    const { entries } = await ask("world.publicationList", {});
    content(context, "publication-list", entries.length ? dates(entries.map((entry) => [
      html(moment(entry.planned_at)), click(html(entry.channel + " · " + entry.unit), "publication-open", entry.entry_id, "link") +
        " " + badge(entry.status === "REPORTED" ? "已登记发表" : "已排期"),
    ])) : textPanel("此分支还没有渠道排期。"));
  }

  async function listFrozenForPublication(context) {
    const select = context.root.querySelector("[data-live-publication-schedule] select");
    if (!select) return;
    const input = { section: "MANUSCRIPT", topic: "release.frozen", limit: 24 };
    if (context.releaseCursor) input.cursor = context.releaseCursor;
    const { entries, next_cursor } = await ask("world.history", input);
    if (!active(context)) return;
    context.frozenReleases ??= new Map();
    for (const entry of entries) {
      if (!entry.can_read_evidence) continue;
      const id = refId(entry.revision_ref);
      if (context.frozenReleases.has(id)) continue;
      context.frozenReleases.set(id, entry.revision_ref);
      select.add(new Option(moment(entry.created_at) + " · " + short(id), id));
    }
    context.releaseCursor = next_cursor;
    const more = context.root.querySelector('[data-live-action="publication-releases"]');
    more.disabled = !next_cursor;
  }

  function setPublicationForm(context, entry) {
    const form = context.root.querySelector("[data-live-publication-schedule]");
    if (!form) return;
    const { channel, unit, planned_at, release, indices } = form.elements;
    if (!entry) {
      form.reset();
      channel.readOnly = unit.readOnly = false;
      context.publicationEditing = null;
      return;
    }
    context.publicationEditing = entry;
    channel.value = entry.channel;
    unit.value = entry.unit;
    channel.readOnly = unit.readOnly = true;
    const date = new Date(entry.planned_at);
    planned_at.value = new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const id = refId(entry.release_ref);
    context.frozenReleases ??= new Map();
    if (!context.frozenReleases.has(id)) {
      context.frozenReleases.set(id, entry.release_ref);
      release.add(new Option("当前排期定稿 · " + short(id), id));
    }
    release.value = id;
    indices.value = entry.scene_indices.map((index) => index + 1).join(", ");
    form.closest("details").open = true;
  }

  function drawPublication(context, entry, historical = false) {
    context.publication = { entry, historical };
    const format = '<label>导出格式 <select data-publication-format><option value="TXT">TXT</option><option value="MARKDOWN">Markdown</option></select></label>';
    const actions = (entry.prior_ref ? click("上一版", "publication-prior") : "") +
      (historical ? click("查看现行排期", "publication-open", entry.entry_id) : "") +
      (!historical && window.NovelHost.current().can_submit ? click("调整排期", "publication-edit") : "");
    content(context, "publication-detail", '<div class="in">' + detailRows([
      ["渠道与交付单元", entry.channel + " · " + entry.unit], ["计划时间", moment(entry.planned_at)],
      ["冻结版", refId(entry.release_ref)], ["场次序号", entry.scene_indices.map((index) => index + 1).join(", ")],
      ["排期修订", entry.epoch], ["状态", entry.status === "REPORTED" ? "已登记发表" : "已排期"],
      ...(entry.receipt ? [["外部章号", entry.receipt.external_id], ["发表时间", moment(entry.receipt.published_at)],
        ["核验来源", entry.receipt.evidence], ["已登记导出摘要", entry.receipt.export_sha256]] : []),
    ]) + toolbar(format + click("导出定稿", "publication-export", "", "primary") + actions) +
      slot("publication-receipt", "") + "</div>");
  }

  async function openPublication(context, entry_id, revision_ref) {
    drawPublication(context, await ask("world.publicationRead", { entry_id, revision_ref }), Boolean(revision_ref));
  }

  function actionRequestKey(context, args) {
    const signature = JSON.stringify(args);
    if (context.actionRequest?.signature !== signature) {
      context.actionRequest = { signature, key: crypto.randomUUID() };
    }
    return context.actionRequest.key;
  }

  async function savePublication(context, form) {
    const { channel, unit, planned_at, release, indices } = form.elements;
    const sequence = indices.value.trim().split(/[,，\s]+/);
    if (!sequence.every((number) => /^[1-9]\d*$/.test(number))) throw Error("请填写冻结目录中的场次序号。");
    const args = { channel: channel.value, unit: unit.value, planned_at: new Date(planned_at.value).toISOString(),
      release_ref: context.frozenReleases.get(release.value), scene_indices: sequence.map((number) => Number(number) - 1),
      expected_epoch: context.publicationEditing?.epoch || 0 };
    const entry = await ask("world.publicationSchedule", { ...args, idempotency_key: actionRequestKey(context, args) });
    drawPublication(context, entry);
    setPublicationForm(context, null);
    await listPublications(context);
  }

  function download(text, filename, type = "text/plain;charset=utf-8") {
    const href = URL.createObjectURL(new Blob([text], { type }));
    const anchor = document.createElement("a");
    anchor.href = href;
    anchor.download = filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(href), 2000);
  }

  async function exportPublication(context) {
    const { entry, historical } = context.publication;
    const format = context.root.querySelector("[data-publication-format]").value;
    const { text, filename, sha256 } = await ask("world.publicationExport", {
      entry_id: entry.entry_id, revision_ref: entry.revision_ref, format,
    });
    if (!active(context)) return;
    download(text, filename);
    if (historical || entry.status !== "SCHEDULED" || !window.NovelHost.current().can_submit) return;
    context.publication.exported = { format, export_sha256: sha256 };
    content(context, "publication-receipt", `<form data-live-publication-receipt>
      <label>外部章号<input name="external_id" maxlength="128" required></label>
      <label>实际发表时间<input name="published_at" type="datetime-local" required></label>
      <label>核验来源<textarea name="evidence" rows="2" maxlength="1000" required></textarea></label>
      ${toolbar('<button type="submit">登记发表回执</button>')}
    </form>`);
  }

  async function recordPublication(context, form) {
    const { entry, exported } = context.publication;
    const { external_id, published_at, evidence } = form.elements;
    const args = { entry_id: entry.entry_id, revision_ref: entry.revision_ref, expected_epoch: entry.epoch,
      external_id: external_id.value, published_at: new Date(published_at.value).toISOString(),
      evidence: evidence.value, ...exported };
    drawPublication(context, await ask("world.publicationRecord", { ...args, idempotency_key: actionRequestKey(context, args) }));
    await listPublications(context);
  }

  async function loadSlot(context, name, operation, payload, render) {
    try {
      const data = await ask(operation, payload);
      if (active(context)) content(context, name, render(data));
    } catch (error) {
      content(context, name, textPanel(errorText(error)));
    }
  }

  function overviewWorkflow(context, data) {
    const counts = data.counts || {};
    const blockers = Object.entries(data.blockers || {});
    const count = blockers.reduce((total, [, value]) => total + Number(value), 0);
    content(context, "blockers", blockers.length
      ? '<div class="in">' + badge("需处理", "warn") +
        detailRows(blockers.map(([state, n]) => [statusTitle(state), n])) +
        btn("查看任务详情 →", "queue", "link") + "</div>"
      : textPanel("当前没有登记的阻塞任务。"));
    const activeStages = new Set((data.recent_tasks || [])
      .filter((task) => ["RUNNING", "VALIDATING", "RESULT_STORED"].includes(task.state))
      .map((task) => stages[task.stage]?.[1]));
    content(context, "stages", '<div class="stagebar">' +
      ["企划", "分章", "写作", "审核", "冻结", "发布"].map((label, index) =>
        '<div' + (activeStages.has(index) ? ' class="now" title="最近任务中有正在处理的记录"' : "") +
        ">" + label + "</div>").join("") + "</div>");
    return stats([
      ["就绪任务", html(data.ready_count ?? counts.READY ?? "—"), "调度"],
      ["运行中", html(counts.RUNNING ?? "—"), "执行"],
      ["等待审核", html(data.pending_review_count ?? "—"), "审核"],
      ["待处理阻塞", count, "阻塞"],
    ]);
  }

  function worldOverview(data) {
    const safeDraft = data.draft?.fields || {};
    const selected = worldEdit?.key || "premise";
    const stale = worldEdit && (!sameWorld(worldEdit.base.world_ref, data.world_ref) || refId(worldEdit.base.revision_ref) !== refId(data.revision_ref));
    const form = data.can_submit ? `<details class="in" data-world-editor${worldEdit ? " open" : ""}><summary>编辑世界草稿</summary>
      <form data-live-world-form><p><label>条目 <select data-world-field>${Object.entries(worldFields).map(([key, label]) => `<option value="${key}" ${key === selected ? "selected" : ""}>${label}</option>`).join("")}</select></label></p>
      <p><textarea data-world-text rows="6" style="width:100%" aria-label="世界草稿内容">${html(worldEdit?.values.get(selected) ?? inputText(safeDraft[selected]))}</textarea></p>
      <p><label>修改原因 <input data-world-reason value="${html(worldEdit?.reason)}" required></label></p>
      ${data.world_changed ? '<p><label><input data-world-reviewed type="checkbox" required>已核对原草稿和当前世界版本</label></p>' : ""}
      ${stale ? textPanel("世界或草稿已有更新。已保留输入，请先核对当前版本。") + click("保留输入并更新基线", "world-rebase") : ""}
      <button class="primary" type="submit" ${stale ? "disabled" : ""}>提交世界草稿修订</button></form></details>` : "";
    return textPanel("世界版本 " + short(data.world_ref?.world_revision_id) +
      " · 分支 " + short(data.world_ref?.branch_id)) +
      (safeDraft.premise ? '<div class="in">' + prose(safeDraft.premise) + "</div>" : "") +
      (data.draft?.prior_ref ? toolbar(click("打开世界草稿版本对照 ↗", "world-compare")) : "") + form;
  }

  async function loadWorld(context) {
    const data = await ask("world.read", {});
    if (!active(context)) return;
    context.world = data;
    content(context, "world", worldOverview(data));
  }

  function matchingWorldInput(key, text, current) {
    if (text === inputText(current)) return true;
    if (key !== "resource_plan" || !current) return false;
    const normalized = (value) => JSON.stringify(value, (_, part) => part && typeof part === "object" && !Array.isArray(part) ?
      Object.fromEntries(Object.entries(part).sort(([left], [right]) => left.localeCompare(right))) : part);
    try { return normalized(JSON.parse(text)) === normalized(current); }
    catch { return false; }
  }

  function worldInputs(context, form) {
    const key = form.querySelector("[data-world-field]").value;
    const text = form.querySelector("[data-world-text]").value;
    const reason = form.querySelector("[data-world-reason]").value;
    const base = worldEdit?.base ?? context.world;
    const request = worldEdit?.request;
    const values = worldEdit?.values ?? new Map();
    if (matchingWorldInput(key, text, base.draft?.fields?.[key])) values.delete(key);
    else values.set(key, text);
    worldEdit = { key, values, reason, base, request };
    return worldEdit;
  }

  async function submitWorld(context, form) {
    const edit = worldInputs(context, form);
    const reviewed = form.querySelector("[data-world-reviewed]")?.checked;
    const changes = {};
    for (const [key, value] of edit.values) {
      if (matchingWorldInput(key, value, edit.base.draft?.fields?.[key])) continue;
      if (!value.trim() || (key !== "resource_plan" && [...value].length > 8000)) {
        feedback(context, worldFields[key] + "需要有效内容。文字条目最多 8000 字符。");
        return;
      }
      if (key === "resource_plan") {
        try { changes[key] = JSON.parse(value); }
        catch { feedback(context, "资源计划须为有效的 JSON。"); return; }
      } else changes[key] = value;
    }
    if (!Object.keys(changes).length || !edit.reason.trim()) {
      feedback(context, "请填写有变更的条目和修改原因。");
      return;
    }
    const args = { world_ref: edit.base.world_ref, expected_ref: edit.base.revision_ref,
      changes, reason: edit.reason.trim() };
    if (reviewed) args.reviewed_draft_world_ref = edit.base.draft.world_ref;
    const signature = JSON.stringify(args);
    if (edit.request?.signature !== signature) edit.request = { signature, key: crypto.randomUUID() };
    let result;
    try {
      result = await ask("world.submit", { ...args, idempotency_key: edit.request.key });
    } catch (error) {
      if (["DRAFT_VERSION_CONFLICT", "WORLD_DRAFT_VERSION_CONFLICT", "HEAD_CONFLICT", "DRAFT_WORLD_REVIEW_REQUIRED"].includes(error.code)) {
        await loadWorld(context).catch(() => {});
      }
      feedback(context, errorText(error));
      return;
    }
    if (!active(context)) return;
    if (worldEdit === edit) worldEdit = null;
    const receipt = "已提交世界草稿修订 " + short(refId(result.revision_ref));
    try {
      await loadWorld(context);
      await readHistory(context);
      feedback(context, receipt);
    } catch {
      feedback(context, receipt + "。当前页面刷新失败。");
    }
  }

  async function compareWorld(context) {
    const data = context.world;
    const comparison = await ask("world.compare", { left_ref: data.draft.prior_ref, right_ref: data.revision_ref });
    if (!active(context)) return;
    const sides = [["上一修订", comparison.left], ["当前修订", comparison.right]].map(([name, side]) =>
      `<section><b>${name} · ${html(short(refId(side.revision_ref)))}</b>${comparison.changed_fields.map((key) =>
        `<h4>${html(worldFields[key] || key)}</h4>${prose(asText(side.draft.fields[key]) || "此版未填写")}`).join("")}</section>`);
    World.showComparison(`<h3>世界草稿版本对照</h3><div class="atlas-changes">${sides.join("")}</div>`);
  }

  function pageButtons(name, cursor, trail) {
    if (!cursor && trail.length === 1) return "";
    return toolbar(click("上一页", name + "-prev", "", "", trail.length === 1) +
      '<span class="mono">第 ' + trail.length + " 页</span>" +
      click("下一页", name + "-next", "", "", !cursor));
  }
  const position = (scene) => "第 " + scene.volume + " 卷 · 第 " + scene.chapter + " 章 · 场景 " + scene.position;

  function drawScenes(context) {
    const { scenes = [], next_cursor: cursor } = context.scenePage || {};
    const list = scenes.map((scene) => {
      const current = context.scene?.id === scene.scene_id;
      return click("<span>" + html(scene.title) +
        '<small class="cellsub">' + html(position(scene)) + '</small></span><span class="mono">' +
        html(scene.revision_number == null ? "—" : "第 " + scene.revision_number + " 版") +
        "</span><span>" + (scene.has_prose === false ? "待写" : "作者草稿") + "</span>", "scene", scene.scene_id,
        "row actionrow" + (current ? " focus" : ""), false, current);
    }).join("");
    content(context, "scenes", (list || textPanel("此页暂无场景草稿。")) + pageButtons("scenes", cursor, context.sceneTrail));
  }
  async function readScenes(context, trail = [null]) {
    const input = { limit: context.name === "overview" ? 4 : 20 };
    if (trail.at(-1)) input.cursor = trail.at(-1);
    const data = await ask("scene.list", input);
    if (!active(context)) return;
    context.scenePage = data;
    context.sceneTrail = trail;
    drawScenes(context);
  }

  function editorKey(id, view) {
    const world = view.world_ref;
    return world && view.editor_id && [world.work_id, world.branch_id, view.editor_id, id].join("/");
  }
  function readLocalEdit(key) {
    if (!key) return null;
    try { return JSON.parse(localStorage.getItem("nf.scene.edit." + key)); }
    catch { return null; }
  }
  function persistLocalEdit(key, editor) {
    if (!key) return false;
    try {
      if (editor) {
        const { body, note, reason, cursor, base, conflict, pending } = editor;
        localStorage.setItem("nf.scene.edit." + key, JSON.stringify({
          body, note, reason, cursor, conflict, pending, reviewed: false,
          base: { revision_ref: base.revision_ref, world_ref: base.world_ref,
            draft: { fields: { scene_text: base.draft?.fields.scene_text, editor_note: base.draft?.fields.editor_note } } },
        }));
      } else {
        localStorage.removeItem("nf.scene.edit." + key);
      }
      return true;
    } catch {
      return false;
    }
  }
  function editSignature(editor) {
    return editor && JSON.stringify([editor.body, editor.note, editor.reason, editor.base.revision_ref, editor.base.world_ref]);
  }
  function sameWorld(a, b) {
    return a && b && ["work_id", "branch_id", "world_revision_id"].every((key) => a[key] === b[key]);
  }
  function draftEditor(context, id, view) {
    const key = editorKey(id, view);
    const saved = key && (pendingEdits.get(key) || readLocalEdit(key));
    if (saved) pendingEdits.set(key, saved);
    const original = view.draft?.fields || {};
    const editor = saved || {
      body: inputText(original.scene_text), note: inputText(original.editor_note), reason: "",
      base: view, reviewed: false, pending: null,
    };
    const stale = refId(editor.base.revision_ref) !== refId(view.revision_ref) ||
      !sameWorld(editor.base.world_ref, view.world_ref) || editor.conflict;
    const warning = stale ? '<p>' + html("你的改稿基于先前版本。核对当前正文后，可保留改稿并换用当前基线。") + "</p>" +
      click("保留改稿并更新基线", "scene-rebase") : "";
    const worldReview = view.world_changed ? '<label><input type="checkbox" data-live-editor="reviewed"' +
      (editor.reviewed && !stale ? " checked" : "") + '> 我已核对草稿所用世界版本 ' +
      html(short(view.draft.world_ref?.world_revision_id)) + " 与当前世界版本 " +
      html(short(view.world_ref?.world_revision_id)) + "</label>" : "";
    context.editor = editor;
    return '<details class="in" data-live-edit' + (saved ? " open" : "") + '><summary>编辑场景草稿</summary>' +
      '<form data-live-scene-form>' + warning + worldReview +
      '<p><label>正文<textarea data-live-editor="body" rows="8" style="width:100%;resize:vertical">' +
      html(editor.body) + '</textarea></label></p><p><label>编辑备注<textarea data-live-editor="note" rows="3" style="width:100%;resize:vertical">' +
      html(editor.note) + '</textarea></label></p><p><label>修改原因 <input data-live-editor="reason" required value="' +
      html(editor.reason) + '"></label></p><p class="compact" data-local-draft role="status">' +
      (saved ? "已恢复本机待提交的编辑。" : "") + "</p>" +
      toolbar('<button type="submit" class="primary"' + (stale ? " disabled" : "") +
        ">提交修订</button>" + click("保存恢复点", "checkpoint-save") + click("查看恢复点", "checkpoint-list")) +
      slot("checkpoints", "") + "</form></details>";
  }

  function drawScene(context) {
    const { id, view } = context.scene;
    const draft = view.draft;
    if (!draft) {
      content(context, "scene", textPanel("场景没有可读草稿。"));
      content(context, "versions", textPanel("暂无历史修订。"));
      content(context, "comparison", "");
      context.editor = null;
      return;
    }
    const current = refId(view.revision_ref) === refId(view.current_ref);
    const placement = draft.fields?.placement;
    const summary = context.scenePage?.scenes?.find((scene) => scene.scene_id === id);
    const annotations = (view.annotations || []).filter((item) => typeof item.message === "string");
    const header = '<div class="in"><div class="over">' +
      html(placement ? position(placement) : "场景草稿") + '</div><h3 data-live-focus="scene" tabindex="-1">' +
      html(placement?.title || summary?.title || "场景草稿") + "</h3>" +
      detailRows([
        ["修订", refId(view.revision_ref)],
        ["记录", current ? "现行草稿" : "历史修订"],
        ["提交说明", draft.reason],
      ]) + "</div>";
    const text = '<div class="section">' + prose(draft.fields?.scene_text || "本修订暂无正文。") +
      (draft.fields?.editor_note ? "<h4>编辑备注</h4>" + prose(draft.fields.editor_note) : "") +
      (annotations.length ? "<h4>段落批注</h4>" + annotations.map((item) => {
        const location = item.current_paragraph == null ?
          ({ AMBIGUOUS: "有多处匹配", MISSING: "原段已不存在" }[item.anchor_status] || "待定位") :
          "第 " + (item.current_paragraph + 1) + " 段" + (item.anchor_status === "MOVED" ? " · 已重定位" : "");
        return '<p><small class="mono">' + html(location + (item.status === "RESOLVED" ? " · 已处理" : "")) +
          "</small></p>" + prose(item.message) + (item.current_paragraph == null && item.anchor?.excerpt ?
            "<blockquote>" + html(item.anchor.excerpt) + "</blockquote>" : "");
      }).join("") : "") + "</div>";
    context.editor = null;
    const original = draft.import_source ? '<div class="in">' +
      click("查阅旧稿原文", "import-source", "", "link") + slot("import-source", "") + "</div>" : "";
    const bookmark = context.openBookmark;
    const bookmarkNote = bookmark?.scene_id === id && refId(bookmark.revision_ref) === refId(view.revision_ref) &&
      bookmark.paragraph != null ? '<div class="in"><h4>所收藏的第 ' + (bookmark.paragraph + 1) + " 段</h4>" +
      prose(view.paragraphs[bookmark.paragraph]) + "</div>" : "";
    content(context, "scene", header + bookmarkNote + text + original + bookmarkEditor(view) + (current && view.can_submit ?
      annotationEditor(id, view, annotations) + draftEditor(context, id, view) +
      (placement && draft.fields.scene_text ? structureEditor(context, id, placement) : "") : ""));
    const previous = Boolean(draft.prior_ref);
    content(context, "versions", textPanel("当前查看的修订 " + short(refId(view.revision_ref))) +
      toolbar(click("上一修订", "scene-prior", "", "", !previous) +
        click("查看现行稿", "scene-latest", "", "", current) +
        click("打开版本对照 ↗", "scene-compare", "", "", !previous)) +
      (current && window.NovelHost?.current() ? toolbar(click("跨分支比较 ↗", "branch-scenes")) : ""));
    content(context, "comparison", "");
    if (context.scenePage) drawScenes(context);
  }

  function annotationEditor(sceneId, view, annotations) {
    const count = view.paragraphs?.length ?? 0;
    const open = annotations.filter((note) => note.status === "OPEN");
    const data = pendingNotes.get(editorKey(sceneId, view));
    if (!count && !open.length && !data) return "";
    const moved = data && refId(data.revision) !== refId(view.revision_ref);
    const anchorReview = data?.message && moved;
    return `<details class="in" ${data ? "open" : ""}><summary>处理段落批注</summary><form data-live-note-form>
      ${moved ? textPanel("场景已有更新，已保留批注输入。请在现行正文中重新确认要引用的段落。") : ""}
      ${count ? `<details><summary>核对段号</summary><ol>${view.paragraphs.map((paragraph) => `<li>${html(paragraph)}</li>`).join("")}</ol></details>` : ""}
      <p><label>待处理批注 <select name="annotation_id"><option value="">添加新批注</option>${open.map((note) =>
        `<option value="${html(note.annotation_id)}" ${note.annotation_id === data?.annotationId ? "selected" : ""}>${html(note.message.slice(0, 40))}</option>`).join("")}</select></label></p>
      ${count ? `<p><label>新批注段号 <input name="paragraph" type="number" min="1" max="${count}" value="${anchorReview ? "" : html(data?.paragraph ?? 1)}"></label></p>
      <p><label>新批注内容 <textarea name="message" rows="2" maxlength="1000">${html(data?.message)}</textarea></label></p>` : data?.message ? prose(data.message) : ""}
      <p><label>修改原因 <input name="reason" value="${html(data?.reason)}" required></label></p>
      ${view.world_changed ? '<p><label><input type="checkbox" name="reviewed" required>已核对当前世界版本</label></p>' : ""}
      <button class="primary" type="submit">提交批注更新</button></form></details>`;
  }

  function rememberNote(context, form) {
    const { id, view } = context.scene;
    const values = form.elements;
    const key = editorKey(id, view);
    const draft = { annotationId: values.annotation_id.value, paragraph: values.paragraph?.value || "",
      message: values.message?.value || "", reason: values.reason.value,
      revision: pendingNotes.get(key)?.revision ?? view.revision_ref };
    pendingNotes.set(key, draft);
    return draft;
  }

  async function submitAnnotation(context, form) {
    const { id, view } = context.scene;
    const values = form.elements;
    const draft = rememberNote(context, form);
    const annotationId = draft.annotationId;
    const paragraph = values.paragraph?.valueAsNumber;
    const message = values.message?.value.trim();
    if (!annotationId && (!Number.isInteger(paragraph) || paragraph < 1 || paragraph > view.paragraphs.length || !message)) {
      feedback(context, "请填写有效的段号和批注内容。");
      return;
    }
    const annotation = annotationId ? { action: "resolve", annotation_id: annotationId } :
      { action: "add", paragraph: paragraph - 1, message };
    const request = { scene_id: id, world_ref: view.world_ref, expected_ref: view.revision_ref,
      changes: { annotation }, reason: values.reason.value.trim() };
    if (values.reviewed?.checked) request.reviewed_draft_world_ref = view.draft.world_ref;
    const signature = JSON.stringify(request);
    if (context.noteRequest?.signature !== signature) context.noteRequest = { signature, key: crypto.randomUUID() };
    try {
      await ask("scene.submit", { ...request, idempotency_key: context.noteRequest.key });
    } catch (error) {
      if (["DRAFT_VERSION_CONFLICT", "HEAD_CONFLICT", "DRAFT_WORLD_REVIEW_REQUIRED"].includes(error.code)) {
        await readScene(context, id).catch(() => {});
      }
      throw error;
    }
    context.noteRequest = null;
    pendingNotes.delete(editorKey(id, view));
    if (!active(context)) return;
    const receipt = annotationId ? "批注已处理。" : "已提交段落批注。";
    try {
      await readScene(context, id);
      await readHistory(context);
      feedback(context, receipt);
    } catch {
      feedback(context, receipt + "当前页面刷新失败。");
    }
  }

  async function readScene(context, id, revisionRef = null) {
    const input = { scene_id: id };
    if (revisionRef) input.revision_ref = revisionRef;
    const view = await ask("scene.read", input);
    if (!active(context)) return;
    context.scene = { id, view };
    drawScene(context);
    if (!revisionRef && view.draft) {
      const key = editorKey("recent", view);
      try { if (key) localStorage.setItem("nf.scene.edit." + key, JSON.stringify(id)); } catch {}
    }
    if (context.editor?.cursor) restoreCursor(context);
    else focus(context, '[data-live-focus="scene"]');
  }

  async function compareScene(context) {
    const { id, view } = context.scene;
    const data = await ask("scene.compare", {
      scene_id: id, left_ref: view.draft.prior_ref, right_ref: view.revision_ref,
    });
    if (!active(context)) return;
    const changed = (data.changed_fields || []).map((key) => fields[key] || key);
    if (data.annotations_changed) changed.push("段落批注");
    const sides = [["上一修订", data.left], ["所选修订", data.right]].map(([label, side]) => {
      const values = side.draft?.fields || {};
      return "<section><b>" + label + " · " + html(short(refId(side.revision_ref))) + "</b>" +
        prose(values.scene_text || "暂无正文。") +
        (values.editor_note ? "<h4>编辑备注</h4>" + prose(values.editor_note) : "") + "</section>";
    }).join("");
    World.showComparison('<div class="in"><h3>版本对照</h3>' +
      textPanel(changed.length ? "变更项 " + changed.join("、") : "这两份修订的内容一致。") +
      '<div class="atlas-changes">' + sides + "</div></div>");
  }

  async function branchChoices(context) {
    const { work_id, branch_id } = context.scene.view.world_ref;
    const data = await ask("library.branchScopes", { work_id, branch_id });
    if (!active(context)) return;
    const relations = {
      CANDIDATE: ["试稿分支", ""],
      PARENT: ["上游分支", ""],
      REPAIR_SUCCESSOR: ["修订后的正史", "out"],
      REPAIR_PARENT: ["修订前的正史", "in"],
    };
    const options = data.branches.map((entry) => {
      const [label, direction] = relations[entry.relationship] || relations.CANDIDATE;
      return `<option value="${entry.branch_id}" data-direction="${direction}">${html(entry.title || label)} · ${short(entry.branch_id)}${entry.archived ? " · 已归档" : ""}</option>`;
    }).join("");
    content(context, "comparison", options ? `<form class="in" data-live-branch-compare>
      <label>比较分支<select name="branch">${options}</select></label>
      <label>正文方向<select name="direction"><option value="in">从选中分支引入当前分支</option>
      <option value="out">从当前分支送入选中分支</option></select></label>
      ${toolbar('<button type="submit">比较三份正文</button>')}</form>` + slot("branch-apply", "")
      : textPanel("当前书库没有可对照的分支。"));
    const form = context.root.querySelector("[data-live-branch-compare]");
    if (form) {
      const syncDirection = () => {
        const direction = form.elements.branch.selectedOptions[0]?.dataset.direction;
        if (direction) form.elements.direction.value = direction;
        form.elements.direction.disabled = Boolean(direction);
      };
      form.elements.branch.addEventListener("change", syncDirection);
      syncDirection();
    }
  }

  async function compareBranches(context, form) {
    const { id, view } = context.scene;
    const { work_id, branch_id } = view.world_ref;
    const other = form.elements.branch.value;
    const direction = form.elements.branch.selectedOptions[0]?.dataset.direction || form.elements.direction.value;
    const inbound = direction === "in";
    const selection = { work_id, scene_id: id, source_branch_id: inbound ? other : branch_id,
      target_branch_id: inbound ? branch_id : other };
    content(context, "branch-apply", "");
    const result = await ask("library.branchCompare", selection);
    if (!active(context)) return;
    context.branchComparison = { selection, result };
    const cards = [[result.base_kind === "LAST_TRANSFER" ? "上次采纳时的正文" : "分支建立时的正文", result.base],
      ["来源分支", result.source], ["目标分支", result.target]];
    const text = {
      READY: "这场正文可以提交为目标分支的草稿。",
      SOURCE_EMPTY: "来源分支没有正文。",
      ALREADY_SAME: "两条分支的现行正文一致。",
      SOURCE_UNCHANGED: "来源侧正文沿用分支建立时的版本。",
      CONFLICT: "目标正文已有独立变更。请在目标分支手工合并。",
      BASE_UNAVAILABLE: "这条旧分支缺少可验证的稿件基线。",
    }[result.status];
    World.showComparison('<div class="in"><h3>世界与场次的分支对照</h3>' + textPanel(text) +
      (result.world_differs ? textPanel("两侧世界状态或稿件的世界版本不同，提交前需核对。") : "") +
      '<div class="atlas-changes branch-changes">' + cards.map(([label, side]) => '<section><b>' + label + ' · ' +
        html(short(refId(side?.revision_ref))) + '</b>' + prose(side?.scene_text || "暂无正文。") + "</section>").join("") +
      "</div></div>");
    const ready = result.status === "READY" && result.can_submit;
    content(context, "branch-apply", textPanel(text) + (ready ? `<form class="in" data-live-branch-apply>
      ${result.world_differs ? '<label><input type="checkbox" name="world" required> 已核对两侧世界状态与正文所依版本</label>' : ""}
      <label>提交说明<input name="reason" required maxlength="10000"></label>
      ${toolbar('<button type="submit">提交目标分支草稿</button>')}</form>` : ""));
  }

  async function applyBranchScene(context, form) {
    const { selection, result } = context.branchComparison;
    const input = { ...selection, preview_hash: result.preview_hash, reason: form.elements.reason.value.trim(),
      acknowledge_world_difference: form.elements.world?.checked ?? false };
    await ask("library.branchApply", { ...input, idempotency_key: actionRequestKey(context, input) });
    if (selection.target_branch_id === context.scene.view.world_ref.branch_id) await readScene(context, selection.scene_id);
    else content(context, "branch-apply", "");
    feedback(context, "已提交为目标分支的草稿。");
  }

  function rememberEditor(context) {
    if (!active(context)) return;
    const { id, view } = context.scene;
    const { editor } = context;
    const key = editorKey(id, view);
    if (!key || !editor) return;
    const base = editor.base.draft?.fields || {};
    const changed = editor.body !== inputText(base.scene_text) || editor.note !== inputText(base.editor_note) ||
      editor.reason || editor.conflict;
    if (changed) {
      pendingEdits.set(key, editor);
    } else {
      pendingEdits.delete(key);
    }
    const saved = persistLocalEdit(key, changed ? editor : null);
    const status = context.root.querySelector("[data-local-draft]");
    if (status) status.textContent = !changed ? "" :
      saved ? "已在本机保存，待提交。" : "本机写入失败，改稿仍在当前窗口。";
  }

  function rememberCursor(context) {
    const field = context.root.querySelector('[data-live-editor="body"]');
    if (!context.editor || !field) return;
    context.editor.cursor = { start: field.selectionStart, end: field.selectionEnd, scroll: Math.round(field.scrollTop) };
  }

  function restoreCursor(context) {
    const field = context.root.querySelector('[data-live-editor="body"]');
    if (!field) return;
    const { start, end, scroll } = context.editor.cursor;
    field.focus({ preventScroll: true });
    field.setSelectionRange(start, end);
    field.scrollTop = scroll;
  }

  async function checkpoints(context, save) {
    const { id } = context.scene;
    if (save) await saveCheckpoint(context);
    const { checkpoints: items } = await ask("scene.checkpointList", { scene_id: id });
    content(context, "checkpoints", items.length ? dates(items.map((item) => [
      html(moment(item.created_at)), html(short(refId(item.base_ref))) + " " +
        click("恢复此副本", "checkpoint-read", item.checkpoint_id, "link"),
    ])) : textPanel("此场暂无已保存的恢复点。"));
    if (save) feedback(context, "已保存私有恢复点。");
  }

  async function saveCheckpoint(context) {
    rememberCursor(context);
    const { base, body, note, reason, cursor } = context.editor;
    return ask("scene.checkpointSave", {
      scene_id: context.scene.id, base_ref: base.revision_ref, world_ref: base.world_ref, body, note, reason, cursor,
    });
  }

  async function restoreCheckpoint(context, checkpoint_id) {
    const { id, view } = context.scene;
    const item = await ask("scene.checkpointRead", { scene_id: id, checkpoint_id });
    const base = await ask("scene.read", { scene_id: id, revision_ref: item.base_ref });
    if (!active(context)) return;
    if (pendingEdits.has(editorKey(id, view))) await saveCheckpoint(context);
    if (!active(context)) return;
    context.editor = {
      base: { ...base, world_ref: item.world_ref }, body: item.body, note: item.note,
      reason: item.reason, cursor: item.cursor, reviewed: false, pending: null,
    };
    rememberEditor(context);
    drawScene(context);
    if (context.editor.cursor) restoreCursor(context);
    feedback(context, "已打开此恢复点。核对现行稿后可继续修改。");
  }

  async function submitScene(context) {
    const { id, view } = context.scene;
    const { editor } = context;
    if (!editor || editor.conflict || !view.can_submit ||
      refId(editor.base.revision_ref) !== refId(view.revision_ref) ||
      !sameWorld(editor.base.world_ref, view.world_ref)) return;
    const reason = editor.reason.trim();
    if (!reason) {
      feedback(context, "请填写修改原因。");
      return;
    }
    const saved = view.draft.fields;
    const changes = {};
    for (const [key, value] of [["scene_text", editor.body], ["editor_note", editor.note]]) {
      if (value === inputText(saved[key])) continue;
      const limit = key === "editor_note" ? 16000 : 8000;
      if (!value || [...value].length > limit) {
        feedback(context, fields[key] + "须为 1 至 " + limit + " 字符。");
        return;
      }
      changes[key] = value;
    }
    if (!Object.keys(changes).length) {
      feedback(context, "正文或编辑备注尚未修改。");
      return;
    }
    const input = { scene_id: id, world_ref: view.world_ref, expected_ref: view.revision_ref, changes, reason };
    if (view.world_changed) {
      if (!editor.reviewed) {
        feedback(context, "请先核对不同的世界版本。");
        return;
      }
      input.reviewed_draft_world_ref = view.draft.world_ref;
    }
    const signature = JSON.stringify(input);
    if (editor.pending?.signature !== signature) editor.pending = { signature, key: crypto.randomUUID() };
    const submittedEdit = editSignature(editor);
    rememberEditor(context);
    try {
      await ask("scene.submit", { ...input, idempotency_key: editor.pending.key });
    } catch (error) {
      if (!active(context)) return;
      const code = error?.code || error?.message;
      if (!["HEAD_CONFLICT", "DRAFT_VERSION_CONFLICT", "DRAFT_WORLD_REVIEW_REQUIRED"].includes(code)) throw error;
      editor.conflict = true;
      editor.reviewed = false;
      rememberEditor(context);
      drawScene(context);
      try { await readScene(context, id); } catch { /* A later refresh can retry the read. */ }
      feedback(context, "版本已有变化。改稿和修改原因均已保留。");
      return;
    }
    if (context.epoch === connectionEpoch) {
      const key = editorKey(id, view);
      if (editSignature(pendingEdits.get(key)) === submittedEdit) pendingEdits.delete(key);
      if (editSignature(readLocalEdit(key)) === submittedEdit) persistLocalEdit(key, null);
    }
    if (!active(context)) return;
    context.editor = null;
    try {
      await readScene(context, id);
      await readScenes(context);
      feedback(context, "场景修订已提交。");
    } catch {
      content(context, "scene", textPanel("修订已提交。可刷新后读取现行稿。"));
      feedback(context, "已保存修订，暂时无法重新读取。");
    }
  }

  async function rebaseScene(context) {
    const { id } = context.scene;
    await readScene(context, id);
    if (!active(context)) return;
    const { view } = context.scene;
    const editor = pendingEdits.get(editorKey(id, view));
    if (!editor || !view.can_submit) return;
    const original = editor.base.draft?.fields || {};
    const current = view.draft.fields;
    if (editor.body === inputText(original.scene_text)) editor.body = inputText(current.scene_text);
    if (editor.note === inputText(original.editor_note)) editor.note = inputText(current.editor_note);
    editor.base = view;
    editor.pending = null;
    editor.reviewed = false;
    editor.conflict = false;
    rememberEditor(context);
    drawScene(context);
    focus(context, '[data-live-editor="body"]');
    feedback(context, "改稿保留在输入框中。请与当前正文对照后提交。");
  }

  function continuityHistoryDetail(entry) {
    if (entry.topic === "canon.promoted" && Number.isInteger(entry.epoch)) {
      return " <small>正史第 " + entry.epoch + " 版</small>";
    }
    if (!entry.topic.startsWith("continuity.")) return "";
    const details = [];
    if (entry.operation === "APPEND") details.push("追加");
    if (entry.operation === "REVISE") details.push("修订");
    if (Number.isInteger(entry.volume_count)) details.push(`${entry.volume_count} 卷`);
    if (Number.isInteger(entry.selection_epoch)) details.push(`选用第 ${entry.selection_epoch} 版`);
    if (entry.decision === "APPROVED") details.push("通过");
    if (entry.decision === "CHANGES_REQUIRED") details.push("退回修改");
    return details.length ? " <small>" + html(details.join(" · ")) + "</small>" : "";
  }

  function drawHistory(context) {
    const { entries, next_cursor: cursor } = context.historyPage;
    const items = entries.length ? dates(entries.map((entry) => [
      html(moment(entry.created_at)), html(entry.label || entry.topic) +
      (entry.historical_canon ? ' <small>旧正史 · ' + html(short(entry.world_ref.branch_id)) + "</small>" : "") +
      (entry.revision_ref ? ' <small class="mono">' + html(short(refId(entry.revision_ref))) + "</small>" : "") +
      continuityHistoryDetail(entry) +
      (entry.author_draft_ref ? ' <small class="mono">来源作者稿 ' + html(short(refId(entry.author_draft_ref))) + "</small>" : "") +
      (entry.batch_id && entry.total != null ? ' <small>' + html(`${entry.next_index} / ${entry.total} 场 · 批次 ${short(entry.batch_id)}`) + "</small>" : "") +
      (entry.scene_count != null ? " <small>" + html(`${entry.scene_count} 场 · 批次 ${entry.batch_id}`) + "</small>" : "") +
      (entry.operation_id && !entry.historical_canon ? " " + click("查阅变更来源", "structure-record", entry.operation_id, "link") : "") +
      (entry.entry_id && entry.channel && !entry.historical_canon ? " " + click(html(entry.channel + " · " + entry.unit), "publication-history", entry.event_id, "link") : "") +
      (checkStates[entry.status] ? " " + badge(checkStates[entry.status], entry.status === "CLEAR" ? "" : "warn") : "") +
      (entry.topic === draftTopic && entry.revision_ref && !entry.historical_canon ? " " +
        click("查阅此修订", "history-draft", entry.event_id, "link") : "") +
      (entry.can_read_evidence && (entry.topic !== draftTopic || entry.historical_canon) ?
        " " + click("查阅依据", "evidence", entry.event_id, "link") : "") +
      (entry.source_draft_ref ? " " + click("查阅转入原稿", "evidence-source", entry.event_id, "link") : ""),
    ])) : textPanel("此页没有可显示的生产记录。");
    const scopeNote = context.branchOnlyHistory ? textPanel("当前服务提供本分支日志。新版服务提供卷间审阅原件。") : "";
    if (context.branchOnlyHistory) {
      for (const option of context.root.querySelectorAll(
        '[data-live-history-filter] option[value="continuity.reviewed"], [data-live-history-filter] option[value="continuity.published"]'
      )) option.disabled = true;
    }
    content(context, "history", scopeNote + items + pageButtons("history", cursor, context.historyTrail));
  }
  function historyFocused(context) {
    const focus = document.activeElement;
    return context.root.contains(focus) && Boolean(focus.closest('[data-live-slot="history"], [data-live-slot="evidence"]'));
  }
  async function readHistory(context, trail = [null], background = false) {
    const serial = (context.historySerial || 0) + 1;
    context.historySerial = serial;
    if (!background) context.evidenceRequest = (context.evidenceRequest || 0) + 1;
    const input = { limit: context.name === "overview" ? 5 : 20 };
    if (trail.at(-1)) input.cursor = trail.at(-1);
    if (context.name === "manuscript") input.section = "MANUSCRIPT";
    if (context.historyTopic) input.topic = context.historyTopic;
    if (!context.branchOnlyHistory) input.scope = "CANON_LINEAGE";
    let data;
    try {
      try {
        data = await ask("world.history", input);
      } catch (error) {
        if (error.code !== "INVALID_ARGUMENT" || !input.scope || input.cursor ||
            !active(context) || serial !== context.historySerial) throw error;
        delete input.scope;
        data = await ask("world.history", input);
        if (active(context) && serial === context.historySerial) context.branchOnlyHistory = true;
      }
    } catch (error) {
      if (active(context) && serial === context.historySerial) {
        if (background && ["VIEW_DENIED", "UNAUTHENTICATED"].includes(error.code)) {
          context.historyPage = null;
          context.evidence = null;
          context.evidenceRequest = (context.evidenceRequest || 0) + 1;
          content(context, "history", textPanel("当前连接已无权查阅这些记录。"));
          content(context, "evidence", "");
        }
        throw error;
      }
      return;
    }
    if (!active(context) || serial !== context.historySerial) return;
    const open = background ? context.evidence : null;
    const byId = new Map(data.entries.map((item) => [item.event_id, item]));
    const openEntry = open && byId.get(open.event.event_id);
    const keepOpen = open && (open.view === "source_draft" ? openEntry?.source_draft_ref : openEntry?.can_read_evidence);
    if (background) {
      if (context.busy || JSON.stringify(context.historyPage) === JSON.stringify(data)) return;
      const lostAccess = context.historyPage?.entries.some((prior) => {
        const next = byId.get(prior.event_id);
        return (prior.historical_canon && !next) ||
          (prior.can_read_evidence && next && !next.can_read_evidence) ||
          (prior.source_draft_ref && !next?.source_draft_ref);
      });
      if (historyFocused(context) && !lostAccess && (!open || keepOpen)) return;
    }
    context.historyPage = data;
    context.historyTrail = trail;
    drawHistory(context);
    if (!keepOpen) {
      if (open) context.evidenceRequest = (context.evidenceRequest || 0) + 1;
      context.evidence = null;
      content(context, "evidence", "");
    }
  }

  function historyDraftBody(values, annotations, scene) {
    if (!scene) return Object.entries(values).map(([key, value]) =>
      "<h4>" + html(worldFields[key] || key) + "</h4>" + prose(asText(value))).join("");
    const notes = (annotations || []).filter((note) => typeof note.message === "string").map((note) =>
      prose(note.message) + detailRows([["批注状态", note.status === "RESOLVED" ? "已处理" : "待处理"]]));
    return prose(values.scene_text || "此版暂无正文。") +
      (values.editor_note ? "<h4>编辑备注</h4>" + prose(values.editor_note) : "") +
      (notes.length ? "<h4>段落批注</h4>" + notes.join("") : "");
  }

  async function readHistoryDraft(context, event) {
    const serial = context.historySerial;
    const input = { revision_ref: event.revision_ref };
    if (event.scene_id) input.scene_id = event.scene_id;
    let view;
    try {
      view = await ask(event.scene_id ? "scene.read" : "world.read", input);
    } catch (error) {
      if (active(context) && serial === context.historySerial) throw error;
      return;
    }
    if (!active(context) || serial !== context.historySerial) return;
    const draft = view.draft;
    const values = draft.fields;
    const title = values.placement?.title || "世界草稿";
    const body = historyDraftBody(values, view.annotations, Boolean(event.scene_id));
    World.showComparison("<h3>" + html(title) + " · 历史修订</h3>" +
      detailRows([["修订", refId(view.revision_ref)], ["世界版本", draft.world_ref.world_revision_id],
        ["提交说明", draft.reason]]) + body);
  }

  async function readEvidence(context, event, trail = [null], sceneIndex = null, view = null) {
    const request = (context.evidenceRequest || 0) + 1;
    context.evidenceRequest = request;
    const current = () => active(context) && context.evidenceRequest === request;
    const input = { event_id: event.event_id };
    if (event.historical_canon) input.scope = "CANON_LINEAGE";
    if (sceneIndex !== null) input.scene_index = sceneIndex;
    if (view !== null) input.view = view;
    if (trail.at(-1) !== null) input.offset = trail.at(-1);
    let data;
    try {
      data = await ask("world.evidence", input);
    } catch (error) {
      if (current()) throw error;
      return;
    }
    if (!current()) return;
    const item = data.content || {};
    context.evidence = { event, trail, index: sceneIndex, view, next: item.next_offset ?? null };
    let body;
    if (data.kind === "AUTHOR_SCENE_DRAFT" || data.kind === "AUTHOR_WORLD_DRAFT") {
      body = detailRows([["原稿保存版本", item.world_ref.world_revision_id], ["提交说明", item.reason]]) +
        historyDraftBody(item.fields, item.annotations, data.kind === "AUTHOR_SCENE_DRAFT");
    } else if (typeof item.text === "string") {
      const returnLabel = data.kind.startsWith("CONTINUITY_") ? "返回审阅记录" : "返回判定记录";
      body = prose(item.text) + (view === "original_review" ? click(returnLabel, "evidence-index", "", "link") : "");
    } else if (data.kind.startsWith("CONTINUITY_")) {
      const details = [["引用定稿卷", item.release_refs.length], ["条目数", item.total_items],
        ["候选版本", refId(item.candidate_ref)]];
      if (item.decision) details.push(["独立审阅", item.decision === "APPROVED" ? "通过" : "退回修改"],
        ["交付原文章场数", item.read_scene_count], ["阅读记录", refId(item.reading_ref)]);
      if (item.selection_epoch) details.push(["选用代次", item.selection_epoch]);
      body = detailRows(details) + (item.reason || item.revision_reason ? prose(item.reason || item.revision_reason) : "") +
        (item.original_review_ref ? click("查阅原始评审回复", "evidence-original", "", "link") : "") +
        item.items.map((continuity) => "<details><summary>第 " + html(continuity.volume_ordinal) + " 卷 · " +
          (continuity.evidence_status === "HISTORICAL_SOURCE_ONLY" ? "仅作历史来源 · " : "") +
          html(continuity.interpretation) + "</summary>" +
          prose(asText({ 原文依据: continuity.source_texts, 世界记录: continuity.source_events })) + "</details>").join("");
    } else if (data.kind === "EXTERNAL_BOOK_COMPLETION_ASSIGNMENT") {
      body = detailRows([["定稿卷数", item.volumes.length], ["审读章场数", item.scene_count],
        ["整书版本校验值", item.edition_sha256], ...editionHistoryDetails(item)]);
    } else if (data.kind === "EXTERNAL_BOOK_COMPLETION_DECISION") {
      body = detailRows([["评审来源", item.reviewer], ["审读章场数", item.scene_count],
        ["结论", item.advice.decision === "COMPLETE" ? "全书完结" : "仍需续写"],
        ["整书版本校验值", item.edition_sha256], ...editionHistoryDetails(item)]) +
        prose(item.advice.reason) + item.advice.unfulfilled_commitments.map((finding) =>
          "<details><summary>" + html(finding.commitment) + "</summary>" + prose(finding.missing_outcome) +
          prose(finding.continuation_goal) + "</details>").join("") +
        item.items.map((reading) => "<details><summary>" + html("原文 · " + short(reading.scene_id)) +
          "</summary>" + prose(reading.quote) + "</details>").join("") +
        click("查阅原始评审回复", "evidence-original", "", "link");
    } else if (Array.isArray(item.scenes)) {
      body = detailRows([["冻结场景数", item.total_scenes], ["交付状态", item.delivery_status]]) +
        item.scenes.map((scene) => click(html(scene.title || "查阅场景 " + ((scene.ordinal ?? scene.scene_index) + 1)),
          "evidence-scene", scene.scene_index, "link")).join(" ");
    } else if (data.kind === "SCENE_PLAN") {
      body = prose(item.literary_purpose);
    } else if (data.kind === "REVIEW_REPORT") {
      const dimensions = { FACT: "事实", EPISTEMIC: "角色认知", LITERARY: "文学", CONTINUITY: "连续性", STYLE: "文风" };
      const verdicts = { PASS: "通过", CHANGES_REQUESTED: "退修", UNDETERMINED: "待裁决" };
      body = detailRows([["审读面", dimensions[item.dimension]], ["结论", verdicts[item.outcome]], ["问题数", item.total_items]]) +
        prose(item.summary) + item.items.map((issue) =>
          "<details><summary>" + html(issue.description) + "</summary>" + prose(issue.suggested_change) + "</details>").join("");
    } else if (data.kind === "EDITORIAL_DECISION") {
      const categories = { issue_decisions: "问题处理", scene_functions: "章场作用", considered_options: "方案对照" };
      body = prose(item.summary) + item.items.map(({ section, record }) => "<details><summary>" +
        html(record.summary || record.function || categories[section]) + "</summary>" +
        (record.reason ? prose(record.reason) : "") + prose(asText(record)) + "</details>").join("");
    } else if (data.kind === "EDITORIAL_APPROVAL" || data.kind === "EDITORIAL_SESSION") {
      body = detailRows([["章场数", item.scene_count], ["提交时间", moment(item.recorded_at)]]) +
        (item.subject_sha256 ? detailRows([["批准状态", item.disposition === "ACCEPTED" ? "已批准" : item.disposition],
          ["获批正文清单校验值", item.subject_sha256]]) : "") +
        (item.unresolved_choices || []).map((choice) => prose(choice)).join("");
    } else if (Array.isArray(item.items)) {
      body = detailRows([["记录数", item.total_items], ["核对状态", checkStates[item.status]]]) +
        item.items.map((finding) => "<details><summary>" + html(finding.summary || finding.section) +
          "</summary>" + prose(asText(finding.record ?? finding)) + "</details>").join("");
    } else {
      body = "<details><summary>查看回执内容</summary>" + prose(asText(item)) + "</details>";
    }
    content(context, "evidence", '<section class="in"><h3 tabindex="-1" data-live-focus="evidence">' +
      html(item.title || (view === "source_draft" ? "转入前的原稿" : event.label) || data.kind) + "</h3>" +
      detailRows([["依据版本", refId(data.artifact_ref)], ["世界版本", event.world_ref?.world_revision_id]]) +
      body + pageButtons("evidence", item.next_offset, trail) +
      (sceneIndex === null ? "" : click("返回冻结目录", "evidence-index", "", "link")) + "</section>");
    focus(context, '[data-live-focus="evidence"]');
  }

  function editionHistoryDetails(item) {
    const rows = [];
    const orderRefs = item.continuity_ref ? [item.continuity_ref] : item.reviewed_order_refs;
    if (orderRefs?.length) rows.push(["卷序依据", orderRefs.map(refId).join(" · ")]);
    if (item.retired_volumes?.length) rows.push(["退役卷版本", item.retired_volumes
      .map((volume) => "第 " + volume.ordinal + " 卷 " + refId(volume.release_ref)).join(" · ")]);
    return rows;
  }

  function drawTask(context) {
    const { workflow, taskId } = context;
    const task = (workflow.recent_tasks || []).find((item) => item.task_id === taskId);
    content(context, "task", task
      ? '<div class="in">' + badge(html(taskState(task)), task.blocker_reason ? "warn" : "") +
        '<h3 tabindex="-1" data-live-focus="task">' + html(stageTitle(task)) + "</h3>" +
        detailRows([
          ["任务 ID", task.task_id], ["处理角色", task.role_id], ["任务代际", task.generation],
          ["优先级", priorityLabels[task.priority]],
          ["最近更新", moment(task.updated_at)], ["受阻原因", reasons[task.blocker_reason] || task.blocker_reason],
          ["受阻时间", task.blocked_since ? moment(task.blocked_since) : null],
          ["最早重试时间", task.retry_not_before ? moment(task.retry_not_before) : null],
        ]) + taskPriority(task) + taskCancellation(task) + "</div>"
      : textPanel("暂无选中的任务。"));
  }

  const priorityLabels = { "-1": "低", 0: "常规", 1: "高" };
  const operatorToken = '<label>分支管理员凭据<input name="token" type="password" ' +
    'minlength="16" maxlength="256" autocomplete="off" required></label>';

  function queueIntake(queue) {
    if (!queue || queue.archived || !window.NovelHost?.current()) return "";
    const action = queue.paused ? "重新开放领取" : "暂停领取";
    return `<details class="in"><summary>${action}</summary>
      <p>保留运行中的任务，原任务期限照常计算。</p>
      <form data-live-queue-intake data-paused="${!queue.paused}" data-version="${queue.version}">
        ${operatorToken}${toolbar(`<button type="submit">${action}</button>`)}
      </form></details>`;
  }

  function archiveForm(queue) {
    if (queue?.branch_kind !== "CANDIDATE" || !window.NovelHost?.current()) return "";
    const action = queue.archived ? "解除归档" : "归档试稿分支";
    return `<details class="in"><summary>${action}</summary>
      <p>归档保留现行稿和历史，暂停稿件写入与任务领取。解除归档后可按需开放任务领取。</p>
      <form data-live-branch-archive data-archived="${!queue.archived}" data-version="${queue.version}">
        ${operatorToken}${toolbar(`<button type="submit">${action}</button>`)}
      </form></details>`;
  }

  function taskPriority(task) {
    if (!window.NovelHost?.current() || !["READY", "BLOCKED"].includes(task.state)) return "";
    const options = [1, 0, -1].map((value) =>
      `<option value="${value}"${value === task.priority ? " selected" : ""}>${priorityLabels[value]}</option>`).join("");
    return `<details><summary>调整优先级</summary>
      <form data-live-task-priority data-task="${task.task_id}" data-generation="${task.generation}" data-version="${task.priority_version}">
        <label>优先级 <select name="priority">${options}</select></label>
        ${operatorToken}${toolbar('<button type="submit">保存优先级</button>')}
      </form></details>`;
  }

  async function changeQueue(context, form) {
    const token = form.elements.token.value;
    form.elements.token.value = "";
    const expected_version = Number(form.dataset.version);
    const intake = form.matches("[data-live-queue-intake]");
    const args = intake ? { paused: form.dataset.paused === "true", expected_version }
      : { task_id: form.dataset.task, generation: Number(form.dataset.generation),
          priority: Number(form.elements.priority.value), expected_version };
    const action = intake ? "production.queueIntake" : "production.taskPriority";
    await ask(action, { ...args, token, idempotency_key: actionRequestKey(context, args) });
    await readQueue(context);
    feedback(context, intake ? (args.paused ? "当前分支已暂停领取。" : "当前分支已开放领取。") : "任务优先级已更新。");
  }

  async function archiveBranch(context, form) {
    const token = form.elements.token.value;
    form.elements.token.value = "";
    const args = { archived: form.dataset.archived === "true", expected_version: Number(form.dataset.version) };
    await ask("production.branchArchive", { ...args, token, idempotency_key: actionRequestKey(context, args) });
    await readQueue(context);
    feedback(context, args.archived ? "当前试稿分支已归档。" : "当前试稿分支已解除归档。");
  }

  function taskCancellation(task) {
    if (!["READY", "RUNNING", "BLOCKED", "WAITING", "WAITING_REVIEW", "PAUSED", "RESULT_STORED", "VALIDATING"].includes(task.state)) {
      return "";
    }
    return `<details><summary>取消此任务</summary>
      <form data-live-task-cancel data-task="${task.task_id}" data-generation="${task.generation}">
        <label>分支管理员凭据<input name="token" type="password" minlength="16" maxlength="256" autocomplete="off" required></label>
        <label>取消原因<input name="reason" maxlength="10000" required></label>
        ${toolbar('<button type="submit">确认取消本代任务</button>')}
      </form></details>`;
  }

  async function cancelTask(context, form) {
    const token = form.elements.token.value;
    form.elements.token.value = "";
    const args = { task_id: form.dataset.task, generation: Number(form.dataset.generation),
      reason: form.elements.reason.value.trim() };
    await ask("production.taskCancel", { ...args, token, idempotency_key: actionRequestKey(context, args) });
    await readQueue(context);
    feedback(context, "此代任务已取消。已经发出的模型调用仍按原流程对账。");
  }
  function drawQueue(context) {
    const data = context.workflow;
    const recent = data.recent_tasks || [];
    const tasks = recent.map((task) => {
      const current = task.task_id === context.taskId;
      const label = html(stageTitle(task));
      return click("<span>" + label + '<small class="cellsub">' + html(moment(task.updated_at)) +
        "</small></span><span>" + badge(html(taskState(task)), task.blocker_reason ? "warn" : "") +
        "</span><span>" + html(task.role_id || "—") + "</span>", "task", task.task_id,
        "row actionrow" + (current ? " focus" : ""), false, current);
    }).join("");
    content(context, "queue-state", badge(html(statusTitle(data.workflow_state))) +
      (data.queue?.paused && data.workflow_state !== "INTAKE_PAUSED" ? badge("暂停领取", "warn") : "") +
      (data.queue?.archived ? badge("已归档") : ""));
    content(context, "tasks", (tasks || textPanel("此分支暂无任务。")) +
      (data.recent_tasks_truncated ? textPanel("显示调度服务返回的最近 " + recent.length + " 项任务。") : ""));
    content(context, "summary", '<div class="in">' + detailRows([
      ["就绪", data.ready_count], ["运行中", data.counts?.RUNNING], ["等待复核", data.pending_review_count],
      ["等待作者决定", data.pending_author_approval_count],
      ...Object.entries(data.blockers || {}).map(([state, count]) => [statusTitle(state), count]),
    ]) + "</div>");
    content(context, "queue-intake", queueIntake(data.queue) + archiveForm(data.queue));
    const submitPlan = context.root.querySelector('[data-live-action="plan-submit"]');
    if (submitPlan) submitPlan.disabled = Boolean(data.queue?.archived);
    drawTask(context);
  }
  async function readQueue(context) {
    const data = await ask("world.workflow", {});
    if (!active(context)) return;
    context.workflow = data;
    if (!data.recent_tasks?.some((task) => task.task_id === context.taskId)) {
      context.taskId = data.recent_tasks?.[0]?.task_id;
    }
    drawQueue(context);
  }

  async function initial(context) {
    const protect = (slotName, task, extras = []) => task.catch((error) => {
      for (const name of [slotName, ...extras]) content(context, name, textPanel(errorText(error)));
    });
    const common = protect("history", readHistory(context));
    if (context.name === "overview") {
      await Promise.all([
        common,
        protect("world", loadWorld(context)),
        loadSlot(context, "stats", "world.workflow", {}, (data) => overviewWorkflow(context, data)),
        protect("scenes", readScenes(context)),
      ]);
      if (!context.root.querySelector('[data-live-slot="stages"] .stagebar')) {
        content(context, "stages", textPanel("调度摘要暂不可用。"));
        content(context, "blockers", textPanel("阻塞状态暂不可用。"));
      }
    } else if (context.name === "manuscript") {
      const id = targetScene;
      targetScene = null;
      const loadManuscript = async () => {
        await readScenes(context);
        if (!active(context)) return;
        const recent = readLocalEdit(editorKey("recent", window.NovelHost?.current() || {}));
        const sceneId = id || context.scene?.id || recent || context.scenePage?.scenes?.[0]?.scene_id;
        if (sceneId) await protect("scene", readScene(context, sceneId), ["versions"]);
      };
      const publication = context.root.querySelector('[data-live-slot="publication-list"]') ?
        protect("publication-list", Promise.all([listPublications(context), listFrozenForPublication(context)])) : null;
      await Promise.all([common, protect("scenes", loadManuscript()), publication]);
    } else {
      await Promise.all([common, protect("tasks", readQueue(context), ["summary", "task"])]);
    }
  }

  async function perform(context, action, key) {
    const { scene, historyPage, scenePage, evidence } = context;
    switch (action) {
      case "refresh": return initial(context);
      case "genre-read": return readGenre(context);
      case "genre-history": return genreHistory(context);
      case "genre-restore": {
        const selection = context.root.querySelector("[data-genre-history]").value;
        const ref = selection === "initial" ? null : context.genre.history.get(selection);
        if (ref === undefined) throw Error("请选择需要恢复的旧配置。");
        return previewGenre(context, { kind: "restore", revision_ref: ref });
      }
      case "genre-apply": return applyGenre(context);
      case "genre-add": case "genre-remove-custom": {
        const change = genreChange(context);
        if (action === "genre-add") {
          const input = context.root.querySelector('[name="custom_label"]');
          const label = input.value.trim();
          if (!label) throw Error("请填写字段名称。");
          const id = "custom_" + crypto.randomUUID().replaceAll("-", "").slice(0, 16);
          context.genre.custom[id] = label;
          input.value = "";
        } else {
          delete context.genre.custom[key];
          delete change.values[key];
        }
        const profile = context.genre.preview?.profile || context.genre.base.profile;
        const fields = { ...profile.fields };
        if (action === "genre-remove-custom") delete fields[key];
        drawGenreFields(context, { ...profile, fields }, change);
        return;
      }
      case "completion-load": {
        const button = context.root.querySelector(`[data-live-action="completion-load"][data-live-key="${key}"]`);
        return loadCompletionChoices(context, key, button.dataset.next === "yes");
      }
      case "completion-add": case "completion-up": case "completion-down": case "completion-remove":
        return changeCompletionOrder(context, action, key);
      case "completion-export": return exportCompletion(context, key === "selected");
      case "world-compare": return compareWorld(context);
      case "world-rebase":
        worldEdit.base = context.world;
        worldEdit.request = null;
        content(context, "world", worldOverview(context.world));
        return;
      case "plan-preview": return checkPlan(context, false);
      case "plan-submit": return checkPlan(context, true);
      case "import-stage": return stageImport(context);
      case "import-apply": return applyImport(context);
      case "import-world-check": return checkImportWorld(context);
      case "import-rebase": return showImportProgress(context, await ask("world.importRebase", context.importRebase));
      case "import-source": return readImportSource(context);
      case "import-withdraw-preview": return withdrawImport(context, false);
      case "import-withdraw": return withdrawImport(context, true);
      case "import-extractions": return listImportExtractions(context);
      case "import-extractions-next": return listImportExtractions(context, context.importExtractions.next_cursor);
      case "draft-search-hit": return openDraftSearchHit(context, Number(key));
      case "draft-search-first": return searchDrafts(context, context.draftSearch.keyword);
      case "draft-search-next": return searchDrafts(context, context.draftSearch.keyword, context.draftSearch.next_cursor);
      case "bookmark-list": return listBookmarks(context);
      case "bookmark-next": return listBookmarks(context, context.bookmarks.next_cursor);
      case "bookmark-open": {
        const bookmark = context.openBookmark = context.bookmarks.bookmarks[Number(key)];
        return readScene(context, bookmark.scene_id, bookmark.revision_ref);
      }
      case "bookmark-remove":
        await ask("scene.bookmarkRemove", { bookmark_id: key });
        return listBookmarks(context);
      case "replacement-selected": return previewReplacements(context, context.root.querySelector("[data-live-replacement]"), true);
      case "replacement-apply": return applyReplacements(context);
      case "structure-apply": return applyStructure(context);
      case "structure-record": return showStructureRecord(context, key);
      case "structure-source": {
        const source = context.structureRecord.sources[Number(key)];
        return readScene(context, source.scene_id, source.revision_ref);
      }
      case "publication-releases": return listFrozenForPublication(context);
      case "publication-new": return setPublicationForm(context, null);
      case "publication-edit": return setPublicationForm(context, context.publication.entry);
      case "publication-open": return openPublication(context, key);
      case "publication-prior": return openPublication(context, context.publication.entry.entry_id, context.publication.entry.prior_ref);
      case "publication-history": {
        const event = historyPage.entries.find((item) => item.event_id === key);
        return openPublication(context, event.entry_id, event.revision_ref);
      }
      case "publication-export": return exportPublication(context);
      case "scene":
        if (context.name === "overview") {
          targetScene = key;
          location.hash = "manuscript";
          return;
        }
        return readScene(context, key);
      case "scenes-prev": return readScenes(context, context.sceneTrail.slice(0, -1));
      case "scenes-next": return readScenes(context, [...context.sceneTrail, scenePage.next_cursor]);
      case "scene-prior": return readScene(context, scene.id, scene.view.draft.prior_ref);
      case "scene-latest": return readScene(context, scene.id);
      case "scene-compare": return compareScene(context);
      case "branch-scenes": return branchChoices(context);
      case "scene-rebase": return rebaseScene(context);
      case "checkpoint-save": return checkpoints(context, true);
      case "checkpoint-list": return checkpoints(context, false);
      case "checkpoint-read": return restoreCheckpoint(context, key);
      case "history-prev": return readHistory(context, context.historyTrail.slice(0, -1));
      case "history-next": return readHistory(context, [...context.historyTrail, historyPage.next_cursor]);
      case "history-draft": return readHistoryDraft(context, historyPage.entries.find((item) => item.event_id === key));
      case "evidence": return readEvidence(context, historyPage.entries.find((item) => item.event_id === key));
      case "evidence-prev": return readEvidence(context, evidence.event, evidence.trail.slice(0, -1), evidence.index, evidence.view);
      case "evidence-next": return readEvidence(context, evidence.event, [...evidence.trail, evidence.next], evidence.index, evidence.view);
      case "evidence-original": return readEvidence(context, evidence.event, [null], null, "original_review");
      case "evidence-source": return readEvidence(context, historyPage.entries.find((item) => item.event_id === key),
        [null], null, "source_draft");
      case "evidence-scene": return readEvidence(context, evidence.event, [null], Number(key));
      case "evidence-index": return readEvidence(context, evidence.event);
      case "task":
        context.taskId = key;
        drawQueue(context);
        focus(context, '[data-live-focus="task"]');
        return;
      case "backup-refresh": return listBackups(context);
      case "backup-archives-more": return listArchives(context, context.backup.archiveCursor);
      case "backup-resume": return resumeBackup(context, key);
      case "backup-read": return readBackup(context, key);
      case "backup-end":
        endBackup(context.backup);
        return drawBackup(context);
    }
  }

  async function busy(context, task) {
    if (context.busy || !active(context)) return;
    context.busy = true;
    context.root.setAttribute("aria-busy", "true");
    const form = context.root.querySelector("[data-live-scene-form]");
    const genre = context.root.querySelector('[data-live-slot="genre"]');
    const previousFocus = document.activeElement;
    if (form) form.inert = true;
    if (genre) genre.inert = true;
    feedback(context, "");
    try {
      await task();
    } catch (error) {
      feedback(context, errorText(error));
    } finally {
      if (genre) genre.inert = false;
      if (form) {
        form.inert = false;
        if (form.isConnected && form.contains(previousFocus) && document.activeElement === document.body) {
          previousFocus.focus({ preventScroll: true });
        }
      }
      context.busy = false;
      context.root.removeAttribute("aria-busy");
    }
  }

  async function mount(name) {
    if (!names[name]) return;
    const root = document.querySelector('[data-live-page="' + name + '"]');
    if (!root || root.dataset.liveMounted) return;
    root.dataset.liveMounted = "true";
    const context = { root, name, epoch: connectionEpoch, sceneTrail: [null], historyTrail: [null] };
    const importForm = root.querySelector("[data-live-import-form]");
    if (importForm) {
      const batch = root.querySelector("[data-live-import-resume]").elements.batch;
      const stored = localStorage.getItem(importBatchKey());
      if (stored) batch.value = stored;
    }
    root.addEventListener("click", (event) => {
      const control = event.target.closest("[data-live-action]");
      if (!control || control.disabled) return;
      const { liveAction, liveKey } = control.dataset;
      if (liveAction === "evidence" || liveAction.startsWith("evidence-")) {
        feedback(context, "");
        void perform(context, liveAction, liveKey).catch((error) => {
          if (active(context)) feedback(context, errorText(error));
        });
        return;
      }
      void busy(context, () => perform(context, liveAction, liveKey));
    });
    root.addEventListener("input", (event) => {
      if (event.target.closest("[data-live-structure]") && !event.target.matches('[name="reason"]')) {
        const confirm = root.querySelector('[data-live-action="structure-apply"]');
        if (confirm) confirm.disabled = true;
      }
      if (event.target.closest("[data-live-replacement]") && !event.target.matches('[name="reason"]')) {
        const confirm = root.querySelector('[data-live-action="replacement-apply"]');
        if (confirm) confirm.disabled = true;
      }
      if (event.target.closest("[data-live-import-form]")) {
        const confirm = root.querySelector('[data-live-action="import-stage"]');
        if (confirm) confirm.disabled = true;
      }
      const noteForm = event.target.closest("[data-live-note-form]");
      if (noteForm) rememberNote(context, noteForm);
      const worldForm = event.target.closest("[data-live-world-form]");
      if (worldForm && event.target.matches("[data-world-text], [data-world-reason]")) worldInputs(context, worldForm);
      const key = event.target.dataset.liveEditor;
      if (!key || !context.editor) return;
      context.editor[key] = key === "reviewed" ? event.target.checked : event.target.value;
      if (key === "body") rememberCursor(context);
      rememberEditor(context);
    });
    root.addEventListener("focusout", (event) => {
      if (!event.target.matches('[data-live-editor="body"]')) return;
      rememberCursor(context);
      if (context.editor) rememberEditor(context);
    });
    root.addEventListener("change", (event) => {
      const backupForm = event.target.form;
      if (backupForm?.matches("[data-live-backup-start]")) {
        const archive = backupForm.elements.backup.value;
        const chosen = (key) => Array.from(backupForm.elements[key].selectedOptions, (option) => option.value).sort();
        if (["work_ids", "series_ids"].includes(event.target.name)) {
          context.backup.scopes.set(archive, { work_ids: chosen("work_ids"), series_ids: chosen("series_ids") });
        }
        drawBackup(context);
        return;
      }
      if (event.target.closest("[data-live-branch-compare]")) {
        context.branchComparison = null;
        content(context, "branch-apply", "");
      }
      if (event.target.matches("[data-live-structure] select[name=action]")) {
        event.target.form.querySelector("[data-structure-split]").hidden = event.target.value !== "SPLIT";
        event.target.form.querySelector("[data-structure-merge]").hidden = event.target.value !== "MERGE";
      }
      if (event.target.matches("[data-live-history-filter]")) {
        context.historyTopic = event.target.value;
        content(context, "history", textPanel("正在查阅记录…"));
        void readHistory(context).catch((error) => {
          if (active(context)) feedback(context, errorText(error));
        });
        return;
      }
      if (!event.target.matches("[data-world-field]")) return;
      const form = event.target.form;
      form.querySelector("[data-world-text]").value = worldEdit?.values.get(event.target.value) ?? inputText(context.world.draft?.fields?.[event.target.value]);
      worldInputs(context, form);
    });
    root.addEventListener("submit", (event) => {
      if (event.target.matches("[data-live-genre-form]")) {
        event.preventDefault();
        void busy(context, () => previewGenre(context, genreChange(context)));
      }
      if (event.target.matches("[data-live-completion-prepare], [data-live-completion-decide]")) {
        event.preventDefault();
        const form = event.target;
        const action = form.matches("[data-live-completion-prepare]") ? prepareCompletion : decideCompletion;
        void busy(context, async () => {
          const token = form.elements.token.value;
          form.elements.token.value = "";
          form.inert = true;
          try { await action(context, form, token); }
          finally { form.inert = false; }
        });
      }
      if (event.target.matches("[data-live-bookmark]")) {
        event.preventDefault();
        void busy(context, () => saveBookmark(context, event.target));
      }
      if (event.target.matches("[data-live-plan-adoption]")) {
        event.preventDefault();
        void busy(context, () => adoptPlan(context, event.target));
      }
      if (event.target.matches("[data-live-task-cancel]")) {
        event.preventDefault();
        void busy(context, () => cancelTask(context, event.target));
      }
      if (event.target.matches("[data-live-queue-intake], [data-live-task-priority]")) {
        event.preventDefault();
        void busy(context, () => changeQueue(context, event.target));
      }
      if (event.target.matches("[data-live-branch-archive]")) {
        event.preventDefault();
        void busy(context, () => archiveBranch(context, event.target));
      }
      if (event.target.matches("[data-live-branch-compare]")) {
        event.preventDefault();
        void busy(context, () => compareBranches(context, event.target));
      }
      if (event.target.matches("[data-live-branch-fork]")) {
        event.preventDefault();
        void busy(context, () => createFork(context, event.target));
      }
      if (event.target.matches("[data-live-branch-apply]")) {
        event.preventDefault();
        void busy(context, () => applyBranchScene(context, event.target));
      }
      if (event.target.matches("[data-live-structure]")) {
        event.preventDefault();
        void busy(context, () => previewStructure(context, event.target));
      }
      if (event.target.matches("[data-live-replacement]")) {
        event.preventDefault();
        void busy(context, () => previewReplacements(context, event.target));
      }
      if (event.target.matches("[data-live-replacement-undo]")) {
        event.preventDefault();
        void busy(context, () => undoReplacements(context, event.target));
      }
      if (event.target.matches("[data-live-draft-search]")) {
        event.preventDefault();
        void busy(context, () => searchDrafts(context, event.target.elements.keyword.value.trim()));
      }
      if (event.target.matches("[data-live-extraction]")) {
        event.preventDefault();
        void busy(context, () => reviewImportExtraction(context, event.target, event.submitter.value));
      }
      if (event.target.matches("[data-live-publication-schedule]")) {
        event.preventDefault();
        void busy(context, () => savePublication(context, event.target));
      }
      if (event.target.matches("[data-live-publication-receipt]")) {
        event.preventDefault();
        void busy(context, () => recordPublication(context, event.target));
      }
      if (event.target.matches("[data-live-import-form]")) {
        event.preventDefault();
        void busy(context, () => previewImport(context, event.target));
      }
      if (event.target.matches("[data-live-import-resume]")) {
        event.preventDefault();
        const batch_id = event.target.elements.batch.value.trim();
        void busy(context, async () => showImportProgress(context, await ask("world.importStatus", { batch_id })));
      }
      if (event.target.matches("[data-live-note-form]")) {
        event.preventDefault();
        const form = event.target;
        void busy(context, async () => {
          form.inert = true;
          try { await submitAnnotation(context, form); }
          finally { form.inert = false; }
        });
      }
      if (event.target.matches("[data-live-world-form]")) {
        event.preventDefault();
        const form = event.target;
        void busy(context, async () => {
          form.inert = true;
          try { await submitWorld(context, form); }
          finally { form.inert = false; }
        });
      }
      if (event.target.matches("[data-live-scene-form]")) {
        event.preventDefault();
        void busy(context, () => submitScene(context));
      }
      if (event.target.matches("[data-live-resume]")) {
        event.preventDefault();
        void busy(context, () => resumeQueue(context, event.target));
      }
      if (event.target.matches("[data-live-backup-auth]")) {
        event.preventDefault();
        void busy(context, () => openBackup(context, event.target));
      }
      if (event.target.matches("[data-live-backup-start]")) {
        event.preventDefault();
        const operation = event.submitter?.value;
        void busy(context, () => startBackup(context, event.target, operation));
      }
    });
    await busy(context, () => initial(context));
    if (window.NovelHost?.current()) scheduleUpdates(context);
  }

  function scheduleUpdates(context) {
    setTimeout(async () => {
      if (!active(context)) return endBackup(context.backup);
      if (!context.busy && !document.hidden) {
        if (!context.root.contains(document.activeElement)) {
          if (context.name === "queue") await readQueue(context).catch(() => {});
          if (context.name === "overview") await loadSlot(context, "stats", "world.workflow", {}, (data) => overviewWorkflow(context, data));
        }
        if (!context.busy) {
          await readHistory(context, context.historyTrail, true).catch(() => {});
        }
      }
      scheduleUpdates(context);
    }, 10000);
  }

  function reset() {
    connectionEpoch += 1;
    pendingEdits.clear();
    pendingNotes.clear();
    targetScene = null;
    worldEdit = null;
    endBackup(backupSession);
  }

  return { screen, mount, reset };
})();
