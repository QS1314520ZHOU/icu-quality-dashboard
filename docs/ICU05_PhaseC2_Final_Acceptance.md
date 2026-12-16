# ICU-05 阶段 C.2 最终验收审计

> 分支：`feature/icu05-diagnosis-fluid-state`  
> HEAD：`16a0f9df596e6c352360c0d84f297341ca7027c8`（阶段C）  
> 基线：`86e6803` = origin/master  
> 模式：**只读检查 / 测试 / 分析**；未改业务代码、未写库、未 push、未部署、未重建分母  
> 日期：2026-12-07

---

## 1. 检查范围与执行命令

### 1.1 实际执行

```bash
git branch --show-current
git log --oneline --decorate -10
git status --short
git show --stat --oneline 16a0f9d
git diff
git diff --cached

cd icu-quality-backend
pytest tests/test_icu05_first5_diag.py tests/test_icu05_fluid_infer.py \
  tests/test_icu05_audit.py tests/test_icu05_2026_audit.py \
  tests/test_bundle_independence.py tests/test_bundle_window_contract.py \
  tests/test_candidate_engine.py tests/test_round2_fixes.py \
  tests/test_round3_fixes.py tests/test_round4_fixes.py \
  tests/test_nonetype_v3_fixes.py tests/test_infection_site.py \
  tests/test_icu08_pf_avg_diag.py -q

pytest tests/ -q --ignore=tests/test_sofa_real_db.py \
  --ignore=tests/test_mongo_performance.py \
  --ignore=tests/test_exclusion_isolated_mongo.py
```

另：只读分析 `tools/out/icu05_phaseC1_fluid_validation.csv`（240 例）与诊断审计 CSV。

---

## 2. 诊断规则最终审计

代码：`scoring/bundle_engine.py` `select_first_n_diagnoses` / `judge_I1_infection_diag`；`db.py` `judge_bundle_v3_for_patient`。

| # | 要求 | 结论 | 证据 |
|---|------|------|------|
| 1 | 仅 `diagnosisHistoryList` | **通过** | `diagnosis_source="diagnosisHistoryList"`；selection 只吃 history 参数 |
| 2 | 仅本次住院 | **通过（有条件）** | `time ≥ admissionTime`；admission 取 `patient.admissionTime`，**不**静默回退 ICU 入科 |
| 3 | `admission ≤ time ≤ T0` | **通过** | `TIME_BEFORE_ADMISSION` / `TIME_AFTER_T0`；`=` T0 允许 |
| 4 | time 升序 | **通过** | `sort(key=(time, index))` |
| 5 | 前五条 / 不足按实际 | **通过** | `DIAG_MATCH_LIMIT=5`，`used = eligible[:n]` |
| 6 | 不用 clinical/admission/discharged 补足 | **通过** | selection 不读这些字段；无 history → `no_history`，I1 不自动阳 |
| 7 | 否定不误阳 | **通过** | `_clause_polarity`：同句含否定+感染 → negative；单测「排除脓毒症」False |
| 8 | 阳+阴冲突可复核 | **通过** | `diagnosis_conflict=True`（I1 仍可为 True 供门控，冲突进证据） |
| 9 | I1 与休克确诊通道不混淆 | **通过** | I1 用 `INFECTION_DIAG_KEYWORDS`；休克仍 `SHOCK_RULE`+K1/K2，见 §4 |
| 10 | I2/I3 可独立满足感染门控 | **通过** | `has_infection = i1 or i2 or i3` |
| 11 | `I1 OR I2 OR I3` | **通过** | `bundle_engine.py` ~L822–827 |

### 边界

| 边界 | 行为 |
|------|------|
| 缺 admissionTime | `missing_admission_time`，I1 不自动阳 |
| 缺 T0 | `missing_t0` / 入口 `NO_T0` |
| time 空/非法 | `INVALID_TIME` 排除 |
| time 字符串 | `_coerce_dt` 解析 ISO/常见格式 |
| 重复诊断 | 按 (time, index) 稳定排序；同 time 不乱序 |
| 第六条不同诊断 | 不进 `used`，不影响 I1 |

### 遗留注意（非失败）
- 无 history 时 `diagnosis_text` 仍可能含 clinical 字符串供**候选引擎**使用，但 **I1 走 selection 不因此自动阳**（与任务书一致）。  
- C.1：663/1441 为 `field_absent` → I1 假，可仍走 I2/I3。

---

## 3. 补液四态最终审计

代码：`classify_fluid_completion` / `build_fluid_evidence` / `judge_bundle_finish_v3`；数据链 `get_bundle_data_v2` → `v3.bundle_1h`。

| # | 要求 | 结论 | 证据（240 例 CSV） |
|---|------|------|---------------------|
| 1 | ACTUAL = 原 C3 达标 | **通过** | ACTUAL 51 例 **全部 c3=True** |
| 2 | INFERRED = C1∧C2 明确 False | **通过** | INFERRED 61 例 **全部 c1=False 且 c2=False**；`inferred_bad=0` |
| 3 | C1/C2 缺失不得推定 | **通过** | c2 缺失 132 中 **INFERRED=0** |
| 4 | NOT = 原触发且 C3 未达标 | **通过** | NOT 60 例 step3 全为 False |
| 5 | UNDETERMINED 保留缺失 | **通过** | UNDETERMINED 68 例 step3 全为 None（CSV 空） |
| 6 | 实际优先于推定 | **通过** | 优先级 `c3 is True → ACTUAL` 先于 infer |
| 7 | 双正常+未达 C3 ≠ ACTUAL | **通过** | 双正常且 c3≠True → INFERRED；INFERRED 中 `actual_ev=0`、`c3 true=0` |
| 8 | 不写 drugExe | **通过** | 仅结果字段；单测断言无 drugExe；未改 db 写路径 |
| 9 | step3 映射正确 | **通过** | ACTUAL/INFERRED→True，NOT→False，UNDETERMINED→None；CSV 校验 |
| 10 | 新旧 step3 一致 | **通过** | **mismatch = 0 / 240** |

