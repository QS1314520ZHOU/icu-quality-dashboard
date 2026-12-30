"""
脓毒性休克候选提取引擎（ICU-05 进分母整套判定，与 sepsis 定版对齐）。

判定（config/candidate_rules.derive_candidate_status 唯一实现）:
  诊断入口分层（明确休克=高度可能入口 / 脓毒症=较可能入口 /
  部位感染只待复核 / 否定·待排·既往不算入口 / 冲突待复核）
  + 休克信号（升压药，或乳酸≥2 且 MAP≤65）
  + 感染证据 I1/I2/I3 任一且 I1 为硬门槛
  + 器官功能障碍至少一项
  → high_probability / probable 进正式分母（人工排除后），
    pending_review 单独统计不进分母，not_candidate 不纳入。

quality 更细规则保留: 升压药状态 unknown 不作电子确认、作复核信号;
SOFA-2≥2 可作器官障碍来源（补充发现只到 pending，不越过诊断入口）。
"""
from __future__ import annotations

import logging
from typing import List, Optional

from config.candidate_rules import (
    CANDIDATE_RULE_VERSION,
    LACTATE_HIGH_THRESHOLD,
    MAP_LOW_THRESHOLD,
    classify_candidate,
    determine_clinical_confirmation,
    diagnosis_entry,
    infection_diagnosis_clue,
    shock_signal,
)

logger = logging.getLogger(__name__)


def _tri_any(values):
    """三态 OR: 任一 True→True; 全部 False→False; 其余→None。"""
    vals = list(values)
    if any(v is True for v in vals):
        return True
    if vals and all(v is False for v in vals):
        return False
    return None


