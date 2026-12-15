# 技术文档

最后更新：2026-11-22

> 面向开发、测试与评审核对。本文描述当前实现与已验证口径，不替代生产部署方案，也不承诺真实泛化准确率。

## 1. 系统定位与设计边界

- 识别对象：单块完整花砖图像，输出可解释的 Top-K 候选建议。
- 决策原则：自动识别只给建议，任何最终结论必须由人工复核确认。
- 技术路线：SIFT/RootSIFT + K-means++ 视觉词典 + 空间金字塔 BoVW + PCA + OAS 收缩协方差 + 加权马氏距离 + 阈值门控。
- 不采用深度模型作为核心识别路线；不使用三维重建、点云或深度估计。
- 本期为 localhost 隔离演示，不是公网生产系统。
- 识别链路不裁切原图，只允许等比缩放。

## 2. 总体架构

| 层次 | 技术选型 | 职责 |
|---|---|---|
| 前端 | Vue 3 + Vite + Fabric.js/Canvas + 原生 CSS | 上传、任务、候选展示、复核画布、透视校正、导出 |
| 后端 | FastAPI + Uvicorn 单 worker | 认证授权、任务状态机、识别编排、模型与配置管理 |
| 数据 | SQLite（WAL）+ SQLAlchemy 2 + Alembic | 账号、图案、样本、任务、候选、模型、审计 |
| 存储 | 本地文件系统 | `var/assets`、`var/models`、`var/exports`、`var/db` |
| 算法 | OpenCV + scikit-learn + NumPy | 特征提取、词典、投影、协方差、距离与门控 |

### 2.1 组件职责

- **前端**：按角色拆分工作区；候选面板只展示服务端返回的候选与证据；复核画布使用 Fabric.js/Canvas 完成选择、拖拽与四点透视校正；样式使用 CSS，不引入 Tailwind/SCSS。
- **后端**：FastAPI 提供 `/api/v1`；服务层负责任务状态机、幂等、模型解析与识别执行；数据库访问通过 SQLAlchemy；迁移由 Alembic 管理。
- **存储**：原图、派生资产、模型包与导出文件均落本地文件；数据库只保存引用与元数据。
- **算法**：模型包由 `manifest.json` + `arrays.npz` 组成，不加载不可信 pickle。

### 2.2 识别数据流

```text
上传图像
  → 创建任务（幂等去重）
  → 解码与预处理（等比缩放、EXIF 规范化、质量报告）
  → SIFT/RootSIFT 局部特征
  → K-means++ 视觉词典与词分配
  → 空间金字塔 TF-IDF BoVW + HSV 颜色组
  → PCA 64 维投影
  → 类原型 + 共享 OAS 协方差
  → 加权马氏距离 Top-5 + 阈值门控
  → 候选写入 attempt
  → 人工复核（确认 / 无法确定 / 改类 / 重识别）
  → COMPLETED 与回流样本
  → 导出
```

## 3. 算法八段链路

| 段 | 实现位置 | 关键参数 | 输出与说明 |
|---|---|---|---|
| 1. 解码 | `backend/app/algorithms/preprocessing.py::decode_source` | 10 MiB、2000 万像素；限制 JPEG/PNG/TIFF/BMP/WebP | 按真实内容解码，不信任扩展名；拒绝多页 TIFF；EXIF 方向规范化 |
| 2. 预处理缩放 | `backend/app/algorithms/preprocessing.py::prepare_working_image` | `max_working_side=640`；LANCZOS；白底合成 | 只等比缩放，不裁切；透明通道合成；输出质量报告 |
| 3. SIFT/RootSIFT | `backend/app/algorithms/local_features.py` | RootSIFT；`n_features=800`；`contrast_threshold=0.04`；`edge_threshold=10`；`max_descriptors=1000` | 浮点描述子与关键点坐标；ORB 不进入该路线 |
| 4. K-means++ 视觉词典 | `backend/app/algorithms/vocabulary.py` | `cv2.kmeans` + `KMEANS_PP_CENTERS`；`K=128`；`max_iter=100`；`epsilon=0.5`；`attempts=3`；`seed=42` | 128 个视觉词中心；训练描述子采样上限 60000，每图 300 |
| 5. 空间金字塔 BoVW | `backend/app/algorithms/encoding.py` | 层 `(1,2,4)`，共 21 格；层权重 `1.0/0.5/0.25`；TF-IDF `ln((N+1)/(df+1))+1`；HSV 颜色组 `8×4×4`=128 维 | 词袋 21×128=2688 维 + 颜色 128 维 = 2816 维；归一化次序为每个 cell L2 → 拼接 → 全图组 L2 |
| 6. PCA | `backend/app/algorithms/projection.py` | 64 维；`whiten=False`；`svd_solver="full"`；`seed=42` | 当前真实模型解释方差比合计约 0.7415；投影空间用于原型与协方差 |
| 7. OAS 加权马氏 | `backend/app/algorithms/covariance.py` + `distance.py` | 共享类内残差；`estimator="oas"`；`rcond=1e-8`；`d²=(GΔ)ᵀΣ⁺(GΔ)` | 当前真实模型 `shrinkage≈0.1165`，有效秩 64；`G` 当前未标定为 `I`；截断伪逆避免奇异矩阵求逆 |
| 8. 阈值门控 | `backend/app/algorithms/distance.py` | Top-5；`tau_distance≈5.2842`；`tau_margin≈3.2013`；`calibration_version=validation-grid/v1` | Top-1 同时满足 `d₁ ≤ tau_distance` 与 `margin ≥ tau_margin` 才 `gate_passed=true`；候选不足两个按不通过 |

