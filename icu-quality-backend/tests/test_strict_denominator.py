"""ICU-05 严格口径正式分母测试（TEST 合成数据，不连真实库）。

定版口径：无阳性感染诊断不进正式分母；pending_review 不进正式分母、
单独统计、不混入完成率；正式分母只含已确认纳入
（high_probability/probable）且有感染诊断、完成状态可判定者；
分母为 0 或分项不全时完成率 None（不可评估/抑制），不返回 0.0。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scoring.strict_denominator import compute_strict_denominator


def _pat(status, finish=True, key=None, infection_dx=True, **extra):
    p = {"candidate_status": status, "bundle_finish": finish}
    if key:
        p["exclusion_key"] = key
    if infection_dx:
        p["diagnosis_matched"] = True
    else:
        p["diagnosis_matched"] = False
    p.update(extra)
    return p


def test_pending_not_in_denominator_and_counted_separately():
    r = compute_strict_denominator([
        _pat("high_probability", True),
        _pat("probable", False),
        _pat("pending_review", True),   # pending 已完成也不进分子分母
        _pat("pending_review", False),
        _pat("not_candidate", True),
    ], rule_version="TEST-v1")
    assert r["strictDenominator"] == 2
    assert r["formalCompleted"] == 1
    assert r["formalIncomplete"] == 1
    assert r["pendingReview"] == 2
    assert r["notCandidateCount"] == 1
    assert r["rawDenominator"] == 4  # 严格2 + pending2，不含 not_candidate
    assert r["formalRate"] == 50.0
    assert r["denominatorComplete"] is True
    assert r["rateStatus"] == "ok"
    assert r["ruleVersion"] == "TEST-v1"


def test_completed_and_incomplete_both_in_denominator():
    r = compute_strict_denominator([
        _pat("high_probability", True),
        _pat("high_probability", True),
        _pat("probable", False),
    ])
    assert r["strictDenominator"] == 3
    assert r["formalCompleted"] + r["formalIncomplete"] == 3
    assert r["formalRate"] == 66.7


def test_zero_denominator_rate_is_none_not_zero():
    r = compute_strict_denominator([
        _pat("pending_review", True),
        _pat("not_candidate", False),
    ])
    assert r["strictDenominator"] == 0
    assert r["pendingReview"] == 1
    assert r["formalRate"] is None
    assert r["rateStatus"] == "not_evaluable_zero_denominator"
    assert r["denominatorComplete"] is True


def test_empty_pool():
    r = compute_strict_denominator([])
    assert r["strictDenominator"] == 0
    assert r["rawDenominator"] == 0
    assert r["formalRate"] is None
    assert r["evaluatedCount"] == 0


def test_no_infection_diagnosis_excluded_from_denominator():
    """硬门槛：无阳性感染诊断一律不进分母，单独计数。"""
    r = compute_strict_denominator([
        _pat("high_probability", True, infection_dx=True),
        _pat("high_probability", True, infection_dx=False),
        _pat("probable", False, infection_dx=False),
        _pat("pending_review", True, infection_dx=False),  # pending 仍单独计
        _pat("not_candidate", True, infection_dx=False),
    ], rule_version="TEST-dx")
    assert r["strictDenominator"] == 1
    assert r["formalCompleted"] == 1
    assert r["noInfectionDiagnosis"] == 2  # 两例 confirmed 无感染诊断
    assert r["pendingReview"] == 1
    assert r["notCandidateCount"] == 1
    # 无感染诊断不进 rawDenominator（有意排除）
    assert r["rawDenominator"] == 2  # strict1 + pending1
    assert r["formalRate"] == 100.0
    assert r["denominatorComplete"] is True
    assert r["no_infection_diagnosis"] == 2


def test_unknown_completion_not_evaluable_and_suppresses_rate():
    r = compute_strict_denominator([
        _pat("high_probability", True),
        _pat("probable", None),  # 完成状态未知：不进分母、不按未完成
    ])
    assert r["strictDenominator"] == 1
    assert r["formalIncomplete"] == 0
    assert r["unknownCompletion"] == 1
    assert r["notEvaluable"] == 1
    assert r["denominatorComplete"] is False
    assert r["formalRate"] is None
    assert r["rateStatus"] == "incomplete_breakdown"


def test_missing_and_unknown_status_separate():
    r = compute_strict_denominator([
        _pat("high_probability", True),
        {"bundle_finish": True},                 # 状态缺失
        _pat("undetermined", False),             # 未知状态
    ])
    assert r["strictDenominator"] == 1
    assert r["dataMissing"] == 1
    assert r["notEvaluable"] == 1
    assert r["rawDenominator"] == 3
    assert r["denominatorComplete"] is False
    assert r["formalRate"] is None


def test_engine_error_marks_incomplete():
    r = compute_strict_denominator([
        _pat("pending_review", False,
             candidate_info={"error_code": "CANDIDATE_INFO_MISSING"}),
        _pat("probable", True),
    ])
    assert r["pendingReview"] == 1
    assert r["denominatorComplete"] is False
    assert r["formalRate"] is None


def test_snake_case_dual_write_and_legacy_shape():
    r = compute_strict_denominator([_pat("probable", True)], rule_version="TEST-v2")
    assert r["strict_denominator"] == r["strictDenominator"] == 1
    assert r["pending_review"] == r["pendingReview"] == 0
    assert r["rule_version"] == r["ruleVersion"] == "TEST-v2"
    assert r["denominator_complete"] is True


def test_finish_from_v3_bundle_window():
    patients = [{
        "candidate_status": "high_probability",
        "diagnosis_matched": True,
        "v3": {"bundle_1h": {"finish": True}, "bundle_3h": {"finish": False}},
    }]
    assert compute_strict_denominator(patients, hour="1h")["formalCompleted"] == 1
    assert compute_strict_denominator(patients, hour="3h")["formalIncomplete"] == 1


# ============================================================
# summary._compute_icu05 集成（mock 取数与人工排除，不连真实库）
# ============================================================

def _summary_patient(key, status, finish, infection_dx=True):
    return {
        "exclusion_key": key,
        "candidate_status": status,
        "candidate_info": {"candidate_status": status},
        "clinical_confirmation_status": "insufficient",
        "diagnosis_matched": infection_dx,
        "v3": {
            "candidate_info": {"candidate_status": status},
            "diagnosis_selection": {"diagnosis_matched": infection_dx},
            "bundle_1h": {"finish": finish},
            "bundle_3h": {"finish": finish},
            "bundle_6h": {"finish": finish},
            "sofa": {"data_complete": True},
        },
    }


def test_compute_icu05_strict_after_manual_exclusion(monkeypatch):
    import summary

    patients = [
        _summary_patient("K1", "high_probability", True),
        _summary_patient("K2", "probable", False),
        _summary_patient("K3", "pending_review", True),
        _summary_patient("K4", "pending_review", False),
        _summary_patient("K5", "probable", True),  # 人工排除
        _summary_patient("K6", "not_candidate", True),
    ]
    fake_data = {
        "den_patients": patients,
        "h1_patients": [patients[0], patients[2], patients[4]],
        "h3_patients": [], "h6_patients": [],
        "shadow_h1_patients": [], "shadow_h3_patients": [],
        "shadow_h6_patients": [],
    }
    monkeypatch.setattr(summary, "get_bundle_data_v2",
                        lambda dc, s, e: fake_data)
    monkeypatch.setattr(summary, "_get_excluded_keys",
                        lambda code, dc, period: {"K5"})

    r = summary._compute_icu05(["TEST"], "2026-01-01", "2026-01-31", "1h")

    # 严格口径：分母只含排除后 high/probable（K1,K2），pending 单列
    assert r["strictDenominator"] == 2
    assert r["formalCompleted"] == 1
    assert r["formalIncomplete"] == 1
    assert r["pendingReview"] == 2
    assert r["rawDenominator"] == 4
    assert r["denominatorComplete"] is True
    assert r["formalRate"] == 50.0
    assert r["ruleVersion"]
    # 旧字段兼容且含义已切严格口径（active 模式）
    assert r["den"] == 2
    assert r["num"] == 1
    assert r["val"] == 50.0
    # 旧诊断计数仍为人工排除前口径，保留兼容
    assert r["pending_review_count"] == 2
    assert r["probable_count"] == 2


def test_compute_icu05_zero_strict_denominator_val_none(monkeypatch):
    import summary

    patients = [
        _summary_patient("K1", "pending_review", True),
        _summary_patient("K2", "not_candidate", False),
    ]
    fake_data = {
        "den_patients": patients,
        "h1_patients": [patients[0]],
        "h3_patients": [], "h6_patients": [],
        "shadow_h1_patients": [], "shadow_h3_patients": [],
        "shadow_h6_patients": [],
    }
    monkeypatch.setattr(summary, "get_bundle_data_v2",
                        lambda dc, s, e: fake_data)
    monkeypatch.setattr(summary, "_get_excluded_keys",
                        lambda code, dc, period: set())

    r = summary._compute_icu05(["TEST"], "2026-01-01", "2026-01-31", "1h")
    assert r["strictDenominator"] == 0
    assert r["pendingReview"] == 1
    assert r["formalRate"] is None
    assert r["val"] is None  # 不返回 0.0 冒充完成率
    assert r["rateStatus"] == "not_evaluable_zero_denominator"
