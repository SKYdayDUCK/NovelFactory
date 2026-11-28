const Desk = (() => {
  const q = (s) => document.querySelector(s);
  const key = "nf.desk.v5.local-author.mist-harbor";
  let localKey = window.NovelHost ? null : key;
  const previousKey = "nf.desk.v4.local-author.mist-harbor." + (innerWidth < 760 ? "compact" : "desktop");
  const defaults = () => ({
    drag: "direct",
    width: 222,
    spots: {},
    sizes: {},
    records: false,
    filters: false,
  });
  function read() {
    try {
      return {
        ...defaults(),
        ...JSON.parse((localKey && localStorage.getItem(localKey)) ||
          (localKey === key && localStorage.getItem(previousKey)) || "{}"),
      };
    } catch {
      return defaults();
    }
  }
  const firstSurfaceLayer = 920;
  let prefs = read(),
    level = firstSurfaceLayer,
    gesture = null,
    swallow = false,
    settingsTrigger = null;
  const persist = () => {
    try {
      if (localKey) localStorage.setItem(localKey, JSON.stringify(prefs));
    } catch {}
  };
  const clamp = (v, lo, hi) => Math.min(Math.max(lo, hi), Math.max(lo, v));
  const panelNames = ["lens", "records", "settings", "windows", "win-detail", "win-history", "win-version", "win-ai",
    "win-catalog", "work-overview", "work-reader", "work-library", "work-manuscript", "work-queue"];
  const railMin = () => (innerWidth < 700 ? 48 : 64);
  function bounded(el, x, y) {
    const b = el.getBoundingClientRect();
    return {
      x: clamp(x, railMin() + 3, innerWidth - b.width - 4),
      y: clamp(y, 4, innerHeight - b.height - 4),
    };
  }
  function shift(el, x, y) {
    const at = bounded(el, x, y);
    el.style.left = at.x + "px";
    el.style.top = at.y + "px";
    el.style.bottom = "auto";
    el.style.right = "auto";
    el.classList.add("detached");
    return at;
  }
  function windowPosition(el, position) {
    const { width, height } = el.getBoundingClientRect();
    return { ...position, width, height, viewportWidth: innerWidth, viewportHeight: innerHeight, rail: railMin() };
  }
  function restorePosition(el) {
    const key = el.dataset.surface;
    let position = prefs.spots[key];
    if (!Number.isFinite(position?.x) || !Number.isFinite(position?.y)) return false;
    if (!Number.isFinite(position.viewportWidth)) {
      position = prefs.spots[key] = windowPosition(el, position);
    }
    const { width, height } = el.getBoundingClientRect();
    const left = railMin() + 3, savedLeft = position.rail + 3;
    const scale = (offset, oldTravel, newTravel) =>
      clamp(offset / Math.max(1, oldTravel), 0, 1) * Math.max(0, newTravel);
    shift(
      el,
      left + scale(position.x - savedLeft, position.viewportWidth - position.width - savedLeft - 4,
        innerWidth - width - left - 4),
      4 + scale(position.y - 4, position.viewportHeight - position.height - 8, innerHeight - height - 8),
    );
    return true;
  }
  function restore() {
    const records = q("#record-drawer");
    if (records) {
      records.classList.toggle("extended", prefs.records);
      const toggle = q("#record-toggle");
      toggle.textContent = prefs.records ? "⌄" : "⌃";
      toggle.setAttribute("aria-expanded", prefs.records);
      toggle.setAttribute("aria-label", prefs.records ? "收起记录索引窗口" : "展开记录索引窗口");
      q("#record-body").hidden = !prefs.records;
    }
    Panels.restore(prefs);
    document.documentElement.style.setProperty(
      "--side-width",
      clamp(prefs.width, 160, Math.min(390, innerWidth - 28)) + "px",
    );
    document.querySelectorAll("[data-surface]").forEach((el) => {
      if (!el.hidden && !Panels.isFull(el)) restorePosition(el);
    });
    const filters = q("#graph-filter-body");
    if (filters) {
      filters.hidden = !prefs.filters;
      q("#filter-toggle").setAttribute("aria-expanded", prefs.filters);
    }
    const set = q("#desk-settings");
    if (set)
      set
        .querySelectorAll('input[name="moving"]')
        .forEach((el) => (el.checked = el.value === prefs.drag));
  }
  function resetGeometry(surfaces) {
    for (const el of surfaces) {
      for (const prop of [
        "left",
        "top",
        "bottom",
        "right",
        "z-index",
        "width",
        "height",
      ])
        el.style.removeProperty(prop);
      el.classList.remove("detached", "sized");
    }
  }
  function reset() {
    prefs = defaults();
    resetGeometry(document.querySelectorAll("[data-surface]"));
    persist();
    restore();
  }
  function bindWorkspace(identity) {
    const next = identity ? key + "." + identity : null;
    if (localKey === next) return;
    Panels.beginNavigation();
    localKey = next;
    prefs = read();
    q("#desk-settings").hidden = true;
    q("#wmenu").hidden = true;
    q("#windows").setAttribute("aria-expanded", "false");
    resetGeometry(document.querySelectorAll("[data-surface]"));
    restore();
  }
  function dock(el) {
    delete prefs.spots[el.dataset.surface];
    delete prefs.sizes?.[el.dataset.surface];
    el.style.removeProperty("height");
    el.style.removeProperty("width");
    el.classList.remove("sized");
    for (const name of ["left", "top", "right", "bottom"])
      el.style.removeProperty(name);
    el.classList.remove("detached");
    persist();
  }
  function top(el) {
    if (!el || el.closest("#dialog")) return;
    if (level >= 1300) {
      level = firstSurfaceLayer;
      const surfaces = [...document.querySelectorAll("[data-surface]")].filter(
        (item) => item.style.zIndex && !item.closest("#dialog"),
      );
      surfaces.sort((a, b) => Number(a.style.zIndex) - Number(b.style.zIndex));
      for (const item of surfaces) item.style.zIndex = ++level;
    }
    el.style.zIndex = ++level;
  }
  function settings(open) {
    const el = q("#desk-settings");
    if (open) {
      settingsTrigger = document.activeElement;
      el.hidden = false;
      restore();
      top(el);
      el.querySelector("[data-grip]").focus();
    } else {
      el.hidden = true;
      (settingsTrigger?.isConnected
        ? settingsTrigger
        : q("#open-settings")
      )?.focus();
    }
  }
  function captureWorkspace(full) {
    const panels = Object.fromEntries(panelNames.map((name) => {
      const el = q(`[data-surface="${name}"]`);
      const pos = prefs.spots[name], size = prefs.sizes[name];
      const box = pos || size;
      const geometry = el && !Panels.isFull(el) && el.getClientRects().length ? el.getBoundingClientRect() : null;
      const scaledWidth = size && size.w * ((box.viewportWidth ?? innerWidth) - (box.rail ?? railMin())) /
        Math.max(1, (size.viewportWidth ?? innerWidth) - (size.rail ?? railMin()));
      const scaledHeight = size && size.h * (box.viewportHeight ?? innerHeight) / (size.viewportHeight ?? innerHeight);
      return [name, {
        dock: pos ? "floating" : "default",
        state: name === full ? "fullscreen" : name === "records" && !prefs.records ? "hidden"
          : el && !el.hidden && name !== "settings" ? "normal" : "closed",
        ...(box ? { rect: { left: Math.round(pos?.x ?? 0), top: Math.round(pos?.y ?? 0),
          width: Math.round(scaledWidth ?? pos?.width ?? geometry?.width ?? 190),
          height: Math.round(scaledHeight ?? pos?.height ?? geometry?.height ?? 82),
          rail: box.rail ?? railMin(), viewport_width: box.viewportWidth ?? innerWidth,
          viewport_height: box.viewportHeight ?? innerHeight, auto_size: !size } } : {}),
      }];
    }));
    const view = World.captureWorkspace(panels, full);
    return { ...view, page, panels, display: { ...view.display, drag: prefs.drag, rail_width: Math.round(prefs.width),
      records_expanded: prefs.records, filters_open: prefs.filters } };
  }
  function restoreGeometry({ panels, display }) {
    if (display) Object.assign(prefs, { drag: display.drag, width: display.rail_width,
      records: display.records_expanded, filters: display.filters_open });
    if (panels) {
      const visible = [...document.querySelectorAll("[data-surface]")].filter((el) => panelNames.includes(el.dataset.surface));
      resetGeometry(visible);
      for (const name of panelNames) {
        delete prefs.spots[name];
        delete prefs.sizes[name];
        const panel = panels[name], rect = panel?.rect;
        if (!rect) continue;
        const frame = { viewportWidth: rect.viewport_width, viewportHeight: rect.viewport_height, rail: rect.rail };
        if (panel.dock === "floating") prefs.spots[name] = { ...frame, x: rect.left, y: rect.top,
          width: rect.width, height: rect.height };
        if (!rect.auto_size) prefs.sizes[name] = { ...frame, w: rect.width, h: rect.height };
      }
      if (panels.records) prefs.records = ["normal", "fullscreen"].includes(panels.records.state);
    }
    persist();
    restore();
  }
  let workspaceBusy = false;
  async function changeWorkspace(button, saveView) {
    if (workspaceBusy) return;
    const ref = LiveAtlas.snapshot().world_ref;
    const session = NovelHost.current();
    const status = q("#workspace-status");
    const original = button.textContent;
    const report = (message) => {
      if (status?.getClientRects().length) status.textContent = message;
      if (button.hasAttribute("data-full-workspace-save")) {
        button.textContent = message;
        setTimeout(() => { button.textContent = original; }, 2500);
      }
    };
    if (!session || !ref) { report("请先连接作品。"); return; }
    workspaceBusy = button.disabled = true;
    const patch = saveView ? captureWorkspace(Panels.workspaceFull()) : null;
    try {
      report(saveView ? "正在保存工作台…" : "正在读取工作台…");
      const latest = await NovelHost.request("world.workspaceRead");
      if (NovelHost.current() !== session) return;
      if (saveView) {
        await NovelHost.request("world.workspaceSave", { patch, expected_epoch: latest.epoch });
        if (NovelHost.current() === session) report("工作台已保存。");
        return;
      }
      if (!latest.epoch) { report("当前分支尚未保存工作台。"); return; }
      if (!await World.restoreWorkspace(latest.state, restoreGeometry, session, latest.location_unavailable)) return;
      if (!Panels.isFull(q("#desk-settings")) && latest.state.panels?.settings?.state !== "normal") settings(false);
      showWorkspaceNotice(latest.location_unavailable ? "已恢复布局。原阅读位置已不可访问。" : "工作台已恢复。");
    } catch (error) {
      if (NovelHost.current() === session) report(error.code === "STALE_VERSION"
        ? "工作台已被更新，请重试。" : error.message);
    } finally {
      workspaceBusy = button.disabled = false;
    }
  }
  function showWorkspaceNotice(message) {
    const notice = q("#workspace-notice");
    notice.textContent = message;
    notice.hidden = false;
    clearTimeout(workspaceNoticeTimer);
    workspaceNoticeTimer = setTimeout(() => { notice.hidden = true; }, 3800);
  }
  let workspaceNoticeTimer;
  const tools =
    '<button id="open-settings" aria-label="打开设置" title="设置">⚙</button><button id="windows" aria-controls="wmenu" aria-expanded="false" title="窗口管理" aria-label="窗口管理">▦</button>';
  function initialize() {
    Panels.initialize({
      shift,
      restorePosition,
      top,
      save(el, size, at) {
        prefs.sizes ??= {};
        prefs.sizes[el.dataset.surface] = { ...size, viewportWidth: innerWidth, viewportHeight: innerHeight, rail: railMin() };
        prefs.spots[el.dataset.surface] = windowPosition(el, at);
        persist();
      },
    });

    q(".foot").innerHTML =
      '<div class="rail-tools bar-end">' + tools + "</div>";
    document.body.insertAdjacentHTML(
      "beforeend",
      '<section id="wmenu" data-surface="windows" aria-label="窗口管理" hidden><header class="desk-grip" data-grip tabindex="0"><strong>窗口管理</strong><button data-menu-close aria-label="关闭窗口管理">×</button></header><div class="window-list"></div></section>',
    );
    q("aside").insertAdjacentHTML(
      "beforeend",
      '<div id="rail-edge" tabindex="0" role="separator" aria-label="调整侧栏宽度" aria-orientation="vertical"></div>',
    );
    const connect = window.NovelHost ? '<h3>本分支的工作台</h3><button type="button" data-workspace-save>保存当前工作台</button><button type="button" data-workspace-restore>恢复已保存工作台</button><p id="workspace-status" role="status"></p><button type="button" data-connect-work>更换作品连接</button>' : "";
    document.body.insertAdjacentHTML(
      "beforeend",
      `<div id="workspace-notice" class="glass" role="status" hidden></div><section id="desk-settings" class="glass desk-settings" data-surface="settings" role="dialog" aria-label="工作台设置" hidden><header class="desk-grip" data-grip tabindex="0"><span class="grip-sign">⠿</span><strong>工作台设置</strong><button data-settings-close aria-label="关闭设置">×</button></header><div class="desk-settings-body"><h3>窗口拖动</h3><label><input type="radio" name="moving" value="direct"> 直接拖动</label><label><input type="radio" name="moving" value="alt"> 按住 Alt 拖动</label><p>拖动把手移动面板。触屏使用把手，键盘聚焦把手后用方向键移动。</p><h3>故事时点</h3><label><input type="checkbox" id="atlas-sync-time"> 同步时间线与关系网</label><button data-layout-reset>恢复默认布局</button>${connect}</div></section>`,
    );
    restore();
  }
  function frame(name, html) {
    return `<section class="work-drawer glass" role="region" aria-label="${name}" data-surface="work-${page}"><header class="desk-grip" tabindex="0" data-grip><span class="grip-sign">⠿</span><strong>${name}</strong><button data-dock title="回到右侧" aria-label="重新停靠右侧">⇥</button><button data-drawer-close aria-label="收起工作抽屉">×</button></header><div class="work-scroll">${html}</div></section>`;
  }
  function recordToggle() {
    prefs.records = !prefs.records;
    persist();
    restore();
  }
  function railWidth(width) {
    prefs.width = clamp(width, 160, Math.min(390, innerWidth - 28));
    restore();
    q("#rail-edge").setAttribute("aria-valuenow", Math.round(prefs.width));
  }
  function cancel() {
    if (!gesture) return;
    const t = gesture;
    if (t.mode === "side") {
      railWidth(t.saved);
    } else if (t.mode === "move" && t.moved) {
      if (!restorePosition(t.el)) {
        dock(t.el);
        Panels.placeFloating(t.el);
      }
    }
    gesture = null;
  }
  document.addEventListener(
    "pointerdown",
    (e) => {
      if (e.button !== 0 || gesture) return;
      const el = e.target.closest("[data-surface]");
      if (el) top(el);
      if (e.target.id === "rail-edge") {
        if (document.body.classList.contains("fold")) q("#navfold").click();
        gesture = { mode: "side", x: e.clientX, saved: prefs.width };
        e.target.setPointerCapture(e.pointerId);
        e.preventDefault();
        return;
      }
      if (!el || Panels.isFull(el) || e.target.closest("[data-edge]")) return;
      const grip = e.target.closest("[data-grip]"),
        btn = e.target.closest(
          "button,input,textarea,select,a,label,[contenteditable]",
        );
      if (e.target.closest("[data-swipe]")) {
        gesture = { mode: "swipe", y: e.clientY, el: e.target };
        e.target.setPointerCapture(e.pointerId);
        return;
      }
      if (
        btn ||
        (!grip && !e.altKey) ||
        (!grip && e.target.closest("article,.work-scroll")) ||
        (prefs.drag === "alt" && !e.altKey && e.pointerType !== "touch")
      )
        return;
      const box = el.getBoundingClientRect();
      gesture = {
        mode: "move",
        el,
        x: e.clientX,
        y: e.clientY,
        l: box.left,
        t: box.top,
        moved: false,
        handle: e.target,
      };
      e.target.setPointerCapture(e.pointerId);
      e.preventDefault();
    },
    true,
  );
  document.addEventListener("pointermove", (e) => {
    const t = gesture;
    if (!t) return;
    if (t.mode === "side") {
      railWidth(t.saved + e.clientX - t.x);
      return;
    }
    if (t.mode !== "move") return;
    const dx = e.clientX - t.x,
      dy = e.clientY - t.y;
    if (!t.moved && Math.hypot(dx, dy) < 4) return;
    t.moved = true;
    t.final = shift(t.el, t.l + dx, t.t + dy);
  });
  document.addEventListener("pointerup", (e) => {
    const t = gesture;
    if (!t) return;
    gesture = null;
    if (t.mode === "move" && t.moved) {
      prefs.spots[t.el.dataset.surface] = windowPosition(t.el, t.final);
      persist();
    }
    if (t.mode === "side") persist();
    if (t.mode === "swipe" && Math.abs(e.clientY - t.y) > 16) {
      prefs.records = e.clientY < t.y;
      persist();
      restore();
      swallow = true;
      setTimeout(() => (swallow = false), 0);
    }
  });
  document.addEventListener("pointercancel", cancel);
  addEventListener("blur", cancel);
  document.addEventListener("focusin", (e) => {
    const el = e.target.closest("[data-surface]");
    if (el) top(el);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!q("#dialog").classList.contains("hide")) return;
      if (gesture) {
        cancel();
        e.preventDefault();
        return;
      }
      if (!q("#wmenu").hidden) {
        q("#wmenu").hidden = true;
        q("#windows").setAttribute("aria-expanded", "false");
        q("#windows").focus();
        return;
      }
      const closable = [
        ...document.querySelectorAll(
          ".work-drawer,[data-window]:not([data-window=ai],[hidden]),#desk-settings:not([hidden])",
        ),
      ].sort((a, b) => (+b.style.zIndex || 0) - (+a.style.zIndex || 0))[0];
      if (closable) {
        closable
          .querySelector(
            "[data-drawer-close],[data-settings-close],[data-wop=hide]",
          )
          ?.click();
        e.preventDefault();
        return;
      }
      if (prefs.records) {
        recordToggle();
        q("#record-toggle")?.focus();
        return;
      }
    }
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key))
      return;
    if (e.target.id === "rail-edge") {
      if (document.body.classList.contains("fold")) q("#navfold").click();
      railWidth(prefs.width + (e.key === "ArrowLeft" ? -16 : 16));
      persist();
      e.preventDefault();
      return;
    }
    const el =
      e.target.matches("[data-grip]") && e.target.closest("[data-surface]");
    if (!el || Panels.isFull(el)) return;
    const b = el.getBoundingClientRect();
    const at = shift(
      el,
      b.left + ({ ArrowLeft: -12, ArrowRight: 12 }[e.key] || 0),
      b.top + ({ ArrowUp: -12, ArrowDown: 12 }[e.key] || 0),
    );
    prefs.spots[el.dataset.surface] = windowPosition(el, at);
    persist();
    e.preventDefault();
  });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (prefs.filters && !e.target.closest(".lens")) {
      prefs.filters = false;
      persist();
      restore();
    }
    if (!b) return;
    if (b.id === "open-settings") settings(true);
    if (b.hasAttribute("data-settings-close")) settings(false);
    if (b.matches("[data-workspace-save],[data-full-workspace-save],[data-workspace-restore]")) {
      void changeWorkspace(b, !b.hasAttribute("data-workspace-restore"));
    }
    if (b.hasAttribute("data-connect-work")) {
      settings(false);
      window.NovelHost.reconnect();
    }
    if (b.id === "record-toggle" && !swallow) recordToggle();
    if (b.id === "filter-toggle" || b.matches(".lens [data-show-world-versions]")) {
      prefs.filters = !prefs.filters;
      persist();
      restore();
    }
    if (b.hasAttribute("data-dock")) dock(b.closest("[data-surface]"));
    if (b.hasAttribute("data-drawer-close")) {
      const from = page;
      go("world");
      requestAnimationFrame(() =>
        q('.nav [data-action="' + from + '"]')?.focus(),
      );
    }
    if (b.hasAttribute("data-layout-reset")) {
      q("#windows").click();
      q("#wmenu [data-reset]")?.click();
      settings(false);
    }
  });
  document.addEventListener("change", (e) => {
    if (e.target.name === "moving") {
      prefs.drag = e.target.value;
      persist();
    }
  });
  let resizeFrame = 0;
  addEventListener("resize", () => {
    if (resizeFrame) return;
    resizeFrame = requestAnimationFrame(() => {
      resizeFrame = 0;
      restore();
      document.querySelectorAll(".atlas-float[data-window]:not(.detached)").forEach(Panels.placeFloating);
    });
  });
  return { initialize, frame, restore, reset, top, bindWorkspace };
})();
