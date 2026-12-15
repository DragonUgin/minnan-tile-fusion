# HTTP API 设计

## 1. 通用契约

- 基础路径：`/api/v1`；本期 Windows 本机标准服务地址 `http://127.0.0.1:8000`，是否正在运行以本机进程为准；测试记录中的临时 E2E 使用 8011，发布包独立验证使用 8001。
- 格式：除上传、资产内容和 ZIP 下载外使用 UTF-8 JSON；列表必须分页。
- 认证：HttpOnly、SameSite 会话 Cookie。角色为 `admin/reviewer/user`，资源归属在服务端再次校验。
- 请求关联：响应包含 `X-Request-ID`；可接受经格式校验的客户端 `X-Request-ID`，否则服务端生成。
- 时间：UTC RFC 3339；ID：UUID；哈希：小写 SHA-256。
- 请求体采用严格 schema，拒绝未知关键字段；数值必须有限，几何坐标使用 `review.v1` 的统一规范。

成功响应：

```json
{
  "data": {},
  "request_id": "01f0d3f2-8f9b-4f1e-a2d7-a4f0c833a840"
}
```

错误响应：

```json
{
  "error": {
    "code": "TASK_STATE_CONFLICT",
    "message": "任务当前状态不允许该操作",
    "details": {
      "current_status": "REVIEWING"
    }
  },
  "request_id": "01f0d3f2-8f9b-4f1e-a2d7-a4f0c833a840"
}
```

`message` 可面向用户优化，`error.code` 保持稳定；生产堆栈、绝对路径和秘密不得返回。列表响应使用 `items`、`page`、`page_size`、`total`；是否采用游标分页为 `[TBD: 实现时按大数据量验证]`。

## 2. 权限简写

- `admin`：管理员。
- `assigned`：已分配给当前 reviewer 的任务，或 admin。
- `owner`：当前 user 拥有的任务，或 admin。
- `task-read`：admin、该任务 assigned reviewer 或 owner user；其他用户一律按不可见处理。
- `self`：已登录用户本人。

所有 `task-read` 同样约束资产、版本、候选、预览和导出，不能只保护任务列表。

## 3. 接口总表

### 3.1 认证与用户

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| POST | `/auth/login` | 匿名 | 本地账号密码登录，创建会话 |
| POST | `/auth/register` | 匿名 | 自助注册普通用户账号，自动创建会话 |
| POST | `/auth/logout` | 已登录 | 撤销当前会话 |
| GET | `/auth/me` | 已登录 | 当前用户与角色 |
| POST | `/auth/change-password` | self | 修改密码并撤销其他会话 |
| GET | `/users` | admin | 用户分页与角色筛选 |
| POST | `/users` | admin | 创建用户，密码安全注入或要求首次修改 |
| GET | `/users/{user_id}` | admin | 用户详情 |
| PATCH | `/users/{user_id}` | admin | 显示名、角色、状态变更 |
| POST | `/users/{user_id}/password-reset` | admin | 设置临时密码或触发安全重置，撤销会话 |
| POST | `/users/{user_id}/sessions/revoke` | admin/self | 撤销指定用户会话；self 不可借此越权管理角色 |

登录失败统一返回无效凭据，不区分用户不存在与密码错误。登录限流仅属公网增强方案，本地仍须避免日志记录密码。

自助注册仅创建 `role=user`、`status=active`、`must_change_password=false` 的普通用户，用户名经 trim 与 casefold 归一化；重复用户名（含大小写差异）返回 409 `USERNAME_TAKEN`，不返回任何既有账号数据。成功注册会写入审计 `auth.register`，并设置与登录完全相同的 HttpOnly 会话 Cookie。本期仍未启用生产级登录/注册限流，仅依赖输入长度与密码策略校验。

