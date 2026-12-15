# 清洗层 HTTP 服务 · 接口契约 v0.1

> 2026-11-09｜实现：`service/server.py`
> 调用方：主 Agent / AgentArts 工作流（HTTP 节点）
> 依赖：Python 3.12 + numpy + Pillow（无 OpenCV、无 torch）

---

## 0. 定位

服务只做**几何与图像**：透视图、裁切、边条检查、多格切分、浅分组。
**语义判断由调用方的 VLM 做**：哪条是砖缝、哪块是完整砖、哪块砖纹样不同。
两边通过下面这几个端点组成一个「看图 → 出图 → 复查 → 调整」的循环。

```
① POST /v1/propose   单砖特写：先拿候选框 + preview（砖占满画面时可直接用）
② POST /v1/prepare   候选都不对：拿 ruler.jpg（带像素刻度）读坐标
③ POST /v1/seams     铺面：横贯画面的细线候选 → 拿 suggested 三条 + overlay（防把图案白带当砖缝）
④ 角点/缝位不准时 POST /v1/zoom 到局部 2x 再读
⑤ POST /v1/clean     粗四角 → 服务自试内收档 → 一张成品 + 处理说明（主 Agent 推荐入口）
   或 POST /v1/rectify 需要逐档控制时用
⑥ VLM 看 preview/edges 判断砖边是否贴合 → 不贴合就改四角/换 inset 再来
⑦ 铺面：以 seams 候选为起点描砖缝 → POST /v1/grid → 拿每格图 + 分组 + overlay
```

### 0.1 人工检查前端（review-only）

| 端点 | 用途 |
|---|---|
| `GET /review` | 拖图 + 逐步检查页面（输入 → VLM → 缝/格网 → 格子 cut → 分组 → 代表） |
| `POST /v1/vlm/classify` | **review-only**：scene / tile_count / cleanable；需要 `HZ_VLM_*` |
| `POST /v1/vlm/seeds` | **review-only**：一组目标砖 center/bbox；需要 `HZ_VLM_*` |

- `HZ_VLM_BASE/KEY/MODEL` 未配置 → **400 `needs_vlm`**，不静默跳过；
- 这两个端点只服务人工检查，不参与生产交付；
- 原图上传，不使用人工标注/真值。

**为什么先看 seams**：831 的翻车就是把砖面上的白色图案带当成了砖缝，切出 2:1 的假砖。`/v1/seams` 按“横贯画面的细线响应”排序，831 上建议值正好是真缝 x=242/1490/2732、y=290/1570/2802；图案线分数明显更低。候选仍要用 `zoom` 看物理形态确认。

**为什么必须两阶段变焦**：调研结论是 VLM 的角点定位只可靠到「视野的 1%」量级。3000px 全图直接读 ≈ ±30px，超出几何层能吸收的范围；裁到 600px 再放大 2x 读 ≈ ±6px。所以 `prepare` 只用来粗定位，`zoom` 用来读准角点。

每次请求都从原图重算，不在上一轮产物上二次加工。

---

## 1. 运行

```powershell
$py = "C:\Users\Admin（无密码）\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
& $py "D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\service\server.py"
# 默认 http://127.0.0.1:8765
```

环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `HZ_HOST` | 127.0.0.1 | 监听地址（部署时改 0.0.0.0） |
| `HZ_PORT` | 8765 | 端口 |
| `HZ_DATA` | `<项目>/data` | 产物目录 |
| `HZ_API_KEY` | 空 | 非空时要求 `X-API-Key` 头 |

传输：`multipart/form-data`（推荐）或 `application/json`（`image_base64` + 其他字段）。
图片字段名统一为 `image`。

---

## 2. 端点

### GET /health

```json
{"ok": true, "version": "0.1.0", "service": "hz-clean"}
```

### POST /v1/propose

单砖特写的第一阶段辅助：返回多个粗候选框（2%–25% 内缩、60/70/80/90% 等比、中心方框），每个都做过 `snap` + 边缘支撑/残留打分，并给一张画了所有候选的 `preview_url`。

请求字段：`image`（必填）。
响应：`candidates[]`（`name` / `quad` / `edge_support` / `residue` / `score` / `framing_complete` / `missing_sides`）、`preview_url`。

