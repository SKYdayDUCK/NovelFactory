#pragma once

#include <windows.h>

#include <condition_variable>
#include <chrono>
#include <cstdint>
#include <deque>
#include <mutex>
#include <string>
#include <thread>

#include <nlohmann/json.hpp>

namespace nf::desktop {

inline constexpr UINT backendReady = WM_APP + 1;
inline constexpr auto requestBudget = std::chrono::seconds(20);

struct Profile {
    std::wstring server;
    std::wstring work;
    std::wstring branch;
    std::wstring token;

    std::wstring authorPath(std::wstring_view suffix) const;
};

enum class RequestKind {
    Subjects, Timeline, Relations, History, Evidence, Workflow, Scenes, Draft, Library, Activity,
    SceneRead, SceneSave, SceneCompare, Settings, SettingRead, PlanPreview, PlanSubmit, DesktopBridge, Count
};

struct Request {
    RequestKind kind;
    std::uint64_t generation;
    Profile profile;
    std::wstring path;
    nlohmann::json body;
    std::chrono::steady_clock::time_point deadline{};
};

struct Reply {
    RequestKind kind;
    std::uint64_t generation;
    nlohmann::json data;
    std::wstring error;
    nlohmann::json request;
    std::wstring path;
    std::string errorCode;
};

class Backend {
public:
    explicit Backend(HWND window);
    ~Backend();
    bool enqueue(Request request);
    void stop();
    std::deque<Reply> take();

private:
    void run(std::stop_token stop);

    HWND window_;
    std::mutex mutex_;
    std::condition_variable_any wake_;
    std::deque<Request> pending_;
    std::deque<Reply> completed_;
    std::jthread thread_;
};

} // namespace nf::desktop
