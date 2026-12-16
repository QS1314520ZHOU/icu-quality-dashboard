# ICU-05 阶段A只读分析 + 阶段B规则方案

> 状态：**只读分析完成，规则方案待确认；未修改代码、未写库**  
> 范围：ICU-05 Bundle V3 诊断门控（前五条）+ 补液完成判定  
> 日期：2026-12-07  
> 约束：不创造与 Bundle V3 冲突的第二套质控基准

---

# 第一部分：只读分析报告

## 1. 当前 ICU-05 诊断关键词完整清单

**禁止自行增删**；以下均为仓库现有配置原文。

### 1.1 I1 感染证据（Bundle 门控，宽口径）

位置：`scoring/bundle_engine.py` → `INFECTION_DIAG_KEYWORDS`

| 关键词 |
|--------|
| 脓毒 |
| 败血 |
| 感染性休克 |
| 感染 |
| 肺炎 |
| 腹膜炎 |
| 脑膜炎 |
| 蜂窝织炎 |
| 脓肿 |
| 化脓 |
| 尿路感染 |
| 胆管炎 |
| septic |
| sepsis |
| infection |

用途：`judge_I1_infection_diag()` → 感染门控 I1（I1/I2/I3 任一即可过门）。

### 1.2 脓毒性休克明确诊断（候选引擎通道 A）

位置：`config/candidate_rules.py` → `SEPTIC_SHOCK_DIAGNOSIS_KEYWORDS`

| 关键词 |
|--------|
| 脓毒性休克 |
| 感染性休克 |
| 脓毒症休克 |
| 败血症休克 |
| septic shock |
| septic_shock |

### 1.3 仅脓毒症诊断（需再配休克信号）

位置：`config/candidate_rules.py` → `SEPSIS_ONLY_DIAGNOSIS_KEYWORDS`

| 关键词 |
|--------|
| 脓毒症 |
| 败血症 |
| 脓毒血症 |
| sepsis |

### 1.4 否定诊断

位置：`config/candidate_rules.py` → `DIAGNOSIS_NEGATIVE_KEYWORDS`

| 关键词 |
|--------|
| 排除脓毒症 |
| 排除感染 |
| 脓毒症待排 |
| 感染待排 |
| 不支持脓毒症 |
| 非脓毒性 |
| 非感染性休克 |
| 排除 |
| 待排 |
| 否认 |
| 不考虑 |
| 既往史 |

### 1.5 分母确诊正则（db 种子/分母）

位置：`db.py` → `SEPSIS_DIAG_KEYWORDS`（正则串）

```
感染性休克|脓毒性休克|脓毒症休克|脓毒血症|败血症|脓毒症|septic shock|sepsis
```

### 1.6 cg 变体确诊关键词

位置：`config/bundle_rules.py` → `CG_CONFIRM_DIAG_KEYWORDS`

```
("脓毒血症", "败血症", "感染性休克")
```

### 1.7 关键词与代码位置对照

| 清单 | 文件 | 符号 | 消费方 |
|------|------|------|--------|
| I1 感染宽词 | `scoring/bundle_engine.py` | `INFECTION_DIAG_KEYWORDS` | `judge_I1_infection_diag` |
| 休克明确诊断 | `config/candidate_rules.py` | `SEPTIC_SHOCK_DIAGNOSIS_KEYWORDS` | `classify_candidate` |
| 仅脓毒症 | 同上 | `SEPSIS_ONLY_DIAGNOSIS_KEYWORDS` | 同上 |
| 否定 | 同上 | `DIAGNOSIS_NEGATIVE_KEYWORDS` | 候选引擎否定过滤 |
| 分母正则 | `db.py` | `SEPSIS_DIAG_KEYWORDS` | diseaseDiagnosis / ZYBR 种子 |
| cg 确诊 | `config/bundle_rules.py` | `CG_CONFIRM_DIAG_KEYWORDS` | `_apply_cg_confirm_time` |
| 前 N 条限制 | `config/bundle_rules.py` | `DIAG_MATCH_LIMIT=5` | `take_first_n_diagnoses` 等 |

