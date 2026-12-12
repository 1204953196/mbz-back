# 营销客服联调页

任务卡 05 · 组员 2 第 6 步。页面通过本地 FastAPI 咨询，使用 02 §6.4 的游客请求结构。

## 打开页面

从课程资料目录或 `mbz-back/` 打开 PowerShell，启动营销演示 API。按提示登录本机 MySQL 8，成功后保留这个窗口。专用库的准备和回查见[营销演示说明](../../contexts/sales_assistant/README.md#演示与数据库回查)。

```powershell
if (Test-Path -LiteralPath '.\mbz-back\scripts\demo_sales.py') { Set-Location -LiteralPath '.\mbz-back' }
.\.venv\Scripts\python.exe -m scripts.demo_sales serve
```

另开一个 PowerShell，在同一目录启动静态服务。

```powershell
if (Test-Path -LiteralPath '.\mbz-back\tools\sales-smoke\index.html') { Set-Location -LiteralPath '.\mbz-back' }
.\.venv\Scripts\python.exe -m http.server 5173 --bind 127.0.0.1 --directory tools/sales-smoke
```

打开 [真实接口模式](http://127.0.0.1:5173/)，在浏览器 Network 选中发往 `http://127.0.0.1:8000/api/v1/sales/chat` 的 POST 查看收发内容。共享 CORS 配置允许 `http://127.0.0.1:5173`。选择“人工智能 / 大模型算法开发岗”，发送“有哪些课程？”可查看官网课程卡。Go 示例位于“本地演示课程 / Go 后端”。

模拟模式可独立检查 [loading](http://127.0.0.1:5173/?sample=loading)、[empty](http://127.0.0.1:5173/?sample=empty)、[error](http://127.0.0.1:5173/?sample=error)。打开对应地址后发送任意咨询。使用 Node.js 22 或更新版本可运行会话与请求回归测试。

```powershell
node --test tools/sales-smoke/chat.test.mjs
```

## 浏览器验收记录

以下是升级前的浏览器记录。当前 MySQL 8 回查步骤和新版回归结果见[营销模块说明](../../contexts/sales_assistant/README.md)。

2026-12-10 在 Chrome 中采集了 [请求、响应与数据库核对记录](./browser-evidence.json)。后端使用工作区已有的第 5 步实现、单独迁移并导入种子的 SQLite，以及为本次用例提供可重复意图和抽取结果的 `FakeLLMAdapter`。模型以外的 FastAPI 路由、课程查询、FAQ、留资、VIP 桩和会话写入均经实际调用。留资请求中的测试号码在记录中已脱敏。

| 场景 | 实测结果 |
| --- | --- |
| 样例三态 | 加载中禁用发送，空课程显示空态，接口错误提示一次。三种模式均无真实 POST。 |
| 方向与课程 | 同会话前两轮的 `conversationId` 均为 `conv_951e7a26381c`，逐轮与 `data.sessionId` 相等。两张 Go 课程卡分别显示 96 分钟和 72 分钟，种子封面使用课程名占位。 |
| FAQ | 报名与学习咨询分别展示“来源：FAQ《可以开发票吗？》”和“来源：FAQ《课程适合零基础吗？》”。 |
| 确认留资 | 未确认时无 POST。确认提交与同窗重复提交都返回 `lead_86d183499cd0`。SQLite 只有一条对应线索，`vip_reported=1`。手机号在对话和回执中均脱敏。 |
| 切窗与迟到响应 | 切回保留消息、方向与 ID。浏览器挂起旧窗响应后重开，先放行新窗 `conv_66c9485b63a4` 的响应，再放行旧响应，新窗始终只含自己的消息。 |
| 参数错误 | 浏览器额外发出一条缺少 `message` 的 POST，收到 HTTP 400 / `40000`，错误定位到 `body.message`。全部 9 个 POST 的响应头 `X-Trace-Id` 均与响应体 `traceId` 相等。 |

所读主干快照为 `8029b03`，核对了 `api/contracts/sales.py` 的请求字段、`api/main.py` 的挂载前缀及跨域配置、`scripts/seed_data.py` 的课程方向。提交基线仍是占位路由，远端独立检出后的真实模式依赖第 5 步后端交付。