def extract_candidate(
    diagnosis_text: Optional[str] = None,
    infection_evidence: Optional[dict] = None,
    has_vasopressor_wide: bool = False,
    has_vasopressor_strict: bool = False,
    vasopressor_status: Optional[str] = None,
    lactate_value: Optional[float] = None,
    map_value: Optional[float] = None,
    sofa2_result: Optional[dict] = None,
    classic_sofa_result: Optional[dict] = None,
    has_fluid_resuscitation: Optional[bool] = None,
    s1_s4_signals: Optional[dict] = None,
    has_advanced_support: bool = False,
    source: str = "unknown",
    *,
    v3_result: Optional[dict] = None,
    clinical_layer: Optional[dict] = None,
) -> dict:
    """
    单患者候选提取。

    支持两种调用方式:
    1. 直接传入各参数 (用于测试和精细控制)
    2. 传入 v3_result + clinical_layer (用于 summary.py 集成)

    Returns:
        is_septic_shock_candidate / candidate_status
        (high_probability|probable|pending_review|not_candidate) /
        candidate_pathways / candidate_reasons / reason_code /
        diagnosis_entry {tier, conflict} / shock_signal (三态) /
        supporting/missing/conflicting_evidence / infection_evidence /
        organ_dysfunction_evidence / shock_evidence /
        clinical_confirmation_status / sofa2_* / rule_version 等。
    """
    # ---- 适配器: 从 v3_result 提取参数 ----
    if v3_result is not None:
        if infection_evidence is None:
            i1 = v3_result.get("i1")
            if i1 is None:
                i1 = (v3_result.get("infection_evidence") or {}).get("i1")
            i2 = v3_result.get("i2")
            if i2 is None:
                i2 = (v3_result.get("infection_evidence") or {}).get("i2")
            i3 = v3_result.get("i3")
            if i3 is None:
                i3 = (v3_result.get("infection_evidence") or {}).get("i3")
            infection_evidence = {"i1": i1, "i2": i2, "i3": i3}

        if not has_vasopressor_wide:
            k2_val = v3_result.get("k2")
            if k2_val is not None:
                has_vasopressor_wide = bool(k2_val)
            else:
                has_vasopressor_wide = bool(v3_result.get("has_vasopressor"))
        if not has_vasopressor_strict:
            has_vasopressor_strict = bool(v3_result.get("has_vasopressor_strict"))
        if vasopressor_status is None:
            vasopressor_status = v3_result.get(
                "vasopressor_status",
                "active" if has_vasopressor_wide else "inactive")

        if lactate_value is None:
            lac = v3_result.get("lactate_initial")
            if lac is None:
                lac = v3_result.get("lactate_value")
            if lac is not None:
                lactate_value = float(lac)

        if map_value is None:
            m = v3_result.get("map_min")
            if m is None:
                m = v3_result.get("map_value")
            if m is not None:
                map_value = float(m)

        if sofa2_result is None:
            sofa_container = v3_result.get("sofa") or {}
            sofa2_result = sofa_container.get("sofa2") or v3_result.get("sofa2")
        if classic_sofa_result is None:
            sofa_container = v3_result.get("sofa") or {}
            classic_sofa_result = (
                sofa_container.get("classic") or v3_result.get("classic"))

        if s1_s4_signals is None:
            s1_s4_signals = {}
            for i in range(1, 5):
                key = f"s{i}"
                val = v3_result.get(key)
                if val is not None:
                    s1_s4_signals[key] = val

        if has_fluid_resuscitation is None:
            has_fluid_resuscitation = v3_result.get("fluid_resuscitated")

        if diagnosis_text is None:
            diagnosis_text = v3_result.get("diagnosis_text") or ""

        if not has_advanced_support:
            has_advanced_support = v3_result.get("has_advanced_support") or False

    reasons = []
    supporting = []
    missing = []
    conflicting = []

    # ---- 升压药三态: active=True / unknown=None（复核信号）/ 其余按 wide ----
    if vasopressor_status == "unknown":
        vasopressor = None
        missing.append("升压药状态未知 (无动作记录)，需人工复核")
    elif vasopressor_status == "active" or has_vasopressor_wide:
        vasopressor = True
        supporting.append("评估时点有升压药使用 (active)")
    else:
        vasopressor = False

    # ---- 诊断入口分层（条款级，否定/待排/既往不算入口） ----
    entry = diagnosis_entry(diagnosis_text or "")
    tier = entry["tier"]
    conflict = entry["conflict"]
    has_septic_shock_diagnosis = tier == "explicit_shock"
    has_sepsis_only_diagnosis = tier == "sepsis"
    has_diagnosis = tier in ("explicit_shock", "sepsis")
    diagnosis_details = {
        "text": diagnosis_text or "",
        "tier": tier,
        "conflict": conflict,
        "matched_keywords": entry["matched_keywords"],
        "is_septic_shock": has_septic_shock_diagnosis,
        "is_sepsis_only": has_sepsis_only_diagnosis,
    }
    if has_diagnosis:
        supporting.append(
            "诊断入口: " + ("明确休克诊断" if has_septic_shock_diagnosis
                            else "脓毒症诊断（须叠加休克信号）"))
        reasons.append("通道A: 诊断入口")
    elif tier == "site_infection":
        supporting.append("部位感染诊断（单独不够进分母，只待复核）")
    if conflict:
        conflicting.append("诊断冲突: 正向休克/脓毒症诊断被否定条款推翻，待复核不进分母")

    # ---- 感染证据 I1/I2/I3 三态; I1 缺失时由诊断文本补判 ----
    if infection_evidence is None:
        infection_evidence = {}
    i1 = infection_evidence.get("i1")
    i2 = infection_evidence.get("i2")
    i3 = infection_evidence.get("i3")
    if i1 is None and diagnosis_text:
        i1 = infection_diagnosis_clue(diagnosis_text)
    has_infection = _tri_any([i1, i2, i3])
    if has_infection is None:
        # 调用方只给 has_infection 汇总值时沿用（i1 仍未知，硬门槛不放行）
        has_infection = infection_evidence.get("has_infection")
    if i1 is True:
        supporting.append("I1 诊断有感染依据")
    elif i1 is not True:
        missing.append("I1 诊断感染依据未确认（进正式分母硬门槛）")
    if has_infection is not True:
        missing.append("感染证据 I1/I2/I3 未确认")

    # ---- 乳酸 ≥2 / MAP ≤65 三态 ----
    lactate_high = None
    lactate_status = "missing"
    if lactate_value is not None:
        lactate_high = lactate_value >= LACTATE_HIGH_THRESHOLD
        if lactate_high:
            lactate_status = "met"
            supporting.append(
                f"乳酸 {lactate_value:.1f} mmol/L ≥ {LACTATE_HIGH_THRESHOLD:g}")
        else:
            lactate_status = "measured_not_met"
    else:
        missing.append("乳酸数据缺失")

    map_low = None
    if map_value is not None:
        map_low = map_value <= MAP_LOW_THRESHOLD
        if map_low:
            supporting.append(f"MAP {map_value:.0f} mmHg ≤ {MAP_LOW_THRESHOLD}")
    else:
        missing.append("MAP 数据缺失")

    # ---- SOFA ----
    sofa2_score = None
    sofa2_status = "insufficient"
    sofa2_components = {}
    sofa2_completeness = 0.0
    if sofa2_result:
        sofa2_score = sofa2_result.get("sofa2_score")
        sofa2_status = sofa2_result.get("result_status", "insufficient")
        sofa2_components = sofa2_result.get("components", {}) or {}
        sofa2_completeness = sofa2_result.get("completeness", 0.0)
    classic_score = None
    if classic_sofa_result:
        classic_score = classic_sofa_result.get("sofa_score")

    # ---- 器官功能障碍三态: S1-S4 / SOFA-2≥2 / MAP≤65(S3) / 升压药(S4) ----
    organ_evidence = {}
    organ_signals = []
    if s1_s4_signals:
        for key in ("s1", "s2", "s3", "s4"):
            if key in s1_s4_signals:
                val = s1_s4_signals[key]
                organ_signals.append(val)
                if val is True:
                    organ_evidence[key] = True
                    supporting.append(f"器官信号 {key}")
    # 直接调用未给 s3/s4 时由 MAP/升压药补 S3/S4（与 bundle_engine 同义）
    if not s1_s4_signals or "s3" not in s1_s4_signals:
        organ_signals.append(map_low)
        if map_low is True:
            organ_evidence["s3"] = True
    if not s1_s4_signals or "s4" not in s1_s4_signals:
        organ_signals.append(vasopressor)
        if vasopressor is True:
            organ_evidence["s4"] = True

    sofa2_organ = None
    if sofa2_score is not None:
        sofa2_organ = sofa2_score >= 2
        if sofa2_organ:
            organ_evidence["sofa2_current_ge2"] = True
            supporting.append(f"SOFA-2 当前评分 {sofa2_score} >= 2")
    if sofa2_status == "partial":
        valid_scores = [v for v in sofa2_components.values() if v is not None]
        lower_bound = sum(valid_scores) if valid_scores else 0
        if lower_bound >= 2:
            sofa2_organ = True
            organ_evidence["sofa2_partial_lower_bound_ge2"] = True
            supporting.append(f"SOFA-2 部分评分下限 {lower_bound} >= 2")
        missing.append(f"SOFA-2 部分评分 ({len(valid_scores)}/6 系统有值)")
    if sofa2_organ is not None:
        organ_signals.append(sofa2_organ)

    organ = _tri_any(organ_signals)
    has_organ_dysfunction = organ is True
    if organ is not True:
        missing.append("未检测到器官功能障碍信号" if organ is False
                       else "器官功能障碍证据未知")

    # ---- 休克信号: 升压药，或乳酸≥2 且 MAP≤65 ----
    shock = shock_signal(vasopressor, lactate_high, map_low)
    shock_evidence = {}
    if vasopressor is True:
        shock_evidence["vasopressor_active"] = True
    if lactate_high is True:
        shock_evidence["lactate_ge_2"] = True
    if map_low is True:
        shock_evidence["map_le_65"] = True
    if shock is True:
        shock_evidence["shock_signal"] = True
        supporting.append("休克信号成立（升压药，或乳酸≥2 且 MAP≤65）")
    elif shock is None:
        shock_evidence["shock_signal_unknown"] = True
        missing.append("休克信号未知（升压药/乳酸/MAP 证据不全）")
    else:
        missing.append("无休克信号（未用升压药，且非乳酸≥2+MAP≤65）")

    # 复核信号: 任一休克方向证据（单腿阳性/升压药未知/器官+感染）
    has_review_signal = bool(
        vasopressor is None
        or lactate_high is True
        or map_low is True
        or (organ is True and has_infection is True)
    )

    candidate_status, reason_code = classify_candidate(
        diagnosis_tier=tier,
        diagnosis_conflict=conflict,
        shock=shock,
        organ=organ,
        infection=has_infection,
        i1=i1,
        has_review_signal=has_review_signal,
    )

    # ---- 通道标签（证据标签，不再决定分级; 非候选不挂通道） ----
    pathways = []
    if candidate_status != "not_candidate":
        if has_diagnosis:
            pathways.append("diagnosis")
        if has_infection is True and vasopressor is True and lactate_high is True:
            pathways.append("strong_shock")
        if has_infection is True and organ is True and shock is True:
            pathways.append("composite")
    if sofa2_organ is True and candidate_status == "pending_review":
        pathways.append("sofa2_supplement")
        reasons.append("SOFA-2 补充发现")
    if candidate_status == "pending_review" and not pathways:
        pathways.append("pending_incomplete")
    elif candidate_status == "pending_review" and reason_code == "INSUFFICIENT_EVIDENCE":
        pathways.append("pending_incomplete")
    for pathway in pathways:
        if pathway != "pending_incomplete":
            reasons.append(f"通道: {pathway}")
    if reason_code:
        reasons.append(f"判定原因: {reason_code}")

    # ---- 临床确认状态（更细规则: 基线/容量/SOFA 完整性） ----
    baseline_sofa2 = None
    baseline_known = False
    delta_sofa2 = None
    baseline_status = "unknown"
    assumption_applied = False
    if sofa2_result:
        baseline_sofa2 = sofa2_result.get("baseline_sofa2")
        if baseline_sofa2 is not None:
            baseline_known = True
            baseline_status = "measured"
            if sofa2_score is not None:
                delta_sofa2 = sofa2_score - baseline_sofa2
    if sofa2_status == "partial" and not baseline_known:
        assumption_applied = True

    clinical_confirmation = determine_clinical_confirmation(
        candidate_status=candidate_status,
        has_acute_organ_dysfunction=organ,
        baseline_known=baseline_known,
        delta_sofa2=delta_sofa2,
        sofa2_result_status=sofa2_status,
        volume_assessed=has_fluid_resuscitation,
        lactate_gt_2=lactate_high,
        map_below_65_observed=map_low,
        vasopressor_active=vasopressor is True,
        shock=shock,
    )

    return {
        "is_septic_shock_candidate": candidate_status != "not_candidate",
        "candidate_status": candidate_status,
        "candidate_pathways": pathways,
        "candidate_reasons": reasons,
        "reason_code": reason_code,
        "diagnosis_entry": entry,
        "diagnosis_tier": tier,
        "diagnosis_conflict": conflict,
        "shock_signal": shock,
        "confirmed_shock_signal": shock is True,
        "review_shock_signal": shock is True or vasopressor is None,
        "supporting_evidence": supporting,
        "missing_evidence": missing,
        "conflicting_evidence": conflicting,
        "infection_evidence": {
            "has_infection": has_infection,
            "i1": i1, "i2": i2, "i3": i3,
            "diagnosis_details": diagnosis_details,
        },
        "has_infection": has_infection,
        "i1": i1,
        "organ_dysfunction_evidence": organ_evidence,
        "has_organ_dysfunction": organ,
        "shock_evidence": shock_evidence,
        "clinical_confirmation_status": clinical_confirmation,
        "sofa2_current": sofa2_score,
        "sofa2_baseline": baseline_sofa2,
        "delta_sofa2": delta_sofa2,
        "sofa2_status": sofa2_status,
        "sofa2_completeness": sofa2_completeness,
        "classic_sofa_current": classic_score,
        "baseline_status": baseline_status,
        "assumption_applied": assumption_applied,
        "has_advanced_support": has_advanced_support,
        "lactate_value": lactate_value,
        "lactate_status": lactate_status,
        "lactate_high": lactate_high,
        "map_value": map_value,
        "map_low": map_low,
        "has_vasopressor": vasopressor is True,
        "vasopressor": vasopressor,
        "vasopressor_status": vasopressor_status,
        "has_septic_shock_diagnosis": has_septic_shock_diagnosis,
        "has_sepsis_only_diagnosis": has_sepsis_only_diagnosis,
        "rule_version": CANDIDATE_RULE_VERSION,
        "source": source,
    }


