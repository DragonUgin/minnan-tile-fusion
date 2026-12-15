# 算法与评估设计

## 1. 目标与不可违背的约束

算法输出只是人工复核的 Top-K 建议，不是最终类别，也不是概率结论。正式路线为：

**预处理/质量门控 → SIFT 或 RootSIFT → OpenCV `cv.kmeans` + `KMEANS_PP_CENTERS` 视觉词典 → TF-IDF 空间金字塔 BoVW + HSV 颜色 → PCA → 共享 LedoitWolf/OAS 收缩协方差 → 特征组对角权重 `G` 与 `d² = ΔᵀGΣ⁺GΔ` → Top-K。**

- 未标定的特征组权重全部为 1。
- 奇异或秩亏协方差不得直接求逆，使用带容差的 Moore–Penrose 伪逆。
- 距离是主判据；指数转换结果只能命名为相似度分数。
- ORB 二值描述子不得与该欧氏 KMeans 路线混用。
- 欧氏、余弦和无权重方案作为对照，先记录基线再比较主路线。
- 真实参考库映射已由《花砖库_编号版_20261119》编号说明书/款清单/索引提供并导入；真实构建仍只允许按已确认 mapping manifest 离线执行。合成模型不代表真实效果。

## 2. 输入规范化与质量门控

### 2.1 解码与像素安全

1. 流式接收并限制字节数，默认 10 MiB；临时文件使用随机名。
2. 依据真实解码结果识别 JPEG/PNG/TIFF/BMP/WebP，不信任扩展名。
3. 解码后检查宽、高、通道和总像素，默认不超过 2000 万像素；配置变更版本化。
4. 处理 EXIF 方向并记录；原图字节保持不变，方向规范化属于算法输入预处理。
5. 多页 TIFF 策略 `[TBD: 指定页或拒绝]`，未明确前不得静默选页。
6. 灰度图可复制为灰度三通道以统一局部特征输入，但须标记无真实色度信息；HSV 颜色特征不得伪造彩色证据。
7. 透明图按配置底色合成，底色和合成方式进入特征快照；默认底色 `[TBD: 标定前确定]`。
8. 算法工作色彩空间统一为 RGB，OpenCV 计算需要 BGR/HSV 时显式转换。

### 2.2 质量门控

输出结构化质量结果，而非虚构“质量概率”：

- 解码、尺寸、像素和格式是否合格；
- 工作尺寸、有效灰度范围、过曝/欠曝比例；
- 模糊指标及算法版本；
- 花砖边界完整性、是否疑似多块/无花砖的警告；
- 局部关键点与有效描述子数量；
- 灰度/透明输入对颜色证据的限制。

模糊、曝光、完整性阈值均为 `[TBD: 独立验证集标定]`。可解码但质量不足的输入可带警告进入人工复核；不可解码或超限输入使用稳定错误码。门控不能自动确认类别。

## 3. 局部特征与视觉词典

### 3.1 SIFT 与 RootSIFT

- SIFT 输出为浮点描述子矩阵 `X ∈ R^(n×128)`；实际维度以所锁 OpenCV 版本校验。
- RootSIFT 对每个非零 SIFT 向量先做 L1 归一化，再逐分量开平方；零向量保持零并记录。
- `n_features`、 octave 层数、对比度阈值、边缘阈值、sigma、工作图像缩放等均为冻结配置。
- 无有效描述子时不制造零向量类别：返回 `NO_VALID_DESCRIPTORS` 警告、空候选和质量依据，attempt 可成功结束，任务仍进入人工复核。

### 3.2 视觉词典训练

- 仅使用训练划分中合格样本的描述子。
- 采样上限、每图采样上限、词典规模 `K`、最大迭代、epsilon、attempts 和 seed 全部版本化。
- 调用 OpenCV `cv.kmeans`，初始化使用 `KMEANS_PP_CENTERS`，调用前固定并记录 OpenCV RNG seed；同时记录 Python/NumPy 等相关种子。
- 不能将 sklearn KMeans 文档中的 greedy k-means++ 变体描述套用到 OpenCV。
- 聚类样本不足、空簇或收敛异常时构建失败，不发布残缺模型。
- 词典数组的 shape、dtype、finite 和 SHA-256 在保存与加载时双重校验。

