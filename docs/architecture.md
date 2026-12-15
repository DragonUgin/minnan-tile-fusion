# 总体架构设计

## 1. 架构决策

采用**模块化单体**：Vue 3 前端通过统一 `/api/v1` 访问 FastAPI；后端在单进程部署边界内划分 API、业务服务、算法、仓储和存储模块；SQLite WAL 与本地文件存储作为本期基础设施。

选择理由：

- 与 localhost 基础演示、单 worker 推理和低资源目标机相符；
- 算法与业务通过稳定输入输出解耦，避免在 Web 层直接调用 OpenCV；
- 关系数据库承载任务状态机、权限和追溯，文件存储承载不可变图像与模型包；
- 保留 PostgreSQL 和 HTTP 复核适配器迁移边界，但本期不引入 Kafka、Kubernetes、分布式锁或多 worker 推理。

当前文档主体描述设计与边界；已实现范围与证据入口见第 13 节，实际结果以 `docs/test-report.md` 与 `docs/minimal-demo-report.md` 为准。

## 2. 上下文视图

```mermaid
flowchart LR
    U[普通用户\n本人任务] -->|HTTPS 预留；本期 HTTP/localhost| SPA[Vue 3 SPA]
    R[复核员\n被分配任务] --> SPA
    A[管理员\n全部管理] --> SPA
    SPA -->|/api/v1\nSession Cookie| API[FastAPI 模块化单体]
    API --> DB[(SQLite WAL)]
    API --> FS[(受控本地资产与模型存储)]
    API --> ALG[内部识别与复核实现]
    API -.可选、默认关闭.-> EXT[HTTP 复核适配器\nreview.v1]
    DEV[开发机离线训练/评估] -->|安全模型包与冻结清单| FS
    RAW[训练测试素材/参考库\n只读；参考库映射已提供，其他素材待映射] -.仅 allowlist 清单盘点/受控导入.-> API
```

约束：

- 开发机训练不是目标服务器在线训练。
- 外部复核不是人工最终确认方，只返回建议或处理结果。
- 原始素材目录不作为静态公开目录，不复制到测试公开夹具。
- 浏览器不能通过文件系统路径直接读取资产，必须走授权接口。

## 3. 建议目录与职责

```text
minnan-tile-recognition/
├── backend/
│   └── app/
│       ├── api/            # 路由、依赖注入、统一错误映射，不含算法实现
│       ├── algorithms/     # 预处理、特征、词典、距离、阈值、评估与模型包校验
│       ├── core/           # 配置、安全、日志、错误类型和通用值对象
│       ├── db/             # SQLAlchemy 会话、事务、SQLite 参数
│       ├── models/         # ORM 实体与数据库约束
│       ├── repositories/   # 持久化查询和条件更新，不含 HTTP 逻辑
│       ├── schemas/        # API、算法和 review.v1 的强类型输入输出
│       ├── services/       # 任务、复核、导入、模型、导出和授权用例
│       └── storage/        # 资产、预览、模型包、导出文件及路径安全
├── frontend/               # Vue 3 + Vite + JavaScript/CSS + Fabric.js
├── tests/                  # 自造/合成单元、集成、API 与 Playwright 测试
├── scripts/                # verify/test-e2e/evaluate 等已提供脚本
├── configs/                # 非秘密配置样例和 schema
├── migrations/             # Alembic 版本
├── docs/                   # 本设计文档集
└── var/                    # 运行数据库、资产、模型、导出和日志；版本控制忽略
```

`var/` 的具体忽略规则在实施时配置。`训练测试素材/` 位于上述目录之外或作为独立只读数据源；不得通过迁移、测试初始化或构建脚本自动复制。

## 4. 后端模块与接口边界