**结论：诊断名称清单完整存在，无需编造。**  
主任「指定诊断」若指**感染门控 I1**，应用 §1.1；若指**脓毒症/休克确诊**，应用 §1.2+§1.3。**方案默认：I1 门控用 §1.1，候选/确诊用 §1.2–1.3，两套不混用。**

---

## 2. 前五条诊断真实数据结构

### 2.1 `patient.diagnosisHistoryList[]`

本地抽样（2026-10 科室在科）：

| 字段 | 类型 | 示例 | 说明 |
|------|------|------|------|
| `diagnosis` | str | `意识障碍` | 诊断文本 |
| `time` | datetime | `2026-10-01 12:44:39` | **明确顺序时间戳** |
| `editor` | str | `数据导入` | 写入来源 |

- **有 `time`，无 `seq/order/index` 字段**  
- 单条样本 `time` 升序成立  
- 同患者可多条（结构一致）

### 2.2 其它诊断字段（同 patient 文档）

| 字段 | 形态 |
|------|------|
| `clinicalDiagnosis` | 管道符分隔字符串 `A\|B\|C` |
| `admissionDiagnosis` | 同上 |
| `dischargedDiagnosis` | 同上 |
| `diagnosisHistoryList` | 对象数组，**带 time** |

### 2.3 当前「前五条」实现（已存在但有缺陷）

| 位置 | 行为 |
|------|------|
| `bundle_rules.DIAG_MATCH_LIMIT` | **= 5** |
| `bundle_engine.take_first_n_diagnoses` | 对**已拼接字符串**按 `\|；;` 切开再取前 5 |
| `db._patient_diagnosis_text` | clinical→admission→discharged→history 顺序拼，history 限 5，再整体截 5 |
| `db` icu_rule 建 `diagnose` | clinical/admission 拆段 + history 前 5，去重后截 5 |
| `judge_bundle_v3_for_patient` | 入口 `take_first_n_diagnoses(diagnosis_text)` |

**缺陷（分析结论）：**

