#include "world_view.h"

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

#include <cmath>
#include <limits>
#include <stdexcept>
#include <system_error>
#include <utility>

namespace nf::desktop {
namespace {

using Json = nlohmann::json;

int windowsLength(std::size_t size) {
    if (size > static_cast<std::size_t>(std::numeric_limits<int>::max())) {
        throw std::length_error("Text is too large for Windows Unicode conversion");
    }
    return static_cast<int>(size);
}

void requireConversion(int result, const char* operation) {
    if (!result) {
        throw std::system_error(static_cast<int>(GetLastError()), std::system_category(), operation);
    }
}

const Json& field(const Json& object, std::string_view key) {
    static const Json null;
    if (!object.is_object()) return null;
    const auto value = object.find(key);
    return value == object.end() ? null : *value;
}

std::string_view text(const Json& row, std::string_view key) {
    const auto* value = field(row, key).get_ptr<const Json::string_t*>();
    return value ? std::string_view(*value) : std::string_view{};
}

std::optional<std::int64_t> integer(const Json& value) {
    if (value.is_number_unsigned()) {
        const auto number = value.get<std::uint64_t>();
        if (number > static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max())) return {};
        return static_cast<std::int64_t>(number);
    }
    if (!value.is_number_integer()) return {};
    return value.get<std::int64_t>();
}

std::optional<StoryPoint> point(const Json& value) {
    const auto tick = integer(field(value, "tick"));
    const auto phase = integer(field(value, "phase"));
    if (!tick || !phase || *phase < 0 || *phase > std::numeric_limits<std::int32_t>::max()) return {};
    return StoryPoint{*tick, static_cast<std::int32_t>(*phase)};
}

using Endpoints = std::pair<std::optional<StoryPoint>, std::optional<StoryPoint>>;

Endpoints timelineEndpoints(const Json& row) {
    const auto& source = field(row, "source_story_time");
    const auto& occurrence = source.is_null() ? field(row, "target_time") : source;
    const auto kind = text(occurrence, "kind");
    if (kind == "EXACT") {
        const auto at = point(field(occurrence, "at"));
        return {at, at};
    }
    if (kind == "BOUNDED") {
        const auto earliest = point(field(occurrence, "earliest"));
        const auto latest = point(field(occurrence, "latest"));
        if (earliest && latest && *earliest <= *latest) return {earliest, latest};
        return {};
    }
    const auto& validity = field(row, "valid_time");
    const auto start = point(field(validity, "start"));
    const auto& endValue = field(validity, "end");
    if (!start) return {};
    if (endValue.is_null()) return {start, {}};
    const auto end = point(endValue);
    if (!end || *end <= *start) return {};
    return {start, end};
}

double distanceFrom(StoryPoint start, StoryPoint end) {
    // Unsigned subtraction gives the exact nonnegative difference even across
    // INT64_MIN and INT64_MAX. The phase has 31 bits and orders points in a tick.
    const auto ticks = static_cast<std::uint64_t>(end.tick) - static_cast<std::uint64_t>(start.tick);
    const auto phases = static_cast<std::int64_t>(end.phase) - start.phase;
    return static_cast<double>(ticks) + std::ldexp(static_cast<double>(phases), -31);
}

} // namespace

std::wstring utf16(std::string_view text) {
    if (text.empty()) return {};
    const int length = windowsLength(text.size());
    const int size = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(), length, nullptr, 0);
    requireConversion(size, "MultiByteToWideChar");
    std::wstring result(static_cast<std::size_t>(size), L'\0');
    requireConversion(MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(), length, result.data(), size),
                      "MultiByteToWideChar");
    return result;
}

std::string utf8(std::wstring_view text) {
    if (text.empty()) return {};
    const int length = windowsLength(text.size());
    const int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text.data(), length, nullptr, 0, nullptr, nullptr);
    requireConversion(size, "WideCharToMultiByte");
    std::string result(static_cast<std::size_t>(size), '\0');
    requireConversion(WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text.data(), length, result.data(), size,
                                          nullptr, nullptr), "WideCharToMultiByte");
    return result;
}

std::vector<Subject> parseSubjects(const Json& rows) {
    std::vector<Subject> subjects;
    if (!rows.is_array()) return subjects;
    subjects.reserve(rows.size());
    for (const auto& row : rows) {
        const auto id = text(row, "entity_id");
        const auto name = text(row, "name");
        const auto kind = text(row, "entity_kind");
        if (id.empty() || name.empty() || kind.empty()) continue;
        subjects.push_back({std::string(id), utf16(name), utf16(kind)});
    }
    return subjects;
}

std::vector<TimelineEntry> parseTimeline(const Json& payload) {
    std::vector<TimelineEntry> entries;
    const auto& rows = field(payload, "entries");
    if (!rows.is_array()) return entries;
    entries.reserve(rows.size());
    for (const auto& row : rows) {
        const auto id = text(row, "entry_id");
        const auto type = text(row, "entry_kind");
        const auto label = text(row, "safe_summary");
        if (id.empty() || type.empty()) continue;
        const auto [start, end] = timelineEndpoints(row);
        entries.push_back({utf16(label.empty() ? id : label), utf16(type), std::string(id), start, end, row});
    }
    return entries;
}

std::vector<Relation> parseRelations(const Json& payload) {
    std::vector<Relation> relations;
    const auto& rows = field(payload, "relations");
    if (!rows.is_array()) return relations;
    relations.reserve(rows.size());
    for (const auto& row : rows) {
        const auto& value = field(row, "object_value");
        const auto from = text(row, "subject_id");
        const auto to = text(value, "entity_id");
        const auto predicate = text(row, "predicate");
        if (text(value, "kind") != "ENTITY" || from.empty() || to.empty() || predicate.empty()) continue;
        const auto& evidence = field(row, "evidence_refs");
        relations.push_back({std::string(from), std::string(to), utf16(predicate),
                             evidence.is_array() ? evidence : Json::array()});
    }
    return relations;
}

std::wstring formatPoint(StoryPoint point) {
    return std::to_wstring(point.tick) + L":" + std::to_wstring(point.phase);
}

float positionOnTimeline(StoryPoint at, StoryPoint start, StoryPoint end) {
    if (end <= start || at <= start) return 0.0F;
    if (at >= end) return 1.0F;
    return static_cast<float>(distanceFrom(start, at) / distanceFrom(start, end));
}

} // namespace nf::desktop
