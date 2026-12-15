# 部署与运维方案

## 0. 交付形态对照（先读）

| 维度 | 当前实际交付形态（Windows localhost） | Linux/云包（仅方案，未实测） |
|---|---|---|
| 运行环境 | Windows 11 + PowerShell；项目内 `.venv`；FastAPI/Uvicorn 单 worker；SQLite WAL；本地文件存储 | Alibaba Cloud Linux 3 x86_64、2 vCPU、约 896 MiB RAM、1 GiB Swap；未登录、未安装、未部署 |
| 访问地址 | `http://127.0.0.1:8000/`（本机标准演示地址；是否正在运行以本机进程为准） | 仅规划 loopback；公网/LAN/HTTPS/反向代理未实测 |
| 交付数据 | 真实参考库 141 款、206 图；`var/assets` 约 213 MB、`var/db` 约 2.1 MB、`var/models` 约 3.9 MB | 目标机只接收受控交付包；未执行迁移、备份与恢复演练 |
| 交付包 | `release/minnan-tile-real-library-20261120-022409/`，目录约 223 MB，zip 约 207 MB，含 206 张参考图、数据库与模型 | 同一包可复制到 Linux 参考，但**未在 Linux 启动验证** |
| 账号与注册 | 交付库含持久管理/业务账号；登录页不展示账号清单、演示账号或测试账号；`/register` 开放普通用户注册；初始密码由一次性交付说明提供 | 未验证注册、账号迁移与安全策略 |
| 测试证据 | `docs/test-report.md` 记录 pytest 111 passed、覆盖率 62%、E2E 6/6；发布包曾在 8001 独立启动 | 无 Linux 测试记录 |

> 结论：**Windows localhost 是当前实际交付形态；Linux/云包只是部署方案与受控演示包，不替代生产部署。** 不得把本机 8000 的结果写成云端已部署，也不得把云包启动写成生产加固完成。

## 1. 状态声明与证据边界

- 本文区分“已记录的 Windows 本机实现与实测”和“未执行的 Linux/公网方案”；两者不相互替代。
- Windows 本机地址为 **http://127.0.0.1:8000**；是否正在运行以本机进程和实际探测为准。测试记录中的临时 E2E 使用 8011，发布包独立验证使用 8001。
- 本次文档更新未重新安装依赖、未重新迁移数据库、未重新创建账号、未重启 Uvicorn、未重跑测试；已有执行结果以 `docs/test-report.md` 与 `docs/minimal-demo-report.md` 为准。
- 目标服务器仅已知：Alibaba Cloud Linux 3 x86_64、2 vCPU、约 896 MiB RAM、1 GiB Swap；未登录、未实测、未核验具体系统包。
- 精确 Python/Node/系统依赖版本以本机锁文件和 `docs/test-report.md` 记录为参考；Linux 目标机的版本与安装包名仍为 `[TBD: 登录受控环境后核实]`。
- LAN、公网、HTTPS、反向代理、注册限流与生产备份均未实施、未测试，不得称为生产部署。
- 证据索引：测试结果见 [test-report.md](test-report.md)，最小闭环与发布包见 [minimal-demo-report.md](minimal-demo-report.md)，真实参考库边界见 [algorithm.md](algorithm.md) §13.1。

## 2. 部署拓扑

### 2.1 Windows 本机实际交付形态