1. **顺序不以 `diagnosisHistoryList.time 为准**：先塞 clinical/admission 大字符串，history 再追加，再截断 → 「前五条」≠ 临床按时间的前五条。  
2. **既往/出院诊断**可能进入 `_patient_diagnosis_text`（含 dischargedDiagnosis）。  
3. **否定词**在 I1 宽词路径上：`排除脓毒症` 含子串 `脓毒` → **可能误阳性**（I1 现未做否定优先）。  
4. 多字段拼接后按 `|` 再截 5，**条数语义混乱**。

### 2.4 当前排序依据（结论）

| 来源 | 排序 |
|------|------|
| `diagnosisHistoryList` | **有 `time`，应按 time 升序 = 临床前五条**；库内未见 seq |
| clinical/admission 字符串 | 仅有书写顺序，**无独立序号** |
| 现有代码 | **未按 time 排序**，按字段拼接顺序截断 |

**修改前必须采用的排序（方案）：**  
1. 优先 `diagnosisHistoryList` 按 **`time` 升序** 取前 5 条有效 `diagnosis`  
2. 无 history 时：再考虑 `clinicalDiagnosis` / `admissionDiagnosis` 的分段顺序（需主任确认是否计入「前五条」）  
3. **不使用** dischargedDiagnosis、其它住院、time &lt; 本次 ICU/住院的相关诊断  

---

## 3. 补液 / 乳酸 / 血压现状（Bundle V3）

### 3.1 乳酸

| 项 | 现状 |
|----|------|
| 数据源 | `bGATemp` → `bedsides.code=param_bg_Lac`，`valid='valid'`，`fVal` |
| 单位 | mmol/L（临床常规；代码无换算） |
| 初始 | time ≤ T0+1h 的最近一条 |
| 窗口最高 | T0~T0+6h `lactate_max` |
| **C2 触发** | **`lactate_max ≥ 4`** → 需补液 C3 |
| **乳酸正常（本方案）** | **窗口内 `lactate_max < 4` 且有值**（与 C2 互补） |
| K1 休克 | `lactate_initial ≥ 2`（**不改休克标准**） |
| 复测（6h） | T0+1h 后有 recheck，否则 6h finish→None |

### 3.2 血压（已核实为 MAP，非 SBP）

| 项 | 现状 |
|----|------|
| 字段 | **`bedside.code=param_nibp_m`**（无创平均动脉压 MAP） |
| 未使用 | `param_map` / `param_abp_m` 库内 0 条 |
| 窗口 | **T0 ~ T0+6h**，`valid=True`，`strVal>0` |
| 取值 | **窗口内最小值 `map_min`** + `map_time` |
| **C1 触发** | **`map_min < 70`** → 需补液 |
| **血压正常（本方案）** | **`map_min ≥ 70` 且有值** |
| S3 门控 | 同一 `map_min < 70`（休克确认用，**不改**） |

**结论：血压必须用 MAP（`param_nibp_m`），不得混用 SBP。**

### 3.3 液体执行（ACTUAL）

| 窗口 | 条件 | 代码 |
|------|------|------|
| 1h | `has_fluid_1h`：T0~T0+1h 有晶体/胶体 `drugExe` | `judge_C3_1h_fluid` |
| 3h | `fluid_3h_ml ≥ 1500` | `judge_C3_3h_fluid` |
| 6h | `fluid_6h_ml ≥ 1500` + 复测乳酸 | 同上 + recheck |

`FLUID_SCOPE=crystalloid_colloid_only`。

### 3.4 现有「双正常→补液完成」（半成品）

`bundle_rules.FLUID_DEFAULT_IF_NORMAL = True`  
`judge_bundle_finish_v3`：若 **C1 is False 且 C2 is False** → `step3=True`（不看液量）。

| 与主任要求差距 | 说明 |
|----------------|------|
| 缺四态枚举 | 仅 True/False/None，无 ACTUAL/INFERRED/… |
| 缺推定证据 | 不记录乳酸值/时间、MAP 值/时间、阈值、规则版本 |
| 缺同住院校验 | 窗口已绑 T0，但未在结果里显式输出同次住院证明 |
| 缺失处理 | C1/C2 为 None 时 step3=None → 对应 UNDETERMINED，**方向正确** |
| 前端/统计 | 无法区分实际补液 vs 推定补液 |

**已有状态体系：**  
- `missing_policy.py` 是 SOFA 缺失策略，**不是**补液完成枚举  
- Bundle 仅有 `finish: True/False/None` + `reasons`  
- **无** ACTUAL_COMPLETED 等枚举 → 可**扩展** Bundle 结果，不另起质控体系

---

## 4. 诊断与住院隔离现状

| 路径 | 现状 |
|------|------|
| icu_rule 建 diagnose | 仅当前 `patient` 文档字段 + history **未按 time 排序** |
| `take_first_n_diagnoses` | 截字符串，不区分住院 |
| 其它住院 | 未显式按 `admissionTime/icuAdmissionTime` 过滤 history.time |
| diseaseDiagnosis 种子 | 按 pid 关联当前 patient，相对安全 |

---

# 第二部分：阶段B规则方案（待确认，不改代码）

## A. 诊断筛选（前五条）

### A.1 目标流程

```
读取当前住院 patient
  → 取 diagnosisHistoryList
  → 过滤：time 非空；且 time 落在本次住院相关区间
         （建议：time ≥ admissionTime 或 ≥ icuAdmissionTime - 宽限期；
          确认前默认：time ≥ admissionTime，且同一 mrn/pid）
  → 按 time 升序
  → 取前 DIAG_MATCH_LIMIT=5 条有效 diagnosis
  → 若 history 不足 5 条：
        可选（待确认）：再按 clinical/admission 分段顺序补足至 5
  → 否定检测：任一条命中 DIAGNOSIS_NEGATIVE_KEYWORDS → 否定优先
  → 与已确认关键词匹配（I1 用 §1.1；确诊用 §1.2/1.3）
  → 输出：命中词、第几条、time、来源字段、是否否定
