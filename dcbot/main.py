"""入口：python -m dcbot.main"""

from __future__ import annotations

import asyncio
import logging
import sys

import discord
from discord.ext import commands

from .ai import LLM
from .cogs.admin import Admin
from .cogs.alerts import Alerts
from .cogs.stats import Stats
from .cogs.assistant import Assistant
from .cogs.cleanup import Cleanup
from .cogs.collector import Collector
from .cogs.digest import Digest
from .config import Config
from .db import Database
from .kb import sync_kb

log = logging.getLogger("dcbot")


async def run() -> None:
    cfg = Config.load()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("discord.http").setLevel(logging.WARNING)

    db = Database(cfg.db_file)
    llm = LLM(
        base_url=cfg.llm_base_url,
        api_key=cfg.llm_api_key,
        model=cfg.llm_model,
        small_model=cfg.llm_small_model,
        timeout=cfg.llm_timeout,
        proxy=cfg.proxy_url,
    )
    chunks = sync_kb(db, cfg.kb_path)
    log.info("数据库：%s", cfg.db_file)
    log.info("知识库：%s（%s 个分块）", cfg.kb_path, chunks)

    intents = discord.Intents.default()
    intents.message_content = True
    intents.members = True
    intents.guilds = True

    bot = commands.Bot(
        command_prefix=cfg.command_prefix,
        intents=intents,
        help_command=None,
        proxy=cfg.proxy_url or None,
    )
    bot.cfg = cfg            # type: ignore[attr-defined]
    bot.db = db              # type: ignore[attr-defined]
    bot.llm = llm            # type: ignore[attr-defined]

    @bot.event
    async def on_ready() -> None:
        log.info("已登录：%s (%s)，服务器 %s 个", bot.user, bot.user.id, len(bot.guilds))
        if cfg.sync_commands:
            try:
                synced = await bot.tree.sync()
                log.info("斜杠命令已同步：%s 条", len(synced))
            except Exception:                             # noqa: BLE001
                log.exception("斜杠命令同步失败")

    @bot.event
    async def on_command_error(ctx: commands.Context, error: Exception) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.MissingPermissions):
            await ctx.reply("需要「管理服务器」权限。", ephemeral=True)
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.reply(f"缺少参数：`{error.param.name}`", ephemeral=True)
            return
        log.exception("命令执行失败", exc_info=error)
        try:
            await ctx.reply(f"执行出错：`{type(error).__name__}: {error}`", ephemeral=True)
        except discord.HTTPException:
            pass

    async with bot:
        await bot.add_cog(Collector(bot))
        await bot.add_cog(Assistant(bot))
        await bot.add_cog(Digest(bot))
        await bot.add_cog(Admin(bot))
        await bot.add_cog(Stats(bot))
        await bot.add_cog(Alerts(bot))
        await bot.add_cog(Cleanup(bot))
        try:
            await bot.start(cfg.token)
        finally:
            await llm.close()
            db.close()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("已停止")


if __name__ == "__main__":
    sys.exit(main())
