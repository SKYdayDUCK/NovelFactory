#include "backend.h"
#include "world_view.h"

#include <winhttp.h>

#include <array>
#include <chrono>
#include <stdexcept>
#include <utility>

namespace nf::desktop {
namespace {

class InternetHandle {
public:
    explicit InternetHandle(HINTERNET handle) : handle_(handle) {}
    InternetHandle(const InternetHandle&) = delete;
    InternetHandle& operator=(const InternetHandle&) = delete;
    ~InternetHandle() { if (handle_) WinHttpCloseHandle(handle_); }
    HINTERNET get() const { return handle_; }
    explicit operator bool() const { return handle_ != nullptr; }

private:
    HINTERNET handle_;
};

struct Address {
    std::wstring host;
    INTERNET_PORT port;
    bool tls;
};

struct ServiceError : std::runtime_error {
    ServiceError(std::string message, std::string code)
        : std::runtime_error(std::move(message)), code(std::move(code)) {}
    std::string code;
};

using Clock = std::chrono::steady_clock;

void requestFailed(DWORD error) {
    if (error == ERROR_WINHTTP_CANNOT_CONNECT || error == ERROR_WINHTTP_NAME_NOT_RESOLVED
        || error == ERROR_WINHTTP_SECURE_FAILURE) {
        throw ServiceError("无法连通小说服务，请检查服务地址或证书。", "NETWORK_UNAVAILABLE");
    }
    throw ServiceError("小说服务未返回处理结果，请用原提交重试或重新读取。", "REQUEST_RESULT_UNKNOWN");
}

class AsyncRequest {
public:
    explicit AsyncRequest(HINTERNET handle) : handle_(handle) {}
    AsyncRequest(const AsyncRequest&) = delete;
    AsyncRequest& operator=(const AsyncRequest&) = delete;

    ~AsyncRequest() {
        if (handle_ && WinHttpCloseHandle(handle_) && observed_) {
            std::unique_lock lock(mutex_);
            wake_.wait(lock, [&] { return closed_; });
        }
    }

    HINTERNET get() const { return handle_; }
    DWORD_PTR context() { return reinterpret_cast<DWORD_PTR>(this); }

    void observe() {
        auto pointer = context();
        if (!WinHttpSetOption(handle_, WINHTTP_OPTION_CONTEXT_VALUE, &pointer, sizeof(pointer))
            || WinHttpSetStatusCallback(handle_, notify, WINHTTP_CALLBACK_FLAG_ALL_COMPLETIONS | WINHTTP_CALLBACK_FLAG_HANDLES, 0)
                == WINHTTP_INVALID_STATUS_CALLBACK) {
            throw ServiceError("无法初始化小说服务请求。", "REQUEST_NOT_SENT");
        }
        observed_ = true;
    }

    DWORD await(BOOL admitted, std::stop_token stop, Clock::time_point deadline) {
        if (!admitted) {
            const DWORD error = GetLastError();
            if (error != ERROR_IO_PENDING) requestFailed(error);
        }
        std::unique_lock lock(mutex_);
        if (!wake_.wait_until(lock, stop, deadline, [&] { return completed_; })) requestFailed(ERROR_WINHTTP_TIMEOUT);
        completed_ = false;
        if (error_) requestFailed(error_);
        return transferred_;
    }

private:
    static void CALLBACK notify(HINTERNET, DWORD_PTR context, DWORD status, void* information, DWORD length) {
        if (!context) return;
        auto& request = *reinterpret_cast<AsyncRequest*>(context);
        std::lock_guard lock(request.mutex_);
        switch (status) {
        case WINHTTP_CALLBACK_STATUS_HANDLE_CLOSING:
            request.closed_ = true;
            break;
        case WINHTTP_CALLBACK_STATUS_REQUEST_ERROR:
            request.error_ = static_cast<WINHTTP_ASYNC_RESULT*>(information)->dwError;
            request.completed_ = true;
            break;
        case WINHTTP_CALLBACK_STATUS_READ_COMPLETE:
            request.transferred_ = length;
            [[fallthrough]];
        case WINHTTP_CALLBACK_STATUS_SENDREQUEST_COMPLETE:
        case WINHTTP_CALLBACK_STATUS_HEADERS_AVAILABLE:
            request.completed_ = true;
            break;
        default:
            return;
        }
        request.wake_.notify_all();
    }

