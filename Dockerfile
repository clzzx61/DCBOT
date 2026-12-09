FROM python:3.13-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

COPY dcbot ./dcbot
COPY config ./config
COPY knowledge ./knowledge
COPY scripts ./scripts

RUN mkdir -p /app/data

CMD ["python", "-m", "dcbot.main"]
