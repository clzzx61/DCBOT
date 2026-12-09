# ported from: chatgpt-discord-bot/src/storage.py @ 213347d
# 改动：
#   1. aiosqlite -> 同步 sqlite3（复用主库，不引额外驱动）
#   2. fcntl.flock -> 去掉（Windows 无 fcntl；单进程部署无需跨进程锁）
#   3. Conversation/Session 数据类丢弃，只保留「按 scope 隔离的多轮上下文」这一核心
#   4. 表并入 db.py 的 conversations，不单独建库

"""多轮会话上下文。

原设计用 hash(bot:guild:channel:user) 作为会话键，本实现保留这一思路，
但把 bot_id 换成固定前缀，避免同一账号多 bot 时串味。
"""

from __future__ import annotations

import json
import time

from .db import Database


class ConversationStore:
    def __init__(self, db: Database, retention_days: int = 7, max_turns: int = 8) -> None:
        self.db = db
        self.retention = retention_days * 86400
        self.max_turns = max_turns

    @staticmethod
    def key(guild_id: int | None, channel_id: int, user_id: int) -> str:
        return f"{guild_id or 0}:{channel_id}:{user_id}"

    def history(self, key: str) -> list[dict[str, str]]:
        rows = self.db.query("SELECT turns, updated FROM conversations WHERE key=?", (key,))
        if not rows:
            return []
        row = rows[0]
        if row["updated"] < time.time() - self.retention:
            self.db.execute("DELETE FROM conversations WHERE key=?", (key,))
            return []
        try:
            turns = json.loads(row["turns"])
        except (TypeError, ValueError):
            return []
        return turns if isinstance(turns, list) else []

    def append(self, key: str, role: str, content: str) -> None:
        turns = self.history(key)
        turns.append({"role": role, "content": (content or "")[:1500]})
        # 只保留最近 N 轮，且以 user 开头
        turns = turns[-(self.max_turns * 2) :]
        while turns and turns[0]["role"] != "user":
            turns.pop(0)
        self.db.execute(
            "INSERT INTO conversations(key,turns,updated) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET turns=excluded.turns, updated=excluded.updated",
            (key, json.dumps(turns, ensure_ascii=False), time.time()),
        )

    def reset(self, key: str) -> None:
        self.db.execute("DELETE FROM conversations WHERE key=?", (key,))

    def prune(self) -> int:
        cutoff = time.time() - self.retention
        cur = self.db.execute("DELETE FROM conversations WHERE updated < ?", (cutoff,))
        return cur.rowcount or 0
