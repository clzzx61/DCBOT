"""命令行问答：不连 Discord，直接走「检索 → 拼上下文 → 模型回答」。

用途：调知识库、验证模型连通、看召回质量。

用法：
    .venv\\Scripts\\python.exe scripts\\ask.py 怎么改默认端口
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from dcbot.ai import LLM
from dcbot.config import Config
from dcbot.db import Database
from dcbot.prompts import ANSWER_USER, build_answer_system
from dcbot.relevance import answerable


def build_blocks(db: Database, query: str, cfg: Config):
    kb = db.search_kb(query, cfg.kb_top_k)
    msgs = db.search_messages(query, cfg.msg_top_k)

    lines = []
    for i, row in enumerate(kb, 1):
        lines.append(f"[K{i}] {row['path']} › {row['heading']}\n{row['body'].strip()}")
    kb_block = "\n\n".join(lines) if lines else "（知识库无命中）"

    ctx = []
    for i, row in enumerate(msgs, 1):
        label = db.label_for(row["channel_id"], row["thread_id"])
        ctx.append(f"[C{i}] {label} {row['author_name']}: {(row['content'] or '')[:150]}")
    ctx_block = "\n".join(ctx) if ctx else "（无相关历史讨论）"

    evidence = [r["body"] for r in kb] + [(r["content"] or "") for r in msgs]
    return kb_block, ctx_block, kb, evidence


async def main() -> int:
    question = " ".join(sys.argv[1:]).strip()
    if not question:
        print("用法: python scripts/ask.py <问题>")
        return 1

    cfg = Config.load()
    db = Database(cfg.db_file)
    llm = LLM(
        cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model,
        cfg.llm_small_model, cfg.llm_timeout, cfg.proxy_url,
    )

    t = time.time()
    kb_block, ctx_block, kb, evidence = build_blocks(db, question, cfg)
    ok, cov = answerable(question, evidence, cfg.min_answer_coverage)
    print(f"问题：{question}")
    print(f"召回：知识库 {len(kb)} 条  覆盖率 {cov:.2f}  "
          f"{'可回答' if ok else '证据不足（线上会转人工）'}  ({time.time() - t:.2f}s)")
    for i, row in enumerate(kb[:5], 1):
        print(f"   K{i} {row['path']} › {row['heading']}")
    print()

    prompt = ANSWER_USER.format(
        kb=kb_block, context=ctx_block, author="本机用户", question=question
    )
    t = time.time()
    try:
        answer = await llm.chat(
            [
                {"role": "system", "content": build_answer_system(cfg.system_persona)},
                {"role": "user", "content": prompt},
            ],
            temperature=cfg.llm_temperature,
            max_tokens=cfg.llm_max_tokens,
        )
    except Exception as exc:                              # noqa: BLE001
        print(f"❌ 模型调用失败：{type(exc).__name__}: {exc}")
        await llm.close()
        db.close()
        return 1

    print(f"回答（{time.time() - t:.1f}s）：")
    print("-" * 60)
    print(answer)
    print("-" * 60)

    await llm.close()
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
