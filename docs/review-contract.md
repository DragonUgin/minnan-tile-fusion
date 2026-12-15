# 复核层 `review.v1` 契约

## 1. 定位与边界

复核层由内部实现、版本化 HTTP schema 和可替换适配器构成。它负责提供候选、质量、几何建议和处理状态，**不负责最终人工确权**。

- 本地适配器：直接调用内部复核用例，作为 localhost 基础演示默认实现。
- HTTP 适配器：将同一领域请求映射到外部 `review.v1` 服务；默认关闭，未做远程联通或公网验证。
- 业务服务：唯一有权修改任务状态、当前版本、分派和人工结论的组件。
- 外部服务：不得直接访问数据库，不得直接写 `final_pattern_id`，不得把任务置为 `COMPLETED`。
- API `/api/v1` 与复核 `review.v1` 独立版本化，由适配器转换。

## 2. 适配器端口

| 操作 | 输入 | 输出 | 说明 |
|---|---|---|---|
| `submit` | `ReviewRequest` | `ReviewAccepted` | 提交建议/处理请求，同一幂等键和哈希只创建一个逻辑 job |
| `get_status` | job ID + 当前授权上下文 | `ReviewStatus` | 查询 pending/running/succeeded/failed 等，不泄露其他任务 |
| `cancel` | job ID + 期望任务锁版本 | `ReviewAccepted` | 请求取消；无法立即取消时靠 superseded/迟到结果防护 |
| `health` | 无业务数据 | 可用/不可用及 schema 版本 | 不返回秘密、路径或其他任务信息 |

本地实现可以同步完成计算，但仍写相同的 job/attempt 谱系；HTTP 实现默认异步。两者都必须经过统一结果校验和任务状态检查。

## 3. 传输与通用字段

- 媒体类型：`application/json`；schema 标识字段 `schema_version="review.v1"`。
- 所有请求含 `job_id`、`request_id`、`idempotency_key`、`request_hash`、`submitted_at`、`deadline_at`。
- ID 使用 UUID；时间为 UTC RFC 3339；哈希为小写 SHA-256。
- JSON 默认 `additionalProperties=false`；未知字段、非有限浮点、超界数组和非法坐标均拒绝。
- 请求哈希基于规范化 JSON；`idempotency_key` 不纳入哈希，操作链的顺序不得被规范化过程改变。
- 错误包含稳定 `code/message/request_id/details`，不得包含堆栈、秘密或服务器路径。

## 4. 输入 schema

### 4.1 顶层结构

| 字段 | 类型/必需性 | 语义 |
|---|---|---|
| `schema_version` | string，必需 | 固定 `review.v1` |
| `job` | object，必需 | job_id、request_id、idempotency_key、request_hash、deadline_at、attempt_number |
| `task` | object，必需 | task_id、status_snapshot、lock_version、priority；不含其他用户数据 |
| `attempt` | object，必需 | attempt_id、parent_attempt_id、sequence_no、trigger_type |
| `asset_version` | object，必需 | version_id、parent_version_id、content_sha256、operation_chain |
| `assets` | array，必需 | 原图与当前派生图的安全描述和受控下载引用 |
| `recognition` | object，可空 | 已有 Top-K、距离、间隔、相似度分数和证据 |
| `model` | object，可空 | model_version、config_version、artifact_manifest_hash、data_origin |
| `capabilities` | object，必需 | 请求候选、透视建议、质量检查等，不包括“自动确认” |
| `callback` | object，HTTP 必需 | callback_url、credential_reference、支持的回调签名版本 |

合成模型的 `data_origin` 必须为 `synthetic`，并携带固定警告，防止外部结果被误标为真实效果。

### 4.2 资产引用

| 字段 | 类型/必需性 | 语义 |
|---|---|---|
| `asset_id` | UUID，必需 | 授权范围内的资产 ID |
| `role` | enum，必需 | `original/current/preview` |
| `sha256` | string，必需 | 下载后必须重新计算并匹配 |
| `byte_size` | integer，必需 | 有界下载校验 |
| `media_type` | string，必需 | 与真实解码交叉检查 |
| `width/height` | integer，必需 | 坐标解释和解码校验 |
| `download_url` | string，HTTP 必需 | 短时、单 job、单资产授权 URL，不是本地路径 |

