# icu-quality-dashboard

ICU 质控指标平台：Python（FastAPI）后端 + Vue 前端，ICU-05 Bundle V3
正式规则唯一源，其他项目只经接口消费、前端不重算分母。

## 结构

- `icu-quality-backend/` — 后端（`main.py` 接口、`summary.py` 月度预聚合、
  `scoring/` 判定与严格分母、`config/` 规则配置、`tests/` 测试）
- `icu-quality-dashboard/` — Vue 前端源码；构建产物同步到
  `icu-quality-backend/frontend_dist/` 后由后端同进程托管
- `deploy/` — 部署说明与环境变量模板

## ICU-05 严格分母（已定口径）

`pending_review` 不进正式分母、单独统计、不混入完成率；正式分母只含
已确认纳入（`high_probability`/`probable`）且 Bundle 完成状态可判定者；
分项不全或分母为 0 时完成率为 `null`，不用 0% 冒充。
唯一口径文档：`icu-quality-backend/docs/ICU05_STRICT_DENOMINATOR.md`；
计算说明：`icu-quality-backend/docs/ICU05_CALCULATION_SPEC.md`。

历史预聚合若无严格分项，ICU-05 完成率会被抑制，须在现场备份/确认后
重建预聚合才齐全。所有写汇总表的路径（定时/启动/手动/刷新/人工排除后）
统一走 `summary_rebuild` 分布式锁，冲突时拒绝或排队，不并发覆盖。

## 测试

```bash
cd icu-quality-backend
pip install -r requirements.txt pytest
python -m pytest tests -q
```

依赖 MongoDB 的用例在本机无库时自动 skip（隔离 mongod 用例可设
`MONGOD_PATH` 指向 mongod 可执行文件）。CI 全量测试失败即阻断。

## 前端构建

```bash
cd icu-quality-dashboard
npm ci && npm run build
# 将 dist/ 同步到 ../icu-quality-backend/frontend_dist/
```
