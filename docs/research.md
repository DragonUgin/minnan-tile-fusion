# 技术调研与选型记录

最后更新：2026-11-22

## 1. 证据口径与本次检索范围

本文只记录已实际检索、已读取或已明确失败的证据，不补充未经核实的版本号、star 数、性能数据、发布日期或维护承诺。

- **检索执行日期：2026-11-17**。下表 GitHub API 的 `pushed_at` 是该次访问返回的仓库最后推送时间，不等于发布频率、代码质量或长期维护承诺。
- **检索范围**：
  1. GitHub REST API 仓库元数据：`https://api.github.com/repos/{owner}/{repo}`，用于许可证 `license.spdx_id` 与 `pushed_at`；
  2. 官方文档：OpenCV、scikit-learn、FastAPI、SQLite、Vue、Fabric.js、PostgreSQL；
  3. 中文入门资料：W3Schools Canvas、菜鸟教程 Canvas；
  4. CSDN 搜索：K-means++ 与马氏距离相关文章检索；
  5. 失败与证据不足项单独记录，不纳入结论。
- 官方文档的“访问成功”只表示该次检索中页面内容可读取并可用于选型；页面版本号、软件版本号和基准结果未记录时不写成结论。
- 许可证信息用于初步选型，不替代正式法律审查；实际引入时仍须保存许可证文本并核对依赖传递关系。
- 技术栈已经用户批准。本文说明采用理由和约束，不把计划中的性能优势写成实测结论。

### 1.1 核验证据摘要

| 证据类别 | 本次实际获得的内容 | 使用方式 |
|---|---|---|
| GitHub 仓库 API | 10 个仓库的 `license.spdx_id`，以及可读取的 `pushed_at`；Konva 许可证为 `Other/NOASSERTION` 且未记录 `pushed_at` | 许可证初筛、维护状态旁证、选型结论 |
| 官方文档 | OpenCV、scikit-learn、FastAPI、SQLite、Vue、Fabric.js、PostgreSQL 共 11 个页面可读取 | 约束算法、Web、数据库与画布能力边界 |
| 中文入门资料 | W3Schools 与菜鸟教程 Canvas 页面可读取 | 仅作 Canvas 概念交叉参考，不作算法或性能权威 |
| CSDN 检索 | 返回“需要 JavaScript”的提示，未获得可引用文章 | 记录为访问失败，不引用、不编造 |
| 未采集项 | star、issue、release、基准测试、页面版本号 | 不写成结论；需要时再按同一日期口径补采 |

### 1.2 实际检索清单

| 类别 | 实际访问入口 | 结果 | 用途 |
|---|---|---|---|
| GitHub API | 各仓库 `https://api.github.com/repos/{owner}/{repo}`，逐项见 §2 表 | 许可证与 `pushed_at` 可读取；Konva 许可证为 `NOASSERTION` | 选型与排除 |
| OpenCV 官方文档 | `https://docs.opencv.org/4.x/d7/d60/classcv_1_1SIFT.html`；`https://docs.opencv.org/4.x/db/d95/classcv_1_1ORB.html`；`https://docs.opencv.org/4.x/da/d54/group__imgproc__transform.html`；`https://docs.opencv.org/4.x/d5/d38/group__core__cluster.html` | 页面可读取 | SIFT/ORB、透视变换、KMeans 的边界 |
| scikit-learn 官方文档 | `https://scikit-learn.org/stable/modules/generated/sklearn.cluster.KMeans.html`；`https://scikit-learn.org/stable/modules/covariance.html#shrunk-covariance` | 页面可读取 | KMeans 初始化与收缩协方差 |
| FastAPI 官方文档 | `https://fastapi.tiangolo.com/features/` | 页面可读取 | schema/OpenAPI 能力，不替代应用鉴权 |
| SQLite 官方文档 | `https://www.sqlite.org/whentouse.html` | 页面可读取 | 单 writer 与低并发边界 |
| Vue 官方文档 | `https://vuejs.org/guide/introduction.html` | 页面可读取 | Vue 3 组件化 |
| Fabric.js 官方文档 | `https://fabricjs.com/docs/` | 页面可读取 | 画布对象交互 |
| PostgreSQL 官方文档 | `https://www.postgresql.org/about/licence/` | 页面可读取 | 未来迁移的许可证证据，不代表本期部署 |
| W3Schools Canvas | `https://www.w3schools.com/html/html5_canvas.asp` | 页面可读取 | Canvas 入门概念 |
| 菜鸟教程 Canvas | `https://www.runoob.com/html/html5-canvas.html` | 页面可读取 | Canvas 入门概念 |
| CSDN 搜索 | `https://so.csdn.net/so/search?q=K-means%2B%2B%20%E9%A9%AC%E6%B0%8F%E8%B7%9D%E7%A6%BB&t=blog` | 仅返回需要 JavaScript 的提示，无可引用文章 | 访问失败记录 |
| Konva 仓库 API | `https://api.github.com/repos/konvajs/konva` | `license.spdx_id` 为 `Other/NOASSERTION`；`pushed_at` 未记录 | 证据不足，不选 |