HTTP 适配器生成下载 URL，业务系统不将 `storage_key`、绝对路径或长期令牌写入契约。外部回传派生资产时使用一次性上传槽和预期 hash/size；是否启用该能力 `[TBD: 外部实现需求]`，未启用时仅返回参数和建议。

### 4.3 识别依据

每个候选包含：

- `pattern_id/pattern_code/name`；
- `rank`；
- `distance`、`distance_squared`、`margin`；
- `similarity_score` 及固定 `score_semantics="non_probability"`；
- `gate_passed`，只表示阈值建议；
- `model_version/config_version/threshold_version`；
- `evidence`：质量警告、描述子数量、有效秩、特征组摘要和必要的匹配摘要。

候选不足两个时 `margin=null`。不得将 `gate_passed=true` 解释为最终确认。

`margin` 与 `similarity_score` 可为 `null`；字段缺省按 `null` 解释，以便请求快照 round-trip 不失真。

**样本级展示字段不进快照（2026-11-22）**：普通 HTTP 候选响应为修复「同款异地参考图张冠李戴」新增了 `nearest_sample`（该款内最相似样本）与 `pattern_samples`（该款全部库内样本）。这两个字段**有意不进入 `review.v1` 候选快照**，`snapshot_candidate_evidence()` 会显式剔除（`backend/app/services/external_reviews.py:104`、`:623`），以保持既有 `request_hash` 结构与 `additionalProperties=false` 不变。外部复核方若也需要样本级信息，须按白名单显式扩展 `ReviewCandidate` 并升版本，不能依赖透传。

## 5. 几何与操作链

### 5.1 坐标系

- 根坐标来自原始资产经 EXIF 方向规范化后的工作图。
- 每个操作的坐标都相对于**该操作输入画布的宽和高**，使用 `[0,1]` 标准化浮点。
- 点在图像边界上允许 0 或 1；多边形至少 3 个不同点，禁止自交和零面积。
- 服务端同时保存输入/输出宽高，以便精确重建像素坐标；前端负责 Fabric.js 对象与业务坐标转换。
- 操作按数组顺序执行，不能交换后假设结果相同。

### 5.2 操作类型

| `type` | 关键字段 | 约束与结果 |
|---|---|---|
| `crop_rect` | `rect{x,y,width,height}` | 矩形在输入画布内且面积大于配置最小值；输出为裁剪图 |
| `rotate` | `angle_degrees`、`expand_canvas` | 支持任意角度；正负方向和坐标轴约定固定，默认顺时针正角；输出尺寸保存 |
| `rotate_90` | `quarter_turns` | 整数，规范化为 0/1/2/3，明确顺时针步进 |
| `mask_rect` | `mode`、`rect` | `keep/remove`；按顺序生成透明有效区，不直接覆盖原图 |
| `mask_polygon` | `mode`、`points[]` | `keep/remove`；多边形合法，坐标相对操作输入 |
| `perspective_rectify` | `source_quad[4]`、`output_size`、插值、边界模式 | 四点顺序左上/右上/右下/左下；二维单应，不是三维重建 |
| `perspective_suggestion_applied` | `suggestion_id`、`source_quad[4]` | 记录自动建议已被人工调整/接受，不能无审计地隐式应用 |

派生图涉及遮罩时使用保留透明信息的工作格式，算法输入再按模型配置合成底色。具体派生编码格式和压缩级别 `[TBD: 实现后根据质量与体积验证]`。

### 5.3 版本、撤销与重做

