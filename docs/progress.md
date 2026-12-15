# 项目进度

最后更新：2026-11-22

## 1. 当前一句话状态

系统已完成「真实编号版参考库 + 传统可解释识别算法 + 人工复核闭环 + 前端演示」的 localhost 闭环；当前真实模型已发布，但仍缺少独立真实测试集，不能宣称泛化准确率。

## 2. 时间线

| 日期 | 已完成项 | 证据/产物 |
|---|---|---|
| 2026-11-18 | 初版后端、前端与云端交付包成形 | `release/minnan-tile-cloud-20261118-212446` |
| 2026-11-19 | 导入《花砖库_编号版_20261119》：141 款、206 图（197 PNG + 9 JPG）；训练并发布真实参考库模型 | 模型 `real-library-353baf70a03a-20261119T171219-3c9468b0`；`patterns=145`、`samples=206` |
| 2026-11-20 | 完成需求、调研、架构、算法、数据库、API、部署与测试文档基线；生成真实库交付包 | `docs/requirements.md` §11；`release/minnan-tile-real-library-20261120-022409` |
| 2026-11-21 | 颜色辅助分与文字/入库草稿改造；补充颜色与草稿测试；记录 124 个测试通过、覆盖率 63%、E2E 通过 | `docs/test-report.md`；`tests/test_algorithms_color.py`、`tests/test_intake_drafts.py` |
| 2026-11-22 | 识别链路去裁切：颜色描述子改为全图 HSV；未命中改为「数据库无收录」且不展示候选图；前端精简冗余文字；完成开源复用调研 | `backend/app/algorithms/color.py`、`frontend/src/components/CandidatePanel.vue`、`docs/research.md` §9 |
| 2026-11-22 | 本轮变更通过 152 个后端测试、ruff 与前端构建（覆盖率 68%） | `docs/test-report.md` §1 与 §3.0 |
| 2026-11-22 | 用 `demo.db` 启动 localhost 并完成端到端实测；补齐该库缺失的 `20261121_0002_intake_drafts` 迁移（迁移前已备份） | 见 §3.2；`var/db/demo.db.bak-before-0002-*` |
| 2026-11-22 | 按用户要求停旧服务，把 `var/db/standard.db` + `var-standard/` 作为唯一标准库重建：导入编号版 141 款 / 206 图，训练并发布真实模型 `real-library-353baf70a03a-20261122T062051-ce06dcb9`；前端「未命中不渲染参考卡」修复（`frontend/src/utils/review.js` 按 `gate_passed` 过滤） | `var/rebuild_standard.py`、`var-standard/`、`frontend/src/utils/review.js:159-171` |
| 2026-11-22 | 定位「换库后一张都识别不出来」根因：检索 Top-1 全对（206/206），但门控阈值 5.284/3.201 来自合成数据，库内 94 张同款被误拒；按库内自检索重标为 `tau_distance=13.5`、`tau_margin=2.0`、`library-self/v1` | `var/calibrate_real.py`、`var/retune_thresholds.py`、`var/calibration/real-intra.json`；见 §3.3 |
| 2026-11-22 | 修复「同款异地参考图张冠李戴」：候选参考图改为该款库内**最相似样本**，并返回该款全部样本清单；`031-1-104-00-1.png` 不再显示 `031-1-008-01-1.png` | `backend/app/services/recognition.py`、`backend/app/services/tasks.py`、`frontend/src/components/CandidatePanel.vue`；见 §3.4 |
| 2026-11-22 | 外部复核适配器 HTTP 入口已挂载并补契约/状态机测试 | `backend/app/api/router.py`；`tests/test_external_reviews_api.py`；`docs/api.md` §3.8 |
| 2026-11-22 | 修复「请求快照 `exclude_none` 丢失候选 `margin/similarity_score=null` 致取消 409」的根因；两字段改为缺省 null；实测提交/查询/取消 202/200/200 | `backend/app/schemas/review_v1.py:296-297`；`docs/review-contract.md` §4.3 |

