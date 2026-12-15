# 使用文档

最后更新：2026-11-22

> 面向使用者与演示人员，说明如何从零启动系统、导入编号版数据集、训练/发布模型、上传识别、理解候选与人工复核。本文只覆盖 localhost 演示，不代表公网生产部署。

## 1. 适用对象与前置条件

- 操作系统：Windows 11；命令以 PowerShell 为主，git-bash 入口单独标注。
- Python 3.11–3.13，Node.js 与 npm。
- 项目根目录：`C:\Users\欣宇\Desktop\ICT比赛\minnan-tile-recognition`。
- 只使用项目内 `.venv`，不要回退到全局 Python。
- 本机服务地址：`http://127.0.0.1:8000`。
- 数据集目录只读，不得修改或写回。

## 2. 安装依赖

在项目根目录打开 PowerShell：

```powershell
Set-Location "C:\Users\欣宇\Desktop\ICT比赛\minnan-tile-recognition"
py -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install --requirement backend\requirements.txt
```

如果 PowerShell 阻止激活脚本：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
. .\.venv\Scripts\Activate.ps1
```

构建前端：

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
```

构建完成后应存在 `frontend\dist\index.html`。

## 3. 初始化数据库

```powershell
$env:PYTHONPATH = "backend"
python -m alembic --config backend\alembic.ini upgrade head
```

可选：复制非秘密示例配置。不要把真实密码写入 `.env`。

```powershell
Copy-Item .env.example .env
```

默认配置只绑定 `127.0.0.1`；如果交付包中的 `.env` 写了 `0.0.0.0`，启动时应显式传入 `--host 127.0.0.1`，或先改回本机地址。

## 4. 账号初始化与登录

演示账号为：

| 账号 | 角色 | 用途 |
|---|---|---|
| `root` | admin | 系统管理、模型发布、用户管理 |
| `manager1` | admin | 第二管理员 |
| `check1` | reviewer | 复核队列与人工复核 |
| `user1` | user | 上传任务、查看本人结果 |

- 密码不在源码、README、`.env.example` 或本文档中硬编码；统一测试密码由一次性交付说明提供，或在 bootstrap 初始化时通过环境变量/隐藏输入/随机生成注入。
- 密码策略：12–128 个字符，且必须同时包含字母和数字；6 位纯数字会被拒绝。
- 登录页不展示账号清单，不预填账号。

从源码初始化三个角色账号：

```powershell
$env:DEMO_ADMIN_USERNAME = "root"
$env:DEMO_REVIEWER_USERNAME = "check1"
$env:DEMO_USER_USERNAME = "user1"
python scripts\bootstrap_demo.py --skip-model
```

第二个管理员 `manager1` 由已登录的 `root` 通过管理员接口 `POST /api/v1/users` 创建，角色设为 `admin`。

自助注册：浏览器打开 `http://127.0.0.1:8000/register`，只创建 `role=user` 的普通用户并自动登录。

## 5. 导入编号版数据集

标准干净数据源：

```text
C:\Users\欣宇\Desktop\华为ICT 张哲贤队\花砖库_编号版_20261119\花砖库_编号版_20261119
```

规模：**141 款、206 张图（197 PNG + 9 JPG）**，另有 `_索引.csv`（206 行）与 `_款清单.csv`（141 行）。

导入命令：

```powershell
$env:PYTHONPATH = "backend"
python scripts\import_reference_library.py --database-url sqlite:///./var/db/app.db
```

常用参数：

| 参数 | 作用 |
|---|---|
| `--library <目录>` | 指定参考库根目录；默认使用上述编号版路径 |
| `--database-url <URL>` | 指定目标数据库；默认读取 `APP_DATABASE_URL` 或设置中的数据库 |
| `--skip-model` | 只导入参考库，不训练模型 |
| `--force-retrain` | 忽略可复用模型，强制重新训练 |

说明：

- 脚本只读取源库，不写回；重复执行按幂等规则复用已有数据。
- 正常导入摘要应包含：`patterns=141`、`images=206`、`png_images=197`、`jpg_images=9`。
- 默认会在导入后训练并发布真实参考库模型；模型来源为 `real`。
- 映射清单写入 `var/reference-library/<库指纹>/mapping-manifest.json`，不写入源库。

档号格式为 `款-色-地-位-角`，例 `021-1-004-01-1`：

| 位段 | 取值 |
|---|---|
| 款 | 3 位，`001–999`，模型分类标签 |
| 色 | 1 位，`1–9` |
| 地 | 3 位，`001–019` 实地、`101–105` 来源声称、`900` 未知 |
| 位 | 2 位，`00–99`，`00` 不明 |
| 角 | 1 位，`0` 未判、`1` 心、`2` 边、`3` 角 |

