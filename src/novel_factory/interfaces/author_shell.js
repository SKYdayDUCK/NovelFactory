(() => {
  "use strict";

  const get = (id) => document.getElementById(id);
  const panelIds = ["workflow-pane", "production-history", "scene-index", "sheet"];
  const tabLabels = { "world-tab": "草稿", "scene-tab": "章场", "history-tab": "日志", "world-lookup-tab": "世界", "workflow-tab": "状态" };
  let installed = false;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function button(text, action, className) {
    const node = element("button", className, text);
    node.type = "button";
    node.addEventListener("click", action);
    return node;
  }

  function preference(key, fallback) {
    try { return localStorage.getItem(`nf-author-display-${key}`) ?? fallback; }
    catch { return fallback; }
  }

  function remember(key, value) {
    try { localStorage.setItem(`nf-author-display-${key}`, value); }
    catch { /* Display preferences are optional. */ }
  }

  function pointerMotion(target, start, motion, finish) {
    let active;
    target.addEventListener("pointerdown", (event) => {
      if (active || !event.isPrimary || event.button !== 0) return;
      const context = start(event);
      if (!context) return;
      active = { id: event.pointerId, x: event.clientX, y: event.clientY, context };
      target.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    target.addEventListener("pointermove", (event) => {
      if (event.pointerId !== active?.id) return;
      motion(active.context, event.clientX - active.x, event.clientY - active.y);
    });
    target.addEventListener("lostpointercapture", (event) => {
      if (event.pointerId !== active?.id) return;
      active = null;
      finish?.();
    });
  }

  const clamp = (value, minimum, maximum) => Math.min(Math.max(value, minimum), maximum);
  const arrows = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

  function build(nav, openHome) {
    const focused = document.activeElement;
    const panels = panelIds.map(get).filter(Boolean);
    const world = get("world-lookup");
    const worldTab = get("world-lookup-tab");
    const results = get("world-query-results");
    const visual = get("world-visual");
    const canvas = get("world-visual-canvas");
    const shell = element("div", "as-shell");
    const sidebar = element("aside", "as-sidebar");
    sidebar.setAttribute("aria-label", "工作台导航");
    const space = element("div", "as-space");
    const stage = element("main", "as-stage");
    const overlay = element("div", "as-overlay");
    const panelWindow = element("div", "as-window");
    const bar = element("div", "as-window-bar as-window-grab");
    const title = element("span", "as-window-title");
    title.id = "author-window-title";
    title.tabIndex = 0;
    title.title = "可用方向键移动窗口";
    panelWindow.setAttribute("role", "region");
    panelWindow.setAttribute("aria-labelledby", title.id);
    const actions = element("div", "as-window-actions");
    const content = element("div", "as-window-content");
    const grip = element("div", "as-window-resize");
    grip.tabIndex = 0;
    grip.setAttribute("aria-label", "用方向键调整窗口大小");
    grip.setAttribute("role", "group");
    const sideGrip = element("div", "as-side-resize");
    sideGrip.tabIndex = 0;
    sideGrip.setAttribute("role", "separator");
    sideGrip.setAttribute("aria-label", "调整导航栏宽度");
    sideGrip.setAttribute("aria-orientation", "vertical");
    const dock = button("", restoreWindow, "as-dock");
    dock.hidden = true;
    const maximize = button("最大化", toggleMaximize);
    maximize.setAttribute("aria-pressed", "false");
    const minimize = button("最小化", () => hideWindow(true));
    const close = button("关闭", () => hideWindow(false));
    const sideToggle = button("收起导航", () => setSidebarCollapsed(!collapsed), "as-sidebar-toggle");
    sideToggle.setAttribute("aria-controls", nav.id);
    const settings = element("details", "as-settings");
    const dragLabel = element("label", "", "窗口拖动");
    const dragMode = element("select");
    dragMode.append(new Option("拖动标题栏", "direct"), new Option("按 Alt 拖动", "alt"));
    dragMode.value = preference("drag", "direct") === "alt" ? "alt" : "direct";
    dragMode.onchange = () => remember("drag", dragMode.value);
    dragLabel.append(dragMode);
    settings.append(element("summary", "", "显示设置"), dragLabel);
    let collapsed = preference("collapsed", window.innerWidth < 660 ? "true" : "false") === "true";
    let sideWidth = Number(preference("width", "240"));
    if (!Number.isFinite(sideWidth)) sideWidth = 240;
    let minimizedTab, compact = false, worldWasVisible = false;

    for (const tab of nav.querySelectorAll("button")) {
      tab.dataset.shortLabel = tabLabels[tab.id] ?? [...tab.textContent.trim()].slice(0, 2).join("");
    }
    const sidebarInner = element("div", "as-sidebar-inner");
    const header = document.querySelector("body > header");
    if (header) sidebarInner.append(header);
    sidebarInner.append(nav);
    sidebar.append(sideToggle, sidebarInner, settings, sideGrip);
    actions.append(minimize, maximize, close);
    bar.append(title, actions);
    content.append(...panels);
    panelWindow.append(bar, content, grip);
    overlay.append(panelWindow);
    const worldControls = element("div", "as-world-controls");
    worldControls.id = "author-world-controls";
    worldControls.append(...[...world.children].filter((node) => node !== results));
    world.prepend(worldControls);
    stage.append(world);
    const queryToggle = button("显示查询设置", () => setCompact(!compact));
    queryToggle.setAttribute("aria-controls", worldControls.id);
    results.querySelector('[role="group"]').append(queryToggle);
    space.append(stage, overlay, dock, get("message"));
    shell.append(sidebar, space);
    document.body.append(shell);
    document.body.classList.add("as-authenticated");

    const activeTab = () => nav.querySelector('[aria-pressed="true"]');
    const worldAuthorized = () => !worldTab.hidden;
    const panelBusy = () => panels.some((panel) => !panel.hidden && panel.inert);
    const shownPanel = () => panels.some((panel) => !panel.hidden);
    const panelRect = () => {
      const rect = panelWindow.getBoundingClientRect();
      const bounds = space.getBoundingClientRect();
      return { x: rect.left - bounds.left, y: rect.top - bounds.top, w: rect.width, h: rect.height };
    };

    function setSidebarWidth(width) {
      const maximum = Math.max(132, Math.floor(Math.min(388, shell.clientWidth * 0.46)));
      sideWidth = Math.round(clamp(width, 132, maximum));
      shell.style.setProperty("--as-side-width", `${sideWidth}px`);
      sideGrip.setAttribute("aria-valuemin", "132");
      sideGrip.setAttribute("aria-valuemax", String(maximum));
      sideGrip.setAttribute("aria-valuenow", String(sideWidth));
    }

    function setSidebarCollapsed(value) {
      collapsed = value;
      shell.classList.toggle("as-collapsed", collapsed);
      sideToggle.textContent = collapsed ? "展开" : "收起导航";
      sideToggle.setAttribute("aria-expanded", String(!collapsed));
      sideToggle.setAttribute("aria-label", collapsed ? "展开导航" : "收起导航");
      remember("collapsed", String(collapsed));
    }

    function arrangeWindow(rect, resizing = false) {
      const availableWidth = Math.max(1, space.clientWidth - (resizing ? Math.max(0, rect.x) : 0));
      const availableHeight = Math.max(1, space.clientHeight - (resizing ? Math.max(0, rect.y) : 0));
      const width = clamp(rect.w, Math.min(325, availableWidth), availableWidth);
      const height = clamp(rect.h, Math.min(235, availableHeight), availableHeight);
      const x = clamp(rect.x, 0, Math.max(0, space.clientWidth - width));
      const y = clamp(rect.y, 0, Math.max(0, space.clientHeight - height));
      panelWindow.classList.add("as-positioned");
      Object.assign(panelWindow.style, { left: `${x}px`, top: `${y}px`, width: `${width}px`, height: `${height}px` });
    }

    function toggleMaximize() {
      const expanded = panelWindow.classList.toggle("as-maximized");
      maximize.textContent = expanded ? "还原" : "最大化";
      maximize.setAttribute("aria-pressed", String(expanded));
      if (!expanded && panelWindow.classList.contains("as-positioned")) arrangeWindow(panelRect());
    }

    function restoreWindow() {
      minimizedTab?.click();
    }

    function hideWindow(minimizing) {
      if (panelBusy()) return;
      if (minimizing) {
        minimizedTab = activeTab();
        dock.textContent = `恢复${minimizedTab?.textContent.trim() || "窗口"}`;
        dock.hidden = !minimizedTab;
      }
      openHome();
      requestAnimationFrame(() => {
        if (overlay.hidden && !worldAuthorized()) (minimizing && !dock.hidden ? dock : sideToggle).focus();
      });
    }

    function setCompact(value) {
      compact = value;
      stage.classList.toggle("as-compact", compact);
      queryToggle.textContent = compact ? "展开图形" : "显示查询设置";
      queryToggle.setAttribute("aria-expanded", String(compact));
      stage.scrollTop = 0;
    }

    function sync() {
      if (!world.hidden) worldWasVisible = true;
      const hasWindow = shownPanel();
      const overlayWasHidden = overlay.hidden;
      overlay.hidden = !hasWindow;
      stage.inert = hasWindow;
      stage.classList.toggle("as-retained", worldWasVisible && worldAuthorized() && hasWindow);
      stage.classList.toggle("as-has-chart", !results.hidden && !visual.hidden);
      queryToggle.hidden = visual.hidden;
      if (hasWindow) {
        const selected = activeTab();
        title.textContent = selected?.textContent.trim() || "工作台";
        if (selected && selected === minimizedTab) {
          minimizedTab = null;
          dock.hidden = true;
        }
        if (overlayWasHidden && panelWindow.classList.contains("as-positioned") && !panelWindow.classList.contains("as-maximized")) {
          arrangeWindow(panelRect());
        }
      }
    }

    pointerMotion(sideGrip, () => {
      shell.classList.add("as-dragging");
      return { width: sideWidth };
    }, ({ width }, dx) => setSidebarWidth(width + dx), () => {
      shell.classList.remove("as-dragging");
      remember("width", sideWidth);
    });
    sideGrip.addEventListener("keydown", (event) => {
      const direction = arrows[event.key]?.[0];
      if (!direction) return;
      event.preventDefault();
      setSidebarWidth(sideWidth + direction * 16);
      remember("width", sideWidth);
    });

    const interactive = "button, input, select, textarea, a, label, summary, [contenteditable]";
    pointerMotion(panelWindow, (event) => {
      if (panelWindow.classList.contains("as-maximized")) return null;
      const resizing = event.target === grip;
      const dragging = dragMode.value === "alt" ? event.altKey : bar.contains(event.target);
      if (!resizing && (!dragging || event.target.closest(interactive))) return null;
      return { rect: panelRect(), resizing };
    }, ({ rect, resizing }, dx, dy) => arrangeWindow(resizing
      ? { ...rect, w: rect.w + dx, h: rect.h + dy }
      : { ...rect, x: rect.x + dx, y: rect.y + dy }, resizing));

    function keyboardGeometry(event, resizing) {
      if (event.key === "Escape" && !resizing) {
        if (panelWindow.classList.contains("as-maximized")) toggleMaximize();
        else hideWindow(false);
        return;
      }
      const direction = arrows[event.key];
      if (!direction || panelWindow.classList.contains("as-maximized")) return;
      event.preventDefault();
      const rect = panelRect();
      const step = event.shiftKey ? 40 : 16;
      const [dx, dy] = direction.map((amount) => amount * step);
      arrangeWindow(resizing ? { ...rect, w: rect.w + dx, h: rect.h + dy } : { ...rect, x: rect.x + dx, y: rect.y + dy }, resizing);
    }
    title.addEventListener("keydown", (event) => keyboardGeometry(event, false));
    grip.addEventListener("keydown", (event) => keyboardGeometry(event, true));

    stage.addEventListener("wheel", (event) => {
      if (event.defaultPrevented || stage.inert || !stage.classList.contains("as-has-chart") ||
          event.ctrlKey || event.shiftKey || event.altKey || event.metaKey ||
          event.target.closest("#world-visual-canvas, select, input, textarea, pre")) return;
      if ((!compact && event.deltaY > 0) || (compact && event.deltaY < 0 && stage.scrollTop === 0)) {
        event.preventDefault();
        setCompact(!compact);
      }
    }, { passive: false });
    stage.addEventListener("scroll", () => {
      if (!compact && !stage.inert && stage.classList.contains("as-has-chart") && stage.scrollTop > 18) setCompact(true);
    });

    const observer = new MutationObserver(sync);
    for (const node of [...panels, world, worldTab, results, visual]) {
      observer.observe(node, { attributes: true, attributeFilter: ["hidden"] });
    }
    observer.observe(nav, { subtree: true, attributes: true, attributeFilter: ["aria-pressed"] });
    const chartObserver = new MutationObserver(() => {
      if (!world.hidden && canvas.children.length) setCompact(false);
      sync();
    });
    chartObserver.observe(canvas, { childList: true });
    const boundsObserver = new ResizeObserver(() => {
      if (!overlay.hidden && panelWindow.classList.contains("as-positioned") && !panelWindow.classList.contains("as-maximized")) {
        arrangeWindow(panelRect());
      }
    });
    boundsObserver.observe(space);
    window.addEventListener("resize", () => setSidebarWidth(sideWidth));

    setSidebarWidth(sideWidth);
    setSidebarCollapsed(collapsed);
    setCompact(false);
    sync();
    if (focused?.isConnected && focused !== document.body) focused.focus({ preventScroll: true });
    requestAnimationFrame(() => { if (worldAuthorized() && world.hidden) openHome(); });
  }

  function mount({ openHome } = {}) {
    if (installed) return;
    const nav = get("desk-nav");
    if (!nav) return;
    installed = true;
    const home = openHome ?? (() => get("world-lookup-tab").click());
    const connect = new MutationObserver(ready);
    function ready() {
      if (nav.hidden) return;
      connect.disconnect();
      build(nav, home);
    }
    connect.observe(nav, { attributes: true, attributeFilter: ["hidden"] });
    ready();
  }

  window.NovelAuthorShell = { mount };
})();