## 2. 仓库、许可证、维护状态与功能覆盖

GitHub API 访问日期统一为 **2026-11-17**；`pushed_at` 为 API 返回的仓库最后推送时间。

| 项目 | GitHub API 入口 | API 许可证证据 | `pushed_at` | 本项目功能覆盖 | 复用结论 |
|---|---|---|---|---|---|
| OpenCV | `https://api.github.com/repos/opencv/opencv` | Apache-2.0 | 2026-11-17 | 解码、缩放、SIFT/RootSIFT、透视变换、`cv.kmeans` | 选用 |
| scikit-learn | `https://api.github.com/repos/scikit-learn/scikit-learn` | BSD-3-Clause | 2026-11-17 | PCA、LedoitWolf/OAS、评估辅助 | 选用 |
| FastAPI | `https://api.github.com/repos/fastapi/fastapi` | MIT | 2026-11-16 | HTTP API、类型化 schema、OpenAPI | 选用 |
| SQLAlchemy | `https://api.github.com/repos/sqlalchemy/sqlalchemy` | MIT | 2026-11-16 | SQLAlchemy 2 ORM/核心、SQLite 访问 | 选用 |
| Alembic | `https://api.github.com/repos/sqlalchemy/alembic` | MIT | 2026-10-30 | 数据库迁移版本管理 | 选用 |
| Vue | `https://api.github.com/repos/vuejs/core` | MIT | 2026-11-17 | Vue 3 组件化界面 | 选用 |
| Fabric.js | `https://api.github.com/repos/fabricjs/fabric.js` | MIT | 2026-11-17 | 复核画布对象选择、拖拽与交互 | 选用 |
| Playwright | `https://api.github.com/repos/microsoft/playwright` | Apache-2.0 | 2026-11-17 | Edge/Chrome 端到端自动化 | 选用 |
| Flask | `https://api.github.com/repos/pallets/flask` | BSD-3-Clause | 2026-10-30 | 仅作后端对照 | 备选，不采用 |
| Konva | `https://api.github.com/repos/konvajs/konva` | `Other/NOASSERTION` | 未记录 | 画布候选 | 许可证证据不足，不选 |

### 2.1 复用结论

- **采用 OpenCV + scikit-learn**：前者承担解码、局部特征、透视变换和 KMeans；后者承担 PCA、收缩协方差与评估辅助。两者的具体版本、参数和数值行为仍须在实现环境中锁定并测试。
- **采用 FastAPI + SQLAlchemy 2 + Alembic**：获得类型化 schema、OpenAPI 与迁移纪律；认证、授权、事务和 SQLite 单 writer 约束由本应用负责。
- **采用 Vue 3 + Fabric.js**：Vue 负责工作区拆分，Fabric.js 负责画布对象交互；不把 Fabric.js 的序列化数据直接当作可信业务契约。
- **Flask 仅作对照**：已取得许可证与维护旁证，但本期不实施双框架。
- **Konva 不选**：仓库 API 返回的许可证为 `Other/NOASSERTION`，未进一步核实；不能据此宣称其许可证已满足引入要求，也不编造其维护状态。
- 所有精确依赖版本、Python/Node 兼容矩阵和锁定文件哈希均为 `[TBD: 实现前依据官方发布信息核实并锁定]`。