同档号多图追加 `_2`、`_3`；文件名即档号，但标签语义以索引/款清单为准。

## 6. 训练、发布与确认模型

训练与发布有两种方式：

- **导入时自动训练并发布**：`scripts\import_reference_library.py` 默认在导入真实库后训练并发布真实模型；仅导入不训练时加 `--skip-model`。
- **强制重新训练**：使用 `--force-retrain` 忽略可复用模型，重新训练并发布新版本。
- **页面操作**：管理员可在「模型版本」页面查看 draft/validated 模型，执行验证、发布或回滚；当前发布版本最多一个。

登录后进入「模型版本」页面，确认当前模型满足：

- 状态为 `published`；
- `is_current` 为真；
- 数据来源为 `real`；
- 模型版本为 `real-library-353baf70a03a-20261119T171219-3c9468b0`（如已重新训练，以页面实际版本为准）。

注意：

- 不要把合成模型（`data_origin=synthetic`）当作真实模型演示。
- 已有真实当前模型时，bootstrap 默认复用；不要用合成模型覆盖。
- 如需强制重建真实模型，使用 `scripts\import_reference_library.py --force-retrain`，不要用合成 bootstrap。

## 7. 启动服务

git-bash 推荐入口：

```bash
bash scripts/run-local.sh
```

数据库与账号已初始化时，可跳过 bootstrap：

```bash
bash scripts/run-local.sh --skip-bootstrap
```

等价 PowerShell 启动：

```powershell
$env:PYTHONPATH = "backend"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

保持前台运行，按 `Ctrl+C` 停止。不要用 `--reload` 作为演示方式，也不要增加 worker 来绕过 SQLite 单 writer 限制。

### 7.1 使用既有 `demo.db` 直接启动（本机实测库）

若沿用已导入编号版数据的 `var/db/demo.db`，**不要**直接跑 `run-local.sh --skip-bootstrap`（它会从零执行迁移并撞已存在的表）。正确顺序是先补齐迁移，再直接用 uvicorn 指向该库：

```bash
# 1) 备份并升级迁移（幂等；只新增列/表）
cp var/db/demo.db var/db/demo.db.bak-$(date +%Y%m%dT%H%M%S)
APP_DATABASE_URL="sqlite:///./var/db/demo.db" PYTHONPATH=backend \
  .venv/Scripts/alembic.exe -c backend/alembic.ini upgrade head

# 2) 启动（不使用 run-local.sh，避免其内置的迁移前置）
APP_DATABASE_URL="sqlite:///./var/db/demo.db" \
  .venv/Scripts/python.exe -m uvicorn app.main:app \
  --app-dir backend --host 127.0.0.1 --port 8000 --workers 1
```

启动后用 `GET /api/v1/monitoring/ready` 确认 200。若该库为旧库且未升级迁移，上传任务会因缺少 `intake_drafts` 表返回 500。

访问地址：

| 页面 | 地址 |
|---|---|
| 前端 | `http://127.0.0.1:8000/` |
| 登录 | `http://127.0.0.1:8000/login` |
| 注册 | `http://127.0.0.1:8000/register` |
| API 文档 | `http://127.0.0.1:8000/api/v1/docs` |
| 存活检查 | `http://127.0.0.1:8000/api/v1/monitoring/live` |
| 就绪检查 | `http://127.0.0.1:8000/api/v1/monitoring/ready` |

## 8. 上传与识别

1. 使用 `user1` 登录。
2. 进入「总览」或「任务档案」，找到上传面板「上传单块花砖」。
3. 选择图像；支持 JPEG、PNG、TIFF、BMP、WebP，默认不超过 10 MiB / 2000 万像素。
4. 可填写文字说明（可选），例如“拍自某祠堂墙面，主色偏橙”。
5. 提交后任务进入 `UPLOADED → RECOGNIZING`，识别完成后进入 `REVIEW_QUEUED`。
6. 点击任务查看候选、距离、质量报告与模型信息。

说明：

- 系统不会裁切原图，只会按工作边长上限等比缩放。
- 相同图像内容可能命中去重，返回既有任务或复用提示，不静默生成重复任务。
- 识别只给建议，任何结果都要人工复核。

## 9. 看懂候选与「数据库无收录」

候选卡片字段：

