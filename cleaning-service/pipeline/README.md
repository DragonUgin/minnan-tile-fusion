# Qwen 四角清洗链

这是清洗层当前的主链，不是人工四点兜底。

```text
JPG 原图
  │
  ├─[1] Qwen 选一块砖的四个角（1000×1000 网格）
  │      输出 quad + bottom
  │
  ├─[2] 四角换算到 JPG 像素，裁出不规则四边形
  │
  ├─[3] 选最贴合真实砖缝的底边
  │      Qwen 给底边；若与 quad 边不重合，回退到画面下方边
  │
  ├─[4] 旋转，使这条底边水平
  │
  └─[5] 按水平底边做透视变换 → 正方形
```

## 用法

```powershell
python pipeline\qwen_quad_clean.py --image photo.jpg --outdir out\case1
```

Key 读取顺序：

1. `--key`
2. 环境变量 `DASHSCOPE_API_KEY` / `QWEN_API_KEY`
3. `deploy/qwen.key`

## 输出

```text
out/case1/case1_step1_quad.png      原图 + 四角 + 底边
out/case1/case1_step2_quadcrop.png  不规则四边形
out/case1/case1_step3_rotated.png   底边水平
out/case1/case1_step4_square.png    正方形成品
out/case1/case1_steps.png           四步组合图
```

## 已知边界

- Qwen 四角会跳：同一张图重复调用可能给出不同框；
- 会把 2×2 拼花当一块，或把砖内局部当一块；
- 目标砖被画幅裁掉时可能替换成其它完整砖；
- 底边依赖 Qwen 语义，几何只做回退；
- 因此这条链必须配“内部缝惩罚 / 目标锚点 / 完整性门控”才能进生产。