- `asset_version` 携带不可变 `version_id` 和 `parent_version_id`；操作链可重放到同一内容哈希。
- 预览使用 `base_version_id + proposed_operations + request_hash`，可缓存但不修改当前指针。
- 撤销以当前版本和父版本计算目标，可创建 `creation_reason=undo` 的新分支或移动指针；历史版本不删。
- 重做只能走向已存在的后继分支；在新编辑后旧重做分支仍保留，但当前路径明确。
- 重识别请求只接受已持久化版本，未保存的画布预览不能成为无谱系输入。

## 6. 输出 schema

### 6.1 成功结果

| 字段 | 类型/必需性 | 语义 |
|---|---|---|
| `schema_version` | 必需 | `review.v1` |
| `job_id/request_id` | 必需 | 与请求一致 |
| `idempotency_key/request_hash` | 必需 | 重放与篡改检查 |
| `status` | 必需 | `succeeded`；部分建议通过 warnings 表达 |
| `attempt_id/task_id` | 必需 | 必须匹配当前有效上下文 |
| `candidates` | array，可为空 | Top-K 建议，不包含 final_outcome |
| `quality` | object | 解码、曝光、模糊、完整性等结构化结果 |
| `perspective_suggestions` | array | 四点建议、建议 ID 和依据，不自动应用 |
| `artifacts` | array，可空 | 经授权和 hash 校验的派生资产引用 |
| `warnings` | array | `NO_VALID_DESCRIPTORS` 等稳定警告 |
| `diagnostics` | object | 耗时、有效秩等净化诊断 |
| `completed_at` | 必需 | 外部处理完成时间，不是人工确认时间 |

成功结果进入业务服务后，只能更新 attempt/候选/建议并使任务回到适当复核状态。任务仍需 reviewer/admin 调用确认接口。

### 6.2 失败结果

`status="failed"`，包含稳定错误：

- `REVIEW_INPUT_INVALID`：schema、图像或几何不合法；
- `REVIEW_MODEL_UNAVAILABLE`：模型未发布或不可用；
- `REVIEW_MODEL_ARTIFACT_INVALID`：包校验失败；
- `REVIEW_TIMEOUT`：处理超时；
- `REVIEW_CAPACITY_EXCEEDED`：有界容量拒绝；
- `REVIEW_INTERNAL_ERROR`：未分类内部错误；
- `REVIEW_CANCELLED`：已接受取消。

HTTP 层错误与业务失败不能混为一谈。可重试的网络/服务错误由适配器分类，不可重试的 schema/鉴权错误立即失败并审计。

## 7. 超时、重试与幂等

### 7.1 超时

分别配置连接、读取、总 deadline 和本地 lease；具体毫秒值均为 `[TBD: 受控环境实测]`。客户端 deadline 必须早于或等于服务端 job deadline 的兼容窗口，防止仍在执行时重复提交。

### 7.2 重试

- 仅对网络中断、HTTP 408/429/502/503/504 等明确瞬态错误进行有界指数退避和抖动。
- 最大次数、初始/最大退避和总时间窗均为 `[TBD: 配置标定]`；不得无限循环。
- 400/401/403/404/409/422 默认不重试，先修复请求、鉴权或状态。
- 每次重试保持同一逻辑 job、幂等键和 request_hash，增加 `attempt_number`；外部提供新 transport request ID 以便诊断。
- 重试前检查任务是否取消、归档、superseded 或已有新 attempt，过期请求不再发送。

### 7.3 重复与迟到结果

- 同 job、同幂等键、同 hash：返回首次 ACK 或当前结果，不重复执行。
- 同 key、不同 hash：HTTP 409 `IDEMPOTENCY_PAYLOAD_CONFLICT`。
- 同 job 不同回调事件需有事件 ID；完全重复事件返回原 ACK。
- 当前 attempt 已被替换、任务锁版本不符或 job 已 superseded：结果只写迟到事件审计，不改变当前候选和任务状态。
- 回调处理采用短事务和条件更新，不能仅凭外部 job_id 直接覆盖。

## 8. 回调鉴权与传输安全边界

本期 HTTP 适配器默认关闭，以下是启用方案而非已验证安全能力：

