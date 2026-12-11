"""态势与统计：!status 当前态势、!who 话题追踪、!export 转录导出。"""

from __future__ import annotations

import io
import logging
import statistics
import time
from datetime import datetime, timezone

import discord
from discord.ext import commands

from ..acl import visible_containers
from ..checks import owner_only
from ..classify import classify
from ..timeutil import fmt as _fmt
from ..transcript import render_html, render_markdown

log = logging.getLogger(__name__)


class Stats(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db
        self.tz = self.cfg.timezone

    def _visible(self, ctx: commands.Context) -> set[str] | None:
        return visible_containers(ctx.guild, ctx.author, self.cfg.owner_id)

    # ------------------------------------------------------------------ 指标
    def _window(self, hours: int) -> tuple[float, float]:
        end = time.time()
        return end - max(1, hours) * 3600, end

    def _post_metrics(self, start: float, end: float) -> dict:
        threads = self.db.threads_created_between(start, end)
        ids = [row["id"] for row in threads]
        stats = self.db.thread_reply_stats(ids)
        zero = [i for i in ids if stats.get(i, {}).get("replies", 0) == 0]
        firsts = []
        for row in threads:
            info = stats.get(row["id"])
            if info and row["created_ts"] and info["first_ts"]:
                delta = info["first_ts"] - row["created_ts"]
                if 0 <= delta < 86400 * 7:
                    firsts.append(delta)
        posters = {row["owner_id"] for row in threads if row["owner_id"]}
        return {
            "posts": len(threads),
            "posters": len(posters),
            "zero_reply": len(zero),
            "median_first_reply": statistics.median(firsts) if firsts else None,
        }

    @staticmethod
    def _dur(seconds: float | None) -> str:
        if seconds is None:
            return "—"
        if seconds < 60:
            return f"{seconds:.0f}s"
        if seconds < 3600:
            return f"{seconds / 60:.0f}min"
        return f"{seconds / 3600:.1f}h"

    # ---------------------------------------------------------------- status
    @commands.hybrid_command(name="status", description="当前态势：热点、待办、累计")
    async def status_cmd(self, ctx: commands.Context, hours: int = 0) -> None:
        h = hours or self.cfg.status_hours
        start, end = self._window(h)
        day_start = end - 86400

        msgs = self.db.message_count(start, end)
        authors = self.db.distinct_authors(start, end)
        posts = self._post_metrics(day_start, end)
        hot = self.db.top_threads(start, end, 5)
        channels = self.db.top_channels(start, end, 5)

        recent = self.db.messages_between(start, end, limit=3000)
        conflicts = [r for r in recent if classify(r["content"]) == "conflict"]
        questions = [r for r in recent if classify(r["content"]) == "question"]

        embed = discord.Embed(
            title=f"当前态势 · 近 {h} 小时",
            color=0x5865F2,
            timestamp=datetime.now(timezone.utc),
        )

        if hot:
            lines = []
            for i, item in enumerate(hot, 1):
                lines.append(f"`{i}` {item['label']} —— {item['count']} 条")
            embed.add_field(name="🔥 最热讨论", value="\n".join(lines)[:1024], inline=False)
        else:
            embed.add_field(name="🔥 最热讨论", value="这段时间没有活跃帖子", inline=False)

        if channels:
            embed.add_field(
                name="📢 消息量",
                value="\n".join(f"{c['label']} · {c['count']}" for c in channels)[:1024],
                inline=False,
            )

        alerts = []
        if conflicts:
            alerts.append(
                f"⚠ 冲突 {len(conflicts)} 条（最近 {_fmt(conflicts[-1]['created_ts'], self.tz, '%m-%d %H:%M')}）"
            )
        if posts["zero_reply"]:
            alerts.append(f"💤 24h 内 {posts['zero_reply']} 个帖子零回复")
        if questions:
            alerts.append(f"❓ 提问 {len(questions)} 条")
        embed.add_field(
            name="⚠ 需要你看",
            value="\n".join(alerts) if alerts else "无",
            inline=False,
        )

        embed.add_field(
            name="📊 今日累计（24h）",
            value=(
                f"新帖 `{posts['posts']}` · 发帖 `{posts['posters']}` 人\n"
                f"评论 `{msgs}` · 参与 `{authors}` 人\n"
                f"首回中位数 `{self._dur(posts['median_first_reply'])}`"
            ),
            inline=False,
        )
        embed.set_footer(
            text=f"窗口 {_fmt(start, self.tz, '%m-%d %H:%M')} → {_fmt(end, self.tz, '%m-%d %H:%M')}"
        )
        await ctx.reply(embed=embed, mention_author=False)

    # ------------------------------------------------------------------- who
    @commands.hybrid_command(name="who", description="谁在讨论这个话题：时间线与人")
    async def who(self, ctx: commands.Context, *, keyword: str) -> None:
        since = time.time() - 90 * 86400
        # dedupe_channels=False：统计口径不能被"每频道最多 2 条"截断
        hits = self.db.search_messages(
            keyword,
            200,
            since_ts=since,
            allowed_channels=self._visible(ctx),
            dedupe_channels=False,
        )
        if not hits:
            await ctx.reply(f"没有找到提到「{keyword}」的消息。", mention_author=False)
            return

        hits = sorted(hits, key=lambda r: r["created_ts"])
        first, last = hits[0], hits[-1]
        authors: dict[str, int] = {}
        channels: dict[str, int] = {}
        for row in hits:
            authors[row["author_name"]] = authors.get(row["author_name"], 0) + 1
            label = self.db.label_for(row["channel_id"], row["thread_id"])
            channels[label] = channels.get(label, 0) + 1

        top_authors = sorted(authors.items(), key=lambda kv: -kv[1])[:5]
        top_channels = sorted(channels.items(), key=lambda kv: -kv[1])[:5]

        embed = discord.Embed(title=f"话题追踪 · {keyword}", color=0x57F287)
        embed.add_field(
            name="时间线",
            value=(
                f"最早：{_fmt(first['created_ts'], self.tz, '%m-%d %H:%M')} {first['author_name']}\n"
                f"最近：{_fmt(last['created_ts'], self.tz, '%m-%d %H:%M')} {last['author_name']}\n"
                f"共命中 {len(hits)} 条"
            ),
            inline=False,
        )
        embed.add_field(
            name="主要参与者",
            value="\n".join(f"{n} · {c} 条" for n, c in top_authors) or "—",
            inline=False,
        )
        embed.add_field(
            name="分布",
            value="\n".join(f"{n} · {c} 条" for n, c in top_channels) or "—",
            inline=False,
        )
        sample = "\n".join(
            f"{_fmt(r['created_ts'], self.tz, '%m-%d %H:%M')} {r['author_name']}："
            f"{(r['content'] or '')[:80]}"
            for r in hits[-3:]
        )
        if sample:
            embed.add_field(name="最近几条", value=sample[:1024], inline=False)
        await ctx.reply(embed=embed, mention_author=False)

    # ---------------------------------------------------------------- export
    @commands.hybrid_command(name="export", description="导出频道/帖子转录（所有者）")
    @owner_only()
    async def export(
        self,
        ctx: commands.Context,
        target: discord.TextChannel,
        hours: int = 168,
        fmt: str = "md",
    ) -> None:
        await ctx.defer(ephemeral=True)
        end = time.time()
        start = end - max(1, hours) * 3600
        # DESC 取最新的 5000 条，再反转成时间正序（以前 ASC 取到的是最老的一段）
        rows = self.db.query(
            "SELECT * FROM messages WHERE channel_id=? AND created_ts>=? AND created_ts<? "
            "ORDER BY created_ts DESC LIMIT 5000",
            (str(target.id), start, end),
        )
        rows = list(reversed(rows))
        if not rows:
            await ctx.reply("这个时间窗内没有采集到消息。", ephemeral=True)
            return
        messages = [dict(r) for r in rows]
        meta = {
            "频道": f"#{target.name}",
            "时间窗": (
                f"{_fmt(start, self.tz, '%m-%d %H:%M')} → "
                f"{_fmt(end, self.tz, '%m-%d %H:%M')}"
            ),
        }
        title = f"#{target.name} 转录"
        if fmt.lower() == "html":
            body = render_html(title, messages, meta, tz_name=self.tz)
            data = body.encode("utf-8")
            name = f"{target.name}-{int(end)}.html"
        else:
            body = render_markdown(title, messages, meta, tz_name=self.tz)
            data = body.encode("utf-8")
            name = f"{target.name}-{int(end)}.md"
        await ctx.reply(
            f"共 {len(messages)} 条",
            file=discord.File(io.BytesIO(data), filename=name),
            ephemeral=True,
        )
