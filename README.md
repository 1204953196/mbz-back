# mbz-back —— 码帮智 · 教育智能体平台（后端）

> 本仓库是 5 人分组开发包的**后端**部分。组长维护 `shared/`（公共层）与 `api/`（薄 REST 入口），
> 四个业务上下文由各领域 owner 维护。本仓库已完成 **D1 后端骨架**（目录骨架 + 三契约冻结 + DDL + 依赖守护）。

## 1. 分工边界

| 上下文 | 后端归属 | 端口 |
|---|---|---|
| `shared/` + `api/` | 组长 | — |
| `contexts/self_practice` | 组员1 | 端口**定义方**（出题/批改端口已冻结） |
| `contexts/exam_paper_generation` | 组员1 | 实现 `QuestionGenerationPort` |
| `contexts/exam_grading` | 组员1 | 实现 `GradingPort` |
| `contexts/sales_assistant` | 组员2 | 定义 `CourseApiPort`（已冻结） |
| `contexts/teaching_assistant` | 组员3 | — |
| `contexts/learning_analytics` | 组员4 | — |

> **单一出口原则**：任何人不得直接改他人模块文件；需要改契约 → 找组长走契约变更流程（02 文档升版本号）。

## 2. 目录结构

```
mbz-back/
├── api/                     # 组长：薄 REST 入口
│   ├── main.py              # FastAPI 实例 + 中间件 + 异常处理注册
│   ├── handlers.py          # 全局异常 -> 统一响应
│   ├── dependencies.py      # get_session / get_llm / get_memory / get_retrieval
│   ├── contracts/           # D1 冻结的 9 个接口请求/响应模型（camelCase）
│   └── routes/              # health + 四个领域路由聚合位
├── shared/                  # 组长：全项目唯一公共依赖
│   ├── common/              # 零外部依赖：util（id/date/json/string）+ exception（13 错误码）
│   └── infrastructure/      # config / llm / db / memory / retrieval / web / observability / tool_registry
├── contexts/                # 六个业务上下文（四层 ×4 + 二层 ×2）
├── scripts/                 # 种子数据（组长）、课件切块（组员3）
├── tests/                   # 公共层单测 + 跨域集成测试
├── alembic/                 # 组长：唯一 DDL 出口（13 张表迁移）
├── data/                    # 课件 Markdown、FAQ、SQLite 本地库
├── .importlinter            # 四条依赖契约（PR 必过）
├── pyproject.toml           # 依赖 / pytest / 覆盖率 / ruff 配置
└── requirements.txt
```

## 3. 快速开始（Windows）

```powershell
# 1) 装依赖（仓库根目录）
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2) 配置（复制后按需改；密钥只从环境变量读，禁止提交）
Copy-Item .env.example .env

# 3) 建库 + 迁移（13 张表）
.venv\Scripts\python.exe -m alembic upgrade head

# 4) 种子数据（本地离线可跑通全链路）
.venv\Scripts\python.exe -m scripts.seed_data

# 5) 起服务
.venv\Scripts\python.exe -m uvicorn api.main:app --reload

# 6) 自检
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\lint-imports.exe
```

切 MySQL：改 `.env` 的 `DATABASE_URL=mysql+pymysql://user:pwd@127.0.0.1:3306/mbz?charset=utf8mb4`
后执行 `alembic upgrade head` 即可（迁移同时兼容 SQLite 与 MySQL 8）。

## 4. D1 交付清单（对照《03 · 任务卡-组长》）

