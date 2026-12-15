# 闽南花砖识别与人工复核系统

本项目采用 FastAPI 后端与 Vue 前端。Windows 本机演示使用项目 `.venv`、SQLite、SQLAlchemy、Alembic 和本地文件存储，FastAPI 同源托管已构建的 `frontend/dist`。本文是 Windows 安装与操作说明，不是测试报告；本次文档更新未重新执行安装、迁移、启动或测试，实际结果以终端输出为准。

## 当前交付形态

| 项目 | 当前口径 |
|---|---|
| 运行环境 | Windows 11 + PowerShell；项目内 `.venv`；单机、单 worker |
| 本机地址 | `http://127.0.0.1:8000/`（标准本机演示地址；是否正在运行以本机进程为准） |
| 数据库与存储 | `var/db/app.db`、`var/assets`、`var/models`，均为本地文件 |
| 真实参考库 | 141 款、206 张图，来自只读《花砖库_编号版_20261119》编号说明书/款清单/索引 |
| 当前真实模型 | `real-library-353baf70a03a-20261119T171219-3c9468b0`，`data_origin=real` |
| 合成模型 | bootstrap 默认准备的 4 个几何已知类模型，`data_origin=synthetic` |
| 账号 | 交付库含四个持久管理/业务账号；登录页不展示账号清单、演示账号或测试账号；密码不写入源码、README 或公开包 |
| 云端交付包 | `release/minnan-tile-real-library-20261120-022409/` 及同名压缩包，约 207 MB，含 206 张参考图、数据库、模型与新版登录页；校验值见同名 `.sha256.txt` |
| 登录页前端补丁 | `release/minnan-tile-auth-ui-20261120-022409.zip`，约 0.3 MB，仅含 `frontend/dist`；用于云端只替换登录页静态资源 |

> 云端交付包只是本机/受控环境演示包，**不替代生产部署**。不得把包内 `.env` 的 `APP_HOST=0.0.0.0` 直接暴露到局域网或公网；生产化需要另行完成 HTTPS、反向代理、CSRF、限流、备份与安全加固。

## 文档索引

| 文档 | 内容 |
|---|---|
| [docs/requirements.md](docs/requirements.md) | 需求、角色权限、2026-11-20 关键约束与边界 |
| [docs/research.md](docs/research.md) | 技术选型、许可证、维护状态与调研证据 |
| [docs/architecture.md](docs/architecture.md) | 模块化单体、任务状态与并发设计 |
| [docs/algorithm.md](docs/algorithm.md) | 算法、模型包与评估契约 |
| [docs/database.md](docs/database.md) | 数据表、约束、索引与追溯设计 |
| [docs/api.md](docs/api.md) | `/api/v1` HTTP 契约 |
| [docs/review-contract.md](docs/review-contract.md) | `review.v1` 复核契约 |
| [docs/deployment.md](docs/deployment.md) | Windows 本机交付形态、备份与云端预案 |
| [docs/test-report.md](docs/test-report.md) | 已记录的测试执行结果与未覆盖项 |
| [docs/minimal-demo-report.md](docs/minimal-demo-report.md) | 最小逻辑闭环与发布包验证记录 |

## 1. 安装（PowerShell）

在项目根目录打开 PowerShell。要求 Python 3.11 至 3.13；以下命令只使用项目内 `.venv`，不回退到全局 Python。

```powershell
Set-Location "C:\Users\欣宇\Desktop\ICT比赛\minnan-tile-recognition"
py -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install --requirement backend\requirements.txt
```

如果 PowerShell 阻止激活脚本，可只在当前窗口临时放行：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
. .\.venv\Scripts\Activate.ps1
```

前端依赖与构建：

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
```

构建完成后应存在 `frontend\dist\index.html`。`scripts/run-local.sh` 是 bash 入口，PowerShell 不直接执行 `.sh`，请使用本文后面的 PowerShell 启动命令。

## 2. 数据库迁移

```powershell
$env:PYTHONPATH = "backend"
python -m alembic --config backend\alembic.ini upgrade head
```

