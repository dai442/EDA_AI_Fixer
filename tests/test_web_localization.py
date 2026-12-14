#!/usr/bin/env python3
from pathlib import Path

root = Path(__file__).resolve().parents[1]
text = (root / "web/index.html").read_text(encoding="utf-8")

required = [
    "MULTIPLE_OUTPUT_DRIVERS: \"多输出驱动冲突\"",
    "PULL_DIRECTION_CONFLICT: \"上拉与下拉配置冲突\"",
    "VIA_CLEARANCE_CONFLICT: \"不同网络过孔间距不足\"",
    "DFM_VIA_IN_PAD: \"盘中孔工艺提示\"",
    "POWER_TRACE_TOO_NARROW: \"供电主干线过细\"",
    "PCB_DECOUPLING_TOO_FAR: \"去耦电容距离芯片过远\"",
    "DFM_BLIND_VIA: \"盲埋孔工艺成本提示\"",
    "function localizedKey(key)",
    "Object.assign(evidenceLabels",
    "仅检测（只读）",
    "DFM 诊断合计（含下方分项）",
    "个焊盘组",
    "未解析占位符",
    "推定设计意图",
    "意图置信度",
    "接地散热或载流通孔阵列",
    "含地参考电容（去耦/储能/滤波）",
    "盘中孔形态",
    "焊盘归属",
    "器件焊盘",
    "未归属焊盘",
    "电容接地回流过孔阵列",
    "有源器件接地散热过孔阵列",
    "连接器电源载流阵列",
    "高频本地去耦",
    "储能或瞬态支撑去耦",
    "电源入口缺少去耦或储能",
]

for value in required:
    assert value in text, f"missing localization marker: {value}"

evidence_decl = text.index("const evidenceLabels = {")
evidence_assign = text.index("Object.assign(evidenceLabels")
assert evidence_decl < evidence_assign, "evidenceLabels assigned before declaration"

print("web localization tests passed")