- Python 环境运行 FastAPI/Uvicorn 单 worker、SQLAlchemy、OpenCV 和本地复核适配器。
- Vue 3 前端通过 Vite 构建；同源部署时由后端受控托管 `frontend/dist`，`/api` 路径优先于 SPA 回退。
- SQLite 与资产均位于 `var/`；数据库、模型、导出和日志不进入版本控制。当前交付数据含 141 款、206 张真实参考图。
- 交付库含四个持久管理/业务账号；登录页不展示账号清单、演示账号或测试账号；`/register` 开放普通用户注册；统一测试密码由一次性交付说明提供，不写入包内文档。
- 仅绑定 `127.0.0.1`，不使用 `0.0.0.0` 代替。发布包内 `.env` 可能设置 `APP_HOST=0.0.0.0`，手动启动时必须显式使用 `--host 127.0.0.1`，不得直接裸露到 LAN/公网。
- 浏览器目标为桌面 Edge/Chrome；`docs/test-report.md` 记录 Edge 157.0.4341.60（`channel: msedge`，headless）用于 E2E，不代表所有浏览器组合均已验证。
- 交付包目录 `release/minnan-tile-real-library-20261120-022409/` 约 223 MB，zip 约 207 MB；其中 `var/assets` 约 213 MB（含 206 张参考图与任务资产）、`var/db` 约 2.1 MB、`var/models` 约 3.9 MB。

### 2.2 Alibaba Cloud Linux 3 单机推理预案（未实测）

- 开发机构建前端并训练/验证模型；目标机仅接收已验证安全模型包和前端构建产物。
- 目标机运行一个 Uvicorn worker、SQLite WAL 和本地文件存储，不运行 KMeans/PCA/协方差训练。
- 不引入 PostgreSQL、Kafka、Kubernetes 或额外常驻服务；未来扩展另做容量评估。
- 约 896 MiB RAM 下需限制上传、NPZ 数组、图像工作内存和队列长度；Swap 不是可用内存的等价替代。
- 可参考交付包 `release/minnan-tile-real-library-20261120-022409/`（含 206 张参考图、数据库、模型，约 223 MB；zip 约 207 MB）。该包是受控演示包，不是生产部署包；Linux 上未启动、未迁移、未恢复验证。
- 发布包 `backend/requirements.lock` 可能包含开发机 editable 安装路径（含用户名或中文路径），在目标机安装前必须检查；无法解析时使用 `backend/requirements.txt` 重新解析，不能把锁定文件当作跨机可移植保证。

## 3. 依赖与目录准备

### 3.1 通用依赖

| 类别 | 计划内容 |
|---|---|
| Python | Windows 实测 Python 3.11.9（项目 `.venv`）；项目要求 3.11 至 3.13；Linux 目标版本 `[TBD]` |
| 后端 | FastAPI、Uvicorn、SQLAlchemy 2、Alembic、OpenCV、scikit-learn、NumPy 及密码哈希依赖 |
| 前端构建 | Node.js/npm 与 frontend 锁文件；测试记录使用 Node v26.5.0；目标机若接收 `dist` 则不需运行 Node |
| 测试 | pytest 9.2.0、coverage 7.17.3、playwright-core 1.65.1、系统 Edge（headless）；Linux 测试工具 `[TBD]` |
| 数据库 | SQLite，支持 WAL；可选 sqlite3 CLI 用于受控备份 |
| 系统库 | OpenCV 图像编解码和 GUI-less 运行所需库 `[TBD: 按目标系统实测列出]` |

禁止在部署时从不受信来源加载 pickle/joblib 模型。模型包必须含 `manifest.json` 和安全 NPZ，并通过 shape、dtype、finite、hash 与大小校验。

### 3.2 配置项与默认值

| 配置 | 计划值/要求 |
|---|---|
| `APP_DATABASE_URL` | 指向 `var/db` 下的 SQLite 数据库 |
| `APP_STORAGE_ROOT` | 指向受控 `var/` 存储根 |
| `APP_IMPORT_ALLOWLIST` | 逻辑 root key 到只读目录的映射；不包含测试公开夹具复制行为 |
| `APP_MAX_UPLOAD_BYTES` | 默认 10 MiB |
| `APP_MAX_IMAGE_PIXELS` | 默认 2000 万 |
| 外部复核适配器 | 当前实现没有独立 `APP_REVIEW_ADAPTER` 开关；由 `APP_HTTP_REVIEW_ENABLED` 选择本地或 HTTP 适配器，HTTP 默认关闭 |
| `APP_SESSION_TTL_SECONDS` | 默认 28800 秒；生产值 `[TBD: 安全策略]` |
| `APP_HTTP_REVIEW_ENABLED` | 默认 `false`；启用前须配置受控 base URL、主机 allowlist 与回调 token |
| 初始管理员密码 | 不使用固定初始密码环境变量；使用 `python -m app.cli create-admin --interactive` 隐藏输入，秘密不写入文件/命令历史 |

