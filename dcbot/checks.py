"""权限校验。

配置类、运维类命令只允许 Bot 所有者执行。
`manage_guild` 不够——服务器里给了别人「管理服务器」权限，他就能改你的知识库。
"""

from __future__ import annotations

from discord.ext import commands


class NotOwner(commands.CheckFailure):
    """不是 Bot 所有者。"""


def owner_only():
    """只允许 .env 里 OWNER_ID 指定的用户执行。"""

    async def predicate(ctx: commands.Context) -> bool:
        owner = getattr(ctx.bot.cfg, "owner_id", None)
        if owner and ctx.author.id == owner:
            return True
        raise NotOwner("这个命令只有 Bot 所有者可以使用。")

    return commands.check(predicate)