## 3. 当前状态

| 项目 | 当前口径 |
|---|---|
| 数据集 | 141 款、206 图（197 PNG + 9 JPG）；`_索引.csv` 206 行、`_款清单.csv` 141 行 |
| 数据源 | 编号版库为唯一标准干净数据源，只读 |
| 数据库 | `var/db/standard.db`：`patterns=141`（全部真实款，无合成残留）、`samples=206`（全部 real）、`assets=206` |
| 当前模型 | `real-library-353baf70a03a-20261122T062051-ce06dcb9`，`published`、`is_current=1`、`data_origin=real` |
| 类别数 | 141 |
| 特征 | 2816 维 = 空间金字塔 BoVW 2688 + HSV 颜色组 128 |
| 算法链路 | SIFT/RootSIFT → K-means++（K=128）→ 金字塔 BoVW（21 格）→ PCA 64 → OAS（shrinkage≈0.1165）→ 加权马氏 → Top-5 + 门控 |
| 阈值 | `tau_distance=13.5`、`tau_margin=2.0`、`calibration_version=library-self/v1`（库内自检索标定，**非**独立验证集泛化标定） |
| 识别约束 | 不裁切原图，仅等比缩放；工作边长 640 |
| 未命中表现 | 无 `gate_passed=true` 时显示「数据库无收录 / 可能是全新花砖或者输入错误」，不展示候选图 |
| 测试 | 本轮 159 个后端测试通过（含新增 25 条外部复核 HTTP 契约/状态机测试、1 条快照 round-trip 回归、7 条候选样本参考图测试）；前端构建通过 |
| 覆盖率 | 2026-11-22 实测 68%（10136 语句 / 3267 未覆盖），未达 80% 目标；外部复核适配器层 82%–98% |
| 部署 | 仅 Windows localhost；公网/云端未执行 |

### 3.1 实测行为（只读验证口径）

| 场景 | 观察 | 解释 |
|---|---|---|
| 库内已收录原图查询 | 单图款 `d₁≈0`；多图款 `d₁≈7–13`；新阈值下 `gate_passed=true` | 查询特征与类原型重合或同类多图的类内差异；只说明库内检索一致性 |
| 库外真实照片 | `d₁≈14.2–22.0`，`gate_passed=false` | 被门控拒识，回到人工复核 |
| 库内同款不同图 | 距离随拍摄差异上升（p95≈11.7、max≈13.3） | 仍不是独立泛化指标 |

### 3.2 2026-11-22 localhost 端到端实测（`demo.db`）

| 用例 | 输入 | 结果 | 结论 |
|---|---|---|---|
| 库内原图 | 编号版 `款003/003-1-001-01-2.png`（1024×1024） | `match_decision=DB_HIT`、Top-1=`003`、`gate_passed=true`、`similarity≈1.0` | 库内检索闭环可用 |
| 库外无关图 | 600×600 彩色噪声 | `match_decision=DB_MISS`、`matched_pattern=null`、5 个候选 `gate_passed` 全为 `false` | 前端不渲染候选卡，显示「数据库无收录」 |
| 非方形原图 | 1600×1024（原图 + 右侧白边） | working 尺寸 `640×410`，比例保持不变（1.5625） | 确认只做等比缩放、未裁切 |
| 外部复核 job | 对 `DB_HIT` 任务提交 `external-review-jobs` | 提交 202（`adapter_type=local`、`schema_version=review.v1`、`status=succeeded`）；查询 200（含 5 个候选、`lock_version=2`）；admin 取消 200（`status=succeeded`、`last_error_code=null`） | 适配器 HTTP 入口可用，快照 round-trip 缺陷已修复 |

- 三次尝试的 `evidence.color_channel` 均为 `full_hs_min_v1`，证明全图颜色描述子已生效。
- 非方形带白边用例 Top-1 仍为 `003`，但 `gate_passed=false`（`DB_MISS`）：白边改变了空间金字塔与颜色直方图分布。这是**已知边界**，不是裁切问题；实拍时应尽量让花砖占满画面、避免大面积纯色背景。
- 该库迁移状态为 `20261121_0002`；补齐迁移前上传任务会因缺 `intake_drafts` 表返回 500。
- 以上为旧 `demo.db` 记录；2026-11-22 晚已切换为 `standard.db` 标准库，见 §3.3。