| D1 动作 | 状态 | 落点 |
|---|---|---|
| 建仓 / 目录骨架 | ✅ | 六大上下文四层结构 + `api/` + `shared/` + `scripts/` + `tests/` + `alembic/` |
| 冻结字段契约 | ✅ | `shared/infrastructure/db/models/`（13 张表）+ `api/contracts/`（camelCase） |
| 冻结错误码 | ✅ | `shared/common/exception/codes.py`（13 个，值不重复，code↔HTTP 映射） |
| 冻结端口契约 | ✅ | `shared/.../llm/port.py`、`memory/port.py`、`retrieval/port.py`；`contexts/self_practice/domain/ports.py`；`contexts/sales_assistant/domain/ports.py` |
| 冻结 9 个 API 契约 | ✅ | `api/contracts/` + `api/routes/`（占位返回 50000/500，待 owner 替换） |
| 13 张表 DDL + 迁移 | ✅ | `alembic/versions/c37f5b050d54_init_schema_13_tables.py`，`alembic upgrade head` 已验证 |
| 依赖守护 | ✅ | `.importlinter` 四条契约，`lint-imports` 全绿（4 kept / 0 broken） |
| 公共层与骨架自检 | ✅ | `pytest -q` 全绿，覆盖率 **89.96%**（目标 ≥80%） |

## 5. 冻结契约速查（写代码前必读）

- **响应结构**：`{code, message, data, traceId}`，一律用 `shared.infrastructure.web.response.ok()`；
  `data` 无数据时是 `null`。响应头回写 `X-Trace-Id`。
- **错误码**：13 个，`shared/common/exception/codes.py`；业务异常必须抛 `AppException` 的语义化子类，
  禁止裸 `raise Exception`，禁止在 route 里手写 try/except 返回 dict。
- **ID 规则**：`{prefix}_{uuid4().hex[:12]}`，`shared/common/util/id_util.py`；前缀表见 02 文档 §2。
- **时间**：接口 ISO 8601 带时区；数据库存 UTC naive；每日限额用 `china_today_start_utc()` 切中国自然日。
- **题型枚举**：`multi_choice / short_answer / code_fill / scenario`（接口与 DB 一律用这四个）。
- **LLM**：唯一入口 `LLMPort`；测试用 `FakeLLMAdapter`，禁止测试打真实 LLM；
  JSON 解析失败重试 1 次后丢弃该题（`request_json` 已实现）。
- **分层铁律**：`domain` 不得 import `sqlalchemy` / `fastapi` / `httpx` / 任何 SDK；
  四个叶子上下文之间不得互相 import（由 `.importlinter` 强制）。

## 6. 各领域 owner 接入指引

1. 在自己的 `contexts/<ctx>/` 内按四层写代码，domain 层先写测试（`tests/` 或本域 `tests/`）。
2. 需要新增字段 → 找组长出 Alembic 迁移（**组长是唯一 DDL 出口**），不要自己改别人的表。
3. 端口签名或 API 契约要改 → 走契约变更流程（组长升 02 文档版本号并同步受影响成员）。
4. 提交前必须通过：`.venv\Scripts\python.exe -m pytest -q` 与 `.venv\Scripts\lint-imports.exe`。
5. 提交信息用 Conventional Commits，scope 取 `shared/api/sales/teaching/practice/grading/analytics`。
6. 路由聚合在 `api/main.py` 由组长统一 include；请把 router 放进自己 context 的 `interface/routes.py`。

## 7. 当前占位与已知状态

- `api/routes/{sales,teaching,practice,analytics}.py`：仅冻结契约 + 占位实现，调用返回 HTTP 500 / code 50000，
  提示"由组员N实现，尚未接入"；各 owner 提交后由组长替换为真实实现并聚合。
- `shared/infrastructure/llm/deepseek.py` 已就绪但默认不启用：`.env` 里 `LLM_PROVIDER=fake` 为离线模式，
  切 `deepseek` 需配置 `DEEPSEEK_API_KEY` 环境变量。
- `data/chunks.jsonl` 由组员3 的切块脚本生成；未生成时检索自动回落到 `data/docs/*.md` 本地切块。
- `alembic.ini` 与 `.importlinter` 保持 **ASCII-only**：这两个文件由第三方库按系统 locale 读取，
  在中文 Windows（GBK）下写中文注释会导致读取报错。
