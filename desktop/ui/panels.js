/* Shared window geometry. Full view changes the presentation of the live surface, keeping its DOM and form values. */
const Panels = (() => {
  const q = (s) => document.querySelector(s);
  let store,
    preferences,
    active = null,
    suspended = null,
    resize = null,
    entryScroll = [],
    beforeFocus = null;
  const parents = [];
  const edges = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];
  function rail() {
    return innerWidth < 700 ? 48 : 64;
  }
  function limits(el) {
    const w = Math.max(1, innerWidth - rail() - 8);
    const h = Math.max(1, innerHeight - 8);
    return {
      w,
      h,
      minW: Math.min(190, w),
      minH: Math.min(el.dataset.surface === "win-ai" ? 48 : 82, h),
    };
  }
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
  function applySize(el, w, h) {
    const lim = limits(el);
    el.classList.add("sized");
    el.style.width = clamp(w, lim.minW, lim.w) + "px";
    el.style.height = clamp(h, lim.minH, lim.h) + "px";
  }
  function decorate(el) {
    const head = el.querySelector("[data-grip]");
    if (!head || el.dataset.surface === "lens") return;
    if (!head.querySelector("[data-maximize]")) {
      const b = document.createElement("button");
      b.type = "button";
      b.dataset.maximize = "";
      b.title = "全屏覆盖";
      b.setAttribute("aria-label", "全屏覆盖");
      b.textContent = "⛶";
      head.append(b);
      if (window.NovelHost && !el.matches('#dialog [data-surface], [data-surface="author-connection"]')) {
        const save = document.createElement("button");
        save.type = "button";
        save.dataset.fullWorkspaceSave = "";
        save.textContent = "保存工作台";
        save.hidden = true;
        head.insertBefore(save, b);
      }
    }
    if (!el.querySelector(":scope > .size-edge"))
      for (const side of edges) {
        const grip = document.createElement(side === "se" ? "button" : "span");
        grip.className = "size-edge edge-" + side;
        grip.dataset.edge = side;
        if (side === "se") {
          grip.type = "button";
          grip.setAttribute("aria-label", "调整窗口宽高，使用方向键");
          grip.title = "拖动调整宽高，聚焦后可用方向键";
        } else grip.setAttribute("aria-hidden", "true");
        el.append(grip);
      }
  }
  function restoreSize(el) {
    if (el.dataset.surface === "lens") return;
    const size = preferences?.sizes?.[el.dataset.surface];
    if (!Number.isFinite(size?.w) || !Number.isFinite(size?.h)) return;
    if (!Number.isFinite(size.viewportWidth)) {
      Object.assign(size, { viewportWidth: innerWidth, viewportHeight: innerHeight, rail: rail() });
    }
    applySize(el, size.w * (innerWidth - rail()) / Math.max(1, size.viewportWidth - size.rail),
      size.h * innerHeight / Math.max(1, size.viewportHeight));
  }
  function placeFloating(el) {
    if (!el.matches('[data-window]:not([data-window="ai"])') || el === active || el.hidden) return;
    const { width, height } = el.getBoundingClientRect();
    const top = innerHeight * (el.dataset.window === "detail" ? .15 : .24);
    el.style.left =
      clamp(
        innerWidth - width - 18,
        rail() + 4,
        Math.max(rail() + 4, innerWidth - width - 4),
      ) + "px";
    el.style.top =
      clamp(
        top,
        4,
        Math.max(4, innerHeight - height - 4),
      ) + "px";
  }
  function restore(prefs) {
    if (!prefs) return;
    preferences = prefs;
    document.querySelectorAll("[data-surface]").forEach((el) => {
      decorate(el);
      if (el === active) {
        mark(el, true);
        return;
      }
      restoreSize(el);
    });
  }
  function rememberScroll(el) {
    return [
      ...el.querySelectorAll(
        ".work-scroll,.bench-inner,.reader-toc,article,#record-body,.desk-settings-body,.command-body,.window-list,.lens-body",
      ),
    ].map((sc) => {
      const b = sc.getBoundingClientRect(),
        at = document.elementFromPoint(
          Math.min(innerWidth - 2, b.left + Math.min(40, b.width / 2)),
          Math.min(innerHeight - 2, b.top + 8),
        );
      return {
        sc,
        top: sc.scrollTop,
        left: sc.scrollLeft,
        anchor: at && sc.contains(at) && at !== sc ? at : null,
        dy: at ? at.getBoundingClientRect().top - b.top : 0,
      };
    });
  }
  function scrollBack(entries) {
    for (const e of entries) {
      if (!e.sc.isConnected) continue;
      e.sc.scrollTop = e.top;
      e.sc.scrollLeft = e.left;
      if (e.top > 0 && e.anchor?.isConnected)
        e.sc.scrollTop +=
          e.anchor.getBoundingClientRect().top -
          e.sc.getBoundingClientRect().top -
          e.dy;
    }
  }
  function mark(el, on) {
    const save = el.querySelector("[data-full-workspace-save]");
    if (save) save.hidden = !on;
    const b = el.querySelector("[data-maximize]");
    if (b) {
      b.setAttribute("aria-label", on ? "还原窗口" : "全屏覆盖");
      b.title = on ? "还原窗口" : "全屏覆盖";
      b.setAttribute("aria-pressed", on);
      b.textContent = on ? "❐" : "⛶";
    }
  }
  function unmask() {
    for (const item of document.querySelectorAll("[data-full-inert]")) {
      item.inert = false;
      delete item.dataset.fullInert;
    }
  }
  function mask(el) {
    let branch = el;
    while (branch && branch !== document.body) {
      for (const item of branch.parentElement.children) {
        if (
          item === branch ||
          item.id === "dialog" ||
          item.inert ||
          ["SCRIPT", "STYLE", "LINK"].includes(item.tagName)
        )
          continue;
        item.inert = true;
        item.dataset.fullInert = "";
      }
      branch = branch.parentElement;
    }
  }
  function exitFull(restoreFocus = true) {
    if (!active) return;
    const el = active;
    const current = rememberScroll(el);
    const resume = current.map((spot) => {
      const entry = entryScroll.find((item) => item.sc === spot.sc);
      return entry && entry.fullTop === spot.top && entry.fullLeft === spot.left
        ? entry
        : spot;
    });
    active = null;
    unmask();
    el.classList.remove("desk-full");
    mark(el, false);
    if (el.isConnected && !el.hidden) {
      restoreSize(el);
      if (!store.restorePosition(el)) placeFloating(el);
      scrollBack(resume);
    }
    if (restoreFocus && beforeFocus?.isConnected)
      beforeFocus.focus({ preventScroll: true });
    beforeFocus = null;
    entryScroll = [];
  }
  function restoreParent() {
    const parent = parents.pop();
    if (parent?.isConnected) full(parent);
  }
  function leave() {
    const isCommand = active?.closest("#dialog");
    exitFull();
    if (!isCommand) restoreParent();
  }
  function openChild(el) {
    if (active && active !== el) {
      parents.push(active);
      full(el);
    }
  }
  function full(el) {
    if (active === el) {
      leave();
      return;
    }
    if (active) {
      const behind = active;
      exitFull(false);
      if (el.closest("#dialog")) suspended = behind.dataset.surface;
    }
    const recordToggle = el.querySelector(
      "#record-toggle[aria-expanded='false']",
    );
    recordToggle?.click();
    el.getAnimations().forEach((a) => a.finish());
    active = el;
    beforeFocus = document.activeElement;
    entryScroll = rememberScroll(el);
    el.classList.add("desk-full");
    mark(el, true);
    mask(el);
    scrollBack(entryScroll);
    for (const entry of entryScroll) {
      entry.fullTop = entry.sc.scrollTop;
      entry.fullLeft = entry.sc.scrollLeft;
    }
    el.querySelector("[data-maximize]")?.focus({ preventScroll: true });
  }
  function dialogClosed() {
    if (active?.closest("#dialog")) exitFull(false);
    const key = suspended;
    suspended = null;
    if (key) afterRender(key);
  }
  function beginNavigation() {
    const wasFull = Boolean(active);
    parents.length = 0;
    suspended = null;
    exitFull(false);
    return wasFull;
  }
  function beforeRender() {
    if (!active) return null;
    const key = active.dataset.surface;
    exitFull(false);
    return key;
  }
  function afterRender(key) {
    if (!key) return;
    const el = [...document.querySelectorAll("[data-surface]")].find(
      (x) => x.dataset.surface === key && !x.hidden,
    );
    if (el && el.getClientRects().length) full(el);
  }
  function start(el, side) {
    const b = el.getBoundingClientRect();
    return {
      el,
      side,
      x: b.left,
      y: b.top,
      w: b.width,
      h: b.height,
      left: el.style.left,
      top: el.style.top,
      right: el.style.right,
      bottom: el.style.bottom,
      width: el.style.width,
      height: el.style.height,
      detached: el.classList.contains("detached"),
      sized: el.classList.contains("sized"),
    };
  }
  function change(t, dx, dy) {
    const l = limits(t.el),
      west = t.side.includes("w"),
      north = t.side.includes("n"),
      horiz = west || t.side.includes("e"),
      vert = north || t.side.includes("s");
    const w = horiz
      ? clamp(
          t.w + (west ? -dx : dx),
          l.minW,
          west ? t.x + t.w - rail() - 4 : innerWidth - t.x - 4,
        )
      : t.w;
    const h = vert
      ? clamp(
          t.h + (north ? -dy : dy),
          l.minH,
          north ? t.y + t.h - 4 : innerHeight - t.y - 4,
        )
      : t.h;
    const el = t.el;
    applySize(el, w, h);
    t.final = store.shift(
      el,
      west ? t.x + t.w - w : t.x,
      north ? t.y + t.h - h : t.y,
    );
  }
  function commit(t) {
    if (!t.final) return;
    store.save(t.el, { w: t.el.offsetWidth, h: t.el.offsetHeight }, t.final);
  }
  function cancel() {
    if (!resize) return;
    const t = resize;
    resize = null;
    for (const p of ["left", "top", "right", "bottom", "width", "height"])
      t.el.style[p] = t[p];
    t.el.classList.toggle("sized", t.sized);
    t.el.classList.toggle("detached", t.detached);
  }
  function initialize(api) {
    store = api;
    const observer = new MutationObserver((changes) => {
      for (const change of changes)
        for (const n of change.addedNodes) {
          if (n.nodeType !== 1 || n.matches(".size-edge,[data-maximize]"))
            continue;
          const el = n.matches("[data-surface]")
            ? n
            : n.matches("[data-grip]")
              ? n.closest("[data-surface]")
              : null;
          if (el) decorate(el);
        }
    });
    observer.observe(document.body, { childList: true, subtree: true });
  }
  document.addEventListener(
    "click",
    (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.hasAttribute("data-maximize")) {
        full(b.closest("[data-surface]"));
        e.stopImmediatePropagation();
        return;
      }
      if (
        active &&
        b.closest("[data-surface]") === active &&
        b.matches(
          "[data-wop],[data-settings-close],[data-drawer-close],[data-dock],[data-menu-close],#record-toggle,#wmenu [data-open],#wmenu [data-reset]",
        )
      ) {
        leave();
        if (b.id === "record-toggle") b.focus({ preventScroll: true });
      }
    },
    true,
  );
  document.addEventListener(
    "pointerdown",
    (e) => {
      const grip = e.target.closest("[data-edge]");
      if (!grip || e.button !== 0) return;
      const el = grip.closest("[data-surface]");
      if (el === active) return;
      resize = {
        ...start(el, grip.dataset.edge),
        sx: e.clientX,
        sy: e.clientY,
      };
      store.top(el);
      grip.setPointerCapture(e.pointerId);
      e.preventDefault();
      e.stopImmediatePropagation();
    },
    true,
  );
  document.addEventListener(
    "pointermove",
    (e) => {
      if (resize) change(resize, e.clientX - resize.sx, e.clientY - resize.sy);
    },
    true,
  );
  document.addEventListener(
    "pointerup",
    () => {
      if (resize) {
        commit(resize);
        resize = null;
      }
    },
    true,
  );
  document.addEventListener("pointercancel", cancel);
  addEventListener("blur", cancel);
  document.addEventListener(
    "keydown",
    (e) => {
      if (e.key === "Escape" && resize) {
        cancel();
        e.preventDefault();
        e.stopImmediatePropagation();
        return;
      }
      const dialog = q("#dialog");
      const modalOver =
        dialog &&
        !dialog.classList.contains("hide") &&
        active &&
        !active.closest("#dialog");
      if (active && !modalOver && e.key === "Escape") {
        leave();
        e.preventDefault();
        e.stopImmediatePropagation();
        return;
      }
      if (active && !modalOver && e.key === "Tab") {
        const items = [
          ...active.querySelectorAll(
            "button:not([disabled]),input:not([disabled]),select,a[href],[tabindex='0']",
          ),
        ].filter(
          (item) => item.getClientRects().length && !item.closest("[inert]"),
        );
        if (
          items.length &&
          ((!e.shiftKey && document.activeElement === items.at(-1)) ||
            (e.shiftKey && document.activeElement === items[0]))
        ) {
          e.preventDefault();
          (e.shiftKey ? items.at(-1) : items[0]).focus();
          return;
        }
      }
      const edge = e.target.closest("[data-edge]");
      if (
        !edge ||
        !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)
      )
        return;
      const el = edge.closest("[data-surface]");
      if (el === active) return;
      const b = el.getBoundingClientRect();
      const west = b.right > innerWidth - 22,
        north = b.bottom > innerHeight - 22;
      const t = start(el, (north ? "n" : "s") + (west ? "w" : "e"));
      change(
        t,
        (west ? -1 : 1) * ({ ArrowLeft: -16, ArrowRight: 16 }[e.key] || 0),
        (north ? -1 : 1) * ({ ArrowUp: -16, ArrowDown: 16 }[e.key] || 0),
      );
      commit(t);
      e.preventDefault();
      e.stopImmediatePropagation();
    },
    true,
  );
  return {
    initialize,
    restore,
    beforeRender,
    afterRender,
    exitFull,
    dialogClosed,
    beginNavigation,
    openChild,
    placeFloating,
    workspaceFull: () => active?.dataset.surface,
    isFull: (el) => el === active,
  };
})();
