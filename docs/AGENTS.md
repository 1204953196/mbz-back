AGENTS.md
---
# AGENTS.md

> 码帮智 · 教育智能体平台 —— 5 人分组开发约束（小组唯一权威文件）。
> 适用对象：组长、组员 1~4，以及在本项目里写代码的 AI 代理。
> 本文件只写"可执行的红线"，不重复 docs/ 里的长篇说明。
> 本文件是小组总规范**正本**，随小组开发包（`docs/00~08`）纳入 `mbz-back` 仓库统一版本管理；
> 工作区根目录的同名文件是分发副本，以本文件为准。

## 0. 冲突优先级（先看这条）

1. `docs/00-总览-范围分组与里程碑.md` §2 的 **20 条冻结裁决 D-01 ~ D-20**（任何人不得私自改动）
2. `docs/01-统一约束规范.md`（分层、命名、Git、API、错误码、LLM、测试、前端规范）
3. `docs/02-统一字段与数据契约.md`（字段 / 枚举 / ID / 端口 / API / TS 类型的唯一来源）
4. 本文件（把上面三份转成日常可执行的检查项）

本文件与 docs 冲突 → 以 docs 为准；docs 之间冲突 → 按上表顺序；与需求文档冲突 → 按 D-xx 裁决。

## 1. 角色分工：功能 ↔ 目录 ↔ owner

**单人拥有目录铁律**：下表以外的目录，**不得直接修改**。需要改他人模块 → 提 issue 让对方改；需要改冻结契约 → 走 §3 契约变更流程。

### 1.1 每人负责的功能（做什么）

| 角色 | 业务功能（本期交付） | 需求编号 | 前端页面 |
|---|---|---|---|
| **组长** | 规范与契约冻结（8 份开发包、9 个接口 JSON、13 张表 DDL）、`shared/` 公共层、`api/` 骨架与路由聚合、依赖守护（import-linter，本地门禁）、前端工程骨架与公共组件、种子数据、部署与交付文档 | 全域契约 | 前端骨架 + 门户官网（`/`）+ 登录后工作台（`/home`）+ `ChatWindow` / `QuestionRenderer` / `ResultPanel` |
| **组员 1** 练习闭环 | 练习发起、章节考试、提交判分、历史回顾 4 个用例；**出题/批改端口定义方**；出题实现（Markdown 清洗、题量映射、LLM 出题、代码填空挖空、JSON 容错）；批改实现（客观题确定性判分、主观题 LLM 批改、单题异常隔离）；每日限额与百分制计分 | FR-010~FR-021、FR-036~FR-040 | 自主练习页 `/practice`、章节考试页 `/exam` |
| **组员 2** 营销客服 | 意图识别、多轮课程分类引导、课程推荐、FAQ 语义问答、线索留资、会话记忆与记录落库；`CourseApiPort` 定义方 | FR-001~FR-006 | 对话页 · 营销标签（消息流、课程卡片、留资表单、意向选择） |
| **组员 3** 答疑助教 | 课件切块、向量化建库、检索问答、溯源定位、会话记录落库；通用切块脚本（组员 2 的 FAQ 语料复用） | FR-008~FR-009 | 对话页 · 答疑标签（消息流、溯源折叠面板、无法回答兜底态） |
| **组员 4** 学情分析 | 学习画像、掌握度趋势、薄弱点归因 3 个**只读**用例；统计口径确定性实现，不走 LLM | FR-022~FR-024 + 自补 ACC-A01~ACC-A03 | 学情看板页 `/analytics`（画像卡片 + ECharts 折线 + 薄弱点列表） |

### 1.2 目录 → 承载功能 → owner 速查

