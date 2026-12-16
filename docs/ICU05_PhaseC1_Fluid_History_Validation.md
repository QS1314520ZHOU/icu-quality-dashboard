# ICU-05 阶段C.1 补液四态历史验证

> 只读；真实调用链 `get_bundle_data_v2` → `judge_bundle_v3` → `judge_bundle_finish_v3`  
> 未改 C1/C2/C3 算法，未重写判定  
> 周期：2026-08 / 09 / 10；每期最多抽 **80** 例带 `v3.bundle_1h` 的分母  
> 样本量：**240**（80+80+80）  
> CSV：`tools/out/icu05_phaseC1_fluid_validation.csv`（脱敏 case_id）

---

## 1. 四态分布

| 状态 | 数量 | 占比 |
|------|------|------|
| ACTUAL_COMPLETED | **51** | 21.3% |
| INFERRED_COMPLETED | **61** | 25.4% |
| NOT_COMPLETED | **60** | 25.0% |
| UNDETERMINED | **68** | 28.3% |
| 合计 | 240 | 100% |

## 2. 指标计数（任务书要求）

| 指标 | 数量 |
|------|------|
| C1 缺失 | **2** |
| C2 缺失 | **132** |
| C3 缺失 | **0**（样本中 c3 均为 True/False，无 None） |
| 实际有补液记录但未达标（触发且 C3 未满足原标准） | **60** |
| 双正常且有实际补液（C3=True） | **10** |
| 双正常且无实际补液（C3≠True → 推定） | **61** |
| 乳酸异常（C2=True） | **20** |
| MAP 异常（C1=True） | **71** |
| 乳酸和 MAP 均缺失 | **1** |
| 时间窗/住院关联不合格 | **0**（样本均来自 `get_bundle_data_v2` 分母，窗口由现有查询绑定；引擎内 `same_icu_stay` 见单测） |
| 旧 step3 ≠ 新 step3 | **0** |

> 双正常合计 10+61=71，与「C1=False 且 C2=False」路径一致；其中 61 为无 C3 实际达标的推定完成。

## 3. 旧版 vs 新版 step3

| 项 | 结果 |
|----|------|
| 对比方法 | 对同一 c1/c2/c3 用原决策树重算 step3_old，与结果中 step3_new 比较 |
| 不一致 | **0 / 240** |
| 结论 | **四态仅解释与追溯，未改变 step3** |

差异若出现：见 CSV `step3_consistent=0`（本次为空），**未**通过改数据/规则消差。

## 4. 调用链与数据来源

```
get_bundle_data_v2(dept, start, end)
  → den_patients[].v3.bundle_1h
      { c1, c2, c3, step3, finish, fluid_completion, ... }
```

- 未另写 C1/C2/C3  
- 每期 `with_v3_bundle1h`：Aug 154 / Sep 153 / Oct 141（各取 80）

## 5. 时间窗 / 住院关联

- 分母与 Bundle 结果来自同一 `get_bundle_data_v2` 查询（现有 T0/窗口逻辑）  
- 本脚本未额外放宽或收紧窗口  
- `same_icu_stay` 证据在 `judge_bundle_finish_v3` 输出中，由单测 `test_icu05_fluid_infer` 覆盖出窗用例  

## 6. 安全

- Mongo 只读；无 insert/update/delete  
- 脱敏 case_id；无 PII  
- 未重建正式分母、未 push  

## 7. 交付 CSV 字段

`case_id, period, t0, c1, c2, c3, step3_old, step3_new, step3_consistent, fluid_completion, inferred_by_normal_vitals, actual_fluid_evidence, finish_1h`
