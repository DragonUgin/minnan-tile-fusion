# 阶段 1 定位提示词（版本化）

这些文件是 `client/vlm_locate.py` 的提示词来源；代码里的同名常量只是**文件缺失时的兜底**。
改这里不需要改代码，但改完要跑一次单张 `887` 和 `py_compile`。

| 文件 | 用途 | 默认 |
|---|---|---|
| `v4_normal.txt` | 通用：只选完整砖、含边框、长条不要截半、0–1 坐标 | ✅ 第 1 个候选 |
| `v4_border.txt` | 强调“整块砖含边框/角花/三角边饰，不要只框中央主花” | ✅ 第 2 个候选 |
| `v4_long.txt` | 强调“长条砖长边可能贯穿画面，必须框到两端砖缝” | ✅ 第 3 个候选 |
| `v3_grid.txt` | 配 2% 网格图（0–1 坐标） | 仅当 `HZ_VLM_INPUT=grid_fine` |
| `v1_ruler_pixels.txt` | 配像素尺图（像素坐标） | 兜底/人工联调 |
| `v4_fullframe_experimental.txt` | “整图就是一块砖”的预裁图场景 | 实验，未默认 |

## 使用规则

- 默认：`HZ_VLM_INPUT=original`，3 个候选依次用 `v4_normal` / `v4_border` / `v4_long`；
- 显式要网格：`HZ_VLM_INPUT=grid_fine`，所有候选都用 `v3_grid`；
- `v4_fullframe_experimental` 尚未接入，因为厦门预裁图实测仍被模型框成局部（见 docs/16 §10.4）。

## 写作约束

- 必须保留“只输出 JSON”和 `{"quad":...}` 格式句，否则解析会失败；
- 不要加 Markdown 代码围栏；
- 坐标约定必须与代码一致：默认 0–1；只有 `v1_ruler_pixels` 是原图像素；
- 不要再写“砖被裁掉也给可见四角”给“只选完整砖”的场景——那会诱导模型去框贴边残砖。

## 变更记录

- v4（2026-11-10）：DeepSeek 官方 `deepseek-flash` 实测。网格会干扰该模型，默认改回原图；新增 border/long 两个候选，best-of-3 选优。
- v3：2% 网格 + 0–1 坐标；对能读网格的模型有效，对 DeepSeek flash 无效。
- v1：像素尺 + 像素坐标；最早版本。
