# sales_assistant

> 归属：组员2　｜　职责：售前咨询 / 课程推荐 / 留资 / 客服会话记录

## 四层结构

```
sales_assistant/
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

组长交接记录。主干 `8029b03eb9ac4f8ac2cc0458a04985ff0281f403` 的 [CourseApiPort](domain/ports.py) 已按 02 §5.3 核对，课程适配器共用此定义。

```python
def get_all_subject(self) -> list[dict]: ...
def get_front_course_list(self, subject_id: str, sub_subject_id: str) -> list[dict]: ...
```

换一级方向时，领域规则会清除旧二级，并按新一级复核本轮提供的二级。两级分类均有效后，才会给出查课动作。

## API 端点

- 端点见 `api/routes/` 中对应的冻结契约

## 测试

```powershell
.venv\Scripts\python.exe -m pytest contexts/sales_assistant -q
```

## 依赖约束

- 不得 import 其他 context 的业务模型（只走端口 + 领域事件）
- domain 层不得 import `sqlalchemy` / `fastapi` / `httpx` / 任何 LLM SDK
- 业务常量集中在 `domain/constants.py`，禁止魔法数字散落
- 业务异常必须继承 `shared.common.exception.base.AppException` 的语义化子类
