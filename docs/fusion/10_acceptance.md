# 融合版验收记录（初版）

日期：2026-12-03
工作目录：`D:\1\minnan-tile-fusion-20261203`

## 已执行

| 检查 | 命令 | 结果 |
|---|---|---|
| 识别层全量测试 | `.venv\Scripts\python.exe -m pytest tests -q` | 229 passed（当前工作副本） |
| 前端构建 | `npm --prefix frontend run build` | 成功（Vite build） |
| 清洗层冒烟 | `cleaning-service` 下 `..\.venv\Scripts\python.exe tests/smoke_package.py` | PASS（/health 可访问） |
| 数据库迁移 | `alembic upgrade head`（临时 SQLite） | `cleaning_jobs`、`recognition_tasks.clean_*` 字段存在 |

## 覆盖的融合用例

- `tests/test_cleaning_refine.py`：砖缝吸附偏移恢复、与清洗层 `seams.py` 数值一致。
- `tests/test_cleaning_quad.py`：refine 参数、attempts 记录、旧行为回归。
- `tests/test_upload_cleaning.py`：manual/none/auto 三模式、旧客户端兼容、派生版本。
- `tests/test_cleaning_locate.py`：VLM mock、无 Key、非法返回。
- `tests/test_cleaning_stages.py`：prepare/propose/zoom。
- `tests/test_cleaning_pipeline_auto.py`：auto 清洗链路。
- `tests/test_cleaning_async.py`：上传立即返回、后台清洗成功、needs_vlm 回退。
- `tests/test_cleaning_jobs.py`：CleaningJob 落库、`GET /tasks/{id}/cleaning`、manual→auto 重清洗（版本 [1,2,3]、两个 job）。
- `frontend/src/components/CleaningPanel.vue`：任务详情清洗状态/QC/重清洗按钮（构建通过）。

## 未完成/后续

- 铺面分支 `precrop/wall/region`（P4，可选）。
- `POST /tasks/{id}/cleaning/retry` 目前只支持 auto。
- `TaskDetailView` 已接入 `CleaningPanel`（状态/QC/重清洗按钮）；清洗前后预览图目前通过 `preview_png`/`edges_png` 在后端生成，尚未作为独立资产展示。
- 真实 VLM 端点联调（需要 Key 与网络；当前测试全部 mock）。

## 基线对照

原始识别层（`_fusion_analysis/recognition`）：

- ruff `All checks passed`；
- pytest `204 passed`；
- 清洗层 `smoke_package.py` PASS。

融合工作副本：pytest `229 passed`（含新增融合测试），前端 build 成功，清洗层 smoke PASS。