### 3.2 图案、别名与资产

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/patterns` | admin/reviewer | 图案分页；reviewer 用于改类，user 不浏览全局档案 |
| POST | `/patterns` | admin | 创建图案 |
| GET | `/patterns/{pattern_id}` | admin/reviewer；user 仅本人任务关联图案 | 图案详情与授权统计；user 无全局统计 |
| PATCH | `/patterns/{pattern_id}` | admin | 修改名称、说明、状态 |
| DELETE | `/patterns/{pattern_id}` | admin | 软删除/停用，不删除历史 |
| GET | `/patterns/{pattern_id}/aliases` | admin/reviewer；user 仅本人任务关联图案 | 别名列表 |
| POST | `/patterns/{pattern_id}/aliases` | admin | 新增无歧义别名 |
| GET | `/patterns/{pattern_id}/reference-image` | 已登录（admin/reviewer/user） | 返回 active 图案的有效参考样本图像字节；无参考图时 404 `REFERENCE_IMAGE_NOT_FOUND` |
| DELETE | `/pattern-aliases/{alias_id}` | admin | 软删除别名 |
| GET | `/assets/{asset_id}/content` | 关联 task-read、样本管理 admin 或有效导出下载者 | 授权读取图像/文件内容 |
| HEAD | `/assets/{asset_id}/content` | 同上 | 获取长度、类型和哈希元数据 |

资产接口不接收文件系统路径，不能读取未关联资产。HTTP Range 是否支持为 `[TBD: 大文件预览实测]`。

参考图接口只允许读取 active 图案的有效参考样本，选择规则与候选 `reference_*` 字段一致：主标签已确认、训练资格、`split=train`、资产 active，且样本治理标记 `reference_image=true`；同图案多张按相对路径升序取第一张。响应体为真实文件字节（`Content-Disposition: inline`），附带 `Cache-Control: private, max-age=0, must-revalidate`、`Content-Length`、`X-Content-SHA256`、`ETag`；文件名使用资产原始文件名（经安全处理）或 `pattern-{code}-reference.png`，不返回存储键与绝对路径。

本次实测（`var/db/demo.db`）：已登录请求返回 200，`Cache-Control: private, max-age=0, must-revalidate`、`Content-Disposition: inline`；款 108 返回 B 图（`款108/108-1-103-00-1.png`，`Content-Type: image/png`，sha256 `02C2ED8FE8D7EAC954143AED9EDFD201CC3D026B19D0F7BF9D492908FD6D9678`）；084、085、086、120、124、126、159、161 均返回 200 且 `Content-Type: image/jpeg`，各自返回本款 JPG 参考图；087 返回 200 且 `Content-Type: image/png`（库内该款参考图仍为 PNG）。匿名请求返回 401 `AUTH_REQUIRED`；合成图案 `syn-*`（无参考样本）仍返回 404 `REFERENCE_IMAGE_NOT_FOUND`。当前参考库 206 张真实样本覆盖 141 款，全部真实款均有参考图。

### 3.3 两阶段样本导入与样本治理

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| POST | `/sample-imports/mappings` | admin + Idempotency-Key | 上传 CSV/JSON 映射到受控暂存资产，返回 mapping_asset_id 和 sha256 |
| POST | `/sample-imports/validate` | admin | 校验 allowlist 目录与 CSV/JSON 映射，创建校验批次 |
| GET | `/sample-imports/{batch_id}` | admin | 校验/提交状态与统计 |
| GET | `/sample-imports/{batch_id}/issues` | admin | 分页问题列表 |
| POST | `/sample-imports/{batch_id}/commit` | admin + Idempotency-Key | 按相同请求哈希显式提交 |
| POST | `/sample-imports/{batch_id}/cancel` | admin + Idempotency-Key | 取消未提交批次 |
| GET | `/samples` | admin | 样本分页，按标签、实物、批次、split、来源筛选 |
| GET | `/samples/{sample_id}` | admin | 样本、资产、多标签和来源谱系 |
| PATCH | `/samples/{sample_id}` | admin | 实物/批次/变体等治理，不改原图 |
| PUT | `/samples/{sample_id}/labels` | admin + Idempotency-Key | 确认主标签与多标签，计算训练资格 |
| POST | `/samples/{sample_id}/reject` | admin | 标记不可用及原因 |
| DELETE | `/samples/{sample_id}` | admin | 软删除，不破坏模型冻结快照 |

校验请求关键字段：

```json
{
  "source_root_key": "readonly-source-a",
  "mapping_format": "csv",
  "mapping_asset_id": "0d13ca44-31f3-4db9-aabc-c9cb92ee6905",
  "expected_mapping_sha256": "[TBD: 实际映射文件哈希]"
}
```

`source_root_key` 必须来自服务端 allowlist，不能是任意绝对路径。当前原始素材没有映射语义时，校验结果只能是 `unmapped` 清单与问题，不可自动进入可训练提交。

提交请求：

```json
{
  "validation_request_hash": "[TBD: 校验返回的哈希]",
  "expected_lock_version": 0
}
```

### 3.4 模型与配置

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/models` | admin | 模型版本列表与 data_origin 标识 |
| POST | `/models/build` | admin + Idempotency-Key | 从冻结合格数据集构建；真实映射未决时被门禁拒绝 |
| POST | `/models/import` | admin + Idempotency-Key | 导入 manifest + 安全 NPZ 包并做初步检查 |
| GET | `/models/{model_id}` | admin | 模型、数据集、阈值、seed、hash 和报告谱系 |
| POST | `/models/{model_id}/validate` | admin + Idempotency-Key | 完整 shape/dtype/finite/hash 与合成验证 |
| POST | `/models/{model_id}/publish` | admin + Idempotency-Key | 发布已验证版本，成为后续默认版本 |
| POST | `/models/{model_id}/retire` | admin + Idempotency-Key | 停用非当前版本，保留历史 |
| POST | `/models/rollback` | admin + Idempotency-Key | 将既有已验证冻结版本设为当前，生成审计 |
| GET | `/configs` | admin | 配置版本列表 |
| POST | `/configs` | admin + Idempotency-Key | 创建草稿配置 |
| GET | `/configs/{config_id}` | admin | 配置详情 |
| PATCH | `/configs/{config_id}` | admin + Idempotency-Key | 仅修改草稿并更新草稿哈希 |
| POST | `/configs/{config_id}/validate` | admin + Idempotency-Key | schema、数值和算法兼容性校验 |
| POST | `/configs/{config_id}/publish` | admin + Idempotency-Key | 发布不可变配置 |
| POST | `/configs/{config_id}/retire` | admin + Idempotency-Key | 停用配置，不影响历史 attempt |

