#include "backend.h"
#include "resource_ids.h"
#include "world_view.h"

#include <WebView2.h>
#include <dwmapi.h>
#include <shlobj.h>
#include <shellapi.h>
#include <wrl/client.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <filesystem>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <regex>
#include <string_view>
#include <utility>

namespace nf::desktop {
namespace {
using Microsoft::WRL::ComPtr;
using nlohmann::json;

constexpr auto windowClass = L"NovelFactory.Workbench";
constexpr auto visualHost = L"novelfactory.local";
constexpr std::wstring_view workbenchUrl = L"https://novelfactory.local/prototype.html";

template<class Interface, class First, class Second>
class Callback final : public Interface {
public:
    using Procedure = std::function<HRESULT(First, Second)>;

    Callback(REFIID iid, Procedure call) : iid_(iid), call_(std::move(call)) {}

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** value) override {
        if (!value) return E_POINTER;
        *value = nullptr;
        if (!IsEqualIID(iid, IID_IUnknown) && !IsEqualIID(iid, iid_)) return E_NOINTERFACE;
        *value = static_cast<Interface*>(this);
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs_; }
    ULONG STDMETHODCALLTYPE Release() override {
        const auto count = --refs_;
        if (!count) delete this;
        return count;
    }
    HRESULT STDMETHODCALLTYPE Invoke(First first, Second second) override {
        try { return call_(first, second); } catch (...) { return E_FAIL; }
    }

private:
    GUID iid_;
    Procedure call_;
    std::atomic<ULONG> refs_{1};
};

template<class Interface, class First, class Second, class Function>
ComPtr<Interface> callback(REFIID iid, Function&& function) {
    ComPtr<Interface> handler;
    handler.Attach(new Callback<Interface, First, Second>(iid, std::forward<Function>(function)));
    return handler;
}

std::filesystem::path moduleDirectory() {
    std::wstring file(32768, L'\0');
    const DWORD count = GetModuleFileNameW(nullptr, file.data(), static_cast<DWORD>(file.size()));
    file.resize(count);
    return std::filesystem::path(file).parent_path();
}

std::filesystem::path webDataDirectory() {
    PWSTR local = nullptr;
    if (FAILED(SHGetKnownFolderPath(FOLDERID_LocalAppData, KF_FLAG_CREATE, nullptr, &local))) return {};
    auto directory = std::filesystem::path(local) / L"NovelFactory" / L"Workbench";
    CoTaskMemFree(local);
    return directory;
}

bool trusted(std::wstring_view address) {
    return address == workbenchUrl || (address.starts_with(workbenchUrl) && address[workbenchUrl.size()] == L'#');
}

struct Arguments {
    Profile profile{L"http://127.0.0.1:8000", {}, {}, {}};
    bool layoutPreview = false;
};

Arguments arguments() {
    Arguments input;
    int count = 0;
    PWSTR* values = CommandLineToArgvW(GetCommandLineW(), &count);
    bool tokenFromPipe = false;
    for (int i = 1; values && i < count; ++i) {
        const std::wstring_view flag = values[i];
        if (flag == L"--auth-stdin") tokenFromPipe = true;
        else if (flag == L"--layout-preview") input.layoutPreview = true;
        else if (i + 1 < count && flag == L"--server") input.profile.server = values[++i];
        else if (i + 1 < count && flag == L"--work") input.profile.work = values[++i];
        else if (i + 1 < count && flag == L"--branch") input.profile.branch = values[++i];
    }
    if (values) LocalFree(values);
    if (tokenFromPipe) {
        std::array<char, 260> buffer{};
        const HANDLE stream = GetStdHandle(STD_INPUT_HANDLE);
        if (GetFileType(stream) == FILE_TYPE_PIPE) {
            DWORD used = 0;
            while (used < buffer.size()) {
                DWORD read = 0;
                if (!ReadFile(stream, buffer.data() + used, static_cast<DWORD>(buffer.size()) - used, &read, nullptr)
                    || read == 0) break;
                used += read;
            }
            std::string_view token(buffer.data(), used);
            // Windows PowerShell may send a UTF-8 preamble on redirected standard input.
            if (token.starts_with("\xef\xbb\xbf")) token.remove_prefix(3);
            if (token.size() >= 16 && token.size() <= 256) input.profile.token = utf16(token);
        }
        SecureZeroMemory(buffer.data(), buffer.size());
    }
    return input;
}

constexpr std::pair<std::string_view, std::wstring_view> serviceRoutes[] = {
    {"world.read", L"/world-draft/read"}, {"world.subjects", L"/world-draft/subjects"},
    {"world.workspaceRead", L"/world-draft/workspace_read"}, {"world.workspaceSave", L"/world-draft/workspace_save"},
    {"world.query", L"/world-draft/query"}, {"world.activity", L"/world-draft/activity"},
    {"world.atlas_versions", L"/world-draft/atlas_versions"},
    {"world.atlas_entity", L"/world-draft/atlas_entity"},
    {"world.atlas_event", L"/world-draft/atlas_event"},
    {"world.atlas_neighbors", L"/world-draft/atlas_neighbors"},
    {"world.history", L"/world-draft/history"}, {"world.evidence", L"/world-draft/evidence"},
    {"world.workflow", L"/world-draft/workflow"}, {"world.compare", L"/world-draft/compare"},
    {"world.genreRead", L"/world-draft/genre_read"}, {"world.genrePreview", L"/world-draft/genre_preview"},
    {"world.genreApply", L"/world-draft/genre_apply"},
    {"world.submit", L"/world-draft/submit"}, {"world.planPreview", L"/world-draft/plan_preview"},
    {"world.planSubmit", L"/world-draft/plan_submit"},
    {"world.importPreview", L"/world-draft/import_preview"},
    {"world.importStage", L"/world-draft/import_stage"},
    {"world.importStatus", L"/world-draft/import_status"},
    {"world.importApply", L"/world-draft/import_apply"},
    {"world.importRebase", L"/world-draft/import_rebase"},
    {"world.importWithdrawPreview", L"/world-draft/import_withdraw_preview"},
    {"world.importWithdraw", L"/world-draft/import_withdraw"},
    {"world.importExtractions", L"/world-draft/import_extractions"},
    {"world.importExtractionReview", L"/world-draft/import_extraction_review"},
    {"scene.checkpointSave", L"/scene-draft/checkpoint_save"},
    {"scene.checkpointList", L"/scene-draft/checkpoint_list"},
    {"scene.checkpointRead", L"/scene-draft/checkpoint_read"},
    {"world.publicationList", L"/world-draft/publication_list"},
    {"world.publicationRead", L"/world-draft/publication_read"},
    {"world.publicationSchedule", L"/world-draft/publication_schedule"},
    {"world.publicationExport", L"/world-draft/publication_export"},
    {"world.publicationRecord", L"/world-draft/publication_record"},
    {"world.search", L"/world-draft/search"},
    {"scene.replacePreview", L"/scene-draft/replace_preview"}, {"scene.replaceApply", L"/scene-draft/replace_apply"},
    {"scene.replaceUndo", L"/scene-draft/replace_undo"},
    {"scene.structurePreview", L"/scene-draft/structure_preview"}, {"scene.structureApply", L"/scene-draft/structure_apply"},
    {"scene.structureRead", L"/scene-draft/structure_read"},
    {"scene.bookmarkSave", L"/scene-draft/bookmark_save"}, {"scene.bookmarkList", L"/scene-draft/bookmark_list"},
    {"scene.bookmarkRemove", L"/scene-draft/bookmark_remove"},
    {"scene.list", L"/scene-draft/list"}, {"scene.read", L"/scene-draft/read"},
    {"scene.compare", L"/scene-draft/compare"}, {"scene.submit", L"/scene-draft/submit"},
    {"library.list", L"/api/v1/library/list"}, {"library.update", L"/api/v1/library/update"},
    {"library.subjects", L"/api/v1/library/subjects"}, {"library.query", L"/api/v1/library/query"},
    {"library.settings", L"/api/v1/library/settings"}, {"library.settingRead", L"/api/v1/library/setting_read"},
    {"library.setting_impacts", L"/api/v1/library/setting_impacts"},
    {"library.setting_publications", L"/api/v1/library/setting_publications"},
    {"library.setting_usage_record", L"/api/v1/library/setting_usage_record"},
    {"library.setting_impact_review", L"/api/v1/library/setting_impact_review"},
    {"library.search", L"/api/v1/library/search"},
    {"library.search_read", L"/api/v1/library/search_read"},
    {"library.branchScopes", L"/api/v1/library/branch_scene_scopes"},
    {"library.branchCompare", L"/api/v1/library/branch_scene_compare"},
    {"library.branchApply", L"/api/v1/library/branch_scene_apply"},
    {"library.branch_setting_preview", L"/api/v1/library/branch_setting_preview"},
    {"library.branch_setting_apply", L"/api/v1/library/branch_setting_apply"},
};

struct Pending {
    std::string id;
    std::optional<Profile> connecting;
    std::uint64_t profileEpoch;
    std::chrono::steady_clock::time_point deadline;
};

class Workbench {
public:
    explicit Workbench(Arguments arguments)
        : profile_(std::move(arguments.profile)), preview_(arguments.layoutPreview) {}

