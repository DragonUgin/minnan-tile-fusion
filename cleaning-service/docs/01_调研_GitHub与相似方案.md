# 01 调研：GitHub 与相似方案（花砖单砖定位/矫正）

> 调研日期：2026-11-09。证据标记：`[实测]` 本次真跑过；`[文档]` 论文/README/API 明写；`[推断]` 由前两者外推，未验证。
> 目标机约束（任务给定）：Windows + Python 3.12 + 只有 numpy/Pillow，无 OpenCV/torch，网络可能受限。
> 调研机说明：`python` 命令是 WindowsApps 占位符（无解释器）；实验用 DSH 内置 Python **3.12.14 + numpy 2.3.5 + Pillow 12.3.0**，与目标机同 Python 大版本。

## 0. 结论先行

1. **没有**端到端覆盖「游客照 → 语义选中某块花砖 → 透视矫正 → 按 A/B 类裁切」的现成方案。最接近的是文档扫描的「四点单应」管线和一个小众瓷砖匹配网页工具；两者都缺「语义选砖」。
2. GitHub 上不存在名为 `detile` 的瓷砖几何项目；搜索 `detile` 共 42 条，前 8 全是 Tiled/Defold 游戏工具、笔记、订单系统。`tile+rectification` 搜索结果为 **0**。这个细分没有开源基建 `[文档/API]`。
3. 真正可复用的只有三段：**归一化 DLT 单应**、**边缘线段精修角点**、**「四点→目标矩形」的度量先验**。全部可用 numpy 实现；本次合成实验在 Py3.12 + numpy 2.3.5 跑通 `[实测]`。
4. VLM 不应被要求直接输出 2.9px 精度的四角。公开证据只支持「区域级/点级」定位；工程路径是让 VLM 给 **±5–8px 粗四角或编号格子**，几何层精修 + 失败重试。
5. 商业产品方向相反（把砖贴进房间），学术界瓷砖工作集中在「已裁好、正拍」的缺陷检测；没有可直接对标的论文。

## 1. 现成方案、产品与论文

### 1.1 学术：有相邻技术，没有同题工作