模型导入/构建响应中的 `data_origin` 必须为 `synthetic/real/mixed`。合成模型响应固定带 `synthetic_warning: "合成模型，不代表真实效果"`。当前真实构建映射门禁错误为 `REAL_DATA_MAPPING_REQUIRED`，不得通过指定另一参数绕过。

真实参考库模型（`data_origin="real"`）固定返回 `synthetic_warning: null`，并在 `evaluation_warning` 中给出原文 `"参考库检索演示；查询图已收录，不代表泛化准确率"`。真实模型训练只允许在开发离线脚本或显式配置下执行；在线 `POST /models/build` 即使部署开启真实构建开关，缺少已确认映射 manifest 时仍返回 `REAL_DATA_MAPPING_REQUIRED`，不会伪造映射。

### 3.5 任务、版本与复核动作

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| POST | `/tasks` | user/admin；创建者为 owner + Idempotency-Key | 上传单块花砖并创建任务；`file` 必填，`description` 可选（≤2000 字，缺失不阻塞识别）；reviewer 不能借此处理未分配任务 |
| GET | `/tasks` | admin 全部；reviewer assigned；user owner | 按权限分页，不依赖客户端传入 owner |
| GET | `/tasks/{task_id}` | task-read | 任务、当前版本、最近 attempt 与结论 |
| POST | `/tasks/{task_id}/assign` | admin | 分派/重分派 reviewer |
| POST | `/tasks/{task_id}/release` | assigned/admin | 释放复核，回到队列 |
| POST | `/tasks/{task_id}/cancel` | owner/admin；reviewer 不可仅因 assigned 取消 | 取消活动任务 |
| GET | `/tasks/{task_id}/attempts` | task-read | attempt 历史与父子关系 |
| GET | `/tasks/{task_id}/attempts/{attempt_id}` | task-read | 候选、依据、质量和模型快照 |
| GET | `/tasks/{task_id}/versions` | task-read | 非破坏式版本树 |
| POST | `/tasks/{task_id}/versions` | assigned + Idempotency-Key | 提交操作链，创建新派生版本 |
| GET | `/tasks/{task_id}/versions/{version_id}` | task-read | 操作链、父版本和资产信息 |
| POST | `/tasks/{task_id}/versions/{version_id}/preview` | assigned + Idempotency-Key | 生成可重建预览，不改原图 |
| POST | `/tasks/{task_id}/perspective-suggestions` | assigned | 返回四点自动建议，不创建确认结果 |
| POST | `/tasks/{task_id}/versions/undo` | assigned | 以基线版本/锁版本撤销，保留分支 |
| POST | `/tasks/{task_id}/versions/redo` | assigned | 重做已存在分支 |
| POST | `/tasks/{task_id}/reidentify` | assigned（非 COMPLETED）；重新打开仅 admin + Idempotency-Key | 固定版本显式新建关联 attempt |
| POST | `/tasks/{task_id}/confirm` | assigned + Idempotency-Key | 人工确认类别、改类或无法确定 |
| POST | `/tasks/{task_id}/retry` | admin，owner 权限 `[TBD]` + Idempotency-Key | 对 FAILED 任务显式重试，新建 attempt |
| POST | `/tasks/{task_id}/archive` | admin；owner 是否允许 `[TBD]` | 归档 COMPLETED/CANCELLED 任务 |