1. 回调路径不依赖普通用户会话；使用独立凭据和仅允许该 job 的授权范围。
2. 推荐 HMAC 签名覆盖 `timestamp + nonce + raw_body`，头部包含签名版本、时间戳、nonce 和签名；使用常量时间比较。
3. 服务端校验时间窗并保存有界 nonce 重放记录；时间窗和保留期 `[TBD: 时钟与重试策略]`。
4. HMAC 秘密通过环境或专用秘密管理注入，数据库只保存凭据引用；若使用 opaque bearer token，也只保存其摘要。秘密不得进入 `review.v1` body、审计或日志。
5. 非 loopback 传输必须 HTTPS，校验证书和主机名；仅对可信代理处理转发头。公网还需 allowlist、限流、CSRF 边界评估和安全测试。
6. 下载/回调 URL 限制协议、主机、端口和路径，防 SSRF；禁止外部提供任意 `file://`、本地路径或内网管理地址。
7. 回调 body、数组、资产和 NPZ 均有大小上限；下载后重新验证字节数、hash、真实格式和像素。
8. 无有效鉴权返回 401/403，schema 不合法返回 422，重放冲突返回 409；响应不泄露秘密或任务是否属于其他用户。

## 9. 本地与 HTTP 一致性测试契约

同一组自造/合成输入应验证：

- 相同请求 DTO 在本地和 HTTP fake adapter 下得到相同领域状态迁移；
- 无有效描述子、空候选和灰度图均保留警告语义；
- 透视点、操作顺序和撤销/重做经过序列化后不变；
- 重复 ACK、同 key 不同 hash、超时、迟到回调和取消结果符合第 7 节；
- 任何 `gate_passed`、高分候选或外部 succeeded 都不会使任务自动 `COMPLETED`；
- 外部 schema 升级至未知版本时明确拒绝，不静默按 v1 解析。

这些均是预期测试，不代表当前已运行或通过。

## 10. 本次范围与证据索引（2026-11-20）

- **已覆盖的契约能力**：本地 `LocalReviewAdapter` 契约、HTTP 适配器编码/重试/错误映射（使用 `httpx.MockTransport` 验证）、操作链与透视/撤销重做序列化、幂等与迟到结果语义。对应测试见 `tests/test_review_adapters.py` 与 `tests/test_algorithms_core.py`。
- **当前实际挂载状态（2026-11-22 更新）**：`api/external_reviews.py` 已在 `api/router.py` 注册，对外提供 `POST /tasks/{task_id}/external-review-jobs`、`GET /external-review-jobs/{job_id}`、`POST /external-review-jobs/{job_id}/cancel`、`POST /integrations/review-jobs/{job_id}/callback` 四条路由，内部调用 `services/external_reviews.py` 的 `ExternalReviewJobService`。HTTP 外部复核默认关闭（`http_review_enabled=false`），默认走 `LocalReviewAdapter`；回调鉴权未配置 `external_review_callback_token` 时返回 503 `REVIEW_CALLBACK_AUTH_NOT_CONFIGURED`。`api/review.py` 与 `services/review.py` 仍是与已挂载 `api/reviews.py` 路径冲突的旧实现，当前未注册、未删除。契约与路由测试通过**不等于**生产外部联通已验证。
- **边界**：`perspective_rectify` 仅是二维单应变换，不是三维重建；自动透视点只是建议，须人工确认；外部服务不能直接写 `final_pattern_id` 或把任务置为 `COMPLETED`。
- **证据索引**：
  - 适配器测试与覆盖率：[`docs/test-report.md`](test-report.md) §3.1、§4.3、§5；
  - 最小闭环中复核/版本/重识别：[`docs/minimal-demo-report.md`](minimal-demo-report.md)；
  - 二维透视与重识别输入：[`docs/algorithm.md`](algorithm.md) §8、§14；
  - 部署边界与公网未实测：[`docs/deployment.md`](deployment.md) §0、§10、§11。
- 本段不改变 `review.v1` 契约字段与实测技术事实；未执行的行为仍标为未执行。