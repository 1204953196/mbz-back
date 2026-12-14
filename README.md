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
├── alembic/                 # 组长：唯一 DDL 出口（13 张表迁移链）
├── data/                    # 课件 Markdown、FAQ、切块产物
├── docs/                    # 小组开发包 00~08 + 小组总规范 AGENTS.md + 契约 + 部署手册 + 总架构
├── .importlinter            # 四条依赖契约（本地 lint-imports 必过）
├── pyproject.toml           # 依赖 / pytest / 覆盖率 / ruff 配置
└── requirements.txt
```

## 3. 快速开始（Windows）

```powershell
# 1) 装依赖（仓库根目录；requirements-dev.txt = 运行依赖 + 测试工具）
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# 2) 配置（复制后按需改；密钥只从环境变量读，禁止提交）
Copy-Item .env.example .env

# 3) 确保本机 MySQL 8 在跑（原生服务部署，不在 Docker 里）
Get-Service MySQL80
Start-Service MySQL80      # 未启动时执行
#    首次部署还需开一次触发器开关（测试套件建触发器用，见部署手册 §3.1）：
#    mysql --host=127.0.0.1 --port=3306 --user=root --password=root -e "SET GLOBAL log_bin_trust_function_creators = 1;"
#    （这里的 root 口令按你本机 MySQL 实际设置填，不是固定 root）

# 4) 建库 + 建应用账号（**新机器必做**：MySQL 不会自动建库，
#    少了这步 alembic 会报 Unknown database 'mbz'）
mysql -uroot -p -e "CREATE DATABASE mbz DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; CREATE USER IF NOT EXISTS 'mbz'@'%' IDENTIFIED BY 'mbzpass'; GRANT ALL PRIVILEGES ON mbz.* TO 'mbz'@'%'; FLUSH PRIVILEGES;"
#    口令与 .env 的 MYSQL_USER / MYSQL_PASSWORD 保持一致（默认 mbz / mbzpass）

# 5) 迁移（21 张业务表：13 业务表 + 6 后台表 + 2 练习任务表）
.venv\Scripts\python.exe -m alembic upgrade head

# 6) 种子数据（本地离线可跑通全链路）
.venv\Scripts\python.exe -m scripts.seed_data

# 7) 起服务（开发环境会自动在 API 进程内启动练习 Worker）
.venv\Scripts\python.exe -m uvicorn api.main:app --reload

# 8) 自检
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\lint-imports.exe
```

数据库口径：**只有 MySQL 8**（不做 SQLite 降级），且是**本机原生服务部署**——
本期不做容器化与 CI/CD 部署，后端直接 `uvicorn` 起、前端 `npm run dev` 起。
连接串在 `.env` 里给，默认走 `MYSQL_HOST / MYSQL_PORT / MYSQL_USER / MYSQL_PASSWORD / MYSQL_DATABASE`
五件套拼装；也可以直接写 `DATABASE_URL=mysql+pymysql://user:pwd@127.0.0.1:3306/mbz?charset=utf8mb4`。
连接串务必带 `charset=utf8mb4`，否则中文会二次编码变乱码。
跑 `pytest` 需要本机 MySQL 服务在跑（`Get-Service MySQL80`；测试库是独立的 `mbz_test`）。

### 3.1 本地运行形态（本期无容器化）

本期不做 CI/CD 与容器化部署：`.github/workflows/`、`Dockerfile`、`docker-compose.yml`、
`nginx.conf`、`deploy/` 均已移除。本地直接跑：

| 组件 | 访问地址 | 启动方式 |
|---|---|---|
| 后端 | <http://127.0.0.1:8000> | `.venv\Scripts\python.exe -m uvicorn api.main:app --reload` |
| 练习 Worker | 无端口 | 开发环境由 API 内联启动；生产 `APP_ENV=prod` 会自动关闭内联，需由进程管理器单独运行 `.venv\Scripts\python.exe -m api.practice_worker` |
| 前端 | <http://127.0.0.1:5173> | `npm run dev`（`/api` 由 vite 代理转发到后端 8000） |
| 数据库 | `localhost:3306` | 本机 MySQL 8 原生服务（`Get-Service MySQL80`） |

迁移 + 种子 + 起服务也可以一条命令走 `scripts/startup.py`：
`.venv\Scripts\python.exe -m scripts.startup`。
开发环境下 API 会自动内联启动练习 Worker；生产部署必须设置 `APP_ENV=prod`（缺省也是 prod），此时内联 Worker 强制关闭，需用 systemd/supervisor/Compose 等同时启动 API 和 `api.practice_worker`。`PRACTICE_WORKER_INLINE` 只能在 dev 环境生效。

详见 `docs/部署手册.md`。

## 4. D1 交付清单（对照《03 · 任务卡-组长》）