## 4. 空间金字塔 BoVW 与颜色特征

### 4.1 空间直方图

将关键点按所在空间金字塔 cell 分配，使用最近词典中心形成硬分配直方图。金字塔层数和各层权重为 `[TBD: 验证集选择]`，例如层数本身不是已确定值。

对 cell `r` 的词 `j`，原始计数为 `h_rj`。IDF 仅由训练文档计算：

`idf_j = ln((N + 1) / (df_j + 1)) + 1`

其中 `N` 为训练图像数，`df_j` 为词 `j` 出现的训练图像数。加权值：

`b_rj = h_rj × idf_j`

各空间 cell 的层级权重、是否子线性 TF、归一化次序须固定；设计默认对每个 BoVW 特征组 L2 归一化后拼接，若实验改变次序必须新建配置和模型版本。

### 4.2 HSV 颜色

- 在 RGB 原图经透明合成后的有效区域上转换 HSV，统计分箱直方图。
- H/S/V 分箱数、是否按空间 cell 统计、低饱和度处理和掩膜有效像素规则均为配置。
- 颜色组独立归一化；灰度输入标记颜色证据缺失，不能与真实彩色图混作无差别评估。
- BoVW 与颜色组边界在拼接向量中记录，供对角权重 `G` 使用。

#### 4.2.1 已实现的可解释颜色辅助通道（`crop50_hs_min_v1`）

- 实现位置：`backend/app/algorithms/color.py`；参数来自 `docs/color-feasibility.md` 的只读离线验证。
- 流程：中心裁剪 50% → 同时计算原始与 Shades-of-Gray(p=6) 白平衡两版 → HSV 的 H×S 二维直方图（36×16，L1 归一化）→ Bhattacharyya 距离 → 双通道取最小距离，转成 `1 - min(d)` 的相似度。
- 定位：只写入候选 `evidence_json.color_similarity`/`color_channel`，**不参与 gate 判定与最终排序**，不改变 `DB_HIT/DB_MISS` 结论。
- 离线证据：基准 Top-1 0.604、Top-5 0.813；偏暖 0.563、偏冷 0.635；偏色下显著优于单通道（0.573→0.115）。
- 明确不采用：主色 K-means + EMD 在离线验证中方向相反，不能作为主判据。

## 5. PCA、类原型与共享协方差

1. PCA 只在训练集拟合，验证/测试只调用变换。
2. PCA 维度或保留方差、whiten 与否、求解器及 seed 冻结；维数不能超过样本与特征允许的秩。
3. 每个确认主标签类别 `c` 在 PCA 空间计算原型 `μ_c`，默认原型为该类训练特征的算术均值；稳健原型是否使用 `[TBD: 对照实验]`。
4. 以训练样本相对本类原型的残差估计一个所有类别共享的协方差 `Σ`，估计器选择 LedoitWolf 或 OAS，最终选择 `[TBD: 独立验证结果]`。
5. 训练、验证、测试严格按 `physical_tile_id` 与 `capture_batch_id` 隔离，不能因同一实物不同变体跨集合而泄漏。

共享协方差不假定每类都有充足样本；估计器、收缩量和有效秩写入模型报告。

## 6. 加权距离与 Top-K

设查询与类别原型之差为 `Δ = x - μ_c`，`Σ⁺` 为共享协方差伪逆。特征组对角权重矩阵为：

`G = diag(g_1, …, g_D)`

同一特征组的维使用相同权重。未标定时 `G = I`，即所有权重为 1。距离定义为：

`d_c² = Δᵀ G Σ⁺ G Δ`

