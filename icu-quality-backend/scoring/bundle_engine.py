"""
Bundle 判定引擎 V3 — 纯函数。
基于需求文档 ICU-05 v3 §2 §4 实现。

判定项只返回 True / False / None (None 不等于 False)。
缺失数据返回 None + data_quality_flags，不得回退为 0 或空值。

v3 判定项:
  器官障碍: S1(氧合指数<300) S2(GCS<13) S3(MAP<70) S4(血管活性药)
  感染证据: I1(诊断关键词) I2(抗生素执行) I3(病原学送检)
  休克确认: K1(乳酸≥2) K2(需要升压)
  第一步:   A1(乳酸测定)
  第二步:   B1(抗生素时间) B2(培养时间:痰/尿/血任一) B3(B1∧B2∧B1晚于B2)
  第三步:   C1(MAP<70触发) C2(乳酸≥4触发) C3(液体达标)
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import config.bundle_rules as _br
import config.indicator_windows as _iw

logger = logging.getLogger(__name__)

# ============================================================
# 常量
# ============================================================

# VASO_WIDE: 运行时从医院药物字典读 classification=="血管活性"
# 调用方需在启动时调用 set_vaso_wide_labels() 填充
VASO_WIDE_LABELS: set[str] = set()
_wide_injected: bool = False

# VASO_STRICT: 核心升压药白名单 (硬编码)
# 与 canon_drug() 互补: canon_drug 做模糊匹配, 这里做精确集合校验
VASO_STRICT_LABELS = {
    "去甲肾上腺素", "norepinephrine",
    "肾上腺素", "epinephrine",
    "多巴胺", "dopamine",
    "多巴酚丁胺", "dobutamine",
    "血管加压素", "vasopressin",
    "垂体后叶", "vasopressin",            # 垂体后叶素 = 血管加压素
    "垂体后叶素", "vasopressin",
    "苯肾上腺素", "phenylephrine",
    "去氧肾上腺素", "phenylephrine",
    "米力农", "milrinone",
    "异丙肾上腺素", "isoproterenol",
    "间羟胺", "metaraminol",
    "阿拉明", "metaraminol",              # 间羟胺商品名
    "特利加压素", "terlipressin",
    "左西孟旦", "levosimendan",
}


def set_vaso_wide_labels(labels: set[str]) -> None:
    """由调用方注入, 数据源: 医院药物字典 classification=='血管活性'。"""
    global VASO_WIDE_LABELS, _wide_injected
    if not labels:
        raise RuntimeError(
            "VASO_WIDE_LABELS 注入为空集，ICU-05 分母会恒为 0，"
            "请在启动时从药物字典 classification=='血管活性' 注入"
        )
    VASO_WIDE_LABELS = set(labels)
    _wide_injected = True
    logger.info("VASO_WIDE_LABELS 注入 %d 条", len(VASO_WIDE_LABELS))


# 感染诊断关键词
INFECTION_DIAG_KEYWORDS = [
    "脓毒", "败血", "感染性休克", "感染", "肺炎", "腹膜炎",
    "脑膜炎", "蜂窝织炎", "脓肿", "化脓", "尿路感染", "胆管炎",
    "septic", "sepsis", "infection",
]

# 单条诊断内分句（用于否定作用域，避免「否认糖尿病，肺部感染」误杀）
_CLAUSE_SPLIT_RE = re.compile(r"[，,;；、]")


def take_first_n_diagnoses(diagnosis_text: Optional[str], n: int = None) -> str:
    """字符串路径兼容：按 | / ； / ; 分割后取前 N 条（仅用于无 history 的遗留输入）。"""
    if n is None:
        n = int(getattr(_br, "DIAG_MATCH_LIMIT", 5) or 5)
    if not diagnosis_text:
        return ""
    parts = [p.strip() for p in re.split(r"[|；;]", str(diagnosis_text)) if p and p.strip()]
    return " | ".join(parts[: max(0, n)])


def _negation_keywords() -> list:
    try:
        from config.candidate_rules import DIAGNOSIS_NEGATIVE_KEYWORDS
        return list(DIAGNOSIS_NEGATIVE_KEYWORDS)
    except Exception:
        return []


def _clause_polarity(clause: str) -> str:
    """单句极性: positive | negative | none。"""
    text = (clause or "").strip()
    if not text:
        return "none"
    tl = text.lower()
    neg_hits = [kw for kw in _negation_keywords() if kw.lower() in tl]
    inf_hits = [kw for kw in INFECTION_DIAG_KEYWORDS if kw.lower() in tl]
    if not inf_hits and not neg_hits:
        return "none"
    if neg_hits and inf_hits:
        # 否定词与感染词同句 → 该句不作为明确阳性
        return "negative"
    if neg_hits and not inf_hits:
        return "negative"
    if inf_hits:
        return "positive"
    return "none"


def _matched_infection_keyword(clause: str) -> Optional[str]:
    tl = (clause or "").lower()
    for kw in INFECTION_DIAG_KEYWORDS:
        if kw.lower() in tl:
            return kw
    return None


def _coerce_dt(v) -> Optional[datetime]:
    """接受 datetime 或 ISO 字符串；失败返回 None。"""
    if isinstance(v, datetime):
        return v.replace(tzinfo=None) if v.tzinfo else v
    if isinstance(v, str) and v.strip():
        s = v.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    dt = datetime.strptime(s, fmt)
                    break
                except ValueError:
                    dt = None
            if dt is None:
                return None
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    return None


def select_first_n_diagnoses(
    history_list: Optional[list],
    admission_time: Optional[datetime],
    t0: Optional[datetime],
    n: Optional[int] = None,
) -> Dict[str, Any]:
    """
    结构化前五条诊断（唯一正式来源: diagnosisHistoryList）。

    过滤: diagnosis 非空、time 有效、admission_time <= time <= t0
    排序: time 升序，同 time 用原数组下标作次级排序（确定性）
    截断: 前 n 条（DIAG_MATCH_LIMIT=5）

    返回含 eligible/used/excluded/evidence；关键时间缺失时不自动阳性。
    """
    if n is None:
        n = int(getattr(_br, "DIAG_MATCH_LIMIT", 5) or 5)
    version = str(getattr(_br, "DIAG_RULE_VERSION", "1.1.0"))
    admission_time = _coerce_dt(admission_time)
    t0 = _coerce_dt(t0)
    base = {
        "diagnosis_rule_version": version,
        "diagnosis_source": "diagnosisHistoryList",
        "diagnosis_match_limit": n,
        "diagnosis_admission_time": admission_time.isoformat() if admission_time else None,
        "diagnosis_t0": t0.isoformat() if t0 else None,
        "diagnosis_eligible_count": 0,
        "diagnosis_used_count": 0,
        "diagnosis_matched": False,
        "diagnosis_conflict": False,
        "diagnosis_hits": [],
        "diagnosis_excluded_count": 0,
        "diagnosis_exclusion_reasons": [],
        "diagnosis_status": "ok",
    }

    if not history_list:
        base["diagnosis_status"] = "no_history"
        base["diagnosis_exclusion_reasons"].append("NO_HISTORY")
        return base
    if admission_time is None:
        base["diagnosis_status"] = "missing_admission_time"
        base["diagnosis_exclusion_reasons"].append("MISSING_ADMISSION_TIME")
        return base
    if t0 is None:
        base["diagnosis_status"] = "missing_t0"
        base["diagnosis_exclusion_reasons"].append("MISSING_T0")
        return base

    eligible = []
    excluded = 0
    reasons = []
    for idx, item in enumerate(history_list or []):
        if not isinstance(item, dict):
            excluded += 1
            reasons.append(f"idx{idx}:NOT_DICT")
            continue
        dx = str(item.get("diagnosis") or item.get("name") or "").strip()
        if not dx:
            excluded += 1
            reasons.append(f"idx{idx}:EMPTY_DIAGNOSIS")
            continue
        t = _coerce_dt(item.get("time"))
        if t is None:
            excluded += 1
            reasons.append(f"idx{idx}:INVALID_TIME")
            continue
        if t < admission_time:
            excluded += 1
            reasons.append(f"idx{idx}:TIME_BEFORE_ADMISSION")
            continue
        if t > t0:
            excluded += 1
            reasons.append(f"idx{idx}:TIME_AFTER_T0")
            continue
        eligible.append({"index": idx, "diagnosis": dx, "time": t})

    # time 升序 + 原 index 次级
    eligible.sort(key=lambda x: (x["time"], x["index"]))
    used = eligible[:n]

    hits = []
    has_pos = False
    has_neg = False
    for rank, item in enumerate(used):
        dx = item["diagnosis"]
        clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(dx) if c and c.strip()] or [dx]
        pos_in_item = False
        neg_in_item = False
        matched_kw = None
        for clause in clauses:
            pol = _clause_polarity(clause)
            if pol == "positive":
                pos_in_item = True
                matched_kw = matched_kw or _matched_infection_keyword(clause)
            elif pol == "negative":
                if _matched_infection_keyword(clause):
                    neg_in_item = True
        if pos_in_item:
            has_pos = True
            hits.append({
                "index": item["index"],
                "rank": rank,
                "diagnosis": dx,
                "time": item["time"].isoformat(),
                "source": "diagnosisHistoryList",
                "matched_keyword": matched_kw,
                "polarity": "positive",
            })
        elif neg_in_item:
            has_neg = True
            hits.append({
                "index": item["index"],
                "rank": rank,
                "diagnosis": dx,
                "time": item["time"].isoformat(),
                "source": "diagnosisHistoryList",
                "matched_keyword": matched_kw,
                "polarity": "negative",
            })

    conflict = has_pos and has_neg
    base["diagnosis_eligible_count"] = len(eligible)
    base["diagnosis_used_count"] = len(used)
    base["diagnosis_hits"] = hits
    base["diagnosis_excluded_count"] = excluded
    base["diagnosis_exclusion_reasons"] = reasons[:20]
    base["diagnosis_conflict"] = conflict
    base["diagnosis_matched"] = has_pos
    base["diagnosis_used"] = [
        {"index": u["index"], "diagnosis": u["diagnosis"], "time": u["time"].isoformat()}
        for u in used
    ]
    return base


def judge_I1_infection_diag(
    diagnosis_text: Optional[str] = None,
    diagnosis_selection: Optional[Dict[str, Any]] = None,
) -> Optional[bool]:
    """
    I1 感染证据。
    - 优先 diagnosis_selection（结构化前五条结果）
    - 否则遗留字符串路径: take_first_n_diagnoses + 关键词（无否定优化，供旧测试）
    缺失 → False（与现网一致）
    """
    if diagnosis_selection is not None:
        if diagnosis_selection.get("diagnosis_status") in (
            "missing_admission_time",
            "missing_t0",
            "no_history",
        ):
            # 关键时间/历史缺失：不自动阳性
            return False
        return bool(diagnosis_selection.get("diagnosis_matched"))

    if not diagnosis_text:
        return False
    scoped = take_first_n_diagnoses(diagnosis_text)
    if not scoped:
        return False
    # 遗留路径: 对每条子串做极性，避免「排除脓毒症」整串误阳性
    parts = [p.strip() for p in re.split(r"[|；;]", scoped) if p.strip()]
    any_pos = False
    for part in parts:
        clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(part) if c.strip()] or [part]
        for clause in clauses:
            if _clause_polarity(clause) == "positive":
                any_pos = True
                break
        if any_pos:
            break
    return any_pos


def classify_fluid_completion(
    c1: Optional[bool],
    c2: Optional[bool],
    c3: Optional[bool],
    step3: Optional[bool],
) -> str:
    """
    补液四态（基于既有 C1/C2/C3/step3，不重算阈值）。
    优先级见任务书 4.4。
    """
    c3_actual = c3 is True
    infer_ok = (
        bool(getattr(_br, "FLUID_DEFAULT_IF_NORMAL", True))
        and c1 is False
        and c2 is False
    )
    if c3_actual:
        return "ACTUAL_COMPLETED"
    if infer_ok:
        return "INFERRED_COMPLETED"
    if step3 is False:
        return "NOT_COMPLETED"
    return "UNDETERMINED"


def build_fluid_evidence(
    completion: str,
    c1: Optional[bool],
    c2: Optional[bool],
    c3: Optional[bool],
    step3: Optional[bool],
    lactate_max: Optional[float] = None,
    lactate_time: Optional[datetime] = None,
    map_min: Optional[float] = None,
    map_time: Optional[datetime] = None,
    window: Optional[str] = None,
    t0: Optional[datetime] = None,
    window_end: Optional[datetime] = None,
) -> Dict[str, Any]:
    """四态证据；不伪造 drugExe。"""
    version = str(getattr(_br, "FLUID_RULE_VERSION", "1.0.0"))
    lactate_normal = lactate_max is not None and lactate_max < 4
    map_normal = map_min is not None and map_min >= 70

    # same_icu_stay: 有值且时间落在 [t0, window_end] → True；有值无时间 → None；无值 → None
    same_stay = None
    if lactate_max is not None or map_min is not None:
        times = [t for t in (lactate_time, map_time) if isinstance(t, datetime)]
        if times and isinstance(t0, datetime):
            end = window_end or t0
            ok = True
            for t in times:
                tt = t.replace(tzinfo=None) if t.tzinfo else t
                t0n = t0.replace(tzinfo=None) if t0.tzinfo else t0
                endn = end.replace(tzinfo=None) if end.tzinfo else end
                if tt < t0n or tt > endn:
                    ok = False
                    break
            same_stay = ok
        elif lactate_time is None and map_time is None:
            # 查询本身已按本次 sc_pid+T0 窗口绑定 → 有值即视为本次关联
            same_stay = True

    inferred = completion == "INFERRED_COMPLETED"
    return {
        "fluid_completion": completion,
        "inferred_by_normal_vitals": inferred,
        "actual_fluid_evidence": completion == "ACTUAL_COMPLETED",
        "fluid_completion_reason": (
            "乳酸和MAP均正常，按本院质控规则推定补液完成"
            if inferred
            else "C3实际补液条件达标"
            if completion == "ACTUAL_COMPLETED"
            else "触发补液指征但C3未达标"
            if completion == "NOT_COMPLETED"
            else "乳酸或MAP缺失/无法判定"
        ),
        "inference_rule_id": "R-FLUID-INFER-001",
        "inference_rule_version": version,
        "lactate_value": lactate_max,
        "lactate_time": lactate_time.isoformat() if isinstance(lactate_time, datetime) else None,
        "lactate_normal_threshold": 4,
        "lactate_unit": "mmol/L",
        "lactate_normal": lactate_normal if lactate_max is not None else None,
        "map_value": map_min,
        "map_time": map_time.isoformat() if isinstance(map_time, datetime) else None,
        "map_normal_threshold": 70,
        "map_unit": "mmHg",
        "map_source": "param_nibp_m",
        "map_normal": map_normal if map_min is not None else None,
        "window": window,
        "t0": t0.isoformat() if isinstance(t0, datetime) else None,
        "same_icu_stay": same_stay,
        "c1": c1,
        "c2": c2,
        "c3": c3,
        "step3": step3,
    }

# 晶体液 + 胶体液关键词
# 删掉 氯化钠 (会命中 10% 浓钠) 和 醋酸 (会命中醋酸泼尼松)
CRYSTALLOID_KEYWORDS = {
    "生理盐水", "0.9%氯化钠", "ns", "normal saline",
    "乳酸林格", "林格", "lr", "lactated ringer",
    "醋酸林格", "plasmalyte",
    "复方氯化钠",
}
COLLOID_KEYWORDS = {
    "白蛋白", "albumin",
    "羟乙基淀粉", "hes", "voluven",
    "明胶", "gelatin",
    "右旋糖酐", "dextran",
}


# ============================================================
# 辅助函数
# ============================================================

def _aware(dt: datetime) -> datetime:
    """
    确保时区感知。
    数据库 naive 时间视为 Asia/Shanghai，显式本地化后转 UTC。
    禁止直接 replace(tzinfo=UTC) — 那会把本地时间错误地标为 UTC。
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        try:
            from zoneinfo import ZoneInfo
        except ImportError:
            from backports.zoneinfo import ZoneInfo
        return dt.replace(tzinfo=ZoneInfo("Asia/Shanghai")).astimezone(timezone.utc)
    return dt


