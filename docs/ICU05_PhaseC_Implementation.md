# ICU-05 阶段C 实施报告

> 分支：`feature/icu05-diagnosis-fluid-state`  
> 基线：`86e6803`（= origin/master）+ 保留工作区原有未提交改动  
> 未推送 GitHub、未改业务库数据

---

## 1. 修改文件清单（本阶段 Phase C 相关）

| 文件 | 改动 |
|------|------|
| `config/bundle_rules.py` | 增加 `DIAG_RULE_VERSION=1.1.0`、`FLUID_RULE_VERSION=1.0.0`；保留 `DIAG_MATCH_LIMIT=5`、`FLUID_DEFAULT_IF_NORMAL`、`SHOCK_RULE` 等 |
| `scoring/bundle_engine.py` | ① `select_first_n_diagnoses` 结构化前五条 ② `judge_I1` 否定/极性 ③ `classify_fluid_completion` + `build_fluid_evidence` 四态 ④ `judge_bundle_finish_v3` 附加四态（**不改 step3 阈值语义**）⑤ `judge_bundle_v3` 挂载 diagnosis_selection |
| `db.py` | `judge_bundle_v3_for_patient` 加载 `diagnosisHistoryList`+`admissionTime`，调用结构化选择；窗口补充 `lactate_max_time`/`map_min_time` |
| `tests/test_icu05_first5_diag.py` | **新建** 23 例 |
| `tests/test_icu05_fluid_infer.py` | **新建** 18 例 |
| `tests/test_bundle_window_contract.py` | 顶层 keys 增加 `diagnosis_selection` |
| `tests/test_round4_fixes.py` | 陈旧断言 `k1 in source` → `septic_shock_confirmed`（origin 即无内联 k1，非本阶段引入） |
| `docs/ICU05_PhaseC_*.md` | 本报告与 Precheck/TestReport |
| `scripts/icu05_phaseC_history_validate.py` | 只读历史验证脚本 |
| `tools/out/icu05_phaseC_history_validation.csv` | 脱敏结果 |

**未改：** SHOCK_RULE、K1/K2、T0、窗口时长、C1/C2/C3 阈值、I2/I3、候选通道、`CANDIDATE_ENGINE_MODE`、ICU-08、业务库。

---

## 2. 规则变化说明

### 2.1 诊断前五条

| 项 | 旧 | 新 |
|----|----|----|
| 来源 | clinical+admission+discharged+history 拼接再截断 | **仅 `diagnosisHistoryList`** |
| 排序 | 字段拼接顺序 | **`time` 升序**，同 time 用原 index |
| 时间过滤 | 无 | **admissionTime ≤ time ≤ T0** |
| 条数 | 字符串 split 前 5 | 结构化前 **5**（不足按实际） |
| 否定 | 子串可能误阳 | **单句极性**；「排除脓毒症」不阳；「否认糖尿病，肺部感染」仍阳 |
| 冲突 | 无 | `diagnosis_conflict=true` 供复核 |
| 关键词 | 未改 | 仍用 `INFECTION_DIAG_KEYWORDS` 等原配置 |

### 2.2 补液四态

优先级（任务书 4.4）：

```
C3 实际达标          → ACTUAL_COMPLETED
双正常且 FLUID_DEFAULT → INFERRED_COMPLETED
step3=False          → NOT_COMPLETED
否则                 → UNDETERMINED
```

- **step3 映射不变**：ACTUAL/INFERRED→True，NOT→False，UNDETERMINED→None  
- 证据：乳酸/MAP 值、时间、阈值 4/70、`map_source=param_nibp_m`、规则版本  
- **不写 drugExe**、不改 K1/K2  

---

## 3. 最终报告 18 问

| # | 问题 | 答案 |
|---|------|------|
| 1 | 严格用 diagnosisHistoryList？ | **是**（结构化路径） |
| 2 | time 升序？ | **是**（+原 index 次级） |
| 3 | 过滤 admission 前？ | **是** |
| 4 | 过滤 T0 后？ | **是**（T0 含等号允许） |
| 5 | 只取前五条？ | **是** `DIAG_MATCH_LIMIT=5` |
| 6 | 不足五条按实际？ | **是** |
| 7 | 不用 clinical/admission/discharged 补足？ | **是** |
| 8 | 修复否定误阳？ | **是**（单句极性） |
| 9 | 保留 I2/I3？ | **是** |
| 10 | 保留 C1/C2/C3？ | **是**（阈值未改） |
| 11 | 实现四态？ | **是** |
| 12 | 可追溯乳酸/MAP/补液？ | **是**（证据字段） |
| 13 | 推定不写 drugExe？ | **是** |
| 14 | K1/K2/SHOCK_RULE 不变？ | **是** |
| 15 | 改 ICU-05 分母？ | **可能间接变化**：I1 更严（仅 history）→ 部分仅靠临床诊断字符串进 I1 的病例 I1 变 false，但仍可经 I2/I3 过感染门控；**正式分母模式未改** |
| 16 | 改原有完成率公式？ | **否** |
| 17 | 影响 ICU-08 等？ | **否**（回归 421 passed） |
| 18 | 未通过/未验证？ | 见 TestReport；历史 fluid 四态因 detail 无 c1/c2/c3 字段无法离线统计 |

**分母若变化：** 来源是已确认的「仅前五条 history + 时间窗」规则，不是人为调数。逐病例见脱敏 CSV `delta_dx=old_only`。

---

## 4. 回滚

```bash
git checkout master
# 或
git revert <phaseC commits>   # 若已提交
# 工作区未提交时：仅还原本阶段文件
git checkout -- icu-quality-backend/scoring/bundle_engine.py \
  icu-quality-backend/db.py \
  icu-quality-backend/config/bundle_rules.py
# 注意：会同时失去同文件中用户其它未提交改动 → 推荐先 git stash push -m phaseC 单独管理
```

当前 Phase C 与用户其它未提交改动**同文件混存**，建议验收后一并提交到本分支（不 push）。

---

## 5. 验收状态

- 单元测试：**41 新 + 249 ICU05相关 + 全量 421 passed**（排除需 mongod 二进制的 isolation 测试）  
- 历史只读：见 `ICU05_PhaseD_ReadOnly_Validation.md`  
- **等待用户验收（阶段C-8）**
