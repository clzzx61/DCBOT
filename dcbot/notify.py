"""统一通知出口：先私信所有者，失败再落 HANDOFF_CHANNEL_ID。

原来 Alerts 自己实现一份、兜底开帖完全不通知，导致"转人工"没有闭环。
"""

from __future__ import annotations

import logging

import discord

log = logging.getLogger(__name__)


async def notify_owner(bot: discord.Client, cfg, body: str) -> bool:
    """把一条通知送到所有者手上。返回是否成功。"""
    if cfg.owner_id:
        try:
            user = bot.get_user(cfg.owner_id) or await bot.fetch_user(cfg.owner_id)
            await user.send(body[:1900])
            return True
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            log.warning("私信通知失败：%s", exc)

    if cfg.handoff_channel_id:
        channel = bot.get_channel(cfg.handoff_channel_id)
        if channel is not None:
            try:
                await channel.send(body[:1900],
                                   allowed_mentions=discord.AllowedMentions.none())
                return True
            except discord.HTTPException:
                log.exception("频道通知失败")
    return False
