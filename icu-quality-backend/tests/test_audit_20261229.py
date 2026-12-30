"""2026-12-29 穷尽审计修复回归：严格分母出口、锁隔离、预聚合完整性、
感染部位替换。全部合成数据，不连生产、不触发生产评估。"""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest


# ---- ICU-05 严格分母 ----

def test_pending_not_in_denominator_and_missing_status_suppresses():
    from scoring.strict_denominator import compute_strict_denominator
    r = compute_strict_denominator([
        {"candidate_status": "high_probability", "bundle_finish": True},
        {"candidate_status": "probable", "bundle_finish": False},
        {"candidate_status": "pending_review", "bundle_finish": True},
        {"candidate_status": "not_candidate", "bundle_finish": True},
    ])
    assert r["strictDenominator"] == 2
    assert r["formalCompleted"] == 1
    assert r["pendingReview"] == 1
    assert r["formalRate"] == 50.0
    assert r["denominatorComplete"] is True

    # 状态缺失不得默认 not_candidate 静默剔除，须抑制完成率
    r2 = compute_strict_denominator([
        {"candidate_status": "high_probability", "bundle_finish": True},
        {"bundle_finish": True},
    ])
    assert r2["dataMissing"] == 1
    assert r2["denominatorComplete"] is False
    assert r2["formalRate"] is None

    # 引擎异常抑制
    r3 = compute_strict_denominator([
        {"candidate_status": "pending_review", "bundle_finish": None,
         "candidate_info": {"error_code": "JUDGE_EXCEPTION"}},
    ])
    assert r3["denominatorComplete"] is False
    assert r3["formalRate"] is None


def test_candidate_statistics_unknown_status_no_crash():
    from scoring.candidate_engine import compute_candidate_statistics
    stats = compute_candidate_statistics([
        {"candidate_status": "high_probability"},
        {"candidate_status": "pending_review", "excluded": True},
        {"candidate_status": None},
        {"candidate_status": "weird"},
        {"candidate_status": "not_candidate", "excluded": True},
    ])
    assert stats["unknown_status_count"] == 2
    assert stats["raw_candidate_count"] == 2
    assert stats["excluded_candidate_count"] == 1
    assert stats["evaluated_event_count"] == 5


def test_defense_suppresses_headline_mismatch_with_strict():
    from scoring.summary_defense import defend_summary_row
    # strict 分项齐全但 headline 含 pending（shadow/历史行混用）
    row = {
        "indicator": "ICU-05-1h", "numerator": 8, "denominator": 10,
        "value": 80.0, "data_available": True, "dept_code": "all",
        "denominatorComplete": True, "strictDenominator": 5,
        "formalCompleted": 3, "formalIncomplete": 1, "unknownCompletion": 1,
        "formalRate": 60.0, "ruleVersion": "v3",
    }
    out = defend_summary_row(row)
    assert out["value"] is None
    assert out["denominatorComplete"] is False
    assert out["rateStatus"] == "incomplete_breakdown"

    ok = dict(row, numerator=3, denominator=5, value=60.0)
    out2 = defend_summary_row(ok)
    assert out2["value"] == 60.0
    assert out2["denominatorComplete"] is True


# ---- 预聚合完整性 ----

def test_find_missing_periods_old_code_cannot_offset(monkeypatch):
    import summary
    # 23 个必需 code 缺 ICU-00，但多一个旧 code 凑够数量，仍须判缺失
    indicators = (summary.REQUIRED_INDICATORS - {"ICU-00"}) | {"ICU-05"}
    assert len(indicators) == len(summary.REQUIRED_INDICATORS)
    docs = [{"period": "2026-01", "indicator": c} for c in indicators]

    class FakeColl:
        def find(self, *a, **k):
            return docs
    fake_db = {summary.SUMMARY_COLLECTION: FakeColl()}
    monkeypatch.setattr(summary, "BED_DB_NAMES", ["SmartCare"])
    monkeypatch.setattr(summary, "get_client",
                        lambda name: {"SmartCare": fake_db})
    assert summary.find_missing_periods(["all"], ["2026-01"]) == ["2026-01"]
    assert len(summary.REQUIRED_INDICATORS) == 23
    assert "ICU-05" not in summary.REQUIRED_INDICATORS


