"""通用 Markdown 切块器 CLI（06 任务卡 §3）。

本模块是 `scripts/build_chunks.py` 的可复用实现；根脚本只需一行包装：

    from contexts.teaching_assistant.infrastructure.build_chunks import main

    if __name__ == "__main__":
        raise SystemExit(main())
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from contexts.teaching_assistant.domain.chunking import split_markdown
from contexts.teaching_assistant.infrastructure.chunk_io import write_chunks_jsonl
from shared.common.util.id_util import new_document_id


def _stable_chapter_id(doc_id: str) -> str:
    digest = hashlib.md5(doc_id.encode("utf-8")).hexdigest()[:12]
    return f"cha_{digest}"


def _default_title(markdown: str, input_path: Path) -> str:
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("# ") and not stripped.startswith("## "):
            return stripped[2:].strip() or input_path.stem
    return input_path.stem


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="Markdown 课件切块器（通用，可复用于 FAQ）")
    parser.add_argument("--input", required=True, help="输入 Markdown 文件")
    parser.add_argument("--out", required=True, help="输出 JSONL 文件")
    parser.add_argument("--doc-id", default=None, help="文档 ID；缺省生成 doc_xxx")
    parser.add_argument("--chapter-id", default=None, help="章节 ID；缺省生成 cha_xxx")
    parser.add_argument("--title", default=None, help="文档标题；缺省取一级标题或文件名")
    args = parser.parse_args(argv)

    input_path = Path(args.input)
    markdown = input_path.read_text(encoding="utf-8")
    doc_id = args.doc_id or new_document_id()
    chapter_id = args.chapter_id or _stable_chapter_id(doc_id)
    title = args.title or _default_title(markdown, input_path)
    chunks = split_markdown(markdown, doc_id=doc_id, chapter_id=chapter_id, title=title)
    count = write_chunks_jsonl(chunks, args.out)
    print(f"wrote {count} chunks to {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
