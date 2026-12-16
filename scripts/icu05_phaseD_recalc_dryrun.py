# -*- coding: utf-8 -*-
"""阶段D 历史重算只读预演：旧/新正式分母对比（不写 summary）。"""
from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "icu-quality-backend"))

from db import get_bundle_data_v2  # noqa: E402
from main import _resolve_dept_codes  # noqa: E402
from scoring.formal_status import (  # noqa: E402
    classify_formal_status,
    summarize_formal_status,
    formal_denominator_patients,
)
from scoring.bundle_engine import set_vaso_wide_labels  # noqa: E402

PERIODS = [("2026-08", "2026-08-01", "2026-08-31"),
           ("2026-09", "2026-09-01", "2026-09-30"),
           ("2026-10", "2026-10-01", "2026-10-31")]
OUT = Path(r"D:\icu-quality-dashboard\tools\out\icu05_phaseD_recalc_dryrun.csv")
MD = Path(r"D:\icu-quality-dashboard\docs\ICU05_PhaseD_Recalc_DryRun.md")


def ensure_vaso():
    from db import get_client
    sc = get_client("SmartCare")["SmartCare"]
    labels = set()
    for d in sc.configDrug.find(
        {"classification": {"$regex": "血管活性", "$options": "i"}}, {"name": 1}
    ):
        if d.get("name"):
            labels.add(d["name"].strip())
    set_vaso_wide_labels(labels or {"norepinephrine"})


def case_id(mrn, t0):
    return hashlib.sha256(f"{mrn}|{t0}".encode()).hexdigest()[:8]