    ~Workbench() {
        if (backend_) backend_->stop();
        if (atlasBackend_) atlasBackend_->stop();
        browser_.Reset();
        if (controller_) controller_->Close();
        controller_.Reset();
        if (loader_) FreeLibrary(loader_);
    }

    static LRESULT CALLBACK windowProc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam) {
        auto* app = reinterpret_cast<Workbench*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        if (message == WM_NCCREATE) {
            app = static_cast<Workbench*>(reinterpret_cast<CREATESTRUCTW*>(lparam)->lpCreateParams);
            app->window_ = hwnd;
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(app));
        }
        if (!app) return DefWindowProcW(hwnd, message, wparam, lparam);
        switch (message) {
        case WM_CREATE: return app->start() ? 0 : -1;
        case WM_SIZE: app->resize(); return 0;
        case WM_DPICHANGED: {
            const auto* rect = reinterpret_cast<const RECT*>(lparam);
            SetWindowPos(hwnd, nullptr, rect->left, rect->top, rect->right - rect->left, rect->bottom - rect->top,
                         SWP_NOACTIVATE | SWP_NOZORDER);
            return 0;
        }
        case WM_SETFOCUS:
            if (app->controller_) app->controller_->MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
            return 0;
        case backendReady: app->accept(); return 0;
        case WM_DESTROY: PostQuitMessage(0); return 0;
        default: return DefWindowProcW(hwnd, message, wparam, lparam);
        }
    }