| D1 动作 | 状态 | 落点 |
|---|---|---|
| 建仓 / 目录骨架 | ✅ | 六大上下文四层结构 + `api/` + `shared/` + `scripts/` + `tests/` + `alembic/` |
| 冻结字段契约 | ✅ | `shared/infrastructure/db/models/`（13 张表）+ `api/contracts/`（camelCase） |
| 冻结错误码 | ✅ | `shared/common/exception/codes.py`（13 个，值不重复，code↔HTTP 映射） |
| 冻结端口契约 | ✅ | `shared/.../llm/port.py`、`memory/port.py`、`retrieval/port.py`；`contexts/self_practice/domain/ports.py`；`contexts/sales_assistant/domain/ports.py` |
| 冻结 9 个 API 契约 | ✅ | `api/contracts/` + `api/routes/`（占位返回 50000/500，待 owner 替换） |
| 13 张表 DDL + 迁移 | ✅ | 迁移链 `c37f5b050d54` → `b1f2c3d4e5f6` → `d4e5f6a7b8c9` → `e5f6a7b8c9d0`（契约 V1.2 拆分会话表，D-17），`alembic upgrade head` 已验证 |
| 依赖守护 | ✅ | `.importlinter` 四条契约，`lint-imports` 全绿（4 kept / 0 broken） |
| 公共层与骨架自检 | ✅ | `pytest -q` 全绿，覆盖率 **89.96%**（目标 ≥80%） |

## 5. 交付清单（对照《03 · 任务卡-组长》）

| 组长动作 | 状态 | 落点 |
|---|---|---|
| `shared/` 公共层全部模块 | ✅ | `shared/common` + `shared/infrastructure`（15 个模块） |
| `api/` 骨架 + 路由聚合 | ✅ | `api/main.py` + `api/routes/` + `api/contracts/`（9 接口契约） |
| 13 张表 DDL + Alembic 迁移 | ✅ | `alembic/versions/`（init → charset/longtext → V1.1 契约同步 → V1.2 会话表拆分） |
| 种子数据脚本 | ✅ | `scripts/seed_data.py`（幂等，按主键覆盖） |
| 依赖守护（本地门禁） | ✅ | `.importlinter` 四条契约，本地 `lint-imports` 必过（本期不接 CI） |
| CI/CD 部署 | ⛔ | 本期不做：GitHub Actions / Dockerfile / compose / nginx 已移除 |
| 本地启动编排 | ✅ | `scripts/startup.py`（迁移 → 种子 → uvicorn） |
| 环境变量模板 | ✅ | `.env.example`（密钥只从环境变量读） |
| MySQL 切库 | ✅ | `pymysql` 驱动已进依赖；`alembic/env.py` 做 `%` 转义 |
| 总架构文档 | ✅ | `docs/架构/总架构文档.md`（上下文图 + 依赖图 + 请求时序） |
| 数据库设计导出 | ✅ | `docs/数据库设计.md` + `docs/ddl/`（从 ORM 自动生成，`scripts/export_db_design.py` 可重跑） |
| 契约一致性对账 | ✅ | `docs/02-统一字段与数据契约.md`（契约**正本**，与开发包 00~08 同仓） + `tests/unit/test_contract_conformance.py` + `test_api_contract_conformance.py`（逐字段/逐接口对账） |
| 小组开发包纳入仓库 | ✅ | `docs/00~08` + `docs/AGENTS.md`（小组总规范正本，已随本仓库版本化） |
| 部署手册 | ✅ |
| 演示脚本 | ✅ | `docs/演示脚本.md`（营销 → 答疑 → 练习 → 考试 → 学情） |
| 前端工程骨架 | ⏳ | 前端工程尚未建仓（D1 任务，组长） |
| 领域接口真实实现 | ⏳ | 由 4 位 owner 提交后由组长聚合（D3–D6） |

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
- **契约是唯一口径**：字段 / 枚举 / ID 前缀以 `docs/02-统一字段与数据契约.md` 为准。
  改了 ORM、枚举或接口形状而没同步契约，`pytest` 会直接失败（本地跑）——先改契约，再改代码。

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
- 本期不做 CI/CD 与容器化交付：`.github/workflows/`、`Dockerfile`、`docker-compose.yml`、
  `nginx.conf`、`deploy/` 均已移除；本地直接 `uvicorn` + `npm run dev` 运行。
- `shared/infrastructure/llm/factory.py` 对 DeepSeek 适配器做进程级缓存（复用 HTTP 连接池），
  应用关闭时由 lifespan 钩子释放；Fake 实现不缓存以保证测试隔离。
- `GET /practice/{practiceId}` 的 `answers[]` 带 `answer`（学生原始作答，回顾页要展示），
  与 `POST /practice/submit` 的 `results[]` 形状不同，分别用 `PracticeAnswerDTO` / `GradeResultDTO`，
  不可混用（依据 02 文档 `6.4）。

## 生产部署

生产必须同时运行 API 和练习 Worker，且设置 `APP_ENV=prod`（内联 Worker 会被强制关闭）。
systemd 模板与步骤见 `deploy/DEPLOY.md` 和 `deploy/systemd/`。