最终环境变量名和加载优先级以实施配置 schema 为准。秘密不放入 `configs/`、README、迁移或审计。

## 4. Windows 本机实际交付步骤（PowerShell 口径）

以下命令按当前仓库文件编写，Windows 使用 PowerShell；**本次文档更新未执行这些命令**。已记录的执行结果见 `docs/test-report.md`，不代表本次重新运行。

### 4.1 初始化后端

```powershell
py -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install --requirement backend\requirements.txt
$env:PYTHONPATH = "backend"
python -m alembic --config backend\alembic.ini upgrade head
```

账号初始化：

- 已交付包内已有 `root`、`manager1`、`check1`、`user1` 四个持久账号，无需重新 bootstrap；统一测试密码由一次性交付说明提供。
- 从源码重建时，使用 `python scripts\bootstrap_demo.py --skip-model`，并通过 `--admin-username`、`--reviewer-username`、`--user-username` 或对应环境变量指定用户名；密码使用环境变量、隐藏输入或 `--generate-passwords`，不得写入源码。
- `--skip-model` 只准备迁移与账号；需要合成模型演示时使用默认 bootstrap，已有真实模型的交付包不要重新训练合成模型覆盖当前模型。
- 初始管理员也可使用 `python -m app.cli create-admin --interactive`，但仅适用于尚无管理员且需要隐藏输入的场景；四个账号的完整初始化说明见 `README.md` §3。

### 4.2 构建前端

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
```

`package.json` 当前没有 `npm run test` 脚本；前端验证使用 `pwsh -File scripts\test-e2e.ps1`。构建产物应生成 `frontend\dist\index.html`。开发 Vite 服务的端口和地址不作为本机演示地址，本文不虚构另一个 localhost 地址。

### 4.3 启动与停止

```powershell
$env:PYTHONPATH = "backend"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

- 当前本机标准访问地址：`http://127.0.0.1:8000`；是否正在运行以本机进程为准，本文不声称服务当前已启动。
- 从发布包启动时同样显式传入 `--host 127.0.0.1`；不要因为包内 `.env` 的 `APP_HOST=0.0.0.0` 而把服务暴露到 LAN/公网。
- 保持单 worker；不要使用 `--reload` 作为正式演示运行方式。
- 停止：在运行终端发送一次 Ctrl+C，等待正在处理的请求和有界任务收尾；强制终止可能留下需恢复的 running lease。
- 启动后检查 `/api/v1/monitoring/live` 和 `/api/v1/monitoring/ready`，检查结果只能按实际输出记录。

## 5. Alibaba Cloud Linux 3 单机推理预案（Linux 命令未实测）

本节仅为方案。**未登录目标机，未执行以下任何 Linux 命令，也未在 Linux 启动过交付包。** 以下命令不能作为“已验证”记录。

### 5.1 预检

1. 核实操作系统、x86_64、CPU、实际内存、Swap、剩余磁盘和 outbound 依赖获取条件。
2. 核实可用 Python、venv、SQLite、OpenCV 系统库；Alibaba Linux 3 的具体 `dnf` 包名 `[TBD: 登录受控环境后核实]`，不得预先编造安装成功命令。
3. 创建低权限专用用户和独立目录，禁止以 root 作为应用日常运行用户。
4. 核对开发机生成的 Python/前端锁文件、前端 `dist`、模型 manifest 和所有 artifact hash。
5. 确认没有训练任务、测试真实素材或调试公开目录被复制到目标机。
6. 检查交付包 `backend/requirements.lock` 是否含开发机 editable 路径；含有时改用 `backend/requirements.txt` 或重新生成锁文件。