def _in_window(ts: datetime, start: datetime, end: datetime) -> bool:
    """检查时间戳是否在 [start, end] 窗口内。"""
    return start <= _aware(ts) <= _aware(end)


def _classify_vasopressor(med_name: str) -> Tuple[bool, bool]:
    """
    分类升压药。
    in_wide: 全等匹配 VASO_WIDE_LABELS（医院字典原名，本来就该全等）
    in_strict: 用 canon_drug 规范化判定（覆盖各种别名/商品名）
    返回 (in_wide, in_strict)。
    """
    from .adapter import canon_drug
    name_lower = (med_name or "").strip().lower()
    # VASO_WIDE: 全等匹配，医院字典原名
    in_wide = name_lower in VASO_WIDE_LABELS
    # VASO_STRICT: canon_drug 规范化判定
    canon = canon_drug(med_name)
    in_strict = canon is not None
    return in_wide, in_strict


def _classify_fluid(med_name: str, scope: str = "crystalloid_colloid_only") -> Optional[str]:
    """
    分类液体类型。
    #5: FLUID_SCOPE 配置
    - "crystalloid_colloid_only": 只计晶体/胶体
    - "all_drugs": 所有药物都返回 "crystalloid"
    返回 "crystalloid" / "colloid" / None。
    """
    if scope == "all_drugs":
        return "crystalloid"
    name_lower = (med_name or "").strip().lower()
    if any(kw in name_lower for kw in CRYSTALLOID_KEYWORDS):
        return "crystalloid"
    if any(kw in name_lower for kw in COLLOID_KEYWORDS):
        return "colloid"
    return None


