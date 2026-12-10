# exam_paper_generation

> 归属：组员1　｜　职责：出题生产者：实现 self_practice.domain.ports.QuestionGenerationPort

## 二层结构

```
exam_paper_generation/
├── domain/           # 领域模型与纯函数
├── infrastructure/   # 端口实现
└── tests/            # 本领域测试
```

## 实现契约

- 只能依赖 `shared` + `self_practice.domain.ports`
- **不得**依赖其他 context（import-linter `producers-one-way` 强制）
- 必须实现端口：`QuestionGenerationPort`（plan_counts / generate / generate_chapter_exam）

## 测试

```powershell
.venv\Scripts\python.exe -m pytest contexts/exam_paper_generation -q
```