| 目录 / 文件 | 承载功能 | owner |
|---|---|---|
| `shared/common/` | ID/日期/JSON 工具、13 个错误码、`AppException` 基类 | 组长 |
| `shared/infrastructure/llm/` | `LLMPort`、适配器工厂、DeepSeek 适配器、`FakeLLMAdapter` | 组长 |
| `shared/infrastructure/db/` | Base、Session、13 张表 SQLAlchemy 模型 | 组长 |
| `shared/infrastructure/memory/`、`retrieval/` | `MemoryPort` / `RetrievalPort` 及其默认实现 | 组长 |
| `shared/infrastructure/web/` | 统一响应包裹 `ok()`（`{code,message,data,traceId}`） | 组长 |
| `shared/infrastructure/config.py`、`observability/` | 配置读取、日志与链路 | 组长 |
| `api/contracts/` | 9 个业务接口的请求/响应模型（camelCase，已冻结） | 组长 |
| `api/main.py`、`handlers.py`、`dependencies.py` | FastAPI 实例、全局异常→统一响应、依赖注入 | 组长 |
| `api/routes/health.py` | `GET /api/v1/health` | 组长 |
| `api/routes/{sales,teaching,practice,analytics}.py` | 路由聚合位：组长建位，**各领域 owner 交付自己的 route** | 组长建位 → 领域 owner |
| `contexts/self_practice/**` | 练习/考试用例编排、端口定义、判分汇总与落库 | 组员 1 |
| `contexts/exam_paper_generation/**` | 出题实现（清洗、题量映射、LLM 出题、代码挖空、JSON 容错） | 组员 1 |
| `contexts/exam_grading/**` | 批改实现（客观题确定性判分、主观题 LLM 批改、异常隔离） | 组员 1 |
| `contexts/sales_assistant/**` | 营销客服 6 项能力：意图识别、分类引导、课程推荐、FAQ 问答、线索留资、会话记录 | 组员 2 |
| `contexts/teaching_assistant/**` | 助教 RAG 4 项能力：切块、建库、检索问答、溯源定位 | 组员 3 |
| `contexts/learning_analytics/**` | 学情 3 个只读用例：画像、趋势、薄弱点 | 组员 4 |
| `contexts/admin_console/**` | 后台管理（D-18）：资料上传 / 切块 / 审核 / 建库 / 版本切换、账号权限、审计、检索配置、索引健康、营销会话线索只读 | 组长（契约与 DDL）＋ 后台实现方 |
| `api/contracts/admin.py`、`api/routes/admin.py` | 后台接口契约与路由聚合位 | 组长 |
| DB 表 `kb_documents` / `kb_chunks` / `kb_index_versions` / `kb_retrieval_settings` | 知识库资料、切片、索引版本、检索配置 | 后台实现方（写入） |
| DB 表 `admin_users` / `admin_audit_logs` | 后台账号、操作审计 | 后台实现方（写入） |
| 前端 `mbz-back-front/**` | 后台 SPA：两个资料库管理页 + 9 个运维模块页面 | 后台实现方 |
| DB 表 `leads` | 销售线索落库（组员 2 独占写入） | 组员 2 |
| DB 表 `practice_sessions` / `practice_questions` / `practice_answers` | 练习会话、题目、作答记录落库（组员 1 独占写入） | 组员 1 |
| DB 表 `sales_messages` | 营销客服会话消息落库：**组员 2 独占写入**（D-17 分表，表名即归属，**无 `source` 列**） | 组员 2 |
| DB 表 `teaching_messages` | 助教会话消息落库：**组员 3 独占写入**（D-17 分表，表名即归属，**无 `source` 列**） | 组员 3 |
| DB 表 `chapters` / `documents` / `videos` / `courses` / `students` / `student_courses` / `student_video_progress` | 既有课程系统同步缓存表（只读，外部 ID 原样透传） | 组长 |
| `alembic/versions/` | 迁移链（**唯一 DDL 出口**） | 组长 |
| `scripts/seed_data.py` | 课程/章节/视频/学生/FAQ 种子数据 | 组长 |
| `scripts/build_chunks.py` | 通用课件切块器 → `data/chunks.jsonl`（组员 2 复用） | 组员 3 |
| `tests/` | 跨域集成测试（种子与迁移、接口冒烟） | 组长 |
| `data/docs/`、`data/faq.md` | 课件 Markdown / FAQ 语料 | 组长 |
| 前端 `src/types/` | TS 类型（与 02 文档一致） | 组长 |
| 前端 `src/api/http.ts` | axios 实例：统一 baseURL `/api/v1`、解包、错误提示 | 组长 |
| 前端 `src/api/{sales,teaching,practice,analytics}.ts` | 各域接口封装 | 对应领域 owner |
| 前端 `src/components/{ChatWindow,QuestionRenderer,ResultPanel}.vue` | 公共组件（props 契约由组长冻结） | 组长 |
| 前端 `src/views/practice*`、`src/views/exam*` | 自主练习页、章节考试页 | 组员 1 |
| 前端 `src/views/chat/SalesChatPanel.vue` | 对话页营销标签（营销窗口） | 组员 2 |
| 前端 `src/views/chat/TeachingChatPanel.vue` | 对话页答疑标签（答疑窗口） | 组员 3 |
| 前端 `src/views/chat/ChatPage.vue` | 对话页外壳（双标签 + 按标签鉴权） | 组长 |
| 前端 `src/views/portal/` | 门户官网首页 + 登录页（对外获客层） | 组长 |
| 前端 `src/views/workspace/` | 登录后工作台（需求功能目录 + 入口中枢） | 组长 |
| 前端 `src/views/placeholder/` | 占位页骨架（owner 交付后替换为自己的页面） | 组长 |
| 前端 `src/config/` | 页面结构单一数据源：导航配置 + 需求功能目录 | 组长 |
| 前端 `src/views/analytics*` | 学情看板页 | 组员 4 |
| 前端 `src/stores/{sales,teaching,practice,analytics}.ts` | 各域 store | 对应领域 owner |
| 前端 `src/stores/useSession.ts` | 跨域共享状态（如 studentId） | 组长 |

