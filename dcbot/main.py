"""入口：python -m dcbot.main"""

from __future__ import annotations

import asyncio
import logging
import sys

import discord
from discord.ext import commands

from .ai import LLM
from .checks import NotOwner
from .cogs.admin import Admin
from .cogs.alerts import Alerts
from .cogs.assistant import Assistant
from .cogs.cleanup import Cleanup
from .cogs.collector import Collector
from .cogs.digest import Digest
from .cogs.stats import Stats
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
    log.info(
        "采集范围：mode=%s 排除频道=%s 排除分类=%s 包含频道=%s",
        cfg.scope.mode,
        len(cfg.scope.exc_channels),
        len(cfg.scope.exc_categories),
        len(cfg.scope.inc_channels),
    )
    log.info("模型：%s（%s）时区：%s", cfg.llm_model, cfg.llm_base_url, cfg.timezone)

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

    synced_once = False

    @bot.event
    async def on_ready() -> None:
        nonlocal synced_once
        log.info("已登录：%s (%s)，服务器 %s 个", bot.user, bot.user.id, len(bot.guilds))
        if cfg.sync_commands and not synced_once:
            synced_once = True
            try:
                if cfg.sync_guild_id:
                    guild = discord.Object(id=cfg.sync_guild_id)
                    bot.tree.copy_global_to(guild=guild)
                    synced = await bot.tree.sync(guild=guild)
                else:
                    synced = await bot.tree.sync()
                log.info("斜杠命令已同步：%s 条（改命令后用 !sync 重同步）", len(synced))
            except Exception:                             # noqa: BLE001
                log.exception("斜杠命令同步失败")

    @bot.event
    async def on_command_error(ctx: commands.Context, error: Exception) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, NotOwner):
            await ctx.reply(f"{error}", ephemeral=True, mention_author=False)
            return
        if isinstance(error, commands.CheckFailure):
            await ctx.reply("没有权限执行这个命令。", ephemeral=True, mention_author=False)
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.reply(
                f"缺少参数：`{error.param.name}`", ephemeral=True, mention_author=False
            )
            return
        if isinstance(error, commands.BadArgument):
            await ctx.reply(f"参数不对：{error}", ephemeral=True, mention_author=False)
            return
        log.exception("命令执行失败", exc_info=error)
        try:
            await ctx.reply(
                f"执行出错：`{type(error).__name__}`", ephemeral=True, mention_author=False
            )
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
