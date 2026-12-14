#pragma once

#include <string>
#include <vector>

namespace eda_fixer {

struct DiffPairIntent {
    std::string inferred_intent;
    std::string interface_type;
    std::string confidence;
    std::vector<std::string> review_focus;
    std::vector<std::string> alternatives;
};

DiffPairIntent infer_diff_pair_intent(
    const std::string& net_a,
    const std::string& net_b);

}  // namespace eda_fixer