def compute_candidate_statistics(candidates: List[dict]) -> dict:
    """
    从候选列表计算统计数据。

    不变量:
        evaluated = raw_candidates + not_candidates + unknown_status
        raw_candidates = high_probability + probable + pending_review
        final_candidates = raw_candidates - excluded_candidates
    """
    evaluated = len(candidates)
    high_prob = sum(1 for c in candidates if c.get("candidate_status") == "high_probability")
    probable = sum(1 for c in candidates if c.get("candidate_status") == "probable")
    pending = sum(1 for c in candidates if c.get("candidate_status") == "pending_review")
    not_candidate = sum(1 for c in candidates if c.get("candidate_status") == "not_candidate")
    # 状态缺失/未知单列，不得默认 not_candidate
    unknown_status = evaluated - high_prob - probable - pending - not_candidate
    excluded = sum(1 for c in candidates
                   if c.get("excluded") is True
                   and c.get("candidate_status") in (
                       "high_probability", "probable", "pending_review"))

    raw_candidates = high_prob + probable + pending
    final_candidates = raw_candidates - excluded

    assert evaluated == raw_candidates + not_candidate + unknown_status
    assert final_candidates >= 0

    sources = {}
    for c in candidates:
        for pathway in c.get("candidate_pathways", []) or []:
            sources[pathway] = sources.get(pathway, 0) + 1

    return {
        "evaluated_event_count": evaluated,
        "raw_candidate_count": raw_candidates,
        "high_probability_count": high_prob,
        "probable_count": probable,
        "pending_review_count": pending,
        "not_candidate_count": not_candidate,
        "unknown_status_count": unknown_status,
        "excluded_candidate_count": excluded,
        "final_candidate_count": final_candidates,
        "source_breakdown": sources,
        "rule_version": CANDIDATE_RULE_VERSION,
    }
