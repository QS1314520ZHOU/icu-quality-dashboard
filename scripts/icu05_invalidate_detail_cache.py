# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\icu-quality-dashboard\icu-quality-backend")
from db import get_client
import main

sc = get_client("SmartCare")["SmartCare"]
coll = main._get_detail_cache_collection()
periods = ["2026-08", "2026-09", "2026-10"]
n = 0
if coll is not None:
    sample = coll.find_one()
    print("detail_cache_keys", list(sample.keys()) if sample else None)
    # common field names
    for field in ("indicator", "indicator_code", "code", "metric"):
        try:
            r = coll.delete_many({"period": {"$in": periods}, field: {"$regex": "ICU-05"}})
            n += r.deleted_count
        except Exception as e:
            print("skip", field, e)
    # also by period + any ICU-05 in name field variants
    r = coll.delete_many({"period": {"$in": periods}, "indicator": {"$in": ["ICU-05-1h", "ICU-05-3h", "ICU-05-6h", "ICU-05"]}})
    n += r.deleted_count
print("detail_cache_deleted", n)