> **D-18 提醒**：后台管理**只做**两个资料库管理与 9 个运维模块（账号权限、检索调试、审核发布、操作审计、切片编辑、课程章节绑定、检索配置、索引健康、营销会话线索只读）；`admin_console` 不得依赖其他 context，其他 context 也不得依赖它。
> **D-19 提醒**：检索统一走 `shared` 的 `RetrievalPort`，按 **集合（`sales_kb` / `teaching_kb`）+ active 版本** 加载，版本切换即失效重载；索引不可用时显式空检索 + ERROR 日志，不静默降级。
> **D-17 提醒**：会话消息**分表存储** —— 营销落 `sales_messages`（组员 2 独占写入）、助教落 `teaching_messages`（组员 3 独占写入）。
> 系统内**没有 `source` 列，也不存在 `conversationSource` 枚举**，归属由表名表达；两张表的 ORM 模型文件在 `shared/infrastructure/db/models/`（组长维护），写入权限按上表划分。

### 1.3 各角色的授权范围

| 角色 | 可自由修改 | 必须先问组长 |
|---|---|---|
| 组长 | `shared/`、`api/`、`alembic/`、`scripts/seed_data.py`、`.importlinter`、`pyproject.toml`、前端骨架与公共组件、`src/types/`、前端 `src/layouts/`、`src/config/`、`src/views/portal/`、`src/views/workspace/` | —— |
| 组员 1 练习闭环 | `contexts/self_practice/`、`contexts/exam_paper_generation/`、`contexts/exam_grading/`、`src/api/practice.ts`、练习页 / 考试页 | DDL、端口签名、`api/contracts/` |
| 组员 2 营销客服 | `contexts/sales_assistant/`、`src/api/sales.ts`、营销 tab 组件 | DDL、接口契约、`api/routes/sales.py` 聚合位 |
| 组员 3 答疑助教 | `contexts/teaching_assistant/`、`src/api/teaching.ts`、答疑 tab 组件、`scripts/build_chunks.py` | DDL、接口契约 |
| 组员 4 学情分析 | `contexts/learning_analytics/`、`src/api/analytics.ts`、看板页 | DDL、接口契约 |

> **D-18**：后台实现方可自由修改 `contexts/admin_console/`、`api/routes/admin.py` 的实现部分、`mbz-back-front/` 后台页面；DDL、`api/contracts/admin.py`、`shared/infrastructure/retrieval/`（检索底座改造）必须先问组长。

### 1.4 仓库地图

| 路径 | 内容 | owner |
|---|---|---|
| `docs/` | 小组开发包（00~08，正本在本仓库 `mbz-back/docs/`） | 组长 |
| `maz-project/mbz-back/` | 后端 Git 仓库（`shared/` `api/` `contexts/` `scripts/` `alembic/` `tests/`） | 组长 + 各领域 owner |
| 前端仓库（**待建仓**） | Vue3 工程骨架 + 4 个页面 | 组长建骨架，各领域 owner 写页面 |

## 2. 分层铁律（import-linter 强制，PR 必过）

四层职责（每个四层上下文）：

| 层 | 允许依赖 | 禁止 |
|---|---|---|
| `interface` | application、domain(仅 DTO) | 直接碰 DB、直接调 LLM |
| `application` | domain、shared | 写 SQL、拼 prompt 模板 |
| `domain` | 仅 Python 标准库 + pydantic | import 任何 infra / interface / application / 框架 / SDK |
| `infrastructure` | domain、shared | 反向依赖 interface |

四条契约（`maz-project/mbz-back/.importlinter`）：

