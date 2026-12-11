FROM python:3.13-slim

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install -i "$PIP_INDEX_URL" -r requirements.txt

COPY dcbot ./dcbot
COPY config ./config
COPY knowledge ./knowledge
COPY scripts ./scripts

RUN useradd -m -u 10001 dcbot \
    && mkdir -p /app/data \
    && chown -R dcbot:dcbot /app
USER dcbot

# 心跳由 Collector 每次对账写入；15 分钟内没更新视为失活
HEALTHCHECK --interval=5m --timeout=10s --start-period=90s --retries=3 \
    CMD python -c "import os,sys,time; p='/app/data/.heartbeat'; sys.exit(0 if os.path.exists(p) and time.time()-os.path.getmtime(p)<900 else 1)"

CMD ["python", "-m", "dcbot.main"]
