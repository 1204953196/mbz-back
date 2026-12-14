# teaching_assistant

> 归属：组员3　｜　职责：课件 RAG 答疑 / 溯源 / 助教会话记录

## 四层结构

```
teaching_assistant/
├── cli.py            # 答疑命令行（组合根，手工联调）
├── domain/           # 实体、值对象、业务规则、端口
│   ├── constants.py  # 切块/检索/兜底话术常量
│   ├── models.py     # Chunk / SourceRef / AnswerResult / 会话模型
│   ├── chunking.py   # Markdown 切块纯函数
│   ├── prompts.py    # 答疑 prompt（只依据给定片段回答）
│   └── ports.py      # ConversationRepositoryPort
├── application/      # 用例编排
│   └── ask.py        # AnswerQuestionUseCase：检索 -> 回答 -> 落会话
├── infrastructure/   # repository / adapter / CLI
│   ├── repository.py # teaching_messages 仓库（组员3 独占写入）
│   ├── chunk_io.py   # chunks.jsonl 写入
│   └── build_chunks.py # 通用 Markdown 切块器 CLI
├── interface/        # routes.py / schemas.py
│   └── presenter.py  # 领域结果 -> 02 文档 §6.4 的 data 结构
└── tests/            # 本领域测试
```

| 层 | 允许依赖 | 禁止 | 职责 |
|---|---|---|---|
| `interface` | application, domain(仅 DTO) | 直接碰 DB、直接调 LLM | 解析请求、校验 schema、调 application、序列化响应 |
| `application` | domain, shared | 写 SQL、拼 prompt 模板 | 用例编排：加载聚合 → 调端口 → 持久化 → 返回 |
| `domain` | 仅 Python 标准库 + pydantic | import infra/interface/application/shared.infrastructure | 实体、值对象、业务规则、端口定义 |
| `infrastructure` | domain, shared | 反向依赖 interface | Repository 实现、Adapter 实现、LLM/DB/检索具体接入 |

## 已实现口径

- **切块（Markdown）**：按 `#` / `##` / `###` 标题层级切分，保留 `headingPath`；单块 ≤ 800 字（`CHUNK_MAX_CHARS`）；相邻块 50 字重叠（`CHUNK_OVERLAP_CHARS`）；每块含 `chunkId` / `text` / `headingPath` / `chapterId` / `docId` / `title`。
- **切块（PDF 课件）**：`infrastructure/pdf_ingest.py` 按页抽取后滑窗切块，默认 `max_chars=800`、`overlap=80`；embedding 用本地 `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`（CPU + `local_files_only=True`），产物落 `docs/vector_index/`（`chunks.jsonl` / `embeddings.npy` / `manifest.json`）。**两套切块参数彼此独立**：Markdown 重叠 50、PDF 重叠 80。
- **检索（两条链路）**：
  1. `teaching_kb` 已发布 active 版本时，HTTP 优先走后台资料库（集合 `teaching_kb`，D-19），底座由 `KB_VECTOR_STORE` 决定：`local`（默认，本地 `.npy`）或 `milvus`（部署用 Milvus Lite；只影响后台资料库链路，PDF 索引链路不动）；
  2. 没有 active 版本（新环境还没迁库）→ 打 `event=kb_legacy_index_fallback` **ERROR** 日志，回落到既有 PDF 索引 `VectorRetrievalImpl`（集合 `teaching_assistant_pdfs`），日志给出 `scripts/import_teaching_corpus.py` 迁库提示，不做无声降级。
  阈值 / topK 来自 `kb_retrieval_settings`：助教库阈值下限 `0.45`（`TEACHING_MIN_THRESHOLD`），topK 默认 `5`；后台改配置读时生效。