- `shared-isolated`：`shared` 不得依赖 `contexts` / `api`
- `contexts-independent`：sales / teaching / analytics / self_practice / **admin_console** 五者之间**不得互相 import**（admin_console 为 D-18 新增，`.importlinter` 需同步补入）
- `producers-one-way`：`exam_paper_generation`、`exam_grading` 只可依赖 `shared` + `self_practice.domain.ports`
- `domain-pure`：任一 context 的 `domain` 层不得依赖 `infrastructure` / `interface` / `application` / `shared.infrastructure`

`domain` 层零依赖黑名单：`sqlalchemy`、`fastapi`、`httpx`、`openai`、`langchain*`、其他 context 的任何模块。
跨上下文协作**只有一种**：端口 + 领域事件（端口定义方：组员 1 的 `self_practice.domain.ports`；生产者单向实现，不反向依赖）。

## 3. 单一出口原则与契约变更流程

| 契约 | 唯一出口 | 冻结时间 |
|---|---|---|
| DDL / 迁移 | 组长（Alembic）—— **别人要加字段 → 提需求给组长，不自己写迁移** | D1 晚 |
| 出题 / 批改端口签名 | 组员 1（`self_practice.domain.ports`） | D1 下午 |
| 9 个接口的请求响应 | 组长（`api/contracts/`） | D1 下午 |
| 字段 / 枚举 / ID / TS 类型 | 组长（02 文档 + `src/types/`） | D1 上午 |
| 前端公共组件 props | 组长（`ChatWindow` / `QuestionRenderer` / `ResultPanel`） | D2 |
| 后台契约（D-18） | 组长（02 文档 §4.3 / §6.5 / §7 + `api/contracts/admin.py`） | 2026-12-11 |

改冻结契约的流程（不可跳过）：提 issue 说明影响 → 组长裁决 → 02 文档 / 契约升版本号 → 双方同步 → PR 里标注版本变化。

## 4. 字段、命名与 ID（不得自造）

- DB `snake_case` / API + TS `camelCase` / 类名 `PascalCase` / 常量 `UPPER_SNAKE` / 布尔 `is|has|can` 前缀 / 时间 `xxxAt` 后缀（`createTime` → `createdAt`）
- 转换只在 Pydantic `alias_generator` 做，**禁止手写两套字段名**
- 枚举唯一来源：02 文档 §3。题型接口值只能是 `multi_choice` / `short_answer` / `scenario` / `code_fill`；接口字段名是 `questionType`，**不用 `type`**；`indefinite` / `essay` 仅作前端渲染分支名，不进接口
- **ID 两类分开**：自建 `pr_ q_ ans_ msg_ lead_ conv_ doc_ chunk_` + 后台 `kbd_ kbc_ kbi_ kbs_ kbt_ adm_ aud_`（D-18）+ `{前缀}_{uuid4().hex[:12]}`；外部透传（`courseId` `chapterId` `videoId` `studentId`）**原样透传、不加工**
- **JS 精度红线**：外部 ID 一律以字符串下发（上游 `id` 形如 `2038618714734256130` 超 `Number.MAX_SAFE_INTEGER`，用 number 会静默丢精度表现为"查不到这条视频"）；前端发请求前断言 `typeof id === 'string'`
- `duration` 是浮点秒，**不取整**；分钟由 `duration/60` 换算

## 5. API 与错误码

- 统一响应 `{code, message, data, traceId}`：`code=0` 成功、`message` 成功固定 `"ok"`、失败时是**可直接展示给用户的中文提示**、无数据时 `data` 为 `null`（不返回 `{}`）、`traceId` 同时回写 `X-Trace-Id`
- HTTP 状态码要真实：400/401/403/404/409/422/429/500/503 与错误码一一对应（表在 `shared/common/exception/codes.py`）
- 业务错误**必须**抛 `AppException` 子类，由 `api/handlers.py` 统一转响应；**禁止** route 里手写 try/except 返回 dict；**禁止**裸 `raise Exception`；**禁止**裸 `except Exception` 吞异常后返回默认值
- 分页统一 `{items, total, page, pageSize}`：`page` 从 1 起，默认 1；`pageSize` 默认 20、上限 100
- 时间：接口 ISO 8601 带时区；存储 UTC；每日限额按**中国时区 UTC+8 自然日**切分（`china_today_start_utc()`）
- 百分制：`totalScore = rawTotal / 题数 × 100`（1 位小数），`fullScore` 恒为 100

## 6. LLM 使用纪律

