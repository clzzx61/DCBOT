"""采集：范围判定 + 事件落库 + 增量对账 + 存量回填。

三层保障：
  L1 事件流  —— on_message / on_thread_* 实时写入
  L2 对账    —— 比对 thread.last_message_id，用 history(after=) 补缺口
  L3 归档扫描 —— archived_threads() 分页，仅在手动 backfill 时执行
"""

from __future__ import annotations

import asyncio
import logging
import time

import discord
from discord.ext import commands, tasks

from ..checks import owner_only

log = logging.getLogger(__name__)

PAGE_PAUSE = 0.6          # 每 200 条让出一次速率配额
MAX_THREAD_FETCH = 5000   # 单帖单次同步上限，防止暴走
MAX_CHANNEL_FETCH = 2000  # 单频道单次对账上限


class Collector(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db
        self.scope = bot.cfg.scope
        self._reconciler = self._build_reconciler()
        self._reconciler.start()

    def cog_unload(self) -> None:
        self._reconciler.cancel()

    # ------------------------------------------------------------- 范围判定
    def allows(self, channel) -> bool:
        """频道 / 帖子是否在采集范围内。"""
        guild = getattr(channel, "guild", None)
        is_thread = isinstance(channel, discord.Thread)
        if is_thread:
            parent = channel.parent
            container_id = int(parent.id) if parent else int(channel.id)
            category_id = int(parent.category_id) if parent and parent.category_id else None
            tags = [t.name for t in getattr(channel, "applied_tags", [])]
            thread_id: int | None = int(channel.id)
        else:
            container_id = int(channel.id)
            category_id = int(channel.category_id) if getattr(channel, "category_id", None) else None
            tags = []
            thread_id = None

        return self.scope.allows(
            channel_id=container_id,
            guild_id=int(guild.id) if guild else None,
            parent_id=container_id if is_thread else None,
            category_id=category_id,
            thread_id=thread_id,
            tags=tags,
        )

    # ---------------------------------------------------------------- 写入
    def _meta(self, thread: discord.Thread) -> dict:
        return {
            "thread_id": str(thread.id),
            "guild_id": str(thread.guild.id),
            "parent_id": str(thread.parent_id),
            "name": thread.name,
            "owner_id": str(thread.owner_id) if thread.owner_id else None,
            "created_ts": thread.created_at.timestamp() if thread.created_at else None,
            "archived": bool(thread.archived),
            "tags": [t.name for t in getattr(thread, "applied_tags", [])],
            "message_count": getattr(thread, "message_count", None),
            "last_msg_id": str(thread.last_message_id) if thread.last_message_id else None,
            "last_activity_ts": time.time(),
            "is_private": bool(getattr(thread, "is_private", lambda: False)()),
        }

    def store_message(self, message: discord.Message) -> None:
        # 系统消息（建帖、加人、置顶、改名……）不是正文，入库只制造噪音：
        # 之前「待人工 · XXX」的建帖系统消息被当成频道消息存了几条。
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        ch = message.channel
        is_thread = isinstance(ch, discord.Thread)
        try:
            if is_thread:
                self.db.upsert_thread(**self._meta(ch))
                container = int(ch.parent_id)
                thread_id: str | None = str(ch.id)
            else:
                container = int(ch.id)
                thread_id = None

            self.db.add_message(
                mid=str(message.id),
                guild_id=str(message.guild.id),
                channel_id=str(container),
                thread_id=thread_id,
                author_id=str(message.author.id),
                author_name=str(message.author),
                is_bot=bool(message.author.bot),
                content=message.content or "",
                created_ts=message.created_at.timestamp(),
                attachments=[a.url for a in message.attachments],
                reference_id=(
                    str(message.reference.message_id)
                    if message.reference and message.reference.message_id
                    else None
                ),
                jump_url=message.jump_url,
            )
            if is_thread and message.id == ch.id:
                self.db.set_starter(str(ch.id), message.content or "")
            if not is_thread:
                # 文字频道也要维护游标，否则 L2 对账没有可比的基准
                self.db.touch_channel(str(container), last_msg_id=str(message.id))
        except Exception:                                  # noqa: BLE001
            log.exception("写入消息失败 id=%s", message.id)

    # ---------------------------------------------------------------- 快照
    async def snapshot(self) -> None:
        """启动时把服务器/频道/帖子元信息落库，否则 label_for 只能显示 ID。

        注意：这里也要守 scope，否则被排除频道的帖子会出现在统计里，
        造成"新帖数"与"评论数"两套口径。
        """
        for guild in self.bot.guilds:
            self.db.upsert_guild(str(guild.id), guild.name)
            for ch in guild.channels:
                if not self.allows(ch):
                    continue
                self.db.upsert_channel(
                    str(ch.id),
                    str(guild.id),
                    getattr(ch, "name", str(ch.id)),
                    str(ch.type),
                    getattr(ch, "topic", None),
                    isinstance(ch, discord.ForumChannel),
                    parent_id=str(getattr(ch, "parent_id", "") or "") or None,
                    category_id=str(getattr(ch, "category_id", "") or "") or None,
                )
            for th in guild.threads:
                if not self.allows(th):
                    continue
                self.db.upsert_thread(**self._meta(th))
        log.info(
            "频道快照完成：%s 个服务器 / %s 个频道",
            len(self.bot.guilds),
            len(self._all_channels()),
        )

    def _all_channels(self) -> list:
        return [ch for g in self.bot.guilds for ch in g.channels]

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        await self.snapshot()

    # ---------------------------------------------------------------- L1 事件
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None:
            return
        if not self.allows(message.channel):
            return
        self.store_message(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if after.guild is None or not after.content or after.content == before.content:
            return
        if not self.allows(after.channel):
            return
        self.db.edit_message(
            str(after.id),
            after.content,
            after.edited_at.timestamp() if after.edited_at else 0.0,
        )

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if message.guild is None:
            return
        self.db.mark_deleted(str(message.id), time.time())

    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread) -> None:
        if not self.allows(thread):
            return
        self.db.upsert_thread(**self._meta(thread))
        if self.scope.include_starter_message:
            await self.ensure_starter(thread)

    @commands.Cog.listener()
    async def on_thread_update(self, before: discord.Thread, after: discord.Thread) -> None:
        if not self.allows(after):
            return
        self.db.upsert_thread(**self._meta(after))

    # ---------------------------------------------------------------- 首楼
    async def ensure_starter(self, thread: discord.Thread) -> None:
        """论坛帖的正文是 starter message，不在评论流里，必须单独取。"""
        if self.db.thread_has_starter(str(thread.id)):
            return
        msg = getattr(thread, "starter_message", None)
        if msg is None:
            try:
                msg = await thread.fetch_message(thread.id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
        if msg is not None:
            self.store_message(msg)

    # ---------------------------------------------------------------- L2 对账
    def _build_reconciler(self):
        minutes = max(1, int(self.scope.reconcile_minutes or 10))

        @tasks.loop(minutes=minutes)
        async def runner() -> None:
            await self.bot.wait_until_ready()
            try:
                await self.reconcile_all()
            except Exception:                              # noqa: BLE001
                log.exception("对账任务失败")

        return runner

    @property
    def reconciler(self):
        return self._reconciler

    async def reconcile_all(self) -> None:
        active = 0
        for guild in self.bot.guilds:
            for thread in guild.threads:
                if not self.allows(thread):
                    continue
                active += 1
                await self.reconcile_thread(thread)
        filled = await self.reconcile_channels()
        self._heartbeat()
        log.debug("对账完成，活跃帖 %s 个，频道补漏 %s 条", active, filled)

    def _heartbeat(self) -> None:
        """给容器 HEALTHCHECK 用的心跳文件。"""
        try:
            hb = self.db.path.parent / ".heartbeat"
            hb.parent.mkdir(parents=True, exist_ok=True)
            hb.touch()
        except OSError as exc:
            log.warning("写心跳失败：%s", exc)

    async def reconcile_channels(self) -> int:
        """L2 扩展到普通文字频道：按 channels.last_msg_id 补漏。

        以前只对账帖子，文字频道完全依赖事件流——断连期间的消息永远补不回来。
        """
        filled = 0
        for guild in self.bot.guilds:
            for channel in guild.text_channels:
                if not self.allows(channel):
                    continue
                try:
                    filled += await self.sync_text_channel(channel)
                except Exception:                      # noqa: BLE001
                    log.exception("频道 %s 对账异常", channel.id)
        return filled

    async def sync_text_channel(self, channel: discord.TextChannel) -> int:
        cursor = self.db.channel_last_msg_id(str(channel.id))
        kwargs: dict = {"oldest_first": True, "limit": None}
        if cursor:
            kwargs["after"] = discord.Object(id=int(cursor))

        written = 0
        try:
            async for msg in channel.history(**kwargs):
                self.store_message(msg)
                cursor = str(msg.id)
                written += 1
                if written % 200 == 0:
                    await asyncio.sleep(PAGE_PAUSE)
                if written >= MAX_CHANNEL_FETCH:
                    log.warning(
                        "频道 %s 单次对账达到上限 %s，游标停在 %s（下一轮续翻）",
                        channel.id, MAX_CHANNEL_FETCH, cursor,
                    )
                    break
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            log.warning("频道 %s 对账失败：%s", channel.id, exc)

        if written or cursor:
            self.db.touch_channel(str(channel.id), last_msg_id=cursor,
                                  last_sync_ts=time.time())
        if written:
            log.info("补齐频道 %s：%s 条", channel.id, written)
        return written

    async def reconcile_thread(self, thread: discord.Thread) -> None:
        stored = self.db.thread_last_msg_id(str(thread.id))
        if stored is None:
            await self.sync_thread(thread)
            return
        if thread.last_message_id and str(thread.last_message_id) == stored:
            return                                   # 一致，跳过
        await self.sync_thread(thread, after_id=stored)

    async def sync_thread(
        self, thread: discord.Thread, after_id: str | None = None
    ) -> int:
        """按游标补齐单个帖子的消息，返回写入条数。"""
        if self.scope.include_starter_message:
            await self.ensure_starter(thread)

        kwargs: dict = {"oldest_first": True, "limit": None}
        if after_id:
            kwargs["after"] = discord.Object(id=int(after_id))

        written = 0
        cursor: str | None = after_id        # 只跟随真正落库的消息
        try:
            async for msg in thread.history(**kwargs):
                self.store_message(msg)
                cursor = str(msg.id)
                written += 1
                if written % 200 == 0:
                    await asyncio.sleep(PAGE_PAUSE)
                if written >= MAX_THREAD_FETCH:
                    log.warning(
                        "帖子 %s 单次同步达到上限 %s，游标停在 %s（下一轮续翻）",
                        thread.id, MAX_THREAD_FETCH, cursor,
                    )
                    break
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            log.warning("帖子 %s 同步失败：%s", thread.id, exc)
            if cursor:
                self.db.touch_thread(str(thread.id), last_msg_id=cursor,
                                     last_activity_ts=time.time())
            return written

        self.db.touch_thread(
            str(thread.id),
            last_msg_id=cursor,
            message_count=getattr(thread, "message_count", None),
            last_activity_ts=time.time(),
        )
        if written:
            log.info("补齐帖子 %s：%s 条", thread.id, written)
        return written

    # ---------------------------------------------------------------- L3 回填
    async def backfill_channel(
        self, channel: discord.TextChannel | discord.ForumChannel, days: int = 0
    ) -> dict[str, int]:
        """扫描一个频道：普通消息历史 + 其下所有帖子（含归档）。"""
        stat = {"threads": 0, "messages": 0}
        days = days or self.scope.backfill_days
        cutoff = time.time() - days * 86400 if days else 0

        threads: list[discord.Thread] = list(getattr(channel, "threads", []))
        if self.scope.include_archived:
            try:
                async for th in channel.archived_threads(limit=None):
                    threads.append(th)
            except (discord.Forbidden, discord.HTTPException) as exc:
                log.warning("归档帖扫描失败 %s：%s", channel.id, exc)

        for th in threads:
            if not self.allows(th):
                continue
            if cutoff and th.created_at and th.created_at.timestamp() < cutoff:
                continue
            stat["threads"] += 1
            stat["messages"] += await self.sync_thread(th)

        if isinstance(channel, discord.TextChannel):
            stat["messages"] += await self.backfill_text(channel, cutoff)

        return stat

    async def backfill_text(self, channel: discord.TextChannel, cutoff: float) -> int:
        """回填普通文字频道自己的历史。"""
        written = 0
        cursor = self.db.channel_last_msg_id(str(channel.id))
        kwargs: dict = {"oldest_first": True, "limit": None}
        if cursor and not cutoff:
            kwargs["after"] = discord.Object(id=int(cursor))

        try:
            async for msg in channel.history(**kwargs):
                if cutoff and msg.created_at.timestamp() < cutoff:
                    continue
                self.store_message(msg)
                cursor = str(msg.id)
                written += 1
                if written % 200 == 0:
                    await asyncio.sleep(PAGE_PAUSE)
                if written >= MAX_CHANNEL_FETCH:
                    log.warning("频道 %s 回填达到上限 %s，剩余留给下次", channel.id, MAX_CHANNEL_FETCH)
                    break
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            log.warning("频道 %s 回填失败：%s", channel.id, exc)

        if cursor:
            self.db.touch_channel(str(channel.id), last_msg_id=cursor,
                                  last_sync_ts=time.time())
        return written

    # ---------------------------------------------------------------- 命令
    @commands.hybrid_command(name="backfill", description="回填某个频道的历史（所有者）")
    @owner_only()
    async def backfill(
        self,
        ctx: commands.Context,
        channel: discord.TextChannel,
        days: int = 0,
    ) -> None:
        if not self.scope.backfill_enabled:
            await ctx.reply(
                "config/scope.yaml 里 `backfill.enabled=false`，回填已关闭。",
                ephemeral=True,
            )
            return
        await ctx.defer(ephemeral=True)
        stat = await self.backfill_channel(channel, days)
        await ctx.reply(
            f"回填完成：`#{channel.name}`\n"
            f"帖子 {stat['threads']} 个 · 消息 {stat['messages']} 条",
            ephemeral=True,
        )

    @commands.hybrid_command(name="reconcile", description="立即执行一次增量对账（所有者）")
    @owner_only()
    async def reconcile_cmd(self, ctx: commands.Context) -> None:
        await ctx.defer(ephemeral=True)
        start = time.time()
        await self.reconcile_all()
        await ctx.reply(f"对账完成，耗时 {time.time() - start:.1f}s", ephemeral=True)
