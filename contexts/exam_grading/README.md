# exam_grading

> 归属：组员1　｜　职责：批改生产者：实现 self_practice.domain.ports.GradingPort

## 二层结构

```
exam_grading/
├── domain/           # 领域模型与纯函数
├── infrastructure/   # 端口实现
└── tests/            # 本领域测试
```

## 实现契约

- 只能依赖 `shared` + `self_practice.domain.ports`
- **不得**依赖其他 context（import-linter `producers-one-way` 强制）
- 必须实现端口：`GradingPort`（grade）

## 测试

```powershell
.venv\Scripts\python.exe -m pytest contexts/exam_grading -q
```