创建任务使用 `multipart/form-data`：字段 `file` 必填，可选 `client_metadata` 严格 JSON。图像默认 10 MiB/2000 万像素，超限在流式上传或真实解码阶段拒绝。

首次创建成功响应示例（仅为契约示例，非运行结果）：

```json
{
  "data": {
    "task_id": "efaa4a0d-e18f-43a4-8f2a-46e13ee82f04",
    "status": "UPLOADED",
    "lock_version": 0,
    "content_sha256": "[TBD: 上传字节实际 SHA-256]",
    "deduplicated": false
  },
  "request_id": "01f0d3f2-8f9b-4f1e-a2d7-a4f0c833a840"
}
```

版本创建请求：

```json
{
  "base_version_id": "4c4de97b-c0a1-45c5-80a2-7996386f6764",
  "expected_lock_version": 3,
  "operations": [
    {
      "type": "rotate",
      "angle_degrees": 90,
      "direction": "clockwise"
    },
    {
      "type": "crop_rect",
      "rect": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8}
    }
  ]
}
```

几何字段与完整操作类型见 `review.v1`。服务端根据操作顺序渲染派生资产；不能只保存 Fabric.js 私有对象图。

重识别请求：

```json
{
  "asset_version_id": "4c4de97b-c0a1-45c5-80a2-7996386f6764",
  "parent_attempt_id": "05d689b5-c24f-4b52-bb1c-99082f92e112",
  "expected_lock_version": 4
}
```

成功为 HTTP 202，返回新 `attempt_id`、递增的 `sequence_no` 和任务 `RECOGNIZING_REVISION`；不得返回“复用首次 attempt”。模型与配置默认取当前发布快照并固化，是否允许 admin 指定验证模型为 `[TBD: 受控实验接口策略]`。

确认请求：

```json
{
  "base_attempt_id": "05d689b5-c24f-4b52-bb1c-99082f92e112",
  "asset_version_id": "4c4de97b-c0a1-45c5-80a2-7996386f6764",
  "expected_lock_version": 5,
  "outcome": "confirmed",
  "pattern_id": "48b32562-cf1c-4e97-9020-52f1b8b41254",
  "comment": "人工核对候选与图案档案后确认"
}
```

无法确定时 `outcome="unable_to_determine"`、`pattern_id=null`，原因必填。确认响应为 `COMPLETED`，同时返回回流样本 ID 或不可回流原因；不会由候选 `gate_passed` 自动触发。

任务候选（`data.candidates[]`、`data.recognition.candidates[]`）在既有字段之后新增以下稳定字段，语义为“参考库检索演示”而非泛化证据：

| 字段 | 含义 |
|---|---|
| `reference_sample_id` | 该图案参考样本 ID；无有效参考样本时为 `null` |
| `reference_asset_id` | 参考图资产 ID；无则为 `null` |
| `reference_image_url` | 有参考图时固定为 `/api/v1/patterns/{pattern_id}/reference-image`，否则为 `null` |
| `reference_original_filename` | 资产原始文件名；缺失时取样本相对路径的文件名部分；无则为 `null` |
| `reference_archive_no` | 参考样本档号（`physical_tile_id`）；无则为 `null` |

参考样本选择规则：样本未删除、`label_status=confirmed`、`training_eligible=true`、`split=train`、存在未删除且已确认的主标签、资产 active，且治理字段 `reference_image=true`；同图案多张按相对路径升序取第一张。参考库已收录查询图，Top-1/距离只表示检索一致性，不代表泛化准确率；不得据此宣称真实识别准确率。

本次实测：查询 A（`款108/108-1-018-00-0.png`）由 user1 上传时因内容去重返回既有任务 `283e55bc-3d0e-4fd3-bb77-bcd9d989f746`；root 对该任务执行 reidentify，新 attempt `7c327e2f-83b3-4677-9b20-752812bbbf04` 使用模型 `real-library-353baf70a03a-20261119T171219-3c9468b0`。Top-1 为款 108（`d=8.774556004010526`、`margin=14.470573718307024`、`gate_passed=false`），候选存在 `reference_image_url=/api/v1/patterns/{pattern_id}/reference-image`，参考档号 `108-1-103-00-1`，参考文件 `108-1-103-00-1.png`；款 124（JPG）进入 Top4（`d=25.924996837173904`）但 Top1 未变，其余 Top5 候选的 `gate_passed` 均为 false。A 已收录在参考库中，该结果只表示参考图库检索一致性，不代表泛化准确率。