### 3.1 为什么使用加权马氏距离

- 特征维度高于单类样本数，直接估计类内协方差会奇异；OAS 收缩把协方差拉向对角阵，保证可逆。
- 使用截断伪逆而非直接求逆，低特征值方向被显式截断，避免数值爆炸。
- 特征组对角权重 `G` 用于表达“词袋组”和“颜色组”的相对重要性；当前未标定，全部为 1。
- 距离是主决策量；`exp(-λd²)` 只用于展示排序，不是概率，不能解释为置信度。
- 门控只对 Top-1 生效，且要求 `margin` 存在；候选不足两个时 `margin=null`，按不通过处理。

### 3.2 两条“颜色通道”必须区分

| 通道 | 实现 | 维度 | 是否进入 2816 维特征 | 是否影响排序/门控 |
|---|---|---|---|---|
| 颜色特征组 | `encoding.py` 的 `HSVEncoder` | HSV `8×4×4` = 128 维 | 是；2816 = 词袋 2688 + 颜色 128 | 是，参与 PCA 与马氏距离 |
| 颜色辅助分 | `color.py` 的 `descriptors()` | 全图 HSV H×S `36×16` = 576 维/直方图，原始 + Shades-of-Gray 双通道取最小 | 否 | 否；只写入候选 `evidence_json.color_similarity` |

- 特征总维度 2816 由 `bovw` 组 2688 维与 `color` 组 128 维拼接而成，当前模型 manifest 中 `feature_groups` 已记录该边界。
- 颜色辅助分读取原图字节、覆盖整幅图，不裁切；它只帮助复核员理解“颜色是否接近”，不改变候选顺序与门控结论。

## 4. 不裁切约束的实现位置

| 位置 | 当前行为 | 约束 |
|---|---|---|
| `preprocessing.py::prepare_working_image` | 仅按 `max_working_side` 等比缩放（LANCZOS），随后白底合成 | 不得加入裁剪、抠图或局部放大 |
| `color.py::descriptors` | 对整幅 RGB 图计算原始与白平衡 HSV 直方图 | `CHANNEL_VERSION="full_hs_min_v1"` |
| `color.py::center_crop` | 仅作为兼容工具保留 | 识别路径禁止调用；测试仅验证其工具行为 |
| `recognizer.py::recognize` | 直接调用预处理与特征提取，不注入裁切 | 调用方显式传入的 `operations` 才可能改变几何，并记录 `operation_records` |
| `services/recognition.py::_attach_color_scores` | 读取原图字节计算颜色辅助分 | 不裁切、不改变候选排序 |
| `tests/test_algorithms_color.py` | 断言边缘区域变化会影响全图直方图 | 防止回归为“只算中心区域” |

- 自动识别不默认应用透视校正；透视校正属于复核工作台的显式二维几何操作，需形成派生版本并记录操作链。
- 任何“为提升颜色区分度而裁中心”的历史实验结论，不适用于当前识别链路。

## 5. 任务状态机与人工复核

主路径：

```text
UPLOADED → RECOGNIZING → REVIEW_QUEUED → REVIEWING → COMPLETED
```

其他状态：

| 状态 | 含义 |
|---|---|
| `RECOGNIZING_REVISION` | 对指定资产版本显式重识别，创建新 attempt |
| `FAILED` | 解码、模型不可用或可诊断失败 |
| `CANCELLED` | 管理员或所有者取消 |
| `ARCHIVED` | 只读终态 |

关键规则：

- 首次识别成功，即使没有任何候选，也进入 `REVIEW_QUEUED`；无有效描述子属于“成功但需人工复核”，不是系统失败。
- 所有写操作校验 `lock_version` 与合法状态迁移，避免并发覆盖。
- 显式重识别必须新增 attempt，不覆盖历史候选。
- `gate_passed=true` 只是阈值建议，不等于最终确认。
- 人工确认类别后可回流为带主标签的已确认样本；“无法确定”必须填写原因，不作为正式训练正样本。
- 复核画布支持裁剪、旋转、遮罩、四点透视校正、撤销/重做与非破坏式版本切换；这些操作形成参数与派生版本，不改原图。

## 6. 模型版本管理

- 模型状态：`draft/building/validated/published/failed/retired`。
- 同一时刻最多一个当前发布版本，由 `is_current` 唯一约束保证；历史 published/retired 记录不可改写。
- 模型包内容：
  - `manifest.json`：模型版本、算法版本、配置快照、阈值、类别标签、特征组边界、词典参数、PCA、协方差、依赖版本；
  - `arrays.npz`：词典中心、IDF、PCA 均值/分量、类原型、协方差基与逆特征值、特征组权重；
  - `dataset_manifest.json`：数据集清单与隔离检查摘要。