实现可先计算 `y = GΔ`，再求 `d_c² = yᵀΣ⁺y`；不得直接计算奇异矩阵逆。通过特征值/SVD 容差截断小方向，容差、有效秩和负零数值修正进入配置。若产生非有限距离、有效秩为零或校验失败，则 attempt 失败并返回 `COVARIANCE_NUMERICALLY_UNSTABLE`，不能静默退化为看似正常的低距离。

候选按 `d_c` 升序排列，输出前 K 个：`pattern_id`、距离、与下一候选间隔、特征组摘要和模型版本。候选间隔：

`margin = d_2 - d_1`

候选不足两个时 `margin = null`，不得当作无穷大而自动通过。`Top-K` 的 K 为版本化参数。

可选展示分数：

`similarity_score = exp(-λ × d_c²)`

其中 `λ` 为非负配置常数；它只用于排序或显示，必须标记“非概率、未校准”，不得用于声称识别置信度百分比。

### 6.1 距离与候选间隔门控

只有同时满足以下条件，Top-1 才标记为“已知类建议通过门控”：

- `d_1 <= τ_distance`；
- `margin >= τ_margin`；
- 候选数和质量门控满足配置。

未通过时可输出“未知/不确定建议”及仍供人工参考的 Top-K，但任务始终进入复核。`τ_distance` 和 `τ_margin` 使用独立验证集的已知与未知样本联合标定，保存数据清单、网格/优化方法、目标和版本。测试集只用于最终评估，不参与阈值选择。

## 7. 对照基线与消融

至少保留以下对照，使用相同数据划分、预处理和评估代码：

1. PCA 后欧氏距离；
2. L2 归一化特征后的余弦距离；
3. 未加权马氏距离 `G = I`；
4. 主路线加权距离（权重未标定时与第 3 项相同，不虚构提升）；
5. 可选消融：无颜色、无空间金字塔、无 PCA、SIFT 对 RootSIFT。

“先测基线”意味着报告中先冻结基线结果，再比较新增组件；任何提升须附样本量、类别分布和重复实验信息，不只报告单个最优数字。

## 8. 二维正视校正与重识别输入

透视正视是二维单应变换：

- 四点顺序统一为左上、右上、右下、左下，使用标准化坐标并保存原图宽高；
- 自动建议只给出四点和质量依据，复核员可手动拖拽；
- 确认后由四点计算单应矩阵， warp 到明确输出尺寸；
- 保存源点、目标点/尺寸、插值、边界模式和操作顺序；
- 不估计相机位姿、深度或三维模型。

裁剪、任意/90 度旋转、矩形/多边形遮罩与透视变换按操作链顺序执行。每次重识别固定一个不可变资产版本；算法不能读取“当前最新版本”替代输入快照。

## 9. 模型包与冻结清单

### 9.1 安全包结构

模型包至少包含：

- `manifest.json`：schema 版本、模型版本、算法实现版本、依赖、seed、数据集清单哈希、配置/阈值、数组清单和 artifact hash；
- NPZ 数组：词典、IDF、PCA 参数、类别原型、共享协方差、特征组边界/权重及必要的颜色归一化参数；
- 评估报告与数据集 manifest 的引用或受控副本。

加载要求：NumPy `allow_pickle=False`，拒绝对象数组；逐项校验文件名、shape、dtype、finite、数组维度/总字节上限和 SHA-256。哈希用于完整性，不单独证明来源可信；模型导入仍需管理员权限、allowlist 或受控上传和审计。禁止 pickle/joblib 加载不可信对象。

### 9.2 数据集 manifest

每个样本项冻结：sample ID、资产 SHA-256、主标签快照、实物、拍摄批次、变体、split、来源和确认记录。manifest 还包含：

- 实物与批次隔离约束及冲突检查结果；
- 类别与 split 统计；
- 排除样本及原因；
- 配置、依赖、seed、代码版本 `[TBD: 实现后记录提交或构建标识]`；
- 真实/合成数据类型，合成数据醒目标记。

