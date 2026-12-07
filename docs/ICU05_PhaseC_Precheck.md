# ICU-05 阶段C 实施前检查（Precheck）

> 时间：2026-12-07  
> 分支：`feature/icu05-diagnosis-fluid-state`  
> 基线 commit：`86e6803e5f414e53e8b7e639f0c8f8c8a5f5902b`（= origin/master）

## 1. Git / 工作区

| 项 | 结果 |
|----|------|
| 默认分支 | `master` → 已切 `feature/icu05-diagnosis-fluid-state` |
| HEAD | `86e6803` |
| origin/master | `86e6803`（一致） |
| 未提交修改 | **存在，全部保留**（调查表、ICU-05/08/11 配置等） |
| 未跟踪 | docs/、survey 相关、scripts 探测脚本 — **保留** |

**未提交修改（勿覆盖）：**
- `ai_analyzer.py`, `config/bundle_rules.py`, `config/candidate_rules.py`
- `db.py`, `main.py`, `scoring/bundle_engine.py`, `summary.py`
- 前端 survey 相关与 `package.json`

## 2. 运行配置（当前生效）

| 配置 | 值 | 位置 |
|------|-----|------|
| `CANDIDATE_ENGINE_MODE` | **active** | candidate_rules.py |
| `FLUID_DEFAULT_IF_NORMAL` | **True** | bundle_rules.py |
| `SHOCK_RULE` | **s3** | bundle_rules.py |
| `DIAG_MATCH_LIMIT` | **5** | bundle_rules.py |
| `FLUID_SCOPE` | **crystalloid_colloid_only** | bundle_rules.py |
| `A1_RULE` | value_present | bundle_rules.py |
| `INFECTION_GATE` | on | bundle_rules.py |

## 3. ICU-05 调用链（当前）

```
summary._compute_icu05
  → get_bundle_data_v2(dept, start, end)
      → 组装 den_patients（diagnose 字符串）
      → judge_bundle_v3_for_patient(sc_pid, dc_pid, mrn, t0, diag, ...)
          → take_first_n_diagnoses(diagnosis_text)   # 字符串截断（阶段C将改为结构化）
          → 构建 patient_data（含 diagnosis_text, w1h/w3h/w6h, map_min, lactate_*）
          → judge_bundle_v3(patient_data)
              → judge_I1_infection_diag(diagnosis_text)
              → judge_S3_map / judge_K1_lactate / septic_shock_confirmed(SHOCK_RULE)
              → 各窗 judge_C1/C2/C3 → judge_bundle_finish_v3
  → candidate 分母 / apply_exclusions → num/den
```

### 关键函数

| 函数 | 文件 | 阶段C是否改 |
|------|------|-------------|
| `judge_bundle_v3_for_patient` | db.py | **是**（加载 history+admissionTime，传结构化诊断与 MAP/乳酸证据） |
| `judge_bundle_v3` | bundle_engine.py | **是**（I1 结构化、finish 四态） |
| `judge_I1_infection_diag` | bundle_engine.py | **是**（否定/单条极性） |
| `judge_bundle_finish_v3` | bundle_engine.py | **是**（四态+证据，**不改 step3 阈值语义**） |
| `judge_C1/C2/C3_*` | bundle_engine.py | **否** |
| `septic_shock_confirmed` / SHOCK_RULE | bundle_rules | **否** |
| T0 / 窗口时长 | db.py | **否** |
| I2/I3 | bundle_engine | **否** |
| `get_bundle_data_v2` 主循环 | db.py | 仅传参微调 |

## 4. 与阶段A/B报告差异

| 假设 | 实际 |
|------|------|
| 需从零加 DIAG_MATCH_LIMIT | **已存在 =5** |
| 需从零加 FLUID_DEFAULT_IF_NORMAL | **已存在 =True** |
| 前五条=字符串 split | **不合格**：混 clinical/admission；无 admission/T0 过滤；无 time 排序 |
| 四态 | **不存在** |
| 本地=origin/master | **是**，但工作区有大量未提交改动 |

阶段C在此基础上**定点强化**，不回退未提交改动。

## 5. 禁止项确认

不修改：SHOCK_RULE、K1/K2、T0、窗口、C1/C2/C3 阈值、I2/I3、候选通道、CANDIDATE_ENGINE_MODE、ICU-08、业务库数据。