- **二级检索（fallback）**：一级阈值（默认 0.45）一个片段都没命中、且 `fallback_threshold=0.30`（`FALLBACK_SCORE_THRESHOLD`）确实更低时，自动降到 0.30 再检索一次，把候选片段交给 LLM 裁决相关性。命中时记 `retrievalPass=fallback` + `event=teaching_retrieval_second_pass`，正常路径为 `retrievalPass=primary`。0.30 只是"候选下限"而非回答阈值——无关问题常落在 0.26~0.37，最终是否回答仍由 LLM 依据片段判定，避免把噪音当答案。
- **检索不可用时的降级**：
  - PDF 链路：索引缺失或 embedding 模型加载失败 → `get_vector_retrieval` 打 ERROR 并返回 `UnavailableRetrieval`（空结果），**刻意不退回 `data/chunks.jsonl` 等通用语料**——那是别的课程内容；
  - `teaching_kb` 链路：有 active 版本但底座（Milvus / 本地索引）不可用 → 显式空检索 + ERROR，**不回落到 PDF 旧索引**（D-19：不静默降级）。
- **无命中兜底**：两级检索都为空 → 固定话术 `FALLBACK_ANSWER`，`answered=false`、`sources=[]`，不调 LLM，`reason=no_chunks`，绝不编造课件外内容。
- **LLM 不可用 / 输出不可解析兜底**：检索命中但 LLM 抛 `LLMUnavailableException`，或 `request_json` 重试 1 次后仍返回 `None` → **不报错**，直接返回最相关片段的课件原文摘录：`EXTRACT_NOTICE` + 片段（超 `EXTRACT_MAX_CHARS=300` 字截断加 `…`）+ `（依据：headingPath/title）`，`answered=true`、`sources=[该片段]`，`reason=llm_unavailable` / `llm_parse_failed`。摘录确定、可溯源，`answered=true` 表示"有内容可看"。
- **多轮上下文**：答疑前读取同会话最近 `HISTORY_LIMIT` 条消息（`list_recent_messages`），注入 prompt 用于理解指代与追问；历史只用于理解，不作为课件依据。读历史失败自动降级为单轮问答。
- **追问补全（短期记忆的关键）**：`domain/query.py` 是纯函数。判据是"去掉虚词与提问套话后还剩不剩实义内容"（`residual_content`）：
  1. 指代词开头（它/该/此/刚才…）→ 追问；
  2. 含指代标记（这个/那个/上一条…）→ 追问；
  3. 去虚词后不剩实义（`有什么作用`、`优点呢`、`怎么用`）→ 追问；
  4. 仍剩主题词（`MVC架构有什么优点` 剩 `MVC架构`）→ 自带主题，不补全。

  追问时把**最近一条自带主题的提问**（`topic_anchor`，跳过本身也是追问的句子）拼进检索查询（`build_retrieval_query`）；历史里没有主题句时不拼接。不调用 LLM 改写，结果确定可单测；命中后日志记 `event=teaching_query_rewritten`。
- **短期记忆的归属与边界**：按 `conversationId + studentId` 归属（**不按时间**），取最近 `HISTORY_LIMIT=6` 条；时间只用于排序，目前**没有过期时间窗**（换 `conversationId` 即视为新会话）。
- **会话记录**：每轮落 `user` + `assistant` 两条到 `teaching_messages`。按 D-17 **分表存储，无 `source` 列**；assistant 的 `sources` 存 JSON 数组（camelCase：`chapterId/title/headingPath/text/score`）。
- **落库失败不丢答案**：仓库把 `SQLAlchemyError` 包成 `ConversationStoreException`；写失败时用例记 `event=teaching_persist_failed` 并**照常返回答案**（token 已花，不因落库失败丢掉结果）。
- **权限**：本期只校验 `studentId` 非空（不允许游客）；登录 token / 课程答疑权限校验待后续接入。
- **历史分页**：`ConversationRepositoryPort` 提供 `list_messages` / `list_conversations` / `list_recent_messages`（后者仅供多轮上下文内部使用），**不新增 HTTP 路由**（02 文档冻结的 9 个接口里没有历史接口）。
- **top_k / 阈值**：HTTP 走 `_effective_config()` → `load_kb_settings("teaching")`，有配置行用行值、无行用默认（阈值下限 0.45、topK=5）；`/console/ask` 的 `threshold/topK` 参数可临时覆盖。CLI / 用例仍可用 `domain/constants.py` 的 `VECTOR_SCORE_THRESHOLD=0.45`、`FALLBACK_SCORE_THRESHOLD=0.30`、`DEFAULT_TOP_K=5`；`fallback_threshold=None` 可关闭二级检索。