多标签未决、无法确定、主标签歧义或映射缺失样本不得进入正式训练。已发布模型包只读，回滚不能修改其清单。

## 10. 评估定义与数据来源

### 10.1 数据集合

- `K`：独立测试集中的已知类样本，具有已确认且无歧义主标签。
- `U`：独立测试集中的未知类样本，其类别不属于模型已知类别，并与训练/验证按实物和批次隔离。
- 对已知样本，Top-1 在同时通过距离与间隔门控时记为“接受”，否则记为“拒识”。
- `C`：被接受且 Top-1 等于真实类别的已知样本；`A`：全部被接受的已知样本；`W`：被接受但类别错误的已知样本。

所有计数都按样本而不是按类别原型计算，并同时公开样本数、类别数和类别分布。

### 10.2 指标公式

| 指标 | 公式 | 解释 |
|---|---|---|
| 准确率 | `Accuracy = |C| / |K|` | 已知测试样本中被接受且分类正确的比例；拒识和错分均不计正确 |
| 覆盖率（补充） | `Coverage = |A| / |K|` | 防止只接受少量简单样本时误解条件准确率 |
| 条件准确率（补充） | `|C| / |A|`，当 `|A|>0` | 只在被接受样本上计算，不能替代总准确率 |
| 宏召回 | `(1/|C_classes|) Σ_c (|C_c| / |K_c|)` | 对每个已知类等权；无测试样本的类别不进入并列明 |
| 已知类错分率 | `KnownMisclassRate = |W| / |K|` | 已知样本被接受为错误已知类，单独披露 |
| 误识率 | `FAR = |accepted(U)| / |U|` | 未知样本被错误接受为任一已知类；若 `|U|=0` 则不可报告 |
| 漏识率 | `FRR = |rejected(K)| / |K|` | 已知样本未通过门控而被拒识 |
| Top-K 召回 | `TopK@k = |{x∈K: y_x ∈ candidates_k(x)}| / |K|` | 不看门控，只看真实类是否出现在前 k 候选 |
| P50/P95 | 对排序耗时使用 nearest-rank：第 `ceil(p×N)` 个值 | 分别报告算法、端到端和阶段耗时，注明单位与样本数 |

### 10.3 阈值敏感性

在验证集上对 `τ_distance × τ_margin` 网格或已记录搜索策略输出 Accuracy、宏召回、FAR、FRR、Coverage、Top-K 和候选数分布；选择规则必须预先声明，例如在给定 FAR 上限下最大化宏召回，但具体上限 `[TBD: 用户与验证数据确定]`。最终测试集只运行冻结阈值，不用测试集反向调参。

### 10.4 性能测量

- 分离解码、预处理、局部特征、BoVW/颜色、PCA/距离、总算法和 HTTP 端到端耗时。
- 记录硬件、操作系统、依赖版本、模型版本、图像尺寸、工作线程、并发和是否冷启动。
- 本地单 worker 只测其设计场景，不推断多 worker QPS。
- 不预设准确率、P50/P95 或 QPS 达标值；实际结果均为 `[TBD: 实测后填写]`。

## 11. 合成评估门禁

`scripts/evaluate.sh` 默认只能使用自造/合成分割和合成模型，并在控制台、JSON、CSV 和报告标题中写入：

> SYNTHETIC_ONLY：合成评估，不代表真实闽南花砖识别效果。

真实参考库映射已提供并导入，但独立新拍摄验证集仍未提供；未经用户后续明确放行前，不设计绕过门禁的真实泛化评估参数。合成评估可验证公式、数据泄漏检查和报告一致性，但不能用于宣传真实准确率。

## 12. 真实参考库训练门禁

真实训练只用显式放行 + 已确认映射，不接受任何“按目录名猜标签”的路径：

