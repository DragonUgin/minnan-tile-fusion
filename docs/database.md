# 数据模型与追溯设计

## 1. 通用约定

- ORM：SQLAlchemy 2；迁移：Alembic；本期数据库：SQLite WAL，保留 PostgreSQL 迁移。
- 主键：UUID 字符串（`TEXT(36)`）；对外也只暴露 UUID，不使用可枚举整数。
- 时间：UTC RFC 3339 字符串；PostgreSQL 迁移时映射为带时区时间。所有表中的 `created_at/updated_at` 由服务端生成。
- 布尔：SQLite `INTEGER` 加 0/1 检查；JSON：SQLAlchemy JSON 类型并在服务层做版本化 schema 校验。
- 哈希：小写 64 位 SHA-256；原图与模型字节不可变。
- 金额/浮点：识别距离使用双精度，同时保留配置版本；不以浮点列作为唯一约束。
- 所有外键启用，ORM 关系不能代替数据库约束。枚举使用 `CHECK` 或服务与迁移共同维护的受控值域。
- 下表未重复写公共审计字段时，仍至少含 `created_at`；需要修改的表含 `updated_at`。

## 2. 账号与会话

### 2.1 `users`

| 字段 | 类型/约束 | 说明 |
|---|---|---|
| `id` | PK | 用户 UUID |
| `username` | 非空 | 展示登录名，创建后原则上不改 |
| `username_norm` | 非空、唯一 | 规范化登录名，防大小写重复 |
| `display_name` | 非空 | 显示名 |
| `password_hash` | 非空 | PBKDF2 或 Argon2 完整哈希与参数，不存明文 |
| `role` | 非空、检查 | `admin/reviewer/user` |
| `status` | 非空、检查 | `active/disabled`；不使用硬删除停用 |
| `password_changed_at` | 可空 | 用于会话失效策略 |
| `last_login_at` | 可空 | 最近登录时间 |
| `created_at/updated_at` | 非空 | 追溯 |

索引：`role,status`；`status`。初始管理员密码不进入迁移或种子源码。

### 2.2 `sessions`

| 字段 | 类型/约束 | 说明 |
|---|---|---|
| `id` | PK | 会话记录 UUID |
| `user_id` | FK→users，非空 | 会话所属用户 |
| `token_hash` | 非空、唯一 | 随机会话原值的摘要，不存原值 |
| `created_at/last_seen_at/expires_at` | 非空 | 生命周期 |
| `revoked_at` | 可空 | 退出、停用或角色变化时撤销 |
| `revoke_reason` | 可空 | 受控原因 |
| `user_agent/ip_summary` | 可空 | 基础诊断，localhost 不声称完整风控 |

索引：`user_id,revoked_at,expires_at`；`expires_at`。删除策略：过期会话可按保留期清理，清理任务不删除用户历史审计。

## 3. 图案、资产与样本

### 3.1 `patterns`

- `id` PK；`code` 永久唯一且非空，对应 `pattern_code`；`name` 非空；`description` 可空。
- `status`：`active/inactive`；`created_at/updated_at`；`deleted_at` 可空。
- 软删除后编码仍保留唯一，避免历史模型中的编码被重新指向不同图案。
- 索引：`name`；`status,deleted_at`。

### 3.2 `pattern_aliases`

- `id` PK；`pattern_id` FK→patterns；`alias`、`alias_norm` 非空；`source` 可空；`created_at`；`deleted_at`。
- 活跃别名要求 `alias_norm` 全局唯一，以支持无歧义导入；使用活跃记录部分唯一索引。
- 同一历史别名若要映射不同图案，必须先停用旧映射并经过管理员治理，导入时不可猜测。
- 索引：`pattern_id,deleted_at`；`alias_norm,deleted_at`。

### 3.3 `assets`

