"""管理命令：知识库重载、统计、权限自检。"""

from __future__ import annotations

import logging

import discord
from discord.ext import commands

from ..kb import sync_kb

log = logging.getLogger(__name__)


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db

    @commands.hybrid_command(name="kb-reload", description="重新索引 knowledge/ 目录（管理员）")
    @commands.has_guild_permissions(manage_guild=True)
    async def kb_reload(self, ctx: commands.Context) -> None:
        await ctx.defer(ephemeral=True)
        count = sync_kb(self.db, self.cfg.kb_path)
        await ctx.reply(f"知识库已重建：**{count}** 个分块。", ephemeral=True)

    @commands.hybrid_command(name="bot-stats", description="查看采集与知识库统计")
    async def show_stats(self, ctx: commands.Context) -> None:
        s = self.db.stats()
        await ctx.reply(
            "**运行统计**\n"
            f"消息：`{s['messages']}`\n"
            f"频道：`{s['channels']}`　帖子：`{s['threads']}`\n"
            f"知识库分块：`{s['kb_chunks']}`\n"
            f"已生成简报：`{s['digests']}`\n"
            f"模型：`{self.cfg.llm_model}`　简报频道：`{self.cfg.digest_channel_id or '未配置'}`",
            ephemeral=True,
        )

    @commands.hybrid_command(name="bot-perm", description="自检 Bot 在各频道的读消息权限")
    async def check_perm(self, ctx: commands.Context) -> None:
        if ctx.guild is None:
            await ctx.reply("只能在服务器内使用。", ephemeral=True)
            return
        me = ctx.guild.me
        readable: list[str] = []
        blocked: list[str] = []
        for ch in ctx.guild.text_channels:
            perms = ch.permissions_for(me)
            (readable if perms.view_channel and perms.read_message_history else blocked).append(ch.name)
        await ctx.reply(
            f"**可读频道 {len(readable)}**：{', '.join(readable[:20])}"
            + (" …" if len(readable) > 20 else "")
            + f"\n**读不到 {len(blocked)}**：{', '.join(blocked[:20])}"
            + (" …" if len(blocked) > 20 else ""),
            ephemeral=True,
        )
