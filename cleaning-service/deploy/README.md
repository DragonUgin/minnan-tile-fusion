# 部署说明（HTTP 服务）

> 目标：把 `service/server.py` 跑在主 Agent / AgentArts 能访问的地址上。
> 依赖只有 Python 3.12 + numpy + Pillow。

---

## 1. 最少依赖

```text
numpy>=2.0
Pillow>=11
```

DSH 内置 Python 已带这两个包，可直接用：

```powershell
$py = "C:\Users\Admin（无密码）\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
& $py -c "import numpy, PIL; print(numpy.__version__, PIL.__version__)"
```

独立机器：

```bash
python -m pip install -r requirements.txt
```

---

## 2. 启动

### Windows

```powershell
# 开发（只监听本机）
.\deploy\start.ps1

# 对外（必须设 API Key）
.\deploy\start.ps1 -Bind 0.0.0.0 -Port 8765 -ApiKey "换成长随机串" -Data "D:\hz-data"

# 如果系统禁止运行脚本（ExecutionPolicy），用：
powershell -ExecutionPolicy Bypass -File .\deploy\start.ps1 -Bind 0.0.0.0
```

### Linux

```bash
HZ_HOST=0.0.0.0 HZ_PORT=8765 HZ_API_KEY='换成长随机串' HZ_DATA=/var/lib/hz ./deploy/start.sh
```

### 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `HZ_HOST` | 127.0.0.1 | 监听地址；对外改 0.0.0.0 |
| `HZ_PORT` | 8765 | 端口 |
| `HZ_DATA` | `<项目>/data` | 产物目录（原图副本、砖图、job.json） |
| `HZ_API_KEY` | 空 | 非空时所有 POST 要求 `X-API-Key` |

---

## 3. 反向代理（HTTPS 终止）

Nginx 示例：

```nginx
server {
    listen 443 ssl;
    server_name clean.example.com;

    client_max_body_size 20m;

    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_read_timeout 60s;
        proxy_send_timeout 60s;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

- AgentArts HTTP 节点超时 50s；服务单张 1–4s，留足余量。
- 只暴露 HTTPS；`HZ_HOST` 保持 127.0.0.1，由 Nginx 反代。
- `client_max_body_size` 按原图大小设（3072² JPEG 约 5–10MB，PNG 可能 30MB）。

---

## 4. AgentArts HTTP 节点配置

| 项 | 值 |
|---|---|
| Method | `POST` |
| URL | `https://clean.example.com/v1/clean`（单砖）或 `/v1/grid`（铺面） |
| Header | `X-API-Key: <HZ_API_KEY>` |
| Body | `multipart/form-data` |
| 字段 | `image`（文件）、`quad` 或 `lines`、`mode`、`size`、`tier` |
| 超时 | 50s（服务端 60s 反代余量） |
| 返回 | JSON；图片用 `image_url`/`preview_url`/`edges_url` 取 |

示例（curl）：

```bash
curl -s -X POST https://clean.example.com/v1/clean \
  -H "X-API-Key: $HZ_API_KEY" \
  -F "image=@photo.jpg" \
  -F "quad=734,799,2700,799,2700,2628,734,2628" \
  -F "mode=A" -F "tier=full"
```

> 如果 AgentArts 的 HTTP 节点不能直接传二进制文件，先用它的文件上传/对象存储拿 URL，再由主 Agent 下载后以 multipart 转发；服务端只接受 `multipart` 或 JSON 内 `image_base64`。

---

## 5. 健康检查与运维

```bash
curl -s https://clean.example.com/health
# {"ok": true, "version": "0.1.0", "service": "hz-clean"}
```

- **日志**：stdout 每请求一行（方法/路径/状态）。
- **产物**：`HZ_DATA/<job>/`，含 `input.*`、`brick.png`、`preview.jpg`、`edges.jpg`、`job.json`；定期清理（演示环境每天一次）。
- **磁盘**：单张请求约 10–40MB（原图副本 + 产物）；按日请求量预留。
- **并发**：`ThreadingHTTPServer`，单进程多线程；CPU 型任务，建议 2–4 并发，不要开太高。
- **安全**：必须设 `HZ_API_KEY`；不要把 `HZ_DATA` 放在 Web 根目录；服务不写库、不改原图。

---

## 6. 冒烟测试（部署后）

```bash
# 1) 健康
curl -s https://clean.example.com/health

# 2) 单砖
curl -s -X POST https://clean.example.com/v1/clean \
  -H "X-API-Key: $HZ_API_KEY" \
  -F "image=@tests/sample.jpg" \
  -F "quad=734,799,2700,799,2700,2628,734,2628" \
  -F "mode=A" | jq '.status, .width, .height, .review'

# 3) 铺面
curl -s -X POST https://clean.example.com/v1/grid \
  -H "X-API-Key: $HZ_API_KEY" \
  -F "image=@tests/wall.jpg" \
  -F "lines=<tests/lines.json" | jq '.n_complete, .n_partial, .n_kinds'
```

---

## 7. 已知限制

- 单进程；没有队列/批处理端点，一张请求一张图。
- 没有鉴权轮换、限流、审计日志；生产前按需加。
- `HZ_DATA` 不会自动清理。
- 服务不生成“重拍话术”，只回处理说明；是否退回由上游决定。
