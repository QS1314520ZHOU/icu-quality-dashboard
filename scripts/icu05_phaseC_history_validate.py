# -*- coding: utf-8 -*-
"""ICU-05 历史只读验证：诊断前五条新旧对比 + 补液四态分布（脱敏）。"""
from __future__ import annotations

import csv
import hashlib
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "icu-quality-backend"))

from db import get_client  # noqa: E402
from scoring.bundle_engine import (  # noqa: E402
    select_first_n_diagnoses,
    take_first_n_diagnoses,
    judge_I1_infection_diag,
    classify_fluid_completion,
    INFECTION_DIAG_KEYWORDS,
)

OUT_DIR = Path(r"D:\icu-quality-dashboard\tools\out")
OUT_DIR.mkdir(parents=True, exist_ok=True)
CSV_PATH = OUT_DIR / "icu05_phaseC_history_validation.csv"
PERIODS = ["2026-08", "2026-09", "2026-10"]


def case_id(hispid, t0) -> str:
    raw = f"{hispid}|{t0}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def old_i1(diagnose_text: str) -> bool:
    """旧逻辑: 整串关键词（含否定误伤风险）"""
    if not diagnose_text:
        return False
    t = diagnose_text.lower()
    return any(kw in t for kw in INFECTION_DIAG_KEYWORDS)


def main() -> None:
    sc = get_client("SmartCare")["SmartCare"]
    coll = sc["icu_indicator_detail_cache"]

    rows = []
    stats = {
        "detail_periods": 0,
        "patients": 0,
        "old_i1_true": 0,
        "new_i1_true": 0,
        "old_true_new_false": 0,
        "old_false_new_true": 0,
        "dropped_after_t0": 0,
        "dropped_before_adm": 0,
        "history_lt5": 0,
        "fluid": Counter(),
        "fluid_old_step3_true": 0,
    }

    # 从 detail 取有 count 的 ICU-05 分母
    docs = list(
        coll.find(
            {"code": "ICU-05-1h", "part": "denominator", "count": {"$gt": 0}},
            {"patients": 1, "period": 1, "count": 1},
        )
    )
    stats["detail_periods"] = len(docs)
    print("detail docs with count>0:", len(docs))

    for doc in docs:
        period = doc.get("period") or ""
        if PERIODS and period not in PERIODS:
            # 仍统计其它期，但标注
            pass
        for p in doc.get("patients") or []:
            stats["patients"] += 1
            mrn = str(p.get("mrn") or p.get("patient_id") or "")
            t0 = p.get("t0") or p.get("diagnosisTime")
            diagnose = str(p.get("diagnose") or "")
            cid = case_id(mrn, str(t0))

            # 加载 patient history + admissionTime
            history = None
            admission = None
            try:
                from bson import ObjectId as _OID
                pid = p.get("sc_pid") or p.get("_id")
                pat = None
                if pid:
                    try:
                        pat = sc.patient.find_one(
                            {"_id": _OID(str(pid))},
                            {"diagnosisHistoryList": 1, "admissionTime": 1},
                        )
                    except Exception:
                        pat = None
                if not pat and mrn:
                    pat = sc.patient.find_one(
                        {"mrn": mrn},
                        {"diagnosisHistoryList": 1, "admissionTime": 1},
                    )
                if pat:
                    history = pat.get("diagnosisHistoryList") or []
                    admission = pat.get("admissionTime")
            except Exception:
                pass

            # t0 可能是字符串（detail 缓存）
            if not isinstance(t0, datetime) and t0:
                try:
                    t0 = datetime.fromisoformat(str(t0).replace("Z", "+00:00"))
                    if t0.tzinfo:
                        t0 = t0.replace(tzinfo=None)
                except Exception:
                    t0 = None

            old_hit = old_i1(diagnose)
            old_scoped = take_first_n_diagnoses(diagnose)
            old_scoped_hit = old_i1(old_scoped)

            sel = select_first_n_diagnoses(history, admission, t0)

            new_hit = bool(sel.get("diagnosis_matched"))
            if (sel.get("diagnosis_used_count") or 0) < 5:
                stats["history_lt5"] += 1
            reasons = sel.get("diagnosis_exclusion_reasons") or []
            if any("TIME_AFTER_T0" in r for r in reasons):
                stats["dropped_after_t0"] += 1
            if any("TIME_BEFORE_ADMISSION" in r for r in reasons):
                stats["dropped_before_adm"] += 1

            if old_scoped_hit:
                stats["old_i1_true"] += 1
            if new_hit:
                stats["new_i1_true"] += 1
            if old_scoped_hit and not new_hit:
                stats["old_true_new_false"] += 1
            if (not old_scoped_hit) and new_hit:
                stats["old_false_new_true"] += 1

            # 补液四态：若 detail 带 c1/c2/c3/step3 则用；否则用 v3.bundle_1h
            c1 = c2 = c3 = step3 = None
            src = ""
            if "c1" in p:
                c1, c2, c3 = p.get("c1"), p.get("c2"), p.get("c3")
                step3 = p.get("step3")
                src = "flat"
            elif isinstance(p.get("v3"), dict):
                b = p["v3"].get("bundle_1h") or {}
                if b:
                    c1, c2, c3 = b.get("c1"), b.get("c2"), b.get("c3")
                    step3 = b.get("step3")
                    src = "v3.bundle_1h"
            completion = "N/A"
            if any(x is not None for x in (c1, c2, c3, step3)):
                completion = classify_fluid_completion(c1, c2, c3, step3)
                stats["fluid"][completion] += 1
                if step3 is True:
                    stats["fluid_old_step3_true"] += 1

            # 摘要字段脱敏
            dx_summ = ";".join(
                str(u.get("diagnosis") or "")[:20]
                for u in (sel.get("diagnosis_used") or [])[:5]
            )
            rows.append(
                {
                    "case_id": cid,
                    "period": period,
                    "icu_admit_or_t0": str(t0)[:19] if t0 else "",
                    "old_i1_first5_str": int(old_scoped_hit),
                    "old_i1_full_text": int(old_hit),
                    "new_i1_first5_history": int(new_hit),
                    "new_used_count": sel.get("diagnosis_used_count"),
                    "new_eligible_count": sel.get("diagnosis_eligible_count"),
                    "new_status": sel.get("diagnosis_status"),
                    "diagnosis_conflict": int(bool(sel.get("diagnosis_conflict"))),
                    "used_dx_summary": dx_summ[:80],
                    "fluid_completion": completion,
                    "c1": c1,
                    "c2": c2,
                    "c3": c3,
                    "step3": step3,
                    "fluid_src": src,
                    "delta_dx": (
                        "old_only" if old_scoped_hit and not new_hit
                        else "new_only" if new_hit and not old_scoped_hit
                        else "same"
                    ),
                }
            )

    # 写 CSV
    if rows:
        with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    print("\n=== SUMMARY ===")
    for k, v in stats.items():
        if k == "fluid":
            print("fluid:", dict(v))
        else:
            print(f"{k}: {v}")
    print("csv:", CSV_PATH, "rows", len(rows))

    # 差异样例
    old_only = [r for r in rows if r["delta_dx"] == "old_only"]
    print("old_only sample", len(old_only))
    for r in old_only[:8]:
        print(" ", r["case_id"], r["period"], r["used_dx_summary"][:60], "status", r["new_status"])


if __name__ == "__main__":
    main()