# ---- 锁隔离 ----

class FakeLockColl:
    def __init__(self):
        self.docs = {}

    def create_index(self, *a, **k):
        pass

    def update_one(self, filt, update, upsert=False):
        name = filt["task_name"]
        doc = self.docs.get(name)
        if "$or" in filt:  # acquire
            now = update["$set"]["locked_at"]
            cutoff = filt["$or"][0]["locked_at"]["$lt"]
            if doc is None:
                if not upsert:
                    return SimpleNamespace(upserted_id=None, modified_count=0,
                                           matched_count=0)
                self.docs[name] = dict(update["$set"])
                return SimpleNamespace(upserted_id=1, modified_count=0,
                                       matched_count=0)
            if doc.get("locked_at") is None or doc["locked_at"] < cutoff:
                doc.update(update["$set"])
                return SimpleNamespace(upserted_id=None, modified_count=1,
                                       matched_count=1)
            from pymongo.errors import DuplicateKeyError
            raise DuplicateKeyError("dup task_name")
        # renew: 按 owner_token 匹配
        if doc and doc.get("owner_token") == filt.get("owner_token"):
            doc.update(update["$set"])
            return SimpleNamespace(upserted_id=None, modified_count=1,
                                   matched_count=1)
        return SimpleNamespace(upserted_id=None, modified_count=0,
                               matched_count=0)

    def delete_one(self, filt):
        doc = self.docs.get(filt["task_name"])
        if doc and doc.get("owner_token") == filt.get("owner_token"):
            del self.docs[filt["task_name"]]
            return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)


def _mgr_with_fake(monkeypatch):
    import scheduler
    coll = FakeLockColl()
    mgr = scheduler.SchedulerManager()
    mgr._db = {scheduler.LOCK_COLLECTION: coll}
    return scheduler, mgr, coll


def test_held_lock_independent_token_and_renew(monkeypatch):
    scheduler, mgr, coll = _mgr_with_fake(monkeypatch)
    with mgr.held_lock(scheduler.SUMMARY_REBUILD_LOCK) as held:
        assert held is True
        # 同一单例另一线程再抢同一把锁须失败（独立 token 区分持有者）
        assert mgr.acquire_lock_token(scheduler.SUMMARY_REBUILD_LOCK) is None
        # 非持有者不能释放/续期
        mgr.release_lock(scheduler.SUMMARY_REBUILD_LOCK, owner_token="other")
        assert scheduler.SUMMARY_REBUILD_LOCK in coll.docs
        assert mgr.renew_lock(scheduler.SUMMARY_REBUILD_LOCK,
                              owner_token="other") is False
        # 持有者续期同时刷新 locked_at（防长任务被抢）
        doc = coll.docs[scheduler.SUMMARY_REBUILD_LOCK]
        doc["locked_at"] = datetime.utcnow() - timedelta(hours=2)
        assert mgr.renew_lock(scheduler.SUMMARY_REBUILD_LOCK,
                              owner_token=doc["owner_token"]) is True
        assert doc["locked_at"] > datetime.utcnow() - timedelta(minutes=1)
    assert scheduler.SUMMARY_REBUILD_LOCK not in coll.docs
    # 释放后可再获取
    with mgr.held_lock(scheduler.SUMMARY_REBUILD_LOCK) as held:
        assert held is True


def test_all_rebuild_paths_share_one_lock_name():
    import inspect
    import main
    import scheduler
    src = inspect.getsource(main)
    for old in ("daily_rebuild", "startup_rebuild", "auto_fix_missing"):
        assert f'acquire_lock("{old}")' not in src
        assert f'held_lock("{old}")' not in src
    assert src.count("SUMMARY_REBUILD_LOCK") >= 6
    assert scheduler.SUMMARY_REBUILD_LOCK == "summary_rebuild"