### 3.3 2026-11-22 标准库切换与阈值重标定（`standard.db`）

**根因**：换库后「一张都识别不出来」不是检索错误。全量离线复算 206 张库内图，Top-1 检索正确率 1.0（206/206），但原阈值 `tau_distance=5.2842` 来自合成数据 `validation-grid/v1`，库内 94 张同款距离落在 7–13.3，被误拒；实际 `gate_pass_count` 仅 112/206。用户上传的 `MVIMG_20261018_114120_c00.png`（sha256 `31d14f84…`）确实在库内（款 008），Top-1 也是 008，距离 8.82，仅因阈值过严判为 `DB_MISS`。

**重标定**：只用库内 206 图自检索 + 5 张库外图作负样本，扫描得 `tau_distance=13.5`、`tau_margin=2.0`。

| 指标 | 旧阈值 5.2842 / 3.2013 | 新阈值 13.5 / 2.0 |
|---|---|---|
| 库内 `gate_passed` | 112/206 | **206/206** |
| 库内 Top-1 正确率 | 1.0 | 1.0 |
| 库内距离 max | 13.29（94 张超阈值） | 13.29（0 张超阈值） |
| 库外 5 张拒识 | 5/5 | **5/5**（最近一张 d₁=14.23） |

**端到端复测（HTTP）**：

| 用例 | 输入 | 结果 |
|---|---|---|
| 库内多图款边界样本 | `022-1-004-02-1.png` | `DB_HIT`、Top-1=022、`d=10.6716`、`margin=2.5093`、`gate_passed=true` |
| 库外最近样本 | `金井镇塘东村中西区82号/38_1157_1_vlm.png` | `DB_MISS`、Top-1=171、`d=14.2339`、`gate_passed=false` |
| 库外其余 4 张 | 龙头路 ×2、150-01、167-03 | 全部 `DB_MISS`，`d₁=17.8–22.0` |

**限制（必须随结果一起说明）**：206 条全部 `split=train`，本次是「库内自检索一致性」标定，**不是**独立验证集泛化标定；库内 max 13.29 与库外 min 14.23 之间只差 0.94，边界脆弱，补充真实负样本后需重新标定。未使用距离比门控（库内 ratio 最大 0.81 与库外最小 0.61 重叠，会误拒 6–10 张库内图）。

**改动位置**：`var-standard/models/b186ce7c50b94a2188bddb5def230313/manifest.json` 的 `thresholds` 与 `config.thresholds`、`config_versions`（`standard-library`，新 sha256 `f3ad4b0b…`）、`model_versions.artifact_manifest_hash`（新 `62957fb5…`）。备份：`manifest.json.bak-thr-20261122T143610`、`standard.db.bak-thr-20261122T143610`。

### 3.4 2026-11-22 候选参考图改为「该款最相似样本」

**用户反馈**：两张 `031` 款截图（`031-1-008-01-1.png` 与 `031-1-104-00-1.png`）的「数据库参考比对」都指向同一张 `031-1-008-01-1.png`，用户认为「把不同的花砖识别到另一个花砖上了」。

**先厘清口径**：按 `编号说明书.md`，档号 = **款-色-地-位-角**，**款由纹样形状唯一决定，同款可以异地、异色**。标准库中 `031` 共 3 张样本：

| 样本 | 地点 | split |
|---|---|---|
| `031-1-008-01-1.png` | 008 | train |
| `031-1-008-01-1_2.png` | 008 | train |
| `031-1-104-00-1.png` | 104 | train |

因此两张图按库定义**确实是同款 031**，`match_decision=DB_HIT` 与候选 `031` 标签本身没有错。全库 141 款中 **24 款**含多个地号（如款 041 有 010/103/104/900），「同款异地」是常态，拆款会破坏款级唯一性。