| 方向 | 代表工作 | 前提假设 | 为何不适用 / 可借什么 |
|---|---|---|---|
| 近规则纹理与格点 | Liu et al., *Near-regular texture analysis and manipulation*, ACM TOG 2004, [DOI](https://doi.org/10.1145/1015706.1015731)；*Deformed Lattice Detection…*, TPAMI 2009, [DOI](https://doi.org/10.1109/tpami.2009.73) | 周期性可见、纹理近似规则、允许形变 | 不适用：花砖图案会破坏周期证据，且无公开代码。可借：格距/周期估计，把粗角点吸附到砖缝网格 `[推断]` |
| 文档去畸变 | DewarpNet（ICCV'19）、DocTr（ACM MM'21）、UVDoc | 整页文档、边界可见、训练域 Doc3D | 不适用：输出是「平整页面」而非度量正确的单砖；模型重。可借：四点/网格参数化、合成数据渲染思路 |
| 瓷砖缺陷检测 | *Ceramic tile surface defect detection based on deep learning*, Ceramics International 2022, [DOI](https://doi.org/10.1016/j.ceramint.2021.12.328) 等 | 单砖充满画面、正拍、固定光照 | 不适用：不做定位与矫正。可借：裁完之后的缺陷/异常质检（后续层） |
| 建筑遗产 azulejo | *Graphic restitution of the Four Seasons Hall…*, 2024, [DOI](https://doi.org/10.4995/hedit2024.2024.17468) | 建筑测绘/图纸复原，非单张游客照 | 可借：花砖面板的拼接编号管理（弱相关） |
| 消失点/曼哈顿世界 | 2-line VP 穷举（见 §2） | 两组正交平行线充分且可靠 | 不适用：只剩 4 条通长缝时 2-line 解病态、对噪声敏感（项目实测 LSD 仅 4 条）。可借：平行性约束做角点一致性校验 |

检索结论：Crossref 搜 `tile grout line detection` 命中的全是材料/施工（灌浆密封、激光除缝），arXiv 搜 `grout` 命中的是数学铺砌；**没有 CV 论文直接做「从照片裁单砖」** `[文档]`。

### 1.2 商业：两端成熟，中间空白

| 产品/类别 | 它们做什么 | 前提假设 | 与本任务的关系 |
|---|---|---|---|
| 文档扫描 App/SDK（CamScanner、Adobe Scan、Scanbot Document Scanner SDK 等） | 自动找页边、透视拉平、裁切；Scanbot 官网明写 auto-cropping、document straightening、把弯曲页面拉平 | 高对比的**唯一纸张边界** | 「四角→单应→裁切」的交互和实现可借；找角信号不可借 `[文档]` |
| 瓷砖可视化（Roomvo Visualizer，官网列 Flooring/Tile） | 把砖/地板纹理贴进房间照片 | 已有房间照片 + 地面 mask | **方向相反**：它做「贴进去」，我们要「取出来」 `[文档]` |
| HomeUpgraders「Tile Matchmaker」网页工具 | 上传砖照 → 套索工作面 → 手动调「透视线族」→ 生成投影网格单元 → 入库/匹配 | 用户手动给线族；无公开精度与规模 | 目前找到最接近「人工给线 + 网格投影」的产品形态，佐证方向，但不是可依赖的产品 `[文档]` |
| 国内设计软件（酷家乐/三维家一类） | 户型图/量房数据 → 铺贴设计 | 输入是户型/量房，不是游客照 | 不可直接借（未逐项核验，`[推断]`） |

三条被违反的前提：(a) 砖缝可见且高对比；(b) 主体是唯一矩形/页面；(c) 目标长宽比已知。花砖场景三条都不稳，所以「找边/找缝」类方案整体失效，只剩「语义选砖 + 先验几何」这条路。

## 2. GitHub 初筛（数据均为 2026-11-09 经 GitHub REST API 实查）

| # | 项目 | ★ | License | 语言/依赖 | 最后 push | 核心做法 | 与本任务 |
|---|---|---|---|---|---|---|---|
| 1 | [navervision/mlsd](https://github.com/navervision/mlsd) | 620 | Apache-2.0 | Python / TF(`tensorflow-gpu==2.3.0`)+OpenCV | 2023-07-11 | M-LSD 轻量线段检测（AAAI'22），tflite | 只出线段，无网格；依赖已死 |
| 2 | [lhwcv/mlsd_pytorch](https://github.com/lhwcv/mlsd_pytorch) | 235 | Apache-2.0 | Python / torch+OpenCV+Pillow | 2025-12-09 | 同上 PyTorch 复现 | 可跑但失败场景无输入 |
| 3 | [cvg/DeepLSD](https://github.com/cvg/DeepLSD) | 655 | MIT | Python / torch、OpenCV、kornia、pytlsd（CUDA） | 2026-09-06 | 深度梯度 + 线段精修 | 精度高但重；缝被图案压住时无输入 |
| 4 | [xiaohulugo/VanishingPointDetection](https://github.com/xiaohulugo/VanishingPointDetection) | 236 | GPL-3.0 | C / OpenCV | 2019-01-21 | 2-line 穷举消失点 | 4 条缝时退化；GPL 不可抄 |
| 5 | [rayryeng/XiaohuLuVPDetection](https://github.com/rayryeng/XiaohuLuVPDetection) | 154 | MIT | Python / OpenCV | 2023-06-26 | 上述算法的 Python 封装 | 可做平行性/消隐点校验 |
| 6 | [DocsaidLab/DocAligner](https://github.com/DocsaidLab/DocAligner) | 127 | Apache-2.0 | Python / ONNX Runtime | 2026-01-13 | 文档四角回归，转 ONNX，CPU 推理 | 最轻的 DL 四角方案，但域是文档 |
| 7 | [andrewdcampbell/OpenCV-Document-Scanner](https://github.com/andrewdcampbell/OpenCV-Document-Scanner) | 646 | **无 license** | Python / OpenCV+imutils | 2022-10-12 | 灰度→Canny→最大轮廓→四点→透视变换 | 算法原型；无 license，不可抄代码 |
| 8 | [tanguymagne/UVDoc](https://github.com/tanguymagne/UVDoc) | 261 | MIT | C++/Python，`torch==1.13.0`+`opencv-headless==4.7` | 2024-07-28 | 网格参数化文档去畸变 | 输出稠密网格，非度量砖 |
| 9 | [fh2019ustc/DocTr](https://github.com/fh2019ustc/DocTr) | 448 | NOASSERTION | Python / torch | 2026-07-10 | Transformer 去畸变（ACM MM'21） | 同上，且 license 不明 |
| 10 | [cvlab-stonybrook/DewarpNet](https://github.com/cvlab-stonybrook/DewarpNet) | 628 | MIT | Python / torch | 2024-11-10 | 3D/2D 回归去畸变（ICCV'19） | 同上 |
| 11 | [openvinotoolkit/anomalib](https://github.com/openvinotoolkit/anomalib) | 6380 | Apache-2.0 | Python / torch、OpenVINO | 2026-11-09 | 工业异常检测库（MVTec AD 等） | 裁完之后做质检，不解决定位 |
| 12 | [zhengye1995/Tianchi-2021-Guangdong-Tile-Detection](https://github.com/zhengye1995/Tianchi-2021-Guangdong-Tile-Detection) | 79 | Apache-2.0 | Python | 2022-01-25 | 天池瓷砖瑕疵检测方案 | 正拍、单砖、只判缺陷 |
| 13 | [microsoft/SoM](https://github.com/microsoft/SoM) | 1572 | MIT | Python / SAM+SEEM+detectron2 | 2024-08-19 | 给区域编号再问 GPT-4V | 借「编号候选」思路，不必装 |
| 14 | [landing-ai/vision-agent](https://github.com/landing-ai/vision-agent) | 5302 | Apache-2.0 | Python / agent 框架 | 2026-01-29 | 用 agent 生成视觉任务代码 | README 明写 **已 deprecated** |

补充说明：
- 失败样本的「4 条通长缝」来自项目内 LSD 实测，不是本次新测；它说明 M-LSD/DeepLSD/Hough 系的输入假设在本场景不成立。
- 数据集侧：MVTec AD（anomalib 内置支持）与天池瓷砖赛数据都假设「已裁好、正拍」；**没有**「游客照 + 单砖真值四角」的公开数据集（检索未发现）`[文档]`。
- `vision+agent` 搜索的高星结果是 GUI agent（UI-TARS 39.6k、OmniParser 25.6k），不是图像处理 agent；通用 vision-agent 只有 5.3k 且已废弃 → agent 框架层没有可借的成熟件 `[文档]`。

## 3. 可行性判断（本机约束）

### 3.1 环境实测

| 检查项 | 结果 | 说明 |
|---|---|---|
| `python` | WindowsApps 占位符，无解释器 | 调研机现象，不代表目标机 |
| DSH 内置 Python | **3.12.14**，numpy 2.3.5，Pillow 12.3.0 | 实验用它跑 |
| `import cv2 / torch / onnxruntime / scipy / skimage` | 全部缺失（在内置解释器中逐个实跑） | 与任务约束一致 |
| PyPI 可达性 | HTTP 200 | 仅调研机；目标机网络未验证 |
| opencv-python 5.0.0.93 | 有 `cp37-abi3-win_amd64`（42.0 MB） | abi3 可在 3.12 安装 |
| torch 2.15.0 | 有 `cp312-win_amd64`（120.9 MB） | 可装，但与「只有 numpy/Pillow」冲突 |

结论：**所有深度学习候选在本机都不能直接跑**；只有 numpy 几何层可立即跑。是否允许为目标机装 opencv/onnxruntime，需要你拍板，本报告不假设。

### 3.2 候选逐项判断

| 候选 | 能否跑 | 卡点 | 处置 |
|---|---|---|---|
| M-LSD（官方） | 否 | requirements 钉 `tensorflow-gpu==2.3.0`，无 cp312 wheel；代码是 TF1 风格 | 只借「线段→四边形」后处理 |
| mlsd_pytorch | 装 torch+OpenCV 后可跑（未实测） | 两个大包；且场景本身无有效线段 | 不投入 |
| DocAligner | 装 onnxruntime 后可跑（未实测） | 文档域；Py3.12 兼容性未验证 | 唯一值得花 1 小时试的现成模型 |
| OpenCV-Document-Scanner | 装 OpenCV 后可跑 | 轮廓法要求闭合高对比边界；本场景不成立；无 license | 只借流程，不抄代码 |
| UVDoc | 否（as-is） | `numpy==1.23.4`、`torch==1.13.0` 均无 cp312 wheel；输出非度量 | 不借 |
| DeepLSD | 否 | torch + pytlsd 编译 + GT 生成需 CUDA | 不借 |

### 3.3 只用 numpy 复现核心：实测与公式

**问题定义**：输入 4 个粗角点 `q[0..3]`（VLM 给，误差 σ 像素）、灰度图 `I`、目标长宽比先验（A 类 1:1，B 类砖型比例），输出精修单应 `H`、矫正图、置信分。

**归一化 DLT**（Hartley 归一化，数值稳定）：

```
T = [[s,0,-s*cx],[0,s,-s*cy],[0,0,1]]，s = sqrt(2)/mean(||p-c||)   # 对源/目标各做一次
A 的每对点贡献两行：[-x,-y,-1, 0,0,0, u*x,u*y,u] 和 [0,0,0, -x,-y,-1, v*x,v*y,v]
h = A 的最小右奇异向量（SVD 最后一列），Ĥ = reshape(h,3,3)
H = inv(T_dst) @ Ĥ @ T_src，再除以 H[2,2]
```

**角点精修**（把 VLM 的粗点变成像素级）：

```
for each side (a,b) of q:
    n = 垂直于 (b-a) 的单位法向
    for t in linspace(0.1, 0.9, 80):
        p = a + t*(b-a)
        在 p ± 6px 的法向上找 |∇I| 最大点，抛物线插值到亚像素
    对 80 个点做总体最小二乘（PCA）直线拟合，2 轮 MAD 剔野值
q' = 相邻两条精修直线的交点（共 4 个）
H' = dlt(tile_corners, q')
验收：重投影 RMS < 1.5px、边长比与先验差 < 5%、四边边缘支持率 > 0.7
```

**合成实验（本次实测）**：512×512 合成砖（亮面 + 内部网格线，边界为干净阶跃），随机单应投到 900×700 画布（角点抖动 σ=38、缩放 0.75–0.95），图像噪声 σ=2；每档 40 次，纯 numpy 实现，Python 3.12.14 + numpy 2.3.5。

| 输入角点噪声 σ | 精修前平均误差 | 精修后平均误差 | 精修失败率（>20px） |
|---|---|---|---|
| 0 px | 0.00 | 0.75 | 0% |
| 2 px | 3.11 | 0.76 | 0% |
| 5 px | 7.27 | **1.09** | 15% |
| 8 px | 11.81 | **1.66** | 35% |
| 12 px | 18.83 | 1.85 | 72% |
| 20 px | 31.13 | 8.02 | 88% |

解读与边界：
- 精修器能吸收 **±5–8px** 的 VLM 噪声，压到 1–1.7px，低于人工 2.9px 基线 `[实测/合成]`；σ≥12 时失败率陡增，**失败判定与重试是必需件**，不是可选项。
- 这是干净阶跃边的乐观结果；真实花砖有缝宽、缺角、遮挡、反光、图案内假边，成功率会下降，必须在真实素材上复测 `[推断]`。
- 四点单应本身**不含度量信息**：输出长宽比由先验决定。A 类用 1:1，B 类必须给砖型比例，否则只能恢复到相似变换 `[文档/几何]`。
- 可加的两项增强：1D 自相关/Fourier 估格距做角点吸附；两组平行线的消失点做约束（但只剩 4 条缝时不可靠）。

## 4. VLM 空间定位：能借什么、量化到什么程度

### 4.1 公开证据

| 技术 | 公开结论 | 证据 |
|---|---|---|
| Set-of-Mark（SoM） | 用 SAM/SEEM 把图分成区域并编号，GPT-4V + SoM 在 RefCOCOg 的 REC/RES 上 **zero-shot 超过全监督 SOTA**；把预测 mask 换成 GT mask 还能再涨 **+14.5 mIoU**（说明候选质量是上限） | [arXiv 2310.11441](https://arxiv.org/abs/2310.11441) `[文档]` |
| Qwen2.5-VL | 支持**绝对坐标**与 JSON 输出，可用框或点定位；原生动态分辨率 | [arXiv 2502.13923](https://arxiv.org/abs/2502.13923)、[官方 blog](https://qwenlm.github.io/blog/qwen2.5-vl/) `[文档]` |
| Molmo | PixMo 含 **230 万+** pointing/grounding 标注；「用指代点计数」提升计数；72B 在学术基准与人工评测上超过 Claude 3.5 Sonnet、Gemini 1.5 Pro/Flash，仅次于 GPT-4o | [arXiv 2409.17146](https://arxiv.org/abs/2409.17146) `[文档]` |
| 量化缺口 | 公开指标都是 object-level（REC/RES/pointing），**没有「四角像素误差」基准**；不能把 RefCOCO 分数外推到 2.9px。本次未取得 PointBench/RefCOCO 具体分数（页面表格缺失/请求失败），不编造 | `[事实]` |

### 4.2 四条可落地建议

1. **用「编号网格选择」替代「直接回归四角」**：在 ROI 上画 12×12 编号格，问「哪些格完全在目标砖内 / 哪些格含砖角」，取格子边界做初值。理由：SoM 证明「选区域」比「回归坐标」稳；编号是离散 token，天然抗坐标量化误差 `[文档+推断]`。
2. **两阶段变焦**：先在全图粗定位 ROI，再裁剪并 2–4× 上采样后问角点。若模型误差约为视野的 1%，3000px 全图≈30px，600px 裁剪≈6px，正好落进精修器可吸收区间 `[推断/几何]`。
3. **冗余提问 + 一致性验收 + 带 overlay 重试**：同时要 4 角、4 边中点、中心点；用单应残差、边长比、角点角度、边支撑率打分；不合格就把上次结果画回图上重问，仍不合格转人工。实测 σ=12 时 72% 失败，没有验收环节会静默产出坏图 `[实测+推断]`。
4. **模型分工**：语义选砖/粗定位用 Qwen2.5-VL 系（绝对坐标 + JSON）；需要 pointing/计数用 Molmo 系；Grounding DINO 只给框，不给角点；**不要让通用 VLM 直接输出像素级四角** `[文档]`。

## 5. 我们该借什么、不该借什么

| 对象 | 借 | 不借 | 证据 |
|---|---|---|---|
| 文档扫描/矫正（OpenCV-Document-Scanner、Scanbot、DocAligner） | 「四点→单应→裁切→质量阈值」流程；ONNX 四角回归的轻量架构 | 用轮廓/边缘找角作为主信号；文档域模型直接上花砖 | `[文档]` + 项目失败模式 `[实测]` |
| 线段检测（M-LSD/DeepLSD/LSD） | 线段→交点→四边形的一致性校验；消失点做平行约束 | 把「找缝」当主路径 | 项目实测（图案压缝只剩 4 条）`[实测]` |
| 文档去畸变网络（UVDoc/DocTr/DewarpNet） | Doc3D 式合成渲染，将来训练四角模型时造数据 | 直接部署；稠密网格输出 | `[文档]` |
| 近规则纹理/格点（TOG 2004、TPAMI 2009） | 格距/周期估计，角点吸附；B 类比例约束 | 整套 lattice 优化（无代码、重） | `[文档]` |
| 瓷砖缺陷（Tianchi、anomalib/MVTec AD） | 裁完后的缺陷/异常质检；数据增强 | 用它做定位 | `[文档]` |
| 商业可视化（Roomvo） | 无 | 整套（方向相反） | `[文档]` |
| VLM（SoM、Qwen2.5-VL、Molmo） | 语义选砖、编号选择、粗四角、pointing | 让 VLM 直接给 2.9px 精度的角点 | `[文档]` + 精修实验 `[实测]` |
| Agent 框架（vision-agent） | 「VLM 提议→工具执行→视觉复查」的循环范式 | 引入其依赖/已废弃代码 | README 明写 deprecated `[文档]` |

**已验证**
- 项目内：LSD 在图案压缝图只得 4 条通长缝；人工 4 点 + 单应残差 2.9px `[实测/项目]`。
- 本次：Py3.12 + numpy 2.3.5 下 DLT + 线段精修可行；σ=5px→1.09px（15% 失败）、σ=8px→1.66px（35% 失败）`[实测/合成]`。
- 调研机 cv2/torch/onnxruntime/scipy/skimage 全缺；PyPI 可达；opencv/torch 有 cp312/abi3 wheel `[实测/文档]`。
- 各 repo 的 star/license/依赖/最后更新（2026-11-09 API）`[文档]`。
- SoM/Qwen2.5-VL/Molmo 的公开结论 `[文档]`。
- 不存在 `detile` 瓷砖项目；没有同题论文/数据集 `[文档]`。

**仍是推断**
- VLM 四角误差「±5–10px」：取决于模型与提示，未在花砖上实测。
- 编号网格能提升花砖选砖准确率：由 SoM 外推。
- 两阶段变焦的误差按视野线性缩放：几何推理，未实测。
- B 类长条砖用比例先验可行：逻辑成立，需真实样本验证。

## 6. 建议的最小验证（半天，不装任何包）

1. 取 20 张现有素材（含已知失败样本），人工标 4 角，复现 2.9px 基线。
2. 用 Qwen2.5-VL（或豆包/GLM-4V）按「编号网格 + 两阶段变焦」提示输出 4 角，记录误差分布。
3. 跑本文的 numpy 精修 + 验收指标，统计成功率、残差、失败类型（错砖 / 角点偏 / 无解）。
4. 判定门槛：VLM 初值中位误差 ≤10px 且精修成功率 ≥80% → 智能体层成立；否则保留「人工给点 + 精修」作兜底。

## 附录：本次查询入口

- GitHub 搜索：`https://api.github.com/search/repositories?q=detile`（42 条）、`q=tile+grout`（59）、`q=tile+rectification`（0）、`q=瓷砖`（85）、`q=砖缝`（18）
- 单仓数据：`https://api.github.com/repos/{owner}/{repo}`（star/license/pushed_at）
- 论文：Crossref `https://api.crossref.org/works?query.bibliographic=...`；arXiv `https://arxiv.org/abs/...`
- 依赖：各仓库 `requirements*.txt` 与 PyPI JSON `https://pypi.org/pypi/{pkg}/json`
