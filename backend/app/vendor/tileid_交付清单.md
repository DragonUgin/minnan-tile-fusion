# 交付清单

**包名** `50-识别层B_AgentArts接入_20261121`
**版本** `tileid 0.6.0` / **库快照 `20261123`**（605 图 / 152 款 / 176「款|色」组 / 175 基准图）
**体积** 约 58 MB（内置 numpy 46 MB、两套索引约 11 MB，其余不到 1 MB）
**运行** Windows 双击 bat；Linux `PYTHONPATH=./_vendor:. python -m tileid.server --port 8000`，无需 pip install

---

## 1　包内文件

| 路径 | 大小 | 是什么 | 必需 |
|---|---|---|---|
| `tileid/` | 0.28 MB | `core` / `normalize` / `attrs` / `curation` / **`dbadapter` 库适配** / `engine` / `server` / `webui` + **`webui_label` 标注页** / `cli` | ✅ |
| **`index/`** | 6.9 MB | **内部版索引**：175 模板 + 175 缩略图 + 150 款属性/款信息（`rights_mode=internal`） | ✅ 默认 |
| **`index_public/`** | 2.1 MB | **可公开版索引**：50 模板（只含自采素材）+ 缩略图 + 属性/款信息（`rights_mode=public`） | 对外部署 |
| `data/仅内部款清单.csv` | — | **91 款**含“仅内部/外部参照”素材，逐款列出 | 参考 |
| `data/可公开款清单.csv` | — | **50 款**有自采图，可进对外版 | 参考 |
| `data/款号变更映射.csv` | — | 旧库→新库的款号归并/改号表 | **必读** |
| `data/attributes_extra.json` | 16 KB | **已标全部 150 款**的题材/主纹/雅名（人工，可继续用 `/label` 改），格式见 README §8.1 | ✅ |
| `index/descriptions.json` | 104 KB | 每款一条**标准描述句**（受控词表，见 `docs/花砖描述规范_v1.md`） | ✅ 描述/检索 |
| `_audit/descriptions.csv` | 40 KB | 150 款描述表（款/雅名/题材/主纹/主色/对称/边框/线条/繁复/置信/标准句），便于复核 | 复核用 |
| `deploy/` | 0.01 MB | `README_AgentArts.md` + `Dockerfile` | 部署 |
| `docs/` | 0.3 MB | 技术说明 v0.4、**描述规范 v1**、**演示录像脚本**、v0.2 改进记录、v0.1 方案与架构图 | 讲解 |
| `examples/` | 0.03 MB | `sample_tile.png`（**自采**样例）+ `identify_demo.py` | 联调 |
| `tools/` | 0.08 MB | `build_all`（一条命令重建）/ `eval_registry`（跨照片评测）/ `regress` / 实验脚本 + `NOTE.md` | 内部 |
| `_vendor/` | 46 MB | 内置 numpy 2.5.5 | ✅ |
| `openapi.json` | 2.3 KB | 离线接口文档 | 接入 |
| `README.md` / `交付清单.md` / `启动识别服务.bat` / `selfcheck.bat` | — | 入口 / 清单 / 一键启动 / 一键自检 | 必读 |

---

## 2　**权利**（切新库后新增，务必看）

新库给每张图带了 `权利` 与 `来源` 字段，口径如下：

| 款级情况 | 款数 | 能否对外 |
|---|---|---|
| 有**自采**图（来源=自采，或权利=可公开） | **50** | ✅ 可放进 `index_public`（用自采图当模板） |
| 只有**外部参照**（权利=仅内部） | **102** | ❌ 不能对外 |
| 其中“含仅内部素材”的款（含混合款） | **91** | ❌ 不能整体对外（清单见 `data/仅内部款清单.csv`） |

- `index/`（默认）**含仅内部素材，只适合内部演示/联调**，启动时会打印提示；
- 对外（评委 Demo、公网）请切 `index_public/`，见 README §3；
- `/health` 的 `rights_mode` 会直接告诉你当前跑的是哪一种。

---

## 3　没发什么、为什么

