"""知识库：把 knowledge/ 目录下的 md / txt 切块入库。"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Iterator

from .db import Database

log = logging.getLogger(__name__)

SUPPORTED = {".md", ".markdown", ".txt", ".rst"}
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def _split_long(text: str, max_chars: int, overlap: int) -> Iterator[str]:
    text = text.strip()
    while len(text) > max_chars:
        cut = text.rfind("\n", 0, max_chars)
        if cut < max_chars // 2:
            cut = text.rfind("。", 0, max_chars)
        if cut < max_chars // 2:
            cut = max_chars
        yield text[:cut].strip()
        text = text[max(0, cut - overlap):].strip()
    if text:
        yield text


def parse_file(path: Path, root: Path, max_chars: int = 1100, overlap: int = 120) -> list[dict]:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log.warning("读取失败 %s: %s", path, exc)
        return []

    rel = str(path.relative_to(root)).replace("\\", "/")
    mtime = path.stat().st_mtime
    stem = path.stem

    sections: list[tuple[str, list[str]]] = [(stem, [])]
    for line in raw.splitlines():
        m = _HEADING.match(line)
        if m:
            sections.append((m.group(2).strip() or stem, []))
        else:
            sections[-1][1].append(line)

    docs: list[dict] = []
    for heading, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        for chunk in _split_long(body, max_chars, overlap):
            docs.append(
                {
                    "path": rel,
                    "heading": f"{stem} › {heading}" if heading != stem else stem,
                    "body": chunk,
                    "mtime": mtime,
                }
            )
    return docs


def sync_kb(db: Database, kb_dir: Path) -> int:
    """重建知识库索引，返回分块数。"""
    if not kb_dir.exists():
        kb_dir.mkdir(parents=True, exist_ok=True)
        log.info("知识库目录不存在，已创建空目录：%s", kb_dir)
        return db.replace_kb([])

    docs: list[dict] = []
    for path in sorted(kb_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED:
            continue
        # 路径中任意一段以下划线或点开头，都视为内部文件（模板 / 素材 / 原始导出）
        rel_parts = path.relative_to(kb_dir).parts
        if any(part.startswith(("_", ".")) for part in rel_parts):
            continue
        docs.extend(parse_file(path, kb_dir))
    count = db.replace_kb(docs)
    log.info("知识库已索引：%s 个文件 / %s 个分块", len({d["path"] for d in docs}), count)
    return count
