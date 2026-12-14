AGENTS.md
---
# AGENTS.md（后端仓库 mbz-back）

> **小组唯一权威规范：本仓库 `docs/AGENTS.md`**（分工、分层、字段、错误码、LLM、测试、Git、前端、越界清单）。
> 本文件只补充"在本仓库里具体怎么做"的部分。**两者冲突时以 `docs/AGENTS.md` 为准。**

## 你在这里做什么

后端：FastAPI + SQLAlchemy 2.x + Pydantic 2 + Alembic，Python 3.11+，DDD 四层（`domain` / `application` / `infrastructure` / `interface`）。
状态：D1 骨架已就绪（目录、三契约冻结、13 张表 DDL、依赖守护），正在按各领域任务卡并行开发。

## 目录 → 承载功能 → owner

| 路径 | 承载功能 | owner |
|---|---|---|
| `shared/` | 公共层：LLM 端口/工厂/Fake、DB 基座与 13 张表模型、记忆、检索、配置、响应封装、可观测 | 组长 |
| `api/` | FastAPI 骨架、全局异常→统一响应、依赖注入、health、9 个接口契约模型、路由聚合位 | 组长（契约与聚合） |
| `alembic/` | 13 张表迁移链（**唯一 DDL 出口**） | 组长 |
| `scripts/seed_data.py` | 课程/章节/视频/学生/FAQ 种子数据 | 组长 |
| `scripts/check_git_convention.py` | Git 规范校验（分支名 + 提交信息），本地提交前手动执行 | 组长 |
| `scripts/build_chunks.py` | 通用课件切块器 → `data/chunks.jsonl`（组员 2 复用） | 组员 3 |
| `contexts/self_practice/` | 练习发起 / 章节考试 / 提交判分 / 历史回顾编排，出题与批改端口定义 | 组员 1 |
| `contexts/exam_paper_generation/` | 出题实现（Markdown 清洗、题量映射、LLM 出题、代码填空挖空、JSON 容错） | 组员 1 |
| `contexts/exam_grading/` | 批改实现（客观题确定性判分、主观题 LLM 批改、单题异常隔离） | 组员 1 |
| `contexts/sales_assistant/` | 意图识别、多轮分类引导、课程推荐、FAQ 问答、线索留资、会话记录 | 组员 2 |
| `contexts/teaching_assistant/` | 课件切块、向量化建库、检索问答、溯源定位、会话记录 | 组员 3 |
| `contexts/learning_analytics/` | 学习画像、掌握度趋势、薄弱点归因（只读消费） | 组员 4 |
| `contexts/admin_console/` | 后台管理（D-18）：资料上传 / 切块 / 审核 / 建库 / 版本切换、账号权限、审计、检索配置、索引健康、营销会话线索只读 | 组长（契约与 DDL）＋ 后台实现方 |
| `api/contracts/admin.py`、`api/routes/admin.py` | 后台接口契约与路由聚合位 | 组长 |
| DB 表 `kb_documents` / `kb_chunks` / `kb_index_versions` / `kb_retrieval_settings` / `admin_users` / `admin_audit_logs` | 后台 6 张新表（DDL 走 Alembic 唯一出口） | 组长（DDL）＋ 后台实现方（写入） |
| DB 表 `leads` | 销售线索落库，组员 2 独占写入 | 组员 2 |
| DB 表 `practice_sessions` / `practice_questions` / `practice_answers` | 练习会话、题目、作答记录落库，组员 1 独占写入 | 组员 1 |
| DB 表 `sales_messages` | 营销客服会话消息落库，**组员 2 独占写入**（D-17 分表，无 `source` 列） | 组员 2 |
| DB 表 `teaching_messages` | 助教会话消息落库，**组员 3 独占写入**（D-17 分表，无 `source` 列） | 组员 3 |
| DB 表 `chapters` / `documents` / `videos` / `courses` / `students` / `student_courses` / `student_video_progress` | 既有课程系统同步缓存表（只读，外部 ID 原样透传） | 组长 |
| `tests/` | 跨域集成测试 | 组长 |
| `.importlinter`、`pyproject.toml` | 四条依赖契约、pytest/覆盖率/ruff 配置（本地门禁，本期不接 CI） | 组长 |

组内功能与需求编号对照：组长 = 全域契约与公共层；组员 1 = FR-010~FR-021、FR-036~FR-040（练习与考试）；组员 2 = FR-001~FR-006（营销客服）；组员 3 = FR-008~FR-009（答疑助教）；组员 4 = FR-022~FR-024（学情分析）。

