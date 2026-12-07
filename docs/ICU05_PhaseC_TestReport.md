# ICU-05 阶段C 测试报告

> 执行环境：本地 Python + pytest；无生产库写入

## 1. 新建测试

| 文件 | 用例数 | 结果 |
|------|--------|------|
| `tests/test_icu05_first5_diag.py` | 23 | **全部通过** |
| `tests/test_icu05_fluid_infer.py` | 18 | **全部通过** |

### 1.1 诊断覆盖（任务书 5.1）

| 场景 | 结果 |
|------|------|
| 本次住院、T0 前、前五有感染 | ✅ matched=True |
| 仅第六/第七条感染 | ✅ 不通过 |
| history 仅 3 条 | ✅ used=3 |
| clinical/admission/discharged 不补足 | ✅ 仅 history |
| time &lt; admission / &gt; T0 / =T0 | ✅ |
| time 缺失 | ✅ INVALID_TIME |
| admission/T0 缺失 | ✅ 不自动阳性 |
| 排除脓毒症 / 脓毒症待排 | ✅ 不阳 |
| 否认糖尿病，肺部感染 | ✅ 仍阳 |
| 阳+阴冲突 | ✅ conflict=True |
| 同 time 确定性排序 | ✅ |
| 第六条变化不影响门控 | ✅ |
| 遗留字符串路径否定 | ✅ |

### 1.2 补液四态覆盖（任务书 5.2）

| 场景 | 结果 |
|------|------|
| C3 实际达标 | ACTUAL_COMPLETED |
| C3 未达标 + 双正常 | INFERRED_COMPLETED |
| 有执行但未达原标准 + 双正常 | INFERRED（c3=False） |
| C1/C2 触发且 C3 不足 | NOT_COMPLETED |
| C1/C2 任一 None | UNDETERMINED |
| 乳酸/MAP 缺失 | 不推定 |
| MAP=70 / 乳酸=4 边界 | 与 C1/C2 一致 |
| 出窗时间 | same_icu_stay=False |
| 无虚假 drugExe | ✅ |
| 不改 K1/K2 | ✅ |
| ACTUAL vs INFERRED 可区分 | ✅ |
| step3 映射不变 | ✅ |

## 2. 回归

```
pytest tests/ --ignore=test_sofa_real_db --ignore=test_mongo_performance --ignore=test_exclusion_isolated_mongo
→ 421 passed
```

| 套件 | 结果 |
|------|------|
| ICU-05 audit / bundle / candidate / round2-4 | 通过 |
| Bundle window contract | 通过（允许 diagnosis_selection 键） |
| ICU-08 pf_avg_diag 等 | 通过 |
| exclusion_isolated_mongo | **环境错误**：缺 mongod 可执行文件（与本改造无关） |

### 测试调整说明（非删除）

1. `test_window_contract`：顶层键集增加 `diagnosis_selection`（阶段C证据字段）。  
2. `test_round4_fixes::test_official_uses_old_criteria`：原断言源码含字面量 `k1`，**origin/master 的 `_compute_icu05` 亦无**（早已改为 `septic_shock_confirmed`）；改为断言 `official_den_patients` + `septic_shock_confirmed`，保持 shadow 语义测试意图。

## 3. 结论

- 新规则单测全绿  
- 既有 ICU-05/Bundle/其他指标回归全绿  
- 无生产数据写入  
- **可进入用户验收**