## 3. 官方文档证据

本次统一检索日期为 **2026-11-17**；下表页面内容在该次检索中可读取。页面版本号和对应软件版本未记录，因此不写具体文档版本号。

| 主题 | 已成功访问的资料 | 功能覆盖与对设计的约束 |
|---|---|---|
| OpenCV SIFT | `https://docs.opencv.org/4.x/d7/d60/classcv_1_1SIFT.html` | 支撑浮点 SIFT 描述子路线；实际参数和输入要求以实现版本复核 |
| OpenCV ORB | `https://docs.opencv.org/4.x/db/d95/classcv_1_1ORB.html` | ORB 为二值特征，不与基于欧氏距离的 KMeans/BoVW 直接混用 |
| OpenCV 透视与几何变换 | `https://docs.opencv.org/4.x/da/d54/group__imgproc__transform.html` | 四点正视校正采用二维单应与 warp，不表述为三维重建 |
| OpenCV 聚类 | `https://docs.opencv.org/4.x/d5/d38/group__core__cluster.html` | 使用 `cv.kmeans` 与 `KMEANS_PP_CENTERS`，固定并记录随机种子 |
| sklearn KMeans | `https://scikit-learn.org/stable/modules/generated/sklearn.cluster.KMeans.html` | 文档说明其 k-means++ 为 greedy 变体；不能与 OpenCV 初始化实现混称或假定结果一致 |
| sklearn 收缩协方差 | `https://scikit-learn.org/stable/modules/covariance.html#shrunk-covariance` | 支持 LedoitWolf/OAS 共享协方差路线；仍需处理数值秩与伪逆 |
| FastAPI | `https://fastapi.tiangolo.com/features/` | 支持类型化校验与文档能力；实际安全与权限仍由应用实现 |
| SQLite 适用场景 | `https://www.sqlite.org/whentouse.html` | 明确单 writer 限制；低并发本地演示适用，扩展时迁移 PostgreSQL |
| Vue | `https://vuejs.org/guide/introduction.html` | 支撑 Vue 3 组件化设计；构建产物与 API 解耦 |
| Fabric.js | `https://fabricjs.com/docs/` | 作为画布对象交互基础；业务操作链和坐标规范仍由本系统定义 |
| PostgreSQL 许可 | `https://www.postgresql.org/about/licence/` | 作为未来迁移选项的许可证证据，不代表本期部署 PostgreSQL |

## 4. 中文资料、访问失败与证据不足项

以下中文资料已成功读取，只作为 Canvas 入门概念交叉参考，不作为性能、算法正确性或安全性的权威依据：

- W3Schools Canvas：`https://www.w3schools.com/html/html5_canvas.asp`，检索日期 2026-11-17，页面可读取；
- 菜鸟教程 Canvas：`https://www.runoob.com/html/html5-canvas.html`，检索日期 2026-11-17，页面可读取。

访问失败或证据不足项：

| 项目 | 实际记录 | 处理结论 |
|---|---|---|
| CSDN 搜索 | `https://so.csdn.net/so/search?q=K-means%2B%2B%20%E9%A9%AC%E6%B0%8F%E8%B7%9D%E7%A6%BB&t=blog` 仅返回需要 JavaScript 的提示，未获得可引用文章 | 记录为调研失败，不引用、不编造其中文章或观点；加权距离设计以可复现数学定义和 sklearn/OpenCV 官方资料为依据 |
| Konva 许可证 | 仓库 API 的 `license.spdx_id` 为 `Other/NOASSERTION`，未进一步核实标准许可证文本；`pushed_at` 未记录 | 证据不足，不选；不能把 `NOASSERTION` 解释为“无许可证”或“已确认可用” |
| 官方文档版本号 | 页面内容可读取，但未记录页面版本号与对应软件版本 | 不写具体文档版本，不据此声称版本兼容矩阵 |
| 基准与社区数据 | 未采集 star、issue、release、性能基准 | 不作为选型结论，不用虚构数据补足 |

## 5. 后端与数据库比较

