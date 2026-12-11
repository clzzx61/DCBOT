"""检索侧访问控制：算出某个成员能读到历史的频道集合。

存储层按容器频道记账（帖子消息的 channel_id 是父频道），所以只要拿到
"能看见且能读历史的频道 ID"，就能在 SQL 层过滤掉提问者无权查看的内容。
返回 None 表示不做过滤（私信、管理员、Bot 所有者）。
"""

from __future__ import annotations

import discord


def visible_containers(
    guild: discord.Guild | None,
    member: discord.abc.User | None,
    owner_id: int | None,
) -> set[str] | None:
    if guild is None or not isinstance(member, discord.Member):
        return None
    if (owner_id and member.id == owner_id) or member.guild_permissions.administrator:
        return None

    out: set[str] = set()
    for channel in guild.channels:
        perms = channel.permissions_for(member)
        if perms.view_channel and perms.read_message_history:
            out.add(str(channel.id))
    return out