| 字段 | 含义 |
|---|---|
| `Weighted Mahalanobis Distance` | 加权马氏距离 `d`，越小越接近 |
| `d²` | 距离平方 |
| `候选 margin` | 与下一名候选的距离差；不足两个候选时为空 |
| `相似度分数` | `exp(-λd²)`，**非概率**，只用于展示 |
| `gate_passed` | 阈值建议通过；**不等于最终确认** |
| `配色` / 色卡 | 该款该配色的中文色名与色点，来自本库样本图重算 |
| `参考样本` | 该款库内最相似样本的档号、地点与缩略图 |
| `evidence` | 质量、特征组、颜色辅助分等解释信息 |

### 9.1 三态判定与中文理由

候选面板顶部会显示一条判定横幅，`level` 取值为：

| 状态 | 含义 | 展示 |
|---|---|---|
| `match` | Top-1 通过阈值且纹样可展示 | 「命中纹样」+ 距离阈值说明 |
| `candidate` | 距离在候补边界内，或距离在阈值内但 margin 不足 / 未过门控 / 纹样不可展示 | 「候选项」+ 具体中文理由，仍需人工确认 |
| `novel` | 无候选，或距离超过候补边界 | 「新纹样」，页面显示「数据库无收录」 |

- 候补边界为 `1.5 × tau_distance`，来自**库内自检索标定**，不构成泛化结论。
- 只有 `novel` 时才显示「数据库无收录」；`candidate` 会显示候选卡片，但不会标记为已命中。
- 同款多配色时，横幅下方会追加配色提示：`single`（库内单配色）、`same`（倾向某一配色）、`uncertain`（配色需人工确认）。

### 9.2 属性检索

所有角色可从左侧导航进入「属性检索」：

1. 输入描述，例如「绿色万字几何对称」「大象」「回纹」，或点击示例词。
2. 选择返回数量（5/8/12/20），提交后按属性覆盖率排序。
3. 结果卡片展示名称、款号、`score`、配色色卡、命中理由、标签与参考缩略图。
4. 若题材尚未标注，结果会标注「近似候选」，只保证像，不保证是同款。
5. `score` 是属性匹配分，**不是概率**，也不能当作识别准确率。

## 10. 人工复核

1. 使用 `check1`（或管理员）登录，进入「复核队列」。
2. 打开分配给自己的任务，进入「复核工作台」。
3. 查看原图、Top-K 候选、距离、质量报告与模型版本。
4. 如画面倾斜，可使用四点透视校正；该操作是二维单应变换，不是三维重建，并会形成派生版本。
5. 选择候选类别，或通过改类选择其他图案。
6. 填写复核说明，点击「最终人工确认」。
7. 若无法判断，选择「无法确定」，**必须填写原因**；该结论不作为正式训练正样本。
8. 确认后任务进入 `COMPLETED`，并可按规则回流为已确认样本。

补充：

- 管理员可对指定版本发起显式重识别，生成新 attempt，不覆盖历史。
- 复核意见、操作者、时间、来源 attempt 与资产版本都会保留。
- 参考库内已收录的查询图可能出现 `d₁=0`、`gate_passed=true`；这只表示与参考图的检索一致性，不是泛化准确率。

## 11. 导出

进入「导出中心」：

1. 选择导出范围（受角色与任务归属限制）。
2. 选择格式：JSON、CSV 或 ZIP；ZIP 可包含授权图像、结构化结果与清单。
3. 创建导出任务；创建接口使用幂等键，避免重复导出。
4. 下载未过期结果；过期后返回 `EXPORT_EXPIRED`。

导出不会暴露服务器路径，ZIP 条目使用安全生成名。

## 12. 常见问题与安全提示

| 问题 | 处理 |
|---|---|
| 页面提示未登录/401 | 重新登录；确认会话 Cookie 未被浏览器拦截 |
| 上传被拒绝 | 检查格式、10 MiB 与 2000 万像素限制；多页 TIFF 会被拒绝 |
| 没有候选 | 正常现象之一；查看是否显示「数据库无收录」，交由人工复核 |
| 模型不可用 | 检查「模型版本」是否存在 `published` 且 `is_current` 的模型 |
| 服务启动失败 | 确认 `.venv`、依赖、Alembic 迁移与 `frontend/dist` 均已就绪 |
| 端口被占用 | 停止占用 8000 端口的进程，或仅在受控演示中改端口 |

安全提示：

- 当前仅适用于 localhost 隔离演示，不得直接暴露到局域网或公网。
- 不要使用 `0.0.0.0` 对外监听；公网化需要 HTTPS、CSRF、限流、反向代理、备份与密钥管理。
- 不要在任何文档、脚本或公开包中写入真实密码或会话密钥。
- 备份至少包含 `var/db/app.db`、`var/assets/`、`var/models/`；只备份数据库不能找回图像或模型包。
- 不承诺真实泛化准确率；参考库检索结果、合成评估结果都不能替代独立新拍摄测试。