"""
脓毒性休克候选提取规则配置（ICU-05 进分母整套判定，与 sepsis 定版对齐）。

定版口径:
  1. 诊断入口分层: 明确休克诊断（脓毒性休克/感染性休克等）为高度可能
     入口; 脓毒血症/脓毒症/败血症须叠加休克信号为较可能入口; 部位感染
     （肺炎等）单独不够、只待复核; 否定/待排/既往诊断不算入口;
     诊断冲突待复核不进分母。
  2. 休克信号 = 用升压药，或（乳酸≥2 且 MAP≤65）。不是 K1 且 K2 两者都要。
  3. 感染证据 I1(诊断有感染)/I2(抗感染药)/I3(病原学送检) 任一，
     且 I1 诊断感染依据为进正式分母硬门槛。
  4. 器官功能障碍至少一项。
  5. 正式分母 = 高度/较可能 + 诊断感染依据 + 未人工排除 + 诊断不冲突;
     pending_review 不进分母单独统计。Bundle 完成情况未知进分母不进分子
     （见 scoring/strict_denominator.py）。

候选分级:
  high_probability: 明确休克诊断入口 + 休克信号 + 感染(I1) + 器官障碍
  probable:         脓毒症诊断入口 + 休克信号 + 感染(I1) + 器官障碍
  pending_review:   诊断冲突 / 无诊断入口但有休克+器官+感染 /
                    关键证据未知但已有休克方向信号，不能排除
  not_candidate:    无休克信号，或无器官障碍，或无任何休克方向信号
"""
# 打包兼容：注解延迟求值，避免 bool|None / float|None 在 Python<3.10 导入即崩
from __future__ import annotations

import re

# 规则版本 (修改规则时 +1; 2.0.0 = 诊断入口分层整套判定对齐 sepsis)
CANDIDATE_RULE_VERSION = "2.0.0"

# 乳酸阈值: ≥2 mmol/L 为高乳酸（K1），恰好 2.0 也算，不再是 >2/borderline
LACTATE_THRESHOLD = 2.0
LACTATE_HIGH_THRESHOLD = LACTATE_THRESHOLD
# 兼容旧名（语义已改为 ≥，禁止再按严格 > 解读）
LACTATE_STRICT_GT = LACTATE_THRESHOLD
LACTATE_BORDERLINE = LACTATE_THRESHOLD

# MAP 低血压阈值: ≤65 mmHg（S3/C1/休克信号同一阈值）
MAP_LOW_THRESHOLD = 65
MAP_THRESHOLD = MAP_LOW_THRESHOLD

# 候选引擎模式: shadow=影子运行(不改变正式报表) | active=正式启用
CANDIDATE_ENGINE_MODE = "active"

# 候选通道优先级 (高优先级通道覆盖低优先级; 通道仅作证据标签)
CHANNEL_PRIORITY = {
    "diagnosis": 1,       # 诊断入口（明确休克/脓毒症）
    "strong_shock": 2,    # 感染 + 升压药 + 乳酸≥2
    "composite": 3,       # 感染 + 器官障碍 + 休克信号
    "pending_incomplete": 4,  # 证据不完整待复核
    "sofa2_supplement": 5,    # SOFA-2 补充发现（器官障碍来源）
    "engine_error": 6,        # 引擎异常降级
}

# ---- 明确休克诊断关键词（高度可能入口） ----
SEPTIC_SHOCK_DIAGNOSIS_KEYWORDS = [
    "脓毒性休克", "感染性休克", "脓毒症休克", "败血症休克",
    "septic shock", "septic_shock",
]

# ---- 脓毒症诊断关键词（较可能入口，须叠加休克信号） ----
SEPSIS_ONLY_DIAGNOSIS_KEYWORDS = [
    "脓毒血症", "脓毒症", "败血症",
    "sepsis", "septicemia", "septicaemia",
]

# ---- 部位感染诊断关键词（单独不够进分母，只待复核; 同时是 I1 依据） ----
SITE_INFECTION_DIAGNOSIS_KEYWORDS = [
    "肺炎", "腹膜炎", "脑膜炎", "蜂窝织炎", "脓肿", "化脓",
    "尿路感染", "胆管炎", "感染", "infection",
]

