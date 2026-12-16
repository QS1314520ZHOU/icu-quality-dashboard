# ICU-05 阶段 C.2 Git 安全审计与拆分方案

> 只读；**未**执行拆分/reset/checkout/revert/commit/push  
> 分支：`feature/icu05-diagnosis-fluid-state`  
> HEAD：`16a0f9d`

---

## 1. 实际执行的只读命令

```bash
git status --short
git branch --show-current          # feature/icu05-diagnosis-fluid-state
git log --oneline --decorate -10
git show --stat --oneline 16a0f9d
git diff
git diff --cached                  # 空
```

---

## 2. `16a0f9d` 内容分类

### 2.1 属于阶段 C（本任务）

| 文件 | 内容 |
|------|------|
| `scoring/bundle_engine.py` | 前五条诊断、否定、四态、证据 |
| `db.py` | history/admission 加载、窗口时间字段 |
| `config/bundle_rules.py`（部分） | `DIAG_RULE_VERSION`、`FLUID_RULE_VERSION`；**同时含先前的** `DIAG_MATCH_LIMIT`、`FLUID_DEFAULT_IF_NORMAL` |
| `tests/test_icu05_first5_diag.py` | 新建 |
| `tests/test_icu05_fluid_infer.py` | 新建 |
| `tests/test_bundle_window_contract.py` | 键集 +`diagnosis_selection` |
| `tests/test_round4_fixes.py` | 陈旧 k1 断言 → septic_shock_confirmed |
| `docs/ICU05_PhaseC_*.md`、`PhaseD` | 文档 |
| `scripts/icu05_phaseC_history_validate.py`、对应 CSV | 历史验证 |

### 2.2 阶段 C 之前、同文件混入（仍被 16a0f9d 带上）

| 文件 | 混入内容 |
|------|----------|
| `bundle_engine.py` | 早期 `take_first_n_diagnoses` 字符串截断、半成品 `FLUID_DEFAULT` 分支（后被 C.正完善） |
| `db.py` | 更早会话对 ICU-05/其它的未提交修改与 Phase C 叠加 |
| `bundle_rules.py` | `DIAG_MATCH_LIMIT`/`FLUID_DEFAULT_IF_NORMAL` 在 C 正式实施前已写入工作区 |

### 2.3 未提交（与 16a0f9d 分离）

| 类别 | 路径 |
|------|------|
| **调查表** | `survey_autofill.py`、`SurveyForm.vue`、`surveyForm.js`、`api/index.js`、`App.vue`、`package*.json`、`tests/test_survey_form.py`、`_survey_raw.json`、`scripts/extract_survey_form.py`、`main.py` 中 survey API |
| **ICU-08 文档** | `docs/ICU08_PhaseA_Analysis.md`、`ICU08_PhaseB_Plan.md` |
| **ICU-05 先前分析文档** | `docs/ICU05_PhaseA_B_Rules.md`、C.1 三份 md + C.1 CSV |
| **候选分母收紧** | `config/candidate_rules.py`、`summary.py` |
| **AI 熔断** | `ai_analyzer.py` |
| **探测脚本** | `scripts/phaseA_*`、`probe_*`、`icu05_den_audit.py` 等 |

`git diff --cached`：**空**。

---

## 3. 风险

| 风险 | 等级 | 说明 |
|------|------|------|
| 同文件混合：db / bundle_engine / bundle_rules | **高** | 无法用简单 `git checkout` 拆开而不丢内容 |
| 未提交 summary/candidate 改分母 | **高** | 若误 rebuild，分母≠Phase C 验收基线 |
| 调查表与 ICU-05 无关改动共存 | 中 | PR 噪音 |
| 误 push 未提交调查表 | 中 | 当前未 push |
| 覆盖用户工作区 | — | **本次未 checkout/reset** |

---

## 4. 安全拆分方案（仅建议，不执行）

### 原则
- 禁止 `git reset --hard`、`git checkout -- <mixed files>` 覆盖未提交内容  
- 先 `git stash push -u -m "wip-survey"` **仅当**用户确认可 stash；更稳妥是 **按文件补丁导出**

### 推荐路径 A（低风险，不改历史）

1. **保持 `16a0f9d` 不动** 作为 Phase C 已验收提交。  
2. 为未提交内容分 **逻辑 commit**（仍不 push）：  
   - `docs`：C.1/C.2、ICU08、PhaseA_B  
   - `survey`：SurveyForm + survey_autofill + main survey API + api/App/package + test_survey  
   - `icu05-den-tighten`：summary + candidate_rules（**单独标记，需 rebuild 决策**）  
   - `ai-circuit`：ai_analyzer  
   - `scripts/tools`：探测与 CSV  
3. 每次只 `git add <path>` 对应文件，**避免**把无关文件带入。

### 推荐路径 B（要「纯 Phase C」历史）— 需人工

仅在备份后：

```text
1. git branch backup/pre-c2-split
2. 导出 16a0f9d 中 db.py/bundle_engine.py/bundle_rules.py 的「纯 Phase C」diff 为 patch
3. 从 86e6803 重放：先应用「先前未提交」补丁，再应用 Phase C 补丁 → 两个 commit
4. 对照测试 421 全绿后再动
```

**禁止**在未备份时对 16a0f9d 做 rebase/reset。

### 不推荐

- `git checkout 86e6803 -- <file>`（丢当前工作区）  
- `git stash -u` 后未验证就 pop（冲突风险）

---

## 5. 误提交/遗漏检查

| 检查 | 结果 |
|------|------|
| 16a0f9d 是否含调查表前端 | **否** |
| 16a0f9d 是否含 summary 分母收紧 | **否**（在未提交） |
| 16a0f9d 是否含 push | **否**（仅本地） |
| 暂存区残留 | **无** |
| 遗漏 Phase C 测试文件 | **无**（两测试已入库） |
| C.2 文档是否已 commit | **否**（按本阶段禁止 commit） |

---

## 6. 结论

- 当前 Git **可安全继续人工验收**，无需立刻拆分。  
- **合并/推送前**必须按 §4 路径 A 分批 add/commit，并单独评审 **summary+candidate 分母收紧** 是否 rebuild。  
- 本次审计 **未执行** 任何写仓库历史操作。