可选：复制非秘密示例配置后再启动。不要在其中写入真实密码。

```powershell
Copy-Item .env.example .env
```

默认配置只绑定 `127.0.0.1`。发布包内的 `.env` 可能把 `APP_HOST` 写成 `0.0.0.0`，启动时应显式传入 `--host 127.0.0.1`，或先改回本机地址。

## 3. 四个账号如何初始化或获取

四个账号是交付库中的部署约定，不是源码硬编码常量。源码默认的 bootstrap 用户名为 `admin`、`reviewer`、`user`。

### 3.1 使用已交付包

已交付包内 `var/db` 已包含 `root`、`manager1`、`check1`、`user1` 四个持久有效管理/业务账号，均为 `active`、`must_change_password=0`。登录页不再展示账号清单、演示账号或测试账号；统一测试密码由**一次性交付说明**提供，不写入本 README、源码或公开包。

### 3.2 从源码重建

先初始化三个按角色划分的账号，用户名通过参数或环境变量指定；密码在运行 bootstrap 时安全输入或生成，不写入源码：

```powershell
$env:DEMO_ADMIN_USERNAME = "root"
$env:DEMO_REVIEWER_USERNAME = "check1"
$env:DEMO_USER_USERNAME = "user1"
python scripts\bootstrap_demo.py --skip-model
```

密码来源三选一，且不会回写到源码：

1. 在运行环境中设置 `DEMO_ADMIN_PASSWORD`、`DEMO_REVIEWER_PASSWORD`、`DEMO_USER_PASSWORD`；
2. 不设置变量时，脚本在可交互终端通过隐藏输入逐账号询问；
3. 使用 `--generate-passwords` 生成一次性随机密码，stdout 只显示一次。

第二个管理员 `manager1` 由已初始化的 `root` 登录后，通过管理员接口 `POST /api/v1/users` 创建，角色设为 `admin`；密码由一次性交付或初始化输入提供。不要通过修改源码写死账号密码。

`--skip-model` 只准备迁移与账号；如果从零开始需要识别，使用默认的 `python scripts\bootstrap_demo.py`（会准备 4 类合成模型），或使用已含真实模型的交付包。已有当前模型时 bootstrap 默认复用；不要用合成模型覆盖真实模型。

已有账号不会被 bootstrap 修改密码；`--generate-passwords` 也不能用来找回既有密码。

### 3.3 自助注册

浏览器访问 `http://127.0.0.1:8000/register`，或登录页的“立即注册”链接。注册只创建 `role=user`、`status=active` 的普通用户并自动登录，不会创建管理员或复核员。用户名做 trim 与大小写归一化；重名返回 409 `USERNAME_TAKEN`。

密码策略为 12 至 128 个字符，且必须同时包含字母和数字；6 位纯数字之类的短密码会被拒绝。注册接口当前未配置生产级限流；仅适合 localhost 演示，开放到公网前必须补齐限流、HTTPS、CSRF 与审计策略。

## 4. 启动本地服务

### 4.1 源码树启动

```powershell
$env:PYTHONPATH = "backend"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

保持前台运行，按 `Ctrl+C` 停止。不要用 `--reload` 作为演示运行方式，也不要增加 worker 来绕过 SQLite 单 writer 限制。

### 4.2 从云端交付包启动（Windows 本机）

```powershell
Set-Location "C:\Users\欣宇\Desktop\ICT比赛\minnan-tile-recognition\release\minnan-tile-real-library-20261120-022409"
py -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install --requirement backend\requirements.txt
$env:PYTHONPATH = "backend"
python -m alembic --config backend\alembic.ini upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

发布包的 `backend\requirements.lock` 可能记录开发机的 editable 安装路径（含本机用户名或中文路径），迁移到其他机器前应先检查；无法解析时改用 `backend\requirements.txt`。

## 5. 访问地址

- 同源前端：`http://127.0.0.1:8000/`
- 登录：`http://127.0.0.1:8000/login`
- 注册：`http://127.0.0.1:8000/register`
- API 文档：`http://127.0.0.1:8000/api/v1/docs`
- 存活检查：`http://127.0.0.1:8000/api/v1/monitoring/live`
- 就绪检查：`http://127.0.0.1:8000/api/v1/monitoring/ready`