用途：砖占满画面时 VLM 可直接选一个候选（1081 最佳候选与人工框 IoU 0.961）；砖内缩/带外框时 VLM 在 preview 上调整（887 最佳候选只有 0.702）。**不替代 VLM 的语义判断**，只省掉“读尺子坐标”。

### POST /v1/prepare

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 原图 |

返回：

```json
{
  "ok": true, "job": "20261109-221732-353735",
  "width": 3072, "height": 3072,
  "image_url": "/files/<job>/input.jpg",
  "ruler_url": "/files/<job>/ruler.jpg",
  "grid_url": "/files/<job>/grid.jpg",
  "grid_fine_url": "/files/<job>/grid_fine.jpg",
  "hint": "ruler 读像素坐标；grid 是 5% 网格，grid_fine 是 2% 网格……"
}
```

`ruler.jpg` 是原图缩到 1600 长边、四边带像素刻度 + 淡网格的参考图；刻度数值就是**原图像素坐标**。

`grid.jpg` 是 5% 归一化网格（线间隔 0.05，标签 0.1）；`grid_fine.jpg` 是 2% 网格（线间隔 0.02，标签 0.1）。实测 DeepSeek flash 用 5% grid 在 857/888/861 上 3/3 `snap≥0.90`；用 2% grid 在 836/838/839 上 raw≈0.998、snap≈0.97（注意这几张读数不是盲测，见 docs/16）。

### POST /v1/seams

砖缝候选：按“横贯画面的细线响应”找竖向/横向线，排除画幅边框。

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 原图 |
| min_distance | 否 | 候选最小间距（原图像素），默认 80 |
| max_lines | 否 | 每轴最多几条，默认 12 |
| work | 否 | 内部工作分辨率，默认 1536 |
| method | 否 | `ridge`（默认，匹配滤波）/ `tophat`（顶帽+黑帽，831 类墙面候选更少更快；190612 上会漏 x=904/2442，勿作默认） |

返回：

```json
{
  "ok": true,
  "vertical":   [{"label":"V2","coord":242.0,"score":0.596}, {"label":"V5","coord":1490.0,"score":1.0}],
  "horizontal": [{"label":"H2","coord":290.0,"score":0.495}, {"label":"H5","coord":1570.0,"score":0.506}],
  "borders": [{"label":"V1","coord":8.0,"score":0.957}],
  "suggested": {"x": [1490.0, 2732.0, 242.0], "y": [2802.0, 1570.0, 290.0]},
  "overlay_url": "/files/<job>/seams.jpg"
}
```

- `suggested` 是每轴分数最高的 3 条（已排除边框），831 上正好是真缝。
- **候选不是结论**：图案白带也会进候选，必须用 `/v1/zoom` 看线的物理形态（凹槽/白水泥/阴影）再定。
- 该端点假设砖缝大致横平竖直；强透视时单条投影峰会变宽，需要先粗矫正或分带检测（当前未做）。

### POST /v1/zoom

第二阶段变焦：裁一块 ROI、放大、画细刻度，让 VLM 把角点读准。

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 原图 |
| box | 是 | `x0,y0,x1,y1`，原图像素坐标 |
| scale | 否 | 放大倍数，默认 2，上限 4 |
| step | 否 | 网格间距（原图像素），默认 50 |
| max_side | 否 | 输出长边上限，默认 1400 |

返回 `image_url`，网格标签是原图坐标。建议按角点各裁一块 400–700px 的 ROI，读到的坐标直接回填 `rectify`。

### POST /v1/clean

**主 Agent 的推荐入口**：给粗四角（或砖缝线），服务自己试几档内收、挑最好的一档，返回一张可交付的图 + 处理说明。

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 原图 |
| quad | 二选一 | 四角 TL,TR,BR,BL（砖面内边附近即可） |
| lines | 二选一 | 砖缝线 JSON；有 lines 时转 `/v1/grid` |
| mode | 否 | `auto`（默认，按四边宽高比：0.92–1.08 → A，否则 B）/ `A` / `B` |
| size | 否 | 目标长边，默认 1024 |
| ratio | 否 | B 类比例覆盖 |
| tier | 否 | `full`（默认，试 0/8/16/24/32 内收）/ `light`（只试 0） |
| ssaa | 否 | 超采样倍数；默认按 `native/out` 自动（≥1.15 用 2），只对最终选中的 inset 生效 |

