/* The desktop bridge takes typed operations. The C++ host keeps the session credential. */
(() => {
  const config = window.__novelDesktop;
  const transport = window.chrome?.webview;
  if (!config || !transport) return;

  const pending = new Map();
  const q = (selector) => document.querySelector(selector);
  let current = null;
  let address = { server: config.server, work_id: config.work_id, branch_id: config.branch_id };
  const authErrors = new Set(["UNAUTHENTICATED", "AUTHENTICATION_REQUIRED", "INVALID_TOKEN", "GRANT_REVOKED"]);

  function connectionHint(errorCode = "") {
    if (!current) return;
    const prefix = errorCode === "NETWORK_UNAVAILABLE" ? "连接中断 · " :
      authErrors.has(errorCode) ? "请重新连接 · " : "";
    q("aside .workspace .hint").textContent = prefix + "分支 · " + current.world_ref.branch_id.slice(0, 8);
  }

  const request = (operation, args = {}) => new Promise((resolve, reject) => {
    const id = crypto.randomUUID();
    const deadline_ms = Date.now() + 20000;
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(Object.assign(Error("工作台未收到处理结果，请用原提交重试或重新读取。"), { code: "REQUEST_RESULT_UNKNOWN" }));
    }, 22000);
    pending.set(id, { resolve, reject, timer, usesAuthor: operation !== "connect" && !args.token });
    try {
      transport.postMessage({ id, operation, arguments: args, deadline_ms });
    } catch (error) {
      clearTimeout(timer);
      pending.delete(id);
      reject(error);
    }
  });

  transport.addEventListener("message", ({ data }) => {
    const response = pending.get(data?.id);
    if (!response) return;
    clearTimeout(response.timer);
    pending.delete(data.id);
    if (response.usesAuthor && (!data.error || data.code === "NETWORK_UNAVAILABLE" || authErrors.has(data.code))) {
      connectionHint(data.code);
    }
    if (data.error) response.reject(Object.assign(Error(data.error), { code: data.code || undefined }));
    else response.resolve(data.result);
  });

  function showScope(read) {
    current = read;
    const workspace = q("aside .workspace");
    workspace.querySelector("b").textContent = read.work_title ||
      read.world_ref.work_id.slice(0, 8);
    connectionHint();
    window.dispatchEvent(new CustomEvent("nf:ready", { detail: read }));
  }

  function connect(message = "") {
    if (q("#live-connect")) return;
    const dialog = document.createElement("div");
    dialog.className = "dialog";
    dialog.id = "live-connect";
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", "live-connect-title");
    dialog.innerHTML = `<div class="panel" data-surface="author-connection">
      <header class="desk-grip" data-grip tabindex="0"><strong>打开作品</strong></header>
      <form class="command-body">
        <h2 id="live-connect-title">连接小说服务</h2>
        <label>服务地址<input name="server" type="url" required></label>
        <label>作品 ID<input name="work_id" required maxlength="36"></label>
        <label>分支 ID<input name="branch_id" required maxlength="36"></label>
        <label>访问凭据<input name="token" type="password" required minlength="16" maxlength="256" autocomplete="off"></label>
        <p role="status"></p><div class="end">${current ? '<button type="button" data-cancel-connect>取消</button>' : ""}
        <button type="submit" class="primary">连接作品</button></div>
      </form></div>`;
    document.body.append(dialog);
    const form = dialog.querySelector("form");
    for (const key of ["server", "work_id", "branch_id"]) form.elements[key].value = address[key] || "";
    form.querySelector("[role=status]").textContent = message;
    const cancel = form.querySelector("[data-cancel-connect]");
    if (cancel) {
      cancel.onclick = () => {
        dialog.remove();
        q("#open-settings")?.focus();
      };
      dialog.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !cancel.disabled) {
          event.preventDefault();
          cancel.click();
        }
      });
    }
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = form.querySelector("button[type=submit]");
      const status = form.querySelector("[role=status]");
      button.disabled = true;
      if (cancel) cancel.disabled = true;
      const args = Object.fromEntries(new FormData(form));
      form.elements.token.value = "";
      status.textContent = "正在核验分支授权…";
      try {
        const read = await request("connect", args);
        address = { server: args.server, work_id: args.work_id, branch_id: args.branch_id };
        dialog.remove();
        showScope(read);
      } catch (error) {
        status.textContent = error.message;
        button.disabled = false;
        if (cancel) cancel.disabled = false;
        form.elements.token.focus();
      }
    });
    form.elements[address.work_id ? "token" : "work_id"].focus();
  }

  async function start() {
    q("aside .workspace b").textContent = "未连接作品";
    q("aside .workspace .hint").textContent = "小说工作台";
    if (!config.paired) {
      connect();
      return;
    }
    try {
      showScope(await request("world.read"));
    } catch (error) {
      connect(error.message);
    }
  }

  function layoutKey() {
    if (!current?.editor_id) return null;
    const { work_id, branch_id } = current.world_ref;
    return JSON.stringify([new URL(address.server).origin, current.editor_id, work_id, branch_id]);
  }

  window.NovelHost = Object.freeze({ request, start, reconnect: () => connect(), current: () => current, layoutKey });
})();
