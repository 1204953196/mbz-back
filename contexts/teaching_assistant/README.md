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

- **切块**：按 `#` / `##` / `###` 标题层级切分，保留 `headingPath`；单块 ≤ 800 字；相邻块 50 字重叠；每块含 `chunkId` / `text` / `headingPath` / `chapterId` / `docId` / `title`。
- **检索**：走 `shared.infrastructure.retrieval.port.RetrievalPort`，HTTP / CLI 默认使用 `VectorRetrievalImpl`（本地 PDF 向量索引，集合名 `teaching_assistant_pdfs`）。
- **检索不可用时的降级**：索引缺失或 embedding 模型加载失败 → `get_vector_retrieval` 打 **ERROR** 日志并返回 `UnavailableRetrieval`（一律空结果）。**刻意不退回 `data/chunks.jsonl` 等通用语料**——那是别的课程内容，混用会答非所问。
- **低置信度兜底**：无有效片段或 LLM 输出解析失败时，返回固定话术 `FALLBACK_ANSWER`，`answered=false`，`sources=[]`，绝不编造课件外内容。
- **多轮上下文**：答疑前读取同会话最近 `HISTORY_LIMIT` 条消息（`list_recent_messages`），注入 prompt 用于理解指代与追问；历史只用于理解，不作为课件依据。读历史失败自动降级为单轮问答。
- **追问补全（短期记忆的关键）**：`domain/query.py` 是纯函数——问句以「它/这个/刚才…」开头或含指代词时，把上一轮用户问题拼进检索查询（`build_retrieval_query`），否则原样使用。不调用 LLM 改写，结果确定可单测。命中后日志记 `event=teaching_query_rewritten`。
- **会话记录**：每轮落 `user` + `assistant` 两条到 `teaching_messages`。按 D-17 **分表存储，无 `source` 列**；assistant 的 `sources` 存 JSON 数组（camelCase：`chapterId/title/headingPath/text/score`）。
- **落库失败不丢答案**：仓库把 `SQLAlchemyError` 包成 `ConversationStoreException`；写失败时用例记 `event=teaching_persist_failed` 并**照常返回答案**（token 已花，不因落库失败丢掉结果）。
- **权限**：本期只校验 `studentId` 非空（不允许游客）；登录 token / 课程答疑权限校验待后续接入。
- **历史分页**：`ConversationRepositoryPort` 提供 `list_messages` / `list_conversations` / `list_recent_messages`（后者仅供多轮上下文内部使用），**不新增 HTTP 路由**（02 文档冻结的 9 个接口里没有历史接口）。
- **top_k / 阈值**：默认值在 `domain/constants.py`，用例构造参数可覆盖；接入时可由 `Settings.retrieval_threshold` 等配置注入。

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

如果需要在仓库根提供任务卡要求的 `scripts/build_chunks.py`，根脚本只需一行包装（当前改动范围限定在 `contexts/teaching_assistant/**`，故未创建）：

```python
from contexts.teaching_assistant.infrastructure.build_chunks import main

if __name__ == "__main__":
    raise SystemExit(main())
```

## 调试台（浏览器，推荐手工验收）

启动服务后直接打开：

```text
http://127.0.0.1:8000/api/v1/teaching/console
```

页面能力：

- 顶部状态条：当前 `LLM_PROVIDER` / 模型名 / 检索阈值 / topK / 向量索引块数与页数（读 `manifest.json`，不触发模型加载）/ 落库库名 / **会话表是否可用**（不可用时页面直接提示先 `alembic upgrade head`，否则没有多轮记忆）；
- 「预热索引」按钮：`POST /console/probe` 真实加载一次索引与 embedding 模型，返回 `available` 与耗时（首次约 8~10 秒，点过之后首个提问就快了）；
- 对话区：逐轮提问，展示 `answer`、`answered`、耗时、`traceId`、原始 JSON；
- 溯源面板：`chapterId` / `headingPath` / `score`（带比例条）/ 片段原文，逐条可展开；
- `answered=false` 会标黄并提示“固定兜底”，一眼区分“没检索到”与“模型瞎编”。