# ============================================================
# v3 判定项：器官障碍 S1-S4
# ============================================================

def judge_S1_pfratio(pf_ratio: Optional[float]) -> Optional[bool]:
    """S1: 氧合指数 < 300 (窗口内最低值)"""
    if pf_ratio is None:
        return None
    return pf_ratio < 300


def judge_S2_gcs(gcs: Optional[int]) -> Optional[bool]:
    """S2: GCS < 13 (评分表数字总分优先，bedside编码兜底)"""
    if gcs is None:
        return None
    return gcs < 13


def judge_S3_map(map_value: Optional[float]) -> Optional[bool]:
    """S3: 平均动脉压 < 70 mmHg (有创+无创混合，窗口内最低值)"""
    if map_value is None:
        return None
    return map_value < 70


def judge_S4_vasopressor(has_vasopressor: Optional[bool]) -> Optional[bool]:
    """S4: 血管活性药 VASO_WIDE 口径 (存在即成立)"""
    if has_vasopressor is None:
        return False  # 缺失处理: false
    return has_vasopressor


# ============================================================
# v3 判定项：感染证据 I1-I3
# （I1 已上移至 select_first_n_diagnoses 旁，此处仅 I2/I3）
# ============================================================

def judge_I2_antibiotic(has_antibiotic: Optional[bool]) -> Optional[bool]:
    """I2: 抗感染治疗执行 (窗口内有执行)"""
    if has_antibiotic is None:
        return False
    return has_antibiotic


