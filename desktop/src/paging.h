#pragma once

#include "backend.h"

#include <algorithm>
#include <optional>
#include <vector>

namespace nf::desktop {

class PageTrail {
public:
    void reset() {
        current_ = std::nullopt;
        tokens_.clear();
    }

    void accept(const Reply& reply, const nlohmann::json& results) {
        if (!results.contains("next_cursor")) return;
        using Json = nlohmann::json;
        Json base = reply.request;
        Json cursor = base.value("cursor", Json());
        base.erase("cursor");
        if (current_ != reply.kind || path_ != reply.path || base_ != base || cursor.is_null()) {
            current_ = reply.kind;
            path_ = reply.path;
            base_ = std::move(base);
            tokens_.assign(1, std::move(cursor));
        } else if (const auto found = std::find(tokens_.begin(), tokens_.end(), cursor); found != tokens_.end()) {
            tokens_.erase(found + 1, tokens_.end());
        } else {
            tokens_.push_back(std::move(cursor));
        }
        next_ = results.at("next_cursor");
    }

    std::optional<RequestKind> kind() const { return current_; }
    const std::wstring& path() const { return path_; }
    std::size_t number() const { return tokens_.size(); }
    bool canNext() const { return current_.has_value() && !next_.is_null(); }
    bool canPrevious() const { return tokens_.size() > 1; }

    std::optional<nlohmann::json> step(bool forward) const {
        if (forward ? !canNext() : !canPrevious()) return std::nullopt;
        const auto& token = forward ? next_ : tokens_[tokens_.size() - 2];
        auto request = base_;
        if (!token.is_null()) request["cursor"] = token;
        return request;
    }

private:
    std::optional<RequestKind> current_;
    std::wstring path_;
    nlohmann::json base_, next_;
    std::vector<nlohmann::json> tokens_;
};

} // namespace nf::desktop