- **唯一入口** `shared.infrastructure.llm.port.LLMPort`；禁止在 context 里 import `openai` / `langchain` / 任何 SDK
- 测试一律用 `FakeLLMAdapter`，**测试中禁止真实调用 LLM**；密钥只从环境变量读，禁止硬编码 / 进代码库 / 进日志
- LLM 原始响应与原始 prompt **禁止**进日志正文，只记元信息（长度、耗时、token、是否可解析）
- 输出解析：解析失败或缺字段 → **重试 1 次**；再失败 → 丢弃该题 + 结构化日志 `event=llm_parse_failed`，**不让整个流程失败**
- 单题隔离（D-11）：异常题 `isCorrect=false`、`score=0`、`feedback="批改异常，已转人工"`，不影响其他题
- 温度：出题 0.7 / 主观题批改 0.2 / 薄弱点归因 0.5 / 推荐话术 0.6 / 意图分类 0.0；超时 60s，指数退避 1s→2s
- **铁律：能确定性计算的，一律不用 LLM**。题量映射、题型分配、客观题判分、得分汇总与百分制换算、每日限额计数、掌握度统计与排序、会话归组、时间边界 → 必须是纯函数 + 单测

## 7. 测试

- TDD：先写失败测试 → 最小实现 → 重构；每个 public 函数至少 1 条测试
- 分层策略：`domain` 纯函数单测；`application` 注入 Fake 端口/假仓储测编排；`infrastructure` 用 `FakeLLMAdapter` + 独立测试库 `mbz_test`（真实 MySQL 8）；`interface` 用 `TestClient` 冒烟 + 错误码路径
- 覆盖目标 ≥ 80%（`pyproject.toml` 已配 `fail_under = 80`）
- 测试不依赖网络、不依赖真实 LLM、不依赖外部课程系统
- 新增行为必须带测试；全量绿才能开 PR

## 8. Git 与协作

- `main` **受保护，禁止直推**；分支 `feat/{domain}-{short-desc}`、`fix/{domain}-{short-desc}`（例 `feat/sales-lead-capture`）
- 提交信息 Conventional Commits `{type}({scope}): {描述}`；type：feat/fix/refactor/test/docs/chore/perf；scope 白名单：shared/api/sales/teaching/practice/grading/analytics/frontend/deploy
- PR 必须：关联任务卡编号、`pytest` + `lint-imports`（+ ruff）通过、至少 1 人 review（领域 owner 互审，组长终审主干合入）
- 合并用 **squash merge**，主干历史保持线性；每日至少合入一次 `main`，禁止憋三天一次性合
- 不提交：密钥 / `.env`（``.env.example` 除外）、大文件、他人模块的临时改动

## 9. 前端约束

- Vue 3 + Vite + TS + Pinia + Vue Router + Element Plus + Axios + ECharts；组件 `PascalCase.vue`；页面在 `src/views/`、公共组件在 `src/components/`、接口封装在 `src/api/`
- props 一律显式 TS interface，**禁止 `any`**；TS 类型来自 `src/types/`（与 02 文档一致）
- 请求必须走 `src/api/http.ts` 的 axios 实例（baseURL `/api/v1`、统一解包 `{code,message,data,traceId}`、统一错误提示）；**禁止页面内裸 axios**、**禁止页面拼 URL 字符串常量**
- 题型渲染统一 `QuestionRenderer`（按 `questionType` 分支 + `QUESTION_TYPE_BRANCH` 映射），判分展示统一 `ResultPanel`，对话统一 `ChatWindow`；**禁止各页面各写一套**
- store 按域分 `sales` / `teaching` / `practice` / `analytics`，跨域共享状态（如 studentId）放 `useSession`
- 所有列表页必须有 loading / empty / error 三态；错误提示由 axios 拦截器统一弹出，页面不重复弹

## 10. 本期不做（越界即打回）

FR-025~FR-035、课程 / 题目 / 线索 / 学生 CRUD、监控配置中心、题库模式与"换一批"、微服务拆分、真实第三方课程系统对接、BGE-M3 大模型换装、视频文件上传/转码/播放与 `video_annotations` 锚点表 —— **一行不写**。
**向量库例外**：资料库（后台两个库）的向量**存进向量库**（D-12 的 Milvus 实现，部署用 Milvus Lite），不再是本地 `.npy`。范围只限后台资料库链路（`contexts/admin_console`），教学助教自有的 PDF 语料链路不动；换 BGE-M3 本期仍不做。
**D-18 例外**：后台管理仅限两个资料库管理与 9 个已确认运维模块（账号权限、检索调试、审核发布、操作审计、切片编辑、课程章节绑定、检索配置、索引健康、营销会话线索只读），越此范围即打回。
FR / ACC 编号空缺**不复用**，按"未定义即不实现"处理。


**向量库口径（本期已落地）**：
- 检索统一走 `shared/infrastructure/retrieval/` 的 `KbRetrievalPort`（D-12：接口不变，Milvus 是可选实现）；
- 底座由配置 `KB_VECTOR_STORE` 决定：`local`（本地 `.npy`，默认，可离线可测）| `milvus`（向量库）；
- 后台建库与线上检索**必须同底座**，否则会出现"写进向量库、读的还是本地文件"；
- 打分统一 **IP（内积）**口径：向量已归一化，内积 == 余弦，与本地 numpy 点积逐位一致，保护 0.35 / 0.45 阈值语义；
- **每版本一个物理集合**（`sales_kb_v1` / `teaching_kb_v2`），版本切换即换集合，天然生效、可回滚、不需要 DDL；
- **回滚前校验**：切回历史版本前先确认该版本的物理索引还在（向量库集合 / 本地索引目录）；不在就拒绝切换并给中文提示，绝不「切成功但查不到」；
- 索引不可用一律**显式空检索 + ERROR 日志**，绝不静默降级（D-19）。

## 11. 常用命令（Windows PowerShell）

后端（仓库根 `maz-project/mbz-back`）：

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
Get-Service MySQL80          # 本机 MySQL 8（原生服务部署）
Start-Service MySQL80        # 未启动时执行
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m scripts.seed_data
.venv\Scripts\python.exe -m uvicorn api.main:app --reload
.venv\Scripts\python.exe -m api.practice_worker   # 仅生产/多进程：先设 PRACTICE_WORKER_INLINE=false；开发环境由 API 内联启动
.venv\Scripts\python.exe -m pytest -q --cov=shared --cov=api --cov=contexts --cov-report=term-missing
.venv\Scripts\python.exe -m pytest contexts/sales_assistant -q   # 只跑自己领域
.venv\Scripts\lint-imports.exe
.venv\Scripts\ruff.exe check .                                      # 需先 pip install ruff
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
```

