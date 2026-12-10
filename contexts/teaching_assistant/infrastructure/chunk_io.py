"""chunks.jsonl 写入（切块产物落文件，不污染业务表）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from contexts.teaching_assistant.domain.models import Chunk


def write_chunks_jsonl(chunks: Sequence[Chunk], output_path: str | Path) -> int:
    """把切块写入 JSONL，返回写入条数。"""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in chunks:
            handle.write(json.dumps(chunk.to_record(), ensure_ascii=False))
            handle.write("\n")
    return len(chunks)