| 模块 | 核心职责 | 允许依赖 | 禁止职责 |
|---|---|---|---|
| API | 认证授权入口、schema 校验、幂等头、request_id、HTTP 错误映射 | services、schemas | 直接执行 SQL、直接运行 OpenCV |
| Services | 用例编排、权限归属、状态机、事务边界、审计 | repositories、algorithms 接口、storage、schemas | 拼接文件系统路径、返回 ORM 对象给前端 |
| Algorithms | 纯图像/数值处理、模型包验证、Top-K、评估 | 算法 DTO、受控字节流 | 访问任务表、决定任务归属或自动确认 |
| Repositories | 查询、分页、锁版本条件更新、唯一约束 | models、db | HTTP 响应、图像处理 |
| Storage | 随机名、流式写入、哈希、不可变资产、预览和 ZIP 安全 | core 配置 | 判断业务权限、暴露任意路径 |
| Core | 配置加载、密码/会话原语、日志脱敏、稳定错误 | 基础依赖 | 业务流程 |
| Review adapters | 将领域复核请求映射为 `review.v1`，本地或 HTTP 实现 | services 定义的端口、schemas | 绕过服务层直接改任务为完成 |

模块间传递强类型 DTO。API schema、领域对象和 ORM 实体分离，避免数据库字段变化直接破坏 `review.v1` 或公开 API。

## 5. 前端组件划分

- 会话与角色守卫：仅负责呈现，最终权限由后端执行。
- 任务工作区：上传、本人/授权任务列表、详情、重试、归档和导出。
- 管理分派面板：管理员选择复核员、调整优先级和查看状态。
- 复核工作区：原图/派生图、候选依据、图案改类、无法确定、确认。
- 画布编辑器：Fabric.js 承载矩形、多边形、四点和旋转交互；业务层维护统一有序操作链。
- 版本时间线：创建版本、撤销、重做、预览、选择重识别输入。
- 管理工作区：样本、图案/别名、导入问题、模型、配置、用户、审计、监控。
- 通用错误与请求关联：展示稳定 `error.code` 和 `request_id`，不显示堆栈或服务器路径。

画布像素坐标与业务标准化坐标相互转换，导出只保存 `review.v1` 约定的几何数据，不信任客户端提交的画布对象中任意额外字段。

## 6. 核心运行流程

### 6.1 创建任务与首次识别

```mermaid
sequenceDiagram
    participant C as 客户端
    participant A as API/任务服务
    participant S as 资产存储
    participant D as 数据库
    participant G as 算法服务
    C->>A: 上传图像 + Idempotency-Key
    A->>A: 流式限制、真实解码、像素检查
    A->>S: 计算 SHA-256，随机名保存不可变原图
    A->>D: 同事务校验幂等/内容去重并创建 UPLOADED
    A->>D: 条件迁移到 RECOGNIZING，创建 attempt#1
    A->>G: 固定模型、配置、原图版本执行
    G-->>A: Top-K/警告/无有效描述子或稳定错误
    A->>D: 保存 attempt 与 candidates，进入 REVIEW_QUEUED
    A-->>C: 返回任务和建议；不自动确认
```

上传响应与后台执行如何衔接采用有界单进程调度；进程崩溃后，服务启动时只能将可证明未完成的运行项恢复为可重试状态，并记录原因，不能盲目重复回调。具体队列长度和恢复扫描周期为 `[TBD: 实现与压力测试后确定]`。

### 6.2 分派与复核

1. 管理员以预期 `lock_version` 分派任务。
2. 只有被分配复核员或管理员可读取该复核工作包。
3. 复核员编辑时提交基线版本和操作链，服务端生成新资产版本，原图不变。
4. 撤销/重做移动当前版本指针或创建分支，不删除历史。
5. 显式重识别固定输入版本，新建带 `parent_attempt_id` 的 attempt。
6. 最终确认需同时匹配当前任务锁版本、attempt 和资产版本；候选不会自动成为最终类别。
7. 确认类别或无法确定后进入 `COMPLETED`，再按权限归档。

### 6.3 样本回流

