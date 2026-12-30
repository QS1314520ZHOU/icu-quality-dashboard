"""ICU-05 严格口径正式分母（唯一分项计算处）。

已定临床决策（严格口径）：
- 无阳性感染诊断一律不进正式分母（硬门槛，单独计 noInfectionDiagnosis）；
- pending_review 不进正式分母、单独统计、不混入完成率；
- 正式分母只含已确认纳入（high_probability / probable）且完成状态
  可判定（Bundle finish 为 True/False）的病例；
- 已确认但完成状态未知（finish=None，数据缺失无法判定）不进分母、
  不按未完成处理，计入 notEvaluable 并使 denominatorComplete=False
  （分项虽已单列，但正式完成率会因排除未知完成者而失真，须抑制）；
- 未知候选状态计 notEvaluable、候选状态缺失计 dataMissing，
  两者均使 denominatorComplete=False（分类不完整，分母可能低估）；
- not_candidate 不纳入，不计入 rawDenominator；
- 无感染诊断不纳入，不计入 rawDenominator（有意排除，非数据缺失）；
- rawDenominator = 人工排除后、严格分母 + pendingReview +
  notEvaluable + dataMissing（候选相关池原始基数，含义见字段注释）；
- 正式完成率只用严格分母；分母为 0 或分项不全时 formalRate=None
  （不可评估/抑制），禁止返回 0.0 冒充完成率。

本模块只做口径分项算术，不做临床判定：候选状态与 Bundle finish
均来自上游规则引擎（candidate_engine / bundle_engine）。
输入 patients 须为人工排除后病例（调用方负责排除），每例至少含
candidate_status（或 candidate_info.candidate_status）与
bundle_finish（True/False/None；或 v3.bundle_{1h,3h,6h}.finish，
此时须传 hour）。
"""
from __future__ import annotations

from scoring.formal_status import has_infection_diagnosis

CONFIRMED_STATUSES = frozenset({"high_probability", "probable"})
PENDING_STATUSES = frozenset({"pending_review", "suspected_review", "review_required"})
EXCLUDED_STATUSES = frozenset({"not_candidate"})

# 严格口径分项字段（camelCase 为 dashboard 契约名，snake_case 双写兼容）
STRICT_FIELDS = (
    "strictDenominator", "formalCompleted", "formalIncomplete",
    "pendingReview", "notEvaluable", "dataMissing", "rawDenominator",
    "denominatorComplete", "ruleVersion", "formalRate", "rateStatus",
    "unknownCompletion", "notCandidateCount", "evaluatedCount",
    "noInfectionDiagnosis",
)


def _status_of(patient: dict) -> str:
    status = patient.get("candidate_status")
    if not status:
        info = patient.get("candidate_info") or {}
        status = info.get("candidate_status")
    if not status:
        v3 = patient.get("v3") or {}
        status = v3.get("candidate_status")
    return str(status).strip().lower() if status else ""


def _finish_of(patient: dict, hour: str | None):
    if "bundle_finish" in patient:
        return patient.get("bundle_finish")
    v3 = patient.get("v3") or {}
    if hour:
        bundle = v3.get(f"bundle_{hour}") or {}
        if "finish" in bundle:
            return bundle.get("finish")
    # 明细接口形状：v3 已合并对应时窗，finish 在 v3 顶层
    return v3.get("finish")


def _has_engine_error(patient: dict) -> bool:
    info = patient.get("candidate_info") or {}
    if info.get("error_code"):
        return True
    v3 = patient.get("v3") or {}
    return bool((v3.get("candidate_info") or {}).get("error_code"))


def compute_strict_denominator(patients, hour=None, rule_version=None):
    """由人工排除后病例列表计算严格口径分项。

    返回 camelCase 契约字段 + snake_case 双写 + 中文口径说明。
    denominatorComplete=True 表示分项齐全自洽、可展示严格完成率
    （分母为 0 时仍为 True，完成率不可评估由 rateStatus 区分）。
    """
    patients = list(patients or [])
    completed = incomplete = pending = 0
    not_evaluable = data_missing = not_candidate = 0
    no_infection_dx = 0
    unknown_completion = 0
    complete = True
    incomplete_reasons = []

    for patient in patients:
        if not isinstance(patient, dict):
            data_missing += 1
            complete = False
            incomplete_reasons.append("病例记录形状异常")
            continue
        if _has_engine_error(patient):
            complete = False
            incomplete_reasons.append("候选引擎异常病例（error_code）")
        status = _status_of(patient)
        if status in PENDING_STATUSES:
            pending += 1
        elif status in CONFIRMED_STATUSES:
            # 硬门槛：无阳性感染诊断不进严格分母（有意排除，非数据缺失）
            if not has_infection_diagnosis(patient):
                no_infection_dx += 1
                continue
            finish = _finish_of(patient, hour)
            if finish is True:
                completed += 1
            elif finish is False:
                incomplete += 1
            else:
                # 完成状态未知：不进分母、不按未完成，单列不可评估；
                # 排除未知完成者会使完成率失真，抑制正式完成率。
                unknown_completion += 1
                not_evaluable += 1
                complete = False
                incomplete_reasons.append("已确认病例 Bundle 完成状态未知")
        elif status in EXCLUDED_STATUSES:
            not_candidate += 1
        elif status == "":
            data_missing += 1
            complete = False
            incomplete_reasons.append("候选状态缺失")
        else:
            not_evaluable += 1
            complete = False
            incomplete_reasons.append(f"未知候选状态: {status}")

    strict_denominator = completed + incomplete
    raw_denominator = strict_denominator + pending + not_evaluable + data_missing

    if not complete:
        formal_rate = None
        rate_status = "incomplete_breakdown"
    elif strict_denominator == 0:
        formal_rate = None
        rate_status = "not_evaluable_zero_denominator"
    else:
        formal_rate = round(completed / strict_denominator * 100, 1)
        rate_status = "ok"

    result = {
        "strictDenominator": strict_denominator,
        "formalCompleted": completed,
        "formalIncomplete": incomplete,
        "pendingReview": pending,
        "notEvaluable": not_evaluable,
        "dataMissing": data_missing,
        "rawDenominator": raw_denominator,
        "denominatorComplete": complete,
        "ruleVersion": rule_version,
        "formalRate": formal_rate,
        "rateStatus": rate_status,
        "unknownCompletion": unknown_completion,
        "notCandidateCount": not_candidate,
        "noInfectionDiagnosis": no_infection_dx,
        "evaluatedCount": len(patients),
        "denominatorBasis": (
            "严格口径（人工排除后）：正式分母=已确认纳入"
            "（high_probability/probable）且有阳性感染诊断、完成状态可判定者；"
            "无感染诊断不进分母单独计；pending_review 单独统计不进分母；"
            "rawDenominator 为严格分母+待复核+不可评估+数据缺失"
            "（不含 not_candidate、无感染诊断）"
        ),
        "denominatorIncompleteReasons": sorted(set(incomplete_reasons)),
    }
    # snake_case 双写兼容既有 Python 调用方
    result.update({
        "strict_denominator": strict_denominator,
        "formal_completed": completed,
        "formal_incomplete": incomplete,
        "pending_review": pending,
        "not_evaluable": not_evaluable,
        "data_missing": data_missing,
        "raw_denominator": raw_denominator,
        "denominator_complete": complete,
        "rule_version": rule_version,
        "formal_rate": formal_rate,
        "rate_status": rate_status,
        "unknown_completion": unknown_completion,
        "not_candidate_count": not_candidate,
        "no_infection_diagnosis": no_infection_dx,
        "evaluated_count": len(patients),
    })
    return result