| 字段 | 类型/约束 | 说明 |
|---|---|---|
| `id` | PK | 资产 UUID |
| `uploader_user_id` | FK→users，可空 | 系统生成派生资产可为空，另由版本记录操作者 |
| `storage_key` | 非空、唯一 | 受控随机相对键，不是用户路径 |
| `original_filename` | 可空 | 净化后的展示名 |
| `media_type/detected_format` | 非空 | 真实解码结果 |
| `byte_size` | 非空、检查>0 | 字节数 |
| `width/height` | 非空、检查>0 | 解码尺寸 |
| `channels/color_mode/has_alpha` | 非空 | RGB、灰度、透明信息 |
| `sha256` | 非空 | 内容哈希 |
| `kind` | 非空 | `original/derived/preview/export/model_report` 等受控值 |
| `status` | 非空 | `active/quarantined/deleted` |
| `metadata_json` | 非空 | 净化后的 EXIF 方向、页信息等，不含秘密 |
| `created_at/deleted_at` | 时间 | 生命周期 |

索引：`sha256,byte_size`（不是全局唯一，避免跨用户去重泄露）；`uploader_user_id,created_at`；`kind,status`。资产只软删除，引用未到期不能物理清理。

### 3.4 `samples`

- `id` PK；`asset_id` FK→assets；`import_batch_id` FK→sample_import_batches，可空；`source_task_id` FK→recognition_tasks，可空；`source_attempt_id` FK→recognition_attempts，可空；`source_asset_version_id` FK→asset_versions，可空。
- `physical_tile_id`、`capture_batch_id`、`variant`、`split`、`source` 按映射保存；未知可空，不能猜测。
- `relative_path` 为来源盘点用的规范化相对路径，不用于任意文件读取；`sha256` 冗余冻结图像哈希并校验等于资产哈希。
- `label_status`：`unmapped/pending/confirmed/ambiguous/rejected/unable_to_determine`。
- `training_eligible` 布尔与 `ineligible_reason`：仅 confirmed、唯一主标签、无未决多标签且隔离规则通过时为 true。
- `confirmed_by` FK→users、`confirmed_at`；`created_at/updated_at/deleted_at`。
- 唯一约束建议：同一来源任务有效回流最多一条，使用 `source_task_id,source_asset_version_id` 活跃部分唯一；导入样本按 `import_batch_id,relative_path` 唯一。
- 索引：`asset_id`；`physical_tile_id,capture_batch_id`；`split,training_eligible`；`label_status`；`sha256`。

### 3.5 `sample_patterns`

- 复合主键：`sample_id,pattern_id,label_role`；两个外键分别指向 samples、patterns。
- `label_role`：`primary/secondary/candidate`；`mapping_source`：人工、CSV、JSON、回流等；`confirmation_status`：`pending/confirmed/rejected`。
- `confirmed_by` FK→users、`confirmed_at`、`created_at`、`deleted_at`。
- 每个有效样本最多一个活跃 `primary` 关联，使用部分唯一索引；主标签和样本 `confirmed` 状态必须在同一事务确认。
- 索引：`pattern_id,label_role,confirmation_status`。

## 4. 样本导入

### 4.1 `sample_import_batches`

- `id` PK；`requested_by` FK→users；`source_root_key` 为服务端 allowlist 的逻辑键；`mapping_asset_id` FK→assets，可空。
- `phase/status`：`validated/committing/committed/failed/expired/cancelled`；校验与提交不得用同一隐式动作。
- `validation_request_hash`、`committed_request_hash`；两者提交时必须匹配。
- `total_count/valid_count/error_count/warning_count`；`validation_expires_at`；`started_at/completed_at`。
- `error_code/error_message`、`lock_version`、`created_at/updated_at`。
- 索引：`requested_by,created_at`；`status,validation_expires_at`；`validation_request_hash`。

### 4.2 `sample_import_issues`