## 资料库与 Milvus（可选底座）

- 迁库：`python -m scripts.import_teaching_corpus`（先 `alembic upgrade head`；后台发布 active 版本后 HTTP 才会优先用 `teaching_kb`）；
- 选择底座：`KB_VECTOR_STORE=local`（默认，本地 `.npy`）/ `milvus`；Milvus 还需 `MILVUS_URI`（部署用 Milvus Lite，换完整版只改这里）、`MILVUS_TIMEOUT`；
- 后台建库与线上检索必须同底座，切换后要重建索引；
- 教学自有 PDF 索引链路不变：`docs/vector_index` + `VectorRetrievalImpl`，不要求 Milvus。

## 切块 CLI

在仓库根目录运行：

```powershell
.venv\Scripts\python.exe -m contexts.teaching_assistant.infrastructure.build_chunks `
  --input data/docs/go-basics.md `
  --out data/chunks.jsonl `
  --doc-id doc_demo `
  --chapter-id cha_demo `
  --title "Go 后端开发实战"
```

FAQ 等通用语料可复用同一脚本：

```powershell
.venv\Scripts\python.exe -m contexts.teaching_assistant.infrastructure.build_chunks `
  --input data/faq.md `
  --out data/chunks/sales_faq.jsonl `
  --chapter-id faq
```

`--doc-id` / `--chapter-id` 缺省时分别生成 `doc_xxx` / `cha_xxx`。产物每行同时包含顶层字段和 `metadata`，可直接被 `LocalRetrievalImpl` 读取。

仓库根已提供任务卡要求的 `scripts/build_chunks.py`，内容是一行转发：

```python
from contexts.teaching_assistant.infrastructure.build_chunks import main

if __name__ == "__main__":
    raise SystemExit(main())
```

用法与上面的 `python -m contexts...build_chunks` 完全一致，例如：

```powershell
python -m scripts.build_chunks `
  --input data/docs/go-basics.md `
  --out data/chunks.jsonl `
  --doc-id doc_demo `
  --chapter-id cha_demo
```

## 调试台（浏览器，推荐手工验收）

在仓库根目录启动后端（端口按 `8001`，与前端 Vite 代理一致；依赖没装齐会先报 `No module named uvicorn` / `python-multipart`）：

```powershell
python -m pip install -r requirements-dev.txt
python -m uvicorn api.main:app --reload --port 8001
```

启动后直接打开：

```text
http://127.0.0.1:8001/api/v1/teaching/console
```

> 端口跟随 `uvicorn --port`；前端 Vite 代理固定指向 `8001`。

页面能力：

- 顶部状态条：当前 `LLM_PROVIDER` / 模型名 / 检索阈值 / topK（取 `kb_retrieval_settings`）/ 向量索引块数与页数（读 `manifest.json`，不触发模型加载）/ 落库库名 / **会话表是否可用**（不可用时页面直接提示先 `alembic upgrade head`，否则没有多轮记忆）；
- 「预热索引」按钮：`POST /console/probe` 真实加载一次索引与 embedding 模型，返回 `available` 与耗时（首次约 10~20 秒，取决于 CPU；点过之后首个提问就快了）；
- 对话区：逐轮提问，展示 `answer`、`answered`、耗时、`traceId`、原始 JSON；
- 溯源面板：`chapterId` / `headingPath` / `score`（带比例条）/ 片段原文，逐条可展开；
- `answered=false` 会标黄并提示“固定兜底”，一眼区分“没检索到”与“模型瞎编”；走二级检索时打「二级检索（低阈值候选）」标签；LLM 不可用/不可解析的原文摘录 `answered=true`，但 `reason` 会直接写明“已用课件原文摘录”。

