# data —— 本地静态资料

| 文件/目录 | 内容 | 归属 |
|---|---|---|
| `docs/*.md` | 课件 Markdown（保留标题与代码块，章节考试依赖代码块判定是否出代码题） | 组员3 维护 |
| `faq.md` | 售前 FAQ 语料 | 组员2 维护 |
| `chunks.jsonl` | 课件切块结果（检索用，由 `scripts/build_chunks.py` 生成） | 组员3 生成 |
| `mbz.db` | SQLite 本地库（由 `alembic upgrade head` + 种子脚本生成） | 组长维护 |
