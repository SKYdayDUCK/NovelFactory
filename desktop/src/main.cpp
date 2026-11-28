#include "backend.h"
#include "paging.h"
#include "resource_ids.h"
#include "world_view.h"

#include <commctrl.h>
#include <d2d1.h>
#include <dwrite.h>
#include <dwmapi.h>
#include <shellapi.h>
#include <wincodec.h>
#include <windowsx.h>
#include <wrl/client.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <regex>
#include <stdexcept>
#include <unordered_map>
#include <utility>
#include <vector>

using Microsoft::WRL::ComPtr;
using nlohmann::json;

namespace nf::desktop {
namespace {

constexpr auto className = L"NovelFactory.Desktop";
constexpr auto paper = 0x091017;
constexpr auto panel = 0x122631;
constexpr auto lineColor = 0x294652;
constexpr auto ink = 0xe5eeeb;
constexpr auto muted = 0x8daeb6;
constexpr auto mint = 0x82efc9;
constexpr auto amber = 0xf1b975;
constexpr float top = 69;
constexpr float tau = 6.28318530718f;
constexpr UINT animationTimer = 1;
constexpr UINT workflowTimer = 2;
constexpr UINT activityTimer = 3;

enum ControlId {
    serverField = 100, workField, branchField, tokenField, connectButton,
    searchField, searchButton, subjectField, startField, endField, queryButton, detailField,
    reasonField, sceneSaveButton, sceneCompareButton, reviewedField, comparisonField,
    planPreviewButton, planSubmitButton, graphFilterButton,
};

enum class View { Timeline, Relations, History, Scenes, Workflow, Library, Planning };
enum class ShelfView { Universes, Works, Settings, SettingHistory };
constexpr std::array viewTitles{L"时间线", L"关系网", L"创作日志", L"章场草稿", L"制作状态", L"系列书库", L"创作规划"};
constexpr std::array viewMarks{L"时", L"网", L"志", L"稿", L"序", L"库", L"纲"};
constexpr std::array graphPredicates{
    "located_in", "legal_owner", "possessed_by", "member_of", "custody", "contains", "controlled_by", "blocked_by",
};

struct Row {
    std::wstring title;
    std::wstring context;
    json value;
};

struct Hit {
    D2D1_RECT_F bounds;
    std::size_t index;
};

struct SceneEdit {
    json revision;
    std::wstring title, text, reason;
    bool reviewed = false;
    json lastCommand;
};

struct GraphNode {
    std::wstring label, kind;
    D2D1_POINT_2F unit{};
};

struct GraphEdge {
    std::size_t from, to;
    float offset = 0;
};

class ComApartment {
public:
    ComApartment() : result_(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED)) {}
    ~ComApartment() { if (SUCCEEDED(result_)) CoUninitialize(); }
private:
    HRESULT result_;
};

bool inside(D2D1_POINT_2F point, D2D1_RECT_F area) {
    return point.x >= area.left && point.x <= area.right && point.y >= area.top && point.y <= area.bottom;
}

std::wstring readControl(HWND handle) {
    const int count = GetWindowTextLengthW(handle);
    std::wstring value(static_cast<std::size_t>(count) + 1, L'\0');
    GetWindowTextW(handle, value.data(), count + 1);
    value.resize(count);
    return value;
}

std::wstring valueText(const json& value, std::string_view key) {
    const auto it = value.find(key);
    return it == value.end() || !it->is_string() ? std::wstring{} : utf16(it->get_ref<const std::string&>());
}

std::wstring_view entryLabel(std::wstring_view type) {
    if (type == L"FACT") return L"已接受事件";
    if (type == L"STATE_ASSERTION") return L"状态断言";
    if (type == L"OBSERVATION") return L"角色观察";
    if (type == L"INTENT") return L"角色意图";
    return type;
}

std::wstring_view relationLabel(std::wstring_view predicate) {
    if (predicate == L"legal_owner") return L"所有者";
    if (predicate == L"possessed_by") return L"占有者";
    if (predicate == L"located_in") return L"位于";
    if (predicate == L"member_of") return L"隶属于";
    if (predicate == L"custody") return L"保管者";
    if (predicate == L"contains") return L"包含";
    if (predicate == L"controlled_by") return L"受控于";
    if (predicate == L"blocked_by") return L"受阻于";
    return predicate;
}

json storyPoint(StoryPoint time) { return {{"tick", time.tick}, {"phase", time.phase}}; }
StoryPoint storyPoint(const json& time) { return {time.at("tick").get<std::int64_t>(), time.at("phase").get<std::int32_t>()}; }

StoryPoint readPoint(HWND input) {
    const auto value = readControl(input);
    const auto delimiter = value.find(L':');
    const auto major = value.substr(0, delimiter);
    std::size_t consumed = 0;
    const auto tick = std::stoll(major, &consumed);
    if (consumed != major.size() || tick < -9007199254740991LL || tick > 9007199254740991LL) {
        throw std::invalid_argument("invalid story tick");
    }
    if (delimiter == std::wstring::npos) return {tick, 0};
    const auto minor = value.substr(delimiter + 1);
    const auto phase = std::stoll(minor, &consumed);
    if (consumed != minor.size() || phase < 0 || phase > 2147483647) throw std::invalid_argument("invalid story phase");
    return {tick, static_cast<std::int32_t>(phase)};
}

std::wstring crlf(std::wstring text) {
    std::wstring result;
    result.reserve(text.size());
    for (std::size_t i = 0; i < text.size(); ++i) {
        if (text[i] == L'\n' && (i == 0 || text[i - 1] != L'\r')) result += L'\r';
        result += text[i];
    }
    return result;
}

std::string plainText(std::wstring_view text) {
    std::wstring normalized;
    normalized.reserve(text.size());
    for (std::size_t i = 0; i < text.size(); ++i)
        if (text[i] != L'\r' || i + 1 == text.size() || text[i + 1] != L'\n') normalized += text[i];
    return utf8(normalized);
}

std::string commandKey() {
    GUID guid{};
    wchar_t value[39]{};
    if (FAILED(CoCreateGuid(&guid)) || !StringFromGUID2(guid, value, 39)) throw std::runtime_error("无法生成编辑提交编号");
    return utf8(std::wstring_view(value + 1, 36));
}

class Desktop {
public:
    Desktop(std::wstring server, std::wstring work, std::wstring branch, std::wstring inheritedToken)
        : defaults_{std::move(server), std::move(work), std::move(branch), std::move(inheritedToken)} {}

