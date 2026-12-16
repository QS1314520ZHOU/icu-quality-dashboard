# -*- coding: utf-8 -*-
"""ICU-05 Phase D：备份 icu_monthly_summary 的 ICU-05-* 后按严格正式分母重算 2026-08~10。"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "icu-quality-backend"))

from db import get_client  # noqa: E402
from main import _resolve_dept_codes  # noqa: E402
from summary import rebuild_summary  # noqa: E402
from scoring.bundle_engine import set_vaso_wide_labels  # noqa: E402

PERIODS = ["2026-08", "2026-09", "2026-10"]
INDICATORS = ["ICU-05-1h", "ICU-05-3h", "ICU-05-6h"]
BACKUP_DIR = Path(r"D:\icu-quality-dashboard\deploy\icu05_summary_backup_pre_rebuild")
EXPECTED_DEN = {"2026-08": 192, "2026-09": 191, "2026-10": 177}


def ensure_vaso():
    sc = get_client("SmartCare")["SmartCare"]
    labels = set()
    for d in sc.configDrug.find(
        {"classification": {"$regex": "血管活性", "$options": "i"}}, {"name": 1}
    ):
        if d.get("name"):
            labels.add(d["name"].strip())
    set_vaso_wide_labels(labels or {"norepinephrine"})


def dump_icu05(tag: str) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    sc = get_client("SmartCare")["SmartCare"]
    coll = sc["icu_monthly_summary"]
    query = {
        "period": {"$in": PERIODS},
        "indicator": {"$in": INDICATORS},
    }
    docs = list(coll.find(query))
    # 也备份带 ICU-05 前缀的其它 indicator（若有）
    docs2 = list(coll.find({
        "period": {"$in": PERIODS},
        "indicator": {"$regex": "^ICU-05"},
    }))
    by_id = {str(d["_id"]): d for d in docs + docs2}
    out = BACKUP_DIR / f"icu05_summary_{tag}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.json"
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "periods": PERIODS,
        "indicators": INDICATORS,
        "count": len(by_id),
        "docs": list(by_id.values()),
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"BACKUP {out} count={len(by_id)}", flush=True)
    return out


def snapshot_current() -> dict:
    sc = get_client("SmartCare")["SmartCare"]
    coll = sc["icu_monthly_summary"]
    rows = {}
    for p in PERIODS:
        for ind in INDICATORS:
            # all 汇总键：逗号拼接的全科室
            doc = None
            for d in coll.find({"period": p, "indicator": ind}).sort("updated_at", -1):
                dc = str(d.get("dept_code") or "")
                # 优先取含多科室逗号的 all 键
                if "," in dc or dc == "all":
                    doc = d
                    break
            if doc is None:
                doc = coll.find_one({"period": p, "indicator": ind})
            rows[f"{p}|{ind}"] = {
                "den": doc.get("denominator") if doc else None,
                "num": doc.get("numerator") if doc else None,
                "formal_included": doc.get("formal_included_count") if doc else None,
                "dept": str(doc.get("dept_code"))[:80] if doc else None,
                "updated_at": str(doc.get("updated_at")) if doc else None,
            }
    return rows


def main():
    ensure_vaso()
    print("=== BEFORE ===", flush=True)
    before = snapshot_current()
    for k, v in before.items():
        print(k, v, flush=True)

    dump_icu05("before")

    dept_codes = _resolve_dept_codes("all")
    print(f"dept_codes ({len(dept_codes)}): {dept_codes[:8]}...", flush=True)

    print("=== REBUILD ICU-05 2026-08~10 ===", flush=True)
    stats = rebuild_summary(dept_codes, PERIODS, INDICATORS)
    print("rebuild stats:", json.dumps(stats, ensure_ascii=False, default=str), flush=True)

    print("=== AFTER ===", flush=True)
    after = snapshot_current()
    for k, v in after.items():
        print(k, v, flush=True)

    dump_icu05("after")

    # 核对 all 键分母（1h 与 dry-run INCLUDED 一致）
    print("=== VERIFY (all-dept 1h den) ===", flush=True)
    ok = True
    for p, exp in EXPECTED_DEN.items():
        key = f"{p}|ICU-05-1h"
        den = after.get(key, {}).get("den")
        match = den == exp
        ok = ok and match
        print(f"{p}: den={den} expected={exp} match={match}", flush=True)

    report = BACKUP_DIR / "rebuild_result.md"
    lines = [
        "# ICU-05 Phase D summary 重算结果",
        f"> 时间：{datetime.now(timezone.utc).isoformat()}",
        f"> 范围：{PERIODS} × {INDICATORS}",
        f"> dept_codes 数：{len(dept_codes)}",
        "",
        "## 重算前",
        "",
        "| key | den | num | formal_included |",
        "|-----|-----|-----|-----------------|",
    ]
    for k, v in before.items():
        lines.append(f"| {k} | {v['den']} | {v['num']} | {v['formal_included']} |")
    lines += [
        "",
        "## 重算后",
        "",
        "| key | den | num | formal_included |",
        "|-----|-----|-----|-----------------|",
    ]
    for k, v in after.items():
        lines.append(f"| {k} | {v['den']} | {v['num']} | {v['formal_included']} |")
    lines += [
        "",
        "## 与 dry-run 对照（ICU-05-1h / all）",
        "",
        "| 周期 | 期望分母(INCLUDED) | 实际 den | 结果 |",
        "|------|-------------------|----------|------|",
    ]
    for p, exp in EXPECTED_DEN.items():
        den = after.get(f"{p}|ICU-05-1h", {}).get("den")
        lines.append(f"| {p} | {exp} | {den} | {'OK' if den == exp else 'MISMATCH'} |")
    lines += ["", "## rebuild stats", "", "```json", json.dumps(stats, ensure_ascii=False, indent=2, default=str), "```", ""]
    report.write_text("\n".join(lines), encoding="utf-8")
    print(f"REPORT {report}", flush=True)
    if not ok:
        print("VERIFY FAILED", flush=True)
        sys.exit(2)
    print("VERIFY OK", flush=True)


if __name__ == "__main__":
    main()