def judge_I3_culture(has_culture: Optional[bool]) -> Optional[bool]:
    """I3: 病原学送检 (窗口内有送检)"""
    if has_culture is None:
        return False
    return has_culture


# ============================================================
# v3 判定项：休克确认 K1-K2
# ============================================================

def judge_K1_lactate(lactate: Optional[float]) -> Optional[bool]:
    """K1: 血乳酸 ≥ 2 mmol/L"""
    if lactate is None:
        return None
    return lactate >= 2


def judge_K2_pressor_needed(has_vasopressor: Optional[bool]) -> Optional[bool]:
    """K2: 是否需要升压 VASO_WIDE 口径"""
    if has_vasopressor is None:
        return False
    return has_vasopressor


# ============================================================
# v3 判定项：Bundle 时间窗
# ============================================================

def judge_A1_lactate_measured(
    lactate_value: Optional[float],
    rule: str = "value_present",
    blood_gas_time: Optional[datetime] = None,
) -> Optional[bool]:
    """
    A1: 乳酸测定 (窗口内最早一条)
    #5: A1_RULE 配置
    - "value_present": 取到值即达标
    - "value_below_threshold": 值低于阈值(2 mmol/L)才算达标
    blood_gas_time: 医院变体（cg）的血气医嘱识别结果 —— 窗口内取到
    ICU血气医嘱即视为已测乳酸（该医院按医嘱名识别血气，数值仍走 bGATemp）。
    """
    if lactate_value is None and blood_gas_time is None:
        return None
    if lactate_value is None:
        # 血气医嘱命中但无数值 → 已测定即达标
        return True
    if rule == "value_below_threshold":
        return lactate_value < 2
    return True