| 维度 | FastAPI + SQLAlchemy 2 + Alembic | Flask + SQLAlchemy 2 + Alembic |
|---|---|---|
| 开发成本 | 类型化 schema、依赖注入和 OpenAPI 集成适合大量版本化接口；团队仍需编写权限与事务逻辑 | 核心轻量、灵活，但请求/响应 schema 与依赖组织需额外选型和约定 |
| 性能 | 当前无本项目实测；Uvicorn 单 worker 适合隔离演示，不代表高并发能力 | 当前无本项目实测；图像算法通常比 Web 框架更可能影响耗时，但需后续测量 |
| 部署条件 | Python 图像生态可共用环境；目标机只运行推理 | 相近 |
| 社区与文档 | 已有上述仓库与官方文档证据 | 已有仓库维护证据，但本期不选 |
| 决策 | **采用，且已获用户批准** | 保留知识性备选，不实施双框架 |

数据库选择：

- **SQLite WAL（本期）**：减少低资源单机部署组件，配合单 worker 和短事务。WAL 不消除单 writer 限制，不能声称支持多实例写扩展。
- **PostgreSQL（迁移预案）**：保留标准类型、外键、索引和 Alembic 迁移纪律；真正迁移前须重新验证事务、并发、备份和驱动行为。
- 不引入独立消息队列或容器编排；本地任务执行采用进程内有界调度与数据库状态机，进程重启恢复策略须测试。

## 6. 前端与画布比较

- **Vue 3 + Vite + 原生 JavaScript/CSS**：符合已批准栈，组件适合拆分任务列表、复核画布、候选面板和版本时间线；不引入 Tailwind、SCSS 或 TypeScript。
- **Fabric.js**：仓库许可证和维护信息已有证据，且有官方文档；用于对象选择与拖拽，但不直接把其完整序列化数据当作可信业务契约。
- **Konva**：仓库 API 返回 `Other/NOASSERTION`，未进一步核实，因此不选；不据此推断其维护状态或法律可用性。
- **原生 Canvas**：已有入门资料证据，但自行实现多边形编辑、命中测试、拖拽历史和坐标变换成本较高；可在性能问题被实测后再评估，不预先替换。

前端框架与画布选择没有本项目性能实测结论。Fabric.js 的体积、交互流畅度、内存占用均须在合成大图测试后记录。

## 7. 算法生态比较与约束

| 项目 | 采用路线 | 不采用或仅作对照的路线 | 理由与边界 |
|---|---|---|---|
| 局部特征 | SIFT 或 RootSIFT，浮点描述子 | ORB 与欧氏 KMeans 混用 | ORB 二值特征的距离语义不同，禁止直接混入当前浮点 BoVW |
| 聚类 | OpenCV `cv.kmeans` + `KMEANS_PP_CENTERS` | 假定 sklearn 与 OpenCV 初始化相同 | sklearn 文档明确 greedy k-means++ 变体；实现、种子和结果不能混称 |
| 协方差 | 共享 LedoitWolf 或 OAS | 直接对奇异样本协方差求逆 | 使用收缩和 Moore–Penrose 伪逆，并记录秩/特征值截断信息 |
| 距离 | 加权 Mahalanobis Distance 为主 | 欧氏、余弦、无权重作为对照 | 距离是主要决策量，`exp` 转换分数不是概率 |
| Web 呈现 | Top-K + 阈值与间隔 + 人工复核 | 自动确认高分结果 | 所有结果必须复核 |

## 8. 目标环境与未验证事项

目标服务器只记录以下事实：Alibaba Cloud Linux 3、x86_64、2 vCPU、约 896 MiB RAM、1 GiB Swap。截至本文检索与 2026-11-20 文档更新，仍未登录、未安装、未部署、未测速，也未验证具体系统包名称或 OpenCV 构建能力。

下列事项均为 `[TBD: 后续核实]`：

- 可复现的 Python、Node、系统库和浏览器版本清单；
- 各依赖完整传递许可证清单；
- 低内存环境下的词典、特征维度和任务队列上限；
- Windows 与 Alibaba Cloud Linux 3 的实际启动、备份和恢复结果；
- LAN、公网、HTTPS、反向代理的可行性与安全测试；
- 任何真实花砖准确率、时延、吞吐或资源占用。

