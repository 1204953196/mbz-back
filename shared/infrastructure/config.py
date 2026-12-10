"""应用配置（pydantic-settings）。

铁律：密钥只从环境变量 / .env 读，禁止硬编码、禁止写入代码库、禁止进日志。
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """全局配置。字段名与环境变量同名（小写）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- 应用 ---
    app_name: str = "mbz-back"
    app_env: str = "dev"
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    api_prefix: str = "/api/v1"

    # --- 数据库 ---
    database_url: str = "sqlite:///./data/mbz.db"
    sql_echo: bool = False

    # --- LLM ---
    llm_provider: str = "fake"
    llm_model: str = "deepseek-chat"
    llm_timeout: float = 60.0
    llm_max_retries: int = 1
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_api_key: str | None = Field(default=None, repr=False)

    # --- 检索 ---
    retrieval_collection: str = "courseware"
    retrieval_threshold: float = 0.35
    chunks_file: str = "data/chunks.jsonl"

    # --- CORS ---
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS 白名单（逗号分隔）。"""
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取全局配置单例（带缓存）。"""
    return Settings()


def reload_settings() -> Settings:
    """清缓存后重新读取配置（测试用）。"""
    get_settings.cache_clear()
    return get_settings()