def main():
    ensure_vaso()
    dept = _resolve_dept_codes("all")
    rows = []
    summary_rows = []

    for period, start, end in PERIODS:
        print(f"=== {period} ===", flush=True)
        data = get_bundle_data_v2(dept, start, end)
        den = data.get("den_patients") or []
        # 旧口径：非 not_candidate（Phase C 前 active 行为）
        old_active = [
            p for p in den
            if (p.get("candidate_status") or "not_candidate") != "not_candidate"
        ]
        # 新严格
        for p in den:
            st, reasons = classify_formal_status(p)
            p["_st"] = st
            p["_rs"] = reasons
        new_included = formal_denominator_patients(den)
        stats = summarize_formal_status(den)

        # 分子：bundle_1h finish True 且在 included
        inc_keys = {p.get("exclusion_key") for p in new_included if p.get("exclusion_key")}
        old_keys = {p.get("exclusion_key") for p in old_active if p.get("exclusion_key")}
        h1 = data.get("h1_patients") or []
        old_num = sum(1 for p in h1 if p.get("exclusion_key") in old_keys)
        new_num = sum(1 for p in h1 if p.get("exclusion_key") in inc_keys)

        old_rate = round(old_num / len(old_active) * 100, 1) if old_active else 0.0
        new_rate = round(new_num / len(new_included) * 100, 1) if new_included else 0.0

        # 补液四态（included 内）
        fluid_c = {}
        for p in new_included:
            b1 = (p.get("v3") or {}).get("bundle_1h") or {}
            fc = b1.get("fluid_completion") or "UNDETERMINED"
            fluid_c[fc] = fluid_c.get(fc, 0) + 1

        # no_history in included / all
        nh_all = sum(1 for p in den if "no_history" in str(p.get("_rs") or []))
        nh_inc = sum(1 for p in new_included if "no_history" in str(p.get("_rs") or []))

        summary_rows.append({
            "period": period,
            "evaluated": len(den),
            "old_active_den": len(old_active),
            "old_active_num": old_num,
            "old_active_rate": old_rate,
            "new_included_den": len(new_included),
            "new_included_num": new_num,
            "new_included_rate": new_rate,
            "delta_den": len(new_included) - len(old_active),
            "pending": stats["formal_pending_count"],
            "excluded": stats["formal_excluded_count"],
            "unknown": stats["formal_unknown_count"],
            "no_history_all": nh_all,
            "no_history_in_included": nh_inc,
            "fluid_actual": fluid_c.get("ACTUAL_COMPLETED", 0),
            "fluid_inferred": fluid_c.get("INFERRED_COMPLETED", 0),
            "fluid_not": fluid_c.get("NOT_COMPLETED", 0),
            "fluid_und": fluid_c.get("UNDETERMINED", 0),
        })

        for p in den:
            b1 = (p.get("v3") or {}).get("bundle_1h") or {}
            mrn = str(p.get("mrn") or p.get("patient_id") or "")
            t0 = p.get("t0") or p.get("diagnosisTime")
            rows.append({
                "case_id": case_id(mrn, str(t0)),
                "period": period,
                "t0": str(t0)[:19] if t0 else "",
                "candidate_status": p.get("candidate_status") or "",
                "old_in_den": int((p.get("candidate_status") or "not_candidate") != "not_candidate"),
                "formal_status": p.get("_st") or "",
                "formal_reasons": ";".join(p.get("_rs") or []),
                "new_in_den": int(p.get("_st") == "INCLUDED"),
                "bundle1h_finish": b1.get("finish"),
                "fluid_completion": b1.get("fluid_completion") or "",
                "no_history": int("no_history" in str(p.get("_rs") or [])),
                "excluded_manual": int(bool(p.get("excluded"))),
            })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    if rows:
        with OUT.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    # markdown
    lines = [
        "# ICU-05 阶段D 历史重算只读预演\n",
        "> **未写入** icu_monthly_summary；仅 `get_bundle_data_v2` + `classify_formal_status` 对比\n",
        "> 环境：本地 Mongo；日期见 git\n\n",
        "## 汇总\n\n",
        "| 周期 | 评估 | 旧分母 | 旧分子 | 旧率% | 新分母(INCLUDED) | 新分子 | 新率% | Δ分母 | 待复核 | 排除 | 异常 | no_history |\n",
        "|------|------|--------|--------|-------|------------------|--------|-------|-------|--------|------|------|------------|\n",
    ]
    for s in summary_rows:
        lines.append(
            f"| {s['period']} | {s['evaluated']} | {s['old_active_den']} | {s['old_active_num']} | {s['old_active_rate']} "
            f"| {s['new_included_den']} | {s['new_included_num']} | {s['new_included_rate']} | {s['delta_den']} "
            f"| {s['pending']} | {s['excluded']} | {s['unknown']} | {s['no_history_all']} |\n"
        )
    lines.append("\n## 补液四态（仅 INCLUDED 内）\n\n")
    lines.append("| 周期 | ACTUAL | INFERRED | NOT | UNDETERMINED |\n|------|--------|----------|-----|-------------|\n")
    for s in summary_rows:
        lines.append(
            f"| {s['period']} | {s['fluid_actual']} | {s['fluid_inferred']} | {s['fluid_not']} | {s['fluid_und']} |\n"
        )
    lines.append("\n## 说明\n\n")
    lines.append("- 旧分母 = `candidate_status != not_candidate`（Phase C 前 active 行为）\n")
    lines.append("- 新分母 = 严格 `INCLUDED`（high/probable，无冲突/无人工排除）\n")
    lines.append("- **本预演不写库**；正式启用前需用户确认后再 rebuild summary\n")
    lines.append(f"- 逐例 CSV：`tools/out/icu05_phaseD_recalc_dryrun.csv`（{len(rows)} 行，脱敏）\n")
    lines.append("- 240 例 fluid 分布**不可**外推；本表 fluid 为各期 INCLUDED 内实际统计\n")
    MD.write_text("".join(lines), encoding="utf-8")
    print("csv", OUT, "rows", len(rows))
    print("md", MD)
    for s in summary_rows:
        print(s)


if __name__ == "__main__":
    main()