private:
    bool start() {
        if (!std::filesystem::is_regular_file(moduleDirectory() / "ui" / "prototype.html")) {
            fail(L"应用界面文件缺失。请使用完整的 NovelFactory 桌面包。");
            return false;
        }
        const auto library = moduleDirectory() / L"WebView2Loader.dll";
        loader_ = LoadLibraryExW(library.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (!loader_) {
            fail(L"无法加载随应用提供的 WebView2 组件。");
            return false;
        }
        const auto startEnvironment = reinterpret_cast<decltype(&CreateCoreWebView2EnvironmentWithOptions)>(
            GetProcAddress(loader_, "CreateCoreWebView2EnvironmentWithOptions"));
        if (!startEnvironment) return false;
        backend_ = std::make_unique<Backend>(window_);
        if (!preview_) atlasBackend_ = std::make_unique<Backend>(window_);
        const auto path = webDataDirectory();
        if (path.empty()) return false;
        const auto whenCreated = callback<ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler, HRESULT, ICoreWebView2Environment*>(
            IID_ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler, [this](HRESULT status, ICoreWebView2Environment* environment) {
                if (FAILED(status) || !environment) {
                    fail(L"无法启动 Microsoft Edge WebView2 Runtime。");
                    return S_OK;
                }
                const auto whenReady = callback<ICoreWebView2CreateCoreWebView2ControllerCompletedHandler, HRESULT, ICoreWebView2Controller*>(
                    IID_ICoreWebView2CreateCoreWebView2ControllerCompletedHandler, [this](HRESULT error, ICoreWebView2Controller* controller) {
                        if (FAILED(error) || !controller || !initialize(controller)) fail(L"无法打开 NovelFactory 工作台界面。");
                        return S_OK;
                    });
                if (FAILED(environment->CreateCoreWebView2Controller(window_, whenReady.Get()))) fail(L"无法创建桌面工作台窗口。");
                return S_OK;
            });
        if (FAILED(startEnvironment(nullptr, path.c_str(), nullptr, whenCreated.Get()))) {
            fail(L"请检查 Windows 上的 Microsoft Edge WebView2 Runtime。");
            return false;
        }
        return true;
    }

    bool initialize(ICoreWebView2Controller* controller) {
        controller_ = controller;
        if (FAILED(controller_->get_CoreWebView2(browser_.GetAddressOf()))) return false;
        ComPtr<ICoreWebView2_3> localContent;
        if (FAILED(browser_->QueryInterface(IID_ICoreWebView2_3, reinterpret_cast<void**>(localContent.GetAddressOf())))
            || FAILED(localContent->SetVirtualHostNameToFolderMapping(visualHost, (moduleDirectory() / L"ui").c_str(),
                     COREWEBVIEW2_HOST_RESOURCE_ACCESS_KIND_DENY))) return false;

        const auto navigation = callback<ICoreWebView2NavigationStartingEventHandler, ICoreWebView2*, ICoreWebView2NavigationStartingEventArgs*>(
            IID_ICoreWebView2NavigationStartingEventHandler, [](ICoreWebView2*, ICoreWebView2NavigationStartingEventArgs* args) {
                PWSTR raw = nullptr;
                const bool allow = SUCCEEDED(args->get_Uri(&raw)) && raw && trusted(raw);
                CoTaskMemFree(raw);
                return args->put_Cancel(!allow);
            });
        const auto popup = callback<ICoreWebView2NewWindowRequestedEventHandler, ICoreWebView2*, ICoreWebView2NewWindowRequestedEventArgs*>(
            IID_ICoreWebView2NewWindowRequestedEventHandler, [](ICoreWebView2*, ICoreWebView2NewWindowRequestedEventArgs* args) {
                return args->put_Handled(TRUE);
            });
        const auto frame = callback<ICoreWebView2NavigationStartingEventHandler, ICoreWebView2*, ICoreWebView2NavigationStartingEventArgs*>(
            IID_ICoreWebView2NavigationStartingEventHandler, [](ICoreWebView2*, ICoreWebView2NavigationStartingEventArgs* args) {
                PWSTR raw = nullptr;
                const bool allow = SUCCEEDED(args->get_Uri(&raw)) && raw
                    && std::wstring_view(raw) == L"https://novelfactory.local/library.html";
                CoTaskMemFree(raw);
                return args->put_Cancel(!allow);
            });
        EventRegistrationToken registration{};
        if (FAILED(browser_->add_NavigationStarting(navigation.Get(), &registration))
            || FAILED(browser_->add_FrameNavigationStarting(frame.Get(), &registration))
            || FAILED(browser_->add_NewWindowRequested(popup.Get(), &registration))) return false;
        if (!preview_) {
            const auto message = callback<ICoreWebView2WebMessageReceivedEventHandler, ICoreWebView2*, ICoreWebView2WebMessageReceivedEventArgs*>(
                IID_ICoreWebView2WebMessageReceivedEventHandler, [this](ICoreWebView2*, ICoreWebView2WebMessageReceivedEventArgs* args) {
                    return receive(args);
                });
            if (FAILED(browser_->add_WebMessageReceived(message.Get(), &registration))) return false;
            const json settings = {{"server", utf8(profile_.server)}, {"work_id", utf8(profile_.work)},
                {"branch_id", utf8(profile_.branch)}, {"paired", !profile_.token.empty()}};
            const auto init = utf16("Object.defineProperty(window,'__novelDesktop',{value:Object.freeze(" + settings.dump() + ")});");
            const auto installed = callback<ICoreWebView2AddScriptToExecuteOnDocumentCreatedCompletedHandler, HRESULT, LPCWSTR>(
                IID_ICoreWebView2AddScriptToExecuteOnDocumentCreatedCompletedHandler, [this](HRESULT status, LPCWSTR) {
                    if (FAILED(status) || FAILED(browser_->Navigate(workbenchUrl.data()))) fail(L"无法启动工作台数据连接。");
                    return S_OK;
                });
            resize();
            return SUCCEEDED(browser_->AddScriptToExecuteOnDocumentCreated(init.c_str(), installed.Get()));
        }
        resize();
        return SUCCEEDED(browser_->Navigate(workbenchUrl.data()));
    }

    HRESULT receive(ICoreWebView2WebMessageReceivedEventArgs* args) {
        PWSTR source = nullptr;
        const bool allow = SUCCEEDED(args->get_Source(&source)) && source && trusted(source);
        CoTaskMemFree(source);
        if (!allow) return E_ACCESSDENIED;
        PWSTR data = nullptr;
        if (FAILED(args->get_WebMessageAsJson(&data)) || !data) return E_INVALIDARG;
        auto message = json::parse(utf8(data), nullptr, false);
        CoTaskMemFree(data);
        if (!message.is_object() || !message.contains("id") || !message["id"].is_string()
            || !message.contains("operation") || !message["operation"].is_string()
            || !message.contains("arguments") || !message["arguments"].is_object()) return E_INVALIDARG;
        const auto id = message["id"].get<std::string>();
        if (id.size() != 36) return E_INVALIDARG;
        auto budget = std::chrono::duration_cast<std::chrono::milliseconds>(requestBudget);
        if (const auto expiry = message.find("deadline_ms"); expiry != message.end()) {
            if (!expiry->is_number_integer()) return E_INVALIDARG;
            const auto now = std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::system_clock::now().time_since_epoch()).count();
            const auto target = expiry->get<std::int64_t>();
            if (target <= now) {
                reply(id, nullptr, L"请求在发送前已超过时限。", "REQUEST_NOT_SENT");
                return S_OK;
            }
            budget = std::min(budget, std::chrono::milliseconds(target - now));
        }
        const auto deadline = std::chrono::steady_clock::now() + budget;
        const auto operation = message["operation"].get<std::string>();
        if (latestConnection_ && operation != "connect") {
            reply(id, nullptr, L"正在核验作品连接，此请求尚未发送。", "CONNECTION_UPDATING");
            return S_OK;
        }
        auto payload = std::move(message["arguments"]);
        const bool importSource = operation == "world.importPreview" || operation == "world.importStage";
        std::size_t requestLimit = importSource ? 3 * 1024 * 1024 : 262144;
        if (operation == "production.completionDecide") {
            constexpr std::size_t maxReviewBytes = 16 * 1024 * 1024;
            requestLimit = ((maxReviewBytes + 2) / 3) * 4 + 8192;
        }
        if (payload.dump().size() > requestLimit) {
            reply(id, nullptr, L"请求内容超过工作台上限。");
            return S_OK;
        }
        if (operation == "connect") {
            for (const auto* field : {"server", "work_id", "branch_id", "token"}) {
                if (!payload.contains(field) || !payload[field].is_string()) return E_INVALIDARG;
            }
            Profile candidate{utf16(payload.value("server", "")), utf16(payload.value("work_id", "")),
                utf16(payload.value("branch_id", "")), utf16(payload.value("token", ""))};
            const std::wregex uuid(L"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}");
            if (!std::regex_match(candidate.work, uuid) || !std::regex_match(candidate.branch, uuid)
                || candidate.token.size() < 16 || candidate.token.size() > 256
                || candidate.token.find_first_of(L"\r\n") != std::wstring::npos) {
                reply(id, nullptr, L"请填写作品、分支和对应的访问凭据。");
                return S_OK;
            }
            queue(id, candidate, candidate.authorPath(L"/world-draft/read"), json::object(), deadline, candidate);
            return S_OK;
        }
        static constexpr std::pair<std::string_view, std::wstring_view> operatorRoutes[] = {
            {"production.resume", L"/production/resume"},
            {"production.taskCancel", L"/production/task_cancel"},
            {"production.planAdopt", L"/production/plan_adopt"},
            {"production.queueIntake", L"/production/queue_intake"},
            {"production.taskPriority", L"/production/task_priority"},
            {"production.branchFork", L"/production/branch_fork"},
            {"production.branchArchive", L"/production/branch_archive"},
            {"production.completionPrepare", L"/production/completion_prepare"},
            {"production.completionDecide", L"/production/completion_decide"},
            {"backup.list", L"/api/v1/workspace-backup/list"},
            {"backup.start", L"/api/v1/workspace-backup/start"},
            {"backup.read", L"/api/v1/workspace-backup/read"},
            {"backup.resume", L"/api/v1/workspace-backup/resume"},
        };
        const auto operatorRoute = std::find_if(std::begin(operatorRoutes), std::end(operatorRoutes),
            [&](const auto& entry) { return entry.first == operation; });
        if (operatorRoute != std::end(operatorRoutes) && !profile_.token.empty()) {
            if (!payload.contains("token") || !payload["token"].is_string()) return E_INVALIDARG;
            Profile operatorProfile = profile_;
            operatorProfile.token = utf16(payload["token"].get<std::string>());
            if (operatorProfile.token.size() < 16 || operatorProfile.token.size() > 256
                || operatorProfile.token.find_first_of(L"\r\n") != std::wstring::npos) {
                reply(id, nullptr, operation.starts_with("backup.") ? L"请填写备份操作员凭据。" : L"请填写当前分支的调度凭据。");
                return S_OK;
            }
            payload.erase("token");
            const auto path = operatorRoute->second.starts_with(L"/api/v1/")
                ? std::wstring(operatorRoute->second) : profile_.authorPath(operatorRoute->second);
            queue(id, operatorProfile, path, std::move(payload), deadline, std::nullopt);
            return S_OK;
        }
        const auto route = std::find_if(std::begin(serviceRoutes), std::end(serviceRoutes),
            [&](const auto& entry) { return entry.first == operation; });
        if (route == std::end(serviceRoutes) || profile_.token.empty()) {
            reply(id, nullptr, L"该操作需要已连接的工作区。");
            return S_OK;
        }
        const auto path = route->second.starts_with(L"/api/v1/") ? std::wstring(route->second) : profile_.authorPath(route->second);
        queue(id, profile_, path, std::move(payload), deadline, std::nullopt,
            operation == "world.query" || operation.starts_with("world.atlas_"));
        return S_OK;
    }

    void queue(const std::string& id, const Profile& profile, std::wstring path, json body,
               std::chrono::steady_clock::time_point deadline, std::optional<Profile> connecting, bool atlas = false) {
        const auto serial = ++serial_;
        auto& worker = atlas && atlasBackend_ ? *atlasBackend_ : *backend_;
        if (!worker.enqueue({RequestKind::DesktopBridge, serial, profile, std::move(path), std::move(body), deadline})) {
            reply(id, nullptr, L"当前通道请求繁忙，此请求尚未发送。", "DESKTOP_BACKPRESSURE");
            return;
        }
        if (connecting) latestConnection_ = serial;
        pending_.emplace(serial, Pending{id, std::move(connecting), profileEpoch_, deadline});
    }

    void accept() {
        deliver(backend_->take());
        if (atlasBackend_) deliver(atlasBackend_->take());
    }

    void deliver(std::deque<Reply> responses) {
        for (auto& response : responses) {
            const auto found = pending_.find(response.generation);
            if (found == pending_.end()) continue;
            auto& pending = found->second;
            if (pending.connecting) {
                const bool latest = response.generation == latestConnection_;
                if (latest) latestConnection_ = 0;
                if (!latest || std::chrono::steady_clock::now() >= pending.deadline) {
                    reply(pending.id, nullptr, L"本次连接已失效，请重新连接。", "CONNECTION_EXPIRED");
                } else {
                    if (response.error.empty()) {
                        profile_ = std::move(*pending.connecting);
                        ++profileEpoch_;
                    }
                    reply(pending.id, response.data, response.error, response.errorCode);
                }
            } else if (pending.profileEpoch != profileEpoch_) {
                reply(pending.id, nullptr, L"作品连接已切换，请在原作品核对该操作结果。", "CONNECTION_CHANGED");
            } else {
                reply(pending.id, response.data, response.error, response.errorCode);
            }
            pending_.erase(found);
        }
    }

    void reply(const std::string& id, const json& value, const std::wstring& error, const std::string& errorCode = {}) {
        if (!browser_) return;
        const auto data = utf16(json{{"id", id}, {"result", value}, {"error", utf8(error)}, {"code", errorCode}}.dump());
        browser_->PostWebMessageAsJson(data.c_str());
    }

    void resize() {
        if (!controller_) return;
        RECT bounds{};
        GetClientRect(window_, &bounds);
        controller_->put_Bounds(bounds);
    }

    void fail(const wchar_t* error) {
        MessageBoxW(window_, error, L"NovelFactory", MB_OK | MB_ICONERROR);
    }

    Profile profile_;
    bool preview_ = false;
    HWND window_ = nullptr;
    HMODULE loader_ = nullptr;
    std::unique_ptr<Backend> backend_;
    std::unique_ptr<Backend> atlasBackend_;
    ComPtr<ICoreWebView2Controller> controller_;
    ComPtr<ICoreWebView2> browser_;
    std::uint64_t serial_ = 0;
    std::uint64_t latestConnection_ = 0;
    std::uint64_t profileEpoch_ = 0;
    std::map<std::uint64_t, Pending> pending_;
};

