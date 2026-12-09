"""推送：只推三类——被 @、冲突、关键词命中。其余沉到 !status。"""

from __future__ import annotations

import logging
import time

import discord
from discord.ext import commands

from ..classify import classify

log = logging.getLogger(__name__)


class Alerts(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db
        self.cooldown = max(1, self.cfg.alert_cooldown_minutes) * 60

    # ---------------------------------------------------------------- 判定
    def _kind(self, message: discord.Message) -> str | None:
        text = message.content or ""

        if self.cfg.owner_id and any(u.id == self.cfg.owner_id for u in message.mentions):
            return "mention_owner"
        if self.cfg.handoff_role_id and any(
            r.id == self.cfg.handoff_role_id for r in message.role_mentions
        ):
            return "mention_role"

        if classify(text) == "conflict":
            return "conflict"

        low = text.lower()
        for kw in self.cfg.alert_keywords:
            if kw in low:
                return "keyword"
        return None

    def _fingerprint(self, kind: str, message: discord.Message) -> str:
        bucket = int(message.created_at.timestamp() // self.cooldown)
        return f"{kind}:{message.channel.id}:{message.author.id}:{bucket}"

    # ---------------------------------------------------------------- 事件
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if not self.cfg.alert_enabled or message.guild is None:
            return
        if message.author.bot or message.webhook_id:
            return

        kind = self._kind(message)
        if kind is None:
            return

        fp = self._fingerprint(kind, message)
        if self.db.alert_exists(fp, time.time() - self.cooldown):
            return

        label = {
            "mention_owner": "有人 @ 你",
            "mention_role": "有人 @ 值班",
            "conflict": "检测到冲突",
            "keyword": "命中关键词",
        }.get(kind, kind)

        preview = (message.content or "")[:500]
        body = (
            f"**{label}**\n"
            f"{self.db.label_for(str(getattr(message.channel, 'parent_id', None) or message.channel.id), None)}"
            f" · {message.author}\n> {preview}\n{message.jump_url}"
        )
        self.db.add_alert(fp, kind, str(message.channel.id), body)

        if await self._notify(body):
            log.info("推送 %s 于频道 %s", kind, message.channel.id)

    async def _notify(self, body: str) -> bool:
        # 优先私信，失败则落到指定频道
        if self.cfg.owner_id:
            try:
                user = self.bot.get_user(self.cfg.owner_id) or await self.bot.fetch_user(
                    self.cfg.owner_id
                )
                await user.send(body)
                return True
            except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
                log.warning("私信推送失败：%s", exc)

        if self.cfg.handoff_channel_id:
            channel = self.bot.get_channel(self.cfg.handoff_channel_id)
            if channel is not None:
                try:
                    await channel.send(body)
                    return True
                except discord.HTTPException:
                    log.exception("频道推送失败")
        return False
