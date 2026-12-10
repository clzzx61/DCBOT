"""通用小工具：文本切分、中文分词与 FTS5 查询构造。"""

from __future__ import annotations

import os
import re

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def detect_proxy() -> str:
    """从环境变量探测可用的 HTTP 代理。

    取 PROXY_URL 优先，其次 HTTPS_PROXY / HTTP_PROXY。
    含 '*' 的条目（如 NO_PROXY 里的 127.0.0.1:*）会让 httpx 解析崩溃，
    这里直接跳过。
    """
    for name in ("PROXY_URL", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = (os.getenv(name) or "").strip()
        if not value or "*" in value:
            continue
        return value
    return ""


def clean(text: str) -> str:
    return _CTRL.sub("", text or "").strip()


def split_text(text: str, limit: int = 1900) -> list[str]:
    """按行切分长文本，保证每段不超过 limit。"""
    text = (text or "").strip()
    if not text:
        return []
    parts: list[str] = []
    buf = ""
    for para in text.split("\n"):
        if len(buf) + len(para) + 1 > limit:
            if buf:
                parts.append(buf)
                buf = ""
            while len(para) > limit:
                parts.append(para[:limit])
                para = para[limit:]
            buf = para
        else:
            buf = f"{buf}\n{para}" if buf else para
    if buf:
        parts.append(buf)
    return parts


def tokenize_cjk(text: str) -> str:
    """把中文切成重叠 bigram，英文/数字原样保留，统一用空格分隔。

    为什么要这么做：FTS5 的 trigram 分词器只索引 3 字序列，
    「退款」这种两字词永远检索不到；bigram + unicode61 能覆盖
    1~N 字的中文查询，代价是索引体积约翻倍。
    """
    text = text or ""
    out: list[str] = []
    pos = 0
    for m in _CJK_RUN.finditer(text):
        out.append(text[pos : m.start()])
        run = m.group(0)
        if len(run) == 1:
            out.append(run)
        else:
            out.append(" ".join(run[i : i + 2] for i in range(len(run) - 1)))
        pos = m.end()
    out.append(text[pos:])
    return " ".join(" ".join(out).split())


def fts_query(query: str, max_terms: int = 24) -> str | None:
    """把自然语言问题转成 FTS5 可用的 OR 查询。"""
    tokens = tokenize_cjk(query).split()
    seen: set[str] = set()
    uniq: list[str] = []
    for tok in tokens:
        tok = tok.strip()
        if not tok:
            continue
        # 单个 ASCII 字符是噪音，单个汉字保留
        if len(tok) == 1 and tok.isascii():
            continue
        if tok in seen:
            continue
        seen.add(tok)
        uniq.append(tok)
        if len(uniq) >= max_terms:
            break
    if not uniq:
        return None
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in uniq)


def iso(ts: float | None) -> str:
    from datetime import datetime, timezone

    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
