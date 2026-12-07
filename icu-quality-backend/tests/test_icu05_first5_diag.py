# -*- coding: utf-8 -*-
"""
ICU-05 前五条诊断门控测试（阶段C）。
仅使用 mock/内存数据，不写 MongoDB。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from scoring.bundle_engine import (
    select_first_n_diagnoses,
    judge_I1_infection_diag,
    take_first_n_diagnoses,
)

ADM = datetime(2026, 9, 30, 8, 0, 0)
T0 = datetime(2026, 10, 1, 12, 0, 0)


def _dx(text: str, t: datetime, idx_editor="test"):
    return {"diagnosis": text, "time": t, "editor": idx_editor}


def _hist(texts):
    # 均在 admission 之后、T0 之前（含等于 T0 的最后一条由调用方控制）
    base = T0 - timedelta(hours=len(texts))
    return [_dx(t, base + timedelta(hours=i)) for i, t in enumerate(texts)]


class TestFirstFiveDiagnosis:
    def test_first_five_infection_positive(self):
        sel = select_first_n_diagnoses(
            _hist(["意识障碍", "肺部感染", "休克", "肾功能不全", "呼吸衰竭"]), ADM, T0
        )
        assert sel["diagnosis_used_count"] == 5
        assert sel["diagnosis_matched"] is True
        assert sel["diagnosis_source"] == "diagnosisHistoryList"
        assert sel["diagnosis_match_limit"] == 5

    def test_sixth_infection_ignored(self):
        sel = select_first_n_diagnoses(
            _hist(["高血压", "糖尿病", "冠心病", "脑梗死", "骨折", "感染性休克"]),
            ADM, T0,
        )
        assert sel["diagnosis_used_count"] == 5
        used = [u["diagnosis"] for u in sel["diagnosis_used"]]
        assert "感染性休克" not in used
        # 前五无感染关键词 → I1 不因第六条通过
        assert sel["diagnosis_matched"] is False
        assert judge_I1_infection_diag(None, diagnosis_selection=sel) is False

    def test_seventh_infection_ignored(self):
        texts = ["高血压", "糖尿病", "冠心病", "脑梗死", "骨折", "肾结石", "肺炎"]
        sel = select_first_n_diagnoses(_hist(texts), ADM, T0)
        assert sel["diagnosis_matched"] is False

    def test_only_three_history(self):
        sel = select_first_n_diagnoses(_hist(["高血压", "肺炎", "糖尿病"]), ADM, T0)
        assert sel["diagnosis_used_count"] == 3
        assert sel["diagnosis_matched"] is True

    def test_clinical_not_used_to_pad(self):
        # 结构化路径只吃 history；无 history → no_history，不用 clinical 补
        sel = select_first_n_diagnoses([], ADM, T0)
        assert sel["diagnosis_matched"] is False
        assert sel["diagnosis_status"] == "no_history"

    def test_admission_dx_not_in_selection(self):
        # admissionDiagnosis 不进入 select_first_n_diagnoses
        sel = select_first_n_diagnoses(_hist(["高血压"]), ADM, T0)
        assert all(
            "肺部感染" not in u["diagnosis"] for u in sel.get("diagnosis_used", [])
        )

    def test_discharged_not_participant(self):
        sel = select_first_n_diagnoses(_hist(["高血压"]), ADM, T0)
        assert sel["diagnosis_source"] == "diagnosisHistoryList"

    def test_time_before_admission_excluded(self):
        sel = select_first_n_diagnoses(
            [_dx("肺炎", ADM - timedelta(days=2))], ADM, T0
        )
        assert sel["diagnosis_matched"] is False
        assert sel["diagnosis_used_count"] == 0
        assert any("TIME_BEFORE_ADMISSION" in r for r in sel["diagnosis_exclusion_reasons"])

    def test_time_after_t0_excluded(self):
        sel = select_first_n_diagnoses(
            [_dx("肺炎", T0 + timedelta(hours=2))], ADM, T0
        )
        assert sel["diagnosis_matched"] is False
        assert any("TIME_AFTER_T0" in r for r in sel["diagnosis_exclusion_reasons"])

    def test_time_equals_t0_allowed(self):
        sel = select_first_n_diagnoses([_dx("肺炎", T0)], ADM, T0)
        assert sel["diagnosis_matched"] is True

    def test_missing_time_invalid(self):
        sel = select_first_n_diagnoses(
            [{"diagnosis": "肺炎", "time": None, "editor": "x"}], ADM, T0
        )
        assert sel["diagnosis_matched"] is False
        assert any("INVALID_TIME" in r for r in sel["diagnosis_exclusion_reasons"])

    def test_missing_admission_no_fallback(self):
        sel = select_first_n_diagnoses([_dx("肺炎", T0)], None, T0)
        assert sel["diagnosis_matched"] is False
        assert sel["diagnosis_status"] == "missing_admission_time"

    def test_missing_t0_no_all_history(self):
        sel = select_first_n_diagnoses([_dx("肺炎", T0)], ADM, None)
        assert sel["diagnosis_matched"] is False
        assert sel["diagnosis_status"] == "missing_t0"

    def test_exclude_sepsis_not_positive(self):
        sel = select_first_n_diagnoses([_dx("排除脓毒症", T0 - timedelta(hours=1))], ADM, T0)
        assert sel["diagnosis_matched"] is False

    def test_pending_sepsis_not_confirmed_positive(self):
        sel = select_first_n_diagnoses([_dx("脓毒症待排", T0 - timedelta(hours=1))], ADM, T0)
        assert sel["diagnosis_matched"] is False

    def test_denied_dm_with_pneumonia_keeps_pneumonia(self):
        sel = select_first_n_diagnoses(
            [_dx("否认糖尿病，肺部感染", T0 - timedelta(hours=1))], ADM, T0
        )
        assert sel["diagnosis_matched"] is True

    def test_positive_negative_conflict_flagged(self):
        sel = select_first_n_diagnoses(
            [
                _dx("肺部感染", T0 - timedelta(hours=3)),
                _dx("排除感染性休克", T0 - timedelta(hours=1)),
            ],
            ADM, T0,
        )
        assert sel["diagnosis_matched"] is True
        assert sel["diagnosis_conflict"] is True

    def test_same_time_deterministic_order(self):
        h = [
            _dx("肺炎", T0 - timedelta(hours=1)),
            _dx("脓毒症", T0 - timedelta(hours=1)),
        ]
        a = select_first_n_diagnoses(h, ADM, T0)
        b = select_first_n_diagnoses(list(h), ADM, T0)
        assert a["diagnosis_used"] == b["diagnosis_used"]
        # 原 index 次级排序：先放入的肺炎在前
        assert a["diagnosis_used"][0]["diagnosis"] == "肺炎"

    def test_sixth_change_does_not_affect_gate(self):
        texts5 = ["高血压", "糖尿病", "冠心病", "脑梗死", "骨折"]
        a = select_first_n_diagnoses(_hist(texts5), ADM, T0)
        b = select_first_n_diagnoses(_hist(texts5 + ["肺炎"]), ADM, T0)
        assert a["diagnosis_matched"] == b["diagnosis_matched"] is False

    def test_legacy_string_path_negation(self):
        # 遗留字符串路径也做单句极性
        assert judge_I1_infection_diag("排除脓毒症") is False
        assert judge_I1_infection_diag("肺部感染") is True
        assert take_first_n_diagnoses("a|b|c|d|e|f|g") == "a | b | c | d | e"

    def test_i1_uses_selection_not_raw_text(self):
        # selection 未命中时，即便 diagnosis_text 含感染词也不因 selection 路径误开
        sel = select_first_n_diagnoses(_hist(["高血压", "糖尿病"]), ADM, T0)
        assert judge_I1_infection_diag("脓毒症", diagnosis_selection=sel) is False
