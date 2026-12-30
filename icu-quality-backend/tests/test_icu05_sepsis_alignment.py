"""ICU-05 整套判定与 sepsis 定版对齐测试（合成数据，不连真实库）。

定版口径:
1. 诊断入口分层: 明确休克=高度可能入口; 脓毒症须叠加休克信号=较可能;
   部位感染单独只待复核; 否定/待排/既往不算入口; 冲突待复核不进分母。
2. 休克信号 = 用升压药，或（乳酸≥2 且 MAP≤65），不是 K1∧K2。
3. 感染 I1/I2/I3 任一，且 I1 为进正式分母硬门槛。
4. 器官功能障碍至少一项。
5. 正式分母 = 高度/较可能（人工排除后），pending 不进分母；
   完成情况未知进分母不进分子，unknownCompletion 单列。
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.candidate_rules import diagnosis_entry, infection_diagnosis_clue
from scoring.candidate_engine import extract_candidate
from scoring.strict_denominator import compute_strict_denominator


def _full(**over):
    """全套证据齐全的基线: 脓毒症 + 升压药 + 乳酸4.6 + MAP58 + I1。"""
    kw = dict(
        diagnosis_text="肺炎|脓毒症",
        infection_evidence={"i1": True, "i2": True, "i3": False},
        has_vasopressor_wide=True,
        vasopressor_status="active",
        lactate_value=4.6,
        map_value=58,
    )
    kw.update(over)
    return extract_candidate(**kw)


# ---- 1. 诊断入口分层 ----

def test_explicit_shock_diagnosis_is_high_probability():
    r = _full(diagnosis_text="感染性休克")
    assert r["diagnosis_tier"] == "explicit_shock"
    assert r["candidate_status"] == "high_probability"
    assert r["reason_code"] is None


def test_sepsis_diagnosis_with_shock_signal_is_probable():
    r = _full()
    assert r["diagnosis_tier"] == "sepsis"
    assert r["candidate_status"] == "probable"


def test_sepsis_without_shock_signal_not_candidate():
    r = _full(has_vasopressor_wide=False, vasopressor_status="inactive",
              lactate_value=1.2, map_value=78,
              s1_s4_signals={"s1": False, "s2": True, "s3": False, "s4": False})
    assert r["shock_signal"] is False
    assert r["candidate_status"] == "not_candidate"
    assert r["reason_code"] == "NO_SHOCK_SIGNAL"


def test_explicit_shock_without_shock_signal_stays_out():
    r = _full(diagnosis_text="脓毒性休克",
              has_vasopressor_wide=False, vasopressor_status="inactive",
              lactate_value=1.0, map_value=80,
              s1_s4_signals={"s1": False, "s2": True, "s3": False, "s4": False})
    assert r["diagnosis_tier"] == "explicit_shock"
    assert r["candidate_status"] == "not_candidate"


def test_site_infection_alone_pending_never_denominator():
    # 休克+器官+感染全齐，部位感染入口仍只待复核
    r = _full(diagnosis_text="肺炎")
    assert r["diagnosis_tier"] == "site_infection"
    assert r["candidate_status"] == "pending_review"
    assert r["reason_code"] == "NO_DIAGNOSIS_ENTRY"


def test_negated_or_uncertain_diagnosis_not_entry():
    for text in ("排除脓毒症|肺炎", "脓毒症待排|肺炎", "既往脓毒症|肺炎"):
        r = _full(diagnosis_text=text)
        assert r["diagnosis_tier"] != "sepsis", text
        assert r["candidate_status"] == "pending_review", text


def test_diagnosis_conflict_pending():
    r = _full(diagnosis_text="感染性休克|排除感染性休克")
    assert r["diagnosis_conflict"] is True
    assert r["candidate_status"] == "pending_review"
    assert r["reason_code"] == "DIAGNOSIS_CONFLICT"
    # 脓毒症 + 否定明确休克同样冲突
    r2 = _full(diagnosis_text="脓毒症|排除感染性休克")
    assert r2["candidate_status"] == "pending_review"
    assert r2["reason_code"] == "DIAGNOSIS_CONFLICT"


def test_diagnosis_entry_clause_reading():
    assert diagnosis_entry("非感染性休克")["tier"] == "none"
    assert diagnosis_entry("septic shock")["tier"] == "explicit_shock"
    assert diagnosis_entry("septicemia")["tier"] == "sepsis"
    assert infection_diagnosis_clue("排除肺炎") is False
    assert infection_diagnosis_clue("肺炎待排") is True  # 线索≠入口
    assert infection_diagnosis_clue("既往肺炎") is False


# ---- 2. 休克信号组合与阈值 ----

def test_vasopressor_alone_is_shock_signal():
    r = _full(lactate_value=1.2, map_value=78)
    assert r["shock_signal"] is True
    assert r["candidate_status"] == "probable"


def test_lactate_with_low_map_is_shock_signal_without_vasopressor():
    r = _full(has_vasopressor_wide=False, vasopressor_status="inactive")
    assert r["shock_signal"] is True
    assert r["candidate_status"] == "probable"


def test_lactate_high_map_normal_no_vasopressor_not_shock():
    r = _full(has_vasopressor_wide=False, vasopressor_status="inactive",
              map_value=78,
              s1_s4_signals={"s1": False, "s2": True, "s3": False, "s4": False})
    assert r["shock_signal"] is False
    assert r["candidate_status"] == "not_candidate"


def test_map_65_and_lactate_2_boundaries():
    r = _full(has_vasopressor_wide=False, vasopressor_status="inactive",
              lactate_value=2.0, map_value=65)
    assert r["shock_signal"] is True
    assert r["candidate_status"] == "probable"
    r2 = _full(has_vasopressor_wide=False, vasopressor_status="inactive",
               lactate_value=2.0, map_value=66,
               s1_s4_signals={"s1": False, "s2": True, "s3": False, "s4": False})
    assert r2["shock_signal"] is False
    assert r2["candidate_status"] == "not_candidate"


def test_vasopressor_unknown_pending_not_confirmed():
    # quality 更细规则保留: 升压药 unknown 待复核，不作电子确认
    r = _full(has_vasopressor_wide=False, vasopressor_status="unknown",
              lactate_value=1.0, map_value=80)
    assert r["shock_signal"] is None
    assert r["candidate_status"] == "pending_review"


# ---- 3. 感染证据与 I1 硬门槛 ----

def test_i1_hard_gate_i2_i3_alone_pending():
    r = _full(infection_evidence={"i1": False, "i2": True, "i3": True})
    assert r["has_infection"] is True
    assert r["candidate_status"] == "pending_review"
    assert r["reason_code"] == "NO_INFECTION_EVIDENCE"


def test_no_infection_evidence_pending():
    r = _full(infection_evidence={"i1": False, "i2": False, "i3": False})
    assert r["candidate_status"] == "pending_review"
    assert r["reason_code"] == "NO_INFECTION_EVIDENCE"


def test_i1_derived_from_diagnosis_when_missing():
    r = _full(infection_evidence={"i2": False, "i3": False})
    assert r["i1"] is True
    assert r["candidate_status"] == "probable"


# ---- 4. 器官功能障碍 ----

def test_no_organ_dysfunction_not_candidate():
    r = _full(s1_s4_signals={"s1": False, "s2": False, "s3": False, "s4": False},
              sofa2_result={"sofa2_score": 0, "result_status": "complete",
                            "components": {}, "completeness": 1.0})
    assert r["has_organ_dysfunction"] is False
    assert r["candidate_status"] == "not_candidate"
    assert r["reason_code"] == "NO_ORGAN_DYSFUNCTION"


def test_organ_unknown_pending():
    r = _full(s1_s4_signals={"s1": None, "s2": None, "s3": None, "s4": None})
    assert r["has_organ_dysfunction"] is None
    assert r["candidate_status"] == "pending_review"


def test_sofa2_organ_supplement_never_bypasses_entry():
    # SOFA-2≥2 + 感染但无诊断入口/休克信号: 只待复核
    r = extract_candidate(
        diagnosis_text="肺炎",
        infection_evidence={"i1": True, "i2": False, "i3": False},
        sofa2_result={"sofa2_score": 5, "result_status": "complete",
                      "components": {}, "completeness": 1.0},
    )
    assert r["candidate_status"] == "pending_review"


# ---- 5. 正式分母分项 ----

def test_strict_denominator_unknown_completion_and_pending():
    r = compute_strict_denominator([
        {"candidate_status": "high_probability", "bundle_finish": True},
        {"candidate_status": "probable", "bundle_finish": False},
        {"candidate_status": "probable", "bundle_finish": None},
        {"candidate_status": "pending_review", "bundle_finish": True},
        {"candidate_status": "pending_review", "bundle_finish": None},
        {"candidate_status": "not_candidate", "bundle_finish": True},
    ])
    assert r["strictDenominator"] == 3
    assert r["formalCompleted"] == 1
    assert r["formalIncomplete"] == 1
    assert r["unknownCompletion"] == 1
    assert r["pendingReview"] == 2
    assert r["rawDenominator"] == 5
    assert r["formalRate"] == 33.3
    assert r["denominatorComplete"] is True


def test_report_export_denominator_not_double_count_unknown(monkeypatch):
    import db
    import main
    import report_export
    rows = [
        {"code": "ICU-05-1h", "numerator": 1, "denominator": 3,
         "denominatorComplete": True, "formalCompleted": 1,
         "formalIncomplete": 1, "strictDenominator": 3,
         "unknownCompletion": 1},
        {"code": "ICU-05-3h", "numerator": 1, "denominator": 3,
         "denominatorComplete": True, "formalCompleted": 1,
         "formalIncomplete": 1, "strictDenominator": 3,
         "unknownCompletion": 1},
        {"code": "ICU-05-6h", "numerator": 0, "denominator": 3,
         "denominatorComplete": True, "formalCompleted": 0,
         "formalIncomplete": 2, "strictDenominator": 3,
         "unknownCompletion": 1},
    ]
    report_export._VALUES_CACHE.clear()
    monkeypatch.setattr(main, "indicator_list", lambda period, unit: rows)
    monkeypatch.setattr(main, "_resolve_dept_codes", lambda unit: ["all"])
    monkeypatch.setattr(main, "_detail_cache_payload", lambda *a, **k: {})
    monkeypatch.setattr(db, "get_icu_denominator_stays", lambda *a: [])
    monkeypatch.setattr(db, "dedup_persons", lambda stays: [])
    monkeypatch.setattr(db, "get_dvt_prevention_patients", lambda *a: {})
    monkeypatch.setattr(db, "get_icu11_data", lambda *a, **k: {})
    monkeypatch.setattr(db, "iter_bed_dbs", lambda: iter(()))
    vals = report_export.compute_report_values("2026-02", "all")["values"]
    assert vals["15"] == 1
    assert vals["18"] == 3  # strict 已含未知完成，不得再 +unknownCompletion


def test_summary_defense_breakdown_consistency():
    from scoring.summary_defense import defend_summary_row
    base = {
        "indicator": "ICU-05-1h", "dept_code": "3439",
        "numerator": 1, "denominator": 3, "value": 33.3,
        "data_available": True, "denominatorComplete": True,
        "strictDenominator": 3, "formalCompleted": 1,
        "formalIncomplete": 1, "unknownCompletion": 1,
        "pendingReview": 2, "notEvaluable": 0, "dataMissing": 0,
        "rawDenominator": 5, "formalRate": 33.3, "rateStatus": "ok",
        "ruleVersion": "ICU-05 Bundle V3 / candidate 2.0.0",
    }
    ok = defend_summary_row(dict(base))
    assert ok["value"] == 33.3
    assert ok["denominatorComplete"] is True
    # 旧口径行: 未知完成未进分母 → 分项不自洽，抑制待重建
    old = defend_summary_row(dict(
        base, denominator=2, strictDenominator=2, value=50.0,
        formalRate=50.0, rawDenominator=4))
    assert old["value"] is None
    assert old["denominatorComplete"] is False


# ---- bundle_engine 门控出口 ----

def test_bundle_engine_gate_thresholds_and_entry():
    import scoring.bundle_engine as engine
    engine.set_vaso_wide_labels({"norepinephrine"})
    assert engine.judge_S3_map(65) is True
    assert engine.judge_S3_map(66) is False
    assert engine.judge_C1_map_trigger(65) is True
    assert engine.judge_C1_map_trigger(69) is False
    assert engine.judge_I1_infection_diag("排除肺炎") is False
    assert engine.judge_I1_infection_diag("肺炎") is True

    t0 = datetime(2026, 1, 1, 8)
    # 部位感染 + 休克 + 器官 + 感染: gate 待复核原因，窗口仍判定
    result = engine.judge_bundle_v3({
        "t0": t0, "diagnosis_text": "肺炎",
        "has_antibiotic": True, "has_culture": True,
        "has_vasopressor": True, "lactate_initial": 4.6, "map_min": 58,
        "w1h": {"lactate_initial": 4.6, "lactate_max": 4.6, "map_min": 58,
                "antibiotic_time": t0 + timedelta(minutes=30),
                "culture_time": t0 + timedelta(minutes=20),
                "has_fluid": True},
        "w3h": {}, "w6h": {},
    })
    assert result["gate"]["diagnosis_tier"] == "site_infection"
    assert result["gate"]["shock_signal"] is True
    assert result["gate"]["reason"] == "NO_DIAGNOSIS_ENTRY"
    assert result["bundle_1h"]["finish"] is True


def test_septic_shock_confirmed_is_shock_signal_only():
    from config.bundle_rules import septic_shock_confirmed
    assert septic_shock_confirmed({"k1": False, "k2": True, "map_min": 80})
    assert septic_shock_confirmed({"k1": True, "k2": False, "map_min": 65})
    assert not septic_shock_confirmed({"k1": True, "k2": False, "map_min": 66})
    assert not septic_shock_confirmed({"k1": False, "k2": False, "map_min": 60})