### 3.6 复核队列、审计与监控

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/review-queue` | reviewer 仅 assigned；admin 全部 | 按优先级、状态和创建时间分页 |
| POST | `/review-queue/{task_id}/start` | assigned | REVIEW_QUEUED→REVIEWING，锁版本校验 |
| GET | `/review-queue/{task_id}/work-package` | assigned | 原图、版本、候选、依据和图案简要信息 |
| GET | `/audit-logs` | admin | 按操作者、资源、动作、结果、request_id 和时间筛选 |
| GET | `/monitoring/live` | localhost 基础探活 | 仅返回存活，不泄露版本/路径 |
| GET | `/monitoring/ready` | localhost 基础探活 | 检查 DB、默认模型和存储可用性 |
| GET | `/monitoring/overview` | admin | 任务状态、失败、外部积压和存储摘要 |
| GET | `/monitoring/metrics` | admin | 已采集 P50/P95 等；无数据时明确为空 |

`/monitoring/live`、`/monitoring/ready` 的认证与绑定策略在部署时限制为 loopback；LAN/public 不得直接照搬。

### 3.7 导出

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| POST | `/exports` | 已登录，范围受角色限制 + Idempotency-Key | 创建 JSON/CSV/ZIP 导出 |
| GET | `/exports/{export_id}` | 创建者且仍有权，或 admin | 导出状态与统计 |
| GET | `/exports/{export_id}/content` | 同上 | 下载未过期结果 |
| DELETE | `/exports/{export_id}` | 创建者或 admin | 删除未过期导出文件并使元数据过期 |

请求示例：

```json
{
  "format": "zip",
  "scope": {
    "task_ids": ["efaa4a0d-e18f-43a4-8f2a-46e13ee82f04"]
  },
  "include": {
    "original_assets": true,
    "derived_assets": true,
    "attempts": true,
    "review_actions": true
  }
}
```

服务端忽略任何客户端传入的越权 owner/assignee 过滤提升权限。ZIP 条目使用生成名和 manifest，不包含绝对路径、`..` 或用户提供的任意条目名。CSV 明确 UTF-8、列 schema 和公式注入转义策略；JSON 带 schema 版本。

### 3.8 外部复核回调

| 方法 | 路径 | 权限 | 幂等要求 | 用途 |
|---|---|---|---|---|
| POST | `/tasks/{task_id}/external-review-jobs` | 已登录；admin 任意任务，reviewer 仅本人被分派任务，user 一律 404 | 必带 `Idempotency-Key`（1–128 位字母/数字/`._:-`）；同 key 同任务返回 202 + `Idempotent-Replay: true`，同 key 不同任务 409 `IDEMPOTENCY_PAYLOAD_CONFLICT` | 提交外部复核 job，成功 202 |
| GET | `/external-review-jobs/{job_id}` | 已登录；admin 或关联 task-read，字段裁剪 | 只读 | 外部任务状态、重试和错误摘要；`lock_version` 仅 admin 视图返回 |
| POST | `/external-review-jobs/{job_id}/cancel` | admin | body `TaskLockRequest`（含 `expected_lock_version`）；锁版本过期 409 `LOCK_VERSION_CONFLICT` | 请求取消，不直接改变人工结论 |
| POST | `/integrations/review-jobs/{job_id}/callback` | 专用回调鉴权，不使用普通用户角色 | job_id + 事件幂等键；重复同内容返回原 ACK，不同内容 409 | 接收 `review.v1` 建议或状态 |

- 任务状态机：仅 `REVIEW_QUEUED`/`REVIEWING` 允许提交；其它状态返回 409 `TASK_STATE_CONFLICT`，响应 `details.current_status` 给出当前状态。
- 返回体 `data` 至少包含 `job_id`、`status`、`adapter_type`、`schema_version`；`lock_version` 仅 admin 视图返回。
- HTTP 外部复核默认关闭（`http_review_enabled=false`）；本地适配器 `LocalReviewAdapter` 为默认实现，提交后 `adapter_type=local`、`schema_version=review.v1`。
- 回调鉴权：`external_review_callback_token` 未配置 → 503 `REVIEW_CALLBACK_AUTH_NOT_CONFIGURED`；Bearer 错误 → 401 `REVIEW_CALLBACK_AUTH_INVALID`；body 不是合法 `review.v1` 事件或 `event_hash` 不匹配 → 422 `EXTERNAL_REVIEW_SCHEMA_INVALID`。
- 回调不能直接写 `final_pattern_id` 或 `COMPLETED`；回调鉴权、重放防护和迟到结果见 [review-contract.md](review-contract.md)。

### 3.9 待入库草稿与双签入库（2026-11-21 新增）

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/intake-drafts` | admin/reviewer | 按 `status=pending\|approved\|rejected\|superseded` 分页查询草稿 |
| GET | `/intake-drafts/{draft_id}` | admin/reviewer | 草稿详情、来源任务/图像、双签证据 |
| POST | `/intake-drafts/{draft_id}/approve` | admin/reviewer | 当前角色签署；body 可选 `proposed_code`、`proposed_name`、`description` |
| POST | `/intake-drafts/{draft_id}/reject` | admin/reviewer | 驳回草稿，body 可选 `reason` |