```

### A.2 规则表

| rule_id | rule_name | 条件 | 数据源 | 时间窗 | 动作 | 人工 | 启用 |
|---------|-----------|------|--------|--------|------|------|------|
| **R-DX5-001** | 诊断排序 | history 按 `time` 升序 | diagnosisHistoryList | 本次住院 | 定义前五条 | 否 | **是** |
| **R-DX5-002** | 前五条截断 | 仅 index 0..4 参与门控 | 同上 | 同上 | 第 6+ 条忽略 | 否 | **是** |
| **R-DX5-003** | I1 关键词命中 | 前五条任一命中 §1.1 | 同上 | 同上 | I1=true；记录 hit_index/time | 否 | **是** |
| **R-DX5-004** | 否定优先 | 前五条命中 §1.4 否定 | 同上 | 同上 | I1 不因该条为 true；若无其它阳性 → I1=false；否定+阳性并存 → 标记 conflict 供复核 | 否定+阳性并存时 **是** | **是** |
| **R-DX5-005** | 住院隔离 | history.time &lt; admissionTime 或其它住院 | 同上 | 本次 | **不参与**前五条 | 否 | **是** |
| **R-DX5-006** | 追溯 | 保存 matched_diagnosis, index, time, source | — | — | 写入 v3 证据 | 否 | **是** |
| **R-DX5-007** | 不足五条 | history&lt;5 | 同上 | — | 用已有条数；**不**把出院诊断自动补进（默认） | 否 | **是** |
| **R-DX5-008** | clinical 补足（可选） | history&lt;5 时是否用 clinical 分段补 | patient 临床诊断 | 本次 | **待确认** | **是** | **否（默认关）** |

**明确不改：** 关键词列表内容；休克 `SHOCK_RULE`；I2/I3。

### A.3 修改点（阶段C 预告，本阶段不实施）

| 文件 | 改动 |
|------|------|
| `db.py` 建 diagnose / `_patient_diagnosis_text` | 统一「按 time 排序前五」helper |
| `bundle_engine.take_first_n_diagnoses` | 支持结构化 list[dict] 或保证调用方已按 time 排序 |
| `judge_I1` | 否定优先 + 返回 hit 证据 |
| 测试 | 第六条命中不影响；否定不误命中 |

---

## B. 补液完成四态

### B.1 阈值（沿用 Bundle V3，不新造）

| 项 | 值 | 来源 |
|----|-----|------|
| 乳酸正常 | `lactate_max < 4` mmol/L，且窗口内有值 | C2 补集 |
| 血压正常 | **MAP** `map_min ≥ 70` mmHg，且有值 | C1 补集 |
| 窗口 | 与对应 bundle 窗一致：1h/3h/6h 使用 **该窗** 内 MAP 与乳酸（或与现网一致的 T0~窗末） | 现网 map 取 T0~T0+6h；**方案：推定用与 step3 相同的评估窗** |
| 同次住院 | 所有 MAP/乳酸 time ∈ [T0, T0+窗口] 且 pid=本次 sc_pid | 现网查询已限窗 |

**乳酸/血压缺失 → 不得推定完成。**  
**任一异常 → 不走推定，走原 C3 实际补液逻辑。**

### B.2 四态定义（扩展 Bundle 结果，不新建质控体系）

| 状态 | 含义 |
|------|------|
| **ACTUAL_COMPLETED** | 存在实际补液证据（1h has_fluid / 3h·6h ≥1500ml）且 step3 因 C3 为真 |
| **INFERRED_COMPLETED** | 乳酸正常 ∧ 血压正常，`FLUID_DEFAULT_IF_NORMAL` 推定 step3=true |
| **NOT_COMPLETED** | 触发 C1/C2 且 C3 不足（或 step3=False） |
| **UNDETERMINED** | 乳酸或 MAP 缺失/无法判定（step3=None 等） |

映射：

```
if c1 is False and c2 is False and FLUID_DEFAULT_IF_NORMAL:
    step3 = True
    fluid_completion = INFERRED_COMPLETED   # 即使 c3 为 True 也可标 ACTUAL 优先？
→ 优先级建议：
    1) 若 C3 实际达标 → ACTUAL_COMPLETED（并可另标 inferred 若双正常）
    2) elif 双正常推定 → INFERRED_COMPLETED
    3) elif step3 False → NOT_COMPLETED
    4) else → UNDETERMINED
