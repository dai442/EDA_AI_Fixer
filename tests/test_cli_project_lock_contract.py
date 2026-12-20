#!/usr/bin/env python3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SAFE_RUN = (ROOT / "src" / "safe_run.cpp").read_text(encoding="utf-8")
APPLY_PLAN = (ROOT / "src" / "apply_plan.cpp").read_text(encoding="utf-8")


for name, source, owner in (
    ("safe_run.cpp", SAFE_RUN, "safe_run"),
    ("apply_plan.cpp", APPLY_PLAN, "apply_plan"),
):
    assert '#include "project_lock.hpp"' in source, name
    assert "#include <optional>" in source, name
    assert "std::optional<eda_fixer::ProjectLock> project_lock;" in source, name
    assert "project_lock->acquire();" in source, name
    assert "eda_fixer::project_lock_held_by_ancestor()" in source, name
    assert "eda_fixer::default_project_lock_root()" in source, name
    assert f'"{owner}"' in source, name

assert '::setenv("EDA_FIXER_PROJECT_LOCK_HELD", "1", 1);' in SAFE_RUN
assert (
    SAFE_RUN.index("project_lock->acquire();")
    < SAFE_RUN.index('run_tool("apply_plan"')
), "safe_run must hold the lock before launching apply_plan"

assert (
    APPLY_PLAN.index("project_lock->acquire();")
    < APPLY_PLAN.index("std::ifstream input(args.plan")
), "apply_plan must lock before reading and executing the plan"

SNAPSHOT = (ROOT / "src" / "snapshot.cpp").read_text(encoding="utf-8")

for marker in (
    '#include "project_lock.hpp"',
    "#include <optional>",
    "std::optional<eda_fixer::ProjectLock> project_lock;",
    "project_lock->acquire();",
    "eda_fixer::project_lock_held_by_ancestor()",
    "eda_fixer::default_project_lock_root()",
    '"snapshot:" + args.command',
    'args.command == "restore"',
):
    assert marker in SNAPSHOT, marker

assert (
    SNAPSHOT.index("project_lock->acquire();")
    < SNAPSHOT.index("return restore_project(args);")
), "snapshot must lock before restore_project"

FIX = (ROOT / "src" / "fix.cpp").read_text(encoding="utf-8")

for marker in (
    '#include "project_lock.hpp"',
    "#include <optional>",
    "std::optional<eda_fixer::ProjectLock> project_lock;",
    "project_lock->acquire();",
    "eda_fixer::project_lock_held_by_ancestor()",
    "eda_fixer::default_project_lock_root()",
    '"fix:rollback"',
    'eda_fixer::set_process_environment(',
    '"EDA_FIXER_PROJECT_LOCK_HELD", "1"',
):
    assert marker in FIX, marker

rollback_start = FIX.index("int rollback_run(const Arguments& args)")
rollback_body = FIX[rollback_start:]
assert (
    rollback_body.index("project_lock->acquire();")
    < rollback_body.index('run_tool(\n        "snapshot"')
), "rollback must lock before snapshot restore/compare"

print("CLI project lock contract tests passed")
