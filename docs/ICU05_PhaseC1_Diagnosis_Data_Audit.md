# ICU-05 阶段C.1 诊断 history 数据完整性审计

> 只读；脱敏；不写库；不改规则  
> 样本：`icu_indicator_detail_cache` ICU-05-1h denominator count>0，**1441** 例  
> 脚本：`scripts/icu05_phaseC1_diagnosis_audit.py`（seed=42）  
> 全量 CSV：`tools/out/icu05_phaseC1_diagnosis_audit.csv`  
> 抽查 CSV：`tools/out/icu05_phaseC1_diagnosis_audit_sample60.csv`

---

## 1. history 状态分布（patient 文档级）

| 状态 | 数量 | 含义 |
|------|------|------|
| `has_valid_history` | **778** | 有 diagnosis + time |
| `field_absent` | **663** | patient 文档**无** `diagnosisHistoryList` 字段 |
| `patient_not_found` | **0** | sc_pid/mrn 均能关联到 patient |
| `field_null` / `empty_array` / `all_empty_diagnosis` / `has_text_no_time` | **0** | 本样本未出现 |

**结论：`no_history` 不是笼统一类——100% 为「字段不存在」（field_absent），不是 null、不是空数组、不是关联失败。**

---

## 2. 阶段C `new_status=no_history` 细分（663）

| 细分原因 | 数量 | 占 no_history |
|----------|------|---------------|
| **无 diagnosisHistoryList 字段** | **663** | 100% |
| patient 未找到 | 0 | 0% |
| 字段 null | 0 | 0% |
| 空数组 | 0 | 0% |
| 诊断全空 | 0 | 0% |
| 有文无 time | 0 | 0% |
| 关联不完整（link_issue≠ok） | 0 | 0% |

交叉验证：
- `field_absent` → `new_status` **全部为** `no_history`（663/663）
- `has_valid_history` 中 `new_status=no_history`：**0**（有 history 的不会进 no_history）

---

## 3. 新旧 I1 与 delta（全量 1441）

| 指标 | 数量 |
|------|------|
| old_i1_first5=true | 424 |
| new_i1=true | **109** |
| delta=same | 1104 |
| delta=old_only | **326** |
| delta=new_only | 11 |

**old_only（326）构成：**
- `field_absent` → 新规则无 history 不阳（与 clinical 字符串旧路径对比）
- `has_valid_history` 但前五无感染词 / 时间窗外
- `missing_t0`（明细 t0 缺失，无法做 T0 过滤 → 不自动阳）

---

## 4. 人工抽查 60 例

| 抽取 | 计划 | 实际 |
|------|------|------|
| no_history 随机 | 40 | **44**（old_only 池中亦含 no_history，去重后按脚本规则 40+20 交叉） |
| old_only 随机 | 20 | 池内抽取；样本中 delta=old_only 共 **29**（含交叉） |
| 合计 | 60 | **60** |

明细：`tools/out/icu05_phaseC1_diagnosis_audit_sample60.csv`

### 4.1 抽查分布

| 维度 | 分布 |
|------|------|
| new_status | no_history 44 / ok 9 / missing_t0 7 |
| history_state | field_absent 44 / has_valid_history 16 |
| delta | same 31 / old_only 29 |
| has_clinicalDiagnosis | **60/60 均为有** |
| supports_current_stay（history 落在 admission..T0） | 仅 2/60 |

### 4.2 no_history 抽查（44 例）

| 检查项 | 结果 |
|--------|------|
| history 字段状态 | **全部 field_absent** |
| admissionTime | patient 可关联；link_issue=ok |
| Bundle T0 | 明细 t0 多为字符串，可解析或 missing_t0 |
| history 诊断/时间 | **无字段可读** |
| clinicalDiagnosis | **全部存在**（旧 I1 常因此为真） |
| admissionDiagnosis | 部分存在 |
| 是否支持本次住院诊断 | **不能由 history 证明**（supports=0）；仅能看 clinical/admission 文本，**新规则按任务书不用这些字段** |

**结论：** no_history 根因是 **patient 缺少 diagnosisHistoryList 字段**，不是规则误判、不是 sc_pid 断链。  
clinical 上有感染词 → 旧路径 I1 真、新路径假 → 进入 old_only。

### 4.3 old_only 抽查（29 例 delta）

| history_state | 数量 | 解读 |
|---------------|------|------|
| field_absent | 13 | 无 history → 新 I1 假 |
| has_valid_history | 16 | 有 1 条 history，但前五（实为 1 条）无感染词或时间不合规；old_only 来自 clinical/admission 字符串 |

`history_count`：field_absent=0；has_valid 多为 **1**（本院 history 普遍很短，&lt;5 条是常态）。

---

## 5. 对生产规则的含义（不改代码，仅审计意见）

1. **663/1441（46%）无 history 字段** → 仅靠 I1 的病例在新规则下无法阳性；仍可经 **I2/I3** 过感染门控。  
2. 若临床期望「无 history 时回退 clinical」——与阶段C任务书 **冲突**，需主任书面确认后再改，本次不改。  
3. 建议后续：核查 HIS 是否应写入 `diagnosisHistoryList`；或评估字段缺失率与住院来源关系。

---

## 6. 安全

- 仅 find；无写库  
- CSV 仅 case_id / 时间 / 诊断摘要，**无姓名、身份证、电话、完整住院号**
