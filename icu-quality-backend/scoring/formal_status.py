# -*- coding: utf-8 -*-
"""
ICU-05 正式状态分类（严格口径）。

正式分母 = count(INCLUDED)
PENDING_REVIEW / EXCLUDED / UNKNOWN 均不计入正式分母。

状态语义（任务书阶段 D）：
- INCLUDED:        明确符合正式纳入条件（含阳性感染诊断硬门槛）
- EXCLUDED:        明确不符合正式纳入条件（含人工排除、not_candidate、无感染诊断）
- PENDING_REVIEW:  证据不足 / 诊断冲突 / 无法判断
- UNKNOWN:         状态缺失、异常、无法识别 —— 不得默认纳入

硬门槛：无阳性感染诊断（diagnosis_matched≠True）一律 EXCLUDED，不进正式分母。
no_history 仅表示 diagnosisHistoryList 缺失，同样不进分母。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

FORMAL_INCLUDED = "INCLUDED"
FORMAL_PENDING = "PENDING_REVIEW"
FORMAL_EXCLUDED = "EXCLUDED"
FORMAL_UNKNOWN = "UNKNOWN"

FORMAL_STATUSES = (
    FORMAL_INCLUDED,
    FORMAL_PENDING,
    FORMAL_EXCLUDED,
    FORMAL_UNKNOWN,
)

# 与 candidate_rules 一致的明确纳入候选状态
_INCLUDED_CAND = ("high_probability", "probable")


def has_infection_diagnosis(patient: Any) -> bool:
    """硬门槛：前五条诊断中须有阳性感染诊断（diagnosis_matched=True）。

    查找位置：patient / v3 / v3.gate / v3.diagnosis_selection / diagnosis_selection。
    缺失、no_history、仅否定、未命中关键词 → False（不进正式分母）。
    """
    if not isinstance(patient, dict):
        return False
    v3 = patient.get("v3") if isinstance(patient.get("v3"), dict) else {}
    gate = v3.get("gate") if isinstance(v3.get("gate"), dict) else {}
    sel = v3.get("diagnosis_selection") if isinstance(v3.get("diagnosis_selection"), dict) else {}
    top_sel = patient.get("diagnosis_selection") if isinstance(patient.get("diagnosis_selection"), dict) else {}
    for src in (patient, v3, gate, sel, top_sel):
        if src.get("diagnosis_matched") is True:
            return True
    return False


def _gate_or_v3(v3: dict) -> dict:
    if not isinstance(v3, dict):
        return {}
    return v3.get("gate") or v3


def classify_formal_status(patient: Dict[str, Any]) -> Tuple[str, List[str]]:
    """
    将单例患者映射为正式状态。

    返回 (status, reasons)；不修改 patient。
    """
    if not isinstance(patient, dict):
        return FORMAL_UNKNOWN, ["not_a_dict"]

    reasons: List[str] = []

    # 1) 人工排除最优先
    if patient.get("excluded") is True:
        return FORMAL_EXCLUDED, ["manual_exclusion"]

    v3 = patient.get("v3") if isinstance(patient.get("v3"), dict) else {}
    cand_info = patient.get("candidate_info") if isinstance(patient.get("candidate_info"), dict) else {}
    cand = patient.get("candidate_status")
    if cand is None:
        cand = cand_info.get("candidate_status")
    if cand is None:
        cand = v3.get("candidate_status")

    pathways = (
        patient.get("candidate_pathways")
        or cand_info.get("candidate_pathways")
        or v3.get("candidate_pathways")
        or []
    )
    if isinstance(pathways, str):
        pathways = [pathways]

    # 2) 引擎异常 → 待复核（不是 UNKNOWN，也不是 EXCLUDED）
    if "engine_error" in pathways:
        return FORMAL_PENDING, ["engine_error"]

    # 3) 状态完全缺失
    if cand is None:
        # 完全没有 v3/候选信息
        if not v3 and not cand_info and not patient.get("t0"):
            return FORMAL_UNKNOWN, ["missing_v3_and_candidate"]
        return FORMAL_UNKNOWN, ["missing_candidate_status"]

    cand = str(cand).strip()

    # 4) 未识别状态 → UNKNOWN（禁止默认纳入）
    if cand not in (
        "high_probability",
        "probable",
        "pending_review",
        "not_candidate",
        "insufficient",
    ):
        return FORMAL_UNKNOWN, [f"unrecognized_status:{cand}"]

    # 5) 诊断冲突 → 待复核（即使候选为 high/probable）
    gate = _gate_or_v3(v3)
    sel = v3.get("diagnosis_selection") if isinstance(v3.get("diagnosis_selection"), dict) else {}
    conflict = bool(
        patient.get("diagnosis_conflict")
        or gate.get("diagnosis_conflict")
        or sel.get("diagnosis_conflict")
    )
    if conflict:
        reasons.append("diagnosis_conflict")

    # 6) 明确状态映射
    if cand == "pending_review" or cand == "insufficient":
        reasons.append(cand)
        return FORMAL_PENDING, reasons

    if cand == "not_candidate":
        reasons.append("not_candidate")
        return FORMAL_EXCLUDED, reasons

    # high_probability / probable
    if conflict:
        # 冲突优先：不直接 INCLUDED
        return FORMAL_PENDING, reasons or ["diagnosis_conflict"]

    # 硬门槛：无阳性感染诊断一律不进正式分母
    if not has_infection_diagnosis(patient):
        reasons.append("no_infection_diagnosis")
        return FORMAL_EXCLUDED, reasons

    reasons.append(f"candidate_{cand}")
    # no_history 仅附注；有阳性感染诊断时仍可 INCLUDED
    status_meta = sel.get("diagnosis_status")
    if status_meta == "no_history":
        reasons.append("no_history_flag_only")
    return FORMAL_INCLUDED, reasons


def summarize_formal_status(patients: List[Dict[str, Any]]) -> Dict[str, Any]:
    """批量统计；返回计数与逐例状态列表（不含 PII 字段）。"""
    counts = {
        "formal_included_count": 0,
        "formal_pending_count": 0,
        "formal_excluded_count": 0,
        "formal_unknown_count": 0,
        "no_history_count": 0,
        "manual_excluded_count": 0,
        "diagnosis_conflict_count": 0,
        "no_infection_diagnosis_count": 0,
    }
    per_patient = []
    for p in patients or []:
        status, reasons = classify_formal_status(p)
        if status == FORMAL_INCLUDED:
            counts["formal_included_count"] += 1
        elif status == FORMAL_PENDING:
            counts["formal_pending_count"] += 1
        elif status == FORMAL_EXCLUDED:
            counts["formal_excluded_count"] += 1
        else:
            counts["formal_unknown_count"] += 1
        if "no_history_flag_only" in reasons or "NO_HISTORY" in reasons:
            counts["no_history_count"] += 1
        if "manual_exclusion" in reasons:
            counts["manual_excluded_count"] += 1
        if "diagnosis_conflict" in reasons:
            counts["diagnosis_conflict_count"] += 1
        if "no_infection_diagnosis" in reasons:
            counts["no_infection_diagnosis_count"] += 1
        per_patient.append({"status": status, "reasons": reasons})
    return {**counts, "per_patient": per_patient}


def formal_denominator_patients(patients: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """仅 INCLUDED。"""
    out = []
    for p in patients or []:
        st, _ = classify_formal_status(p)
        if st == FORMAL_INCLUDED:
            out.append(p)
    return out


def annotate_formal_status(patient: Dict[str, Any]) -> Dict[str, Any]:
    """就地写入 formal_status / formal_reasons（供明细 API）。"""
    st, reasons = classify_formal_status(patient)
    patient["formal_status"] = st
    patient["formal_reasons"] = reasons
    return patient