# ---- I1 诊断感染关键词（与 sepsis INFECTION_DIAG 同表） ----
INFECTION_DIAGNOSIS_KEYWORDS = [
    "脓毒", "败血", "感染性休克", "感染", "肺炎", "腹膜炎",
    "脑膜炎", "蜂窝织炎", "脓肿", "化脓", "尿路感染", "胆管炎",
    "septic", "sepsis", "infection",
]

# 合并正向关键词 (兼容旧代码)
DIAGNOSIS_POSITIVE_KEYWORDS = SEPTIC_SHOCK_DIAGNOSIS_KEYWORDS + SEPSIS_ONLY_DIAGNOSIS_KEYWORDS

# 否定/不确定关键词 (兼容旧引用; 入口判定已改条款级 classify，见下)
DIAGNOSIS_NEGATIVE_KEYWORDS = [
    "排除脓毒症", "排除感染", "脓毒症待排", "感染待排",
    "不支持脓毒症", "非脓毒性", "非感染性休克",
    "排除", "待排", "否认", "不考虑", "既往史",
]

# 别名
SEPSIS_DIAG_POSITIVE_KEYWORDS = DIAGNOSIS_POSITIVE_KEYWORDS
SEPSIS_DIAG_NEGATIVE_KEYWORDS = DIAGNOSIS_NEGATIVE_KEYWORDS

# 器官功能异常信号来源
ORGAN_DYSFUNCTION_SOURCES = [
    "s1_s4",              # S1 氧合<300 / S2 GCS<13 / S3 MAP≤65 / S4 升压药
    "sofa2_current_ge2",  # 当前 SOFA-2 >= 2
    "delta_sofa2_ge2",    # ΔSOFA-2 >= 2
    "delta_classic_ge2",  # 经典 SOFA 急性增加 >= 2
    "lab_abnormal",       # 血小板/胆红素/肌酐/尿量异常
    "respiratory_support", # 呼吸支持
    "circulatory_support", # 循环支持
    "cns_abnormal",       # 中枢神经系统异常
]

# 休克信号组成（组合规则见 shock_signal）
SHOCK_SIGNALS = [
    "vasopressor_active",  # 用升压药（单独即休克信号）
    "lactate_ge_2_and_map_le_65",  # 乳酸≥2 且 MAP≤65（两者须同时）
]

SOFA2_ORGAN_DYSFUNCTION_THRESHOLD = 2  # SOFA-2 器官功能障碍阈值
SOFA2_DELTA_THRESHOLD = 2  # ΔSOFA-2 急性增加阈值

# Bundle 6h 状态
BUNDLE_6H_STATUS = "implemented"


# ============================================================
# 诊断文本条款级判读（与 sepsis InfectionText 同口径）
# 否定/待排/既往条款不算正向入口; 冲突单独识别。
# ============================================================

# 只读诊断列表前 5 条参与入口/I1 匹配（与 sepsis DIAGNOSIS_CLAUSE_LIMIT 一致）
DIAGNOSIS_CLAUSE_LIMIT = 5

_UNCERTAIN = re.compile(
    r"不能排除|尚不能排除|难以排除|无法排除|不除外|待排|可能|待查|疑似|？|\?"
    r"|cannot.exclude|possible|suspected",
    re.IGNORECASE,
)
_HISTORY = re.compile(r"^\s*(既往|病史|history of)", re.IGNORECASE)
_NEG_BEFORE = re.compile(
    r"(排除|除外|否认|未见|未发现|没有|无|非|\bnot|\bno|\bnon-?)\s*[^，,。；;]{0,6}$",
    re.IGNORECASE,
)
_SCOPE_BREAK = re.compile(r"出现|伴|合并|考虑|诊断|继发|并发|发生")
_NEG_AFTER = re.compile(r"^[^，,。；;]{0,3}(已排除|已除外|除外|排除|不支持|可能性小|证据不足)")
_CLAUSE_SPLIT = re.compile(r"[，,。；;|\n]")


def diagnosis_clauses(text) -> list:
    """诊断文本拆条款（小写、去空条款，空条款不占前五条名额）。"""
    if not text or not str(text).strip():
        return []
    return [c for c in _CLAUSE_SPLIT.split(str(text).lower()) if c.strip()]


def _keyword_negated(clause: str, start: int, end: int) -> bool:
    before = clause[max(0, start - 8):start]
    m = _NEG_BEFORE.search(before)
    if m:
        gap = before[m.end(1):]
        if not _SCOPE_BREAK.search(gap):
            return True
    return bool(_NEG_AFTER.search(clause[end:]))