1. 调用 `TileRecognizer.build_real` 必须传入 `allow_real=True`，否则抛 `REAL_DATA_MAPPING_REQUIRED`；默认构建入口 `TileRecognizer.build` 仍只接受 `data_origin == synthetic`。
2. 映射 manifest 必须同时通过两道校验：
   - `require_real_mapping_manifest`：非空 `items`，每项含 `sample_id/pattern_id/physical_tile_id/capture_batch_id/split/source/sha256`，且 `isolation.checked` 与 `isolation.passed` 为真；
   - `require_confirmed_real_library_manifest`：`data_origin="real"`、`schema_version="tile-real-mapping/v1"`、`confirmed is True`，并且 `library` 含非空 `path`、64 位十六进制 `sha256`、正整数统计 `stats.patterns/stats.images/stats.bytes`。
3. 数据集 manifest 必须存在、`data_origin="real"` 且 `isolation.passed` 为真；否则抛 `ModelBuildError`（离线错误码 `MODEL_BUILD_FAILED`），拒绝发布残缺模型。
4. 样本资产由受控 `image_loader` 逐张读取：先校验 SHA-256，再解码为 RGB；训练循环不保留全部原图，只保留描述子、尺寸与颜色向量。
5. 真实模型 manifest 固定写入：
   - `data_origin="real"`
   - `synthetic_warning=null`
   - `evaluation_warning="参考库检索演示；查询图已收录，不代表泛化准确率"`
   - `real_mapping`：至少含 `schema_version`、`confirmed`、`library`、`mapping_manifest_hash`（映射 manifest 的规范化 SHA-256）
   - `training`：实际使用样本数与排除项统计
6. 合成 manifest 的 `synthetic_warning`、`evaluation_warning`、`class_labels` 等字段保持原样，不因真实分支改动。
7. 在线 `POST /models/build` 仍不携带已确认映射：即使开启 `real_model_build_enabled`，也返回 `REAL_DATA_MAPPING_REQUIRED`，不伪造映射。真实构建只允许在开发离线脚本（`scripts/import_reference_library.py`）或显式配置下运行。

当前参考库实测统计：`_款清单.csv` 141 款；`_索引.csv` 206 行全部导入（197 张 PNG + 9 张 JPG），共 206 张真实样本（`data_origin=real`），141 款真实图案全部有参考图。PNG 覆盖 133 款，JPG 覆盖 9 款；仅 JPG 的 8 款（084、085、086、120、124、126、159、161）已全部导入，并各自以 JPG 作为参考图。库指纹由全部 206 张图像的 `relative_path + sha256 + byte_size` 规范 JSON 计算，实测 `sha256=353baf70a03a7d02728912463a9a1929a11da80c74c1450e67d004e097ccb8c2`；总字节 196,605,476。款 108 代表图强制为 `款108/108-1-103-00-1.png`（B），`款108/108-1-018-00-0.png`（A）保留为非参考样本。款 087 的参考图仍为 PNG（其 JPG 样本 `reference_image=false`）。

## 13. 参考库检索演示边界

参考图的用途是“检索演示”，不是泛化能力证明：

- 参考样本选择规则（服务端统一实现）：`Sample.deleted_at IS NULL`、`label_status=confirmed`、`training_eligible=true`、`split=train`、存在未删除且 `label_role=primary`、`confirmation_status=confirmed` 的 `SamplePattern`、`Asset.status=active`，且 `Sample.governance_json.reference_image=true`；同图案多张时按 `relative_path` 升序取第一张。
- 候选响应中的 `reference_image_url` 固定为 `/api/v1/patterns/{pattern_id}/reference-image`，不暴露任何存储键或文件系统路径。
- 参考库里已收录查询图，Top-1 与距离只表示“与参考图的检索一致性”，**A 已收录不等于泛化准确率**。不得用参考库分数宣称真实识别准确率，也不得把相似度分数解释为概率。
- 本次实测的 Top5 距离、门控与参考图证据见 13.1；Top-1 不能当作泛化准确率。
- 真实参考库仅使用款号主标签，且 206 张样本全部作为 `split=train`；未建立按实物/批次隔离的 validation/test，因此不报告真实泛化指标，阈值也未在真实验证集标定。

