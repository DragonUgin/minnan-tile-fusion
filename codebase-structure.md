# Minnan Tile Recognition Codebase Document

> 📁 This document is a project overview. Modules with complex directory structures have been split into independent sub-documents — see section notes for details.

## 1. Tech Stack

- **Python >=3.11,<3.14** (from backend/pyproject.toml `requires-python`)
- **Package manager / Build backend**: pip + setuptools >=68 (from backend/pyproject.toml and README.md)
- **Core framework**: FastAPI >=0.115,<1 (from backend/pyproject.toml)
- **Database**: SQLite + SQLAlchemy >=2.0,<2.1 + Alembic >=1.13,<2 (from README.md and backend/pyproject.toml)
- **Testing**: pytest >=8,<10 (from backend/pyproject.toml)
- **Lint / Formatting**: Ruff >=0.6,<1 and mypy >=1.10,<3 (from backend/pyproject.toml)
- **Node.js unknown** (no `engines` or version-file declaration found)
- **Language**: JavaScript
- **Runtime / Framework**: Vue ^3.5.13 + Vite ^6.0.5 (from frontend/package.json)
- **Package manager**: npm unknown (from README.md and frontend/package-lock.json; exact npm version not declared)
- **Monorepo tool**: none
- **Testing**: not provided for frontend

## 2. Project Directory Structure

> 💡 Modules that have been split into sub-documents are marked with `📄 See: [path]` in the directory tree and are not expanded here.
> 💡 TS/JS projects: Must expand according to **actual** directory hierarchy (including git submodule / workspace-pulled business source directories) — do not fill in non-existent levels based on templates.

```
minnan-tile-recognition/
├── backend/                              # FastAPI 后端、依赖元数据与 Alembic 配置
│   └── app/                              # 闽南花砖识别、样本管理、任务与人工复核后端业务代码
│       ├── algorithms/                   # 可解释图像特征、距离度量、识别器、模型包与合成数据算法
│       ├── api/                          # 认证、样本、模型、任务、复核、导出与监控 HTTP 接口
│       ├── core/                         # 应用配置、安全、日志、指标与统一 HTTP 响应支撑
│       ├── db/                           # SQLAlchemy 数据库会话与连接管理
│       ├── models/                       # 业务持久化实体及数据库基础模型
│       ├── repositories/                 # 账号与模型等持久化数据访问逻辑
│       ├── schemas/                      # API 请求响应、配置、样本与复核契约模型
│       ├── services/                     # 识别、样本导入、模型构建、任务执行与人工复核业务编排
│       └── storage/                      # 本地资产存储与存储格式处理
├── frontend/                             # Vue 人工复核与业务管理前端
│   ├── src/                              # 前端页面、状态与交互业务代码
│   │   ├── api/                          # 后端 API 客户端与资源访问封装
│   │   ├── components/                   # 上传、候选结果、任务、导出与通用界面组件
│   │   ├── editor/                       # 基于 Fabric.js 的复核画布与操作链交互
│   │   ├── router/                       # 前端页面路由与访问导航
│   │   ├── stores/                       # 认证和界面状态管理
│   │   ├── styles/                       # 基础、组件与工作区 CSS 样式
│   │   ├── utils/                        # 导出历史、格式化与复核数据工具
│   │   └── views/                        # 样本、模型、任务、复核、配置与监控页面
│   └── dist/                             # 已构建前端静态产物，由 FastAPI 同源提供
├── configs/                              # 算法默认配置、合成演示配置与样本映射样例
├── migrations/                           # Alembic 数据库迁移环境
│   └── versions/                         # 数据库结构版本迁移定义
├── scripts/                              # 本地启动、演示初始化、训练与评估操作脚本
├── docs/                                 # 需求、架构、算法、API、数据库与部署契约文档
└── var/                                  # 本地 SQLite 数据、模型与运行产物目录
```

## 3. Dev Commands (Core)

> ⚠️ All commands are sourced from project documentation. Each command is annotated with its source.
> ⚠️ TS/JS projects: If build / test commands come from multiple sources, they must undergo Step 4-C cross-verification, with verification markers noted in comments.

### Build Commands
```bash
# 前端依赖安装与构建 (Source: README.md > 2. 构建前端)
npm ci && npm run build
```

### Test Commands
```bash
# Not provided in documentation, please refer to backend/pyproject.toml [tool.pytest.ini_options] to confirm
```

### Run / Start Commands
```bash
# 初始化演示数据并启动本地服务 (Source: README.md > 5. 启动本地服务)
bash scripts/run-local.sh

# 跳过演示初始化，仅迁移并启动 (Source: README.md > 5. 启动本地服务)
bash scripts/run-local.sh --skip-bootstrap

# 数据库迁移 (Source: README.md > 3. 执行数据库迁移)
python -m alembic --config backend/alembic.ini upgrade head
```

## 4. Dev Environment (Brief)

### Prerequisites

- Python >=3.11,<3.14
- pip（版本未声明）
- virtualenv / venv
- Node.js（版本未声明）
- npm（版本未声明）
- SQLite

### Configuration Notes (Optional)

- `.env.example`：非秘密开发默认值与空秘密占位。
- `backend/alembic.ini`：指向项目根目录 `migrations`，并将 `backend` 加入 Python 导入路径。
- `backend/pyproject.toml`：后端依赖、打包、Ruff、mypy 与 pytest 配置。
- `frontend/vite.config.js`：Vue 前端构建配置。