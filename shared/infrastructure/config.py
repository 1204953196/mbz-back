"""应用配置（pydantic-settings）。

铁律：密钥只从环境变量 / .env 读，禁止硬编码、禁止写入代码库、禁止进日志。

数据库口径：**只支持 MySQL 8**，不提供 SQLite 回退。
连接串有两种给法（优先级从高到低）：
1. `DATABASE_URL` 直接给完整连接串（容器部署用这个）；
2. 给 `MYSQL_HOST / MYSQL_PORT / MYSQL_USER / MYSQL_PASSWORD / MYSQL_DATABASE`
   五件套，由本类拼成 `mysql+pymysql://...?charset=utf8mb4`（本地开发用这个）。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus, urlsplit, urlunsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: MySQL 连接串必须带的字符集参数，漏了中文会二次编码变乱码
MYSQL_CHARSET = "utf8mb4"
MAX_DEEPSEEK_CALLS = 2_000_000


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
    # 缺省按生产处理，避免漏配 APP_ENV 时误开内联 Worker；本地 .env 显式写 dev。
    app_env: str = "prod"
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    api_prefix: str = "/api/v1"

    # --- 数据库（MySQL 8，唯一口径）---
    # 留空表示"用下面的 MYSQL_* 五件套拼装"；显式给值则优先用它
    database_url: str = ""
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "mbz"
    mysql_password: str = ""
    mysql_database: str = "mbz"
    sql_echo: bool = False

    # --- 连接池 ---
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_recycle: int = 3600
    db_pool_timeout: int = 30

    # --- LLM ---
    llm_provider: str = "fake"
    llm_model: str = "deepseek-flash"
    llm_timeout: float = 60.0
    llm_max_retries: int = 1
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_api_key: str | None = Field(default=None, repr=False)
    deepseek_call_limit: int = Field(default=MAX_DEEPSEEK_CALLS, ge=0, le=MAX_DEEPSEEK_CALLS)
    deepseek_usage_file: Path = Path(__file__).resolve().parents[2] / ".deepseek-usage" / "calls"

    course_api_mode: Literal["local", "http"] = "local"
    course_api_base_url: str | None = None

    # --- 检索 ---
    retrieval_collection: str = "courseware"
    retrieval_threshold: float = 0.35
    chunks_file: str = "data/chunks.jsonl"

    # --- 后台资料库（D-18 / D-19）---
    #: embedding 模型：本地离线跑，不做真实 Milvus/BGE-M3 部署（D-12）
    kb_embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    #: 是否允许运行时联网下载模型权重；默认关闭，保证生产可离线、可复现
    kb_embedding_allow_download: bool = False
    #: 索引与上传文件的根目录（相对仓库根）
    kb_index_root: str = "data/kb"
    #: 切块口径：上限 800 字、相邻块重叠 50 字
    kb_chunk_max_chars: int = 800
    kb_chunk_overlap_chars: int = 50
    #: 单文件上限 50MB
    kb_max_file_size: int = 50 * 1024 * 1024
    #: 检索配置默认值（可在后台按库改，改后读时生效）
    kb_default_threshold: float = 0.35
    kb_default_top_k: int = 5
    kb_max_top_k: int = 20
    #: 后台登录令牌有效期（秒）
    admin_token_ttl_seconds: int = 8 * 60 * 60

    # --- 向量库（D-12：Milvus 是可选增强，接口不变）---
    #: 检索底座：local（本地 .npy，默认，可离线）| milvus（向量库）
    kb_vector_store: Literal["local", "milvus"] = "local"
    #: Milvus 地址（kb_vector_store=milvus 时必填），例如 http://milvus:19530
    milvus_uri: str = ""
    #: Milvus 鉴权口令（完整版 Milvus 用；只从环境变量读，不写日志）
    milvus_token: str | None = Field(default=None, repr=False)
    #: Milvus 连接与调用超时（秒）
    milvus_timeout: float = 60.0

    # --- CORS ---
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @model_validator(mode="after")
    def _compose_database_url(self) -> Settings:
        """没给完整连接串时，用 MYSQL_* 五件套拼一个。

        口令不写死在这里：留空则连接串里不带密码（容器 / 环境变量注入更安全）。
        """
        if not self.database_url:
            user = quote_plus(self.mysql_user)
            password = quote_plus(self.mysql_password)
            auth = f"{user}:{password}" if password else user
            self.database_url = (
                f"mysql+pymysql://{auth}@{self.mysql_host}:{self.mysql_port}"
                f"/{self.mysql_database}?charset={MYSQL_CHARSET}"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS 白名单（逗号分隔）。"""
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def is_mysql(self) -> bool:
        """本项目只跑 MySQL。"""
        return self.database_url.startswith("mysql")

    @property
    def safe_database_url(self) -> str:
        """脱敏连接串：口令打码，专供日志与启动横幅使用。"""
        parts = urlsplit(self.database_url)
        if not parts.password:
            return self.database_url
        host = parts.netloc.rsplit("@", 1)[-1]
        user = parts.username or ""
        return urlunsplit(
            (parts.scheme, f"{user}:***@{host}", parts.path, parts.query, parts.fragment)
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取全局配置单例（带缓存）。"""
    return Settings()


def reload_settings() -> Settings:
    """清缓存后重新读取配置（测试用）。"""
    get_settings.cache_clear()
    return get_settings()