数据库只有 **MySQL 8**（不做 SQLite 降级），连接串务必带 `charset=utf8mb4`；跑 pytest 前 MySQL 要在跑（测试库 `mbz_test`）。
前端：`npm install` / `npm run dev` / `npm run build` / `npm run test`（Vitest）。

## 12. 改代码前先查哪份文档

| 我要… | 看 |
|---|---|
| 字段叫什么 / 枚举值 / ID 前缀 / 表结构 | `docs/02-统一字段与数据契约.md` |
| 分层怎么依赖 / 命名 / Git / 错误码 / LLM / 测试怎么写 | `docs/01-统一约束规范.md` |
| 我这个需求做不做 / 谁做 / 优先级 | `docs/00-总览-范围分组与里程碑.md` |
| 我今天干什么 / 交付什么 / 验收项 | `docs/03~07-任务卡-*.md`（对应角色） |
| 需求原文与验收编号 | 需求文档 + 02 文档 §6 |

## 13. 提交前自检清单

- [ ] 没有 import 他人 context 的业务模型（只有端口 + 事件）
- [ ] `domain` 层零框架依赖（无 sqlalchemy / fastapi / httpx / LLM SDK）
- [ ] 字段、枚举、ID 前缀、时间后缀与 02 文档一致，没自造
- [ ] 外部 ID 按字符串处理；`duration` 未取整
- [ ] 响应结构是 `{code,message,data,traceId}`，错误走 `AppException`，HTTP 状态码真实
- [ ] LLM 只经 `LLMPort`；解析失败重试 1 次后丢弃，不炸流程；日志无原始 prompt/响应
- [ ] 能确定性算的没用 LLM
- [ ] 检索底座前后端一致（KB_VECTOR_STORE），建库与检索同底座
- [ ] 新行为有测试；`pytest` 全绿、覆盖率 ≥ 80%、`lint-imports` 通过
- [ ] 只改了属于自己的目录；改契约的已走组长流程并在 PR 里标注
- [ ] 后台改动未越出 D-18 范围；`admin_console` 未依赖其他 context，其他 context 也未依赖它
- [ ] 分支名 / 提交信息符合 Conventional Commits；PR 关联任务卡编号