void fitInitialWindow(HWND window) {
    MONITORINFO monitor{};
    monitor.cbSize = sizeof(monitor);
    RECT bounds{};
    if (!GetMonitorInfoW(MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), &monitor)
        || !GetWindowRect(window, &bounds)) return;
    const auto dpi = GetDpiForWindow(window);
    const auto& work = monitor.rcWork;
    const LONG width = std::min<LONG>(MulDiv(1280, dpi, USER_DEFAULT_SCREEN_DPI), work.right - work.left);
    const LONG height = std::min<LONG>(MulDiv(850, dpi, USER_DEFAULT_SCREEN_DPI), work.bottom - work.top);
    SetWindowPos(window, nullptr, std::clamp(bounds.left, work.left, work.right - width),
                 std::clamp(bounds.top, work.top, work.bottom - height), width, height, SWP_NOACTIVATE | SWP_NOZORDER);
}

} // namespace
} // namespace nf::desktop

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int show) {
    using namespace nf::desktop;
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    const HRESULT apartment = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    if (FAILED(apartment)) return 1;
    int result = 1;
    {
        Workbench app(arguments());
        WNDCLASSEXW type{};
        type.cbSize = sizeof(type);
        type.hInstance = instance;
        type.lpfnWndProc = Workbench::windowProc;
        type.lpszClassName = windowClass;
        type.hCursor = LoadCursorW(nullptr, IDC_ARROW);
        type.hIcon = LoadIconW(instance, MAKEINTRESOURCEW(IDI_NOVELFACTORY));
        type.hIconSm = static_cast<HICON>(LoadImageW(instance, MAKEINTRESOURCEW(IDI_NOVELFACTORY), IMAGE_ICON,
            GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON), LR_SHARED));
        type.hbrBackground = CreateSolidBrush(RGB(8, 18, 29));
        if (RegisterClassExW(&type)) {
            const HWND window = CreateWindowExW(0, windowClass, L"NovelFactory · 小说工坊",
                WS_OVERLAPPEDWINDOW, CW_USEDEFAULT, CW_USEDEFAULT, 1280, 850, nullptr, nullptr, instance, &app);
            if (window) {
                fitInitialWindow(window);
                BOOL dark = TRUE;
                DwmSetWindowAttribute(window, 20, &dark, sizeof(dark));
                ShowWindow(window, show);
                MSG message{};
                while (GetMessageW(&message, nullptr, 0, 0) > 0) {
                    TranslateMessage(&message);
                    DispatchMessageW(&message);
                }
                result = static_cast<int>(message.wParam);
            }
            UnregisterClassW(windowClass, instance);
        }
        DeleteObject(type.hbrBackground);
    }
    CoUninitialize();
    return result;
}
