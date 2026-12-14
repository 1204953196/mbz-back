# 生产部署

本项目有**两个必须同时运行的进程**：

- API：`uvicorn api.main:app`
- 练习 Worker：`python -m api.practice_worker`

生产环境必须设置：

```env
APP_ENV=prod
PRACTICE_WORKER_INLINE=false
```

`APP_ENV` 不是 `dev` 时，内联 Worker 会被强制关闭；只启动 API 会让练习任务一直 `queued`。

## systemd（Linux，推荐）

```bash
sudo cp deploy/systemd/mbz-api.service /etc/systemd/system/
sudo cp deploy/systemd/mbz-worker@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mbz-api
sudo systemctl enable --now mbz-worker@{1..4}
```

按队列长度调整 Worker 数量，例如并发高时扩到 8 个。

## 目录约定

示例 unit 假设仓库在 `/opt/mbz-back`，虚拟环境在 `/opt/mbz-back/.venv`，`.env` 在仓库根目录。按实际路径修改。

## 部署后自检

```bash
curl -fsS http://127.0.0.1:8000/api/v1/health/db
systemctl status mbz-api
systemctl status 'mbz-worker@*'
```

并确认 Worker 日志出现：

```text
practice_worker_started
```

## 禁止事项

- 不要只启动 API 而不启动 Worker
- 不要在生产设置 `APP_ENV=dev`
- 不要靠手动开两个终端运维，必须用 systemd / supervisor / Compose / K8s 守护
