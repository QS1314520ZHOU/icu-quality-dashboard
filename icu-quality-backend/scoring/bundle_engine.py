"""
Bundle 判定引擎 V3 — 纯函数。
基于需求文档 ICU-05 v3 §2 §4 实现。

判定项只返回 True / False / None (None 不等于 False)。
缺失数据返回 None + data_quality_flags，不得回退为 0 或空值。

v3 判定项（与 sepsis 定版对齐）:
  器官障碍: S1(氧合指数<300) S2(GCS<13) S3(MAP≤65) S4(血管活性药)
  感染证据: I1(诊断感染线索，条款级判读) I2(抗生素执行) I3(病原学送检)
  休克信号: K2(用升压药) 或 [K1(乳酸≥2) 且 MAP≤65]，不是 K1∧K2
  诊断入口: 明确休克/脓毒症/部位感染分层 + 冲突（candidate_rules）
  第一步:   A1(乳酸测定)
  第二步:   B1(抗生素时间) B2(培养时间:痰/尿/血任一) B3(B1∧B2∧B1晚于B2)
  第三步:   C1(MAP≤65触发) C2(乳酸≥4触发) C3(液体达标)
  门控只产出证据与原因码，Bundle 窗口始终判定（完成情况未知进分母
  不进分子靠 finish=None 单列，不能因门控未过把窗口判没）。
"""
from __future__ import annotations

import logging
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
    """S3: 平均动脉压 ≤ 65 mmHg (有创+无创混合，窗口内最低值)"""
    if map_value is None:
        return None
    return map_value <= 65


def judge_S4_vasopressor(has_vasopressor: Optional[bool]) -> Optional[bool]:
    """S4: 血管活性药 VASO_WIDE 口径 (存在即成立; 未知保持 None 待复核)"""
    if has_vasopressor is None:
        return None
    return has_vasopressor


# ============================================================
# v3 判定项：感染证据 I1-I3
# ============================================================

def judge_I1_infection_diag(diagnosis_text: Optional[str]) -> Optional[bool]:
    """I1: 诊断有感染依据（条款级判读: 否定/既往不算，待排算线索）。

    与 sepsis infectionDiagnosis 同口径，前 5 条诊断条款。
    无诊断文本 → False（无依据，进正式分母硬门槛不放行）。
    """
    if not diagnosis_text:
        return False
    from config.candidate_rules import infection_diagnosis_clue
    return infection_diagnosis_clue(diagnosis_text)


def judge_I2_antibiotic(has_antibiotic: Optional[bool]) -> Optional[bool]:
    """I2: 抗感染治疗执行 (窗口内有执行; 未知保持 None)"""
    if has_antibiotic is None:
        return None
    return has_antibiotic