### 5.2 初始化与启动（未实测）

```bash
# 以下为 Linux 方案示例，未在目标机执行
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --requirement backend/requirements.txt
export PYTHONPATH=backend
python -m alembic --config backend/alembic.ini upgrade head
python -m app.cli create-admin --interactive
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

- 上述 `python3` 是否满足锁定版本须先检查；未验证 Alibaba Cloud Linux 3 的实际 Python 版本。
- 前端 `dist` 从开发机构建产物受控交付；目标机不默认执行 npm build。
- 模型通过受控导入流程安装，验证通过后才发布；合成模型必须保留明显标识。
- 进程守护可选择系统服务管理器，但 unit 文件、用户、资源限制和重启策略 `[TBD: 实际部署演练]`。
- 不配置公网安全组或防火墙放行 8000；保持仅 loopback。若未来需要 SSH 端口转发访问，其命令和安全策略也需另行审批，当前不启用。
- 当前云包 `release/minnan-tile-real-library-20261120-022409/` 含 206 张参考图、数据库和模型，约 223 MB；其 Linux 启动、注册、迁移和备份均未实测。

### 5.3 云端替换登录页构建产物（2026-11-20）

云端若出现旧登录页（例如仍显示 `SYNTHETIC_ONLY`、演示账号或错误代码），说明运行的 `frontend/dist` 不是新构建。发布包已包含预构建 `frontend/dist`，**云端不要执行 `npm install` 或 `npm run build`**；云端 Node 18 与 `playwright-core` 的 Node >=20 要求不匹配，但仅影响构建工具，不影响已构建前端。

若只需快速修复登录页，可使用轻量补丁 `release/minnan-tile-auth-ui-20261120-022409.zip`（约 0.3 MB，仅含 `frontend/dist`），解压覆盖后重启服务并强制刷新浏览器。完整数据与模型仍使用 `minnan-tile-real-library-20261120-022409.zip`。

1. 上传 `minnan-tile-real-library-20261120-022409.zip`，并核对 SHA-256 与同名 `.sha256.txt` 一致。
2. 解压到新目录，确认 `<新包>/frontend/dist/index.html` 存在且引用新的 `LoginView-*.js`。
3. 停止现有 Uvicorn 进程，备份旧 `var/`。
4. 用新包目录启动服务，或仅将新包 `frontend/dist` 覆盖旧目录的同名目录；不要用旧包覆盖。
5. 启动后强制刷新浏览器（Ctrl+Shift+R）或清理站点缓存，避免继续加载旧静态资源。
6. 验收：登录页标题为“登录工作区”；页面不出现演示账号、测试账号、`SYNTHETIC_ONLY`、`REFERENCE LIBRARY DEMO`、`request_id` 或 `AUTH_INVALID_CREDENTIALS`；错误登录只显示“账号或密码不正确，请重新输入。”。

## 6. 初始化顺序与发布/回滚

1. 数据库迁移到受测版本。
2. 交互创建首个管理员，立即验证会话与密码策略。
3. 创建不可变配置版本并校验；阈值未标定不得冒充实测生产阈值。
4. 导入并完整验证模型包；无已发布模型时上传可保存但识别返回 `MODEL_NOT_PUBLISHED`，不能假装识别成功。
5. 发布模型，记录数据集、依赖、seed、配置和 hash。
6. 用自造/合成图进行冒烟测试，保留 request_id 和报告；不能用真实指标措辞。
7. 回滚时选择既有已验证模型，执行受审计的发布回滚，确认新 attempt 使用目标版本，历史 attempt 不变。

数据库迁移回滚与应用回滚顺序需逐版本设计；破坏性迁移必须先备份并验证恢复，不能默认 Alembic downgrade 总是安全。

## 7. SQLite 备份与恢复

### 7.1 备份原则

- 使用 SQLite 在线备份 API 或 sqlite3 CLI `.backup`，确保主库与 WAL 一致；不得只复制 `.db` 而忽略 `-wal`。
- 备份前记录数据库 schema 版本、应用/模型版本、时间和文件 hash；备份中不得包含会话原值或明文密码（数据库本身也不应保存这些）。
- **备份集合至少包括**：`var/db/app.db`（在线备份）、`var/assets/`（206 张参考图、任务原图与派生资产）、`var/models/`（模型包与 manifest）；必要时包含 `var/exports/` 元数据。只备份数据库不能找回图像字节或模型包。
- 备份位置、保留周期、加密、异地副本和恢复目标均为 `[TBD: 运维要求]`；localhost 演示不声称已有自动备份。

Windows PowerShell 示例（本次未执行；执行前停止新的写入，或确认在线备份 API 可用）：

```powershell
New-Item -ItemType Directory -Force .\backup | Out-Null
python -c "import sqlite3; src=sqlite3.connect(r'var\db\app.db'); dst=sqlite3.connect(r'backup\app.db'); src.backup(dst); dst.close(); src.close()"
Copy-Item -Recurse -Force .\var\assets .\backup\assets
Copy-Item -Recurse -Force .\var\models .\backup\models
Compress-Archive -Path .\backup\* -DestinationPath .\backup\minnan-local-backup.zip -Force
```

Linux 备份示例（**未在目标机实测**；要求 sqlite3 CLI 可用，路径按实际环境替换）：

```bash
sqlite3 /absolute/path/var/db/app.db ".backup '/absolute/path/backup/app-backup.db'"
sqlite3 /absolute/path/backup/app-backup.db "PRAGMA integrity_check;"
```

### 7.2 恢复预案

1. 停止应用写入并保留故障现场。
2. 将当前数据库、WAL/SHM 和备份元数据隔离保存。
3. 恢复备份到受控位置，执行 `integrity_check` 和外键检查。
4. 核对资产、模型包与数据库 hash；数据库恢复不能自动找回已丢失图像字节。
5. 以兼容的应用/schema 版本启动，先只读冒烟，再恢复任务处理。
6. 对 running/queued attempt 按 lease 和输入 hash 恢复或显式重试，不重复确认。

完整恢复时间、数据丢失窗口和实测结果当前均为 `[TBD: 演练后记录]`。

## 8. 日志、监控与资源控制

- 日志包含时间、级别、request_id、任务/attempt ID 和稳定错误码；不包含秘密、绝对素材路径或原图内容。
- 监控任务九态数量、attempt 失败、外部超时、DB busy、磁盘剩余、上传拒绝、内存与 P50/P95。
- 队列和图像工作内存有界；达到容量时明确拒绝或排队，不无限堆积。
- 定期清理过期导出、临时文件和可重建预览，先检查引用与保留期。
- 目标机出现频繁 Swap 或 OOM 时降低并发/工作尺寸/模型规模并重新验证，不能以增加 worker 作为解决方案。

## 9. 故障排查

| 现象 | 优先检查 | 设计处理 |
|---|---|---|
| 页面/API 不可访问 | 是否仅绑定 127.0.0.1、端口占用、进程是否存活 | 从本机访问标准地址 `http://127.0.0.1:8000`，记录实际错误，不先开放防火墙 |
| 上传立即失败 | 10 MiB 限制、磁盘、临时目录权限 | 返回 IMAGE_TOO_LARGE 或 STORAGE_INSUFFICIENT + request_id |
| 解码后失败 | 格式、损坏、2000 万像素、多页 TIFF | 返回真实解码/像素错误，不信任扩展名 |
| 任务一直 RECOGNIZING | worker lease、进程重启、磁盘、模型加载 | 超时标记可重试，保留 attempt，不无限重启循环 |
| 无候选 | 无有效描述子、灰度/低纹理、输入版本 | 展示质量警告并继续人工复核 |
| 无法识别 | 默认模型未发布、包 hash/shape 错误 | MODEL_NOT_PUBLISHED 或 MODEL_ARTIFACT_INVALID |
| 识别失败 | 协方差秩/非有限值、依赖数值行为 | 使用伪逆诊断；仍无效则稳定失败，不直接求逆 |
| 复核提交冲突 | lock_version、任务状态、分派变化 | 重新加载并人工合并，禁止强制覆盖 |
| 外部复核超时 | deadline、重试、回调鉴权、迟到结果 | 有界重试/转人工，旧结果不覆盖新 attempt |
| 预览失败 | 操作链、坐标、输出尺寸、资源限制 | PREVIEW_RENDER_FAILED，原版本不变 |
| 导入失败 | allowlist、路径、sha256、别名/多标签映射 | 生成 issues；映射缺失只允许清单盘点 |
| DB locked | 长事务、慢磁盘、单 writer 竞争 | 缩短事务、受控 busy timeout，不增加写 worker |
| 磁盘不足 | var/exports/tmp、WAL、日志 | 停止新写入，按保留策略清理并备份；记录 STORAGE_INSUFFICIENT |