> 说明：本文不把“参考库检索一致性”写成“真实泛化准确率”。真实参考库的 141 款、206 图导入与查询图 A 的检索结果见 `docs/algorithm.md` §13.1、`docs/test-report.md` §10；A 已收录在参考库中，该结果不是独立新拍摄泛化指标。

## 9. 2026-11-22 增量调研

- **访问日期：2026-11-22**。
- **访问入口**：GitHub Search API 与对应仓库页面；以下为实际访问结果，不含未核实的推断。
- **调研目的**：评估视觉词袋、相似度检索与近邻索引方向是否存在可直接复用的开源实现，避免重复造轮子，同时控制当前 206 样本规模下的依赖成本。
- 许可证信息只用于初步选型，不替代正式法律审查；实际引入仍须保存许可证文本并核对传递依赖。

### 9.1 仓库调研结果

| 项目 | 链接 | 许可证 | 维护状态 | 复用结论 |
|---|---|---|---|---|
| facebookresearch/faiss | https://github.com/facebookresearch/faiss | MIT | 活跃（2026-11-20 有推送，41.8k stars） | 未来样本量增大时可用于 Top-K 近邻加速；当前 206 样本规模不引入，避免重依赖 |
| kushalvyas/Bag-of-Visual-Words-Python | https://github.com/kushalvyas/Bag-of-Visual-Words-Python | MIT | 已归档（archived），最后推送 2020-03 | 可作 K-means 视觉词典参考，但无空间金字塔、无加权马氏、无门控，不能直接替换本项目 |
| shackenberg/Minimal-Bag-of-Visual-Words-Image-Classifier | https://github.com/shackenberg/Minimal-Bag-of-Visual-Words-Image-Classifier | 无 license（null） | 最后推送 2016-08 | 不可复用（许可证未声明） |
| shibing624/similarities | https://github.com/shibing624/similarities | Apache-2.0 | 活跃 | 通用相似度工具，非图像 BoVW，不适用 |
| criteo/autofaiss | https://github.com/criteo/autofaiss | Apache-2.0 | 活跃 | 仅当引入 faiss 后用于索引参数自动化，当前不适用 |

### 9.2 复用决策

- **faiss 暂不引入**：当前参考库仅 206 样本、141 类，暴力计算加权马氏距离已足够；引入 faiss 会增加二进制依赖、部署复杂度与版本兼容成本，收益不足以抵消成本。未来样本量显著增大、Top-K 检索成为瓶颈时再评估。
- **BoVW 参考项目只作阅读参考**：`kushalvyas/Bag-of-Visual-Words-Python` 虽为 MIT，但项目已归档，且只覆盖 K-means 视觉词典的基础流程，缺少本项目的空间金字塔、TF-IDF、PCA、OAS 收缩协方差、加权马氏距离与阈值门控，不能直接替换。
- **无许可证项目不可复用**：`shackenberg/Minimal-Bag-of-Visual-Words-Image-Classifier` 的 license 为 `null`，在未取得明确授权前不得复制代码、模型或派生实现。
- **通用相似度库不适用**：`shibing624/similarities` 面向文本/通用向量相似度，不提供图像局部特征、视觉词典与空间金字塔能力。
- **autofaiss 当前不适用**：只有在正式引入 faiss 后，才可能用于索引类型与参数自动化；当前不引入 faiss，因此也不引入 autofaiss。

### 9.3 失败与无结果项

| 检索词/入口 | 实际结果 | 处理结论 |
|---|---|---|
| GitHub Search API：`mahalanobis distance image retrieval` | 返回 `total_count: 0`，无仓库结果 | 记录为访问成功但无结果，不虚构项目、许可证或复用结论；加权马氏距离继续以本项目实现与数学定义为准 |

> 边界：本节只说明“是否复用开源实现”的调研结论，不改变当前算法路线、模型版本或任何测试结果。当前系统仍以 OpenCV + scikit-learn 的传统可解释特征路线为主，不引入深度模型。