- `id` PK；`batch_id` FK→sample_import_batches；`row_number/relative_path` 可空但至少提供一种定位。
- `severity`：`error/warning`；`code` 稳定导入问题码；`message` 为净化说明。
- `field` 可空；`context_json` 只保存必要字段，不包含目录外内容或秘密。
- `resolution_status/resolved_at` 用于治理记录；`created_at`。
- 索引：`batch_id,severity,code`；`batch_id,relative_path`。

导入问题追加保留；修复映射后创建新校验批次，不篡改旧问题来伪装成功。

## 5. 模型与数据集冻结

### 5.1 `model_versions`

- `id` PK；`version` 唯一；`parent_model_version_id` 自引用，可空。
- `status`：`draft/building/validated/published/failed/retired`；`algorithm_name/schema_version`。
- `config_version_id` FK→config_versions；`dataset_manifest_hash`、`artifact_manifest_hash` 非空（构建中可空，验证前必填）。
- `dataset_manifest_json`、`dependency_manifest_json`、`thresholds_json`、`seed_json`、`artifact_manifest_json` 为冻结快照。
- `model_storage_key` 受控相对键；`evaluation_report_asset_id` FK→assets，可空。
- `data_origin`：`synthetic/real/mixed`；`is_synthetic` 检查，合成报告必须显著标识。
- `created_by` FK→users；`published_by/published_at`；`failure_code`；时间戳。
- 当前默认发布版本最多一个，以 `is_current` 的活跃部分唯一索引保证；历史 published/retired 记录不可改写。
- 索引：`status,is_current`；`created_at`；`artifact_manifest_hash`。

### 5.2 `model_dataset_items`

- 复合主键：`model_version_id,sample_id`；外键分别指向 model_versions、samples。
- `split`：`train/validation/test`；`sample_sha256`、`asset_sha256` 冻结。
- `primary_pattern_id` FK→patterns；`physical_tile_id/capture_batch_id/variant` 为构建时快照。
- `dataset_manifest_hash` 与父模型一致；`source_confirmation_action_id` FK→review_actions，可空。
- 索引：`primary_pattern_id,split`；`physical_tile_id,split`；`capture_batch_id,split`；`dataset_manifest_hash`。

同一模型内禁止同一实物或拍摄批次跨 split；该约束通常需构建器预检和事务内复检，不能只靠普通唯一索引。已验证/发布模型的 dataset items 禁止 UPDATE/DELETE。

## 6. 识别任务与 attempt

### 6.1 `recognition_tasks`

| 字段 | 类型/约束 | 说明 |
|---|---|---|
| `id` | PK | 任务 UUID |
| `owner_user_id` | FK→users，非空 | 普通用户归属边界 |
| `assignee_user_id` | FK→users，可空 | 管理员分配的 reviewer |
| `original_asset_id` | FK→assets，非空 | 不可变原图 |
| `current_asset_version_id` | FK→asset_versions，可空 | 当前复核版本，初始化后非空 |
| `current_attempt_id` | FK→recognition_attempts，可空 | 当前/最近 attempt |
| `status` | 非空、检查 | 需求定义的九态 |
| `priority` | 非空 | 仅影响队列排序，不自动通过 |
| `final_pattern_id` | FK→patterns，可空 | 人工最终类别 |
| `final_outcome` | 可空 | `confirmed/unable_to_determine`，未确认为空 |
| `confirmed_by/confirmed_at` | FK/时间，可空 | 最终人工确认证据 |
| `idempotency_key/request_hash/content_sha256` | 非空 | 创建幂等与同用户内容去重 |
| `intake_description` | Text，可空 | 上传时可选文字说明；不参与识别门控 |
| `dedup_of_task_id` | 自引用，可空 | 若记录复用关系，不暴露跨用户信息 |
| `lock_version` | 非空、默认0 | 乐观锁 |
| `last_error_code/request_id` | 可空 | 稳定诊断 |
| `created_at/updated_at/completed_at/archived_at` | 时间 | 生命周期 |

约束与索引：