> **2026-11-22 晚更新（当前生效口径）**：切换标准库 `var/db/standard.db`（141 款 / 206 图 / 模型 `real-library-353baf70a03a-20261122T062051-ce06dcb9`）后，原 `validation-grid/v1` 阈值（5.2842 / 3.2013）导致库内 94/206 张同款被误拒（`gate_passed` 仅 112/206），表现为「一张都识别不出来」。全量复算显示 Top-1 检索正确率仍为 1.0，根因是阈值而非检索。按库内自检索重标为 `tau_distance=13.5`、`tau_margin=2.0`、`calibration_version=library-self/v1`：库内 `gate_passed=206/206`，库外 5 张（d₁=14.23–22.03）全部拒识。该标定**仅覆盖库内自检索一致性**，206 条仍全部 `split=train`，不构成泛化评估；库内 max 13.29 与库外 min 14.23 仅差 0.94，边界脆弱，补充真实负样本后必须重标。下节 13.1 保留为切换前的历史实测记录。

> **2026-11-22 晚更新（候选参考图）**：上文「按 `relative_path` 升序取第一张」只适用于图案级参考图接口 `/api/v1/patterns/{pattern_id}/reference-image`。候选响应已改为返回**该款库内最相似样本**：`all_samples_by_pattern()` 取出该款全部未删除样本，在识别器同一投影空间（PCA + OAS 加权马氏）逐张算 d²；查询图 sha256 与库内样本一致时直接记 d²=0（`matched_by=sha256`）。`reference_image_url`/`reference_archive_no`/`reference_site_name` 等改指向该最相似样本，同时返回 `pattern_samples`（该款全部样本与地点）。仅 Top-1 做样本级计算，其余候选只给清单。`nearest_sample`/`pattern_samples` 不进入 `review.v1` 快照。动机：同类多地点款（全库 24 款）原先都显示同一张参考图，易被误读为「识别到别的花砖」；款级标签不变。

### 13.1 本次实测（参考图库检索，不是泛化评估）

本次使用 `var/db/demo.db` 中已发布的 ConfigVersion `synthetic-demo`（sha256 `dd3106624c7633e81d6674d9b8951713d88284fc7b22de74781b3a6fc8f346c7`，`tau_distance=5.284179017282494`、`tau_margin=3.2013456164779717`）训练真实参考库模型：

- 模型版本：`real-library-353baf70a03a-20261119T171219-3c9468b0`；`data_origin=real`；`synthetic_warning=null`；`evaluation_warning="参考库检索演示；查询图已收录，不代表泛化准确率"`；`class_labels` 共 141 个。
- `dataset_manifest_hash=38f50ad6750c52e34e110459e6ca19740425a19dfbeb983767b312a897bb9fb3`；`mapping_manifest_hash=32ae71a45361d12c86272b917e0ab34719d6911ad83dec834b546bc7cc9e5572`。
- 训练使用 206/206 样本，`excluded=0`；主清单 `ModelDatasetItems=206`（当前模型）；全库累计 403 条，其中旧模型占 197 条。
- 旧真实模型 `real-library-f57d7f5f4a91-20261119T163335-2d970445` 已 `is_current=0`（仍为 published）；旧合成模型 `syn-demo-e625fd5d1dec49ff8fd76680a74be72c` 亦非 current，旧合成模型未被伪装为 real。
- 数据库统计：patterns=145（141 个真实款 + 4 个既有合成图案）、samples=206、model_versions=3、assets=223。

查询 A（`款108/108-1-018-00-0.png`，2400×2400，sha256 `2981B536BB26024791A79ED3AF823E8BA0C57B6DE2C1576BAECF863809257549`）由 user1 通过 HTTP `POST /api/v1/tasks` 上传；因内容去重命中既有任务返回 `283e55bc-3d0e-4fd3-bb77-bcd9d989f746`。为使新模型生效，root 对该任务执行 reidentify，生成新 attempt `7c327e2f-83b3-4677-9b20-752812bbbf04`（attempt 状态 `succeeded`，任务状态 `REVIEWING`），使用模型 `real-library-353baf70a03a-20261119T171219-3c9468b0`。Top5 实测：