配套接口（均 `include_in_schema=False`，`app_env=prod/production` 时返回 404）：

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/v1/teaching/console` | 调试台页面 |
| GET | `/api/v1/teaching/console/status` | provider / 阈值 / 索引统计 / 会话表可用性 |
| POST | `/api/v1/teaching/console/probe` | 加载索引并返回可用性与耗时 |
| POST | `/api/v1/teaching/console/ask?threshold=&topK=` | 同契约的答疑，但可临时覆盖阈值与 topK（页面上的「阈值」「topK」输入框） |

排查提示：`answered=false` 且 `sources=[]` 有两种完全不同的原因，看服务端日志的 `reason`：

- `reason=no_chunks`：检索真的没命中（调低阈值或换课件里的说法复测）；
- `reason=llm_parse_failed`：检索命中了，但 LLM 输出没解析出 `answer`（例如 `LLM_PROVIDER=fake` 时 FakeLLM 默认返回 `{}`）。这种情况把 provider 切到 `deepseek` 即可。

页面同源，不需要额外前端工程或 CORS 配置；`LLM_PROVIDER=fake` 时页面会提示“回答是假数据，检索与落库是真的”。

## 答疑 CLI（推荐手工联调）

不连 MySQL、不调用真实大模型，一条命令就能看到答案 + 溯源：

```powershell
python -m contexts.teaching_assistant.cli `
  --question "goroutine 是什么？" `
  --dry-run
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
- 默认 `LLM_PROVIDER=fake`，使用 `FakeLLMAdapter` 的离线演示回答，**不调用真实 LLM**；
- 答疑代码路径本身一定会经过 `LLMPort`，测试里注入的是 Fake；只有设置 `LLM_PROVIDER=deepseek` 且提供 `DEEPSEEK_API_KEY` 才会走真实网络调用；
- `data/chunks.jsonl` 不存在时会自动回退到 `data/docs/*.md`。

## HTTP 接线

`api/routes/teaching.py` 已接入本用例（`get_llm` / `get_session` / `get_vector_retrieval` 三个依赖），
等价写法如下（供排查时对照）：

```python
from fastapi import Depends
from sqlalchemy.orm import Session

from api.contracts.teaching import TeachingAskRequest
from api.dependencies import get_llm, get_retrieval, get_session
from contexts.teaching_assistant.application.ask import AnswerQuestionUseCase
from contexts.teaching_assistant.infrastructure.repository import SqlAlchemyConversationRepository
from contexts.teaching_assistant.interface.presenter import to_payload
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.retrieval.port import RetrievalPort
from shared.infrastructure.web.response import ok


def ask(
    request: TeachingAskRequest,
    session: Session = Depends(get_session),
    llm: LLMPort = Depends(get_llm),
    retrieval: RetrievalPort = Depends(get_retrieval),
) -> dict:
    use_case = AnswerQuestionUseCase(
        llm=llm,
        retrieval=retrieval,
        repository=SqlAlchemyConversationRepository(session),
    )
    result = use_case.execute(
        conversation_id=request.conversation_id,
        student_id=request.student_id,
        question=request.message,
    )
    return ok(to_payload(result)).to_payload()
```

响应 `data` 与 02 文档 §6.4 逐字一致：`{answer, sources, answered}`。

## 测试

```powershell
.venv\Scripts\python.exe -m pytest contexts/teaching_assistant -q
```

- `test_chunking.py`：标题层级 / 800 字 / 50 重叠 / headingPath / 确定性 ID。
- `test_ask_usecase.py`：Fake LLM + Fake 检索 + 内存仓库，覆盖无命中、低置信、LLM 解析失败、引用解析、空参数、多轮历史注入与截断、历史读失败降级、落库失败不丢答案。
- `test_repository.py`：真实 MySQL 8（复用根 `tests/conftest.py` 的 `db_session`），覆盖写入、按学员过滤、会话分组、分页、最近消息、读写异常包装。
- `test_vector_retrieval.py`：注入假 embedder 的余弦检索，以及索引缺失 / 模型加载失败时返回 `UnavailableRetrieval` 的两条降级分支。
- `test_chunk_cli.py`：切块 CLI 产物可被 `LocalRetrievalImpl` 检索。
- `test_cli.py`：答疑 CLI 的 dry-run、JSON 输出、低置信度兜底。
- `test_presenter.py`：camelCase 溯源字段。

## 依赖约束

- 不得 import 其他 context 的业务模型（只走端口 + 领域事件）。
- domain 层不得 import `sqlalchemy` / `fastapi` / `httpx` / 任何 LLM SDK。
- 业务常量集中在 `domain/constants.py`，禁止魔法数字散落。
- 业务异常必须继承 `shared.common.exception.base.AppException` 的语义化子类。