- 唯一：`owner_user_id,idempotency_key`；key 规范化后配合 `request_hash` 检查不同 payload 409。
- 同用户内容复用索引：`owner_user_id,content_sha256`；是否全局只保留一个有效任务由服务层事务与约束实现。
- 队列索引：`status,assignee_user_id,priority,created_at`；归属索引：`owner_user_id,created_at`。
- `final_outcome=confirmed` 要求 final_pattern/confirmed_by/confirmed_at 非空；`unable_to_determine` 要求 final_pattern 为空。
- 圆形当前指针外键允许初始化时为空，子记录创建后在同一事务回填；任何指针必须属于同一任务，由服务层和复合外键/触发器的迁移实现复核。

### 6.2 `recognition_attempts`

- `id` PK；`task_id` FK→recognition_tasks；`parent_attempt_id` 自引用，可空。
- `sequence_no` 非空，唯一 `(task_id,sequence_no)`；显式重识别递增，不覆盖旧记录。
- `trigger_type`：`initial/explicit_reidentify/retry`；`input_asset_version_id` FK→asset_versions。
- `model_version_id`、`config_version_id` 外键非空；`input_sha256` 非空。
- `status`：`queued/running/succeeded/failed/cancelled/superseded`；`running_owner/lease_expires_at` 可空用于崩溃恢复。
- `requested_by` FK→users；`started_at/finished_at/duration_ms`；`quality_json`、`diagnostics_json`。
- `error_code/request_id`；`created_at/updated_at`。
- 同一任务最多一个 `queued/running` attempt，使用部分唯一索引；索引另有 `task_id,created_at`、`model_version_id`、`status,lease_expires_at`。

### 6.3 `candidates`

- `id` PK；`attempt_id` FK→recognition_attempts；`pattern_id` FK→patterns。
- `rank` 检查 >=1；唯一 `(attempt_id,rank)`，另唯一 `(attempt_id,pattern_id)` 防重复类别。
- `distance/distance_squared/margin/similarity_score` 可空但必须有限；相似度字段在 schema 标明非概率。
- `gate_passed` 仅表示距离与间隔建议门控，不表示人工通过。
- `evidence_json` 包含特征组摘要、质量限制和阈值快照；`created_at`。
- 索引：`pattern_id`；`attempt_id,gate_passed,rank`。

## 7. 非破坏式版本与复核动作

### 7.1 `asset_versions`

- `id` PK；`task_id` FK→recognition_tasks；`parent_version_id` 自引用，可空。
- `version_no` 非空，唯一 `(task_id,version_no)`；`root_version_id` 指向版本树根，可空仅用于根初始化。
- `base_asset_id` FK→assets；`derived_asset_id` FK→assets，可空；`preview_asset_id` FK→assets，可空且可重建。
- `operation_chain_json` 为有序裁剪/旋转/遮罩/透视操作；`schema_version` 固定。
- `content_sha256`、`created_by` FK→users、`creation_reason`：`original/edit/undo/redo/reidentify_base` 等；`created_at`。
- 索引：`task_id,parent_version_id`；`derived_asset_id`；`content_sha256`。
- 版本只追加，不 UPDATE 操作链；当前指针只在任务表移动。撤销/重做不会删除分支。

### 7.2 `review_actions`

- `id` PK；`task_id` FK；`attempt_id`、`asset_version_id` 可空 FK。
- `actor_user_id` FK→users；`action_type` 包括分派、释放、裁剪、旋转、遮罩、透视建议/确认、预览、撤销、重做、重识别、改类、无法确定、确认、归档、重试等。
- `from_status/to_status`、`from_lock_version/to_lock_version`。
- `payload_json` 为净化参数和前后差异；`undo_of_action_id` 自引用可空。
- `request_id/idempotency_key`；`created_at`。
- 唯一：`actor_user_id,action_type,idempotency_key`（key 可空时使用部分唯一）；索引：`task_id,created_at`、`actor_user_id,created_at`、`request_id`。

动作记录不可更新或删除；真正的权限与审计还以 `audit_logs` 为准，两者用途不同：review_actions 是业务谱系，audit_logs 是安全与操作事件。

