# syntax=docker/dockerfile:1
# 码帮智 · 教育智能体平台 —— 后端运行镜像
#
# 构建：docker build -t mbz-back:latest .
# 运行：docker run --rm -p 8000:8000 --env-file .env mbz-back:latest

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 先装依赖，利用镜像层缓存（依赖变动才重建这一层）
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# 再拷代码，代码改动不重装依赖
COPY . .

# 数据目录可写（切块产物等本地文件；数据库在 MySQL，不落这里）
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# 健康检查打真实业务端点（不是端口探测）
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4).status==200 else 1)"

# 入口：迁移 -> 种子数据 -> uvicorn
CMD ["python", "-m", "scripts.startup"]