行为：

- 有 `quad`：逐档内收 → 算边缘带差异 → 取「最小且接近最低差异」的一档（不是无脑取最大内收，避免裁掉砖面）。
- 有 `lines`：直接转 `/v1/grid`，返回格子 + 分组。
- 都没有：返回 `status=needs_geometry`，并附带 `prepare`（ruler）与 `seams`（候选线）结果，让调用方先定位。

返回节选：

```json
{
  "ok": true, "status": "ok",            // ok / partial / needs_geometry
  "width": 1024, "height": 1024, "aspect": 1.0, "upscaled": false,
  "chosen_inset": 16,
  "attempts": [{"inset":0,"residue":0.0495},{"inset":8,"residue":0.0358},
               {"inset":16,"residue":0.0173},{"inset":24,"residue":0.0217}],
  "review": {"ratio_ok": true, "edge_support_mean": 0.729,
             "border_residue_mean": 0.0173, "framing_complete": true,
             "missing_sides": [], "needs_review": false},
  "image_url": "/files/<job>/brick.png",
  "preview_url": "/files/<job>/preview.jpg",
  "edges_url": "/files/<job>/edges.jpg",
  "notes": ["A 类比例 1:1 达标", "长边 ≥1024 且未插值放大", "边缘带差异低，砖边基本贴合；破损/缺釉不补"]
}
```

- `status=partial`：已交付最好一张，但 `review.needs_review=true`，处理说明里标了未达标项。主 Agent 可决定重来或继续。
- `framing_complete` / `missing_sides`：四角贴到画幅边即判缺边（按 **coarse quad** 判，inset 不能把缺边藏掉）；缺边时 `status=partial`，`notes` 写“砖被画幅裁掉（哪几边）”，按需求 §6 仍交付可见部分。
- `attempts` 是完整的策略记录，落盘 `job.json`，可复盘（需求 §7）。

### POST /v1/rectify

单块砖：四角 → 透视校正 → A/B 类产物。

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 原图 |
| quad | 是 | 四角，顺序 TL,TR,BR,BL。`"x1,y1,...,x4,y4"` 或 4 个 `[x,y]` |
| mode | 否 | `auto`（默认，按四边宽高比：0.92–1.08 → A，否则 B）/ `A`（1:1）/ `B`（保持比例） |
| size | 否 | 目标长边，默认 1024；源图不足时**不插值放大**，输出用原生尺寸 |
| ratio | 否 | B 类宽高比覆盖（不传则按四边长度估） |
| inset | 否 | 四角整体向内收的像素数（用于从砖缝收到砖面内边） |
| refine | 否 | `1` 时做边缘精修（默认 0）。**低对比砖缝上实测会漂 15–24px，默认关闭** |
| refine_radius | 否 | 精修搜索半径，默认 10px |
| ssaa | 否 | 超采样倍数；默认按 `native/out` 自动（≥1.15 用 2） |

返回（含处理说明）：

```json
{
  "ok": true, "job": "...", "mode": "A",
  "image_url": "/files/<job>/brick.png",
  "preview_url": "/files/<job>/preview.jpg",
  "edges_url": "/files/<job>/edges.jpg",
  "width": 1024, "height": 1024,
  "aspect": 1.0,
  "upscaled": false,
  "quad": [[759.46,824.46],[2674.71,824.62],[2674.37,2602.72],[759.47,2602.56]],
  "quad_stats": {"sides":[...], "angles":[...], "max_angle_dev":0.01},
  "border_residue": {"top":0.0177,"bottom":0.0264,"left":0.0123,"right":0.0221,"mean":0.0196},
  "review": {"ratio_ok": true, "edge_support": [0.62,0.58,0.61,0.55],
             "edge_support_mean": 0.59, "border_residue_mean": 0.0196,
             "needs_review": false},
  "retry_hint": "",
  "notes": ["A 类比例 1:1 达标", "长边 ≥1024 且非插值放大", "边缘带差异低，砖边基本贴合；破损/缺釉不补，按直边交付"]
}
```