**真正的缺陷是参考图取法**：原 `backend/app/services/patterns.py:156-191` 的 `reference_samples_by_pattern()` 按 `relative_path` 升序取第一张，所以传 104 也显示 008 的图。且模型只存 141 个类原型，原先不保存样本级特征，无法回答「该款里最像的是哪张」。

**改动**（用户选择「保留同款，但参考图显示最像的那张」）：

| 层 | 位置 | 内容 |
|---|---|---|
| 算法 | `backend/app/algorithms/recognizer.py:553`、`:579` | 新增 `encode_projected()` / `projected_distance_squared()`，在同一投影空间做加权马氏 d² |
| 服务 | `backend/app/services/patterns.py:200`、`:239`、`:249` | `all_samples_by_pattern()`（含非 `reference_image` 样本）、`sample_site_name()`、`sample_site_code()` |
| 识别 | `backend/app/services/recognition.py:96`、`:416`、`:440`、`:570` | 投影向量 LRU 缓存（256）+ 锁；`_projected_for_asset()`；`_attach_nearest_samples()` 写入 `nearest_sample` / `pattern_samples` |
| 出参 | `backend/app/services/tasks.py:1374`、`:1379`、`:1404`、`:1432` | 新增 `reference_site_name`、`nearest_sample`、`pattern_samples`；`reference_*` 五个字段改指向最相似样本 |
| 快照 | `backend/app/services/external_reviews.py:104`、`:623` | `nearest_sample` / `pattern_samples` **有意剔除**，保持 review.v1 白名单与 `request_hash` 稳定 |
| 前端 | `frontend/src/utils/review.js:139/147/172/180/184`、`CandidatePanel.vue:51/63/118-131`、`ReviewWorkspaceView.vue:276/279` | 参考样本行、该款库内样本 chips、地点与样本级距离 |

**端到端复测（HTTP，标准库）**：

| 上传 | 结果 |
|---|---|
| `031-1-104-00-1.png` | `DB_HIT`、`d=9.2664`、`reference_archive_no=031-1-104-00-1`、`reference_site_name=陈慈黉故居（来源声称）`、`nearest.matched_by=sha256`、`pattern_samples=3` |
| `031-1-008-01-1_2.png` | `DB_HIT`、`d=8.3526`、`reference_archive_no=031-1-008-01-1`、`reference_site_name=厦门·新华书店（地址待核）`、`nearest.matched_by=sha256` |

**限制**：最相似样本仅在 Top-1 计算（控制新增耗时），其余候选只给同款样本清单；`matched_by=sha256` 表示查询图与库内样本字节一致（d²=0），此时「最相似」是精确命中而非模型排序；若计算失败静默回退到原有按款参考图。153 → 159 测试中新增 `tests/test_candidate_samples.py` 7 条。

### 3.5 2026-11-26 属性检索、三态判定与配色三态（P0，未改模型与阈值）

**来源**：微信交付包 `50-识别层B_AgentArts接入_20261121` 提供 150 款属性标注，与本库去重后的 150 个款号一一对应；本库按「款-色」粒度共 173 个 pattern。结构属性按款号前缀继承，配色（`swatch` / `colors`）改用本库样本图重算，以便区分同款异色。

**新增能力**：

| 层 | 位置 | 内容 |
|---|---|---|
| 算法 | `backend/app/algorithms/palette.py` | 方形裁切取色、中文色名、PIL MEDIANCUT 色卡（确定性） |
| 算法 | `backend/app/algorithms/text_search.py` | 颜色/题材/几何/布局词表、概念覆盖率打分、题材未标注时的代理回退 |
| 服务 | `backend/app/services/text_search.py` | 静态属性表加载（`lru_cache`）与 `attributes_of(code)` |
| 接口 | `backend/app/api/search.py` | `POST /api/v1/search/text`，需登录；字段校验失败返回 400 `VALIDATION_ERROR` |
| 数据 | `backend/app/data/pattern_attributes.json` | 173 条「款\|色」属性；`color_source=library-sample` |
| 数据 | `backend/app/data/attributes_extra.json` | 150 款题材标注（复制自 B 包） |
| 脚本 | `scripts/build_pattern_attributes.py` | 结构属性继承 + 按本库样本重算配色 |
| 前端 | `frontend/src/views/PatternSearchView.vue`、`api/resources.js`、`router/index.js`、`AppShell.vue` | 属性检索页（`/search`，全角色可见） |

