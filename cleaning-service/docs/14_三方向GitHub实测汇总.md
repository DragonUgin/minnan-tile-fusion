# 三方向 GitHub 实测汇总（透视 / 去背景 / 砖缝）

> 2026-11-10｜按用户要求：三个方向分别派子智能体到 GitHub **真实下载、安装、在真实图上跑**，不要求全部复用；只吸收真跑通且有指标的思路。
> 本文件随三个方向返回逐步补齐；未跑完的写“进行中”，不预写结论。

---

## 1. 去背景（已完成）

**结论：不值得引入；几何裁切足够。**

| 样本 | 几何裁切（现有 `/v1/clean`） | 最好的分割 | 分割的问题 |
|---|---|---|---|
| 887 单砖 | inset 16，残留 **1.73%**，3.05s | SAM 粗框 IoU 0.823 | 砖面 24% 孔洞；rembg u2net/isnet IoU 0.389/0.291，砖面 39%/58% 被透明 |
| 191050 长条砖 | inset 24，残留 **2.55%**，2.05s | SAM 人工框 IoU **0.967**（边缘 10–14px） | 需要 box prompt；u2net 左右各溢墙 ≥79px，isnet 溢 30–52px |
| 831 铺面 | 走 `/v1/grid` | 无 | u2net 只选中央菱形 2.25%；isnet 碎 4 块；SAM 全图框=99.94% 全图 |

关键否定证据（887）：u2net mask 占全图 60%（3 块砖），砖面采样 α=0.61、右/上内边带只保留 0.23/0.43；SAM 用人工框 prompt 只分出金色网格+蓝卷草（R 0.322）。**同时“留邻居 + 咬砖面”，与需求相反。**

