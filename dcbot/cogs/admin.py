"""管理命令：知识库重载、统计、命令同步、保留策略、权限自检。"""

from __future__ import annotations

import logging
import time

import discord
from discord.ext import commands

from ..checks import owner_only
from ..kb import sync_kb

log = logging.getLogger(__name__)


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db

    @commands.hybrid_command(name="kb-reload", description="重新索引 knowledge/ 目录（所有者）")
    @owner_only()
    async def kb_reload(self, ctx: commands.Context) -> None:
        await ctx.defer(ephemeral=True)
        count = sync_kb(self.db, self.cfg.kb_path)
        await ctx.reply(f"知识库已重建：**{count}** 个分块。", ephemeral=True)

    @commands.hybrid_command(name="bot-stats", description="查看采集与知识库统计")
    @owner_only()
    async def show_stats(self, ctx: commands.Context) -> None:
        s = self.db.stats()
        await ctx.reply(
            "**运行统计**\n"
            f"消息：`{s['messages']}`\n"
            f"频道：`{s['channels']}`　帖子：`{s['threads']}`\n"
            f"知识库分块：`{s['kb_chunks']}`\n"
            f"已生成简报：`{s['digests']}`　推送记录：`{s['alerts']}`\n"
            f"模型：`{self.cfg.llm_model}`　简报频道：`{self.cfg.digest_channel_id or '未配置'}`",
            ephemeral=True,
        )

    @commands.hybrid_command(name="sync", description="重新同步斜杠命令（所有者）")
    @owner_only()
    async def sync_cmd(self, ctx: commands.Context) -> None:
        await ctx.defer(ephemeral=True)
        if self.cfg.sync_guild_id:
            guild = discord.Object(id=self.cfg.sync_guild_id)
            self.bot.tree.copy_global_to(guild=guild)
            synced = await self.bot.tree.sync(guild=guild)
        else:
            synced = await self.bot.tree.sync()
        await ctx.reply(f"已同步 **{len(synced)}** 条命令。", ephemeral=True)

    @commands.hybrid_command(name="prune", description="清理早于 N 天的消息（所有者）")
    @owner_only()
    async def prune_cmd(self, ctx: commands.Context, days: int = 0) -> None:
        await ctx.defer(ephemeral=True)
        n = days or self.cfg.message_retention_days
        if n <= 0:
            await ctx.reply(
                "未指定天数，且 MESSAGE_RETENTION_DAYS=0（不自动清理）。"
                "用法：`!prune 90`",
                ephemeral=True,
            )
            return
        removed = self.db.prune_messages(time.time() - n * 86400)
        await ctx.reply(f"已清理 **{removed}** 条早于 {n} 天的消息。", ephemeral=True)

    @commands.hybrid_command(name="ids", description="打印当前上下文的全部 ID，方便填配置")
    @owner_only()
    async def show_ids(self, ctx: commands.Context) -> None:
        ch = ctx.channel
        parent = getattr(ch, "parent_id", None)
        inner = getattr(ch, "parent", None)
        category = getattr(ch, "category_id", None) or getattr(inner, "category_id", None)

        lines = []
        if ctx.guild:
            lines.append(f"**服务器 ID**　`{ctx.guild.id}`")
        else:
            lines.append("**服务器**　私信（无 guild）")
        lines.append(f"**当前频道 ID**　`{ch.id}`")
        lines.append(f"**频道类型**　`{ch.type}`")
        if parent:
            lines.append(f"**所属论坛/父频道**　`{parent}`")
        if category:
            lines.append(f"**所属分类 ID**　`{category}`")
        lines.append(f"**你的用户 ID**　`{ctx.author.id}`")

        roles = [r for r in getattr(ctx.author, "roles", []) if r.name != "@everyone"]
        if roles:
            lines.append(
                "**你的角色 ID**　" + "　".join(f"`{r.id}`" for r in roles[:5])
            )
        await ctx.reply("\n".join(lines), ephemeral=True, mention_author=False)

    @commands.hybrid_command(name="bot-perm", description="自检 Bot 在各频道的读消息权限")
    @owner_only()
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
