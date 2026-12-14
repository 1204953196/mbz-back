# learning_analytics

> 归属：组员4　｜　职责：学习画像 / 掌握度趋势 / 薄弱点归因（只读消费练习数据）

## 四层结构

```
learning_analytics/
├── domain/           # 实体、值对象、业务规则、端口
├── application/      # 用例编排
├── infrastructure/   # repository / adapter
├── interface/        # routes.py / schemas.py
└── tests/            # 本领域测试
```

| 层 | 允许依赖 | 禁止 | 职责 |
|---|---|---|---|
| `interface` | application, domain(仅 DTO) | 直接碰 DB、直接调 LLM、重算统计口径 | 解析请求、校验 schema、调 application、序列化响应 |
| `application` | domain, shared | 写 SQL、拼 prompt 模板 | 用例编排：加载聚合 → 调端口 → 持久化 → 返回 |
| `domain` | Python 标准库 + pydantic + `shared.common.util`（纯工具，无 IO） | import infra/interface/application/shared.infrastructure | 实体、值对象、业务规则、端口定义 |
| `infrastructure` | domain, shared | 反向依赖 interface | Repository 实现、Adapter 实现、LLM/DB/检索具体接入 |

## 事件驱动链路

学情分析是下游消费者，不在 application 或 interface 中直接查询上游表：

```
练习 / 批改 / 答疑事实
        ↓
EventSource（infrastructure，可替换适配器）
        ↓ AnalyticsEvent
AnalyticsEventPort（domain 统一事件端口）
        ↓
AnalyticsProjector（application 消费者）
        ↓ 幂等消费 event_id
学情投影 AnalyticsSnapshot
        ↓
GetAnalytics + LLM 薄弱点归因
        ↓
API
```

- `domain/events.py`：学情自己的事件契约，不 import 其他 context。
- `application/project.py`：消费事件、去重并生成学情投影。
- `infrastructure/event_source.py`：当前把已持久化事实重放为领域事件；
  接入统一事件总线后，新增一个实现 `AnalyticsEventPort` 的 adapter 即可。
  事件源不校验 `students` 是否存在：**本地未同步的学生 = 空画像（200）**，
  不是 404，前端据此显示 empty 态与 "—"。
- `infrastructure/repository.py`：只组装事件订阅和投影读取，不再直接拼 SQL。
- `interface/dependencies.py`：为请求装配事件源、消费者、投影和归因端口。

答疑事件类型作为未来扩展保留，但 FR-022～FR-024 不使用答疑数据，因此当前
事件源不读取 `teaching_messages`，消费者也显式忽略这两类事件。

## 口径要点（对外承诺）

- 正确率 = 答对数 / 已判分作答数；无样本时返回 `null`，不是 0。
- 趋势按「章节 × 中国时区自然日」聚合，每章节最多返回最近 30 个点
  （`TREND_POINT_LIMIT_PER_CHAPTER`），避免长周期学生撑爆响应。
- 薄弱点：原始正确率 **严格小于 60%**，按正确率升序取前 3（同分作答多者优先）。
- 薄弱点 `reason` 的兜底文案按数据可得性分四档降级（见 docs/07 §2.3）：
  数据齐全时给出样本量、最弱题型、错题主题与分档动作；作答不足 3 题时只提示积累数据。
  同一输入必得同一输出，不依赖 LLM。

## API 端点

- 端点见 `api/routes/` 中对应的冻结契约

## 测试

```powershell
.venv\Scripts\python.exe -m pytest contexts/learning_analytics -q
```

## 依赖约束

- 不得 import 其他 context 的业务模型（只走端口 + 领域事件）
- domain 层不得 import `sqlalchemy` / `fastapi` / `httpx` / 任何 LLM SDK
- 业务常量集中在 `domain/constants.py`，禁止魔法数字散落
- 业务异常必须继承 `shared.common.exception.base.AppException` 的语义化子类
