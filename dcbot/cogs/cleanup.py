"""答疑频道自动清理。

答疑频道里的**所有消息**（用户的提问、Bot 的回答、命令回执）
在 N 秒后全部删除，频道保持空。

- 只在配置的答疑频道生效
- 线程（含兜底开的「待人工」帖）不受影响，内容保留
- 需要 Bot 有「管理消息」权限

独立成 cog 的原因：discord.py 的事件名由方法名推导，
其他 cog 里已有 `on_message`，无法在同一 cog 再注册一个同名监听。
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

log = logging.getLogger(__name__)


class Cleanup(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        delay = self.cfg.auto_delete_seconds
        if delay <= 0:
            return
        # 只处理答疑频道里的普通频道消息；线程内容保留
        if not isinstance(message.channel, discord.TextChannel):
            return
        if int(message.channel.id) not in self.cfg.assist_channel_ids:
            return
        asyncio.create_task(self._delete_later(message, delay))

    async def _delete_later(self, message: discord.Message, delay: int) -> None:
        await asyncio.sleep(delay)
        try:
            await message.delete()
            log.debug("已自动删除消息 %s", message.id)
        except discord.NotFound:
            pass
        except discord.HTTPException as exc:
            log.warning("自动删除失败 %s: %s", message.id, exc)