- 双签语义：reviewer 与 admin 各签一次；两签齐备后自动创建 `Pattern`，草稿 `status=approved` 并写 `resulting_pattern_id`。单方签署后仍为 `pending`。
- 同角色重复签 → 409 `DRAFT_ALREADY_APPROVED`；非 `pending` → 409 `DRAFT_NOT_PENDING`；`proposed_code` 已存在 → 409 `DUPLICATE_CONTENT`；普通用户 → 403 `FORBIDDEN`。
- 编码缺省自动生成 `INTAKE-{draft_id 前 8 位大写}`，冲突时追加 `-2` 等后缀；名称缺省取文字说明前 60 字。
- `DB_HIT`/`DB_MISS` 不是独立接口：`GET /tasks/{id}` 与 attempt 详情透出 `match_decision`、`matched_pattern`、`intake_draft_id`、`intake_draft_status`。阈值来自 `library-self/v2` 库内自检索标定（`tau_distance=13.308135`、`tau_margin=2.0`），`gate_passed` 按距离与 margin 判定；三态展示字段见 §3.10。

### 3.10 属性检索与三态判定（2026-11-26 新增）

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| POST | `/search/text` | 登录用户 | 按配色/题材/几何/布局描述检索「款-色」，body `{query, top_k}` |

- `query`：非空字符串；`top_k`：1–50，默认 8。字段校验失败返回 400 `VALIDATION_ERROR`；未登录返回 401 `AUTH_REQUIRED`。
- 返回 `data`：`ok`、`query`、`terms`、`results[]`（`code`、`kuan`、`name`、`score`、`tags`、`colors`、`swatch`、`reason`、`thumb_url`）、`n_matched`、`unanswerable_terms`、`weak_terms`、`fallback`、`fallback_used`、`note`、`coverage`。
- `score` 是概念覆盖率加权分，**不是概率**；`thumb_url` 指向 `/patterns/{pattern_id}/reference-image`。
- 三态字段随任务/attempt 详情返回：`match_decision_detail` 含 `decision`（`DB_HIT`/`DB_MISS`，兼容字段）、`level`（`match`/`candidate`/`novel`）、`reason`（中文）、`boundary`（`tau_distance`、`tau_margin`、`near_miss_distance`）与 `colorway`（`single`/`same`/`uncertain`）。
- 候选对象新增 `colors`（中文色名）与 `swatch`（色卡十六进制色）；数据来自 `backend/app/data/pattern_attributes.json`，同款异色分别给出。
- 边界口径：`near_miss_distance = 1.5 × tau_distance`，依据库内自检索标定与库外探针最小 d1（≈1.53×τ）；不得据此宣称泛化准确率。

## 4. 幂等与内容去重

### 4.1 规范化请求哈希

`request_hash = SHA-256(operation + normalized_json + uploaded_content_sha256)`。规范化包括字段名、必选项和语义默认值，不包括 Idempotency-Key 本身；数组是否排序由操作 schema 定义，操作链绝不能无序排序。

### 4.2 任务创建规则

| 条件 | 响应 | 副作用 |
|---|---|---|
| 同用户、同 `create_task`、同 key、同 request hash | HTTP 200 原任务，响应头 `Idempotent-Replay: true` | 不新建任务/attempt/资产逻辑记录 |
| 同用户、同 key、不同 request hash | HTTP 409 `IDEMPOTENCY_PAYLOAD_CONFLICT` | 无任何新任务 |
| 同用户、同图像内容、不同 key | HTTP 200 返回已有任务，`deduplicated=true`、`duplicate_of_task_id` 和提示 | 不新建 attempt；记录本次去重审计 |
| 不同用户相同图像内容 | 各自按本人数据创建，不返回他人任务信息 | 禁止跨用户去重泄露 |
| 已有任务需要新模型/版本结果 | 调用 `/tasks/{id}/reidentify` | 创建关联新 attempt |

