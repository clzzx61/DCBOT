"""装载自检：不连 Discord，验证所有 cog 能构造、命令能注册。

用临时库，绝不碰 data/bot.db（以前会重建生产库的知识库索引）。

用法： .venv\\Scripts\\python.exe scripts\\loadtest.py
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

os.environ.setdefault("DISCORD_TOKEN", "dummy-token-for-loadtest")
os.environ.setdefault("LLM_API_KEY", "dummy")

import discord
from discord.ext import commands

from dcbot.ai import LLM
from dcbot.cogs.admin import Admin
from dcbot.cogs.alerts import Alerts
from dcbot.cogs.assistant import Assistant
from dcbot.cogs.cleanup import Cleanup
from dcbot.cogs.collector import Collector
from dcbot.cogs.digest import Digest
from dcbot.cogs.stats import Stats
from dcbot.config import Config
from dcbot.db import Database
from dcbot.kb import sync_kb

EXPECTED = (
    "backfill", "reconcile", "digest", "kb-reload", "bot-stats", "bot-perm",
    "sync", "prune", "status", "who", "export", "reset", "ask", "ids",
)


async def main() -> int:
    ok = True

    def check(name: str, cond: bool, extra: str = "") -> None:
        nonlocal ok
        print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))
        ok = ok and bool(cond)

    cfg = Config.load()
    print(f"配置：前缀={cfg.command_prefix} 时区={cfg.timezone} 范围模式={cfg.scope.mode}")
    print(f"      对账={cfg.scope.reconcile_minutes}min 回填={cfg.scope.backfill_days}天")

    tmp = Path(tempfile.mkdtemp(prefix="dcbot-load-"))
    db = Database(tmp / "loadtest.db")
    llm = LLM(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model,
              cfg.llm_small_model, cfg.llm_timeout)
    chunks = sync_kb(db, cfg.kb_path)      # 读真实知识库，写临时库

    intents = discord.Intents.default()
    intents.message_content = True
    intents.members = True
    bot = commands.Bot(command_prefix=cfg.command_prefix, intents=intents, help_command=None)
    bot.cfg = cfg      # type: ignore[attr-defined]
    bot.db = db        # type: ignore[attr-defined]
    bot.llm = llm      # type: ignore[attr-defined]

    cogs = (Collector(bot), Assistant(bot), Digest(bot), Admin(bot),
            Stats(bot), Alerts(bot), Cleanup(bot))
    for cog in cogs:
        try:
            await bot.add_cog(cog)
            print(f"  PASS  装载 {type(cog).__name__}")
        except Exception as exc:                          # noqa: BLE001
            print(f"  FAIL  装载 {type(cog).__name__}: {exc}")
            ok = False

    names = sorted(c.name for c in bot.commands)
    print("  命令：", ", ".join(names))
    check("知识库非空", chunks > 0, f"{chunks} chunks")
    check("命令数 >= 12", len(names) >= 12, f"{len(names)}")

    for expect in EXPECTED:
        check(f"命令 {expect} 已注册", expect in names)

    check("collector 已装载", any("Collector" in c.qualified_name for c in bot.cogs.values()))
    check("跑的是临时库", str(db.path).startswith(str(tmp)), str(db.path))

    # 取消定时任务，避免测试进程留着 loop
    # 注意：discord.py 的 Cog.cog_unload 是协程，直接调用会留 RuntimeWarning，
    # 这里只针对我们自己起的 tasks.loop 取消。
    for cog in cogs:
        for attr in ("_reconciler", "_runner"):
            loop = getattr(cog, attr, None)
            if loop is not None:
                loop.cancel()

    await llm.close()
    db.close()
    await bot.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("结果：" + ("装载正常" if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
