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
| `interface` | application, domain(仅 DTO) | 直接碰 DB、直接调 LLM | 解析请求、校验 schema、调 application、序列化响应 |
| `application` | domain, shared | 写 SQL、拼 prompt 模板 | 用例编排：加载聚合 → 调端口 → 持久化 → 返回 |
| `domain` | 仅 Python 标准库 + pydantic | import infra/interface/application/shared.infrastructure | 实体、值对象、业务规则、端口定义 |
| `infrastructure` | domain, shared | 反向依赖 interface | Repository 实现、Adapter 实现、LLM/DB/检索具体接入 |

## 端口

- 端口契约见 `domain/ports.py`（组长 D1 冻结，勿私自改动）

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
