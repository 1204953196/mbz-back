# data —— 本地静态资料

| 文件/目录 | 内容 | 归属 |
|---|---|---|
| `docs/*.md` | 课件 Markdown（保留标题与代码块，章节考试依赖代码块判定是否出代码题） | 组员3 维护 |
| `faq.md` | 售前 FAQ 语料 | 组员2 维护 |
| `sales_courses.json` | 2026-12-11 核验的 38 门官网课程，供本地 MySQL 初始化 | 课程目录 |
| `chunks.jsonl` | 课件切块结果（检索用，由 `scripts/build_chunks.py` 生成） | 组员3 生成 |
| — | 数据库不在这里：全量 MySQL 8，见 `docs/部署手册.md` §3 | 组长维护 |
