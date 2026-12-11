"""临时脚本：检查 PDF 页数、文本量与提取耗时。"""

from __future__ import annotations

import time
from pathlib import Path

import fitz

pdf_dir = Path("contexts/teaching_assistant/docs/pdfs")
for path in sorted(pdf_dir.glob("*.pdf")):
    doc = fitz.open(path)
    started = time.perf_counter()
    text = "\n".join(page.get_text("text") for page in doc)
    elapsed = time.perf_counter() - started
    preview = " ".join(text.split())[:100]
    print(
        f"{path.name}\tpages={doc.page_count}\tchars={len(text)}\t"
        f"time={elapsed:.2f}s\tpreview={preview!r}"
    )
    doc.close()