## 10. LAN/公网与反向代理后续方案（未实测）

当前 `/register` 对匿名开放，且未配置生产级登录/注册限流；交付包 `.env` 还可能将 `APP_HOST` 设为 `0.0.0.0`。这两点在 localhost 演示中可以接受，但**绝不能直接复制为公网配置**。开放前至少重新设计并验证：

- 受信域名、HTTPS/TLS、HSTS 和安全 Cookie `Secure`；证书轮换。
- 注册与登录限流、验证码或邀请机制、滥用与垃圾账号处置；注册审计和账号审核策略。
- Cookie 认证下的 CSRF token/Origin 校验，CORS 最小化；SameSite 不能替代完整 CSRF 方案。
- 登录、上传、识别、导出和回调限流；有界请求体和超时。
- 反向代理仅信任明确的 proxy 头，设置真实 client IP、body size、读写超时和缓冲限制。
- 专用低权限用户、主机防火墙、依赖更新、漏洞扫描、秘密管理、审计外送。
- 自动备份、异地恢复演练、容量与高可用评估；必要时迁移 PostgreSQL 和独立任务队列。
- HTTP 外部复核启用 URL allowlist、SSRF 防护、回调签名和重放防护。

这些工作均未实施、未测试，因此当前只能称 localhost 基础演示方案，不能称已生产加固。