- `review`：验收结论。`needs_review=true` 时不要直接交付，按 `retry_hint` 再来一轮。
- `needs_review` 看：比例是否达标、是否放大、边缘带差异是否 >0.025、`edge_support` 是否 <0.10（暂定）。0.10 是 2026-11-09 校准值：正确低对比砖 0.177/0.229 放行，明显偏框 0.033 拦下；仍需更多样本校准。
- `edge_support`：四条边落在真实梯度上的比例（0–1），只作提示；低对比/浮雕砖的正确框也可能很低。
- `retry_hint`：给 VLM 的下一步动作（加 inset / zoom 重读 / 关掉 refine）。

- `preview_url`：左原图带框、右校正结果，供 VLM 一次看完。
- `edges_url`：四条边展开成「外→内」条带，红线上方是框外、下方是框内；用来判断砖缝/白水泥是否还在框里。
- `border_residue`：外圈 4px 与内圈 4px 的平均色差（0–1）。经验上 >0.02 就有残留，建议加 `inset`。
- `notes`：按需求 §4.2 / §6 生成的处理说明；不达标项在这里。

### POST /v1/grid

铺面：一组砖缝线 → 交点网格 → 每格裁切 → 浅分组。

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 原图 |
| lines | 是 | JSON 字符串或对象：`{"lines":[{"p1":[x,y],"p2":[x,y],"label":"V1"}, ...]}`。落在画幅边上的真实砖缝（面板边）加 `"kind":"seam"`，否则会被当成裁切线 |
| mode | 否 | `auto`（默认，按格子宽高比选 A/B）/ `A` / `B` |
| size | 否 | 每格目标长边，默认 1024 |
| block | 否 | 按 N×N 大图案块聚合分组；`2` 表示“4 个旋转 = 1 种纹样”。默认 1（逐格分组） |

返回：

```json
{
  "ok": true, "n_v": 5, "n_h": 5, "n_cells": 16, "block": 1,
  "n_complete": 4, "n_partial": 12, "scene_mode": "wall",
  "cells": [{"i":1,"j":1,"mode":"A","size":[1024,1024],"aspect":0.975,
             "framing_complete":true,"border_sides":[],"cut_ratio":0.0,
             "frame_margin_px":1180.0,
             "quad":[[...]],"url":"/files/<job>/cells/cell_i01_j01.png"}],
  "selected": [{"i":2,"j":2,"group":0,"bbox":[...],"center":[2111,2186],"score":0.7876}],
  "framing_incomplete": [{"i":0,"j":0,"bbox":[0,0,242,290],"center":[121,145],
                          "border_sides":["top","left"],"cut_ratio":0.955,
                          "frame_margin_px":0.0,
                          "same_pattern":false,"match_score":0.6389,
                          "matched_complete":[2,2],"match_status":"unmatched"}],
  "match_summary": {"n_same":2,"n_unmatched":10,"threshold":0.72,
                    "note":"unmatched 只表示没匹配上，不等于不同纹样"},
  "partial_cells": ["(alias of framing_incomplete)"],
  "contact_url": "/files/<job>/contact.jpg",
  "n_kinds": 1,
  "groups": [{"group":0,"count":4,"cells":[{"i":1,"j":1}],
              "representative":"...","bbox":[242,290,2732,2802],"center":[1488.5,1558.0]}],
  "overlay_url": "/files/<job>/groups/groups_overlay.png",
  "group_contact_url": "/files/<job>/groups/groups_contact.png",
  "group_note": "分组是旋转/镜像不变的浅分组……"
}
```

