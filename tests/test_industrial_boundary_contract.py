#!/usr/bin/env python3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STUDIO = (ROOT / "web" / "studio.html").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")
BOUNDARY = (ROOT / "INDUSTRIAL_BOUNDARIES.md").read_text(encoding="utf-8")


for marker in (
    "L3",
    "L2",
    "L1",
    "HIGH_LOW_VOLTAGE_CLEARANCE",
    "禁止自动放行",
    "禁止打样",
    "非认证签核",
    "认证规则",
    "工程筛查",
    "启发式建议",
):
    assert marker in BOUNDARY, f"missing boundary marker: {marker}"

for marker in (
    "禁止自动放行",
    "非认证签核",
    "二维铜边筛查",
    "不等同于认证",
):
    assert marker in STUDIO, f"missing Studio safety boundary: {marker}"

assert "禁止打样" not in STUDIO, "Studio must not show an unqualified sign-off claim"
assert "不能自动修改或直接打样" not in STUDIO

for marker in (
    "规则成熟度",
    "禁止自动放行",
    "不等同于认证",
    "INDUSTRIAL_BOUNDARIES.md",
):
    assert marker in README, f"missing README boundary marker: {marker}"

print("industrial boundary contract tests passed")
