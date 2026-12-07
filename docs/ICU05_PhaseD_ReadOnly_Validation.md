# ICU-05 阶段D 历史只读验证报告

> 连接：本地 MongoDB（只读查询）  
> 脚本：`scripts/icu05_phaseC_history_validate.py`  
> 输出：`tools/out/icu05_phaseC_history_validation.csv`（脱敏 `case_id=sha256(mrn|t0)[:8]`）  
> **未修改任何患者/业务数据**

---

## 1. 样本

| 项 | 值 |
|----|-----|
| 数据源 | `icu_indicator_detail_cache` ICU-05-1h denominator，count&gt;0 |
| 覆盖期 | 22 个 period 文档（含 2026-08~10 及更早） |
| 病例数 | **1441** |
| 姓名/证件/电话 | **未输出** |

## 2. 诊断门控：旧 vs 新

| 指标 | 数量 |
|------|------|
| 旧 first5 字符串 I1=true | **424** |
| 新 history 前五条 I1=true | **109** |
| 仅旧为真（old_only） | **326** |
| 仅新为真（new_only） | **11** |
| 相同 | 1104 |
| 因 **T0 之后**被剔除（发生次数） | **261** |
| 因 admission 之前被剔除 | 0 |
| used 条数 &lt; 5 | **1441**（真实 history 多为 1～4 条，非 5 条） |

### new_status 分布

| status | n | 含义 |
|--------|---|------|
| no_history | 663 | 无 diagnosisHistoryList 或未取到 patient |
| ok | 495 | 有 history 且时间可判 |
| missing_t0 | 283 | 明细 t0 缺失/无法解析（**离线 detail 字段**；线上 `judge_bundle_v3_for_patient` 入口 t0 必为 datetime，否则直接 NO_T0） |

### old_only 原因拆解（326）

| 原因 | 约计 | 说明 |
|------|------|------|
| no_history | 138 | 新规则不用 clinical 字符串 → I1 不阳 |
| ok 但前五无感染词 | 106 | 感染词在第 6+ 或仅在 clinical/discharged |
| missing_t0 | 82 | 无法做 T0 过滤 → 不自动阳 |

**结论：** 新规则显著更严（424→109）。差异来自任务书确认口径（仅 history + 时间窗），**不是**人为改数。  
感染门控仍可走 **I2/I3**，故 I1 变 false 不等于一定出分母。

## 3. 补液四态：历史离线统计

| 项 | 结果 |
|----|------|
| detail 是否含 c1/c2/c3/step3 | **否**（patients 无这些字段，也无 v3.bundle_1h） |
| 离线 ACTUAL/INFERRED/… 计数 | **无法从 detail 统计** |
| 替代验证 | **单元测试 18 例覆盖四态全分支**（见 TestReport） |

说明：补液四态在 **实时 `judge_bundle_v3`** 结果中输出；历史 detail 未落盘窗口 c1/c2/c3，故阶段D **不伪造** fluid 统计。若需逐例四态，需对样本重跑 `get_bundle_data_v2`（只读、较慢）——可作为验收后可选加做。

## 4. CSV 字段

`case_id, period, icu_admit_or_t0, old_i1_first5_str, old_i1_full_text, new_i1_first5_history, new_used_count, new_eligible_count, new_status, diagnosis_conflict, used_dx_summary, fluid_completion, c1, c2, c3, step3, fluid_src, delta_dx`

其中 `delta_dx ∈ {same, old_only, new_only}`。

## 5. 安全

- 只读 `find`  
- 无 insert/update/delete  
- 无外发 PII  
- 报告不含姓名/身份证/电话/完整住院号  

## 6. 局限

1. detail 与线上 summary 可能不完全同批；`missing_t0` 283 为缓存字段问题。  
2. `no_history` 663 需临床确认：是真无 history，还是 mrn/sc_pid 关联不全。  
3. fluid 四态无历史落盘 → 仅单测。  
4. **未**改变正式分母计算代码；分母变化仅当重新 rebuild 后由新 I1 生效。