- `framing_complete`：**被画幅完整拍到**。判据是四条边都是真实砖缝、四角在画幅内且有安全余量、四边至少 90% 在画幅内；不是“在不在铺面边缘”。
- `border_sides` / `cut_ratio` / `frame_margin_px`：哪几条边是画幅边界、估计被裁掉多少、角到画幅的最近距离。
- **分组和交付只用完整砖**；`framing_incomplete` 只报位置与裁掉比例，不参与聚类（831 上 12 个残缺砖的纹样与中心砖相同，不应算新纹样）。
- `same_pattern` / `match_score` / `matched_complete`：用完整砖当模板、对残缺块可见区域做旋转/镜像+平移匹配的证据。`same_pattern=true` 才能说“与某完整砖同纹样”；`unmatched` **不等于不同纹样**——可能只是画面里没有该纹样的完整实例（无模板可比）。详见 `07_残缺砖匹配设计.md`。
- `selected`：按 `0.5×中心度 + 0.3×面积 + 0.2×清晰度` 排序的交付列表；`scene_mode` = `wall`（≥2 块完整）/ `single`（1 块）/ `none`（没有完整砖，取残缺最少的一格，`best_effort=true`）。
- `mode=auto`：宽高比在 0.92–1.08 内按 A 类方化，否则按 B 类保持比例（长条砖不会被压扁）。
- `block=2`：先把每 2×2 格拼成一张“块图”，再对块图分组，最后把组映射回格。这样既合并块内的 4 个旋转，也能跨块合并同一种砖。适用案例是 831（4 块真实砖 = 1 种）；190612 只有 1 块完整 quarter，不是它的用例。合成验证：两块同种 → 1 组（8 格），两块不同种 → 2 组（4+4）。逐格相似度仍保留在 `similarity` 里供排查。
- 分组只回答「有几种、各在什么位置」，不回答「是哪一款」。相似度按 8 种二面体变换取最大（方砖）或 4 种（长条砖只允许 0/180 + 镜像），颜色只占 12% 权重。
- `overlay_url` 把 group 编号画回原图（残缺砖画灰框），供 VLM/人工复核。

### POST /v1/wall

铺面一次调用：`grid` 的格子/分组 → 每组选一块代表砖 → 直接出图。

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 原图 |
| lines | 否 | 砖缝 JSON；省略则自动跑 `/v1/seams` 并做 1D 格网拟合。拟合失败返回 **400 needs lines**，不静默给错结果 |
| allow_auto_fallback | 否 | `1` 时拟合失败退回低置信 `suggested` 三条（默认 0，不建议） |
| snap | 否 | 每格吸附半径基准，默认 12；按边缘支撑自适应到 20/30px |
| pad | 否 | 输出外扩比例（每边边长），默认 0；>0.05 直接判 over_margin，不交付 |
| size | 否 | 代表砖长边，默认 1024 |
| block | 否 | 同 `/v1/grid`，默认 1 |

返回：

```json
{
  "ok": true, "branch": "wall", "X": 1,
  "n_groups": 1, "n_complete": 4, "n_partial": 12,
  "representatives": [{
    "pattern_id": 0, "cell": {"i": 1, "j": 1},
    "quad": [[242,290],[1490,290],[1490,1570],[242,1570]],
    "crop_quad": [[242,290],[1490,290],[1490,1570],[242,1570]],
    "cut": {"status": "complete", "inward_cut": 0.0, "outward_margin": 0.0,
            "visible_frac": 1.0, "ok": true},
    "image_url": "/files/<job>/pattern_0.png",
    "score": 0.7876, "group_size": 4, "mode": "A",
    "rotation_deg": 0, "rotation_status": "tbd"
  }],
  "groups": [{"pattern_id": 0, "cells": [[1,1],[1,2],[2,1],[2,2]]}]
}
```

- **X = 不同纹样组数**，不是完整砖数；每组只出一张 `pattern_<id>.png`；
- 代表选择：组内完整砖按 `0.5×中心度 + 0.3×面积 + 0.2×清晰度` 取最高；
- 代表图同样走透视校正 + SSAA2；
- **切边策略**：`inward_cut` 必须为 0（不许切进砖面）；`outward_margin ≤ 0.05` 允许；`>0.05` 判 `over_margin`，整批无完整砖时返回 **400 no complete tile**；
- 旋转方向暂未统一，`rotation_status="tbd"`，等纹样知识库定标准朝向；
- 831 实测：4 块完整 = 1 种，输出 1 张 1024²。

### POST /v1/precrop