# ---- 感染部位替换不重复 ----

class FakeSiteColl:
    def __init__(self, existing=None):
        self.docs = [existing] if existing else []
        self._next = 100

    def find_one(self, filt, projection=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in filt.items()):
                return d
        return None

    def update_one(self, filt, update):
        for d in self.docs:
            if all(d.get(k) == v for k, v in filt.items()):
                d.update(update["$set"])
                return SimpleNamespace(modified_count=1)
        return SimpleNamespace(modified_count=0)

    def insert_one(self, doc):
        # 部分唯一索引：同 exclusion_key 未撤销只能一条
        for d in self.docs:
            if (d.get("exclusion_key") == doc["exclusion_key"]
                    and d.get("revoked_at") is None):
                raise RuntimeError("duplicate unrevoked")
        self._next += 1
        doc["_id"] = self._next
        self.docs.append(doc)
        return SimpleNamespace(inserted_id=self._next)


def test_infection_site_replace_single_unrevoked(monkeypatch):
    import db
    existing = {"_id": 1, "indicator_code": "ICU-05", "exclusion_key": "k1",
                "primary_site": "lung", "revoked_at": None}
    coll = FakeSiteColl(existing)
    monkeypatch.setattr(db, "_get_infection_site_collection", lambda: coll)
    result = db.create_infection_site({
        "exclusion_key": "k1", "primary_site": "abdomen",
        "secondary_sites": [], "evidence_type": "imaging",
        "confirmed_by": "tester", "pid": "p1", "period": "2026-01",
    })
    assert result["replaced"] is True
    unrevoked = [d for d in coll.docs if d.get("revoked_at") is None]
    assert len(unrevoked) == 1
    assert unrevoked[0]["primary_site"] == "abdomen"
    assert len(coll.docs) == 2
    # GET 带字符串 id 供前端撤销
    got = db.get_infection_site("k1")
    assert got["id"] == str(unrevoked[0]["_id"])
    assert "_id" not in got


def test_no_duplicate_get_infection_site_definition():
    import db
    import inspect
    src = inspect.getsource(db)
    assert src.count("def get_infection_site(") == 1
    assert "def save_infection_site(" not in src


# ---- 上报导出严格口径 ----

def test_report_export_icu05_incomplete_blank(monkeypatch):
    import db
    import main
    import report_export
    rows = [
        {"code": "ICU-05-1h", "numerator": 8, "denominator": 10,
         "denominatorComplete": False, "formalCompleted": 3,
         "strictDenominator": 5, "unknownCompletion": 1},
        {"code": "ICU-05-3h", "numerator": 4, "denominator": 5,
         "denominatorComplete": True, "formalCompleted": 4,
         "strictDenominator": 5, "unknownCompletion": 0},
        {"code": "ICU-05-6h", "numerator": 2, "denominator": 5,
         "denominatorComplete": True, "formalCompleted": 2,
         "strictDenominator": 5, "unknownCompletion": 0},
    ]
    report_export._VALUES_CACHE.clear()
    monkeypatch.setattr(main, "indicator_list", lambda period, unit: rows)
    monkeypatch.setattr(main, "_resolve_dept_codes", lambda unit: ["all"])
    monkeypatch.setattr(main, "_detail_cache_payload", lambda *a, **k: {})
    monkeypatch.setattr(db, "get_icu_denominator_stays", lambda *a: [])
    monkeypatch.setattr(db, "dedup_persons", lambda stays: [])
    monkeypatch.setattr(db, "get_dvt_prevention_patients", lambda *a: {})
    monkeypatch.setattr(db, "get_icu11_data", lambda *a, **k: {})
    monkeypatch.setattr(db, "iter_bed_dbs", lambda: iter(()))
    out = report_export.compute_report_values("2026-01", "all")
    vals = out["values"]
    # 1h 分项不全：15 与 18 留空，不用含 pending 的 8/10 冒充
    assert vals["15"] is None
    assert vals["18"] is None
    assert vals["16"] == 4
    assert vals["17"] == 2