**识别三态**（`backend/app/services/recognition.py`）：

- `_decide_match()` 仍返回二值 `decision`（`DB_HIT` / `DB_MISS`）以保持兼容，并新增 `assessment`：`level` 为 `match` / `candidate` / `novel`，附中文 `reason` 与 `boundary`。
- 候补边界 `NEAR_MISS_RATIO = 1.5`，基于 `var/library_v2/calibration.json` 的库内自检索标定（`tau_distance=13.308135`、`tau_margin=2.0`；库外探针最小 d1≈1.53×τ）。**这是库内标定，不构成泛化结论。**
- 判定写入 `attempt.diagnostics_json["match_decision"]`：`decision` / `level` / `reason` / `boundary` / `colorway`，经 `match_decision_detail` 对外返回。

**配色三态**（`_decide_colorway()`）：`single`（该款库内单配色）/ `same`（候选内同款两个配色相似度差 ≥ `COLORWAY_SAME_GAP=0.05`）/ `uncertain`（接近或候选内只出现一个配色，需人工确认）。

**前端展示**：`CandidatePanel.vue` 新增三态徽章与中文理由、配色色卡（`colors` + `swatch`）、参考图缩略图；`TaskDetailView.vue` / `ReviewWorkspaceView.vue` 透传判定并扩展 `matchDecisionLabel`；`utils/review.js` 的 `topReferenceFrom()` 在 `novel` 时不渲染参考卡，在 `candidate` 时允许取 Top-1。

**验证**：

- 后端 `pytest tests` **189 passed**（新增属性检索、配色三态、候选配色透出等用例）；本轮改动文件 `ruff check` 通过。
- 真实 `standard.db`：173 个 active pattern；`008-1`=`['橙','黑']`、`008-2`=`['黑','橙']`、`029-1`=`['橙','米']`、`029-2`=`['红','米']`，同款异色可区分。
- 真实库三态复测：`d=8.00` → `match`；`gate` 未通过但 `d=8.00` → `candidate`（「未通过质量/配色门控」）；`d=15.00` → `candidate`；`d=25.00` → `novel`。
- 检索示例：`回纹` → 6 款（Top-1 `003-1`）；`大象` → 1 款（`087-1`）；`绿色万字几何对称` → Top-1 `003-1`。
- 前端 `npm run build` 通过。

**限制**：属性检索是词表匹配 + 结构属性启发式排序，分数不是概率，不能表述为识别准确率；本阶段未改动模型、阈值与训练数据。

## 4. 已完成项

- 真实参考库映射、导入、参考图接口与真实模型发布。
- 两阶段样本导入、图案/别名、样本治理、待入库草稿。
- 任务上传、幂等去重、识别 attempt、候选证据与质量报告。
- 人工复核工作台：候选选择、改类、无法确定、透视校正、显式重识别、样本回流。
- 模型版本、配置版本、发布/回滚与 artifact 校验。
- 导出中心（JSON/CSV/ZIP）与审计、监控基础能力。
- 去裁切约束与「数据库无收录」空状态。
- 开源复用调研：faiss、BoVW 参考项目、相似度库与 autofaiss。
- 候选参考图改为「该款库内最相似样本」，并返回该款全部样本清单与地点；同款异地不再张冠李戴（见 §3.4）。
- 外部复核 HTTP 入口：`api/external_reviews.py` 的 4 条路由已挂载到 `/api/v1`（提交、查询、取消、回调），默认 `http_review_enabled=false` 走 `LocalReviewAdapter`；回调未配置 token 返回 503，Bearer 错误 401，非法 body 422；配套契约/状态机测试见 `tests/test_external_reviews_api.py`。