- 训练与发布必须记录 `data_origin=real/synthetic`、数据集 manifest hash、映射 manifest hash 与 artifact hash。
- 模型包加载时校验 hash、shape、dtype、finite 与语义，并执行原型自距离与 Top-1 自检。
- 回滚只切换当前指针，不改写旧包。

当前真实模型：

| 项目 | 值 |
|---|---|
| 模型版本 | `real-library-353baf70a03a-20261119T171219-3c9468b0` |
| 数据来源 | `real` |
| 状态 | `published`，`is_current=1` |
| 类别数 | 141 |
| 特征维度 | 2816（词袋 2688 + 颜色 128） |
| PCA | 64 维，解释方差比约 0.7415 |
| 协方差 | OAS，`shrinkage≈0.1165`，有效秩 64 |
| 阈值 | `tau_distance≈5.2842`，`tau_margin≈3.2013`，`validation-grid/v1` |

## 7. 关键配置

| 配置节 | 关键值 |
|---|---|
| 图像 | 10 MiB、2000 万像素、工作边长 640、白底合成 |
| SIFT | RootSIFT、800 特征、`contrast=0.04`、`edge=10`、最多 1000 描述子 |
| 词典 | K=128、`max_iter=100`、`epsilon=0.5`、`attempts=3`、`seed=42` |
| 金字塔 | 层 `(1,2,4)`、权重 `(1.0,0.5,0.25)`、子线性 TF 关闭 |
| 颜色组 | HSV `(8,4,4)`、1 个空间格、包含低饱和像素 |
| PCA | 64 维、不白化、full SVD |
| 协方差 | OAS、`rcond=1e-8` |
| 距离 | Top-5、相似度 λ=0.05（非概率） |
| 阈值 | 距离与间隔双阈值；未标定时 Top-1 不得通过 |

配置全部随模型快照冻结；修改归一化次序、词典规模或距离定义必须新建配置与模型版本。

## 8. 测试与验证入口

| 入口 | 作用 |
|---|---|
| `bash scripts/verify.sh` | ruff 静态检查 + pytest + 覆盖率 |
| `bash scripts/test-e2e.sh` | 临时 SQLite/存储/合成模型的端到端复核与导出校验 |
| `bash scripts/evaluate.sh` | 合成评估，输出必须保留 `SYNTHETIC_ONLY` |
| `bash scripts/run-local.sh` | 初始化（可选）并启动本机服务 |
| `npm --prefix frontend run build` | 前端构建 |

- 本轮变更（去裁切、未收录文案）已通过 **126 个后端测试**与前端构建；此前 2026-11-21 记录为 124 个测试。
- 2026-11-21 记录的覆盖率为 **63%**，低于项目自设 80% 目标；本轮未重新测量覆盖率，不把旧值写成新结果。
- 单测命令示例：`pytest -q`；单条用例：`pytest -k test_name`。
- 合成评估只能证明链路可用，不能替代真实花砖效果。

## 9. 已知边界与风险

- **无独立真实测试集**：206 张样本全部为 `split=train`，没有按实物/批次隔离的 validation/test，因此不报告真实泛化准确率或 AUC。
- **阈值来源**：当前双阈值沿用 `validation-grid/v1` 的已发布配置；未在独立真实验证集重新标定，门控仍有误拒/误通过风险。
- **库内/库外行为**：直接以库内已收录原图查询时，可出现 `d₁=0`、`gate_passed=true`；库外真实照片实测 `d₁≈17.8–22.0`、`gate_passed=false` 被拒识。库内同款不同图可能落在中间区间，仍不能当作泛化指标。
- **参考库稀疏**：141 款中多数只有 1 张图（离线统计为 110 个单图款、31 个多图款），单图款无法做同款留一验证。
- **数据库残留**：`patterns` 为 145（141 个真实款 + 4 个合成残留），模型类别为 141；展示与统计时需区分。
- **覆盖率不足**：2026-11-22 实测 68%，缺口集中在未挂载的旧复核实现、模型在线构建与并发恢复分支。
- **未公网部署**：未完成 HTTPS、CSRF、限流、反向代理、生产备份与密钥管理。
- **未引入 faiss**：当前 206 样本使用暴力距离足够；未来样本量增大再评估。
- **颜色辅助分不参与决策**：它只写入 evidence，不能据此宣称模型效果提升。

## 10. 相关文档索引

- 需求与 2026-11-22 增量约束：[`docs/requirements.md`](requirements.md)
- 技术调研与开源复用结论：[`docs/research.md`](research.md)
- 算法与模型包契约：[`docs/algorithm.md`](algorithm.md)
- 数据库设计：[`docs/database.md`](database.md)
- HTTP API：[`docs/api.md`](api.md)
- 测试记录：[`docs/test-report.md`](test-report.md)
- 使用说明：[`docs/user-guide.md`](user-guide.md)
- 进度记录：[`docs/progress.md`](progress.md)
- 技术展示：[`docs/showcase.md`](showcase.md)