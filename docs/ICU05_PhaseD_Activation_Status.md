# ICU-05 阶段D 正式启用实施状态

> 分支：`feature/icu05-diagnosis-fluid-state`  
> 基线验收：`16a0f9d`  
> 工作区代码备份：`deploy/icu05_activation_backup_20261208_105950/`  
> **summary 数据备份：`deploy/icu05_summary_backup_pre_rebuild/`**  
> **正式重算：已完成（2026-12-16）** · 分母 192/191/177 与 dry-run 一致  
> push / 生产部署：见 §4

---

## 1. 已完成的代码启用

### 1.1 严格正式状态（新增）

| 文件 | 作用 |
|------|------|
| `scoring/formal_status.py` | `INCLUDED / PENDING_REVIEW / EXCLUDED / UNKNOWN` 统一分类 |
| `summary._compute_icu05` | **active 模式正式分母 = 仅 INCLUDED**；输出 formal_* 计数 |
| `main.py` 明细 API | 逐例 `formal_status`、补液四态、诊断证据、`no_history` |
| `_build_v3_dict` | 透出 fluid_completion / diagnosis_* |
| `tests/test_formal_status.py` | 严格口径单测 |

**映射规则（保护原候选逻辑）：**

| candidate_status | 正式状态 |
|------------------|----------|
| high_probability / probable（无人工排除、无诊断冲突） | **INCLUDED** |
| pending_review / insufficient / engine_error / 诊断冲突 | **PENDING_REVIEW** |
| not_candidate / 人工 excluded | **EXCLUDED** |
| 缺失 / 无法识别 | **UNKNOWN**（不默认纳入） |

- **no_history 不单独改状态**；仍走 I1∨I2∨I3；仅打 `no_history_flag_only`  
- I1/I2/I3、K1/K2、SHOCK_RULE、T0、C1/C2/C3、窗口 **未改**

### 1.2 补液四态（阶段C 已验收，阶段D 前端接通）

- 后端：`ACTUAL / INFERRED / NOT / UNDETERMINED` + 证据字段  
- 前端 `DetailModal`：四态筛选 chips + 状态列  
- `detailColumns.js`：正式状态列、补液状态列、no_history 标记  
- `indicatorGuide.js` ICU-05：正式分母/四态口径说明  

### 1.3 前端统计口径说明

DetailModal ICU-05 顶部 `scope-note`：  
正式分母只含 INCLUDED；PENDING 不进分母；no_history ≠ 无感染；推定补液 ≠ 真实执行。

---

## 2. 旧 vs 新分母（只读预演，未写库）

数据源：`get_bundle_data_v2` 全量评估（非240抽样）

| 周期 | 评估 | 旧分母* | 新分母(INCLUDED) | Δ | 待复核 | 排除 | 异常 | no_history |
|------|------|---------|------------------|---|--------|------|------|------------|
| 2026-08 | 735 | **268** | **192** | **-76** | 76 | 467 | 0 | 29 |
| 2026-09 | 819 | **259** | **191** | **-68** | 68 | 560 | 0 | 44 |
| 2026-10 | 852 | **252** | **177** | **-75** | 75 | 600 | 0 | 42 |

\*旧分母 = `candidate_status != not_candidate`（含 pending）

**Δ 全部来自 pending 移出正式分母**（268−76=192），符合严格口径。  
UNKNOWN=0；no_history 均仍在 INCLUDED 内（靠 I2/I3 等），**未因 no_history 被排除**。

### 补液四态（各期 INCLUDED 内，非240外推）

| 周期 | ACTUAL | INFERRED | NOT | UNDETERMINED |
|------|--------|----------|-----|-------------|
| 08 | 40 | 36 | 29 | 87 |
| 09 | 36 | 42 | 37 | 76 |
| 10 | 34 | 35 | 35 | 73 |

逐例：`tools/out/icu05_phaseD_recalc_dryrun.csv`（2406 行脱敏）

---

## 3. 测试

| 集合 | 结果 |
|------|------|
| formal_status + first5 + fluid + icu05_audit + bundle + candidate | **139 passed** |
| 全量（排除 mongod/性能依赖） | **435 passed** |
| 失败 | 0 |

---

## 4. 正式重算（已执行 2026-12-16）

| 步骤 | 状态 |
|------|------|
| 备份 `icu_monthly_summary` ICU-05-*（2026-08~10） | **已完成** `deploy/icu05_summary_backup_pre_rebuild/` |
| 重算 2026-08~10 × ICU-05-1h/3h/6h | **已完成**（9/9 success） |
| 核对 formal_included / 分母 | **192 / 191 / 177 = dry-run** |
| 失效 ICU-05 明细缓存 08~10 | **已完成**（26 docs） |
| push GitHub | 见 git 提交 |
| 生产二进制部署 | 需 OEL 打包环境（`deploy/kylin-v11`），本机无生产机 |

### 重算前后（all 科室汇总键）

| 周期 | 重算前 den | 重算后 den | formal_included | dry-run 期望 |
|------|------------|------------|-----------------|--------------|
| 2026-08 | 39 | **192** | 192 | 192 |
| 2026-09 | 41 | **191** | 191 | 191 |
| 2026-10 | 283 | **177** | 177 | 177 |

分子（1h）：08→2，09→0，10→1（与 dry-run 一致）。  
明细：`deploy/icu05_summary_backup_pre_rebuild/rebuild_result.md`

### 重算后 API 核对要点

- `formal_included_count` 已写入 summary 文档  
- 分母 = 仅 INCLUDED；PENDING 不进分母  
- 前端 DetailModal 应显示正式状态列 + 补液四态 chips  

---

## 5. 文件清单（阶段D 新增/修改）

```
icu-quality-backend/scoring/formal_status.py          [新]
icu-quality-backend/summary.py                        [改: 正式分母+计数]
icu-quality-backend/main.py                           [改: 明细状态/四态透传]
icu-quality-backend/tests/test_formal_status.py       [新]
icu-quality-dashboard/src/utils/detailColumns.js      [改: 状态/补液列]
icu-quality-dashboard/src/components/DetailModal.vue  [改: chips+口径]
icu-quality-dashboard/src/config/indicatorGuide.js    [改: ICU-05 口径]
docs/ICU05_PhaseD_Recalc_DryRun.md                    [新]
tools/out/icu05_phaseD_recalc_dryrun.csv              [新]
scripts/icu05_phaseD_recalc_dryrun.py                 [新]
```

---

## 6. 当前是否「已启用」？

| 层面 | 状态 |
|------|------|
| 规则代码（状态分类/四态/明细字段） | **已就绪** |
| 单元/回归测试 | **通过（435）** |
| 历史差异预演 | **已完成（只读）** |
| 正式 summary 写入（08–10 ICU-05） | **是（2026-12-16）** |
| 分母核对 | **192 / 191 / 177 OK** |
| GitHub push | **见本分支推送** |
| 生产 OEL 二进制 | **待打包环境**（非本机） |

**Phase D 本地启用完成。** 生产机需用 `deploy/kylin-v11` 流程打 OEL 包并替换 `/opt/icu-quality-dashboard` 服务后重启。
