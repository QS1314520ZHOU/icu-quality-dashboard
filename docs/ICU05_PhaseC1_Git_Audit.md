# ICU-05 阶段C.1 Git 变更隔离审计

> 只读检查；**未** switch/reset/rebase/checkout 覆盖/清理工作区  
> **未**推送 GitHub；**未**自动拆分提交  
> 时间：2026-12-07  
> 分支：`feature/icu05-diagnosis-fluid-state`

---

## 1. 提交 `16a0f9d`（阶段C）

```
commit 16a0f9df596e6c352360c0d84f297341ca7027c8
Author: MiMo-ICU05 <mimo-icu05@local>
Date:   Mon Dec 7 18:43:36 2026 +0800

    feat(ICU-05): Phase C first-5 diagnosis gate + fluid four-state completion
```

### 1.1 已提交：ICU-05 阶段C 相关（本阶段意图内）

| 文件 | 说明 |
|------|------|
| `icu-quality-backend/scoring/bundle_engine.py` | 前五条诊断 + 补液四态 |
| `icu-quality-backend/db.py` | history/admission 加载 + 窗口时间证据 |
| `icu-quality-backend/config/bundle_rules.py` | 规则版本号（**同文件也含更早未提交的 DIAG_MATCH_LIMIT/FLUID_DEFAULT 等，已随本提交入库**） |
| `tests/test_icu05_first5_diag.py` | 新建 |
| `tests/test_icu05_fluid_infer.py` | 新建 |
| `tests/test_bundle_window_contract.py` | 键集适配 |
| `tests/test_round4_fixes.py` | 陈旧 k1 断言修正 |
| `docs/ICU05_PhaseC_*.md`、`PhaseD` | 文档 |
| `scripts/icu05_phaseC_history_validate.py` | 历史验证脚本 |
| `tools/out/icu05_phaseC_history_validation.csv` | 脱敏结果 |

### 1.2 已提交但与 ICU-05 弱相关 / 交叉混入

| 说明 |
|------|
| `bundle_engine.py` / `db.py` / `bundle_rules.py` 在 Phase C 之前已有**同文件未提交改动**（如早期 `take_first_n_diagnoses`、`FLUID_DEFAULT_IF_NORMAL`、候选分母相关 db 改动），与 Phase C **交叉混合在同一 commit**。 |
| **未**在本 commit 单独拆分这些历史改动。 |

### 1.3 未提交（保留在工作区，未纳入 16a0f9d）

| 类别 | 文件 |
|------|------|
| **调查表相关** | `survey_autofill.py`、`src/views/SurveyForm.vue`、`src/config/surveyForm.js`、`src/api/index.js`（部分）、`src/App.vue`、`package.json`/`lock`、`tests/test_survey_form.py`、`_survey_raw.json`、`scripts/extract_survey_form.py` 等 |
| **ICU-05/其它未提交** | `ai_analyzer.py`、`config/candidate_rules.py`、`main.py`（调查表 API 等）、`summary.py`（候选分母收紧） |
| **ICU-08/其它文档** | `docs/ICU08_PhaseA_Analysis.md`、`ICU08_PhaseB_Plan.md`、`docs/ICU05_PhaseA_B_Rules.md` |
| **探测脚本** | `scripts/phaseA_*.py`、`probe_*.py`、`icu05_den_audit.py` 等 |
| **C.1 新产出（未提交）** | `docs/ICU05_PhaseC1_*.md`、`tools/out/icu05_phaseC1_*.csv`、`scripts/icu05_phaseC1_*.py` |

`git diff --cached`：**空**（无暂存区残留）。

---

## 2. `git status --short` 分类

### 2.1 已提交（HEAD=16a0f9d）→ 见 §1.1

### 2.2 已提交中的 ICU-05 无关/交叉
- 无独立「纯无关」文件被故意加入；交叉为 **同文件混改**（db/bundle_engine/bundle_rules）。

### 2.3 未提交：调查表相关
```
?? icu-quality-backend/survey_autofill.py
?? icu-quality-dashboard/src/views/SurveyForm.vue
?? icu-quality-dashboard/src/config/surveyForm.js
 M icu-quality-dashboard/src/App.vue
 M icu-quality-dashboard/src/api/index.js
 M icu-quality-dashboard/package.json / package-lock.json
?? tests/test_survey_form.py
?? _survey_raw.json
?? scripts/extract_survey_form.py 等
 M icu-quality-backend/main.py          # 含 survey-form API
```

### 2.4 未提交：其它
```
 M icu-quality-backend/ai_analyzer.py          # AI 熔断等
 M icu-quality-backend/config/candidate_rules.py
 M icu-quality-backend/summary.py              # 候选分母收紧
?? docs/ICU08_*.md, ICU05_PhaseA_B_Rules.md
?? scripts/phaseA_*, probe_*, icu05_* audit 脚本
?? docs/ICU05_PhaseC1_* 与 C.1 CSV（本阶段产出，未 commit）
```

---

## 3. 交叉混合说明（同一文件）

| 文件 | 混合内容 |
|------|----------|
| `scoring/bundle_engine.py` | ① 更早的 take_first_n/FLUID_DEFAULT 半成品 ② Phase C 结构化诊断+四态 |
| `db.py` | ① 调查表/其它早期改动 ② Phase C history 加载与窗口时间 ③ 可能含 ICU-08/其它 |
| `config/bundle_rules.py` | ① DIAG_MATCH_LIMIT、FLUID_DEFAULT（先前会话）② Phase C 版本号 |

**未自动拆分**（按任务要求）。

---

## 4. 安全与流程确认

| 项 | 状态 |
|----|------|
| 未 switch/reset/rebase | ✅ |
| 未 checkout 覆盖未提交文件 | ✅ |
| 未 push | ✅ |
| 未拆提交 | ✅ |
| 暂存区干净 | ✅（diff --cached 空） |

---

## 5. 建议（供验收后人工操作，本次不执行）

1. 将 C.1 文档/CSV/脚本单独 commit。  
2. 调查表与 ICU-05 候选分母等未提交改动按功能分批提交。  
3. 若需纯净 Phase C 历史，可用 `git show 16a0f9d` 对照，或在后续 PR 中说明交叉文件。