## 5. 未完成项与阻塞

| 项目 | 状态 | 影响 |
|---|---|---|
| 独立真实测试集 | 缺失 | 206 条全部 `split=train`，无法报告真实准确率/AUC，也无法在真实数据上标定阈值 |
| 真实阈值标定 | 部分完成 | 2026-11-22 已按库内 206 图自检索重标为 `library-self/v1`（13.5 / 2.0），库内 206/206、库外 5/5 分离；但仍是 `split=train` 自检索，未在独立验证集标定，边界余量仅 0.94 |
| 公网/云端部署 | 未执行 | 仅 localhost 演示；HTTPS、CSRF、限流、反向代理、生产备份均未验证 |
| 覆盖率 80% | 未达成 | 2026-11-22 实测 68%；缺口在未挂载旧实现 `services/review.py`(0%)、`model_build.py`(13%)、`tasks/recognition/reviews` 并发与恢复分支 |
| 数据集稀疏 | 已知限制 | 多数款仅 1 张图（离线统计 110 个单图款、31 个多图款），难以做同款留一验证 |
| 合成图案残留 | 已清理 | `standard.db` 重建后 `patterns=141` 全部为真实款、`samples=206` 全部 `data_origin=real`；若引用旧 `demo.db` 统计需另行区分 |
| 深度模型/三维 | 明确不做 | 当前路线保持传统可解释特征与二维透视校正 |

## 6. 下一步建议

1. **补齐独立验证集**：按实物与拍摄批次隔离 train/validation/test，重新标定 `tau_distance` 与 `tau_margin`，并只在测试集上报告准确率、拒识率与 Top-K。
2. **建立回归基线**：把「库内命中 / 库外拒识 / 未命中不渲染参考卡 / 不裁切」固化为回归测试，防止后续改动回退；当前 `library-self/v1` 边界仅 0.94，优先补真实负样本。
3. **提升覆盖率**：优先补齐模型在线构建、复核并发、失败恢复与导出异常分支，目标 80%。
4. **清理数据残留**：将 4 个合成图案与真实库隔离或清理，保证统计口径与演示口径一致。
5. **生产化预演**：在受控环境完成 HTTPS、CSRF、限流、备份恢复与密钥管理演练；未完成前不开放公网。
6. **按需评估 faiss**：仅当样本量显著增大且检索成为瓶颈时再引入，不为当前 206 样本增加重依赖。
7. **完善演示材料**：用真实库内/库外对比与人工复核闭环做路演，不承诺未验证的准确率。

## 7. 口径与风险提示

- 参考库检索一致性不等于泛化准确率；合成评估不等于真实效果。
- `library-self/v1` 阈值来自库内自检索，不是验证集标定；任何「识别率」表述都必须限定为「库内检索一致性」。2026-11-23 导入新库后已重标为 `library-self/v2`（13.308135 / 2.0），口径不变。
- 当前 `gate_passed=true` 仍只是阈值建议，最终结论必须人工确认。
- 本轮未重新训练模型、未执行部署；已重跑 126 个后端测试并通过（`pytest tests`），并完成 localhost 端到端实测（见 §3.2）。注意裸跑 `pytest` 会递归收集 `release/` 下的历史副本导致收集报错，应指定 `tests` 目录。
- 任何新增指标必须注明数据来源、模型版本、硬件与测量方法；没有证据就不写数值。- 属性检索的 `score`、三态判定的 `match` / `candidate` / `novel` 与配色三态均为决策辅助，不是概率或准确率；`near_miss_distance=1.5×tau_distance` 同样源自库内自检索标定，不得外推为泛化指标。
- 2026-11-26 P0 变更后已重跑 `pytest tests` 共 **189** 个用例并全部通过；前端 `npm run build` 通过。本轮未改动模型、阈值与训练数据。