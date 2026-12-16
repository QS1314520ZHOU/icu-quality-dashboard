# ICU-05 阶段 C.2 原规则保护审计

> 只读；对照阶段 A/B/C 任务「禁止修改清单」  
> HEAD `16a0f9d` vs 基线 `86e6803`，并区分工作区未提交改动

---

## 逐项对照表

| 规则项 | 结论 | 证据位置 | 说明 |
|--------|------|----------|------|
| **SHOCK_RULE** | **通过（未改）** | `config/bundle_rules.py` `SHOCK_RULE = "s3"`；`git diff 86e6803..HEAD` 该行无 diff | 阶段C 未触碰 |
| **K1 乳酸≥2** | **通过** | `bundle_engine.judge_K1_lactate`：`lactate >= 2`；`test_icu05_fluid_infer::test_inference_does_not_change_k1_semantics` | 未改阈值 |
| **K2 升压药** | **通过** | `judge_K2_pressor_needed`：`has_vasopressor`；未改 VASO 列表逻辑 | 未改 |
| **T0 生成** | **通过** | `db.py` 仍用原 T0 路径；`judge_bundle_v3` 无 T0 则 `NO_T0`；未改 T0 拼装 | 仅消费 t0 |
| **C1 MAP&lt;70** | **通过** | `judge_C1_map_trigger`：`map_value < 70`；单测边界 69/70 | 未改 |
| **C2 乳酸≥4** | **通过** | `judge_C2_lactate_trigger`：`lactate_max >= 4`；单测 3.9/4.0 | 未改 |
| **C3 1h 有液体 / 3h·6h ≥1500** | **通过** | `judge_C3_1h_fluid` / `judge_C3_3h_fluid(threshold=1500)`；6h 调用仍 threshold=1500 | 未改算法 |
| **1h/3h/6h 窗口** | **通过** | `t0+1h/3h/6h` 仍在 `judge_bundle_v3`；`_window_values` 未改时长 | 未改 |
| **I2 抗生素** | **通过** | `judge_I2_antibiotic` 原样；未改关键词/窗口 | 未改 |
| **I3 病原学** | **通过** | `judge_I3_culture` 原样 | 未改 |
| **6h 复测乳酸** | **通过** | `if finish and not has_lactate_recheck: finish=None` + `LACTATE_RECHECK_MISSING` 仍在 | 未改要求 |
| **候选引擎其它通道** | **通过（16a0f9d 内）** | `config/candidate_rules.py` 在 **HEAD 无 diff**；工作区未提交改动见下 | Phase C 未改候选规则 |
| **正式分母模式** | **通过（16a0f9d 内）** | `CANDIDATE_ENGINE_MODE` 仍 `active`；`summary` 分母逻辑在 **未提交** 工作区，不在 16a0f9d | 见风险§3 |
| **ICU-08 独立规则** | **通过** | `indicator_windows` / `get_icu08_data` 不在 16a0f9d；`test_icu08_pf_avg_diag` 258 集合内通过 | 未改 ICU-08 |

### 补充：阶段C 对 `judge_bundle_finish_v3` 的改动性质

| 改动 | 是否违反禁止项 |
|------|----------------|
| 增加 kwargs 证据参数 | 否（缺省不改变旧调用） |
| 返回增加 `fluid_completion` 等字段 | 否（附加字段） |
| step3 分支逻辑 | **与原先一致**（双正常→True / 触发→c3 / None→None / else→True） |
| `FLUID_DEFAULT_IF_NORMAL` | **新增配置 True**——属主任确认的补液推定；**不改** C1/C2 阈值本身 |

> 说明：`FLUID_DEFAULT_IF_NORMAL=True` 会使「双正常」时 step3 不看液量，这是**任务书要求的质控推定**，不是改 C3 计算公式；C3 函数本身未动。

---

## 感染门控链（未破坏）

```
i1 = judge_I1(selection 或遗留文本)
i2 = judge_I2_antibiotic(...)
i3 = judge_I3_culture(...)
has_infection = (i1 is True) or (i2 is True) or (i3 is True)   # I1 OR I2 OR I3
```

休克：

```
k1 = judge_K1_lactate(lactate_initial)   # ≥2
k2 = judge_K2_pressor_needed(...)
has_septic_shock = septic_shock_confirmed({k1,k2,map_min})  # SHOCK_RULE=s3
```

I1 与 K 通道**无交叉覆盖**。

---

## 工作区未提交（不在 16a0f9d，但影响运行时分母）

| 文件 | 改动 | 与禁止项关系 |
|------|------|----------------|
| `config/candidate_rules.py` | `CANDIDATE_INCLUDE_PENDING=False`、`CANDIDATE_HIGH_ONLY=False` | **改正式分母过滤**——属先前会话；**本阶段未 commit、未 rebuild** |
| `summary.py` | qualified_den 按上两项过滤 | 同上；**未重建生产统计** |
| `ai_analyzer.py` | AI 熔断等 | 非 Bundle 规则本体 |
| `main.py` / 前端 | 调查表 API 等 | 与 ICU-05 Bundle 无关 |

**风险：** 若在未审查情况下 rebuild，分母会变——属 **candidate 收紧**，不是 Phase C 诊断/四态本身。验收 Phase C 时应 **冻结 rebuild**。

---

## 结论

| 类别 | 结论 |
|------|------|
| 禁止清单（SHOCK/K/T0/C1C2C3 窗/I2I3/复测/ICU-08） | **通过，未误改** |
| Phase C 允许项（前五条、四态、证据） | **按任务实施** |
| 未提交分母收紧 | **存在但未纳入 HEAD、未 rebuild** → 单独人工决策 |