def judge_I3_culture(has_culture: Optional[bool]) -> Optional[bool]:
    """I3: 病原学送检 (窗口内有送检; 未知保持 None)"""
    if has_culture is None:
        return None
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
    """K2: 是否在用升压药 VASO_WIDE 口径（状态未知保持 None 待复核）"""
    if has_vasopressor is None:
        return None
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
    """C1: MAP ≤ 65 (液体复苏触发项，与 sepsis 同阈值)"""
    if map_value is None:
        return None
    return map_value <= 65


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
) -> Dict[str, Any]:
    """
    v3 完成判定决策树。

    第一步达标 = A1
    第二步达标 = B3
    第三步达标 = (C1 或 C2) ? C3 : 视为达标
    finish = 第一步达标 AND 第二步达标 AND 第三步达标
    """
    # 第一步
    step1 = a1

    # 第二步
    step2 = b3

    # 第三步
    c1_or_c2_triggered = (c1 is True) or (c2 is True)
    if c1_or_c2_triggered:
        step3 = c3
    elif c1 is None or c2 is None:
        # Missing evidence is not proof that the fluid trigger did not apply.
        step3 = None
    else:
        step3 = True  # 未触发视为达标

    # 总完成
    if step1 is True and step2 is True and step3 is True:
        finish = True
    elif step1 is False or step2 is False or step3 is False:
        finish = False
    else:
        finish = None  # 缺失数据无法判定

    # 原因码
    reasons = []
    if step1 is False:
        reasons.append("A1_NOT_MET")
    # #9: b3_reason 传下去
    if step2 is False or step2 is None:
        reasons.append(b3_reason or "AB_MISSING")
    # #9: step3 未触发时恒为 True，"if step3 is False" 必然处在触发态
    if step3 is False:
        reasons.append("FLUID_INSUFFICIENT")
    # #9: MAP_NOT_MET 改在 c1 为 True 时单独发一码（表示 MAP 触发项成立）
    if c1 is True:
        reasons.append("MAP_NOT_MET")

    # Keep window results nested.  Callers must choose a window explicitly;
    # there is deliberately no top-level ``finish`` that can leak one window
    # into another.
    return {
        "finish": finish,
        "step1": step1,
        "step2": step2,
        "step3": step3,
        "finish_path": "triggered" if c1_or_c2_triggered else "not_triggered",
        "reasons": reasons,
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
        return {"bundle_1h": None, "bundle_3h": None, "bundle_6h": None,
                "gate": {"reason": "NO_T0", "is_septic_shock": None,
                         "has_infection": None, "has_organ_dysfunction": None}}

    # ---- 门控证据（诊断入口 + 休克信号 + 感染 + 器官） ----
    # 升压药状态 unknown → K2/S4 未知（待复核），不得当未用药
    vaso_tri = patient_data.get("has_vasopressor")
    if patient_data.get("vasopressor_status") == "unknown":
        vaso_tri = None
    # 器官障碍 S1-S4
    s1 = judge_S1_pfratio(patient_data.get("pf_ratio_min"))
    s2 = judge_S2_gcs(patient_data.get("gcs_min"))
    s3 = judge_S3_map(patient_data.get("map_min"))
    s4 = judge_S4_vasopressor(vaso_tri)

    # 感染证据 I1-I3
    i1 = judge_I1_infection_diag(patient_data.get("diagnosis_text"))
    i2 = judge_I2_antibiotic(patient_data.get("has_antibiotic"))
    i3 = judge_I3_culture(patient_data.get("has_culture"))

    # 休克信号两腿 K1/K2
    k1 = judge_K1_lactate(patient_data.get("lactate_initial"))
    k2 = judge_K2_pressor_needed(vaso_tri)

    from config.candidate_rules import diagnosis_entry, shock_signal

    def _tri_any(vals):
        if any(v is True for v in vals):
            return True
        if vals and all(v is False for v in vals):
            return False
        return None

    has_organ_dysfunction = _tri_any([s1, s2, s3, s4])
    has_infection = _tri_any([i1, i2, i3])
    map_min = patient_data.get("map_min")
    map_low = None if map_min is None else map_min <= 65
    shock = shock_signal(k2, k1, map_low)
    entry = diagnosis_entry(patient_data.get("diagnosis_text") or "")
    tier, conflict = entry["tier"], entry["conflict"]
    entry_ok = tier in ("explicit_shock", "sepsis")

    # 门控原因码（与候选判定同序; 候选引擎含 SOFA-2 器官来源，
    # 最终 candidate_status/reason 以候选引擎为准，db 层回填）
    if conflict and (entry_ok or shock is True):
        gate_reason = "DIAGNOSIS_CONFLICT"
    elif has_organ_dysfunction is False:
        gate_reason = "NO_ORGAN_DYSFUNCTION"
    elif shock is False:
        gate_reason = "NO_SHOCK_SIGNAL"
    elif shock is True and has_organ_dysfunction is True:
        if not entry_ok:
            gate_reason = ("NO_DIAGNOSIS_ENTRY" if has_infection is True
                           else "NO_INFECTION_EVIDENCE")
        elif has_infection is not True or i1 is not True:
            gate_reason = "NO_INFECTION_EVIDENCE"
        else:
            gate_reason = None
    elif shock is True and has_infection is not True:
        gate_reason = "NO_INFECTION_EVIDENCE"
    else:
        gate_reason = "INSUFFICIENT_EVIDENCE"

    gate = {
        "s1": s1, "s2": s2, "s3": s3, "s4": s4,
        "i1": i1, "i2": i2, "i3": i3,
        "k1": k1, "k2": k2,
        # is_septic_shock 旧字段名兼容: 现为休克信号成立（不等于进分母）
        "is_septic_shock": shock is True,
        "shock_signal": shock,
        "diagnosis_entry": entry,
        "diagnosis_tier": tier,
        "diagnosis_conflict": conflict,
        "has_infection": has_infection,
        "has_organ_dysfunction": has_organ_dysfunction,
        "reason": gate_reason,
    }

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
    result_1h = judge_bundle_finish_v3(a1_1h, b3_1h, c1_1h, c2_1h, c3_1h, b3_reason_1h)
    result_1h.update({
        "a1": a1_1h, "b1": b1_1h, "b2": b2_1h, "b3": b3_1h,
        "c1": c1_1h, "c2": c2_1h, "c3": c3_1h,
        "t0": t0,
        "b3_reason": b3_reason_1h,
        # 时间戳照常回填（红字展示用）
        "antibiotic_time": abx_time_1h,
        "culture_time": culture_time_1h,
        "blood_gas_time": w1h.get("blood_gas_time"),
    })

    # ---- 3h 窗口判定 ----
    abx_time_3h = w3h.get("antibiotic_time")
    culture_time_3h = w3h.get("culture_time")
    # #5: A1_RULE 配置
    a1_3h = judge_A1_lactate_measured(w3h.get("lactate_initial"), _br.A1_RULE,
                                      w3h.get("blood_gas_time"))
    b1_3h = judge_B1_antibiotic_time(abx_time_3h) if _in_window(abx_time_3h, t0_3h) else None
    b2_3h = judge_B2_culture_time(culture_time_3h) if _in_window(culture_time_3h, t0_3h) else None
    b3_3h, b3_reason_3h = judge_B3_step2(b1_3h, b2_3h, abx_time_3h, culture_time_3h)
    c1_3h = judge_C1_map_trigger(w3h.get("map_min"))
    c2_3h = judge_C2_lactate_trigger(w3h.get("lactate_max"))
    c3_3h = judge_C3_3h_fluid(w3h.get("fluid_ml"))
    result_3h = judge_bundle_finish_v3(a1_3h, b3_3h, c1_3h, c2_3h, c3_3h, b3_reason_3h)
    result_3h.update({
        "a1": a1_3h, "b1": b1_3h, "b2": b2_3h, "b3": b3_3h,
        "c1": c1_3h, "c2": c2_3h, "c3": c3_3h,
        "t0": t0,
        "b3_reason": b3_reason_3h,
        # 时间戳照常回填（红字展示用）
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
    # 6h C3: 液体量 >= 1500ml (6h 窗口)
    c3_6h = judge_C3_3h_fluid(w6h.get("fluid_ml"), threshold=1500)

    # 6h 完成判定: 第一步(A1) AND 第二步(B3) AND 第三步(C3)
    # 6h 特有: 复测乳酸也算一个达标项
    has_lactate_recheck = w6h.get("has_lactate_recheck", False)

    result_6h = judge_bundle_finish_v3(a1_6h, b3_6h, c1_6h, c2_6h, c3_6h, b3_reason_6h)
    # 6h 特有: 复测乳酸是额外要求
    if result_6h.get("finish") is True and not has_lactate_recheck:
        result_6h["finish"] = None  # 缺失复测乳酸，无法判定
        result_6h["reasons"].append("LACTATE_RECHECK_MISSING")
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
    }