### 3.1 C2 缺失 132/240 原因

| 项 | 说明 |
|----|------|
| C2 定义 | `lactate_max ≥ 4` 为 True；**`lactate_max is None` → C2 缺失** |
| 数据源 | `bGATemp` `param_bg_Lac`，窗口 **T0~T0+窗**，`valid=valid` |
| 缺失含义 | **该 Bundle 窗内没有有效乳酸数值**（未测、无效、不在窗内） |
| 分布 | 8月 47 / 9月 42 / 10月 43（三期均匀） |
| 缺失时 c1 | False 84 / True 47 / 空 1 |
| 缺失时四态 | UNDETERMINED 68、NOT 36、ACTUAL 28、**INFERRED 0** |

**解读：** C2 缺失≠乳酸正常；引擎正确禁止推定。ACTUAL 28 例是在 C1 触发或双路径下 **C3 已实际达标**（优先级第一），不依赖 C2=False。

### 3.2 61 例 INFERRED 全部证据合格

- c1=False 且 c2=False：**61/61**  
- actual_fluid_evidence：**0**（未伪装实际补液）  
- c3=True：**0**（未达原 C3，故非 ACTUAL）

### 3.3 240 例抽样方式与代表性（不得外推）

| 项 | 值 |
|----|-----|
| 时间范围 | **2026-08、2026-09、2026-10** |
| 每期样本 | 从 `get_bundle_data_v2` 分母中筛 **有 `v3.bundle_1h`** 者，**每期最多 80** |
| 实际 | Aug 80 / Sep 80 / Oct 80 = **240** |
| 选择条件 | 非随机；优先「已算出 bundle_1h」的病例 |
| 有 bundle 的分母 | Aug 154 / Sep 153 / Oct 141（各期未全取） |

**代表性限制：**
1. **不是** 1441 例诊断审计总体，**不是**全部历史。  
2. 仅 3 个月、仅 ICU-05-1h 分母中已产出 1h bundle 者。  
3. 无 v3.bundle_1h 的分母未入样（可能数据更差/未算完）。  
4. **禁止**将 51/61/60/68 当作全院或全历史四态总体率。

---

## 4. 回归测试结果

| 集合 | 通过 | 失败 | 跳过 | 说明 |
|------|------|------|------|------|
| 阶段C 新测 + ICU05/Bundle/ICU08 相关（13 文件） | **258** | 0 | 0 | 含 first5 23 + fluid 18 |
| 全量（排除 3 个环境依赖文件） | **421** | 0 | 0 | |
| `test_sofa_real_db` / `test_mongo_performance` | — | — | **未执行** | 需真实库/性能环境 |
| `test_exclusion_isolated_mongo` | — | — | **未执行** | 需 mongod 可执行文件（WinError 2） |

历史失败：无与本阶段相关的失败。  
**未为过测改业务代码。**

---

## 5. 原规则保护摘要

详见 `ICU05_PhaseC2_Rule_Protection_Audit.md`。

关键结论：
- `bundle_rules` **仅新增** DIAG/FLUID 版本与 FLUID_DEFAULT/DIAG_MATCH；**SHOCK_RULE=s3、A1/B2/窗口未改**  
- **K1/K2/C1/C2/C3 函数阈值未改**（代码+单测）  
- 感染门控仍 I1∨I2∨I3  
- 候选/正式分母收紧在 **未提交** 的 summary/candidate_rules（非 16a0f9d）

---

## 6. Git 安全摘要

详见 `ICU05_PhaseC2_Git_Safety_Plan.md`。

- 16a0f9d 含阶段C + 同文件先前未提交内容交叉  
- 调查表/ICU-08/summary 等仍在工作区未提交  
- 提供安全拆分方案，**本次不执行**

---

## 7. 尚未解决

1. 663 例无 `diagnosisHistoryList` 字段（数据源完整性，非规则）。  
2. 240 例 fluid 样本代表性有限。  
3. C2 缺失 132 例需临床确认是否「窗内未测乳酸」。  
4. 工作区混合改动待人工分批提交。  
5. 正式分母 rebuild **未做**（禁止）。

---

## 8. 最终验收建议

| 项 | 建议 |
|----|------|
| 诊断前五条 + 否定 + I1/I2/I3 | **建议通过**（代码+单测+边界齐全） |
| 补液四态 + step3 不变 | **建议通过**（240 例 0 不一致；INFERRED 证据合格） |
| 原规则保护 | **建议通过**（见对照表） |
| 历史四态分布外推 | **不通过/不建议**（抽样不代表总体） |
| Git 纯净度 | **有条件通过**（有交叉混合，需按方案后续拆分） |
| 生产启用 | **待**：人工确认 no_history 策略 + 择期 rebuild 分母 |

**总体：代码级验收建议通过；统计外推与 Git 纯度需人工附条件确认。**