### 7.3 `intake_drafts`（2026-11-21 新增）

- `id` PK；`task_id` FK→recognition_tasks，唯一（每个任务最多一条草稿）；`attempt_id` FK→recognition_attempts，可空。
- `source_asset_id` FK→assets，可空；`intake_description`、`proposed_code`、`proposed_name`。
- `status`：`pending/approved/rejected/superseded`，默认 `pending`。
- 双签证据：`reviewer_approved_by/at`、`admin_approved_by/at`（FK→users + 时间，均可空）；两签齐备才允许物化。
- `resulting_pattern_id` FK→patterns，可空；`decision_note`、`decided_at`、`created_at/updated_at`。
- 索引：`status,created_at`。物化时在同一事务内创建 `Pattern`、回填 `resulting_pattern_id`、写 `audit_logs`。
- 语义：`DB_HIT` 时把该任务 `pending` 草稿置 `superseded`；`DB_MISS` 时若任务无草稿则新建一条，重复 attempt 不重复建。

## 8. 配置、外部复核、幂等与导出

### 8.1 `config_versions`

- `id` PK；`name/version` 组成唯一；`schema_version`、`config_json`、`sha256` 唯一。
- `status`：`draft/validated/published/retired`；`created_by/published_by/published_at`；时间戳。
- 包含算法、阈值、质量和文件限制；秘密不允许进入 config_json。
- 已发布配置不可原地修改，修改创建新版本；模型与 attempt 永久引用具体版本。

### 8.2 `external_review_jobs`

- `id` PK；`task_id/attempt_id/asset_version_id` 外键；`schema_version` 默认 `review.v1`。
- `adapter_type`：`local/http`；`external_job_id` 可空；`idempotency_key/request_hash` 非空。
- `status`：`pending/submitted/running/succeeded/failed/timed_out/cancelled/superseded`。
- `timeout_ms/retry_count/next_retry_at`；`request_deadline_at`；具体值从版本化配置读取。
- `callback_credential_hash` 只存摘要（如适用）；`last_error_code/last_request_id`。
- `response_json` 必须通过 schema 校验并脱敏；`lease_owner/lease_expires_at/lock_version`。
- 时间戳；唯一：`adapter_type,idempotency_key`；`adapter_type,external_job_id` 部分唯一。
- 索引：`status,next_retry_at`；`task_id,created_at`；`request_hash`。

### 8.3 `idempotency_records`

- `id` PK；`user_id` FK→users；`operation`、`idempotency_key`、`request_hash`。
- `resource_type/resource_id`；`response_status/response_json` 为可重放的脱敏结果。
- `created_at/expires_at`；唯一 `(user_id,operation,idempotency_key)`；索引 `expires_at`。
- 创建任务可用 tasks 自身约束作为权威，通用表用于确认、重识别、导入提交、模型动作和导出等；秘密、Cookie 和原始文件不得进入 response_json。

### 8.4 `export_jobs`

- `id` PK；`requester_user_id` FK→users；`format`：`json/csv/zip`。
- `scope_type/scope_json/request_hash/idempotency_key`；`status`：`pending/running/succeeded/failed/expired`。
- `result_asset_id` FK→assets，可空；`row_count/file_count/byte_size`；`error_code/request_id`。
- `created_at/completed_at/expires_at`；唯一 `(requester_user_id,idempotency_key)`。
- 索引：`requester_user_id,created_at`；`status,expires_at`。导出创建时固定授权快照，下载时仍校验请求者和文件有效期。

## 9. 审计

### 9.1 `audit_logs`

- `id` PK；`occurred_at`；`actor_user_id` 可空 FK（系统/匿名登录失败）；`actor_role_snapshot`。
- `action`、`resource_type/resource_id`、`request_id`、`result`：`success/denied/failure`；`error_code`。
- `details_json` 只存必要差异和资源标识，不存密码、会话、Cookie、Authorization、回调秘密或完整原始图像。
- `source_summary` 可空；应用角色只有 INSERT/SELECT，不提供 UPDATE/DELETE 用例。
- 索引：`occurred_at`；`actor_user_id,occurred_at`；`resource_type,resource_id,occurred_at`；`request_id`；`action,result`。

