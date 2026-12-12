"""资料解析：PDF 逐页取文，Markdown / TXT 直读。

扫描件（无文本层）会解析出空页，调用方据此报错，不静默入库。
"""

from __future__ import annotations

from pathlib import Path

from contexts.admin_console.domain.constants import FILE_EXT_PDF
from shared.common.exception.base import BusinessRuleViolationException
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class LocalDocumentParser:
    """把上传文件解析成 [(页码, 文本)]。"""

    def parse(self, *, storage_path: str, file_ext: str) -> list[tuple[int, str]]:
        path = Path(storage_path)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[3] / path
        if not path.exists():
            raise BusinessRuleViolationException("上传文件已丢失，请重新上传")
        if file_ext == FILE_EXT_PDF:
            return self._parse_pdf(path)
        return self._parse_text(path)

    @staticmethod
    def _parse_pdf(path: Path) -> list[tuple[int, str]]:
        try:
            try:
                import pymupdf
            except ImportError:  # pragma: no cover - 兼容旧版 import 名
                import fitz as pymupdf
        except ImportError as exc:  # pragma: no cover - 依赖缺失时的显式失败
            raise BusinessRuleViolationException(
                "服务端未安装 PDF 解析组件，无法解析 PDF 资料"
            ) from exc
        pages: list[tuple[int, str]] = []
        try:
            with pymupdf.open(path) as document:
                for index, page in enumerate(document, start=1):
                    pages.append((index, page.get_text() or ""))
        except Exception as exc:  # noqa: BLE001 - PDF 损坏要给出可读原因
            logger.error(
                "event=kb_pdf_parse_failed", file_name=path.name, error_type=type(exc).__name__
            )
            raise BusinessRuleViolationException(
                "PDF 解析失败，文件可能已损坏或被加密"
            ) from exc
        if not any(text.strip() for _page, text in pages):
            raise BusinessRuleViolationException(
                "这份 PDF 没有可提取的文字层（可能是扫描件），请上传文字版或改用 Markdown/TXT"
            )
        return pages

    @staticmethod
    def _parse_text(path: Path) -> list[tuple[int, str]]:
        text = path.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            raise BusinessRuleViolationException("文件内容为空，请重新上传")
        return [(1, text)]
