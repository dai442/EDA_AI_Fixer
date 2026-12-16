#!/usr/bin/env python3
from pathlib import Path

root = Path(__file__).resolve().parents[1]
text = (root / "web/index.html").read_text(encoding="utf-8")

required = [
    "MULTIPLE_OUTPUT_DRIVERS: \"多输出驱动冲突\"",
    "PULL_DIRECTION_CONFLICT: \"上拉与下拉配置冲突\"",
    "VIA_CLEARANCE_CONFLICT: \"不同网络过孔间距不足\"",
    "HIGH_LOW_VOLTAGE_CLEARANCE: \"强电与弱电安全间距不足\"",
    "强电与弱电安全间距不足，禁止打样",
    "violationCount: \"违规对象对数\"",
    "worstObjectPairs: \"最危险对象对（Top-N）\"",
    "layerMode: \"图层比较模式\"",
    "padCornerRound: \"矩形焊盘圆角比例\"",
    "padSides: \"正多边形焊盘边数\"",
    "arcAngleDeg: \"铜弧角度（度）\"",
    "pourRingCount: \"覆铜边界环数量\"",
    "pourBoundaryPointCount: \"覆铜边界采样点数\"",
    "geometryQuality: \"几何近似方式\"",
    "strokeWidthMil: \"网格线宽（密耳）\"",
    "gridFill: \"是否网格覆铜\"",
    'id="securityButton"',
    ">安全统计</button>",
    "async function getSecurityAux()",
    "PrimitiveFill 铜层填充数",
    "DFM_VIA_IN_PAD: \"盘中孔工艺提示\"",
    "POWER_TRACE_TOO_NARROW: \"供电主干线过细\"",
    "PCB_DECOUPLING_TOO_FAR: \"去耦电容距离芯片过远\"",
    "DFM_BLIND_VIA: \"盲埋孔工艺成本提示\"",
    "function localizedKey(key)",
    "eda-csrf-token",
    'X-EDA-CSRF-Token',
    'id="runsRoot" value="runs" readonly',
    'credentials: "same-origin"',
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
    "USB 差分接口",
    "工程元件属性",
    "CAN 总线差分接口",
    "差分时钟接口",
    "建议审查重点",
    "生成 AI 决策",
    "图元重叠",
    "搜索位号、网络、问题类型、规则、证据或意图",
    "AI 电气决策",
    "仅生成候选方案和风险排序",
    "确认并执行所选方案",
    "记录人工决定",
    "当前选择：",
    "已加载上下文",
    "AI 使用的上下文证据",
    "仍缺少的上下文",
    "生成只读 Agent 计划",
    "尚未生成只读 Agent 计划",
    "只读计划，不会修改工程",
    "缺少 AI 决策",
    "当前筛选的只读计划",
    "补齐缺失 AI 决策",
    "执行复盘",
    "尚未生成执行复盘",
    "自动重试",
    "阶段判断",
    "重试判断",
    "无需重试（本次执行成功）",
    "安全策略",
    "复盘证据",
    "建议下一步",
    "仍需补充的信息",
    "视觉复核",
    "支持检测结论",
    "视觉观察",
    "视觉疑点",
    "视觉模型仅作为第二证据",
]

for value in required:
    assert value in text, f"missing localization marker: {value}"


category_decl = text.find("const categoryLabels = {")
category_assign = text.find("Object.assign(categoryLabels")
assert category_decl >= 0, "categoryLabels declaration missing"
assert category_assign < 0 or category_decl < category_assign, \
    "categoryLabels used before declaration"

evidence_decl = text.index("const evidenceLabels = {")
evidence_assign = text.index("Object.assign(evidenceLabels")
assert evidence_decl < evidence_assign, "evidenceLabels assigned before declaration"

print("web localization tests passed")