| 没发 | 原因 | 影响 |
|---|---|---|
| `花砖库_20261123_2118/`（**441 MB** 原片） | 授权 + 体积 | 无：索引/缩略图/属性都在包里 |
| `花砖库_编号版_20261119/`（187 MB 旧库） | 已切新库 | 无；旧库仍留在源工程 |
| `_audit/`、`_spike/`、`__pycache__` | 内部证据/历史实验/缓存 | 无 |

---

## 4　验收步骤（5 分钟）

```powershell
cd 50-识别层B_AgentArts接入_20261121
.\selfcheck.bat          # 期望 4 项全过 + [OK]
.\启动识别服务.bat        # 打开 http://127.0.0.1:8000/
```

另一个窗口：

```powershell
curl http://127.0.0.1:8000/health          # version 0.4.0, index_version 20261123, rights_mode internal
python examples\identify_demo.py examples\sample_tile.png    # 期望 match / 003 号款
```

浏览器点一遍：
1. `/` 拖 `examples/sample_tile.png` → “认出来了 / 003 号款” + 候选卡片；
2. 点「看 JSON」→ 有 `display.thumb_url`、`display.public_ok`；
3. 文字找砖：“蓝白的”“有边框的”有结果；“大象”空 + 提示答不了；
4. `/admin` → 提交一条投稿 → 通过 → 回测试台再查同一张图应变 `match 901`。

**对外部署前**：`set TILEID_INDEX=%CD%\index_public`，再确认 `/health` 的 `rights_mode=public`。

---

## 5　已验证（2026-11-24）

| 项 | 结果 |
|---|---|
| 解压即跑 | ✅ 内置 numpy 2.5.5，`tileid 0.4.0` |
| `selfcheck.bat` | ✅ 4/4 |
| 新库全量索引 | ✅ 175 模板 / 150 款 / 150 属性 / 150 款信息 |
| 可公开索引 | ✅ 50 模板 / `rights_mode=public` |
| 跨照片精度（真·不同照片，n=57） | ✅ **top1 0.965**（旧库同口径 0.774） |
| 旧库向后兼容 | ✅ 旧库+旧索引仍可跑（`match 050`） |
| MCP `tools/list` | ✅ `identify_tile` / `search_tiles` |
| 文字检索（颜色/构图） | ✅ "蓝白的" 68 款、"有边框/带边" 64 款、"几何" 48 款 |
| 文字检索（题材词） | ✅ 全 150 款已标：玫瑰 18 款、回纹 6 款、卷草 23 款、团花 31 款、象 1 款、象形 5 款 |
| 图文融合检索 | ✅ `/v1/search` 同时给图与文字：q1 蓝H 只给图→115（错），加"回纹"→063/039/003（纠正）；q3 加"玫瑰"→106 |
| 标准描述 | ✅ `index/descriptions.json` 150/150 条；`_audit/descriptions.csv` 可逐条复核 |
| 题材标注页 | ✅ `/label` 列出 150 款、已标 24 款；搜"牡丹"只返回 053（`fallback=false`） |
| 题材检索（预标后） | ✅ 玫瑰→041/106/124/126/183 · 莲→033/152 · 象→087 · 回纹→003/039/063/075 |
| 包内绝对路径 | ✅ 0 处 |
| bat 换行 | ✅ CRLF |

---

## 6　交接要说清的四件事

1. **款号变了**：新库归并了 9 个旧款号（006→008、037→038、050→029、054/055/056→053、076/170→067、023→022），
   见 `data/款号变更映射.csv`；引用旧号的地方要同步。
2. **两套索引**：默认 `index/` 是内部版（含仅内部素材）；对外必须切 `index_public/`（50 款）。
3. **这是检索不是分类**：允许“库里没有”，新款走投稿闭环。
4. **文字检索的题材已全量标注**（150/150）：`data/attributes_extra.json`；M 级（约 40 款）建议在 `/label` 复核。
   检索支持三种输入：只文字 / 只图 / **图文融合**（图 0.7 + 字 0.3）。