同内容复用返回的 `requested_payload_applied=false`（若存在额外元数据差异），客户端必须展示提示。是否允许在归档后仍复用为 `[TBD: 产品保留策略]`，但不能悄悄复制他人或归档数据。

### 4.3 其他操作

重识别、确认、版本创建、导入提交、模型动作和导出均按用户+操作+key 唯一。不同 payload 使用同 key 返回 409；处理中重复请求返回当前资源状态，不并发执行第二次。外部回调使用 job_id+事件幂等键和请求哈希，重复同内容返回原 ACK，不同内容返回 409。

## 5. 稳定错误码

| HTTP | `error.code` | 场景与处理 |
|---|---|---|
| 400 | `VALIDATION_ERROR` | schema、坐标、枚举或字段组合错误 |
| 400 | `IMAGE_DECODE_FAILED` | 真实解码失败或格式损坏 |
| 400 | `IMAGE_UNSUPPORTED` | 不支持格式、多页策略未支持等 |
| 400 | `NO_VALID_DESCRIPTORS` | 仅用于需要同步失败的算法接口；任务识别中通常作为 warning 并进入人工复核 |
| 400 | `IMPORT_MAPPING_INVALID` | 映射缺失、别名歧义、主标签冲突；只能盘点或修正后重校验 |
| 400 | `REAL_DATA_MAPPING_REQUIRED` | 缺少已确认的真实 mapping manifest，或映射不完整；参考库映射已提供，但仍须通过已确认 manifest 与隔离校验 |
| 400 | `MODEL_ARTIFACT_INVALID` | manifest、shape、dtype、finite、数组限制或 hash 校验失败 |
| 400 | `COVARIANCE_NUMERICALLY_UNSTABLE` | 伪逆后仍无效、秩为零或非有限距离，不直接求逆 |
| 401 | `AUTH_REQUIRED` | 无会话或会话过期 |
| 401 | `AUTH_INVALID_CREDENTIALS` | 登录失败，不泄露账号存在性 |
| 403 | `FORBIDDEN` | 角色不足或已认证但无操作权 |
| 404 | `RESOURCE_NOT_FOUND` | 不存在或不可见，防越权枚举 |
| 404 | `REFERENCE_IMAGE_NOT_FOUND` | active 图案没有有效参考样本，或参考图文件不可用 |
| 409 | `IDEMPOTENCY_PAYLOAD_CONFLICT` | 同 key 不同 payload |
| 409 | `TASK_STATE_CONFLICT` | 非法状态迁移、重复确认或取消竞争 |
| 409 | `LOCK_VERSION_CONFLICT` | expected lock version 过期 |
| 409 | `DUPLICATE_CONTENT` | 在不能自动复用的操作中遇到重复；任务创建优先按 4.2 返回复用提示 |
| 409 | `USERNAME_TAKEN` | 自助注册用户名已被占用（含大小写/归一化冲突） |
| 409 | `IMPORT_VALIDATION_STALE` | 校验后映射/目录变化或批次过期 |
| 409 | `MODEL_NOT_PUBLISHED` | 默认模型未发布或指定版本不可识别 |
| 410 | `EXPORT_EXPIRED` | 导出文件已过期 |
| 413 | `IMAGE_TOO_LARGE` | 流式上传超过默认 10 MiB 或配置值 |
| 413 | `IMAGE_PIXEL_LIMIT_EXCEEDED` | 真实解码超过默认 2000 万像素或配置值 |
| 422 | `PREVIEW_RENDER_FAILED` | 操作链有效但渲染失败，原版本不变 |
| 422 | `EXTERNAL_REVIEW_SCHEMA_INVALID` | 回调 schema/hash/几何数据无效 |
| 429 | `RATE_LIMITED` | 仅限流启用后使用；本期不声称已生产配置 |
| 500 | `INTERNAL_ERROR` | 未分类内部错误，只返回 request_id |
| 503 | `STORAGE_INSUFFICIENT` | 磁盘不足或无法安全写入，清理临时文件 |
| 503 | `DATABASE_BUSY` | 超过 busy timeout，可稍后重试，不能无脑无限重试 |
| 504 | `EXTERNAL_REVIEW_TIMEOUT` | 外部复核超时；按任务上下文异步记录或同步返回 |

