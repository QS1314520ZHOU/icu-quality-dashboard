"""M3/M4/M16 预聚合出口防御测试（合成 fixture，不连真实库）。

fixture 按审计聚合数字构造：ICU-05 源表 153 行中脏 dept_code 57 行、
零分母违规 8 行、formal_* 仅 9 行、无 ruleVersion 历史行。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scoring.summary_defense import (
    clean_dept_codes, defend_summary_row, is_dirty_dept_code,
)


def _icu05_row(**over):
    row = {
        "indicator": "ICU-05-1h", "period": "2026-10",
        "dept_code": "3439,2927",
        "numerator": 1, "denominator": 177, "value": 0.6,
        "data_available": True, "candidate_mode": "active",
        "pending_review_count": 687,
    }
    row.update(over)
    return row


def _strict_row(**over):
    row = _icu05_row(
        numerator=7, denominator=10, value=70.0,
        strictDenominator=10, formalCompleted=7, formalIncomplete=2,
        unknownCompletion=1,
        pendingReview=4, notEvaluable=2, dataMissing=1,
        rawDenominator=17, denominatorComplete=True,
        formalRate=70.0, rateStatus="ok", ruleVersion="TEST-v1",
    )
    row.update(over)
    return row


def test_dirty_dept_code_detection():
    assert is_dirty_dept_code("3439,2927") is False
    assert is_dirty_dept_code("JJL000282") is False
    assert is_dirty_dept_code("配置时认真选择正确的科室,3439,2927") is True
    assert is_dirty_dept_code("配置时认真选择正确的科室") is True
    assert is_dirty_dept_code("") is False
    assert is_dirty_dept_code(None) is False
    assert clean_dept_codes(
        ["3439", "配置时认真选择正确的科室", "3439", "2927", None]
    ) == ["3439", "2927"]
    assert clean_dept_codes(["配置时认真选择正确的科室"]) == []


def test_dirty_dept_row_suppressed_not_counted():
    defended = defend_summary_row(_strict_row(
        dept_code="配置时认真选择正确的科室,3439,2927",
    ))
    assert defended["value"] is None
    assert defended["formalRate"] is None
    assert defended["rateStatus"] == "data_quality_violation"
    assert any("dept_code" in i for i in defended["dataQualityIssues"])
    # 原始计数保留区隔，不与正式分母混同
    assert defended["denominator"] == 10
    assert defended["strictDenominator"] == 10


def test_zero_denominator_violation_not_zero_percent():
    # 审计 8 行违规形态：denominator=0 & value=0 & data_available=true
    defended = defend_summary_row(_icu05_row(
        period="2025-09", numerator=0, denominator=0, value=0,
        data_available=True,
    ))
    assert defended["value"] is None
    assert defended["rateStatus"] == "not_evaluable_zero_denominator"
    assert defended["denominatorComplete"] is False
    assert any("违规行" in i for i in defended["dataQualityIssues"])


def test_no_formal_breakdown_suppressed():
    # 144/153 历史行形态：无 formal_*、无 ruleVersion
    defended = defend_summary_row(_icu05_row())
    assert defended["value"] is None
    assert defended["denominatorComplete"] is False
    assert defended["rateStatus"] == "incomplete_breakdown"
    assert any("formal_*" in i for i in defended["dataQualityIssues"])
    # pending 单列计数保留，不进分母
    assert defended["pending_review_count"] == 687


def test_strict_complete_with_rule_version_passes():
    defended = defend_summary_row(_strict_row())
    assert defended["value"] == 70.0
    assert defended["formalRate"] == 70.0
    assert defended["rateStatus"] == "ok"
    assert defended["denominatorComplete"] is True
    assert "dataQualityIssues" not in defended


def test_strict_complete_without_rule_version_suppressed():
    defended = defend_summary_row(_strict_row(ruleVersion=None))
    assert defended["value"] is None
    assert defended["formalRate"] is None
    assert defended["denominatorComplete"] is False
    assert defended["rateStatus"] == "incomplete_breakdown"
    assert any("ruleVersion" in i for i in defended["dataQualityIssues"])


def test_strict_zero_denominator_not_evaluable():
    defended = defend_summary_row(_strict_row(
        numerator=0, denominator=0, value=0,
        strictDenominator=0, formalCompleted=0, formalIncomplete=0,
        unknownCompletion=0,
        formalRate=None, rateStatus="not_evaluable_zero_denominator",
    ))
    assert defended["value"] is None
    assert defended["rateStatus"] == "not_evaluable_zero_denominator"
    assert defended["pendingReview"] == 4


def test_incomplete_breakdown_suppressed():
    defended = defend_summary_row(_strict_row(
        denominatorComplete=False, formalRate=None,
        rateStatus="incomplete_breakdown",
    ))
    assert defended["value"] is None
    assert defended["rateStatus"] == "incomplete_breakdown"


def test_data_available_false_suppressed():
    defended = defend_summary_row(_strict_row(data_available=False))
    assert defended["value"] is None
    assert any("data_available" in i for i in defended["dataQualityIssues"])


def test_non_icu05_zero_denominator_not_zero():
    defended = defend_summary_row({
        "indicator": "ICU-06", "dept_code": "3439",
        "numerator": 0, "denominator": 0, "value": 0,
        "data_available": True,
    })
    assert defended["value"] is None
    assert defended["status"] == "unknown"


def test_non_icu05_normal_row_unchanged():
    row = {
        "indicator": "ICU-06", "dept_code": "3439",
        "numerator": 9, "denominator": 10, "value": 90.0,
        "data_available": True,
    }
    defended = defend_summary_row(row)
    assert defended["value"] == 90.0
    assert "dataQualityIssues" not in defended
    assert row["value"] == 90.0  # 不改原行
