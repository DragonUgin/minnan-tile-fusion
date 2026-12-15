# 清洗层 × 识别层 融合实现说明（工作副本）

本目录是 `minnan-tile-fusion-20261203` 工作副本的融合说明。原始识别层包与清洗层包保持只读，所有改动在本目录完成。

## 1. 融合形态

```text
浏览器上传
  → FastAPI /api/v1/tasks
  → 初检（decode/EXIF/像素/质量）
  → 清洗域 backend/app/cleaning
       ├─ locate.py       VLM 定位（可选，无 Key 返回 needs_vlm）
       ├─ refine.py       砖缝吸附（snap_quad_grad / edge_support）
       ├─ quad.py         透视校正 + 内收档 + SSAA + QC
       ├─ stages.py       prepare / propose / zoom 辅助
       └─ pipeline.py     CleanUpload（png + operation + summary + preview/edges）
  → 派生版本 version_no=N（creation_reason=clean）+ CleaningJob
  → 识别域 通道 A（BoW+颜色+马氏）+ 通道 B（tileid 指纹）→ fuse v2
  → 复核 / 样本回流
```

## 2. 清洗模式

| 模式 | 请求字段 | 行为 |
|---|---|---|
| 自动 | `clean_mode=auto`（默认 UI） | 后台 worker 先 VLM 定位 + 吸附 + 几何清洗，再识别；无 Key 时 `clean_status=needs_review`，可切手动 |
| 手动 | `clean_mode=manual` + `quad`（0..1） | 同步清洗后识别，兼容旧客户端（只传 quad 自动按 manual） |
| 跳过 | `clean_mode=none` | 原图直接识别 |

## 3. 新增/修改文件

### 清洗内核 `backend/app/cleaning/`

- `refine.py`：从清洗层 `src/seams.py` 移植 `bilinear / unit / intersect / gradient_maps / snap_line_grad / snap_quad_grad / edge_support`。
- `locate.py`：从清洗层 `client/vlm_locate.py` 移植 VLM 定位；本地几何评分不依赖 HTTP；提示词在 `prompts/locate/`。
- `stages.py`：`prepare / propose / zoom` 纯内存辅助。
- `quad.py`：新增 `refine` 参数与 `attempts/refine` 结果；保留旧行为默认 `refine=False`。
- `pipeline.py`：`clean_upload` 支持 `clean_mode=manual/auto`；输出 `preview_png / edges_png / attempts / refine / locate / method`；operation `applied_by=cleaning.v2`。

### 任务与 API

- `services/cleaning.py`：清洗编排入口 `CleaningService.clean_bytes`。
- `services/tasks/service.py`：`clean_mode` 分支；`clean_status`；`clean_and_recognize` 后台清洗；`fail_auto_clean`；`get_cleaning`；`retry_cleaning`；`_insert_cleaned_version` 支持多版本号与 `CleaningJob`。
- `api/tasks.py`：`clean_mode` Form 字段；auto 后台启动；`GET /tasks/{id}/cleaning`；`POST /tasks/{id}/cleaning/retry`。
- `models/entities.py`：`RecognitionTask.clean_mode/clean_status/current_cleaning_job_id`；`CleaningJob` 表。
- 迁移：`20261203_0003_task_cleaning_fields.py`、`20261203_0004_cleaning_jobs.py`。
- `services/execution.py`：`BoundedSingleWorker.submit_background`（不阻塞上传）。

### 前端

- `UploadPanel.vue`：三模式（自动 / 手动四角 / 跳过）、`clean_mode` 提交、清洗状态提示、结果中显示 `clean_status`。
- `CleaningPanel.vue`：任务详情清洗状态、QC 指标与「重新清洗」按钮。
- `TaskDetailView.vue`：接入 `CleaningPanel`，显示清洗先于识别的处理记录。

## 4. 本地验证

```bash
cd D:\1\minnan-tile-fusion-20261203
.venv\Scripts\python.exe -m pytest tests -q
npm --prefix frontend run build
cd cleaning-service && ..\.venv\Scripts\python.exe tests/smoke_package.py
```

当前已验证：后端 `229 passed`（含 `test_cleaning_refine`、`test_cleaning_stages`、
`test_cleaning_locate`、`test_cleaning_pipeline_auto`、`test_cleaning_service`、
`test_cleaning_async`、`test_cleaning_jobs` 与 manual→auto 重清洗用例）；前端 `vite build` 成功；
清洗层 `smoke_package.py` 通过。

## 5. 已知边界

- 自动定位依赖 `APP_CLEAN_VLM_BASE / APP_CLEAN_VLM_API_KEY / APP_CLEAN_VLM_MODEL`；未配置时明确返回 `CLEANING_VLM_UNAVAILABLE`，不会静默用原图。
- 自动定位是辅助，不是保证；前端可回退手动四角。
- `cleaning-service/` 是原清洗层完整旁路（调试/评测），不参与主链。