**D-18**：后台管理范围 —— `admin_console` 只做两个资料库管理与 9 个运维模块，不做 FR-025~FR-035 与课程 / 题目 / 线索 / 学生 CRUD；不得依赖其他 context，其他 context 也不得依赖它。
**D-19**：检索统一走 `shared` 的 `RetrievalPort`，按集合（`sales_kb` / `teaching_kb`）+ active 版本加载，版本切换即失效重载；索引不可用时显式空检索 + ERROR 日志。
**D-20**：营销侧双通道 —— 保留已审核 FAQ 直答（逐字校验不变），新增 kb 向量通道，`sales_messages.sources` 元素加 `sourceType`（`faq` / `kb`），不改表结构。

**D-17**：会话消息分表 —— 营销落 `sales_messages`（组员 2 独占写入）、助教落 `teaching_messages`（组员 3 独占写入）；**无 `source` 列、无 `conversationSource` 枚举**，表名即归属。ORM 模型文件在 `shared/infrastructure/db/models/`（组长维护），写入权限按上表划分。

## 命令（Windows PowerShell，仓库根目录）

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
Get-Service MySQL80          # 本机 MySQL 8（原生服务部署）
Start-Service MySQL80        # 未启动时执行
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m scripts.seed_data
.venv\Scripts\python.exe -m uvicorn api.main:app --reload
.venv\Scripts\python.exe -m api.practice_worker   # 生产：设 APP_ENV=prod 后由进程管理器启动；开发环境由 API 内联启动
.venv\Scripts\python.exe -m pytest -q --cov=shared --cov=api --cov=contexts --cov-report=term-missing
.venv\Scripts\python.exe -m pytest contexts/<你的context> -q
.venv\Scripts\lint-imports.exe
.venv\Scripts\ruff.exe check .
.venv\Scripts\python.exe -m scripts.check_git_convention --branch <你的分支名>
```

- 数据库只有 **MySQL 8**（本机原生服务，不用 SQLite 替身）；连接串必须带 `charset=utf8mb4`；测试库 `mbz_test`。
- `ruff` 配置在 `pyproject.toml`（line-length 110，target py311），已写进 `requirements-dev.txt`，装完依赖即可用。
- **本期不接 CI**：`.github/workflows/` 已移除，门禁改为本地手动执行 `lint-imports` + `ruff check` + `pytest --cov`（阈值 80%），提交前必须全绿；分支名与提交信息用 `scripts.check_git_convention` 本地校验。
- 密钥只从环境变量读（`DEEPSEEK_API_KEY` 等），`LLM_PROVIDER=fake` 时全离线可跑。

## 本仓库的硬约束（摘要，细则见 ../../AGENTS.md）

- **依赖**：四条 import-linter 契约 —— `shared-isolated`、`contexts-independent`、`producers-one-way`、`domain-pure`。`contexts-independent` 需纳入 D-18 新增的 `admin_console`（P1 同步 `.importlinter`）。`domain` 层不得 import `sqlalchemy` / `fastapi` / `httpx` / `openai` / `langchain*`，也不得 import 任何其他 context。
- **协作方式**：跨上下文只能走端口 + 领域事件。端口定义在 `contexts/self_practice/domain/ports.py`，生产者 `exam_paper_generation` / `exam_grading` 单向实现；学情分析只读消费，不反向依赖。
- **LLM**：唯一入口 `shared.infrastructure.llm.port.LLMPort`；测试用 `FakeLLMAdapter`，禁止真实调用；输出解析失败重试 1 次后丢弃该题并记 `event=llm_parse_failed`。
- **字段**：DB `snake_case` ↔ API `camelCase` 只在 Pydantic `alias_generator` 转换；外部 ID（`courseId`/`chapterId`/`videoId`/`studentId`）一律字符串透传；`duration` 是浮点秒不取整；时间字段 `xxxAt`、库内存 UTC。
- **响应**：统一 `{code, message, data, traceId}`；业务错误抛 `AppException` 子类（错误码表 `shared/common/exception/codes.py`），禁止 route 手写 try/except 返回 dict。
- **测试**：TDD，`domain` 纯函数必带单测，`application` 注入 Fake，`infrastructure` 用 `mbz_test` + FakeLLM，`interface` 用 `TestClient`；覆盖率 ≥ 80%。
- **确定性优先**：题量映射、判分、计分、限额、统计排序、时间边界一律纯函数，不许交给 LLM。

## 提交前自检

- [ ] 没动别人的目录；改契约的已找组长并标注版本
- [ ] `pytest` 全绿 + 覆盖率 ≥ 80% + `lint-imports` 通过 + `ruff check` 无错
- [ ] 没提交 `.env` / 密钥；没引入 SQLite 替身；没新增本期范围外的功能

## 生产部署（必须同时运行 API 和 Worker）

- 本地开发：`APP_ENV=dev`，API 自动内联练习 Worker
- 生产：`APP_ENV=prod`，内联 Worker 会被强制关闭
- 生产必须由进程管理器同时启动 API 和至少一个 `python -m api.practice_worker`
- systemd 模板：`deploy/systemd/`；步骤：`deploy/DEPLOY.md`
- 只启动 API 会让练习任务一直 `queued`，禁止这样做
