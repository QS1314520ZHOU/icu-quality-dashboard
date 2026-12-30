# -*- coding: utf-8 -*-
"""严格正式状态单元测试（阶段D）。"""
from __future__ import annotations

from scoring.formal_status import (
    classify_formal_status,
    summarize_formal_status,
    formal_denominator_patients,
    FORMAL_INCLUDED,
    FORMAL_PENDING,
    FORMAL_EXCLUDED,
    FORMAL_UNKNOWN,
)


def _p(**kw):
    base = {
        "candidate_status": None,
        "candidate_pathways": [],
        "v3": {"diagnosis_selection": {"diagnosis_matched": True}},
        "excluded": False,
    }
    base.update(kw)
    return base


class TestFormalStatus:
    def test_included_high(self):
        st, r = classify_formal_status(_p(candidate_status="high_probability"))
        assert st == FORMAL_INCLUDED

    def test_included_probable(self):
        st, _ = classify_formal_status(_p(candidate_status="probable"))
        assert st == FORMAL_INCLUDED

    def test_pending_review(self):
        st, r = classify_formal_status(_p(candidate_status="pending_review"))
        assert st == FORMAL_PENDING
        assert "pending_review" in r

    def test_excluded_not_candidate(self):
        st, r = classify_formal_status(_p(candidate_status="not_candidate"))
        assert st == FORMAL_EXCLUDED
        assert "not_candidate" in r

    def test_manual_exclusion_priority(self):
        st, r = classify_formal_status(
            _p(candidate_status="high_probability", excluded=True)
        )
        assert st == FORMAL_EXCLUDED
        assert "manual_exclusion" in r

    def test_unknown_missing_status(self):
        st, r = classify_formal_status(_p(candidate_status=None, v3={}, t0=None))
        assert st == FORMAL_UNKNOWN

    def test_unknown_unrecognized(self):
        st, r = classify_formal_status(_p(candidate_status="weird_status"))
        assert st == FORMAL_UNKNOWN
        assert any("unrecognized" in x for x in r)

    def test_unknown_not_default_included(self):
        # 不能把未知状态算进分母
        pats = [
            _p(candidate_status="weird"),
            _p(candidate_status=None),
            _p(candidate_status="high_probability"),
        ]
        den = formal_denominator_patients(pats)
        assert len(den) == 1

    def test_diagnosis_conflict_pending(self):
        st, r = classify_formal_status(
            _p(
                candidate_status="high_probability",
                v3={
                    "diagnosis_selection": {"diagnosis_matched": True},
                    "gate": {"diagnosis_conflict": True},
                },
            )
        )
        assert st == FORMAL_PENDING
        assert "diagnosis_conflict" in r

    def test_no_infection_diagnosis_excluded(self):
        """硬门槛：无阳性感染诊断一律不进分母。"""
        st, r = classify_formal_status(
            _p(
                candidate_status="high_probability",
                v3={"diagnosis_selection": {"diagnosis_matched": False}},
            )
        )
        assert st == FORMAL_EXCLUDED
        assert "no_infection_diagnosis" in r

    def test_no_history_excluded_by_hard_gate(self):
        st, r = classify_formal_status(
            _p(
                candidate_status="high_probability",
                v3={"diagnosis_selection": {"diagnosis_status": "no_history"}},
            )
        )
        assert st == FORMAL_EXCLUDED
        assert "no_infection_diagnosis" in r

    def test_included_requires_infection_dx_on_top_level(self):
        st, _ = classify_formal_status(
            _p(candidate_status="high_probability", diagnosis_matched=True, v3={})
        )
        assert st == FORMAL_INCLUDED

    def test_no_history_insufficient_still_pending_path(self):
        # 无 history 且候选为 pending → 仍 pending，不是 EXCLUDED
        st, _ = classify_formal_status(
            _p(
                candidate_status="pending_review",
                v3={"diagnosis_selection": {"diagnosis_status": "no_history"}},
            )
        )
        assert st == FORMAL_PENDING

    def test_engine_error_pending(self):
        st, r = classify_formal_status(
            _p(candidate_status="pending_review", candidate_pathways=["engine_error"])
        )
        # engine_error 优先
        assert st == FORMAL_PENDING
        assert "engine_error" in r

    def test_summary_counts(self):
        pats = [
            _p(candidate_status="high_probability"),
            _p(candidate_status="high_probability"),
            _p(candidate_status="pending_review"),
            _p(candidate_status="pending_review"),
            _p(candidate_status="pending_review"),
            _p(candidate_status="not_candidate"),
            _p(candidate_status="weird"),
        ]
        s = summarize_formal_status(pats)
        assert s["formal_included_count"] == 2
        assert s["formal_pending_count"] == 3
        assert s["formal_excluded_count"] == 1
        assert s["formal_unknown_count"] == 1

    def test_summary_counts_no_infection_dx(self):
        pats = [
            _p(
                candidate_status="high_probability",
                v3={"diagnosis_selection": {"diagnosis_matched": False}},
            ),
            _p(candidate_status="high_probability"),
        ]
        s = summarize_formal_status(pats)
        assert s["formal_included_count"] == 1
        assert s["no_infection_diagnosis_count"] == 1

    def test_den_equals_included_only(self):
        pats = [
            _p(candidate_status="high_probability"),
            _p(candidate_status="pending_review"),
            _p(candidate_status="not_candidate"),
            _p(candidate_status=None),
        ]
        assert len(formal_denominator_patients(pats)) == 1
        s = summarize_formal_status(pats)
        assert s["formal_included_count"] == 1
        assert s["formal_pending_count"] == 1