- 真跑通：rembg 2.0.87（u2net/isnet-general-use，onnxruntime CPU，0.5–1.2s/张）；SAM vit_b（transformers box prompt，6–7s/张）。
- 只读未跑：backgroundremover（同 U²-Net 权重）、carvekit（维护停滞）、SAM2、U-2-Net 原仓。
- 产物：`out/research/background/report.md`、`metrics.json`、`compare_887.png`、`compare_191050.png`、`rembg/`、`sam/`；脚本在 `third_party/background/`。
- 环境副作用：rembg[cpu] 装进项目 `.venv`（+约 220MiB）；权重 `%USERPROFILE%\.rembg\models\`（u2net 176MB、isnet 179MB，MD5 校验通过）。服务本身仍不依赖这些。

**可借鉴的点**：不是换分割模型，而是**逐边自适应内收**——用颜色/梯度统计决定每条边收多少，替代现在的统一 inset。候选（待评估，不直接改核心）。

---

## 2. 透视矫正（已完成）

**结论：现有几何是对的；值得借鉴“可选 cv2 快速后端 + 降采样 SSAA2”，不建议整体换 kornia/skimage，不要用 cubic/Lanczos。**

- 真跑通：OpenCV 5.0（linear/cubic/lanczos/SSAA2/SSAA4）、kornia 0.9（bilinear/bicubic）、scikit-image 0.26（order1/3）、imutils 0.5.4、page-dewarp 0.3.4；3 张 3072² 真实图 + 190612 补充，共 11 个变体。
- `hz.warp_quad` 与 cv2/kornia/skimage 几何一致（逐像素 max Δ=1/255，无半像素偏移）。
- 速度：hz 440–519ms vs cv2 10–15ms（30–45×）。
- 画质短板在降采样：887 原生 1966→1024 直接双线性有摩尔纹；**SSAA2（37ms）PSNR 36.9→46.2dB、SSIM 0.9910→0.9986**。
- cubic/Lanczos 硬边过冲 +22~+25/255（≈9%），SSIM 反而下降，是“假锐”。
- page-dewarp 跑通但把砖缝当文字行，输出二值 1504×1872、无四角 API，不可用。
- 已落地：`hz.warp_quad(..., ssaa=2)` + `tile --ssaa`；`/v1/clean` 在 `native/out ≥1.15` 时自动 SSAA2，且只对最终选中的 inset 付 4× 代价。887 实测 `ssaa=2`、4.26s、residue 0.017（原 3.05s/0.0173）。
- 未落地（可选）：cv2 快速后端。注意中文路径 `cv2.imread/imwrite` 会失败，必须走 PIL；cv2 5.0 不支持 `INTER_LINEAR_EXACT`。
- 产物：`out/research/perspective/report.md`、`metrics.json`、`summary_key.jpg`；代码 `third_party/perspective/`。

---

## 3. 砖缝/边界识别（已完成）

**结论：831 baseline 已够用；顶帽法更快更干净；191050 暴露了 `/v1/seams` 的边框剔除 bug（已修）；887 印花浮雕线仍是硬骨头；190612 的真实缝距是 ~1538px，不是 1000px。**

- 真跑通 5 方法 × 4 图：`/v1/seams` baseline、顶帽/黑帽投影、LSD+投票、HoughLinesP、FastLineDetector、消失点 repo。
- 831：baseline 3/3+3/3、0px；顶帽法同样 3/3、**只出 3 条候选、0 假峰、96ms**（baseline 10+10、516ms）。
- 190612：没有任何方法把中心 1536 报成缝；实测真缝 **x≈904/2442、y≈1224/2760（间距≈1538）**。
- 887：所有几何方法都被印花浮雕线 x≈700 骗；砖边 2705 只能排 2–3 名；颜色能分蓝框但分不开浮雕线。
- 191050：baseline 全错，根因是 `split()` 把“距画幅 2% 以内”当边框删掉，而最强线正是左右砖边；**已改为“距画幅 ≤3px 才算边框”**。
- 顶帽法建议：把 ridge 响应换成 `max(tophat, blackhat)`（13×1 核@1536），候选 10→3、假峰 7→0、516→96ms，831/190612 召回不降。**已在本层端口实现为 `method=tophat`**，但实测有差异：
  - 831：3 候选，x=1490/2740/236（误差 0/8/6），y=1572/2804/288（2/2/2），0.89s —— 达到子智能体结论；
  - 190612：只中 y=2760/1212，**漏掉 x=904/2442**（ridge 能中）→ 不能全面替代 ridge。
  - 结论：**默认仍用 ridge；`method=tophat` 作为 831 类墙面的可选快速档**，不把“召回不降”当成普遍结论。
- 产物：`out/research/seams/report.md`、`results.json`、各方法可视化；代码 `third_party/seams/`。

### 3.1 190612 的重新判读（重要）

按实测缝距 ~1538px，190612 不是“4 个 1000px 的 quarter”，也不是“整张图一块砖”：

- 可见的完整砖只有 **一块**：`[904,1224,2442,2760]`（≈1538×1536）；
- 用该 quad 走 `/v1/clean`：`ok / 1024×1024 / ssaa=2 / residue 0.0236 / framing_complete=true`；
- 输出是四叶纹的一个 quarter（一片花瓣 + 一段蓝卷草），与“1 种砖的 4 个旋转”一致；
- 之前按 x=904/1904、y=224/1224/2224 切 4 格，间距 1000 是错的，所以怎么切都“裁切错误”。

> **用户已确认**：`[904,1224,2442,2760]` 这块 quarter（一片花瓣 + 一段蓝卷草）就是“一块完整的砖”。定案：190612 可见完整砖 1 块，4 个 quarter 旋转拼成四叶纹；砖框 overlay `out/190612_tile_overlay.jpg`，成品 `data/20261110-110223-2aafcf/brick.png`。

---

## 4. 汇总原则

- 只把“真跑通 + 有指标 + 能在本机复现”的写进结论；
- 只读 README 的候选标注“只读未跑”，不当成证据；
- 换方案前先有调研与对照，不直接改核心；
- 任何引入都要过 license/依赖体积/安全评估。