审计保留期、是否增加外部 WORM/签名归档为 `[TBD: 运维与合规要求]`；未实现前不得宣称防管理员物理篡改。

## 10. 删除、软删除与保留

| 数据 | 策略 |
|---|---|
| users | 禁用，不硬删除；历史外键保留 |
| sessions | 撤销，超过保留期可清理 |
| patterns/aliases | 软删除或停用，编码与历史引用不重用 |
| assets | 软删除；仅当无任何任务、样本、模型或导出引用且超过保留期后物理回收 |
| samples/sample_patterns | 软删除，已冻结进模型的项目仍保留快照 |
| import batches/issues | 保留历史；是否到期归档 `[TBD]` |
| model_versions/dataset_items | 已验证/发布不可删除；失败草稿按受控策略清理 |
| tasks/attempts/candidates | 归档而非硬删除；保证最终结论和来源可追溯 |
| asset_versions/review_actions | 只追加，不删除 |
| config_versions | 已发布不可删除 |
| audit_logs | 应用不提供删除；保留期 `[TBD]` |
| exports | 到期可物理删除文件，元数据标记 expired |
| external jobs/idempotency | 按追溯与重放保留期清理，不得短于可能的重试窗口 |

## 11. 事务、索引与迁移要求

- SQLite 开启 `foreign_keys=ON`、WAL 和受控 `busy_timeout`；具体毫秒值 `[TBD: 实测]`。
- 事务保持短小，图像计算和外部 HTTP 不在事务内；状态条件更新检查影响行数。
- 大列表全部分页，避免无边界 JSON 查询；上述复合索引按实际查询计划在实现后复核，不能虚构性能提升。
- Alembic 每次升级包含约束、索引和数据回填策略；SQLite 的表重建与 PostgreSQL 等价迁移分别测试。
- 部分唯一索引、圆形当前指针和跨 split 实物/批次隔离是迁移重点，必须在 PostgreSQL 预案中实现等价语义，不能假设自动无差异迁移。
- 备份使用 SQLite 在线备份或受控 `.backup`，不得只复制主库文件而忽略 WAL；恢复后执行外键与完整性检查。

## 12. 本次范围与证据索引（2026-11-20）

- **已记录的数据库事实**：发布库 `patterns=145`（141 个真实款 + 4 个内置合成图案）、`samples=206`、`assets=223`、`model_versions=3`；四个账号 `root`/`manager1`/`check1`/`user1` 为 active；匿名 `/register` 已开放；款 108 的参考图为 B（`108-1-103-00-1.png`），受登录保护的 reference-image 接口可读取。上述数量来自已记录实测，不应写成每次启动都固定的不变量。
- **本文覆盖范围**：账号与会话、图案/别名、资产与版本、样本与导入、模型与数据集冻结、任务/attempt/candidates、复核动作、配置、外部复核、幂等、导出与审计的表结构与约束设计。
- **未覆盖或未实测**：PostgreSQL 等价迁移、生产备份/恢复演练、保留期清理、并发写竞争与多实例扩展；外部复核表结构存在不等于生产联通已验证。
- **证据索引**：
  - 数据库数量、参考图 SHA-256、四账号与注册：[`docs/test-report.md`](test-report.md) §10.1–§10.3；
  - 参考图接口与候选字段：[`docs/api.md`](api.md) §3.2、§3.5；
  - 最小闭环中的资产/版本/attempt 行为：[`docs/minimal-demo-report.md`](minimal-demo-report.md)；
  - 备份与部署边界：[`docs/deployment.md`](deployment.md) §7、§11。
- 本段不改变上文数据模型设计，也不把设计约束写成已执行结果。