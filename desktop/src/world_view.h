#pragma once

#include <compare>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include <nlohmann/json.hpp>

namespace nf::desktop {

std::wstring utf16(std::string_view text);
std::string utf8(std::wstring_view text);

struct Subject {
    std::string id;
    std::wstring name;
    std::wstring kind;
};

struct StoryPoint {
    std::int64_t tick;
    std::int32_t phase;

    auto operator<=>(const StoryPoint&) const = default;
};

struct TimelineEntry {
    std::wstring label;
    std::wstring type;
    std::string id;
    std::optional<StoryPoint> start;
    std::optional<StoryPoint> end;
    // The returned row includes the time kind, subject IDs, and evidence references.
    nlohmann::json source;
};

struct Relation {
    std::string source;
    std::string target;
    std::wstring predicate;
    nlohmann::json evidence;
};

std::vector<Subject> parseSubjects(const nlohmann::json& rows);
std::vector<TimelineEntry> parseTimeline(const nlohmann::json& payload);
std::vector<Relation> parseRelations(const nlohmann::json& payload);

std::wstring formatPoint(StoryPoint point);
// Return the fraction along [start, end] with out-of-range points clamped.
float positionOnTimeline(StoryPoint at, StoryPoint start, StoryPoint end);

} // namespace nf::desktop