配套接口（均 `include_in_schema=False`，`app_env=prod/production` 时返回 404）：

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/v1/teaching/console` | 调试台页面 |
| GET | `/api/v1/teaching/console/status` | provider / 阈值 / 索引统计 / 会话表可用性 |
| POST | `/api/v1/teaching/console/probe` | 加载索引并返回可用性与耗时 |
| POST | `/api/v1/teaching/console/ask?threshold=&topK=&fallbackThreshold=` | 同契约的答疑，但可临时覆盖主阈值、topK 与二级阈值 |

排查提示：`/console/ask` 响应里的 `debug.reason` 会直接给出本轮真实原因（页面也会显示「原因 …」），`debug.retrievalPass` 说明有没有走二级检索：

- `reason=no_chunks`：两级检索都没命中（耗时通常 < 100 ms，因为没调 LLM），`answered=false`、`sources=[]`——调低阈值或换课件里的说法复测；
- `reason=llm_fallback`：检索命中了、LLM 也调用了，但模型判定片段不足以回答，返回固定话术，`answered=false`（耗时通常 0.5~1.5 s）；
- `reason=llm_unavailable`：检索命中了，但 LLM 调用不可用，**已退化为课件原文摘录**，`answered=true`、`sources=[命中的片段]`；
- `reason=llm_parse_failed`：检索命中了，但 LLM 输出没解析出 `answer`（例如 `LLM_PROVIDER=fake` 时 FakeLLM 默认返回 `{}`），同样退化为原文摘录，`answered=true`；
- `reason=empty_answer`：模型返回空白 `answer`，退回固定话术，`answered=false`。

`debug` 里还带 `retrievalQuery`（追问补全后真正用于检索的句子）、`historyCount`（读到几条历史）、`retrievalPass`（`primary` / `fallback`）以及 `threshold` / `fallbackThreshold` / `topK`，是排查"为什么没命中"最快的入口。

页面同源，不需要额外前端工程或 CORS 配置；`LLM_PROVIDER=fake` 时页面会提示“回答是假数据，检索与落库是真的”。

## 答疑 CLI（推荐手工联调）

`--dry-run` 只表示不写 MySQL；是否调用真实模型由 `LLM_PROVIDER` / `--provider` 决定。仓库 `.env` 当前是 `deepseek`，想完全离线请显式加 `--provider fake`：

```powershell
python -m contexts.teaching_assistant.cli `
  --question "goroutine 是什么？" `
  --dry-run `
  --provider fake
```

输出形如：

```text
问题：goroutine 是什么？
是否回答：True
答案：（FakeLLM 演示）已根据检索到的课件片段生成回答；配置 DEEPSEEK_API_KEY 可切换真实模型。
溯源：
  [1] cha_xxx | 并发 | 第2章 > goroutine | score=0.52
      原文：goroutine 是 Go 的轻量级并发单元。
LLM：fake（离线演示，未调用真实 LLM）
会话：conversationId=conv_demo, studentId=stu_demo
落库：dry-run，未写 MySQL
```

常用参数：

```powershell
# 写真实 MySQL（默认读 DATABASE_URL）
python -m contexts.teaching_assistant.cli --question "goroutine 是什么？"

# 指定测试库
python -m contexts.teaching_assistant.cli `
  --question "goroutine 是什么？" `
  --database-url "mysql+pymysql://mbz:mbzpass@127.0.0.1:3307/mbz_test?charset=utf8mb4"

# 输出机器可读 JSON
python -m contexts.teaching_assistant.cli --question "goroutine 是什么？" --dry-run --json

# 用真实 DeepSeek（需要 key，会产生费用）
$env:LLM_PROVIDER="deepseek"
$env:DEEPSEEK_API_KEY="sk-..."
python -m contexts.teaching_assistant.cli --question "goroutine 是什么？" --dry-run
```

