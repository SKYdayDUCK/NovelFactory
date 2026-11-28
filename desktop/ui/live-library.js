(() => {
  "use strict";
  if (!("__novelDesktop" in window)) return;

  const model = AtlasLibrary;
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const roles = { MAIN: "正传", PREQUEL: "前传", SPINOFF: "衍生", EXTRA: "番外", PARALLEL: "平行篇", CROSSOVER: "联动" };
  const sections = { geography: "地理", history: "历史", institutions: "组织与制度", resources: "资源", powers: "能力体系" };
  const text = (value) => typeof value === "string" ? value : "";
  const isId = (value) => typeof value === "string" && uuid.test(value);
  const short = (value) => isId(value) ? value.slice(0, 8) : "—";
  const array = (value) => Array.isArray(value) ? value : [];
  const order = (value) => Number.isInteger(value) && value >= 0 ? value : null;
  const request = (operation, args) => window.NovelHost.request(operation, args);
  const exact = (value) => {
    const keys = ["work_id", "branch_id", "world_revision_id"];
    if (!keys.every((key) => isId(value?.[key]))) return null;
    return Object.fromEntries(keys.map((key) => [key, value[key]]));
  };
  let epoch = 0;
  let status = { state: "idle", universes: [], universe: null };
  const reading = new Map();

  function snapshot() {
    return { ...status, series: model.series, books: model.books, entries: model.entries };
  }

  function reset(state) {
    epoch += 1;
    status = { state, universes: [], universe: null, booksCursor: null, settingsCursor: null };
    for (const rows of [model.series, model.books, model.entries]) rows.length = 0;
    reading.clear();
    return epoch;
  }

  function shelf({ seriesId = "", genre = "", order: sort = "read" } = {}) {
    const key = ["read", "chron", "pub"].includes(sort) ? sort : "read";
    return model.books.filter((book) =>
      (seriesId === "" || book.series.includes(Number(seriesId))) &&
      (!genre || book.genres.includes(genre))
    ).sort((a, b) => {
      const left = a[key], right = b[key];
      if (left == null) return right == null ? 0 : 1;
      return right == null ? -1 : left - right;
    });
  }

  function normalizeBooks(data) {
    const series = array(data.series).filter((item) => isId(item.series_id) && text(item.title));
    const indices = new Map(series.map((item, index) => [item.series_id, index]));
    model.series.splice(0, model.series.length, ...series.map((item) => item.title));
    model.books.push(...array(data.memberships).flatMap((item) => {
      const worldRef = exact(item.world_ref);
      if (!worldRef || !isId(item.membership_id) || !indices.has(item.series_id)) return [];
      return [{
        name: text(item.title) || short(worldRef.work_id),
        series: [indices.get(item.series_id)],
        genres: array(item.categories).filter((category) => typeof category === "string"),
        chron: order(item.story_order), pub: order(item.publication_order), read: order(item.reading_order),
        role: roles[item.canon_role] || text(item.canon_role),
        branch: short(worldRef.branch_id), pin: short(worldRef.world_revision_id),
        membershipId: item.membership_id, worldRef,
      }];
    }));
  }

  function normalizeSetting(item) {
    const sourceWorldRef = exact(item.source_world_ref);
    if (!sourceWorldRef || !isId(item.setting_id) || !isId(item.setting_version_id)) return [];
    const targetWorldRef = exact(item.pin?.target_world_ref);
    const pin = isId(item.pin?.setting_version_id) && targetWorldRef
      ? { settingVersionId: item.pin.setting_version_id, targetWorldRef } : null;
    return [{
      name: text(item.title),
      group: text(item.category) || sections[item.section] || "",
      version: Number.isInteger(item.version_number) && item.version_number > 0 ? "v" + item.version_number : "",
      scope: "来源世界版本 " + short(sourceWorldRef.world_revision_id),
      source: sourceWorldRef.world_revision_id,
      text: "",
      settingId: item.setting_id, settingVersionId: item.setting_version_id,
      sourceWorldRef, section: sections[item.section] || text(item.section), pin,
      loaded: false,
    }];
  }

  async function load(read, requestedUniverse = null) {
    const current = exact(read?.world_ref);
    const serial = reset(current ? "loading" : "idle");
    if (!current) return snapshot();
    try {
      const metadata = await request("library.list", {});
      if (serial !== epoch) return snapshot();
      status.universes = array(metadata.universes).filter((item) => isId(item.universe_id) && text(item.title));
      const requested = requestedUniverse || read.universe_id;
      const universe = status.universes.find((item) => item.universe_id === requested) || status.universes[0];
      if (!universe) {
        status.state = "empty";
        return snapshot();
      }
      status.universe = universe;
      const input = { universe_id: universe.universe_id, page_size: 100 };
      try {
        const books = await request("library.list", { ...input, order_mode: "reading" });
        if (serial !== epoch) return snapshot();
        normalizeBooks(books);
        status.booksCursor = books.next_cursor || null;
      } catch {
        if (serial !== epoch) return snapshot();
        status.booksError = "暂时无法读取作品书架。";
      }
      const target = model.books.find(({ worldRef }) =>
        worldRef.work_id === current.work_id && worldRef.branch_id === current.branch_id);
      if (target) input.target_membership_id = target.membershipId;
      try {
        const settings = await request("library.settings", input);
        if (serial !== epoch) return snapshot();
        model.entries.push(...array(settings.settings).flatMap(normalizeSetting));
        status.settingsCursor = settings.next_cursor || null;
        status.targetMembershipId = target?.membershipId || null;
      } catch {
        if (serial !== epoch) return snapshot();
        status.settingsError = "暂时无法读取设定目录。";
      }
      status.state = status.booksError && status.settingsError ? "error" : "ready";
    } catch {
      if (serial !== epoch) return snapshot();
      status.error = "暂时无法读取宇宙书架。";
      status.state = "error";
    }
    return snapshot();
  }

  async function loadMore(kind) {
    const books = kind === "books";
    const task = books ? "library.list" : "library.settings";
    const name = books ? "booksCursor" : "settingsCursor";
    const cursor = status[name];
    if (!cursor || !status.universe) return snapshot();
    const serial = epoch;
    const args = { universe_id: status.universe.universe_id, page_size: 100, cursor,
      ...(books ? { order_mode: "reading" } : status.targetMembershipId ? { target_membership_id: status.targetMembershipId } : {}) };
    const result = await request(task, args);
    if (serial !== epoch || status[name] !== cursor) return snapshot();
    if (books) normalizeBooks(result);
    else model.entries.push(...array(result.settings).flatMap(normalizeSetting));
    status[name] = result.next_cursor || null;
    return snapshot();
  }

  async function loadEntry(index) {
    const entry = model.entries[index];
    if (!entry || !status.universe) return null;
    if (entry.loaded) return entry;
    const key = entry.settingVersionId;
    const universeId = status.universe.universe_id;
    if (reading.has(key)) return reading.get(key);
    const serial = epoch;
    entry.error = "";
    const pending = Promise.resolve().then(async () => {
      try {
        const detail = await request("library.settingRead", {
          universe_id: universeId,
          setting_id: entry.settingId,
          setting_version_id: key,
        });
        if (serial !== epoch) return null;
        const source = exact(detail.source_world_ref);
        if (detail.setting_id !== entry.settingId || detail.setting_version_id !== key ||
          !source || Object.keys(source).some((name) => source[name] !== entry.sourceWorldRef[name]) ||
          typeof detail.content !== "string") throw Error("SETTING_VERSION_MISMATCH");
        Object.assign(entry, {
          text: detail.content, dossierRef: detail.dossier_ref,
          reviewRef: detail.review_ref, loaded: true,
        });
      } catch {
        if (serial !== epoch) return null;
        entry.error = "暂时无法读取该设定版本。";
      } finally {
        if (serial === epoch) reading.delete(key);
      }
      return entry;
    });
    reading.set(key, pending);
    return pending;
  }

  async function loadPinnedEntry(index) {
    const entry = model.entries[index], pin = entry?.pin;
    if (!pin || !status.universe) return null;
    const serial = epoch;
    const detail = await request("library.settingRead", {
      universe_id: status.universe.universe_id,
      setting_id: entry.settingId,
      setting_version_id: pin.settingVersionId,
    });
    if (serial !== epoch) return null;
    const sourceWorldRef = exact(detail.source_world_ref);
    if (detail.setting_id !== entry.settingId || detail.setting_version_id !== pin.settingVersionId ||
        !sourceWorldRef || typeof detail.content !== "string") throw Error("固定设定版本无法核对。");
    return { content: detail.content, version: detail.version_number, sourceWorldRef };
  }

  reset("idle");
  model.shelf = shelf;
  // These are plain DTO strings. The World renderer escapes them at insertion.
  window.LiveLibrary = { load, loadEntry, loadMore, loadPinnedEntry, snapshot };
})();