这些是本机演示地址；不是公网部署地址，也不代表服务当前一定已启动。

## 6. 真实模型与合成模型的区别

| 模型 | 数据来源 | 标签规模 | 标识 | 用途与边界 |
|---|---|---|---|---|
| 真实参考库模型 | `花砖库_编号版_20261119` 的 141 款、206 图 | 141 类 | `data_origin=real`、`synthetic_warning=null` | 参考库检索演示；查询图 A 已收录，仅表示与参考图的检索一致性 |
| 合成模型 | bootstrap 生成的几何图 | 4 个几何已知类 | `data_origin=synthetic`，带合成警告 | 验证上传、识别、复核、版本与发布链路 |

两类模型都只给出 Top-K 建议，任何候选都必须人工复核。真实模型仍需独立新拍摄验证集，不能用参考库内 A 图的结果宣称泛化准确率；合成指标也不能替代真实指标。

## 7. 测试命令

PowerShell 入口：

```powershell
pwsh -File scripts\verify.ps1 -WithCoverage
pwsh -File scripts\test-e2e.ps1
```

验收要求的 bash 入口（Windows git-bash 实测退出码 0）：

```bash
bash scripts/verify.sh
bash scripts/test-e2e.sh
bash scripts/evaluate.sh
```

- `verify.ps1` / `verify.sh` 在 `backend` 下执行 ruff 静态检查、pytest 与覆盖率；ruff 失败即非零退出。
- `test-e2e.ps1` / `test-e2e.sh` 使用临时 SQLite、临时存储、合成模型与 `playwright-core`，在 `127.0.0.1:8011` 启动临时服务；覆盖基础 6/6、高级复核 8 组 9 条与导出内容校验。
- 最近一次已记录结果见 [docs/test-report.md](docs/test-report.md)（2026-11-21：ruff `All checks passed`、pytest 124 passed、覆盖率 63%、E2E 全部通过、合成评估退出 0）。
- 依赖锁：`backend/requirements.lock` 由 `scripts/lock_requirements.py` 生成（piptools + hash）。若锁文件与 `backend/requirements.txt` 不一致，先重新生成再安装。

合成评估命令（可选，输出必须保留 `SYNTHETIC_ONLY` 标识）：

```powershell
pwsh -Command "& .\.venv\Scripts\python.exe .\scripts\evaluate.py --model-dir .\tests\.cache\synthetic-model --output-root (Join-Path $env:TEMP 'minnan-eval')"
```

## 8. 运行产物与配置

运行数据默认写入 `var\`：

- `var\db\`：SQLite 数据库与 WAL；
- `var\assets\`：原图、派生资产与参考图；
- `var\models\`：模型包；
- `var\exports\`：导出文件；
- `var\tmp\`：临时文件。

`.env.example` 只包含非秘密开发默认值和空秘密占位。真实密码、会话秘密、回调 token 只能通过受控环境或一次性初始化注入，不进入版本库、README 或公开包。HTTP 外部复核默认关闭（`APP_HTTP_REVIEW_ENABLED=false`）。

## 9. 备份提示

本机重新安装或迁移前，至少同时备份：

- `var\db\app.db`（使用 SQLite 在线备份或 `.backup`，不能只复制主库而忽略 `-wal`）；
- `var\assets\`（206 张参考图与任务资产）；
- `var\models\`；
- 必要的 `var\exports\` 与配置元数据。

数据库、资产、模型三者缺一不可；只备份数据库不能找回图像或模型包。完整备份与恢复方案见 [docs/deployment.md](docs/deployment.md)。

## 10. 不在本包内的能力

- 公网或生产级安全加固（HTTPS、CSRF、限流、生产备份、密钥管理）；
- 独立新拍摄验证集上的泛化准确率评估；
- 重新训练大模型或三维重建；
- Linux/云端实际部署验证。

云端交付包、Windows localhost 运行结果和合成评估结果都不能替代上述工作。