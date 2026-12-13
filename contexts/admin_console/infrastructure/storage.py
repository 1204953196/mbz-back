"""上传文件落盘（本地磁盘）。

落盘路径写进 kb_documents.storage_path，形如 data/kb/uploads/{kbType}/{documentId}.{ext}，
相对仓库根目录，便于部署迁移。
"""

from __future__ import annotations

from pathlib import Path

from shared.infrastructure.config import get_settings


def repo_root() -> Path:
    """仓库根目录（shared/infrastructure/... 往上三层）。"""
    return Path(__file__).resolve().parents[3]


def kb_root() -> Path:
    """知识库根目录（配置 kb_index_root；相对路径按仓库根解析）。

    不能用「相对当前工作目录」的路径：进程换个目录启动，
    上传目录和索引目录就会分家，检索时读不到刚建的版本。
    """
    configured = Path(get_settings().kb_index_root)
    if configured.is_absolute():
        return configured
    return repo_root() / configured


class LocalFileStorage:
    """本地文件存储。"""

    def __init__(self, root: str | Path | None = None) -> None:
        base = Path(root) if root else kb_root() / "uploads"
        self._root = base

    @property
    def root(self) -> Path:
        return self._root

    def save(
        self, *, kb_type: str, document_id: str, file_name: str, content: bytes
    ) -> str:
        """落盘并返回相对仓库根的路径。"""
        suffix = Path(file_name).suffix.lower().lstrip(".")
        target_dir = self._root / kb_type
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{document_id}.{suffix}"
        target.write_bytes(content)
        try:
            return target.relative_to(repo_root()).as_posix()
        except ValueError:
            return target.as_posix()

    def read(self, storage_path: str) -> bytes:
        return self.resolve(storage_path).read_bytes()

    def remove(self, storage_path: str) -> None:
        path = self.resolve(storage_path)
        if path.exists():
            path.unlink()

    @staticmethod
    def resolve(storage_path: str) -> Path:
        """相对路径按仓库根解析；绝对路径原样使用。"""
        path = Path(storage_path)
        if path.is_absolute():
            return path
        return repo_root() / path