    static LRESULT CALLBACK handle(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
        auto* app = reinterpret_cast<Desktop*>(GetWindowLongPtrW(window, GWLP_USERDATA));
        if (message == WM_NCCREATE) {
            app = static_cast<Desktop*>(reinterpret_cast<CREATESTRUCTW*>(lparam)->lpCreateParams);
            app->window_ = window;
            SetWindowLongPtrW(window, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(app));
        }
        if (!app) return DefWindowProcW(window, message, wparam, lparam);
        return app->handleMessage(message, wparam, lparam);
    }

private:
    bool initialize() {
        HINSTANCE instance = GetModuleHandleW(nullptr);
        if (FAILED(D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, factory_.GetAddressOf()))
            || FAILED(DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED, __uuidof(IDWriteFactory),
                reinterpret_cast<IUnknown**>(write_.GetAddressOf())))) return false;
        if (!format(normal_, 14, DWRITE_FONT_WEIGHT_NORMAL)
            || !format(small_, 12, DWRITE_FONT_WEIGHT_NORMAL)
            || !format(heading_, 29, DWRITE_FONT_WEIGHT_SEMI_BOLD)) return false;
        font_ = createControlFont();
        autoDark_ = CreateSolidBrush(RGB(17, 32, 43));
        BOOL dark = TRUE;
        DwmSetWindowAttribute(window_, 20, &dark, sizeof(dark));
        updateMotionPreference();
        loadBackdrop(instance);
        backend_ = std::make_unique<Backend>(window_);
        auto child = [&](const wchar_t* type, const wchar_t* name, DWORD style, int id) {
            HWND handle = CreateWindowExW(0, type, name,
                WS_CHILD | WS_TABSTOP | style, 0, 0, 1, 1, window_,
                reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), instance, nullptr);
            SendMessageW(handle, WM_SETFONT, reinterpret_cast<WPARAM>(font_), FALSE);
            return handle;
        };
        server_ = child(L"EDIT", defaults_.server.c_str(), ES_AUTOHSCROLL, serverField);
        work_ = child(L"EDIT", defaults_.work.c_str(), ES_AUTOHSCROLL, workField);
        branch_ = child(L"EDIT", defaults_.branch.c_str(), ES_AUTOHSCROLL, branchField);
        token_ = child(L"EDIT", L"", ES_PASSWORD | ES_AUTOHSCROLL, tokenField);
        connect_ = child(L"BUTTON", L"连接作品", BS_OWNERDRAW, connectButton);
        search_ = child(L"EDIT", L"", ES_AUTOHSCROLL, searchField);
        searchGo_ = child(L"BUTTON", L"查找", BS_OWNERDRAW, searchButton);
        subject_ = child(L"COMBOBOX", L"", CBS_DROPDOWNLIST | CBS_OWNERDRAWFIXED | CBS_HASSTRINGS | WS_VSCROLL, subjectField);
        SetWindowSubclass(subject_, drawPickerArrow, 1, 0);
        start_ = child(L"EDIT", L"0", ES_AUTOHSCROLL, startField);
        end_ = child(L"EDIT", L"100", ES_AUTOHSCROLL, endField);
        query_ = child(L"BUTTON", L"查看", BS_OWNERDRAW, queryButton);
        graphFilter_ = child(L"BUTTON", L"关系筛选", BS_OWNERDRAW, graphFilterButton);
        detail_ = child(L"EDIT", L"", ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
                        detailField);
        comparison_ = child(L"EDIT", L"", ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL, comparisonField);
        reason_ = child(L"EDIT", L"", ES_AUTOHSCROLL, reasonField);
        saveScene_ = child(L"BUTTON", L"提交改稿", BS_OWNERDRAW, sceneSaveButton);
        compareScene_ = child(L"BUTTON", L"对照上版", BS_OWNERDRAW, sceneCompareButton);
        reviewed_ = child(L"BUTTON", L"已核对当前世界", BS_AUTOCHECKBOX, reviewedField);
        planPreview_ = child(L"BUTTON", L"检查冲突", BS_OWNERDRAW, planPreviewButton);
        planSubmit_ = child(L"BUTTON", L"提交候选", BS_OWNERDRAW, planSubmitButton);
        SendMessageW(reason_, EM_SETCUEBANNER, 0, reinterpret_cast<LPARAM>(L"写明修改理由"));
        SendMessageW(reason_, EM_SETLIMITTEXT, 10000, 0);
        SendMessageW(search_, EM_SETCUEBANNER, 0, reinterpret_cast<LPARAM>(L"实体名称或 ID"));
        SendMessageW(server_, EM_SETLIMITTEXT, 300, 0);
        SendMessageW(work_, EM_SETLIMITTEXT, 36, 0);
        SendMessageW(branch_, EM_SETLIMITTEXT, 36, 0);
        SendMessageW(token_, EM_SETLIMITTEXT, 256, 0);
        SendMessageW(search_, EM_SETLIMITTEXT, 120, 0);
        SendMessageW(start_, EM_SETLIMITTEXT, 29, 0);
        SendMessageW(end_, EM_SETLIMITTEXT, 29, 0);
        arrange();
        SetFocus(work_);
        if (!defaults_.token.empty()) {
            SetWindowTextW(token_, defaults_.token.c_str());
            std::fill(defaults_.token.begin(), defaults_.token.end(), L'\0');
            defaults_.token.clear();
            PostMessageW(window_, WM_COMMAND, connectButton, 0);
        }
        return true;
    }

    bool format(ComPtr<IDWriteTextFormat>& result, float size, DWRITE_FONT_WEIGHT weight) {
        return SUCCEEDED(write_->CreateTextFormat(L"Microsoft YaHei UI", nullptr, weight,
            DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_STRETCH_NORMAL, size, L"zh-CN", result.GetAddressOf()));
    }

    HFONT createControlFont() const {
        return CreateFontW(-MulDiv(14, GetDpiForWindow(window_), 96), 0, 0, 0, FW_NORMAL,
            FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
            CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_SWISS, L"Segoe UI");
    }

    void updateControlFont() {
        auto replacement = createControlFont();
        if (!replacement) return;
        for (auto handle : {server_, work_, branch_, token_, connect_, search_, searchGo_, subject_, start_, end_,
                            query_, graphFilter_, detail_, comparison_, reason_, saveScene_, compareScene_, reviewed_, planPreview_, planSubmit_})
            SendMessageW(handle, WM_SETFONT, reinterpret_cast<WPARAM>(replacement), TRUE);
        DeleteObject(font_);
        font_ = replacement;
    }

    static LRESULT CALLBACK drawPickerArrow(HWND picker, UINT message, WPARAM wparam, LPARAM lparam, UINT_PTR, DWORD_PTR) {
        const LRESULT result = DefSubclassProc(picker, message, wparam, lparam);
        if (message != WM_PAINT && message != WM_PRINTCLIENT) return result;
        HDC dc = message == WM_PAINT ? GetDC(picker) : reinterpret_cast<HDC>(wparam);
        if (!dc) return result;
        RECT arrow{};
        GetClientRect(picker, &arrow);
        arrow.left = arrow.right - MulDiv(22, GetDpiForWindow(picker), 96);
        const auto brush = reinterpret_cast<HBRUSH>(GetStockObject(DC_BRUSH));
        SetDCBrushColor(dc, RGB(23, 55, 61));
        FillRect(dc, &arrow, brush);
        SetBkMode(dc, TRANSPARENT);
        SetTextColor(dc, RGB(166, 222, 199));
        DrawTextW(dc, L"▾", 1, &arrow, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
        if (message == WM_PAINT) ReleaseDC(picker, dc);
        return result;
    }

    void updateMotionPreference() {
        BOOL enabled = FALSE;
        animationAllowed_ = SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, &enabled, 0) && enabled;
        if (!animationAllowed_) {
            compact_ = compactTarget_;
            detailLift_ = 0;
            KillTimer(window_, animationTimer);
        }
    }

    void loadBackdrop(HINSTANCE instance) {
        auto resource = FindResourceW(instance, MAKEINTRESOURCEW(IDR_WORLD_ATMOSPHERE), RT_RCDATA);
        if (!resource) return;
        auto data = LoadResource(instance, resource);
        auto* bytes = static_cast<BYTE*>(LockResource(data));
        auto count = SizeofResource(instance, resource);
        if (!bytes || !count) return;
        ComPtr<IWICImagingFactory> imaging;
        ComPtr<IWICStream> stream;
        ComPtr<IWICBitmapDecoder> decoder;
        ComPtr<IWICBitmapFrameDecode> image;
        ComPtr<IWICFormatConverter> pixels;
        if (SUCCEEDED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER,
                IID_PPV_ARGS(imaging.GetAddressOf())))
            && SUCCEEDED(imaging->CreateStream(stream.GetAddressOf()))
            && SUCCEEDED(stream->InitializeFromMemory(bytes, count))
            && SUCCEEDED(imaging->CreateDecoderFromStream(stream.Get(), nullptr, WICDecodeMetadataCacheOnLoad, decoder.GetAddressOf()))
            && SUCCEEDED(decoder->GetFrame(0, image.GetAddressOf()))
            && SUCCEEDED(imaging->CreateFormatConverter(pixels.GetAddressOf()))
            && SUCCEEDED(pixels->Initialize(image.Get(), GUID_WICPixelFormat32bppPBGRA, WICBitmapDitherTypeNone,
                nullptr, 0, WICBitmapPaletteTypeCustom))) backdrop_ = std::move(pixels);
    }

    void setBounds(HWND child, float x, float y, float width, float height, bool visible) const {
        if (!visible) {
            ShowWindow(child, SW_HIDE);
            return;
        }
        const float scale = dpi_ / 96.f;
        MoveWindow(child, static_cast<int>(x * scale), static_cast<int>(y * scale),
            static_cast<int>(std::max(width, 1.f) * scale), static_cast<int>(height * scale), TRUE);
        ShowWindow(child, SW_SHOWNA);
    }

    float railWidth() const { return expanded_ ? sidebarWidth_ : 54.f; }

    bool wrappedTools() const { return width_ < railWidth() + 727; }

    D2D1_RECT_F canvas() const {
        const float left = railWidth() + 24;
        if (view_ == View::Timeline) {
            const float bottom = std::lerp(height_ - (wrappedTools() ? 140 : 104), std::max(210.f, .34f * height_), compact_);
            return D2D1::RectF(left, 64, width_ - 24, bottom);
        }
        const float fullTop = top + (view_ == View::Relations && wrappedTools() ? 86 : 50);
        return D2D1::RectF(left, fullTop, width_ - 24, height_ - 60);
    }

    float toolbarTop() const { return view_ == View::Timeline ? canvas().bottom + 29 : top; }

    void arrange() {
        if (!server_) return;
        RECT client{};
        GetClientRect(window_, &client);
        dpi_ = static_cast<float>(GetDpiForWindow(window_));
        width_ = client.right * 96.f / dpi_;
        height_ = client.bottom * 96.f / dpi_;
        const float formWidth = std::min(430.f, width_ - 90.f);
        const float formX = (width_ - formWidth) / 2.f;
        float y = std::max(146.f, height_ / 2.f - 116.f);
        for (HWND field : {server_, work_, branch_, token_, connect_}) {
            setBounds(field, formX, y, formWidth, 27, !connected_);
            y += 57;
        }
        const bool tools = connected_ && (view_ == View::Timeline || view_ == View::Relations);
        const float x = railWidth() + 24;
        const float toolsY = toolbarTop();
        const float yInput = toolsY + (wrappedTools() ? 35 : 0);
        const float timeX = x + (wrappedTools() ? 0 : 418);
        const bool actorId = beliefView_ && !worldAccess_;
        setBounds(search_, x, toolsY, 145, 28, tools);
        setBounds(searchGo_, x + 151, toolsY, 75, 28, tools && worldAccess_);
        setBounds(subject_, x + 235, toolsY, 175, 186, tools && worldAccess_);
        setBounds(start_, timeX, yInput, 76, 28, tools);
        setBounds(end_, timeX + 84, yInput, 76, 28, tools && view_ == View::Timeline);
        setBounds(query_, timeX + (view_ == View::Timeline ? 168 : 84), yInput, 66, 28, tools);
        setBounds(graphFilter_, timeX + 158, yInput, 96, 28, view_ == View::Relations && graphAccess_);
        EnableWindow(query_, view_ == View::Relations ? graphAccess_ && !subjects_.empty()
            : actorId || (worldAccess_ && !subjects_.empty()));
        const bool detailVisible = connected_ && detailOpen_;
        const bool sceneVisible = detailVisible && !openedScene_.empty();
        const bool planVisible = detailVisible && editingPlan_;
        const bool edit = sceneVisible && openScenes_.at(openedScene_).revision.value("can_submit", false);
        const bool locked = sceneSaving_ && openedScene_ == sceneSaveId_;
        const bool requiresReview = edit && openScenes_.at(openedScene_).revision.value("world_changed", false);
        const float detailX = detailBox_.left + 14;
        const float detailY = detailBox_.top + detailLift_ + (comparisonOpen_ ? 64 : 42);
        const float contentWidth = detailBox_.right - detailBox_.left - 28;
        const float contentHeight = std::max(30.f, detailBox_.bottom + detailLift_ - detailY - (edit ? 94 : sceneVisible || planVisible ? 49 : 14));
        setBounds(detail_, detailX, detailY, comparisonOpen_ ? (contentWidth - 10) / 2 : contentWidth,
            contentHeight, detailVisible);
        setBounds(comparison_, detailX + (contentWidth + 10) / 2, detailY, (contentWidth - 10) / 2,
            contentHeight, detailVisible && comparisonOpen_);
        const float base = detailBox_.bottom + detailLift_;
        setBounds(reason_, detailX, base - 83, contentWidth, 26, edit);
        setBounds(reviewed_, detailX, base - 52, 142, 24, requiresReview);
        setBounds(saveScene_, detailBox_.right - 110, base - 43, 96, 28, edit);
        setBounds(compareScene_, detailBox_.right - (edit ? 212 : 110), base - 43, 96, 28, sceneVisible);
        setBounds(planPreview_, detailX, base - 43, 98, 28, planVisible);
        setBounds(planSubmit_, detailBox_.right - 112, base - 43, 98, 28, planVisible && planWritable_);
        EnableWindow(saveScene_, !sceneSaving_ && (!requiresReview || openScenes_.at(openedScene_).reviewed));
        SendMessageW(detail_, EM_SETREADONLY, (!edit && !planVisible) || locked || (planVisible && pendingPlan_), 0);
        EnableWindow(planPreview_, planAllowed_ && !pendingPlan_);
        EnableWindow(planSubmit_, planAllowed_ && planWritable_ && !pendingPlan_);
        EnableWindow(reason_, !locked);
        EnableWindow(reviewed_, !locked);
        if (sceneVisible) {
            const auto& draft = openScenes_.at(openedScene_).revision.at("draft");
            EnableWindow(compareScene_, !draft.at("prior_ref").is_null());
        }
    }

    void invalidate() { InvalidateRect(window_, nullptr, FALSE); }

    void beginConnection() {
        const std::wregex uuid(L"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}");
        profile_ = {readControl(server_), readControl(work_), readControl(branch_), readControl(token_)};
        if (!std::regex_match(profile_.work, uuid) || !std::regex_match(profile_.branch, uuid)
            || profile_.token.size() < 16 || profile_.token.find_first_of(L"\r\n") != std::wstring::npos) {
            status_ = L"请填写作品、分支的 UUID 和访问凭据。";
            invalidate();
            return;
        }
        SetWindowTextW(token_, L"");
        connecting_ = true;
        EnableWindow(connect_, FALSE);
        enqueue(RequestKind::Draft, profile_.authorPath(L"/world-draft/read"));
    }

    void enqueue(RequestKind kind, std::wstring path, json body = json::object()) {
        const std::size_t slot = static_cast<std::size_t>(kind);
        const std::uint64_t generation = ++generations_[slot];
        requestedViews_[slot] = view_;
        backend_->enqueue({kind, generation, profile_, std::move(path), std::move(body)});
        if (kind != RequestKind::Activity) {
            status_ = L"正在读取…";
            invalidate();
        }
    }

    void findSubjects(bool latest = false) {
        if (!worldAccess_) return;
        json request = {{"search", utf8(readControl(search_))}};
        if (!latest && worldRef_.is_object()) request["world_ref"] = worldRef_;
        enqueue(RequestKind::Subjects, profile_.authorPath(L"/world-draft/subjects"), std::move(request));
    }

    void queryWorld() {
        const LRESULT selected = SendMessageW(subject_, CB_GETCURSEL, 0, 0);
        try {
            requestedFirst_ = readPoint(start_);
            requestedLast_ = view_ == View::Timeline ? readPoint(end_) : requestedFirst_;
            if (view_ == View::Timeline && beliefView_ && !worldAccess_) {
                QuerySelected(utf8(readControl(search_)));
            } else if (selected >= 0 && static_cast<std::size_t>(selected) < subjects_.size()) {
                if (view_ == View::Timeline && beliefView_ && subjects_[selected].kind != L"CHARACTER") {
                    status_ = L"角色认知需要选择人物。";
                    invalidate();
                    return;
                }
                QuerySelected(subjects_[selected].id);
            }
        } catch (const std::exception&) {
            status_ = L"填写故事刻度或“刻度:阶段”。区间终点须晚于起点。";
            invalidate();
        }
    }

    void QuerySelected(const std::string& id) {
        json request = {{"world_ref", worldRef_}, {"knowledge_cut", {{"plane", "WORLD"}}}, {"page_size", 50}};
        if (view_ == View::Timeline) {
            if (std::pair{requestedLast_.tick, requestedLast_.phase} <= std::pair{requestedFirst_.tick, requestedFirst_.phase})
                throw std::invalid_argument("empty story interval");
            request["subject_time"] = {{"kind", "INTERVAL"}, {"interval", {
                {"start", storyPoint(requestedFirst_)}, {"end", storyPoint(requestedLast_)}, {"bounds", "[)"}}}};
            request["query"] = {{"kind", "TIMELINE"}, {"subject_ids", {id}},
                {"entry_kinds", {"FACT", "STATE_ASSERTION"}}, {"time_axis", "RELEVANT"}, {"include_inactive", false}};
            if (beliefView_) {
                request["knowledge_cut"] = {{"plane", "BELIEF"}, {"actor_id", id}, {"known_at", storyPoint(requestedLast_)}};
                request["query"]["entry_kinds"] = {"INTENT", "OBSERVATION"};
            }
            enqueue(RequestKind::Timeline, profile_.authorPath(L"/world-draft/query"), std::move(request));
            return;
        }
        if (!graphAccess_) return;
        request["subject_time"] = {{"kind", "POINT"}, {"at", storyPoint(requestedFirst_)}};
        auto predicates = json::array();
        for (std::size_t i = 0; i < graphPredicates.size(); ++i)
            if (selectedPredicates_[i]) predicates.push_back(graphPredicates[i]);
        request["query"] = {{"kind", "NEIGHBORHOOD"}, {"seed_ids", {id}},
            {"predicates", std::move(predicates)}, {"max_hops", 2}, {"max_edges", 50}};
        enqueue(RequestKind::Relations, profile_.authorPath(L"/world-draft/query"), std::move(request));
    }

    void selectGraphPredicates() {
        auto menu = CreatePopupMenu();
        if (!menu) return;
        constexpr UINT itemBase = 400;
        for (std::size_t i = 0; i < graphPredicates.size(); ++i) {
            const auto predicate = utf16(graphPredicates[i]);
            const auto text = relationLabel(predicate);
            AppendMenuW(menu, MF_STRING | (selectedPredicates_[i] ? MF_CHECKED : MF_UNCHECKED),
                itemBase + i, std::wstring(text).c_str());
        }
        RECT anchor{};
        GetWindowRect(graphFilter_, &anchor);
        const auto chosen = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY, anchor.left, anchor.bottom, 0, window_, nullptr);
        DestroyMenu(menu);
        if (chosen < itemBase || chosen >= itemBase + graphPredicates.size()) return;
        auto& state = selectedPredicates_[chosen - itemBase];
        if (state && std::count(selectedPredicates_.begin(), selectedPredicates_.end(), true) == 1) {
            status_ = L"请至少保留一种关系。";
            invalidate();
            return;
        }
        state = !state;
        queryWorld();
    }

    void switchView(View next) {
        stashScene();
        stashPlan();
        view_ = next;
        hits_.clear();
        pages_.reset();
        ++generations_[static_cast<std::size_t>(RequestKind::Evidence)];
        compact_ = 0;
        compactTarget_ = 0;
        scale_ = 1;
        pan_ = {};
        detailOpen_ = false;
        openedScene_.clear();
        comparisonOpen_ = false;
        editingPlan_ = false;
        KillTimer(window_, workflowTimer);
        if (next == View::Relations && !graphAccess_) {
            status_ = L"当前编辑授权没有关系网查询权限。";
        } else if (next == View::Timeline || next == View::Relations) {
            if (!worldAccess_) status_ = beliefAccess_ ? L"填写角色 ID 后查询认知。"
                : L"当前编辑授权没有世界查询权限。";
            else if (subjects_.empty()) findSubjects();
            else queryWorld();
        } else {
            if (next == View::History) enqueue(RequestKind::History, profile_.authorPath(L"/world-draft/history"));
            if (next == View::Scenes) enqueue(RequestKind::Scenes, profile_.authorPath(L"/scene-draft/list"));
            if (next == View::Workflow) {
                enqueue(RequestKind::Workflow, profile_.authorPath(L"/world-draft/workflow"));
                SetTimer(window_, workflowTimer, 10000, nullptr);
            }
            if (next == View::Library) openLibrary();
            if (next == View::Planning) openPlanEditor();
        }
        arrange();
        invalidate();
    }

    void fillSubjects(const json& data) {
        auto subjects = parseSubjects(data.at("subjects"));
        const LRESULT old = SendMessageW(subject_, CB_GETCURSEL, 0, 0);
        const auto chosen = old >= 0 && static_cast<std::size_t>(old) < subjects_.size() ? subjects_[old].id : "";
        subjects_ = std::move(subjects);
        worldRef_ = data.at("world_ref");
        SendMessageW(subject_, CB_RESETCONTENT, 0, 0);
        int pick = 0;
        for (std::size_t i = 0; i < subjects_.size(); ++i) {
            SendMessageW(subject_, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(subjects_[i].name.c_str()));
            if (subjects_[i].id == chosen) pick = static_cast<int>(i);
        }
        if (!subjects_.empty()) SendMessageW(subject_, CB_SETCURSEL, pick, 0);
        status_ = subjects_.empty() ? L"这一版本没有匹配的实体。" : L"实体已更新。";
        if (!subjects_.empty() && (view_ == View::Timeline || view_ == View::Relations)) queryWorld();
    }

    void fillRows(const Reply& reply) {
        std::vector<Row>& rows = reply.kind == RequestKind::History ? history_
            : reply.kind == RequestKind::Scenes ? scenes_ : tasks_;
        const auto key = reply.kind == RequestKind::History ? "entries"
            : reply.kind == RequestKind::Scenes ? "scenes" : "recent_tasks";
        rows.clear();
        hits_.clear();
        for (const auto& row : reply.data.at(key)) {
            std::wstring title;
            std::wstring context;
            if (reply.kind == RequestKind::History) {
                title = valueText(row, "label");
                context = valueText(row, "created_at");
            } else if (reply.kind == RequestKind::Workflow) {
                title = valueText(row, "task_kind") + L"  ·  " + valueText(row, "state");
                context = valueText(row, "blocker_reason");
            } else {
                title = valueText(row, "title");
                if (reply.kind == RequestKind::Scenes) {
                    context = L"卷 " + std::to_wstring(row.value("volume", 0))
                        + L"  /  章 " + std::to_wstring(row.value("chapter", 0));
                }
            }
            rows.push_back({std::move(title), std::move(context), row});
        }
        rowOffset_ = 0;
        status_ = rows.empty() ? L"当前范围没有记录。" : L"已读取本页记录。";
    }

    void openLibrary() {
        shelfView_ = ShelfView::Universes;
        libraryUniverse_.clear();
        librarySetting_.clear();
        libraryMember_.clear();
        library_.clear();
        hits_.clear();
        pages_.reset();
        enqueue(RequestKind::Library, L"/api/v1/library/list");
    }

    void openUniverse(const std::string& id) {
        shelfView_ = ShelfView::Works;
        libraryUniverse_ = id;
        librarySetting_.clear();
        libraryMember_.clear();
        library_.clear();
        hits_.clear();
        pages_.reset();
        enqueue(RequestKind::Library, L"/api/v1/library/list", {{"universe_id", id}});
    }

    void openSettings(std::string id = {}) {
        if (libraryUniverse_.empty()) return;
        librarySetting_ = std::move(id);
        shelfView_ = librarySetting_.empty() ? ShelfView::Settings : ShelfView::SettingHistory;
        library_.clear();
        hits_.clear();
        pages_.reset();
        json query = {{"universe_id", libraryUniverse_}};
        if (!librarySetting_.empty()) query["setting_id"] = librarySetting_;
        if (!libraryMember_.empty()) query["target_membership_id"] = libraryMember_;
        enqueue(RequestKind::Settings, L"/api/v1/library/settings", std::move(query));
    }

    void libraryRows(const Reply& reply) {
        const auto key = reply.kind == RequestKind::Settings ? "settings"
            : reply.request.contains("universe_id") ? "memberships" : "universes";
        std::vector<Row> rows;
        std::unordered_map<std::string, std::wstring> series;
        if (reply.data.contains("series")) {
            for (const auto& item : reply.data.at("series"))
                series.emplace(item.at("series_id").get<std::string>(), valueText(item, "title"));
        }
        for (const auto& row : reply.data.at(key)) {
            std::wstring detail;
            if (reply.kind == RequestKind::Settings) {
                detail = valueText(row, "category") + L"  ·  第 " + std::to_wstring(row.at("version_number").get<int>()) + L" 版";
                if (row.at("pin").is_object() && row.at("pin").at("setting_version_id") == row.at("setting_version_id"))
                    detail += L"  ·  本作品已选用";
            } else if (reply.request.contains("universe_id")) {
                const auto id = row.at("series_id").get<std::string>();
                if (series.contains(id)) detail = series.at(id);
                for (const auto& label : row.at("categories")) detail += L"  ·  " + utf16(label.get<std::string>());
            }
            rows.push_back({valueText(row, "title"), std::move(detail), row});
        }
        library_ = std::move(rows);
        rowOffset_ = 0;
        status_ = library_.empty() ? L"当前范围没有收录记录。" : L"书库已更新。";
        if (!libraryUniverse_.empty()) status_ += L"  ·  S 查设定  ·  Backspace 返回目录";
    }

    void openLibraryRow(const Row& row) {
        if (shelfView_ == ShelfView::Universes) {
            openUniverse(row.value.at("universe_id").get<std::string>());
        } else if (shelfView_ == ShelfView::Works) {
            libraryMember_ = row.value.at("membership_id").get<std::string>();
            showDetail(row.title, row.context + L"\n\n固定世界版本\n" + utf16(row.value.at("world_ref").dump(2, ' ', false))
                + L"\n\n关闭详情后按 S 查阅该作品的设定版本。");
        } else if (shelfView_ == ShelfView::Settings) {
            openSettings(row.value.at("setting_id").get<std::string>());
        } else {
            enqueue(RequestKind::SettingRead, L"/api/v1/library/setting_read",
                {{"universe_id", libraryUniverse_}, {"setting_id", librarySetting_},
                 {"setting_version_id", row.value.at("setting_version_id")}});
        }
    }

    void receive() {
        for (auto& reply : backend_->take()) {
            const auto slot = static_cast<std::size_t>(reply.kind);
            if (reply.generation != generations_[slot]) continue;
            if (reply.kind == RequestKind::Activity) {
                if (reply.error.empty()) activity_ = reply.data.value("entries", json::array());
                activityAvailable_ = reply.error.empty();
                continue;
            }
            if (reply.kind == RequestKind::SceneSave) {
                sceneSaving_ = false;
                finishSceneSave(reply);
                continue;
            }
            if (reply.kind == RequestKind::PlanPreview || reply.kind == RequestKind::PlanSubmit) pendingPlan_ = false;
            if (reply.kind != RequestKind::Draft && requestedViews_[slot] != view_) continue;
            if (view_ == View::Library &&
                ((reply.kind == RequestKind::Settings && shelfView_ != ShelfView::Settings && shelfView_ != ShelfView::SettingHistory)
                 || (reply.kind == RequestKind::Library && shelfView_ != ShelfView::Universes && shelfView_ != ShelfView::Works))) continue;
            if (connecting_ && reply.kind == RequestKind::Draft) {
                connecting_ = false;
                EnableWindow(connect_, TRUE);
            }
            if (!reply.error.empty()) {
                status_ = reply.error;
                continue;
            }
            try {
                if (reply.kind == RequestKind::Draft && !connected_) {
                    worldRef_ = reply.data.at("world_ref");
                    const auto& access = reply.data.at("world_access");
                    worldAccess_ = access.value("world", false);
                    graphAccess_ = access.value("graph", false);
                    beliefAccess_ = access.value("belief", false);
                    planAllowed_ = access.value("plan_check", false);
                    planWritable_ = reply.data.value("can_submit", false);
                    beliefView_ = beliefAccess_ && !worldAccess_;
                    connected_ = true;
                    SetWindowTextW(window_, L"NovelFactory · 小说工坊");
                    if (worldAccess_) findSubjects();
                    else status_ = beliefAccess_ ? L"填写角色 ID 后查询认知。" : L"已连接编辑工作台。";
                    if (beliefView_) SendMessageW(search_, EM_SETCUEBANNER, 0, reinterpret_cast<LPARAM>(L"角色 ID"));
                    enqueue(RequestKind::Activity, profile_.authorPath(L"/world-draft/activity"));
                    SetTimer(window_, activityTimer, 6000, nullptr);
                } else if (reply.kind == RequestKind::Subjects) {
                    fillSubjects(reply.data);
                } else if (reply.kind == RequestKind::Timeline) {
                    const auto& payload = reply.data.at("payload");
                    auto entries = parseTimeline(payload);
                    const auto& interval = reply.request.at("subject_time").at("interval");
                    first_ = storyPoint(interval.at("start"));
                    last_ = storyPoint(interval.at("end"));
                    entries_ = std::move(entries);
                    compactOffset_ = 0;
                    hits_.clear();
                    worldStatus(reply.data, entries_.empty());
                } else if (reply.kind == RequestKind::Relations) {
                    const auto& payload = reply.data.at("payload");
                    relations_ = parseRelations(payload);
                    hits_.clear();
                    graphTruncated_ = payload.value("truncated", false);
                    layoutGraph(parseSubjects(reply.data.at("subjects")));
                    worldStatus(reply.data, relations_.empty());
                } else if (reply.kind == RequestKind::Evidence) {
                    const auto& content = reply.data.at("content");
                    showDetail(L"历史正文或来源", content.is_object() && content.contains("text")
                        ? valueText(content, "text") : utf16(content.dump(2, ' ', false)));
                } else if (reply.kind == RequestKind::SceneRead) {
                    showScene(reply);
                } else if (reply.kind == RequestKind::SceneCompare) {
                    showSceneComparison(reply.data);
                } else if (reply.kind == RequestKind::Library || reply.kind == RequestKind::Settings) {
                    libraryRows(reply);
                } else if (reply.kind == RequestKind::SettingRead) {
                    if (shelfView_ == ShelfView::SettingHistory && librarySetting_ == reply.request.value("setting_id", "")) {
                        showDetail(valueText(reply.data, "title"), valueText(reply.data, "content")
                            + L"\n\n设定来源修订\n" + utf16(reply.data.at("source_world_ref").dump(2))
                            + L"\n\n独立审阅\n" + utf16(reply.data.at("review_ref").dump(2)));
                        status_ = L"已读取设定原文与固定来源。";
                    }
                } else if (reply.kind == RequestKind::PlanPreview || reply.kind == RequestKind::PlanSubmit) {
                    showPlanReport(reply);
                } else {
                    fillRows(reply);
                }
                if (reply.kind == RequestKind::Timeline || reply.kind == RequestKind::Relations)
                    pages_.accept(reply, reply.data.at("payload"));
                else if (reply.kind == RequestKind::History || reply.kind == RequestKind::Scenes
                    || reply.kind == RequestKind::Library || reply.kind == RequestKind::Settings)
                    pages_.accept(reply, reply.data);
                if (pages_.kind() == reply.kind && (pages_.canNext() || pages_.canPrevious())) {
                    status_ += L"  ·  第 " + std::to_wstring(pages_.number()) + L" 页";
                    if (pages_.canPrevious()) status_ += L"  PgUp 上页";
                    if (pages_.canNext()) status_ += L"  PgDn 下页";
                }
            } catch (const std::exception&) {
                status_ = L"收到无法显示的数据。请确认桌面应用与服务使用同一版本。";
            }
        }
        arrange();
        invalidate();
    }

    void stashScene() {
        if (openedScene_.empty() || !detailOpen_) return;
        auto& state = openScenes_.at(openedScene_);
        state.text = readControl(detail_);
        state.reason = readControl(reason_);
        state.reviewed = SendMessageW(reviewed_, BM_GETCHECK, 0, 0) == BST_CHECKED;
    }

    void showScene(const Reply& reply) {
        const auto id = reply.request.at("scene_id").get<std::string>();
        const auto& draft = reply.data.at("draft");
        const auto& fields = draft.at("fields");
        const auto title = valueText(fields.at("placement"), "title");
        stashScene();
        auto [entry, inserted] = openScenes_.try_emplace(
            id, SceneEdit{reply.data, title, crlf(valueText(fields, "scene_text")), {}, false, {}});
        auto& saved = entry->second;
        if (!inserted && saved.reason.empty() && !saved.lastCommand.is_object()
            && saved.text == crlf(valueText(saved.revision.at("draft").at("fields"), "scene_text"))) {
            saved = SceneEdit{reply.data, title, crlf(valueText(fields, "scene_text")), {}, false, {}};
        }
        openedScene_.clear();
        showDetail(L"场景 · " + entry->second.title, entry->second.text);
        openedScene_ = id;
        const SceneEdit& state = entry->second;
        SendMessageW(detail_, EM_SETREADONLY, !state.revision.value("can_submit", false), 0);
        SendMessageW(detail_, EM_SETLIMITTEXT, 32000, 0);
        SetWindowTextW(reason_, state.reason.c_str());
        SendMessageW(reviewed_, BM_SETCHECK, state.reviewed ? BST_CHECKED : BST_UNCHECKED, 0);
        status_ = state.revision.value("world_changed", false) ? L"世界版本已推进，请核对后编辑。"
            : inserted || state.revision.at("revision_ref") == reply.data.at("revision_ref") ? L"场景草稿已打开。"
            : L"已恢复本机尚未提交的输入。提交仍核对保存时的版本。";
        ArrangeAndPaint();
    }

    void ArrangeAndPaint() { arrange(); invalidate(); }

    void stashPlan() {
        if (editingPlan_ && detailOpen_) planText_ = readControl(detail_);
    }

    void openPlanEditor() {
        showDetail(L"卷纲候选 · PlanRevision", planText_);
        editingPlan_ = true;
        SendMessageW(detail_, EM_SETLIMITTEXT, 262144, 0);
        status_ = planAllowed_ ? L"粘贴本分支的 PlanRevision JSON，检查硬前提与受影响场次。"
            : L"规划检查需要本分支的正式世界与规划权限。";
        ArrangeAndPaint();
    }

    void sendPlan(bool submit) {
        if (!editingPlan_ || pendingPlan_ || !planAllowed_ || (submit && !planWritable_)) return;
        stashPlan();
        const auto plan = json::parse(plainText(planText_), nullptr, false);
        if (!plan.is_object()) {
            status_ = L"请填写有效的 PlanRevision JSON。";
            invalidate();
            return;
        }
        json input = {{"plan", plan}};
        if (submit) {
            if (lastPlan_ != plan) {
                lastPlanKey_ = commandKey();
                lastPlan_ = plan;
            }
            input["idempotency_key"] = lastPlanKey_;
        }
        pendingPlan_ = true;
        enqueue(submit ? RequestKind::PlanSubmit : RequestKind::PlanPreview,
            profile_.authorPath(submit ? L"/world-draft/plan_submit" : L"/world-draft/plan_preview"), std::move(input));
        arrange();
    }

    void showPlanReport(const Reply& reply) {
        const json& result = reply.kind == RequestKind::PlanSubmit ? reply.data.at("review") : reply.data;
        const auto& impact = result.at("impact");
        const auto summary = L"受阻 " + std::to_wstring(impact.at("blocked").size())
            + L" 项，待核对 " + std::to_wstring(impact.at("review").size()) + L" 项。\n\n";
        showDetail(L"规划预检结果 · E 返回候选编辑", summary + utf16(reply.data.dump(2, ' ', false)));
        status_ = reply.kind == RequestKind::PlanPreview ? L"已按候选绑定的世界修订核验。"
            : reply.data.value("status", "") == "SAVED_CANDIDATE" ? L"候选已留档，等待编辑选用。"
            : L"当前候选声称可行，但存在未满足前提。";
    }

    void submitScene() {
        if (sceneSaving_ || openedScene_.empty()) return;
        stashScene();
        auto& state = openScenes_.at(openedScene_);
        const bool changedWorld = state.revision.value("world_changed", false);
        if (!state.revision.value("can_submit", false) || (changedWorld && !state.reviewed)) return;
        if (state.reason.find_first_not_of(L" \t\r\n") == std::wstring::npos) {
            status_ = L"请填写修改理由。";
            SetFocus(reason_);
            invalidate();
            return;
        }
        json command = {{"scene_id", openedScene_}, {"world_ref", state.revision.at("world_ref")},
            {"expected_ref", state.revision.at("revision_ref")}, {"changes", {{"scene_text", plainText(state.text)}}},
            {"reason", plainText(state.reason)}};
        if (changedWorld) command["reviewed_draft_world_ref"] = state.revision.at("draft").at("world_ref");
        if (state.lastCommand.is_object() && state.lastCommand.contains("idempotency_key")) {
            command["idempotency_key"] = state.lastCommand["idempotency_key"];
            if (command != state.lastCommand) command["idempotency_key"] = commandKey();
        } else command["idempotency_key"] = commandKey();
        state.lastCommand = command;
        sceneSaving_ = true;
        sceneSaveId_ = openedScene_;
        enqueue(RequestKind::SceneSave, profile_.authorPath(L"/scene-draft/submit"), std::move(command));
        arrange();
    }

    void finishSceneSave(const Reply& reply) {
        if (!reply.error.empty()) {
            status_ = reply.error + L"。本机草稿已保留。";
            ArrangeAndPaint();
            return;
        }
        const auto id = reply.request.at("scene_id").get<std::string>();
        const bool reopen = id == openedScene_ && detailOpen_;
        if (id == openedScene_) {
            openedScene_.clear();
            detailOpen_ = false;
        }
        openScenes_.erase(id);
        if (view_ == View::Scenes) {
            enqueue(RequestKind::Scenes, profile_.authorPath(L"/scene-draft/list"));
            if (reopen) enqueue(RequestKind::SceneRead, profile_.authorPath(L"/scene-draft/read"), {{"scene_id", id}});
        }
        status_ = L"改稿已提交。";
        ArrangeAndPaint();
    }

    void compareScene() {
        if (openedScene_.empty()) return;
        stashScene();
        const auto& state = openScenes_.at(openedScene_).revision;
        const auto& prior = state.at("draft").at("prior_ref");
        if (prior.is_null()) return;
        enqueue(RequestKind::SceneCompare, profile_.authorPath(L"/scene-draft/compare"),
            {{"scene_id", openedScene_}, {"left_ref", prior}, {"right_ref", state.at("revision_ref")}});
    }

    void showSceneComparison(const json& data) {
        const auto& left = data.at("left").at("draft").at("fields");
        const auto& right = data.at("right").at("draft").at("fields");
        showDetail(L"场景版本对照", valueText(left, "scene_text"));
        SetWindowTextW(comparison_, crlf(valueText(right, "scene_text")).c_str());
        comparisonOpen_ = true;
        status_ = L"已读取两份固定版本。";
        ArrangeAndPaint();
    }

    void worldStatus(const json& result, bool empty) {
        const auto& payload = result.at("payload");
        const auto cut = valueText(result.at("world_ref"), "world_revision_id").substr(0, 8);
        status_ = empty ? L"本页未返回记录" : L"查询结果已更新";
        status_ += payload.value("coverage", "") == "COMPLETE" ? L"  ·  覆盖完整" : L"  ·  覆盖未完整或未声明";
        status_ += L"  ·  版本 " + cut;
        if (payload.value("truncated", false)) status_ += L"  ·  结果已截断";
    }

    void layoutGraph(const std::vector<Subject>& subjects) {
        graphNodes_.clear();
        graphEdges_.clear();
        std::unordered_map<std::string, std::size_t> existing;
        auto locate = [&](const std::string& id) {
            if (const auto found = existing.find(id); found != existing.end()) return found->second;
            const auto subject = std::find_if(subjects.begin(), subjects.end(), [&](const Subject& value) { return value.id == id; });
            const auto index = graphNodes_.size();
            graphNodes_.push_back(subject != subjects.end() ? GraphNode{subject->name, subject->kind}
                : GraphNode{utf16(id.substr(0, 8)), {}});
            existing.emplace(id, index);
            return index;
        };
        std::map<std::pair<std::size_t, std::size_t>, std::vector<std::size_t>> parallel;
        for (const auto& relation : relations_) {
            const auto from = locate(relation.source);
            const auto to = locate(relation.target);
            parallel[std::minmax(from, to)].push_back(graphEdges_.size());
            graphEdges_.push_back({from, to});
        }
        for (const auto& [key, edges] : parallel) {
            for (std::size_t k = 0; k < edges.size(); ++k) {
                auto& edge = graphEdges_[edges[k]];
                const auto lane = static_cast<float>(k) - (static_cast<float>(edges.size()) - 1) * .5f;
                edge.offset = lane * (edge.from == key.first ? 48.f : -48.f);
            }
        }
        for (std::size_t i = 1; i < graphNodes_.size(); ++i) {
            const float angle = tau * static_cast<float>(i - 1) / static_cast<float>(graphNodes_.size() - 1);
            graphNodes_[i].unit = D2D1::Point2F(std::cos(angle), std::sin(angle));
        }
    }

    bool ensureSurface() {
        if (surface_) return true;
        RECT rect{};
        GetClientRect(window_, &rect);
        if (FAILED(factory_->CreateHwndRenderTarget(D2D1::RenderTargetProperties(),
            D2D1::HwndRenderTargetProperties(window_, D2D1::SizeU(rect.right, rect.bottom)),
            surface_.GetAddressOf()))) return false;
        surface_->SetDpi(dpi_, dpi_);
        if (FAILED(surface_->CreateSolidColorBrush(D2D1::ColorF(ink), brush_.GetAddressOf()))) {
            surface_.Reset();
            return false;
        }
        if (backdrop_) surface_->CreateBitmapFromWicBitmap(backdrop_.Get(), nullptr, backdropBitmap_.GetAddressOf());
        return true;
    }

    ID2D1SolidColorBrush* color(unsigned value, float opacity = 1) {
        brush_->SetColor(D2D1::ColorF(value, opacity));
        return brush_.Get();
    }

    void box(D2D1_RECT_F rect, unsigned value, float radius = 0, float opacity = 1) {
        if (radius) surface_->FillRoundedRectangle(D2D1::RoundedRect(rect, radius, radius), color(value, opacity));
        else surface_->FillRectangle(rect, color(value, opacity));
    }

    void segment(float x, float y, float a, float b, unsigned value, float width = 1) {
        surface_->DrawLine(D2D1::Point2F(x, y), D2D1::Point2F(a, b), color(value), width);
    }

    void text(std::wstring_view value, D2D1_RECT_F bounds, unsigned tint = ink, IDWriteTextFormat* use = nullptr) {
        if (!value.empty()) surface_->DrawText(value.data(), static_cast<UINT32>(value.size()),
            use ? use : normal_.Get(), bounds, color(tint), D2D1_DRAW_TEXT_OPTIONS_CLIP);
    }

    void grid(D2D1_RECT_F region) {
        box(region, 0x0d1a23, 12, .43f);
        surface_->PushAxisAlignedClip(region, D2D1_ANTIALIAS_MODE_ALIASED);
        for (float x = region.left; x < region.right; x += 36) surface_->DrawLine(
            D2D1::Point2F(x, region.top), D2D1::Point2F(x, region.bottom), color(0x31565c, .26f));
        for (float y = region.top; y < region.bottom; y += 36) surface_->DrawLine(
            D2D1::Point2F(region.left, y), D2D1::Point2F(region.right, y), color(0x31565c, .26f));
    }

    void paintBackdrop() {
        surface_->Clear(D2D1::ColorF(paper));
        if (!backdropBitmap_) return;
        auto size = backdropBitmap_->GetSize();
        const auto cover = std::max(width_ / size.width, height_ / size.height);
        const float x = (width_ - size.width * cover) / 2;
        const float y = (height_ - size.height * cover) / 2;
        surface_->DrawBitmap(backdropBitmap_.Get(), D2D1::RectF(x, y, x + size.width * cover, y + size.height * cover),
            .95f, D2D1_BITMAP_INTERPOLATION_MODE_LINEAR);
    }

    void drawLogin() {
        const float x = std::max(40.f, (width_ - 430.f) / 2.f);
        const float y = std::max(146.f, height_ / 2.f - 116.f);
        box(D2D1::RectF(x - 27, y - 72, width_ - x + 27, std::min(height_ - 45.f, y + 276)), panel, 20);
        text(L"打开作品", D2D1::RectF(x, y - 65, width_ - x, y - 30), mint, heading_.Get());
        const std::array labels{L"小说服务地址", L"作品 ID", L"分支 ID", L"访问凭据"};
        for (std::size_t i = 0; i < labels.size(); ++i) {
            float line = y + i * 57.f;
            text(labels[i], D2D1::RectF(x, line - 21, width_ - x, line), muted, small_.Get());
        }
    }

    void drawRail() {
        const float w = railWidth();
        box(D2D1::RectF(0, 0, w, height_), panel, 0, .92f);
        segment(w, 0, w, height_, lineColor);
        text(expanded_ ? L"小说工坊   ‹" : L"›", D2D1::RectF(17, 18, w - 7, 50), mint);
        for (std::size_t i = 0; i < viewTitles.size(); ++i) {
            const float y = top + i * 47.f;
            if (static_cast<std::size_t>(view_) == i) box(D2D1::RectF(9, y, w - 9, y + 38), 0x1f4145, 8);
            text(expanded_ ? viewTitles[i] : viewMarks[i], D2D1::RectF(17, y + 7, w - 10, y + 37),
                 static_cast<std::size_t>(view_) == i ? mint : muted);
        }
        text(expanded_ ? (altDrag_ ? L"Alt 拖动" : L"直接拖动") : L"拖",
             D2D1::RectF(16, height_ - 48, w - 6, height_ - 17), muted, small_.Get());
    }

    void drawTimeline(D2D1_RECT_F region) {
        const float y = std::lerp(region.top, region.bottom, .52f);
        const float start = region.left + 30;
        const float span = std::max(1.f, region.right - start - 30);
        box(D2D1::RectF(region.left + 14, y - 16, region.right - 14, y + 34), 0x193f45, 10, .45f);
        segment(region.left + 20, y, region.right - 20, y, 0x508b85, 1.3f);
        for (int i = 0; i <= 10; ++i) {
            const auto tick = first_.tick + static_cast<std::int64_t>((last_.tick - first_.tick) * (i / 10.L));
            const auto phase = last_.tick == first_.tick ? first_.phase
                + static_cast<std::int32_t>((last_.phase - first_.phase) * (i / 10.L)) : (i == 10 ? last_.phase : (i ? 0 : first_.phase));
            const float x = start + span * (i / 10.f) * scale_ + pan_.x;
            if (x < region.left + 13 || x > region.right - 13) continue;
            segment(x, y - 8, x, y + 8, mint);
            text(phase ? formatPoint({tick, phase}) : std::to_wstring(tick),
                 D2D1::RectF(x - 14, y + 13, x + 90, y + 33), muted, small_.Get());
        }
        int visible = 0;
        for (std::size_t i = 0; i < entries_.size(); ++i) {
            const auto& entry = entries_[i];
            if (!entry.start) continue;
            float position = positionOnTimeline(*entry.start, first_, last_);
            const float x = start + position * span * scale_ + pan_.x;
            if (x < region.left + 12 || x > region.right - 12) continue;
            const float amplitude = std::min(44.f, (region.bottom - region.top) * .24f);
            const float lane = y + (++visible % 2 ? -amplitude : amplitude);
            const bool cognition = entry.type == L"OBSERVATION" || entry.type == L"INTENT";
            const auto tint = cognition ? amber : mint;
            segment(x, lane, x, y, 0x497475);
            if (entry.end && (entry.end->tick != entry.start->tick || entry.end->phase != entry.start->phase)) {
                float right = start + positionOnTimeline(*entry.end, first_, last_) * span * scale_ + pan_.x;
                segment(x, lane, std::min(right, region.right), lane, tint, 3);
            }
            surface_->FillEllipse(D2D1::Ellipse(D2D1::Point2F(x, lane), 12, 12), color(tint, .17f));
            surface_->FillEllipse(D2D1::Ellipse(D2D1::Point2F(x, lane), 4.7f, 4.7f), color(tint));
            text(entryLabel(entry.type), D2D1::RectF(x + 13, lane - 19, x + 110, lane - 2), ink, small_.Get());
            hits_.push_back({D2D1::RectF(x - 12, lane - 21, x + 102, lane + 15), i});
        }
        if (entries_.empty()) text(L"选择实体和故事区间，查阅已接受的事件。",
            D2D1::RectF(region.left + 26, y - 88, region.right - 20, y - 45), muted);
        if (visible != static_cast<int>(entries_.size())) text(L"按 T 打开本页事件文本",
            D2D1::RectF(region.left + 24, region.bottom - 40, region.right, region.bottom - 12), muted, small_.Get());
        const auto toggle = timelineToggle();
        box(toggle, 0x24444c, 6, .72f);
        text(compactTarget_ ? L"展开  ▴" : L"收起  ▾",
            D2D1::RectF(toggle.left + 11, toggle.top + 1, toggle.right, toggle.bottom), muted, small_.Get());
    }

    void drawRelations(D2D1_RECT_F region) {
        if (relations_.empty()) {
            text(L"选择实体和时间点，查看它在此时的关系。", D2D1::RectF(region.left + 25, region.top + 25, region.right, region.bottom), muted);
            return;
        }
        const float x = (region.left + region.right) / 2 + pan_.x;
        const float y = (region.top + region.bottom) / 2 + pan_.y;
        const float radius = std::min(region.right - region.left, region.bottom - region.top) * .31f * scale_;
        auto place = [&](D2D1_POINT_2F unit) { return D2D1::Point2F(x + unit.x * radius, y + unit.y * radius); };
        for (std::size_t i = 0; i < graphEdges_.size(); ++i) {
            const auto& edge = graphEdges_[i];
            const auto a = place(graphNodes_[edge.from].unit);
            const auto b = place(graphNodes_[edge.to].unit);
            const auto length = std::hypot(b.x - a.x, b.y - a.y);
            const bool selected = hoveredEdge_ && *hoveredEdge_ == i;
            if (length < 1.f) {
                surface_->DrawEllipse(D2D1::Ellipse(D2D1::Point2F(a.x, a.y - 13), 14, 12), color(0x559083), 1.1f);
                hits_.push_back({D2D1::RectF(a.x - 15, a.y - 34, a.x + 15, a.y - 13), i});
                continue;
            }
            const auto center = D2D1::Point2F((a.x + b.x) / 2 - (b.y - a.y) * edge.offset / length,
                (a.y + b.y) / 2 + (b.x - a.x) * edge.offset / length);
            const auto inkLine = selected ? mint : relations_.size() > 12 ? 0x2b605c : 0x418178;
            auto route = [&](float t) {
                const float l = 1 - t;
                return D2D1::Point2F(l * l * a.x + 2 * l * t * center.x + t * t * b.x,
                                     l * l * a.y + 2 * l * t * center.y + t * t * b.y);
            };
            auto previous = a;
            const int steps = edge.offset == 0 ? 1 : 8;
            for (int step = 1; step <= steps; ++step) {
                const auto next = route(static_cast<float>(step) / steps);
                segment(previous.x, previous.y, next.x, next.y, inkLine, selected ? 2.f : 1.25f);
                previous = next;
            }
            const auto tail = route(.9f);
            const auto arrowLength = std::hypot(b.x - tail.x, b.y - tail.y);
            if (length > 34 && arrowLength > 0) {
                const float dx = (b.x - tail.x) / arrowLength, dy = (b.y - tail.y) / arrowLength;
                const float tx = b.x - dx * 18, ty = b.y - dy * 18;
                segment(tx, ty, tx - dx * 7 - dy * 4, ty - dy * 7 + dx * 4, inkLine);
                segment(tx, ty, tx - dx * 7 + dy * 4, ty - dy * 7 - dx * 4, inkLine);
            }
            const auto centerLabel = route(.5f);
            const auto label = relationLabel(relations_[i].predicate);
            const float half = std::min(80.f, std::max(21.f, 6.5f * static_cast<float>(label.size()) + 8));
            const auto capsule = D2D1::RectF(centerLabel.x - half, centerLabel.y - 10,
                centerLabel.x + half, centerLabel.y + 10);
            if (selected || relations_.size() <= 12) {
                box(capsule, selected ? 0x24454c : 0x10242e, 7, .96f);
                text(label, D2D1::RectF(capsule.left + 7, capsule.top + 1, capsule.right - 3, capsule.bottom),
                    selected ? mint : muted, small_.Get());
            }
            hits_.push_back({capsule, i});
        }
        for (const auto& node : graphNodes_) {
            const auto placed = place(node.unit);
            const auto tint = node.kind == L"ITEM" ? amber : node.kind == L"CHARACTER" ? mint : 0x94b6ee;
            surface_->FillEllipse(D2D1::Ellipse(placed, 15, 15), color(tint, .18f));
            if (node.kind == L"ITEM") box(D2D1::RectF(placed.x - 5, placed.y - 5, placed.x + 5, placed.y + 5), tint, 2);
            else surface_->FillEllipse(D2D1::Ellipse(placed, 5, 5), color(tint));
            const float labelWidth = std::min(130.f, std::max(55.f, static_cast<float>(node.label.size()) * 8 + 12));
            const auto tag = D2D1::RectF(placed.x - labelWidth / 2, placed.y + 18, placed.x + labelWidth / 2, placed.y + 39);
            box(tag, 0x0d202a, 5, .95f);
            text(node.label, D2D1::RectF(tag.left + 5, tag.top + 1, tag.right, tag.bottom), ink, small_.Get());
        }
        if (graphTruncated_) {
            const auto badge = D2D1::RectF(region.right - 190, region.top + 13, region.right - 19, region.top + 38);
            box(badge, 0x243a40, 9);
            text(L"已显示 " + std::to_wstring(relations_.size()) + L" 条 · 已截断",
                D2D1::RectF(badge.left + 9, badge.top + 3, badge.right - 5, badge.bottom), amber, small_.Get());
        }
    }

    D2D1_RECT_F compactEventList() const {
        const float y = toolbarTop() + (wrappedTools() ? 76 : 42);
        return D2D1::RectF(railWidth() + 24, y, width_ - 24, height_ - 56);
    }

    void drawCompactEventList() {
        const auto boxArea = compactEventList();
        if (boxArea.bottom - boxArea.top < 45) return;
        box(boxArea, 0x0e1f28, 10, .86f);
        text(L"本页事件", D2D1::RectF(boxArea.left + 12, boxArea.top + 8, boxArea.right - 8, boxArea.top + 29), ink);
        for (std::size_t i = compactOffset_; i < entries_.size(); ++i) {
            const float y = boxArea.top + 32 + 34.f * (i - compactOffset_);
            if (y + 30 > boxArea.bottom) break;
            const auto& entry = entries_[i];
            const auto row = D2D1::RectF(boxArea.left + 9, y, boxArea.right - 9, y + 28);
            box(row, 0x182f38, 5);
            const auto when = entry.start ? formatPoint(*entry.start) : L"时间未明";
            text(when, D2D1::RectF(row.left + 7, y + 5, row.left + 134, y + 24), mint, small_.Get());
            text(entry.label, D2D1::RectF(row.left + 142, y + 5, row.right - 9, y + 24), muted, small_.Get());
            hits_.push_back({row, i});
        }
        if (entries_.empty()) text(L"本页未返回记录。", D2D1::RectF(boxArea.left + 13, boxArea.top + 36,
            boxArea.right - 10, boxArea.top + 59), muted, small_.Get());
    }

    const std::vector<Row>& rows() const {
        if (view_ == View::History) return history_;
        if (view_ == View::Scenes) return scenes_;
        if (view_ == View::Library) return library_;
        return tasks_;
    }

    void drawRows(D2D1_RECT_F region) {
        const auto& model = rows();
        for (std::size_t i = rowOffset_; i < model.size(); ++i) {
            float y = region.top + 18 + 53.f * (i - rowOffset_);
            if (y + 45 > region.bottom) break;
            auto row = D2D1::RectF(region.left + 16, y, region.right - 15, y + 44);
            box(row, panel, 8, .96f);
            text(model[i].title, D2D1::RectF(row.left + 11, y + 2, row.right - 7, y + 23), ink);
            text(model[i].context, D2D1::RectF(row.left + 11, y + 24, row.right - 7, y + 43), muted, small_.Get());
            hits_.push_back({row, i});
        }
        if (model.empty()) text(L"当前范围没有记录。", D2D1::RectF(region.left + 23, region.top + 20, region.right, region.bottom), muted);
    }

    void paint() {
        PAINTSTRUCT paintState{};
        BeginPaint(window_, &paintState);
        if (ensureSurface()) {
            surface_->BeginDraw();
            paintBackdrop();
            hits_.clear();
            if (!connected_) drawLogin();
            else {
                drawRail();
                const float x = railWidth() + 24;
                text(viewTitles[static_cast<std::size_t>(view_)], D2D1::RectF(x, 17, width_ - 18, 58), ink, heading_.Get());
                const auto region = canvas();
                grid(region);
                if (view_ == View::Timeline) drawTimeline(region);
                else if (view_ == View::Relations) drawRelations(region);
                else if (view_ == View::Planning) text(L"E 打开候选与冲突检查", D2D1::RectF(region.left + 22,
                    region.top + 18, region.right - 10, region.top + 46), muted);
                else drawRows(region);
                surface_->PopAxisAlignedClip();
                if (view_ == View::Timeline && compact_ >= .92f) drawCompactEventList();
                if (view_ == View::Relations || view_ == View::Timeline) {
                    const bool wrapped = wrappedTools();
                    const float timeX = x + (wrapped ? 0 : 418);
                    const float labelTop = toolbarTop() + (wrapped ? 35 : 0) - 17;
                    const float toolsLabel = toolbarTop() - 17;
                    text(beliefView_ && !worldAccess_ ? L"角色 ID" : L"关键词",
                        D2D1::RectF(x, toolsLabel, x + 145, toolsLabel + 17), muted, small_.Get());
                    if (worldAccess_) text(L"当前实体", D2D1::RectF(x + 235, toolsLabel, x + 405, toolsLabel + 17),
                        muted, small_.Get());
                    text(view_ == View::Timeline ? L"区间起点" : L"故事时点",
                        D2D1::RectF(timeX, labelTop, timeX + 75, labelTop + 17), muted, small_.Get());
                    if (view_ == View::Timeline) text(L"区间终点",
                        D2D1::RectF(timeX + 84, labelTop, timeX + 162, labelTop + 17), muted, small_.Get());
                }
                if (detailOpen_) {
                    auto detail = detailBox_;
                    detail.top += detailLift_;
                    detail.bottom += detailLift_;
                    box(detail, panel, 12, .98f);
                    text(detailTitle_, D2D1::RectF(detail.left + 13, detail.top + 10, detail.right - 42, detail.top + 37), mint);
                    text(L"×", D2D1::RectF(detail.right - 32, detail.top + 8, detail.right - 9, detail.top + 37), ink);
                    if (comparisonOpen_) {
                        const float middle = (detail.left + detail.right) / 2;
                        text(L"前一版本", D2D1::RectF(detail.left + 14, detail.top + 41, middle - 6, detail.top + 62), muted);
                        text(L"当前版本", D2D1::RectF(middle + 6, detail.top + 41, detail.right - 14, detail.top + 62), mint);
                    }
                }
            }
            const auto badge = activityBadge();
            text(status_, D2D1::RectF(connected_ ? railWidth() + 24 : 25.f, height_ - 36,
                connected_ ? badge.left - 12 : width_ - 18, height_ - 8), muted, small_.Get());
            if (connected_) {
                const auto active = std::count_if(activity_.begin(), activity_.end(),
                    [](const auto& row) { return row.value("state", "") == "STARTED"; });
                box(badge, panel, 12);
                surface_->FillEllipse(D2D1::Ellipse(D2D1::Point2F(badge.left + 13, badge.top + 14), 3.2f, 3.2f),
                    color(active ? mint : muted));
                text(active ? L"主创 Agent · " + std::to_wstring(active) + L" 进行中" : L"主创 Agent 活动",
                    D2D1::RectF(badge.left + 25, badge.top + 4, badge.right - 8, badge.bottom), muted, small_.Get());
            }
            HRESULT result = surface_->EndDraw();
            if (result == D2DERR_RECREATE_TARGET) {
                brush_.Reset();
                backdropBitmap_.Reset();
                surface_.Reset();
                invalidate();
            }
        }
        EndPaint(window_, &paintState);
    }

    void showDetail(std::wstring title, std::wstring content) {
        stashScene();
        stashPlan();
        openedScene_.clear();
        comparisonOpen_ = false;
        editingPlan_ = false;
        SendMessageW(detail_, EM_SETREADONLY, TRUE, 0);
        detailTitle_ = std::move(title);
        if (!detailOpen_) {
            detailBox_ = D2D1::RectF(std::max(railWidth() + 12, width_ - 490), 145, width_ - 41, std::min(570.f, height_ - 47));
            maximizedDetail_ = false;
            if (animationAllowed_) {
                detailLift_ = 10.f;
                SetTimer(window_, animationTimer, 16, nullptr);
            }
        }
        detailOpen_ = true;
        SetWindowTextW(detail_, crlf(std::move(content)).c_str());
        arrange();
        invalidate();
    }

    void item(std::size_t index) {
        if (view_ == View::Timeline) {
            if (index >= entries_.size()) return;
            const auto& entry = entries_.at(index);
            showDetail(std::wstring(entryLabel(entry.type)), entry.label + L"\n\n" + utf16(entry.source.dump(2, ' ', false)));
        } else if (view_ == View::Relations) {
            if (index >= relations_.size()) return;
            const auto& edge = relations_.at(index);
            showDetail(std::wstring(relationLabel(edge.predicate)), utf16(edge.source) + L" → " + utf16(edge.target) + L"\n\n" + utf16(edge.evidence.dump(2, ' ', false)));
        } else {
            if (index >= rows().size()) return;
            const auto& row = rows().at(index);
            if (view_ == View::History && row.value.value("can_read_evidence", false)) {
                enqueue(RequestKind::Evidence, profile_.authorPath(L"/world-draft/evidence"), {{"event_id", row.value.at("event_id")}});
            } else if (view_ == View::Scenes) {
                ++generations_[static_cast<std::size_t>(RequestKind::SceneCompare)];
                enqueue(RequestKind::SceneRead, profile_.authorPath(L"/scene-draft/read"), {{"scene_id", row.value.at("scene_id")}});
            } else if (view_ == View::Library) {
                openLibraryRow(row);
            } else {
                showDetail(row.title, utf16(row.value.dump(2, ' ', false)));
            }
        }
    }

    void moveStart(D2D1_POINT_2F point) {
        if (!connected_) return;
        if (detailLift_ != 0) {
            detailLift_ = 0;
            arrange();
        }
        const auto area = canvas();
        if (detailOpen_ && inside(point, D2D1::RectF(detailBox_.right - 40, detailBox_.top, detailBox_.right, detailBox_.top + 37))) {
            stashScene(); stashPlan(); detailOpen_ = false; ArrangeAndPaint(); return;
        }
        if (detailOpen_ && inside(point, detailBox_)) {
            const bool resize = point.x >= detailBox_.right - 15 && point.y >= detailBox_.bottom - 15;
            const bool move = point.y < detailBox_.top + 38 && (!altDrag_ || GetKeyState(VK_MENU) < 0);
            if (resize || move) drag_ = resize ? Drag::Resize : Drag::Detail;
        } else if (view_ == View::Timeline && inside(point, timelineToggle())) {
            toggleTimeline(compactTarget_ == 0); return;
        } else if (inside(point, activityBadge())) {
            showActivity(); return;
        } else if (point.y < top && point.x < railWidth() - 6) {
            expanded_ = !expanded_; arrange(); invalidate(); return;
        } else if (point.x >= railWidth() - 6 && point.x <= railWidth() + 6 && expanded_) {
            drag_ = Drag::Rail;
        } else if (point.x < railWidth() && point.y >= top && point.y < top + viewTitles.size() * 47.f) {
            switchView(static_cast<View>(static_cast<std::size_t>((point.y - top) / 47.f))); return;
        } else if (point.x < railWidth() && point.y > height_ - 54) {
            altDrag_ = !altDrag_; invalidate(); return;
        } else if (inside(point, area)) {
            drag_ = Drag::Canvas;
        } else if (view_ == View::Timeline && compact_ >= .92f && inside(point, compactEventList())) {
            drag_ = Drag::Records;
        }
        if (drag_ != Drag::None) {
            began_ = previous_ = point;
            moved_ = false;
            SetCapture(window_);
        }
    }

    void move(D2D1_POINT_2F point) {
        if (drag_ == Drag::None) {
            if (view_ == View::Relations && !detailOpen_) {
                const auto hit = std::find_if(hits_.rbegin(), hits_.rend(), [&](const Hit& target) { return inside(point, target.bounds); });
                const auto highlight = hit == hits_.rend() ? std::optional<std::size_t>{} : std::optional{hit->index};
                if (hoveredEdge_ != highlight) {
                    hoveredEdge_ = highlight;
                    invalidate();
                }
            }
            return;
        }
        if (std::abs(point.x - began_.x) + std::abs(point.y - began_.y) > 4) moved_ = true;
        const float x = point.x - previous_.x;
        const float y = point.y - previous_.y;
        previous_ = point;
        if (drag_ == Drag::Canvas && (view_ == View::Timeline || view_ == View::Relations)) {
            pan_.x += x;
            if (view_ == View::Relations) pan_.y += y;
        } else if (drag_ == Drag::Rail) {
            sidebarWidth_ = std::clamp(point.x, 111.f, 220.f);
        } else if (drag_ == Drag::Detail) {
            float w = detailBox_.right - detailBox_.left;
            float h = detailBox_.bottom - detailBox_.top;
            float left = std::clamp(detailBox_.left + x, 0.f, std::max(0.f, width_ - w));
            float top = std::clamp(detailBox_.top + y, 0.f, std::max(0.f, height_ - h));
            detailBox_ = D2D1::RectF(left, top, left + w, top + h);
        } else if (drag_ == Drag::Resize) {
            detailBox_.right = std::clamp(detailBox_.right + x, detailBox_.left + 200, std::max(width_, detailBox_.left + 200));
            detailBox_.bottom = std::clamp(detailBox_.bottom + y, detailBox_.top + 110, std::max(height_, detailBox_.top + 110));
        }
        if (drag_ != Drag::Canvas) arrange();
        invalidate();
    }

    void moveEnd(D2D1_POINT_2F point) {
        auto previous = std::exchange(drag_, Drag::None);
        if (previous != Drag::None) ReleaseCapture();
        if ((previous == Drag::Canvas || previous == Drag::Records) && !moved_) {
            const auto found = std::find_if(hits_.rbegin(), hits_.rend(), [&](const Hit& hit) { return inside(point, hit.bounds); });
            if (found != hits_.rend()) item(found->index);
        }
    }

    void wheel(WPARAM wparam, LPARAM lparam) {
        if (!connected_) return;
        POINT pixels{GET_X_LPARAM(lparam), GET_Y_LPARAM(lparam)};
        ScreenToClient(window_, &pixels);
        const auto pointer = point(pixels.x, pixels.y);
        const int delta = GET_WHEEL_DELTA_WPARAM(wparam);
        const auto region = canvas();
        const bool zoom = inside(pointer, region) && (view_ == View::Relations
            || (view_ == View::Timeline && ((GET_KEYSTATE_WPARAM(wparam) & MK_CONTROL)
                || std::abs(pointer.y - std::lerp(region.top, region.bottom, .52f)) < 29)));
        if (zoom) {
            const float old = scale_;
            scale_ = std::clamp(scale_ * (delta > 0 ? 1.17f : .855f), .6f, 14.f);
            const bool graph = view_ == View::Relations;
            const float local = pointer.x - (graph ? (region.left + region.right) / 2 : region.left + 30);
            pan_.x = local - (local - pan_.x) * scale_ / old;
            if (graph) {
                const auto height = pointer.y - (region.top + region.bottom) / 2;
                pan_.y = height - (height - pan_.y) * scale_ / old;
            }
        } else if (view_ == View::Timeline) {
            if (compact_ >= .92f && inside(pointer, compactEventList()) && !entries_.empty()) {
                if (delta < 0) compactOffset_ = std::min(entries_.size() - 1, compactOffset_ + 3);
                else compactOffset_ -= std::min(compactOffset_, static_cast<std::size_t>(3));
            } else toggleTimeline(delta < 0);
        } else if (view_ != View::Relations && !rows().empty()) {
            if (delta < 0) rowOffset_ = std::min(rows().size() - 1, rowOffset_ + 3);
            else rowOffset_ -= std::min(rowOffset_, static_cast<std::size_t>(3));
        }
        invalidate();
    }

    void toggleTimeline(bool compact) {
        compactTarget_ = compact ? 1.f : 0.f;
        if (animationAllowed_) SetTimer(window_, animationTimer, 16, nullptr);
        else {
            compact_ = compactTarget_;
            arrange();
        }
        invalidate();
    }

    D2D1_RECT_F timelineToggle() const {
        const auto region = canvas();
        const float middle = (region.left + region.right) / 2;
        return D2D1::RectF(middle - 32, region.bottom - 27, middle + 32, region.bottom - 7);
    }

    void textView() {
        std::wstring body;
        if (view_ == View::Timeline) {
            for (const auto& entry : entries_) {
                body += (entry.start ? formatPoint(*entry.start) : L"时间未明") + L"  " + entry.label + L"\n";
            }
        } else if (view_ == View::Relations) {
            for (const auto& edge : relations_) {
                body += utf16(edge.source) + L"  " + edge.predicate + L"  " + utf16(edge.target) + L"\n";
            }
        } else {
            for (const auto& row : rows()) body += row.title + L"  " + row.context + L"\n";
        }
        showDetail(L"纯文本查阅", body.empty() ? L"当前范围没有记录。" : body);
    }

    D2D1_RECT_F activityBadge() const { return D2D1::RectF(width_ - 178, height_ - 38, width_ - 19, height_ - 10); }

    void showActivity() {
        std::wstring body;
        for (const auto& row : activity_) {
            body += valueText(row, "state") + L"  ·  " + valueText(row, "tool_name") + L"\n"
                + valueText(row, "principal_id") + L"  ·  " + valueText(row, "started_at") + L"\n\n";
        }
        if (body.empty()) body = activityAvailable_ ? L"最近 15 分钟没有记录到主创工具调用。" : L"当前未取得主创活动记录。";
        showDetail(L"主创 Agent 活动", std::move(body));
    }

    void paintControl(const DRAWITEMSTRUCT& item) const {
        const bool picker = item.CtlType == ODT_COMBOBOX;
        const bool selected = item.itemState & ODS_SELECTED;
        const bool disabled = item.itemState & ODS_DISABLED;
        auto brush = reinterpret_cast<HBRUSH>(GetStockObject(DC_BRUSH));
        const auto fill = disabled ? RGB(21, 33, 40) : selected ? RGB(33, 77, 77)
            : picker ? RGB(17, 32, 43) : RGB(23, 62, 65);
        SetDCBrushColor(item.hDC, fill);
        FillRect(item.hDC, &item.rcItem, brush);
        SetDCBrushColor(item.hDC, RGB(47, 83, 89));
        FrameRect(item.hDC, &item.rcItem, brush);
        std::wstring label;
        if (picker && item.itemID < subjects_.size()) label = subjects_[item.itemID].name;
        else if (!picker) label = readControl(item.hwndItem);
        RECT inner = item.rcItem;
        inner.left += 6;
        inner.right -= 5;
        SetBkMode(item.hDC, TRANSPARENT);
        SetTextColor(item.hDC, disabled ? RGB(112, 131, 137) : RGB(194, 237, 221));
        auto previousFont = font_ ? SelectObject(item.hDC, font_) : nullptr;
        DrawTextW(item.hDC, label.c_str(), static_cast<int>(label.size()), &inner,
            DT_SINGLELINE | DT_VCENTER | DT_END_ELLIPSIS | (picker ? DT_LEFT : DT_CENTER));
        if (previousFont) SelectObject(item.hDC, previousFont);
        if (item.itemState & ODS_FOCUS) DrawFocusRect(item.hDC, &inner);
    }

    D2D1_POINT_2F point(int x, int y) const { return D2D1::Point2F(x * 96.f / dpi_, y * 96.f / dpi_); }

    LRESULT handleMessage(UINT message, WPARAM wparam, LPARAM lparam) {
        switch (message) {
        case WM_CREATE: return initialize() ? 0 : -1;
        case WM_ERASEBKGND: return 1;
        case WM_PAINT: paint(); return 0;
        case WM_SIZE:
            if (wparam == SIZE_MINIMIZED) return 0;
            if (surface_) surface_->Resize(D2D1::SizeU(LOWORD(lparam), HIWORD(lparam)));
            arrange(); invalidate(); return 0;
        case WM_DPICHANGED: {
            const auto bounds = reinterpret_cast<RECT*>(lparam);
            SetWindowPos(window_, nullptr, bounds->left, bounds->top, bounds->right - bounds->left,
                         bounds->bottom - bounds->top, SWP_NOZORDER | SWP_NOACTIVATE);
            arrange();
            updateControlFont();
            if (surface_) surface_->SetDpi(dpi_, dpi_);
            invalidate(); return 0;
        }
        case WM_SETTINGCHANGE:
            updateMotionPreference(); arrange(); invalidate(); return 0;
        case WM_GETMINMAXINFO:
            reinterpret_cast<MINMAXINFO*>(lparam)->ptMinTrackSize = {
                MulDiv(690, GetDpiForWindow(window_), 96), MulDiv(460, GetDpiForWindow(window_), 96)};
            return 0;
        case WM_CTLCOLORSTATIC:
        case WM_CTLCOLOREDIT:
        case WM_CTLCOLORLISTBOX:
            SetTextColor(reinterpret_cast<HDC>(wparam), RGB(229, 238, 235));
            SetBkColor(reinterpret_cast<HDC>(wparam), RGB(17, 32, 43));
            return reinterpret_cast<LRESULT>(autoDark_);
        case WM_MEASUREITEM: {
            auto* item = reinterpret_cast<MEASUREITEMSTRUCT*>(lparam);
            if (item->CtlType != ODT_COMBOBOX) return FALSE;
            item->itemHeight = MulDiv(23, GetDpiForWindow(window_), 96);
            return TRUE;
        }
        case WM_DRAWITEM:
            paintControl(*reinterpret_cast<DRAWITEMSTRUCT*>(lparam)); return TRUE;
        case WM_COMMAND:
            if (LOWORD(wparam) == connectButton && !connecting_) beginConnection();
            if (LOWORD(wparam) == searchButton) findSubjects();
            if (LOWORD(wparam) == subjectField && HIWORD(wparam) == CBN_SELCHANGE) queryWorld();
            if (LOWORD(wparam) == queryButton) queryWorld();
            if (LOWORD(wparam) == graphFilterButton) selectGraphPredicates();
            if (LOWORD(wparam) == sceneCompareButton) compareScene();
            if (LOWORD(wparam) == sceneSaveButton) {
                try { submitScene(); } catch (const std::exception&) { status_ = L"准备改稿提交失败。"; invalidate(); }
            }
            if (LOWORD(wparam) == reviewedField) { stashScene(); arrange(); }
            if (LOWORD(wparam) == planPreviewButton || LOWORD(wparam) == planSubmitButton) {
                try { sendPlan(LOWORD(wparam) == planSubmitButton); }
                catch (const std::exception&) { status_ = L"准备规划请求失败。"; invalidate(); }
            }
            return 0;
        case WM_LBUTTONDOWN: SetFocus(window_); moveStart(point(GET_X_LPARAM(lparam), GET_Y_LPARAM(lparam))); return 0;
        case WM_MOUSEMOVE: move(point(GET_X_LPARAM(lparam), GET_Y_LPARAM(lparam))); return 0;
        case WM_LBUTTONUP: moveEnd(point(GET_X_LPARAM(lparam), GET_Y_LPARAM(lparam))); return 0;
        case WM_CAPTURECHANGED: drag_ = Drag::None; return 0;
        case WM_MOUSEWHEEL: wheel(wparam, lparam); return 0;
        case WM_TIMER:
            if (wparam == animationTimer) {
                bool layoutChanged = compact_ != compactTarget_;
                compact_ += (compactTarget_ - compact_) * .23f;
                if (std::abs(compact_ - compactTarget_) < .015f) compact_ = compactTarget_;
                if (detailLift_ > 0) {
                    layoutChanged = true;
                    detailLift_ *= .67f;
                    if (detailLift_ < .25f) detailLift_ = 0;
                }
                if (layoutChanged) arrange();
                if (compact_ == compactTarget_ && detailLift_ == 0) KillTimer(window_, animationTimer);
                invalidate();
            } else if (wparam == workflowTimer && connected_ && view_ == View::Workflow && !IsIconic(window_)) {
                enqueue(RequestKind::Workflow, profile_.authorPath(L"/world-draft/workflow"));
            } else if (wparam == activityTimer && connected_ && !IsIconic(window_)) {
                enqueue(RequestKind::Activity, profile_.authorPath(L"/world-draft/activity"));
            }
            return 0;
        case WM_KEYDOWN:
            if (connected_ && wparam == 'T') textView();
            if (connected_ && wparam == 'A') showActivity();
            if (connected_ && wparam == VK_F5) findSubjects(true);
            if (connected_ && (wparam == VK_PRIOR || wparam == VK_NEXT)) {
                if (const auto page = pages_.step(wparam == VK_NEXT))
                    enqueue(*pages_.kind(), pages_.path(), *page);
            }
            if (connected_ && view_ == View::Library) {
                if (wparam == 'S') openSettings();
                if (wparam == VK_BACK && !libraryUniverse_.empty()) {
                    if (shelfView_ == ShelfView::SettingHistory) openSettings();
                    else if (shelfView_ == ShelfView::Settings) openUniverse(libraryUniverse_);
                    else openLibrary();
                }
            }
            if (connected_ && wparam == 'B' && view_ == View::Timeline && beliefAccess_ && worldAccess_) {
                beliefView_ = !beliefView_;
                status_ = beliefView_ ? L"角色认知视角。请选人物并重新查询。" : L"世界事实视角。";
                hits_.clear();
                entries_.clear();
                ++generations_[static_cast<std::size_t>(RequestKind::Timeline)];
                queryWorld();
                invalidate();
            }
            if (connected_ && wparam == 'E' && view_ == View::Planning) openPlanEditor();
            if (connected_ && wparam >= '1' && wparam <= '7') switchView(static_cast<View>(wparam - '1'));
            if (wparam == VK_ESCAPE && detailOpen_) { stashScene(); stashPlan(); detailOpen_ = false; ArrangeAndPaint(); }
            if (wparam == VK_F11 && detailOpen_) {
                if (maximizedDetail_) detailBox_ = restoredDetail_;
                else {
                    restoredDetail_ = detailBox_;
                    detailBox_ = D2D1::RectF(3, 3, width_ - 3, height_ - 3);
                }
                maximizedDetail_ = !maximizedDetail_;
                arrange(); invalidate();
            }
            return 0;
        case backendReady: receive(); return 0;
        case WM_DESTROY:
            DeleteObject(autoDark_);
            DeleteObject(font_);
            PostQuitMessage(0);
            return 0;
        default: return DefWindowProcW(window_, message, wparam, lparam);
        }
    }

    enum class Drag { None, Canvas, Records, Rail, Detail, Resize };
    HWND window_{}, server_{}, work_{}, branch_{}, token_{}, connect_{}, search_{}, searchGo_{}, subject_{}, start_{}, end_{}, query_{}, detail_{};
    HWND reason_{}, saveScene_{}, compareScene_{}, reviewed_{}, comparison_{};
    HWND planPreview_{}, planSubmit_{}, graphFilter_{};
    HFONT font_{};
    HBRUSH autoDark_{};
    ComPtr<ID2D1Factory> factory_;
    ComPtr<IDWriteFactory> write_;
    ComPtr<ID2D1HwndRenderTarget> surface_;
    ComPtr<ID2D1SolidColorBrush> brush_;
    ComPtr<IWICFormatConverter> backdrop_;
    ComPtr<ID2D1Bitmap> backdropBitmap_;
    ComPtr<IDWriteTextFormat> normal_, small_, heading_;
    Profile defaults_, profile_;
    std::unique_ptr<Backend> backend_;
    std::array<std::uint64_t, static_cast<std::size_t>(RequestKind::Count)> generations_{};
    std::array<View, static_cast<std::size_t>(RequestKind::Count)> requestedViews_{};
    json worldRef_;
    json activity_ = json::array();
    std::wstring planText_;
    json lastPlan_;
    PageTrail pages_;
    std::string lastPlanKey_;
    View view_{View::Timeline};
    ShelfView shelfView_{ShelfView::Universes};
    std::string libraryUniverse_, librarySetting_, libraryMember_;
    std::vector<Subject> subjects_;
    std::vector<TimelineEntry> entries_;
    std::vector<Relation> relations_;
    std::vector<GraphNode> graphNodes_;
    std::vector<GraphEdge> graphEdges_;
    std::array<bool, graphPredicates.size()> selectedPredicates_{true,true,true,true,false,false,false,false};
    std::optional<std::size_t> hoveredEdge_;
    std::vector<Row> history_, scenes_, tasks_, library_;
    std::vector<Hit> hits_;
    std::unordered_map<std::string, SceneEdit> openScenes_;
    std::string openedScene_, sceneSaveId_;
    StoryPoint first_{0, 0}, last_{100, 0};
    StoryPoint requestedFirst_{0, 0}, requestedLast_{100, 0};
    std::wstring status_{L"连接作品以查看世界时间线。"}, detailTitle_;
    std::size_t rowOffset_{}, compactOffset_{};
    bool connecting_{}, connected_{}, worldAccess_{}, detailOpen_{}, altDrag_{}, moved_{}, animationAllowed_{}, maximizedDetail_{};
    bool graphAccess_{}, beliefAccess_{}, beliefView_{}, activityAvailable_{};
    bool sceneSaving_{}, comparisonOpen_{}, graphTruncated_{};
    bool planAllowed_{}, planWritable_{}, editingPlan_{}, pendingPlan_{};
    bool expanded_{true};
    float sidebarWidth_{146}, dpi_{96}, width_{1000}, height_{700}, compact_{}, compactTarget_{}, scale_{1}, detailLift_{};
    Drag drag_{Drag::None};
    D2D1_POINT_2F pan_{}, began_{}, previous_{};
    D2D1_RECT_F detailBox_{}, restoredDetail_{};
};

} // namespace
} // namespace nf::desktop

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int show) {
    using namespace nf::desktop;
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    const ComApartment apartment;
    int argc = 0;
    wchar_t** argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    std::wstring server = L"http://127.0.0.1:8000", work, branch, initialToken;
    bool readToken = false;
    for (int i = 1; argv && i < argc; ++i) {
        const std::wstring_view flag = argv[i];
        if (flag == L"--auth-stdin") readToken = true;
        else if (i + 1 < argc && flag == L"--server") server = argv[++i];
        else if (i + 1 < argc && flag == L"--work") work = argv[++i];
        else if (i + 1 < argc && flag == L"--branch") branch = argv[++i];
    }
    if (argv) LocalFree(argv);
    if (readToken) {
        auto input = GetStdHandle(STD_INPUT_HANDLE);
        std::array<char, 257> bytes{};
        DWORD count = 0;
        if (GetFileType(input) != FILE_TYPE_PIPE || !ReadFile(input, bytes.data(), bytes.size(), &count, nullptr)
            || count < 16 || count > 256) return 2;
        initialToken = utf16(std::string_view(bytes.data(), count));
        SecureZeroMemory(bytes.data(), bytes.size());
    }
    Desktop application(std::move(server), std::move(work), std::move(branch), std::move(initialToken));
    WNDCLASSEXW type{};
    type.cbSize = sizeof(type);
    type.hInstance = instance;
    type.lpfnWndProc = &Desktop::handle;
    type.lpszClassName = className;
    type.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    type.hIcon = LoadIconW(instance, MAKEINTRESOURCEW(IDI_NOVELFACTORY));
    type.hIconSm = static_cast<HICON>(LoadImageW(instance, MAKEINTRESOURCEW(IDI_NOVELFACTORY), IMAGE_ICON,
        GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON), LR_SHARED));
    if (!RegisterClassExW(&type)) return 1;
    HWND window = CreateWindowExW(0, className, L"NovelFactory · 小说工坊", WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
        CW_USEDEFAULT, CW_USEDEFAULT, 1150, 770, nullptr, nullptr, instance, &application);
    if (!window) return 1;
    MONITORINFO monitor{sizeof(MONITORINFO)};
    if (GetMonitorInfoW(MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), &monitor)) {
        const auto& desktop = monitor.rcWork;
        int dpi = static_cast<int>(GetDpiForWindow(window));
        int w = std::min<int>(desktop.right - desktop.left, MulDiv(1130, dpi, 96));
        int h = std::min<int>(desktop.bottom - desktop.top, MulDiv(745, dpi, 96));
        SetWindowPos(window, nullptr, desktop.left + (desktop.right - desktop.left - w) / 2,
                     desktop.top + (desktop.bottom - desktop.top - h) / 2, w, h, SWP_NOACTIVATE | SWP_NOZORDER);
    }
    ShowWindow(window, show);
    MSG message{};
    while (GetMessageW(&message, nullptr, 0, 0) > 0) {
        if (!IsDialogMessageW(window, &message)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    return static_cast<int>(message.wParam);
}