确认动作与样本回流在同一业务事务中建立可追溯关系；文件写入失败时使用可补偿状态，不留下无源样本。只有主标签明确、确认状态有效且无多标签歧义的样本标记为可训练。模型构建器再次按实物/批次隔离规则筛选，不能把“可训练”当成“必进入训练集”。

## 7. 任务状态机

```mermaid
stateDiagram-v2
    [*] --> UPLOADED
    UPLOADED --> RECOGNIZING: 首次调度成功
    UPLOADED --> FAILED: 解码/初始化失败
    UPLOADED --> CANCELLED: 管理员或所有者取消
    RECOGNIZING --> REVIEW_QUEUED: attempt 成功，包括无候选建议
    RECOGNIZING --> FAILED: 可诊断失败
    RECOGNIZING --> CANCELLED: 取消生效
    REVIEW_QUEUED --> REVIEWING: 被分配复核员开始处理
    REVIEW_QUEUED --> RECOGNIZING_REVISION: 授权显式重识别
    REVIEW_QUEUED --> CANCELLED: 取消
    REVIEWING --> REVIEW_QUEUED: 释放/重分派后待处理
    REVIEWING --> RECOGNIZING_REVISION: 对指定版本重识别
    REVIEWING --> COMPLETED: 人工确认或无法确定
    REVIEWING --> CANCELLED: 取消
    RECOGNIZING_REVISION --> REVIEWING: 原复核员和修订上下文仍有效
    RECOGNIZING_REVISION --> REVIEW_QUEUED: 无有效修订处理人
    RECOGNIZING_REVISION --> FAILED: 修订识别失败
    RECOGNIZING_REVISION --> CANCELLED: 取消生效
    COMPLETED --> RECOGNIZING_REVISION: 授权重新打开并显式重识别
    COMPLETED --> ARCHIVED: 归档
    FAILED --> RECOGNIZING: 首次 attempt 显式重试
    FAILED --> RECOGNIZING_REVISION: 修订 attempt 显式重试
    FAILED --> CANCELLED: 取消
    CANCELLED --> ARCHIVED: 归档
    ARCHIVED --> [*]: 只读终态
```

状态约束：

- `REVIEWING` 必须存在有效受派人；重分派或释放后根据上下文回到 `REVIEW_QUEUED`。
- 从 `COMPLETED` 重新打开会使旧确认不再是当前结论，但旧确认和审计永久保留；权限为管理员，复核员能否请求重新打开为 `[TBD: 产品策略确认]`。
- 取消是带锁检查的控制操作；正在本地计算的算法不能假设立即中断，迟到结果需因任务版本或取消状态失效。
- 无有效描述子可以是算法 attempt 成功且无候选，任务仍进入人工复核；模型不可用、包损坏等才是识别失败。

## 8. 并发、事务与幂等

- `recognition_tasks.lock_version` 每次状态或当前指针变化递增。
- 更新采用 `WHERE id = ? AND lock_version = ? AND status IN (...)` 条件更新；影响行数为零时重新读取并返回冲突。
- 分派、确认、重识别、取消、归档和重试均要求预期锁版本。
- 同一任务同一时刻仅允许一个有效运行 attempt，以数据库条件更新和部分唯一约束保证；不能仅依赖 Python 内存锁。
- 短事务内不写大图、不调用外部 HTTP；先写临时文件，再提交元数据，失败清理临时文件并记录补偿。
- 幂等记录包含用户、操作、key 和请求规范化哈希；唯一冲突时比较哈希，同哈希重放原响应，不同哈希返回 409。
- 图像内容哈希只在同用户范围去重，避免侧信道泄露其他用户是否上传过相同内容。

## 9. 配置与模型解析顺序

每次 attempt 固化以下快照：

1. 输入资产版本及其 SHA-256；
2. 已发布模型版本或管理员明确指定的受控验证版本；
3. 已发布配置版本；
4. 模型清单中的依赖、seed、artifact hash、词典/PCA/协方差参数；
5. 配置中的距离阈值、候选间隔、Top-K、质量门控和图像限制；
6. 算法 schema 版本与实现版本。