所有失败响应必须带 `request_id`。预期算法警告如 `NO_VALID_DESCRIPTORS`、灰度无颜色证据可放在 `data.warnings[]`，每项含 `code/message/details`；警告不会自动使任务完成。

## 6. 样本 CSV/JSON 映射契约

### 6.1 字段约定

| 字段 | 必需性 | 说明 |
|---|---|---|
| `pattern_code` | 主标签映射必需 | 对应 patterns.code，不从目录名猜测 |
| `pattern_name` | 可选交叉校验 | 与编码不一致时报错，不自动修正 |
| `relative_path` | 必需 | 相对 allowlist 根，规范化后拒绝 `..`、绝对路径和链接逃逸 |
| `physical_tile_id` | 正式训练必需 | 实物隔离键 |
| `capture_batch_id` | 正式训练必需 | 拍摄/扫描批次隔离键 |
| `variant` | 可选 | 多变体语义由用户后续映射提供 |
| `split` | 可选建议 | `train/validation/test`；构建器仍检查隔离冲突 |
| `source` | 必需 | 手机、扫描、回流等受控来源 |
| `aliases` | 可选 | 仅辅助唯一解析；歧义时报错 |
| `labels` | 多标签扩展 | 对象数组：pattern_code、label_role、confirmation_status |
| `sha256` | 必需 | 与图像实际内容一致 |
| `metadata` | 可选 | 严格 schema 允许的补充字段 |

CSV 用单主标签列和受控 JSON 字符串扩展 `labels`，或使用独立多标签映射文件；最终 CSV 方言、分隔符和转义为 `[TBD: 样例映射确认]`。JSON 为条目数组或带 `schema_version/items` 的对象，二者最终只选一种为 `[TBD: 实现前冻结]`。

### 6.2 目录约定

- 根目录只引用服务端 allowlist 的逻辑键。
- 映射文件与图像路径均以该根为基准；原始 `训练测试素材/` 只读。
- 目录层级本身不隐含 pattern、变体或 split，除非用户后续提供明确映射。
- 缺失映射时仅允许输出清单：相对路径、字节数、SHA-256、真实格式、尺寸、解码问题和 `unmapped` 状态；禁止提交正式训练。

## 7. 版本与兼容策略

- 公共 API 以 `/api/v1` 为稳定边界；破坏性变更升级主版本，不在旧版本偷偷改字段语义。
- 新增可选响应字段可向后兼容，新增必填请求字段不行。
- `review.v1` 独立于 `/api/v1` 演进，适配器负责转换。
- 错误码只可在充分论证后新增，不能复用同一 code 表达不兼容语义。
- OpenAPI 文档、review schema 和导出 schema 的具体生成/存放路径为 `[TBD: 实现后确定并纳入测试]`。

## 8. 本次范围与证据索引（2026-11-20）

- **本次实际覆盖的接口证据**：`/api/v1/auth/login`、`/auth/register`、`/tasks`、任务候选、分派/开始复核/版本/重识别/确认、`/patterns/{pattern_id}/reference-image`、模型与监控基础路径；具体调用与状态见测试报告 §10 和最小闭环报告。
- **已记录的接口事实**：匿名 `/register` 返回成功并自动进入普通用户会话；查询 A 由 user1 上传时因内容去重返回既有任务，root 执行 reidentify 后新 attempt 使用真实模型；Top-1=108、全部 `gate_passed=false`；参考图接口返回 200、`image/png`、32609 字节且 SHA-256 与 B 图一致。A 已收录在参考库，不是泛化指标。
- **未覆盖或未实测**：公网/LAN/HTTPS、生产限流、跨机部署、真实外部复核回调联通；`/integrations/review-jobs/...` 等外部复核路由已于 2026-11-22 挂载到主路由，但真实外部服务联通仍未实测，当前只有本地适配器与契约/路由测试。`/monitoring/live`、`/monitoring/ready` 的认证与绑定仍需按部署边界配置。
- **地址口径**：Windows 本机标准地址 `http://127.0.0.1:8000`；E2E 临时服务使用 8011；发布包独立验证使用 8001。均不表示公网可用。
- **证据索引**：
  - 实际 API 调用、注册、参考图与发布包：[`docs/test-report.md`](test-report.md) §10；
  - 最小闭环调用链：[`docs/minimal-demo-report.md`](minimal-demo-report.md)；
  - 参考库检索边界：[`docs/algorithm.md`](algorithm.md) §13.1；
  - 需求最新约束与待补输入：[`docs/requirements.md`](requirements.md) §11。
- 本段只补充证据入口，不把契约示例写成运行结果，也不修改上文已记录的实测值。