def judge_B1_antibiotic_time(antibiotic_time: Optional[datetime]) -> Optional[bool]:
    """B1: 抗菌药物执行时间 (窗口内倒序取第一条，有值即达标)"""
    if antibiotic_time is None:
        return None
    return True


def judge_B2_culture_time(culture_time: Optional[datetime]) -> Optional[bool]:
    """B2: 培养执行时间（痰/尿/血任一），有值即达标"""
    if culture_time is None:
        return None
    return True


def judge_B3_step2(
    b1: Optional[bool], b2: Optional[bool],
    antibiotic_time: Optional[datetime],
    culture_time: Optional[datetime],
) -> Tuple[Optional[bool], Optional[str]]:
    """
    #29: B3 返回 (bool_or_none, reason)。
    区分 AB_MISSING / BC_MISSING / BC_AFTER_AB 三种情况。
    """
    if b1 is None:
        return None, "AB_MISSING"
    if b2 is None:
        return None, "BC_MISSING"
    if not b1 or not b2:
        return False, "AB_MISSING" if not b1 else "BC_MISSING"
    if antibiotic_time is None or culture_time is None:
        return None, "AB_MISSING" if antibiotic_time is None else "BC_MISSING"
    # 抗生素晚于血培养 → 达标
    # #7: naive/aware 混用安全比较
    if _aware(antibiotic_time) > _aware(culture_time):
        return True, None
    return False, "BC_AFTER_AB"


def judge_C1_map_trigger(map_value: Optional[float]) -> Optional[bool]:
    """C1: MAP < 70 (触发项)"""
    if map_value is None:
        return None
    return map_value < 70


def judge_C2_lactate_trigger(lactate_max: Optional[float]) -> Optional[bool]:
    """C2: 血乳酸 ≥ 4 (触发项)"""
    if lactate_max is None:
        return None
    return lactate_max >= 4


def judge_C3_1h_fluid(has_fluid_1h: Optional[bool]) -> Optional[bool]:
    """C3-1h: 1h内有液体执行"""
    if has_fluid_1h is None:
        return None
    return has_fluid_1h


def judge_C3_3h_fluid(fluid_3h_ml: Optional[float], threshold: float = 1500) -> Optional[bool]:
    """C3-3h: 液体量 ≥ 1500ml"""
    if fluid_3h_ml is None:
        return None
    return fluid_3h_ml >= threshold


# ============================================================
# v3 完成判定决策树 (§4)
# ============================================================