说明：
- `--provider fake` 或环境 `LLM_PROVIDER=fake` 时使用 `FakeLLMAdapter`，**不调用真实 LLM**；
- 仓库 `.env` 当前是 `LLM_PROVIDER=deepseek`，CLI 不加 `--provider fake` 会走真实 DeepSeek（需要 key、会产生费用）；
- `--retrieval local` 且 `data/chunks.jsonl` 不存在时会回退到 `data/docs/*.md`；`--retrieval vector` 使用 PDF 向量索引；
- **CLI 每次都是新进程**，会重新加载 embedding 模型（约 10~20 秒），所以单次 CLI 提问比常驻服务慢很多；常驻服务只有冷启动这一次。

## 耗时与冷启动（排查“LLM 慢”）

- **首次请求 / 每次新进程**：加载 embedding 模型约 10~20 秒（日志 `event=embedder_load` / `Loading SentenceTransformer`），这部分与 DeepSeek 无关；
- **常驻服务热态**：检索毫秒级 + 一次 DeepSeek 约 1~3 秒；
- **CLI 每次都是新进程** → 每次都要冷加载；`--reload` 改代码后的首问、`--workers N` 的每个 worker 也会各冷一次；
- `KB_VECTOR_STORE=milvus` 时若 Milvus 未启动/不可达，会等 `MILVUS_TIMEOUT`（默认 60 秒），比 LLM 慢得多；默认 `local` 不受影响；
- 排查入口：调试台点「预热索引」，或对比日志里 `HTTP Request: POST https://api.deepseek.com/...` 与 `event=teaching_answer` 的时间差。

## HTTP 接线

`api/routes/teaching.py` 的实际接线（契约接口与调试台共用同一套用例）：

- `get_session`：MySQL 会话；
- `get_llm`：按 `LLM_PROVIDER` 分派 `FakeLLMAdapter` / `DeepSeekAdapter`；
- `get_retrieval_dep`：`teaching_kb` 有 active 版本 → 后台资料库检索（`KB_VECTOR_STORE=local|milvus`）；没有 active 版本 → 回落 `get_vector_retrieval()` 的 PDF 索引。

路由内 `_run_ask` 统一构造 `AnswerQuestionUseCase`，阈值/topK 由 `_effective_config()` 从 `kb_retrieval_settings` 读取。响应 `data` 与 02 文档 §6.4 逐字一致：`{answer, sources, answered}`。

## 测试

```powershell
.venv\Scripts\python.exe -m pytest contexts/teaching_assistant -q
```

- `test_chunking.py`：标题层级 / 800 字 / 50 重叠 / headingPath / 确定性 ID。
- `test_pdf_chunking.py` / `test_build_vector_index.py`：PDF 滑窗切块（800 字 / 80 重叠）与索引构建（注入假 embedder，不碰真实模型）。
- `test_query.py`：追问补全纯函数（指代、虚词、主题锚点）。
- `test_ask_usecase.py`：Fake LLM + Fake 检索 + 内存仓库，覆盖无命中、二级检索摘回低分候选、LLM 不可用摘录、LLM 解析失败摘录、低置信固定话术、引用解析、空参数、多轮历史注入与截断、历史读失败降级、落库失败不丢答案。
- `test_repository.py`：真实 MySQL 8（复用根 `tests/conftest.py` 的 `db_session`），覆盖写入、按学员过滤、会话分组、分页、最近消息、读写异常包装。
- `test_vector_retrieval.py`：注入假 embedder 的余弦检索，以及索引缺失 / 模型加载失败时返回 `UnavailableRetrieval` 的两条降级分支。
- `test_console_route.py`：调试台状态 / probe / ask，含 `debug.reason` 与阈值覆盖。
- `test_chunk_cli.py`：切块 CLI 产物可被 `LocalRetrievalImpl` 检索。
- `test_cli.py`：答疑 CLI 的 dry-run、JSON 输出、低置信度兜底。
- `test_presenter.py`：camelCase 溯源字段。

## 依赖约束

- 不得 import 其他 context 的业务模型（只走端口 + 领域事件）。
- domain 层不得 import `sqlalchemy` / `fastapi` / `httpx` / 任何 LLM SDK。
- 业务常量集中在 `domain/constants.py`，禁止魔法数字散落。
- 业务异常必须继承 `shared.common.exception.base.AppException` 的语义化子类。
