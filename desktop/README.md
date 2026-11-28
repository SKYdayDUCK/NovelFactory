# NovelFactory Windows 桌面应用

桌面程序使用 C++20 和 Win32 管理窗口，并使用 WinHTTP 后台线程连接 NovelFactory 服务。WebView2 加载本地规划原型。网页预览和桌面版使用同一套布局、样式、图标、画布及面板交互。桌面程序把作品数据交给本地界面，访问凭据保留在 C++ 进程中。 [WebView2 本地内容](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/working-with-local-content) · [WinHTTP](https://learn.microsoft.com/en-us/windows/win32/winhttp/winhttp-functions)

## 构建与启动

在 NovelFactory 仓库目录使用 Windows MSVC 或 MSYS2 UCRT64 工具链构建。安装包可在已安装 WebView2 Runtime 的 Windows 上运行。 [微软运行时部署文档](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)

```powershell
cmake -S desktop -B build/desktop -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build/desktop
cmake --install build/desktop --prefix build/desktop-app
./build/desktop-app/NovelFactory.exe
```

CMake 默认使用仓库内的 `desktop/ui`。直接在浏览器打开该目录的 `prototype.html` 可以预览同一套界面。可用 `-DNF_LAYOUT_DIR=<目录>` 指定其他完整的界面源码目录。应用目录包含 `NovelFactory.exe`、`WebView2Loader.dll` 和 `ui`。配置时可用 `-DNF_WEBVIEW2_SDK_DIR=<目录>` 指定已解压 SDK，或用 `-DNF_JSON_INCLUDE_DIR=<目录>` 指定本地 JSON 头文件。 [官方 WebView2 SDK](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4370.26)

在已有作品和分支时，填入小说服务地址、作品 ID、分支 ID 及访问凭据。默认服务为 `http://127.0.0.1:8000`，远程服务使用 HTTPS。`--server`、`--work` 和 `--branch` 可预填前三项。`--layout-preview` 用规划原型的示例数据查看界面。常规启动显示当前授权分支的真实记录。

已有迁移完成的数据库和对象目录时，可以使用绑定启动器连接桌面端。书库的逐作品权限由服务端读取 `NF_LIBRARY_BINDINGS_FILE`。 [绑定格式](../docs/author-drafts.md)

```powershell
python scripts/nf.py grant-author --admin-binding <私有控制绑定> --output <新编辑绑定> --role human_editor --world --belief --write
python scripts/nf.py desktop --binding <私有编辑绑定>
```

需要使用「调度台 → 工作区备份」时，通过 `NF_WORKSPACE_BACKUP_BINDING_FILE` 给服务提供私有操作员绑定。在工作台使用对应备份凭据授权。恢复目标由绑定指定，使用单独的空数据库。私有桌面启动器为本地 HTTP 服务分配八个数据库连接槽，MCP stdio 绑定沿用两槽。

### 原生主机与连接

C++ 主机负责窗口与 DPI、界面来源校验、会话凭据和请求路由。世界图谱与编辑请求使用两条独立队列，每条至多有八项排队。每项请求携带共同截止时间。超负荷或等待过期的请求明确显示尚未发送，已发出且未收到回执的请求保持结果待确认。提交时沿用已有幂等键即可核对结果。关窗会唤醒工作线程，并使用 WinHTTP 异步请求的取消与关闭通知结束在途调用。[WinHTTP 并发与关闭规则](https://learn.microsoft.com/en-us/windows/win32/winhttp/concurrency-in-winhttp)

服务连接中断时，作品栏显示当前状态。在「工作台设置 → 更换作品连接」可重填服务地址、作品、分支和访问凭据。成功连接后立即加载新分支，上一会话的迟到应答会返回已切换连接。

WebView2 负责原型布局、画布绘制、鼠标手势与浮窗。Python 应用服务统一提供权限、版本、编辑与调度规则。PostgreSQL 持久化世界、稿件指针和审计，并提供版本、时点及查询索引。在隔离回环服务上验证了队列饱和、跨队列交互、重连、超时和关闭。关窗时在途测试请求的退出样本为 111 毫秒。DPI 验证覆盖本机 96 DPI 和模拟 144 DPI 的原生消息。

## 界面操作

- 在时间线横向拖动画布。滚轮放在刻度尺上可缩放时间，也可以按住右键向两端拖动放大、向中央拖动缩小。画布其余区域向下滚时，时间线平滑收至上方约 30%，下方展开同一个页面内的事件工作台。角色筛选会高亮对应记录。分支凭据含认知授权时，同一视图可查角色认知。
- 关系网可右键拖动旋转，按实体和关系类型筛选。点选节点高亮当前相连关系，双击展收其他时点的灰色实体。点灰色节点跳到对应故事时点，Ctrl+Z 恢复上一时点。详情可查实体历史，图谱顶部可切换故事时点，时间线同步开关默认开启。
- 左侧菜单支持折叠和改宽。抽屉、设置和详情浮窗沿用原型的拖动、调节尺寸和全屏操作。设置可切换直接拖动或按住 Alt 拖动。右下角显示系统记录的作者 Agent 活动。
- 设定页中的书库管理浮窗复用现有目录编辑器。按授权创建宇宙或系列，配置作品归属、题材和排序，发布经审核的设定并固定到目标作品版本。成功写入会刷新桌面书架。
- 纯文本查阅、作品书架、稿件和调度使用同一工作抽屉。世界草稿与稿件修订均可在浮窗对照。稿件页可按段落添加和处理批注，遇到并发修订时保留输入并要求重新核对段号。调度台自动刷新生产记录，提供规划预检、登记、采纳及分支恢复。分支管理员可暂停领取、调整待领任务优先级或取消指定任务代际。审批、管理员操作和恢复沿用各自的分支凭据及 MCP 权限。

桌面端和 MCP 使用同一应用服务、版本引用和权限规则。 [作者与编辑接口](../docs/author-drafts.md)