def classify_diagnosis_clause(clause, keywords) -> str:
    """单条款对关键词表判读: POSITIVE|NEGATED|UNCERTAIN|HISTORY|NONE。"""
    if not clause or not str(clause).strip():
        return "NONE"
    c = str(clause).lower()
    hit = False
    positive = False
    for kw in keywords:
        k = kw.lower()
        i = c.find(k)
        while i >= 0:
            hit = True
            if not _keyword_negated(c, i, i + len(k)):
                positive = True
            i = c.find(k, i + 1)
    if not hit:
        return "NONE"
    if _UNCERTAIN.search(c.replace("可能性小", "")):
        return "UNCERTAIN"
    if _HISTORY.search(c):
        return "HISTORY"
    return "POSITIVE" if positive else "NEGATED"


def diagnosis_entry(text) -> dict:
    """诊断入口分层。

    tier: explicit_shock | sepsis | site_infection | none
    conflict: 正向明确休克/脓毒症诊断被否定条款推翻
      （明确休克 + 否定明确休克/否定脓毒症，或脓毒症 + 否定明确休克）
      → 待复核不进分母。
    否定/待排/既往条款不算入口。
    """
    explicit = sepsis = site = False
    neg_explicit = neg_sepsis = False
    matched = []
    for clause in diagnosis_clauses(text)[:DIAGNOSIS_CLAUSE_LIMIT]:
        ce = classify_diagnosis_clause(clause, SEPTIC_SHOCK_DIAGNOSIS_KEYWORDS)
        cs = classify_diagnosis_clause(clause, SEPSIS_ONLY_DIAGNOSIS_KEYWORDS)
        ct = classify_diagnosis_clause(clause, SITE_INFECTION_DIAGNOSIS_KEYWORDS)
        if ce == "POSITIVE":
            explicit = True
            matched += [k for k in SEPTIC_SHOCK_DIAGNOSIS_KEYWORDS if k in clause]
        if ce == "NEGATED":
            neg_explicit = True
        if cs == "POSITIVE":
            sepsis = True
            matched += [k for k in SEPSIS_ONLY_DIAGNOSIS_KEYWORDS if k in clause]
        if cs == "NEGATED":
            neg_sepsis = True
        if ct == "POSITIVE":
            site = True
    tier = ("explicit_shock" if explicit else
            "sepsis" if sepsis else
            "site_infection" if site else "none")
    conflict = bool((explicit and (neg_explicit or neg_sepsis))
                    or (sepsis and neg_explicit))
    return {
        "tier": tier,
        "conflict": conflict,
        "matched_keywords": list(dict.fromkeys(matched)),
        "negated_explicit_shock": neg_explicit,
        "negated_sepsis": neg_sepsis,
    }


def infection_diagnosis_clue(text) -> bool:
    """I1: 前 5 条诊断条款含正向或不能排除的感染线索。

    否定（排除肺炎）/既往条款不算; 待排/可能算线索（但不算诊断入口）。
    """
    for clause in diagnosis_clauses(text)[:DIAGNOSIS_CLAUSE_LIMIT]:
        if classify_diagnosis_clause(
                clause, INFECTION_DIAGNOSIS_KEYWORDS) in ("POSITIVE", "UNCERTAIN"):
            return True
    return False


# ============================================================
# 休克信号 + 整套判定
# ============================================================

def shock_signal(vasopressor, lactate_high, map_low):
    """休克信号三态: 用升压药，或（乳酸≥2 且 MAP≤65）。

    任一腿明确成立 → True; 两腿均明确不成立 → False; 其余 → None（未知）。
    升压药状态 unknown 传 vasopressor=None，保留待复核 finer 规则。
    """
    if vasopressor is True or (lactate_high is True and map_low is True):
        return True
    lac_map_false = lactate_high is False or map_low is False
    if vasopressor is False and lac_map_false:
        return False
    return None