| 排名 | 款 | 距离 d | margin | gate_passed | 参考文件 | 参考档号 |
|---|---|---|---|---|---|---|
| 1 | 108 | 8.774556004010526 | 14.470573718307024 | false | 108-1-103-00-1.png | 108-1-103-00-1 |
| 2 | 060 | 23.24512972231755 | 1.666098173089825 | false | 060-1-018-01-1.png | 060-1-018-01-1 |
| 3 | 032 | 24.911227895407375 | 1.0137689417665285 | false | 032-1-008-01-1.png | 032-1-008-01-1 |
| 4 | 124 | 25.924996837173904 | 0.529675510204104 | false | 124-1-105-00-1.jpg | 124-1-105-00-1 |
| 5 | 070 | 26.454672347378008 | null | false | 070-1-101-00-1.png | 070-1-101-00-1 |

Top-1 候选的参考样本：`sample_id=a3bce634-b0b8-4890-99db-7287ca7f306f`、`asset_id=6ab81e72-f530-4e19-8142-d7b6ba399037`、档号 `108-1-103-00-1`、原始文件名 `108-1-103-00-1.png`、sha256 `02C2ED8FE8D7EAC954143AED9EDFD201CC3D026B19D0F7BF9D492908FD6D9678`；即 B 图，不是 A。本次款 124（JPG）进入 Top4（d=25.924996837173904），但 Top-1 未变。

参考图接口实测：`GET /api/v1/patterns/{pattern_id}/reference-image` 的款 108 返回 200、`Content-Type: image/png`、`Cache-Control: private, max-age=0, must-revalidate`、`Content-Disposition: inline`，响应体 SHA-256 与 B 文件一致；084、085、086、120、124、126、159、161 均返回 200，`Content-Type: image/jpeg`，各自返回本款 JPG 参考图；087 返回 200、`Content-Type: image/png`（库内该款参考图仍为 PNG）；匿名请求返回 401 `AUTH_REQUIRED`；合成图案 `syn-*` 仍返回 404 `REFERENCE_IMAGE_NOT_FOUND`。

边界：查询 A 已在参考库中，本次验证是“参考图库检索”。Top-1=108 只说明查询图与已收录参考/同类样本的检索一致性，全部候选 `gate_passed=false`；不得据此宣称泛化准确率、准确率或覆盖率。历史任务描述曾记录 Top-1=108、distance≈8.814，前一次真实模型实测为 d≈9.038、第二候选 060 d≈21.785；本次新模型精确值为 Top-1 108 d=8.774556004010526、第二候选 060 d=23.24512972231755，差异来自重新训练，不伪造旧值。

真实模型与合成模型一样，只输出人工复核建议；`evaluation_warning` 必须原样展示。

## 14. 本次范围与证据索引（2026-11-20）

- **真实参考库范围**：映射来自只读《花砖库_编号版_20261119》编号说明书、款清单与索引，已导入 141 款、206 图（197 PNG + 9 JPG）；当前真实模型为 `real-library-353baf70a03a-20261119T171219-3c9468b0`，`data_origin=real`，`synthetic_warning=null`，141 个类标签。
- **检索演示边界**：查询图 A（`款108/108-1-018-00-0.png`）已包含在参考库中；Top-1=108、全部候选 `gate_passed=false` 只表示与已收录参考图的检索一致性，**不是独立新拍摄泛化准确率**。数据库参考图 B（`108-1-103-00-1.png`）不是查询图 A。
- **合成范围**：bootstrap 合成模型仅含 4 个几何已知类，`data_origin=synthetic`；合成 Accuracy/FAR/TopK 结果见测试报告 §3.3，只用于链路验证，不得写成真实效果。
- **“三维化”范围**：仅指二维四点透视校正（单应 + warp），不是三维重建；不包含点云、深度估计、自动补全或多花自动分割。
- **证据索引**：
  - 合成评估与阈值、耗时：[`docs/test-report.md`](test-report.md) §3.3；
  - 真实参考库检索、参考图接口与查询 A：[`docs/test-report.md`](test-report.md) §3.4、§10；[`docs/api.md`](api.md) §3.2、§3.5；
  - 最小闭环与发布包：[`docs/minimal-demo-report.md`](minimal-demo-report.md)；
  - 待补独立验证集与非目标：[`docs/requirements.md`](requirements.md) §11.6、§11.7。