## 11. 本次范围与证据索引（2026-11-20）

- **已实际交付并记录的范围**：Windows localhost 单 worker、SQLite、本地资产与模型；真实参考库 141 款/206 图；`root`/`manager1`/`check1`/`user1` 四账号；匿名 `/register`；查询 A 的参考库检索演示；发布包在 8001 独立启动记录。
- **仅方案未实测的范围**：Linux/Alibaba Cloud Linux 3 启动、云端域名/HTTPS、反向代理、防火墙、生产备份与恢复演练、注册限流、公网安全加固。
- **明确非目标**：独立新拍摄验证集上的泛化准确率、重新训练大模型、三维重建、自动补全/分割、PostgreSQL/多实例/生产高可用。
- **证据入口**：
  - 测试执行、覆盖率 62%、E2E 6/6、发布包与注册验证：[`docs/test-report.md`](test-report.md) §3、§10；
  - 最小闭环与包内账号/参考图验证：[`docs/minimal-demo-report.md`](minimal-demo-report.md)；
  - 真实参考库与查询 A 边界：[`docs/algorithm.md`](algorithm.md) §13.1；
  - 参考图接口与候选响应：[`docs/api.md`](api.md) §3；
  - 需求边界与待补输入：[`docs/requirements.md`](requirements.md) §11。
- 本次文档更新未重新执行安装、迁移、启动、注册、备份或测试；不得把上述“已记录”改写为“本次已验证”，也不得把 Linux/云包写成已部署。