分支 B：图本身就是一块砖的裁剪图（厦门 03/04/05 这类），直接整图归一化，不找框。

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 预裁图 |
| inset | 否 | 从四边内收的像素，用来去掉红框/砖缝，默认 0 |
| size | 否 | 长边，默认 1024 |

返回：

```json
{
  "ok": true, "branch": "precrop", "X": 1,
  "representatives": [{
    "pattern_id": 0, "quad": [[0,0],[1843,0],[1843,2730],[0,2730]],
    "image_url": "/files/<job>/pattern_0.png",
    "mode": "B", "rotation_deg": 0, "rotation_status": "tbd"
  }],
  "input_size": [1844, 2731]
}
```

- 按整图宽高比自动选 A/B；长条不会被强行方形化；
- 04 实测：1024×461，shift 1.0；
- 红框边缘可用 `inset` 内收；自动判断“这是预裁图”尚未实现，由调用方选分支。

### POST /v1/region

分支 C：给一个粗区域（不是精确单砖框），在区域内跑 `wall`，代表砖四角映射回原图。

| 字段 | 必填 | 说明 |
|---|---|---|
| image | 是 | 原图 |
| region | 是 | `"x0,y0,x1,y1"`（bbox）或 8 个数（四边形） |
| lines | 否 | 相对**裁剪后区域**的砖缝 JSON；省略则区域内部自动格网（可能 400 needs lines） |
| size | 否 | 代表砖长边，默认 1024 |

返回：

```json
{
  "ok": true, "branch": "region",
  "region": [150,200,2820,2880], "X": 1,
  "representatives": [{
    "pattern_id": 0,
    "quad": [[1490,1570],[2732,1570],[2732,2802],[1490,2802]],
    "image_url": "/files/<job>/pattern_0.png"
  }],
  "n_groups": 1, "n_complete": 4
}
```

- `quad` 已加回区域偏移，是**原图坐标**；
- 831 区域实测：X=1、4 完整；
- 区域很小或线不够时返回 400，不硬跑。

### GET /files/&lt;job&gt;/&lt;name&gt;

取产物图（`brick.png` / `preview.jpg` / `edges.jpg` / `contact.jpg` / `groups/...`）。
服务不主动清理，演示时定期清 `data/`。

---

## 3. 处理说明字段（对齐需求 §4.2）

| 字段 | 含义 |
|---|---|
| `quad` / `quad_stats` | 实际使用的四边形、四边长度、四角、最大角偏差 |
| `upscaled` | 是否插值放大（恒为 false；源图不足时输出原生尺寸） |
| `border_residue` | 砖边贴合程度的量化（越低越好） |
| `notes` | 人可读的达标/未达标项，不面向游客 |
| `job.json` | 每次请求的完整参数与结果，落盘可追溯（需求 §7） |

---

## 4. 已知边界

- **砖面内边由调用方给**：VLM 在 ruler 上点四角，服务只做几何；自动找内边在低对比砖缝上不可靠，未作为默认能力。
- **破损/缺釉**：按直边处理，服务不做任何修补；缺图案不补、不记成错误，只在 `border_residue`/`notes` 里体现。
- **长边 <1024**：不放大，`notes` 记未达标（需求 §4.1 的尺寸要求做不到就是做不到）。
- **分组阈值未用真实配对集标定**：当前 0.78，属于工程初值；输出里带相似度矩阵与 overlay，供复核。
- **`/v1/seams` 适用于有重复网格的铺面**：单砖特写（如 887）里图案边可能比砖缝更强，`suggested` 会混入图案线；单砖请直接用 `prepare` + `zoom` 给四角。
- **边缘砖只报位置**：`partial_cells` 不参与分组；被画幅裁掉一半的砖做整砖相似度不可靠。若边缘砖是另一种纹样，需要额外匹配或人工/VLM 确认。
- **`/v1/clean` 的自动选档只看边缘带差异**：指标是代理量，不能替代 VLM 看 `preview`/`edges`；`status=partial` 时应人工/VLM 复核。
- **`edge_support` 会误报**：低对比灰缝/浮雕砖上，正确框也可能只有 0.18–0.23（1081、191107 实测），`status` 因此给 `partial`，但目视合格。它只能当提示，不能当完整性判据。