    HINTERNET handle_;
    std::mutex mutex_;
    std::condition_variable_any wake_;
    DWORD error_ = 0;
    DWORD transferred_ = 0;
    bool observed_ = false;
    bool completed_ = false;
    bool closed_ = false;
};

Address parseAddress(const std::wstring& url) {
    URL_COMPONENTS result{};
    result.dwStructSize = sizeof(result);
    result.dwHostNameLength = result.dwUrlPathLength = result.dwExtraInfoLength = DWORD(-1);
    result.dwUserNameLength = result.dwPasswordLength = DWORD(-1);
    if (!WinHttpCrackUrl(url.c_str(), 0, 0, &result) || !result.dwHostNameLength
        || result.dwExtraInfoLength || result.dwUserNameLength || result.dwPasswordLength
        || (result.dwUrlPathLength > 0
            && std::wstring_view(result.lpszUrlPath, result.dwUrlPathLength) != L"/")) {
        throw std::runtime_error("服务地址应形如 http://127.0.0.1:8000");
    }
    std::wstring host(result.lpszHostName, result.dwHostNameLength);
    const bool tls = result.nScheme == INTERNET_SCHEME_HTTPS;
    if (!tls && (result.nScheme != INTERNET_SCHEME_HTTP
        || (host != L"127.0.0.1" && host != L"localhost" && host != L"[::1]" && host != L"::1"))) {
        throw std::runtime_error("本机可使用 HTTP，远程服务地址须使用 HTTPS。");
    }
    return {host, result.nPort, tls};
}

nlohmann::json post(HINTERNET session, const Request& operation, std::stop_token stop) {
    const auto [host, port, tls] = parseAddress(operation.profile.server);
    if (!session) throw std::runtime_error("无法初始化网络会话。");
    InternetHandle connection(WinHttpConnect(session, host.c_str(), port, 0));
    if (!connection) throw std::runtime_error("无法连接小说服务。");
    std::array<char, 16384> buffer{};
    auto body = operation.body.dump();
    const std::wstring headers = L"Content-Type: application/json\r\nAccept: application/json\r\nAuthorization: Bearer "
        + operation.profile.token + L"\r\n";
    AsyncRequest handle(WinHttpOpenRequest(connection.get(), L"POST", operation.path.c_str(),
        nullptr, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, tls ? WINHTTP_FLAG_SECURE : 0));
    if (!handle.get()) throw std::runtime_error("无法创建小说服务请求。");

    if (operation.path.ends_with(L"/world-draft/subjects") || operation.path.ends_with(L"/world-draft/query")) {
        WinHttpSetTimeouts(handle.get(), 3000, 4000, 4000, 19000);
    }

    DWORD redirect = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
    if (!WinHttpSetOption(handle.get(), WINHTTP_OPTION_REDIRECT_POLICY, &redirect, sizeof(redirect))) {
        throw std::runtime_error("无法配置小说服务请求。");
    }
    handle.observe();
    if (stop.stop_requested() || Clock::now() >= operation.deadline)
        throw ServiceError("请求已离开等待队列，尚未发送。", "REQUEST_NOT_SENT");
    handle.await(WinHttpSendRequest(handle.get(), headers.c_str(), static_cast<DWORD>(headers.size()),
            body.data(), static_cast<DWORD>(body.size()), static_cast<DWORD>(body.size()), handle.context()),
        stop, operation.deadline);
    handle.await(WinHttpReceiveResponse(handle.get(), nullptr), stop, operation.deadline);
    DWORD code = 0;
    DWORD length = sizeof(code);
    if (!WinHttpQueryHeaders(handle.get(), WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
            WINHTTP_HEADER_NAME_BY_INDEX, &code, &length, WINHTTP_NO_HEADER_INDEX)) {
        throw std::runtime_error("小说服务响应缺少状态。");
    }

    std::string content;
    while (true) {
        if (stop.stop_requested() || Clock::now() >= operation.deadline) requestFailed(ERROR_WINHTTP_TIMEOUT);
        const auto size = handle.await(WinHttpReadData(handle.get(), buffer.data(), static_cast<DWORD>(buffer.size()), nullptr),
                                       stop, operation.deadline);
        if (!size) break;
        content.append(buffer.data(), size);
        if (content.size() > 4 * 1024 * 1024) {
            throw std::runtime_error("本页数据超过桌面读取上限。请缩小查询范围。");
        }
    }
    auto value = nlohmann::json::parse(content, nullptr, false);
    if (code < 200 || code >= 300) {
        if (value.is_object() && value["safe_message"].is_string() && value["code"].is_string()) {
            throw ServiceError(value["safe_message"].get<std::string>(), value["code"].get<std::string>());
        }
        throw std::runtime_error("小说服务请求失败，HTTP " + std::to_string(code) + "。");
    }
    if (!value.is_object()) throw std::runtime_error("小说服务响应的格式无效。");
    return value;
}

} // namespace

std::wstring Profile::authorPath(std::wstring_view suffix) const {
    return L"/api/v1/works/" + work + L"/branches/" + branch + std::wstring(suffix);
}

Backend::Backend(HWND window) : window_(window), thread_([this](std::stop_token stop) { run(stop); }) {}

Backend::~Backend() {
    stop();
}

void Backend::stop() {
    thread_.request_stop();
    wake_.notify_one();
}

bool Backend::enqueue(Request request) {
    std::lock_guard lock(mutex_);
    // Keep the newest queued read of each kind. An explicitly submitted write
    // keeps its own idempotency key and position in the queue.
    if (request.kind != RequestKind::SceneSave && request.kind != RequestKind::PlanSubmit
        && request.kind != RequestKind::DesktopBridge)
        std::erase_if(pending_, [&](const Request& old) { return old.kind == request.kind; });
    if (pending_.size() >= 8) return false;
    if (request.deadline == Clock::time_point{}) request.deadline = Clock::now() + requestBudget;
    pending_.push_back(std::move(request));
    wake_.notify_one();
    return true;
}

std::deque<Reply> Backend::take() {
    std::lock_guard lock(mutex_);
    return std::exchange(completed_, {});
}

void Backend::run(std::stop_token stop) {
    InternetHandle session(WinHttpOpen(L"NovelFactory Desktop/0.1", WINHTTP_ACCESS_TYPE_NO_PROXY,
                                      WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, WINHTTP_FLAG_ASYNC));
    if (session) WinHttpSetTimeouts(session.get(), 3000, 4000, 4000, 9000);
    while (!stop.stop_requested()) {
        Request request;
        {
            std::unique_lock lock(mutex_);
            if (!wake_.wait(lock, stop, [&] { return !pending_.empty(); }) || stop.stop_requested()) return;
            request = std::move(pending_.front());
            pending_.pop_front();
        }
        Reply reply{request.kind, request.generation, {}, {}, {}, {}, {}};
        try {
            if (Clock::now() >= request.deadline)
                throw ServiceError("请求在排队时超过时限，尚未发送。", "REQUEST_NOT_SENT");
            reply.data = post(session.get(), request, stop);
        } catch (const ServiceError& error) {
            reply.error = utf16(error.what());
            reply.errorCode = error.code;
        } catch (const std::exception& error) {
            reply.error = utf16(error.what());
        }
        reply.request = std::move(request.body);
        reply.path = std::move(request.path);
        if (stop.stop_requested()) return;
        {
            std::lock_guard lock(mutex_);
            completed_.push_back(std::move(reply));
        }
        PostMessageW(window_, backendReady, 0, 0);
    }
}

} // namespace nf::desktop