- 本次文档更新未重新训练模型、未重跑参考库检索、未建立独立新拍摄验证集；不得把上文实测改写为本次新结果。
## 15. 属性检索、三态判定与配色三态（2026-11-26，P0）

### 15.1 定位

本节能力用于**人工检索与分流**，不参与模型训练，也不改变既有距离与阈值。所有输出必须按「候选/建议」表述，不得写成识别率或泛化准确率。

### 15.2 属性表

- 粒度：本库 pattern code（`款-色`，如 `008-1`），共 173 条。
- 结构属性（`sym`、`entropy`、`energy`、`center_edge`、`border`、`border_pct`、`complexity`）按款号从交付包 `index/attributes.json` 继承。
- 配色属性（`colors`、`swatch`）**不继承**，用本库每个 pattern 的首张参考样本重新提取：方形居中裁切 → RGB → 最近色名（`algorithms/palette.py`），色卡用 PIL `MEDIANCUT` 量化（确定性，最多 5 色）。因此 `008-1`（橙/黑）与 `008-2`（黑/橙）、`029-1`（橙/米）与 `029-2`（红/米）可区分。
- 题材标签来自交付包 `data/attributes_extra.json`（150 款），按款号挂到该款所有配色上。

### 15.3 文字检索打分

1. 词表扩展：颜色词、题材词、几何词（对称、回纹等）、布局词（边框、满铺等）；题材词若本库未标注，则用 `MOTIF_PROXY` 代理成颜色/几何/布局近似项，并在结果中标注 `fallback`。
2. 打分：颜色 3.0、题材 4.0、布局 1.5、几何 0.6；按**概念覆盖率**归一化，避免命中越多词分数越高的偏差。
3. 输出包含 `score`、`reason`（中文）、`colors`、`swatch`、`thumb_url`、`tags`、`n_matched` 与 `note`；`score` 不是概率。

### 15.4 三态判定

在既有二值 gate 之上增加展示层三态，不改变 `DB_HIT` / `DB_MISS` 的存储语义：

| 状态 | 条件 |
|---|---|
| `match` | Top-1 `gate_passed=true` 且对应 pattern 为 `active`、未删除 |
| `candidate` | Top-1 未命中，但 `distance ≤ 1.5 × tau_distance`；或距离在阈值内但 margin 不足、未过门控、图案不可展示 |
| `novel` | 无候选，或 `distance > 1.5 × tau_distance` |

- 边界值来自 `var/library_v2/calibration.json`：`tau_distance=13.308135`、`tau_margin=2.0`（`library-self/v2`，库内自检索标定）；库外探针最小 d1≈20.42≈1.53×τ，故取 1.5 倍时候补上限≈19.96，不会把已知库外样本直接列为候选。
- 中文理由会明确区分「高于阈值但低于候补边界」「在阈值内但 margin 不足」「在阈值内但未过质量/配色门控」「在阈值内但图案不可展示」等情形。

### 15.5 配色三态

- `single`：该款在库内只有 1 个配色（或查不到其它配色记录）。
- `same`：候选内同款至少出现 2 个配色，且颜色相似度最大差 ≥ 0.05，倾向得分更高的配色。
- `uncertain`：差值 < 0.05，或候选内只出现 1 个配色，需人工确认。
- 颜色相似度只作为倾向提示，不作为最终配色结论。