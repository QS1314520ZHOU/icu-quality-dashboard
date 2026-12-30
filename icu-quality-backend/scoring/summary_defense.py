"""预聚合汇总行出口防御（M3/M4/M16，纯函数不连库）。

审计实测源表缺陷（icu_monthly_summary ICU-05，153 行）：
- 脏 dept_code 汇总行 57 行（占位串「配置时认真选择正确的科室」
  混入逗号拼接键），科室归属不可信；
- 零分母违规行 8 行（denominator=0 & value=0 & data_available=true），
  不可评估被写成 0%；
- formal_* 严格分项仅 9 行、无 ruleVersion 字段的历史行 144 行，
  无法证实分母已排除 pending_review。

防御口径（不改 ICU-05 严格分母定版）：
- 分母为 0/缺失、data_available=false 时 value=None、status=unknown，
  不把不可评估显 0%；
- ICU-05 行脏 dept_code、无严格分项（denominatorComplete 非 True
  或 strictDenominator 缺失）、无 ruleVersion 时抑制完成率，
  denominatorComplete=False 并明示 rateStatus/dataQualityIssues；
- 分项须自洽: strictDenominator = formalCompleted + formalIncomplete
  + unknownCompletion（未知完成进分母不进分子），且 rawDenominator
  （若有）= strict + pendingReview + notEvaluable + dataMissing；
  旧口径行（未知完成未进分母/分项缺失）不自洽 → 抑制，须重建预聚合；
- 原始 numerator/denominator 保留区隔展示，不与正式分母混同；
- 合法多科室汇总键为逗号拼接干净编码，逐 token 校验。
"""
from __future__ import annotations

import re

_PLACEHOLDER_MARKERS = (
    "配置时认真选择", "请选择", "占位", "placeholder", "待配置", "未配置科室",
)
_DEPT_CODE_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

ICU05_CODES = frozenset({"ICU-05-1h", "ICU-05-3h", "ICU-05-6h"})


def is_dirty_dept_code(value) -> bool:
    """占位串或任一逗号 token 非编码形态即脏；空值不判脏（另行缺失）。"""
    if not isinstance(value, str):
        return False
    raw = value.strip()
    if not raw:
        return False
    if any(marker in raw for marker in _PLACEHOLDER_MARKERS):
        return True
    return any(not _DEPT_CODE_TOKEN.match(token.strip())
               for token in raw.split(","))


def clean_dept_codes(values) -> list:
    """过滤脏科室编码、去重保序；全脏返回空（调用方明示未知，不兜底猜测）。"""
    seen = set()
    out = []
    for value in values or []:
        if not isinstance(value, str):
            continue
        code = value.strip()
        if not code or is_dirty_dept_code(code) or code in seen:
            continue
        seen.add(code)
        out.append(code)
    return out


def _strict_breakdown_consistent(row: dict) -> bool:
    """严格分项自洽: strict = 完成 + 未完成 + 未知完成（缺一即不自洽）。

    rawDenominator 若存在还须 = strict + pending + notEvaluable
    + dataMissing（四项齐全时才校验，缺项由 denominatorComplete 把关）。
    """
    strict = row.get("strictDenominator")
    parts = [row.get(k) for k in
             ("formalCompleted", "formalIncomplete", "unknownCompletion")]
    if not isinstance(strict, (int, float)) or any(
            not isinstance(v, (int, float)) for v in parts):
        return False
    if strict != sum(parts):
        return False
    raw = row.get("rawDenominator")
    if raw is not None:
        rest = [row.get(k) for k in
                ("pendingReview", "notEvaluable", "dataMissing")]
        if all(isinstance(v, (int, float)) for v in rest):
            return raw == strict + sum(rest)
    return True


def defend_summary_row(row: dict) -> dict:
    """对预聚合行做出口防御，返回副本（不改原行）。

    适用于列表/趋势/汇总出口：value 抑制、status 置 unknown，
    ICU-05 补 denominatorComplete/rateStatus/dataQualityIssues。
    """
    defended = dict(row or {})
    code = defended.get("indicator") or defended.get("code") or ""
    denominator = defended.get("denominator")
    value = defended.get("value")
    issues = list(defended.get("dataQualityIssues") or [])

    dirty_dept = is_dirty_dept_code(defended.get("dept_code"))
    if dirty_dept:
        issues.append(
            "dept_code 为占位/脏科室串，科室归属不可信，该行不计入正式统计"
        )
    zero_violation = (
        denominator == 0 and value is not None
        and defended.get("data_available") is True
    )
    if zero_violation:
        issues.append(
            "源表违规行：denominator=0 且 value 已写数值、"
            "data_available=true，不可评估被写成完成率，已抑制"
        )
    if defended.get("data_available") is False and value is not None:
        issues.append("data_available=false 仍带完成率数值，已抑制")

    suppress = False
    rate_status = defended.get("rateStatus")
    if denominator in (None, 0) or defended.get("numerator") is None:
        suppress = True
        if denominator == 0:
            rate_status = "not_evaluable_zero_denominator"
    if defended.get("data_available") is False:
        suppress = True
        rate_status = rate_status or "data_quality_violation"
    if dirty_dept:
        suppress = True
        rate_status = "data_quality_violation"

    if code in ICU05_CODES:
        has_strict = (
            defended.get("denominatorComplete") is True
            and defended.get("strictDenominator") is not None
        )
        if not has_strict:
            suppress = True
            defended["denominatorComplete"] = False
            if rate_status not in (
                "not_evaluable_zero_denominator", "data_quality_violation",
            ):
                rate_status = "incomplete_breakdown"
            issues.append(
                "无 formal_* 严格分项或分项不全，无法证实分母已排除 "
                "pending_review，抑制完成率（须严格分母版重建预聚合）"
            )
        elif not defended.get("ruleVersion"):
            suppress = True
            defended["denominatorComplete"] = False
            if rate_status != "data_quality_violation":
                rate_status = "incomplete_breakdown"
            issues.append("无 ruleVersion，完成率不可追溯，抑制")
        elif defended.get("strictDenominator") == 0:
            suppress = True
            rate_status = "not_evaluable_zero_denominator"
        elif (
            defended.get("numerator") != defended.get("formalCompleted")
            or defended.get("denominator") != defended.get("strictDenominator")
            or not _strict_breakdown_consistent(defended)
            or defended.get("formalRate") is None
            or (
                isinstance(value, (int, float))
                and isinstance(defended.get("formalRate"), (int, float))
                and abs(value - defended["formalRate"]) > 0.11
            )
        ):
            # shadow/历史行可能 strict 分项齐全但 headline
            # numerator/denominator/value 仍是含 pending 的旧口径；
            # 两套数字不一致时抑制完成率，禁止混用。
            suppress = True
            defended["denominatorComplete"] = False
            if rate_status != "data_quality_violation":
                rate_status = "incomplete_breakdown"
            issues.append(
                "numerator/denominator/value 与严格分项不一致或分项不自洽"
                "（strict 须=完成+未完成+未知完成，疑旧口径），抑制完成率"
            )
        if suppress:
            defended["formalRate"] = None
        if rate_status:
            defended["rateStatus"] = rate_status

    if suppress:
        defended["value"] = None
        if "status" in defended or code:
            defended["status"] = "unknown"
    if issues:
        defended["dataQualityIssues"] = list(dict.fromkeys(issues))
    return defended
