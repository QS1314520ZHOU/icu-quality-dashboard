# ICU-05 严格口径正式分母

已定临床决策：`pending_review` 不进正式分母、单独统计、不混入完成率；
Bundle 完成情况未知进分母不进分子（文献口径：分母=感染性休克总数，
分子=全部完成）。

候选判定（`high_probability`/`probable`/`pending_review`）与 sepsis
定版整套一致，唯一实现 `config/candidate_rules.py` +
`scoring/candidate_engine.py`：诊断入口分层（明确休克=高度可能入口、
脓毒症须叠加休克信号=较可能、部位感染单独只待复核、否定/待排/既往
不算入口、诊断冲突待复核不进分母）+ 休克信号（用升压药，或乳酸≥2
且 MAP≤65）+ 感染 I1/I2/I3 任一且 I1 硬门槛 + 器官障碍至少一项。

## 分项定义（人工排除后）

唯一计算处：`scoring/strict_denominator.py::compute_strict_denominator`，
汇总（`summary._compute_icu05`）、预聚合落库、指标列表与明细接口共用。

| 字段 | 含义 |
|---|---|
| `strictDenominator` | 正式分母：已确认纳入（`high_probability`/`probable`）全部病例 = formalCompleted + formalIncomplete + unknownCompletion |
| `formalCompleted` | 正式完成（分母内 Bundle finish=True） |
| `formalIncomplete` | 正式未完成（分母内 finish=False） |
| `pendingReview` | 待人工审核，单独统计，不进分母 |
| `unknownCompletion` | 已确认纳入但 Bundle 完成情况未知（finish=None）：进分母不进分子 |
| `notEvaluable` | 不可评估：未知候选状态 |
| `dataMissing` | 候选状态缺失 |
| `rawDenominator` | 原始基数 = 严格分母 + pendingReview + notEvaluable + dataMissing（不含 not_candidate） |
| `denominatorComplete` | 分项齐全自洽可展示严格完成率；未知状态/状态缺失/引擎异常时为 false（完成情况未知本身不置 false） |
| `formalRate` | 正式完成率（%）= formalCompleted / strictDenominator；分母为 0 或分项不全时为 `null`，不返回 0.0 |
| `rateStatus` | `ok` / `not_evaluable_zero_denominator` / `incomplete_breakdown` |
| `ruleVersion` | 规则版本（Bundle V3 / candidate 版本），可追溯 |

snake_case 同名字段双写兼容既有 Python 调用方。

## 旧字段兼容与含义变更

- `num` / `den` / `val`（及预聚合 `numerator` / `denominator` / `value`）：
  active 模式下已切严格口径——`den`=严格分母、`num`=正式完成、
  `val`=正式完成率（分母 0 或分项不全时 `null`，不再返回 0.0）。
  shadow 模式旧正式口径不变，严格分项仅透传对照。
- `pending_review_count`、`high_probability_count`、`probable_count` 等
  诊断计数仍为人工排除前口径，保留兼容；正式统计请用严格分项。
- `raw_den` / `excluded_den` 仍为旧合格分母的人工排除前后计数，
  与 `rawDenominator`（严格口径原始基数）含义不同，勿混用。
- 历史预聚合行无严格分项时，列表接口不透传该字段、跨月聚合
  `denominatorComplete=false`；重建预聚合后齐全。

## 接口透传

- `GET /api/indicators/list`（单月预聚合/实时兜底、跨月聚合）：
  ICU-05 行带严格分项；跨月计数累加、完成率以严格分母重算。
- `GET /api/indicators/{code}/detail?part=denominator`：
  明细池（人工排除后）同口径分项，pending 明细仍展示供人工审核。
- 趋势接口读预聚合 `value`，即严格完成率或 `null`；预聚合行存在但
  分项不全被抑制时不实时重算绕过。年度趋势任一月分项不全则整年抑制。
- 指挥大屏聚合（command-center）：严格分项跨月累加，任一月分项不全/
  缺月则整体 `denominatorComplete=false`，headline 只用严格分项重算。
- 明细分子（`part=numerator`）：只含已确认纳入且完成的病例，pending
  即使 Bundle 完成也不进正式分子，与 `formalCompleted` 对齐。
- 上报导出（report_export 15/16/17/18 项）：只认严格分项齐全的行，
  分项不全时留空人工填报，不用含 pending 的旧分子/分母冒充；
  18 项上报分母 = strictDenominator（已含未知完成，不再另加）。
- 预聚合出口防御校验分项自洽（strict = 完成+未完成+未知完成）；
  旧口径行（未知完成未进分母）抑制完成率，须重建预聚合。
- 候选状态缺失/未知、判定引擎异常（`error_code=JUDGE_EXCEPTION`）计入
  `dataMissing`/待复核并抑制完成率，不默认当作非候选静默剔除。
- 历史预聚合无严格分项时完成率被抑制，须现场确认后重建预聚合才齐全；
  重建统一走 `summary_rebuild` 分布式锁。