def judge_bundle_finish_v3(
    a1: Optional[bool],
    b3: Optional[bool],
    c1: Optional[bool],
    c2: Optional[bool],
    c3: Optional[bool],
    b3_reason: Optional[str] = None,
    lactate_max: Optional[float] = None,
    lactate_time: Optional[datetime] = None,
    map_min: Optional[float] = None,
    map_time: Optional[datetime] = None,
    window: Optional[str] = None,
    t0: Optional[datetime] = None,
    window_end: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    v3 完成判定决策树。

    第一步达标 = A1
    第二步达标 = B3
    第三步达标 = (C1 或 C2) ? C3 : 视为达标
    finish = 第一步达标 AND 第二步达标 AND 第三步达标

    阶段C: 在不改 step3 阈值语义前提下，输出 fluid_completion 四态与证据。
    """
    # 第一步
    step1 = a1

    # 第二步
    step2 = b3

    # 第三步 —— 原有逻辑保持
    lactate_and_bp_normal = (c1 is False) and (c2 is False)
    c1_or_c2_triggered = (c1 is True) or (c2 is True)
    if lactate_and_bp_normal and getattr(_br, "FLUID_DEFAULT_IF_NORMAL", True):
        step3 = True
    elif c1_or_c2_triggered:
        step3 = c3
    elif c1 is None or c2 is None:
        step3 = None
    else:
        step3 = True  # 未触发视为达标

    # 总完成
    if step1 is True and step2 is True and step3 is True:
        finish = True
    elif step1 is False or step2 is False or step3 is False:
        finish = False
    else:
        finish = None

    reasons = []
    if step1 is False:
        reasons.append("A1_NOT_MET")
    if step2 is False or step2 is None:
        reasons.append(b3_reason or "AB_MISSING")
    if step3 is False:
        reasons.append("FLUID_INSUFFICIENT")
    if c1 is True:
        reasons.append("MAP_NOT_MET")

    # 四态：严格按任务书优先级，基于原 c1/c2/c3/step3
    fluid_completion = classify_fluid_completion(c1, c2, c3, step3)
    fluid_evidence = build_fluid_evidence(
        fluid_completion, c1, c2, c3, step3,
        lactate_max=lactate_max,
        lactate_time=lactate_time,
        map_min=map_min,
        map_time=map_time,
        window=window,
        t0=t0,
        window_end=window_end,
    )

    return {
        "finish": finish,
        "step1": step1,
        "step2": step2,
        "step3": step3,
        "finish_path": "triggered" if c1_or_c2_triggered else "not_triggered",
        "reasons": reasons,
        **fluid_evidence,
    }


# ============================================================
# 完整 Bundle 判定（单个患者）
# ============================================================

def judge_bundle_v3(patient_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    对单个患者执行 v3 全量 Bundle 判定。
    1h 和 3h 分别跑完成判定，输出两套结果。

    返回: {"bundle_1h": {...}, "bundle_3h": {...}, "gate": {...}}
    """
    if not _wide_injected:
        raise RuntimeError(
            "VASO_WIDE_LABELS 未注入，ICU-05 分母会恒为 0，"
            "请在启动时从药物字典 classification=='血管活性' 注入"
        )

    t0 = patient_data.get("t0")
    if not t0:
        return {"bundle_1h": None, "bundle_3h": None,
                "gate": {"reason": "NO_T0", "is_septic_shock": None,
                         "has_infection": None, "has_organ_dysfunction": None}}

    # ---- 门控判定 ----
    # 器官障碍 S1-S4
    s1 = judge_S1_pfratio(patient_data.get("pf_ratio_min"))
    s2 = judge_S2_gcs(patient_data.get("gcs_min"))
    s3 = judge_S3_map(patient_data.get("map_min"))
    s4 = judge_S4_vasopressor(patient_data.get("has_vasopressor"))

    # 感染证据 I1-I3（I1 使用结构化前五条或遗留字符串）
    diagnosis_sel = patient_data.get("diagnosis_selection")
    i1 = judge_I1_infection_diag(
        patient_data.get("diagnosis_text"),
        diagnosis_selection=diagnosis_sel,
    )
    i2 = judge_I2_antibiotic(patient_data.get("has_antibiotic"))
    i3 = judge_I3_culture(patient_data.get("has_culture"))

    # 休克确认 K1-K2
    k1 = judge_K1_lactate(patient_data.get("lactate_initial"))
    k2 = judge_K2_pressor_needed(patient_data.get("has_vasopressor"))

    gate = {
        "s1": s1, "s2": s2, "s3": s3, "s4": s4,
        "i1": i1, "i2": i2, "i3": i3,
        "k1": k1, "k2": k2,
        "is_septic_shock": None,
        "has_infection": None,
        "has_organ_dysfunction": None,
    }
    # 诊断证据挂到 gate，便于 API/前端追溯（无 PII）
    if diagnosis_sel:
        for key in (
            "diagnosis_rule_version", "diagnosis_source", "diagnosis_match_limit",
            "diagnosis_admission_time", "diagnosis_t0",
            "diagnosis_eligible_count", "diagnosis_used_count",
            "diagnosis_matched", "diagnosis_conflict",
            "diagnosis_hits", "diagnosis_excluded_count",
            "diagnosis_exclusion_reasons", "diagnosis_status",
        ):
            if key in diagnosis_sel:
                gate[key] = diagnosis_sel[key]

    # 器官障碍门控: S1-S4 任一成立
    has_organ_dysfunction = (s1 is True) or (s2 is True) or (s3 is True) or (s4 is True)
    gate["has_organ_dysfunction"] = has_organ_dysfunction
    if not has_organ_dysfunction:
        gate["reason"] = "NO_ORGAN_DYSFUNCTION"
        return {"bundle_1h": None, "bundle_3h": None, "gate": gate}

    # 感染证据门控: I1/I2/I3 任一
    # #5: INFECTION_GATE 配置
    if _br.INFECTION_GATE == "off":
        gate["infection_gate"] = "off"
        has_infection = True  # 跳过感染证据判定
    else:
        has_infection = (i1 is True) or (i2 is True) or (i3 is True)
    gate["has_infection"] = has_infection
    if not has_infection:
        gate["reason"] = "NO_INFECTION_EVIDENCE"
        return {"bundle_1h": None, "bundle_3h": None, "gate": gate}

    # 脓毒性休克确认: bundle_rules.SHOCK_RULE（默认 s3 = K2 或 K1∧map_min<70）
    # #5: SHOCK_RULE 配置 —— 口径单点收敛在 septic_shock_confirmed
    has_septic_shock = _br.septic_shock_confirmed(
        {"k1": k1, "k2": k2, "map_min": patient_data.get("map_min")})
    gate["is_septic_shock"] = has_septic_shock
    if not has_septic_shock:
        gate["reason"] = "NOT_SEPTIC_SHOCK"
        return {"bundle_1h": None, "bundle_3h": None, "gate": gate}

    # ---- Bundle 时间窗判定 ----
    # #8: w1h 和 w3h 各自独立提供数据
    w1h = patient_data.get("w1h", {})
    w3h = patient_data.get("w3h", {})
    # #10: 窗口边界
    t0_1h = t0 + timedelta(hours=1)
    t0_3h = t0 + timedelta(hours=3)

    def _in_window(ts, win_end):
        """#10: 检查时间是否在 [t0, win_end] 窗口内"""
        if ts is None or not isinstance(ts, datetime):
            return True  # 无时间戳的数据不参与窗口校验
        return _aware(t0) <= _aware(ts) <= _aware(win_end)

    # ---- 1h 窗口判定 ----
    abx_time_1h = w1h.get("antibiotic_time")
    culture_time_1h = w1h.get("culture_time")
    # #5: A1_RULE 配置
    a1_1h = judge_A1_lactate_measured(w1h.get("lactate_initial"), _br.A1_RULE,
                                      w1h.get("blood_gas_time"))
    # #8: 窗口校验
    b1_1h = judge_B1_antibiotic_time(abx_time_1h) if _in_window(abx_time_1h, t0_1h) else None
    b2_1h = judge_B2_culture_time(culture_time_1h) if _in_window(culture_time_1h, t0_1h) else None
    b3_1h, b3_reason_1h = judge_B3_step2(b1_1h, b2_1h, abx_time_1h, culture_time_1h)
    c1_1h = judge_C1_map_trigger(w1h.get("map_min"))
    c2_1h = judge_C2_lactate_trigger(w1h.get("lactate_max"))
    c3_1h = judge_C3_1h_fluid(w1h.get("has_fluid"))
    result_1h = judge_bundle_finish_v3(
        a1_1h, b3_1h, c1_1h, c2_1h, c3_1h, b3_reason_1h,
        lactate_max=w1h.get("lactate_max"),
        lactate_time=w1h.get("lactate_max_time") or w1h.get("lactate_time"),
        map_min=w1h.get("map_min"),
        map_time=w1h.get("map_min_time") or w1h.get("map_time"),
        window="1h",
        t0=t0,
        window_end=t0_1h,
    )
    result_1h.update({
        "a1": a1_1h, "b1": b1_1h, "b2": b2_1h, "b3": b3_1h,
        "c1": c1_1h, "c2": c2_1h, "c3": c3_1h,
        "t0": t0,
        "b3_reason": b3_reason_1h,
        "antibiotic_time": abx_time_1h,
        "culture_time": culture_time_1h,
        "blood_gas_time": w1h.get("blood_gas_time"),
    })

    # ---- 3h 窗口判定 ----
    abx_time_3h = w3h.get("antibiotic_time")
    culture_time_3h = w3h.get("culture_time")
    a1_3h = judge_A1_lactate_measured(w3h.get("lactate_initial"), _br.A1_RULE,
                                      w3h.get("blood_gas_time"))
    b1_3h = judge_B1_antibiotic_time(abx_time_3h) if _in_window(abx_time_3h, t0_3h) else None
    b2_3h = judge_B2_culture_time(culture_time_3h) if _in_window(culture_time_3h, t0_3h) else None
    b3_3h, b3_reason_3h = judge_B3_step2(b1_3h, b2_3h, abx_time_3h, culture_time_3h)
    c1_3h = judge_C1_map_trigger(w3h.get("map_min"))
    c2_3h = judge_C2_lactate_trigger(w3h.get("lactate_max"))
    c3_3h = judge_C3_3h_fluid(w3h.get("fluid_ml"))
    result_3h = judge_bundle_finish_v3(
        a1_3h, b3_3h, c1_3h, c2_3h, c3_3h, b3_reason_3h,
        lactate_max=w3h.get("lactate_max"),
        lactate_time=w3h.get("lactate_max_time") or w3h.get("lactate_time"),
        map_min=w3h.get("map_min"),
        map_time=w3h.get("map_min_time") or w3h.get("map_time"),
        window="3h",
        t0=t0,
        window_end=t0_3h,
    )
    result_3h.update({
        "a1": a1_3h, "b1": b1_3h, "b2": b2_3h, "b3": b3_3h,
        "c1": c1_3h, "c2": c2_3h, "c3": c3_3h,
        "t0": t0,
        "b3_reason": b3_reason_3h,
        "antibiotic_time": abx_time_3h,
        "culture_time": culture_time_3h,
        "blood_gas_time": w3h.get("blood_gas_time"),
    })

    # ---- 6h 窗口判定 ----
    w6h = patient_data.get("w6h", {})
    t0_6h = t0 + timedelta(hours=6)

    abx_time_6h = w6h.get("antibiotic_time")
    culture_time_6h = w6h.get("culture_time")
    a1_6h = judge_A1_lactate_measured(w6h.get("lactate_initial"), _br.A1_RULE,
                                      w6h.get("blood_gas_time"))
    b1_6h = judge_B1_antibiotic_time(abx_time_6h) if _in_window(abx_time_6h, t0_6h) else None
    b2_6h = judge_B2_culture_time(culture_time_6h) if _in_window(culture_time_6h, t0_6h) else None
    b3_6h, b3_reason_6h = judge_B3_step2(b1_6h, b2_6h, abx_time_6h, culture_time_6h)
    c1_6h = judge_C1_map_trigger(w6h.get("map_min"))
    c2_6h = judge_C2_lactate_trigger(w6h.get("lactate_max"))
    c3_6h = judge_C3_3h_fluid(w6h.get("fluid_ml"), threshold=1500)

    has_lactate_recheck = w6h.get("has_lactate_recheck", False)

    result_6h = judge_bundle_finish_v3(
        a1_6h, b3_6h, c1_6h, c2_6h, c3_6h, b3_reason_6h,
        lactate_max=w6h.get("lactate_max"),
        lactate_time=w6h.get("lactate_max_time") or w6h.get("lactate_time"),
        map_min=w6h.get("map_min"),
        map_time=w6h.get("map_min_time") or w6h.get("map_time"),
        window="6h",
        t0=t0,
        window_end=t0_6h,
    )
    # 6h 特有: 复测乳酸是额外要求 —— 只改 finish，不改四态对 step3 的解释
    if result_6h.get("finish") is True and not has_lactate_recheck:
        result_6h["finish"] = None
        result_6h["reasons"].append("LACTATE_RECHECK_MISSING")
        # 复测缺失导致整体无法判定时，若原为推定/实际完成，降为 UNDETERMINED 仅当 step3 仍 True 但 finish None
        # 任务书: 不改变 step3 映射；此处仅 finish=None
    result_6h.update({
        "a1": a1_6h, "b1": b1_6h, "b2": b2_6h, "b3": b3_6h,
        "c1": c1_6h, "c2": c2_6h, "c3": c3_6h,
        "t0": t0,
        "b3_reason": b3_reason_6h,
        "has_lactate_recheck": has_lactate_recheck,
        "antibiotic_time": abx_time_6h,
        "culture_time": culture_time_6h,
        "blood_gas_time": w6h.get("blood_gas_time"),
    })

    return {
        "bundle_1h": result_1h,
        "bundle_3h": result_3h,
        "bundle_6h": result_6h,
        "gate": gate,
        "diagnosis_selection": diagnosis_sel,
    }