def derive_candidate_status(
    tier: str,
    conflict: bool,
    shock,
    organ,
    infection,
    i1,
    *,
    has_review_signal: bool = False,
) -> tuple:
    """整套判定 → (candidate_status, reason_code)。

    与 sepsis deriveStatus 同序: 冲突 → 器官明确无 → 休克明确无 →
    休克+器官齐全时按入口/感染分级 → 其余证据未知。
    quality 四状态映射: sepsis 的 unknown（证据不全）在此落
    pending_review（已有休克方向信号、不能排除）或 not_candidate
    （无任何信号，单纯感染/无证据不进候选池）。
    """
    entry_ok = tier in ("explicit_shock", "sepsis")
    if conflict and (entry_ok or shock is True):
        return "pending_review", "DIAGNOSIS_CONFLICT"
    if organ is False:
        return "not_candidate", "NO_ORGAN_DYSFUNCTION"
    if shock is False:
        return "not_candidate", "NO_SHOCK_SIGNAL"
    if shock is True and organ is True:
        if not entry_ok:
            if infection is True:
                return "pending_review", "NO_DIAGNOSIS_ENTRY"
            return "pending_review", "NO_INFECTION_EVIDENCE"
        if infection is not True or i1 is not True:
            # I1 诊断感染依据为进正式分母硬门槛
            return "pending_review", "NO_INFECTION_EVIDENCE"
        if tier == "explicit_shock":
            return "high_probability", None
        return "probable", None
    if shock is True and infection is not True:
        return "pending_review", "NO_INFECTION_EVIDENCE"
    # 证据未知（休克或器官有一项未知）: 明确休克诊断直接进候选待复核;
    # 休克信号已成立但器官未知待复核; 脓毒症诊断须叠加休克方向信号
    # 才待复核，无信号不进池
    if tier == "explicit_shock" or shock is True or has_review_signal:
        return "pending_review", "INSUFFICIENT_EVIDENCE"
    return "not_candidate", "INSUFFICIENT_EVIDENCE"


def classify_candidate(
    has_diagnosis: bool = False,
    has_infection: bool = False,
    has_vasopressor: bool = False,
    lactate_gt_2: bool = False,
    has_organ_dysfunction: bool = False,
    has_shock_signal: bool = False,
    evidence_complete: bool = True,
    has_conflicting_evidence: bool = False,
    has_septic_shock_diagnosis: bool = False,
    has_sepsis_only_diagnosis: bool = False,
    *,
    diagnosis_tier: str = None,
    diagnosis_conflict: bool = False,
    shock=None,
    organ=None,
    infection=None,
    i1=None,
    has_review_signal: bool = False,
) -> tuple:
    """候选分级（整套判定入口）。

    新调用方传三态 shock/organ/infection/i1 + diagnosis_tier;
    旧布尔参数仅作兼容映射（lactate_gt_2 语义已改为乳酸≥2）。
    Returns: (candidate_status, reason_code)
    """
    tier = diagnosis_tier
    if tier is None:
        tier = ("explicit_shock" if has_septic_shock_diagnosis else
                "sepsis" if has_sepsis_only_diagnosis else "none")
    if shock is None:
        shock = True if has_shock_signal else None
    if organ is None:
        organ = True if has_organ_dysfunction else None
    if infection is None:
        infection = True if has_infection else None
    return derive_candidate_status(
        tier, diagnosis_conflict, shock, organ, infection, i1,
        has_review_signal=has_review_signal or has_shock_signal,
    )


def determine_clinical_confirmation(
    candidate_status: str,
    has_acute_organ_dysfunction: bool | None,
    baseline_known: bool,
    delta_sofa2: float | None,
    sofa2_result_status: str,
    volume_assessed: bool | None,
    lactate_gt_2: bool | None = None,
    map_below_65_observed: bool | None = None,
    vasopressor_active: bool = False,
    *,
    shock=None,
) -> str:
    """
    临床确认状态 (独立于候选分级，quality 更细规则保留)。

    与候选判定同一休克信号（升压药，或乳酸≥2 且 MAP≤65）;
    另要求器官障碍、基线已知、容量已评估、SOFA 非部分/不足，
    才电子确认。lactate_gt_2 参数名兼容旧调用，语义为乳酸≥2。

    Returns:
        clinical_confirmation_status: confirmed | pending_review | not_confirmed | insufficient
    """
    if candidate_status == "not_candidate":
        return "not_confirmed"

    if candidate_status == "insufficient" or sofa2_result_status == "insufficient":
        return "insufficient"

    if sofa2_result_status == "partial":
        return "pending_review"

    if not baseline_known:
        return "pending_review"

    if volume_assessed is not True:
        return "pending_review"

    if shock is None:
        shock = shock_signal(
            True if vasopressor_active else False,
            lactate_gt_2,
            map_below_65_observed,
        )
    if has_acute_organ_dysfunction is True and shock is True:
        return "confirmed"

    return "pending_review"