识别中不读取“最新配置”覆盖快照。模型回滚只改变后续 attempt 的默认发布版本，不重写历史 attempt。

## 10. 存储与数据一致性

建议运行布局均为受控内部路径：

- `var/db/`：SQLite 数据库和 WAL；
- `var/assets/original/`：不可变原图；
- `var/assets/derived/`：编辑后的派生资产；
- `var/assets/previews/`：可重建预览；
- `var/models/`：按模型版本和内容哈希组织的只读模型包；
- `var/exports/`：带过期时间的导出文件；
- `var/tmp/`：流式上传、原子替换前的临时文件。

数据库只保存受控相对键和元数据，不向客户端暴露绝对路径。跨数据库与文件系统无法使用单事务，因此采用临时文件、原子重命名、状态标记和启动清理；具体孤儿文件回收周期为 `[TBD: 运维策略]`。

## 11. 安全与错误边界

- 认证、归属和分派校验在 service 层执行，仓储查询默认带作用域条件。
- 上传、模型导入和 ZIP 导出都使用流式/有界处理，防路径穿越和解压炸弹；模型 NPZ 也需限制数组尺寸与总字节数。
- 密码、会话原值、回调秘密不进入审计或日志。
- 所有异常经统一映射为稳定 `error.code` 和 `request_id`；内部堆栈仅进入受控服务端日志。
- 算法对无描述子、协方差数值问题和坏模型返回明确类型化结果，不向 Web 层抛裸 OpenCV 异常。

详细异常码见 [api.md](api.md)，外部复核边界见 [review-contract.md](review-contract.md)。

## 12. 扩展路径但非本期实施

- 数据库迁移 PostgreSQL：替换连接与迁移配置，重新验证锁、索引和备份。
- 多实例或更高吞吐：需独立任务队列、对象存储和分布式并发设计，不在低资源演示中提前引入。
- HTTP 外部复核：保持 `review.v1`，本地业务服务不感知适配器细节。
- LAN/public：仅提供部署方案，必须另增 HTTPS、CSRF、限流、备份与安全验证；当前未实测、未开放。

## 13. 本次范围与证据索引（2026-11-20）

- **本文覆盖的实现范围**：模块化单体、`/api/v1`、Vue SPA、SQLite WAL、本地文件存储、单 worker 有界任务调度、本地复核适配器；Windows localhost 标准地址 `http://127.0.0.1:8000`（是否运行以本机进程为准）。
- **已记录的交付事实**：真实参考库 141 款/206 图；`root`/`manager1`/`check1`/`user1` 四个持久账号；匿名 `/register`；真实模型 `data_origin=real`；查询图 A 的参考库检索 Top-1=108 且全部 `gate_passed=false`。这些是已记录实测，不是本次文档更新重跑。
- **仍需区分的边界**：`review.v1` 契约与适配器测试存在；`api/external_reviews.py` 已于 2026-11-22 注册到 `api/router.py`（提交/查询/取消/回调四条路由，默认走 `LocalReviewAdapter`）。`services/review.py`、`api/review.py` 仍是与 `api/reviews.py` 路径冲突的未注册旧实现（见测试报告低覆盖说明）。公网/LAN/HTTPS、生产多 worker、独立新拍摄泛化评估均未实测。
- **证据索引**：
  - 测试执行、覆盖率与模块未覆盖原因：[`docs/test-report.md`](test-report.md) §3、§4.3、§10；
  - 最小闭环、账号与发布包验证：[`docs/minimal-demo-report.md`](minimal-demo-report.md)；
  - 真实参考库与查询 A 边界：[`docs/algorithm.md`](algorithm.md) §13.1；
  - 交付形态与未实测方案：[`docs/deployment.md`](deployment.md) §0、§11。
- 本段只补充范围与证据入口，不改动上文已描述的技术事实；设计性描述不等于本次已执行。