```

**主任规则：双正常 → 推定完成；若同时也有实际补液，建议标 ACTUAL_COMPLETED（更真实），并在字段 `inferred_by_normal_vitals=true` 保留推定标记。**  
**待确认此优先级。**

### B.3 INFERRED_COMPLETED 必存字段

```json
{
  "fluid_completion": "INFERRED_COMPLETED",
  "inferred_by_normal_vitals": true,
  "inference_rule_id": "R-FLUID-INFER-001",
  "inference_rule_version": "1.0.0",
  "lactate_value": 1.8,
  "lactate_time": "...",
  "lactate_normal_threshold": 4,
  "map_value": 82,
  "map_time": "...",
  "map_normal_threshold": 70,
  "map_source": "param_nibp_m",
  "window": "1h|3h|6h",
  "t0": "...",
  "same_icu_stay": true,
  "actual_fluid_evidence": false
}
```

**禁止：** 伪造 `has_fluid` / 液体量；推定不得写入 drugExe。

### B.4 规则表

| rule_id | rule_name | 条件 | 数据源 | 窗口 | 动作 | 人工 | 启用 |
|---------|-----------|------|--------|------|------|------|------|
| **R-FLUID-001** | 实际补液 | 现网 C3 | drugExe | 1h/3h/6h | ACTUAL_COMPLETED | 否 | **是** |
| **R-FLUID-INFER-001** | 双正常推定 | `map_min≥70` ∧ `lactate_max<4`，均有值，同 T0 窗 | bedside MAP + bGATemp Lac | 与 step3 窗一致 | INFERRED_COMPLETED，step3=true | 否 | **是**（`FLUID_DEFAULT_IF_NORMAL`） |
| **R-FLUID-002** | 任一异常 | C1 或 C2 为 true | 同上 | 同上 | 不推定；走 C3 | 否 | **是** |
| **R-FLUID-003** | 数据缺失 | C1 或 C2 为 None | 同上 | 同上 | UNDETERMINED；**不**默认正常 | 否 | **是** |
| **R-FLUID-004** | 时间/住院不符 | 记录 time 不在 [T0, 窗末] 或非本次 pid | 同上 | 同上 | 不计入推定；UNDETERMINED 或剔除该条 | 否 | **是** |
| **R-FLUID-005** | 不改休克 | 推定补液 **不影响** K1/K2/SHOCK_RULE | — | — | 休克仍按原逻辑 | 否 | **是** |

### B.5 与现网兼容

| 保留 | 说明 |
|------|------|
| T0、1h/3h/6h 窗 | 不变 |
| 感染门控、休克确认 | 不变 |
| 乳酸/升压药/液体查询 | 不变；仅增加结果字段 |
| missing_policy | 不动（仍服务 SOFA） |
| 分子分母 | step3 语义仍 True/False/None；分子分母统计口径不变；**新增字段仅标注完成方式** |

**推定完成 ≠ 实际补液记录；≠ 排除脓毒症。**

---

## C. 历史数据验证方案（阶段D，只读）

### C.1 抽样

- 库：SmartCare 只读  
- 周期：建议 2026-08 ~ 2026-10（或主任指定）  
- 样本：先 100~300 例进过分母/或有 T0 的病例，不足则全量  

### C.2 必须覆盖 13 类（任务书）

| # | 场景 | 预期 |
|---|------|------|
| 1 | 前五条命中 | I1/确诊通过（视关键词集） |
| 2 | 第六条命中、前五不中 | **不通过**（新）；旧可能通过 |
| 3 | 前五否定 | 不误阳性 |
| 4 | 乳酸正常+MAP正常 | INFERRED_COMPLETED |
| 5 | 乳酸异常+MAP正常 | 不推定 → C3 |
| 6 | 乳酸正常+MAP异常 | 不推定 → C3 |
| 7 | 双异常 | 不推定 → C3 |
| 8 | 乳酸缺失 | UNDETERMINED |
| 9 | MAP缺失 | UNDETERMINED |
| 10 | 时间不一致/出窗 | 不推定 |
| 11 | 跨住院混淆 | 隔离后不串 |
| 12 | 有实际补液 | ACTUAL_COMPLETED |
| 13 | 无补液但双正常 | INFERRED_COMPLETED |

### C.3 输出字段（脱敏 CSV）

`case_id, icu_admit, dx_old_hit, dx_new_hit, dx_hit_index, dx_negated, lactate_max, lac_time, map_min, map_time, has_fluid, fluid_ml_3h, completion_old, completion_new, completion_reason, rule_version`  
`case_id = hash(hisPid|t0)[:8]`；无姓名/证件/电话。

### C.4 统计

- 前五条：旧通过数 vs 新通过数；第六条导致的差异列表  
- 补液：ACTUAL / INFERRED / NOT / UNDETERMINED 计数与原因分布  
- 确认推定未写入任何执行记录  

---

## D. 测试与验收（阶段C 后）

| ID | 断言 |
|----|------|
| T1 | 仅前五条参与门控 |
| T2 | 第六条不影响 |
| T3 | 前五任一命中即过 |
| T4 | 否定不误命中 |
| T5 | 双正常 → INFERRED_COMPLETED |
| T6 | 任一异常 → 不推定 |
| T7 | 任一缺失 → 不推定 |
| T8 | 出窗 → 不推定 |
| T9 | 无虚假 fluid 执行字段 |
| T10 | SHOCK_RULE/K1/K2 不变 |
| T11 | 其它 Bundle 项不变 |
| T12 | 其它指标回归（ICU-08 等） |
| + | 原有 `test_icu05_*` / bundle 测试全绿 |

---

## E. 阶段C 文件清单（确认后实施）

| 文件 | 动作 |
|------|------|
| `config/bundle_rules.py` | 增补：否定优先开关、推定规则版本、四态说明（不改 SHOCK_RULE 默认语义） |
| `scoring/bundle_engine.py` | I1 否定+前五证据；`judge_bundle_finish_v3` 输出 `fluid_completion` + 推定证据 |
| `db.py` | 诊断前五按 time 排序 helper；建 diagnose 统一；MAP/乳酸证据带 time 写入 w1h/w3h/w6h |
| `tests/test_icu05_first5_diag.py` | 新建 |
| `tests/test_icu05_fluid_infer.py` | 新建 |
| 前端 `DetailModal` / 指标明细 | 可选：显示 ACTUAL vs INFERRED |
| **不改** | 休克标准、T0、窗口时长、分子俯卧以外的分母定义、ICU-08 |

---

## F. 回滚

1. 配置：`DIAG_MATCH_LIMIT` 行为回退 / `FLUID_DEFAULT_IF_NORMAL=False`  
2. 代码：git revert 阶段C 提交  
3. 重建目标月 ICU-05 汇总  

---

## G. 主任确认清单

| # | 问题 | 建议 |
|---|------|------|
| 1 | 「指定诊断」用哪套关键词？ | **I1 门控用感染宽词表 §1.1**；确诊另用 §1.2/1.3 |
| 2 | 前五条是否**只**用 history 按 time？ | **是**；clinical 补足默认关 |
| 3 | time 下界 | `≥ admissionTime`（本次住院） |
| 4 | 否定+阳性并存 | 不自动 I1=true，标复核 |
| 5 | 乳酸正常阈值 | **&lt; 4**（C2 补集） |
| 6 | 血压 | **MAP param_nibp_m ≥ 70** |
| 7 | 双正常时若实际也有补液 | **ACTUAL 优先**，附 inferred 标记 |
| 8 | 缺失 | **UNDETERMINED，不推定** |
| 9 | 推定是否改分母/分子统计 | **不改**，仅加完成方式字段 |
| 10 | 是否立即进阶段C | 待你确认本方案 |

---

## H. 交付状态

| 交付 | 状态 |
|------|------|
| 关键词清单+代码位置 | ✅ 第一部分 §1 |
| 前五条真实结构+排序 | ✅ §2（time 升序；无 seq） |
| 修改后筛选流程 | ✅ A.1–A.2 |
| 补液四态方案 | ✅ B |
| 历史验证方案 | ✅ C |
| 测试方案 | ✅ D |
| **代码/库修改** | ❌ **未做（按要求）** |

**请确认 §G（尤其 1/2/5/6/7）后，再进入阶段C。**
