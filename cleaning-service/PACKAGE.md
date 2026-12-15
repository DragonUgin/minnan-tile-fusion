# 清洗层 v1.1 · 发布包（2026-11-23）

## 这是什么

花砖清洗层的核心可运行包：HTTP 服务 + Qwen 四角主链 + 几何/砖缝/分组核心 + 客户端 + 文档/测试。

**定位**：给定四角后的几何清洗工具，不是全自动找砖系统。  
结构与工作流见 `LAYER_TUI.txt`，局限见 `docs/29_清洗层局限说明_v1.0.md`。

## 目录

```text
service/           HTTP 服务（stdlib）
pipeline/          Qwen 四角 → 裁四边形 → 底边水平 → 正方形（正式主链）
src/               几何 / 砖缝 / 分组 / 定位核心
client/            参考客户端 + VLM 定位适配器
prompts/           VLM 定位提示词
deploy/            启动脚本、部署说明（Key 只留 .example）
docs/              设计、API、验收、局限说明
tests/             回归与自检
web/               逐步复核页 review.html
data/              运行时数据目录（空）
```

**不包含**：人工四点校正网页版、tools/ 下的人工裁切/诊断辅助脚本、`.venv`、`data` 运行数据、`out`、`third_party`、真实 API Key、素材/标注/交付数据。

## 环境

- Python 3.12
- `numpy>=2.0`
- `Pillow>=11`

```powershell
python -m pip install -r requirements.txt
```

## 启动服务

Windows：

```powershell
.\启动清洗服务.bat
# 或
powershell -ExecutionPolicy Bypass -File .\deploy\start.ps1 -Port 8765
```

Linux/macOS：

```bash
./deploy/start.sh
```

健康检查：

```bash
curl http://127.0.0.1:8765/health
```

## 正式主链：Qwen 四角清洗

```powershell
python pipeline\qwen_quad_clean.py --image photo.jpg --outdir out\case1
```

输出：

```text
out\case1\case1_step1_quad.png      原图 + Qwen 四角 + 底边
out\case1\case1_step2_quadcrop.png  不规则四边形
out\case1\case1_step3_rotated.png   底边水平
out\case1\case1_step4_square.png    正方形成品
out\case1\case1_steps.png           四步组合图
```

## API Key

本包不含任何真实 Key。

- Qwen：把 `deploy/qwen.key.example` 复制为 `deploy/qwen.key`，填入自己的 Key；
- 环境变量：参考 `deploy/vlm.env.example.ps1`。

## 冒烟测试

```powershell
python tests\smoke_package.py
```

## 版本

```text
v1.1 · 2026-11-23
- 移除 extras/人工四点校正网页版
- 移除 tools/ 人工裁切与诊断辅助脚本
- 保留 service / pipeline / src / client / prompts / deploy / docs / tests / web
- 新增 LAYER_TUI.txt：结构与工作流检查页
```
