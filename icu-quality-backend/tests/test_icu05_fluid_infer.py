# -*- coding: utf-8 -*-
"""
ICU-05 补液完成四态测试（阶段C）。
不写 MongoDB；不改变 K1/K2/SHOCK_RULE。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from scoring.bundle_engine import (
    classify_fluid_completion,
    judge_bundle_finish_v3,
    judge_C1_map_trigger,
    judge_C2_lactate_trigger,
    judge_C3_1h_fluid,
    judge_C3_3h_fluid,
)

T0 = datetime(2026, 10, 1, 12, 0, 0)


class TestC1C2C3Unchanged:
    def test_c1_map_boundary(self):
        assert judge_C1_map_trigger(69) is True
        assert judge_C1_map_trigger(70) is False
        assert judge_C1_map_trigger(None) is None

    def test_c2_lactate_boundary(self):
        assert judge_C2_lactate_trigger(4.0) is True
        assert judge_C2_lactate_trigger(3.9) is False
        assert judge_C2_lactate_trigger(None) is None

    def test_c3_1h_and_3h(self):
        assert judge_C3_1h_fluid(True) is True
        assert judge_C3_1h_fluid(False) is False
        assert judge_C3_1h_fluid(None) is None
        assert judge_C3_3h_fluid(1500) is True
        assert judge_C3_3h_fluid(1499) is False
        assert judge_C3_3h_fluid(None) is None


class TestFluidFourStates:
    def test_actual_completed(self):
        assert classify_fluid_completion(False, False, True, True) == "ACTUAL_COMPLETED"
        assert classify_fluid_completion(True, False, True, True) == "ACTUAL_COMPLETED"
        # 双正常但 C3 实际达标 → ACTUAL 优先
        assert classify_fluid_completion(False, False, True, True) == "ACTUAL_COMPLETED"

    def test_inferred_when_c3_not_met_but_both_normal(self):
        # 双正常推定，即使无液体记录
        assert classify_fluid_completion(False, False, False, True) == "INFERRED_COMPLETED"

    def test_not_completed_when_triggered_and_c3_false(self):
        assert classify_fluid_completion(True, False, False, False) == "NOT_COMPLETED"
        assert classify_fluid_completion(False, True, False, False) == "NOT_COMPLETED"

    def test_undetermined_when_c1_or_c2_none(self):
        assert classify_fluid_completion(None, False, False, None) == "UNDETERMINED"
        assert classify_fluid_completion(False, None, False, None) == "UNDETERMINED"
        assert classify_fluid_completion(None, None, None, None) == "UNDETERMINED"

    def test_lactate_missing_not_treated_as_normal(self):
        # c2=None 不能触发推定
        assert classify_fluid_completion(False, None, False, None) == "UNDETERMINED"

    def test_map_missing_not_treated_as_normal(self):
        assert classify_fluid_completion(None, False, False, None) == "UNDETERMINED"

    def test_map_70_normal_c1_false(self):
        # 与 C1 边界一致：70 → c1 False
        assert judge_C1_map_trigger(70) is False
        assert classify_fluid_completion(False, False, False, True) == "INFERRED_COMPLETED"

    def test_lactate_4_abnormal_c2_true(self):
        assert judge_C2_lactate_trigger(4) is True
        assert classify_fluid_completion(False, True, False, False) == "NOT_COMPLETED"

    def test_lactate_below_4_map_above_70_inferred(self):
        assert classify_fluid_completion(False, False, False, True) == "INFERRED_COMPLETED"

    def test_finish_actual(self):
        r = judge_bundle_finish_v3(
            True, True, False, False, True,
            lactate_max=1.2, map_min=85, window="1h", t0=T0,
        )
        assert r["step3"] is True
        assert r["fluid_completion"] == "ACTUAL_COMPLETED"
        assert r["finish"] is True
        assert r["actual_fluid_evidence"] is True
        assert r["inferred_by_normal_vitals"] is False

    def test_finish_inferred(self):
        r = judge_bundle_finish_v3(
            True, True, False, False, False,
            lactate_max=1.8, map_min=82,
            lactate_time=T0 + timedelta(minutes=10),
            map_time=T0 + timedelta(minutes=15),
            window="1h", t0=T0, window_end=T0 + timedelta(hours=1),
        )
        assert r["step3"] is True
        assert r["fluid_completion"] == "INFERRED_COMPLETED"
        assert r["inferred_by_normal_vitals"] is True
        assert r["lactate_value"] == 1.8
        assert r["map_value"] == 82
        assert r["map_source"] == "param_nibp_m"
        assert r["lactate_normal_threshold"] == 4
        assert r["map_normal_threshold"] == 70
        assert r["same_icu_stay"] is True
        # 不产生 drugExe 字段
        assert "drugExe" not in r
        assert r.get("actual_fluid_evidence") is False

    def test_finish_not_completed(self):
        r = judge_bundle_finish_v3(
            True, True, True, False, False,
            lactate_max=5.0, map_min=60, window="1h", t0=T0,
        )
        assert r["step3"] is False
        assert r["fluid_completion"] == "NOT_COMPLETED"
        assert r["finish"] is False

    def test_finish_undetermined(self):
        r = judge_bundle_finish_v3(
            True, True, None, False, None,
            lactate_max=None, map_min=None, window="1h", t0=T0,
        )
        assert r["step3"] is None
        assert r["fluid_completion"] == "UNDETERMINED"
        assert r["finish"] is None

    def test_step3_mapping_unchanged(self):
        # ACTUAL/INFERRED → step3 True；NOT → False；UNDETERMINED → None
        assert judge_bundle_finish_v3(True, True, False, False, True)["step3"] is True
        assert judge_bundle_finish_v3(True, True, False, False, False)["step3"] is True
        assert judge_bundle_finish_v3(True, True, True, False, False)["step3"] is False
        assert judge_bundle_finish_v3(True, True, None, False, None)["step3"] is None

    def test_inference_does_not_change_k1_semantics(self):
        # K1 仍由 judge_K1_lactate 独立判定，这里仅确认双正常推定不写 k1
        from scoring.bundle_engine import judge_K1_lactate
        assert judge_K1_lactate(1.5) is False
        assert judge_K1_lactate(2.5) is True
        assert judge_K1_lactate(None) is None
        r = judge_bundle_finish_v3(True, True, False, False, False,
                                  lactate_max=1.5, map_min=80, t0=T0, window="1h")
        assert "k1" not in r

    def test_out_of_window_time_marks_same_stay_false(self):
        r = judge_bundle_finish_v3(
            True, True, False, False, False,
            lactate_max=1.5, map_min=80,
            lactate_time=T0 - timedelta(days=3),
            map_time=T0 + timedelta(minutes=5),
            window="1h", t0=T0, window_end=T0 + timedelta(hours=1),
        )
        assert r["fluid_completion"] == "INFERRED_COMPLETED"
        assert r["same_icu_stay"] is False

    def test_no_fake_fluid_ml_on_inferred(self):
        r = judge_bundle_finish_v3(
            True, True, False, False, False,
            lactate_max=1.0, map_min=90, window="3h", t0=T0,
        )
        assert r["fluid_completion"] == "INFERRED_COMPLETED"
        assert r.get("fluid_ml") is None
