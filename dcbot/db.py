"""SQLite 存储层：消息归档 + 知识库分块 + 简报记录。

设计要点：
- messages / kb_docs 存正文，配套 FTS5(bigram + unicode61) 虚表做检索，中文可召回。
- created_ts 用 epoch 浮点存储，范围查询不依赖字符串比较。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Sequence

from .utils import clean, fts_query, tokenize_cjk

SCHEMA = """
CREATE TABLE IF NOT EXISTS guilds(
    id TEXT PRIMARY KEY,
    name TEXT,
    joined_ts REAL
);

CREATE TABLE IF NOT EXISTS channels(
    id TEXT PRIMARY KEY,
    guild_id TEXT,
    name TEXT,
    kind TEXT,
    topic TEXT,
    is_forum INTEGER DEFAULT 0,
    parent_id TEXT,
    category_id TEXT,
    last_msg_id TEXT,
    last_sync_ts REAL
);

CREATE TABLE IF NOT EXISTS threads(
    id TEXT PRIMARY KEY,
    guild_id TEXT,
    parent_id TEXT,
    name TEXT,
    owner_id TEXT,
    created_ts REAL,
    archived INTEGER DEFAULT 0,
    tags TEXT,
    starter_text TEXT,
    message_count INTEGER DEFAULT 0,
    last_msg_id TEXT,
    last_activity_ts REAL,
    is_private INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS messages(
    id TEXT PRIMARY KEY,
    guild_id TEXT,
    channel_id TEXT,
    thread_id TEXT,
    author_id TEXT,
    author_name TEXT,
    is_bot INTEGER DEFAULT 0,
    content TEXT,
    created_ts REAL,
    edited_ts REAL,
    attachments TEXT,
    reference_id TEXT,
    jump_url TEXT,
    deleted_ts REAL
);
CREATE INDEX IF NOT EXISTS idx_msg_chan_ts ON messages(channel_id, created_ts);
CREATE INDEX IF NOT EXISTS idx_msg_thread_ts ON messages(thread_id, created_ts);
CREATE INDEX IF NOT EXISTS idx_msg_ts ON messages(created_ts);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, msg_id UNINDEXED, tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS kb_docs(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT,
    heading TEXT,
    body TEXT,
    mtime REAL
);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
    heading, body, doc_id UNINDEXED, tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS digests(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_ts REAL,
    window_start REAL,
    window_end REAL,
    scope TEXT,
    body TEXT
);

-- 多轮会话上下文（来源：chatgpt-discord-bot/src/storage.py 重构）
CREATE TABLE IF NOT EXISTS conversations(
    key TEXT PRIMARY KEY,
    turns TEXT NOT NULL DEFAULT '[]',
    updated REAL NOT NULL
);

-- 推送记录（去重与冷却）
CREATE TABLE IF NOT EXISTS alerts(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT UNIQUE,
    kind TEXT,
    channel_id TEXT,
    body TEXT,
    created_ts REAL
);
CREATE INDEX IF NOT EXISTS idx_alert_ts ON alerts(created_ts);
"""


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            # 并发：Bot 常驻时 scripts/*.py 也会读写同一个库
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA busy_timeout=10000")
            self.conn.executescript(SCHEMA)
            self._migrate()
            # 清理历史遗留表（早期版本创建、现已废弃）
            for legacy in ("ticket_messages", "tickets",
                           "qa_pending", "qa_approved", "qa_fts"):
                self.conn.execute(f"DROP TABLE IF EXISTS {legacy}")
            self.conn.commit()

    def _migrate(self) -> None:
        """幂等补列：老库原地升级，不重建表。"""
        wanted = {
            "threads": (("is_private", "INTEGER DEFAULT 0"),),
            "channels": (
                ("parent_id", "TEXT"),
                ("category_id", "TEXT"),
                ("last_msg_id", "TEXT"),
                ("last_sync_ts", "REAL"),
            ),
        }
        for table, columns in wanted.items():
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, ddl in columns:
                if name not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

    # ------------------------------------------------------------------ 元信息
    def upsert_guild(self, guild_id: str, name: str, joined_ts: float | None = None) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO guilds(id,name,joined_ts) VALUES(?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name",
                (guild_id, name, joined_ts),
            )
            self.conn.commit()

    def upsert_channel(
        self,
        channel_id: str,
        guild_id: str,
        name: str,
        kind: str,
        topic: str | None = None,
        is_forum: bool = False,
        parent_id: str | None = None,
        category_id: str | None = None,
    ) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO channels(id,guild_id,name,kind,topic,is_forum,parent_id,category_id) "
                "VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, kind=excluded.kind, "
                "topic=excluded.topic, is_forum=excluded.is_forum, "
                "parent_id=COALESCE(excluded.parent_id, channels.parent_id), "
                "category_id=COALESCE(excluded.category_id, channels.category_id)",
                (channel_id, guild_id, name, kind, topic, int(is_forum),
                 parent_id, category_id),
            )

    def channel_last_msg_id(self, channel_id: str) -> str | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT last_msg_id FROM channels WHERE id=?", (channel_id,)
            ).fetchone()
        return row["last_msg_id"] if row and row["last_msg_id"] else None

    def touch_channel(
        self,
        channel_id: str,
        last_msg_id: str | None = None,
        last_sync_ts: float | None = None,
    ) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "UPDATE channels SET last_msg_id=COALESCE(?, last_msg_id), "
                "last_sync_ts=COALESCE(?, last_sync_ts) WHERE id=?",
                (last_msg_id, last_sync_ts, channel_id),
            )

    def upsert_thread(
        self,
        thread_id: str,
        guild_id: str,
        parent_id: str,
        name: str,
        owner_id: str | None = None,
        created_ts: float | None = None,
        archived: bool = False,
        tags: Sequence[str] | None = None,
        starter_text: str | None = None,
        message_count: int | None = None,
        last_msg_id: str | None = None,
        last_activity_ts: float | None = None,
        is_private: bool = False,
    ) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO threads(id,guild_id,parent_id,name,owner_id,created_ts,archived,tags,"
                "starter_text,message_count,last_msg_id,last_activity_ts,is_private) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "name=excluded.name, archived=excluded.archived, tags=excluded.tags, "
                "starter_text=COALESCE(excluded.starter_text, threads.starter_text), "
                "message_count=COALESCE(excluded.message_count, threads.message_count), "
                "last_msg_id=COALESCE(excluded.last_msg_id, threads.last_msg_id), "
                "last_activity_ts=COALESCE(excluded.last_activity_ts, threads.last_activity_ts), "
                "is_private=excluded.is_private",
                (
                    thread_id, guild_id, parent_id, name, owner_id, created_ts, int(archived),
                    json.dumps(list(tags or []), ensure_ascii=False),
                    starter_text, message_count, last_msg_id, last_activity_ts,
                    int(is_private),
                ),
            )

    # ---------------------------------------------------------------- 帖子辅助
    def thread_last_msg_id(self, thread_id: str) -> str | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT last_msg_id FROM threads WHERE id=?", (thread_id,)
            ).fetchone()
        return row["last_msg_id"] if row and row["last_msg_id"] else None

    def thread_has_starter(self, thread_id: str) -> bool:
        """只看 starter_text。

        以前把 last_msg_id 也当作"有首楼"，结果任何被对账过评论的帖子都会被
        判成"已有首楼"，ensure_starter 直接 return，首楼永远补不上。
        """
        with self._lock:
            row = self.conn.execute(
                "SELECT starter_text FROM threads WHERE id=?", (thread_id,)
            ).fetchone()
        return bool(row and row["starter_text"])

    def set_starter(self, thread_id: str, text: str) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "UPDATE threads SET starter_text=? WHERE id=?", (text[:4000], thread_id)
            )

    def touch_thread(
        self,
        thread_id: str,
        last_msg_id: str | None = None,
        message_count: int | None = None,
        last_activity_ts: float | None = None,
    ) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "UPDATE threads SET "
                "last_msg_id=COALESCE(?, last_msg_id), "
                "message_count=MAX(COALESCE(?, message_count), COALESCE(message_count,0)), "
                "last_activity_ts=COALESCE(?, last_activity_ts) "
                "WHERE id=?",
                (last_msg_id, message_count, last_activity_ts, thread_id),
            )

    def thread_has_escalation(self, thread_id: str) -> bool:
        """这个帖里是否已经发过「待人工」兜底块（用于避免重复兜底）。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM messages WHERE thread_id=? "
                "AND content LIKE '%有条问题需要确认%' LIMIT 1",
                (thread_id,),
            ).fetchone()
        return bool(row)

    def mark_deleted(self, mid: str, ts: float) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE messages SET deleted_ts=? WHERE id=?", (ts, mid))

    def count_thread_messages(self, thread_id: str) -> int:
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM messages WHERE thread_id=?", (thread_id,)
            ).fetchone()
        return row["c"]

    # -------------------------------------------------------------------- 消息
    def add_message(
        self,
        *,
        mid: str,
        guild_id: str | None,
        channel_id: str,
        thread_id: str | None,
        author_id: str,
        author_name: str,
        is_bot: bool,
        content: str,
        created_ts: float,
        attachments: Sequence[str] | None = None,
        reference_id: str | None = None,
        jump_url: str | None = None,
    ) -> None:
        body = clean(content)[:8000]
        # 一个事务：正文与 FTS 索引要么都写进去，要么都不写
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO messages(id,guild_id,channel_id,thread_id,author_id,author_name,"
                "is_bot,content,created_ts,edited_ts,attachments,reference_id,jump_url) "
                "VALUES(?,?,?,?,?,?,?,?,?,NULL,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "content=excluded.content, "
                "edited_ts=COALESCE(excluded.edited_ts, messages.edited_ts), "
                "attachments=excluded.attachments",
                (mid, guild_id, channel_id, thread_id, author_id, author_name, int(is_bot),
                 body, created_ts,
                 json.dumps(list(attachments or []), ensure_ascii=False),
                 reference_id, jump_url),
            )
            self.conn.execute("DELETE FROM messages_fts WHERE msg_id=?", (mid,))
            if body:
                self.conn.execute(
                    "INSERT INTO messages_fts(content, msg_id) VALUES(?,?)", (tokenize_cjk(body), mid)
                )

    def edit_message(self, mid: str, content: str, edited_ts: float) -> None:
        body = clean(content)[:8000]
        with self._lock, self.conn:
            self.conn.execute(
                "UPDATE messages SET content=?, edited_ts=? WHERE id=?", (body, edited_ts, mid)
            )
            self.conn.execute("DELETE FROM messages_fts WHERE msg_id=?", (mid,))
            if body:
                self.conn.execute(
                    "INSERT INTO messages_fts(content, msg_id) VALUES(?,?)", (tokenize_cjk(body), mid)
                )

    def delete_message(self, mid: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM messages WHERE id=?", (mid,))
            self.conn.execute("DELETE FROM messages_fts WHERE msg_id=?", (mid,))

    def messages_between(
        self,
        start_ts: float,
        end_ts: float,
        limit: int = 20000,
        include_bots: bool = False,
        *,
        newest_first: bool = True,
    ) -> list[sqlite3.Row]:
        """时间窗内的消息。

        newest_first=True（默认）：超限时保留**最近**的 limit 条。内部按
        created_ts DESC 取数后反转，返回仍是时间正序。
        以前固定 ASC + LIMIT，超限时丢掉的恰恰是最新数据，导致日报把
        "昨天上午"当成"今天"来总结。
        """
        clause = "" if include_bots else " AND is_bot=0"
        order = "DESC" if newest_first else "ASC"
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM messages WHERE created_ts>=? AND created_ts<?"
                + clause
                + f" ORDER BY created_ts {order} LIMIT ?",
                (start_ts, end_ts, limit),
            ).fetchall()
        return list(reversed(rows)) if newest_first else list(rows)

    def recent_messages(
        self,
        channel_id: str,
        thread_id: str | None = None,
        limit: int = 12,
        include_bots: bool = False,
    ) -> list[sqlite3.Row]:
        if thread_id:
            sql = ("SELECT * FROM messages WHERE thread_id=? "
                   + ("" if include_bots else "AND is_bot=0 ")
                   + "ORDER BY created_ts DESC LIMIT ?")
            params: tuple[Any, ...] = (thread_id, limit)
        else:
            sql = ("SELECT * FROM messages WHERE channel_id=? AND thread_id IS NULL "
                   + ("" if include_bots else "AND is_bot=0 ")
                   + "ORDER BY created_ts DESC LIMIT ?")
            params = (channel_id, limit)
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        return list(reversed(rows))

    def search_messages(
        self,
        query: str,
        limit: int = 5,
        since_ts: float | None = None,
        *,
        include_bots: bool = False,
        allowed_channels: set[str] | None = None,
        include_private_threads: bool = False,
        dedupe_channels: bool = True,
        exclude_ids: set[str] | None = None,
    ) -> list[sqlite3.Row]:
        """全文检索消息。

        include_bots           — 默认排除机器人自己的话，否则答疑会把上一轮
                                 回答当证据引回来（自我引用）。
        allowed_channels       — None 表示不过滤；空集合表示一处都无权查看。
        include_private_threads — 私有帖默认不参与公共检索。
        dedupe_channels        — 同一容器最多 2 条（避免淹没）；做统计时必须关掉。
        exclude_ids            — 要排除的消息 ID。答疑必须排除提问本身，
                                 否则"自己的提问"会变成证据，覆盖率永远 1.0。
        """
        match = fts_query(query)
        if not match:
            return []

        sql = [
            "SELECT m.* FROM messages_fts f "
            "JOIN messages m ON m.id=f.msg_id "
            "LEFT JOIN threads t ON t.id=m.thread_id "
            "WHERE messages_fts MATCH ?"
        ]
        params: list[Any] = [match]

        if since_ts:
            sql.append("AND m.created_ts>=?")
            params.append(since_ts)
        if not include_bots:
            sql.append("AND m.is_bot=0")
        if not include_private_threads:
            sql.append("AND COALESCE(t.is_private,0)=0")
        if allowed_channels is not None:
            if not allowed_channels:
                return []
            marks = ",".join("?" * len(allowed_channels))
            sql.append(f"AND m.channel_id IN ({marks})")
            params.extend(sorted(allowed_channels))
        if exclude_ids:
            marks = ",".join("?" * len(exclude_ids))
            sql.append(f"AND m.id NOT IN ({marks})")
            params.extend(sorted(exclude_ids))

        sql.append("ORDER BY rank LIMIT ?")
        params.append(limit if not dedupe_channels else limit * 3)

        with self._lock:
            try:
                rows = self.conn.execute(" ".join(sql), params).fetchall()
            except sqlite3.OperationalError:
                return []

        if not dedupe_channels:
            return list(rows[:limit])

        out: list[sqlite3.Row] = []
        seen_channel: dict[str, int] = {}
        for row in rows:
            key = row["thread_id"] or row["channel_id"]
            if seen_channel.get(key, 0) >= 2:      # 同一频道最多给 2 条，避免淹没
                continue
            seen_channel[key] = seen_channel.get(key, 0) + 1
            out.append(row)
            if len(out) >= limit:
                break
        return out

    # ------------------------------------------------------------------ 知识库
    def replace_kb(self, docs: Iterable[dict[str, Any]]) -> int:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM kb_docs")
            self.conn.execute("DELETE FROM kb_fts")
            count = 0
            for doc in docs:
                cur = self.conn.execute(
                    "INSERT INTO kb_docs(path,heading,body,mtime) VALUES(?,?,?,?)",
                    (doc["path"], doc["heading"], doc["body"], doc.get("mtime", 0.0)),
                )
                self.conn.execute(
                    "INSERT INTO kb_fts(heading, body, doc_id) VALUES(?,?,?)",
                    (tokenize_cjk(doc["heading"]), tokenize_cjk(doc["body"]), str(cur.lastrowid)),
                )
                count += 1
            return count

    def search_kb(self, query: str, limit: int = 6) -> list[sqlite3.Row]:
        match = fts_query(query)
        if not match:
            return []
        with self._lock:
            try:
                rows = self.conn.execute(
                    "SELECT d.* FROM kb_fts f JOIN kb_docs d ON d.id=CAST(f.doc_id AS INTEGER) "
                    "WHERE kb_fts MATCH ? ORDER BY bm25(kb_fts, 8.0, 1.0) LIMIT ?",
                    (match, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
        return list(rows)

    def kb_count(self) -> int:
        with self._lock:
            return self.conn.execute("SELECT COUNT(*) c FROM kb_docs").fetchone()["c"]

    # -------------------------------------------------------------------- 简报
    def save_digest(
        self, created_ts: float, window_start: float, window_end: float, scope: str, body: str
    ) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO digests(created_ts,window_start,window_end,scope,body) "
                "VALUES(?,?,?,?,?)",
                (created_ts, window_start, window_end, scope, body),
            )

    # ------------------------------------------------------------ 通用执行器
    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    # ---------------------------------------------------------------- 统计聚合
    def threads_created_between(self, start_ts: float, end_ts: float) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(
                "SELECT * FROM threads WHERE created_ts>=? AND created_ts<? "
                "ORDER BY created_ts ASC",
                (start_ts, end_ts),
            ).fetchall()

    def thread_reply_stats(self, thread_ids: Sequence[str]) -> dict[str, dict]:
        """返回每个帖子的：评论数、首条评论时间、最后活动时间。"""
        out: dict[str, dict] = {}
        if not thread_ids:
            return out
        marks = ",".join("?" * len(thread_ids))
        with self._lock:
            rows = self.conn.execute(
                f"SELECT thread_id, COUNT(*) c, MIN(created_ts) first_ts, MAX(created_ts) last_ts "
                f"FROM messages WHERE thread_id IN ({marks}) AND is_bot=0 GROUP BY thread_id",
                tuple(thread_ids),
            ).fetchall()
        for row in rows:
            out[row["thread_id"]] = {
                "replies": row["c"],
                "first_ts": row["first_ts"],
                "last_ts": row["last_ts"],
            }
        return out

    def top_threads(
        self, start_ts: float, end_ts: float, limit: int = 5
    ) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT thread_id, channel_id, COUNT(*) c, MAX(created_ts) last_ts "
                "FROM messages WHERE created_ts>=? AND created_ts<? "
                "AND thread_id IS NOT NULL AND is_bot=0 "
                "GROUP BY thread_id ORDER BY c DESC LIMIT ?",
                (start_ts, end_ts, limit),
            ).fetchall()
        out = []
        for row in rows:
            out.append(
                {
                    "thread_id": row["thread_id"],
                    "channel_id": row["channel_id"],
                    "label": self.label_for(row["channel_id"], row["thread_id"]),
                    "count": row["c"],
                    "last_ts": row["last_ts"],
                }
            )
        return out

    def top_channels(
        self, start_ts: float, end_ts: float, limit: int = 8
    ) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT channel_id, thread_id IS NOT NULL AS is_thread, COUNT(*) c "
                "FROM messages WHERE created_ts>=? AND created_ts<? AND is_bot=0 "
                "GROUP BY channel_id ORDER BY c DESC LIMIT ?",
                (start_ts, end_ts, limit),
            ).fetchall()
        out = []
        for row in rows:
            out.append(
                {
                    "channel_id": row["channel_id"],
                    "label": self.label_for(row["channel_id"]),
                    "count": row["c"],
                }
            )
        return out

    def distinct_authors(self, start_ts: float, end_ts: float) -> int:
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(DISTINCT author_id) c FROM messages "
                "WHERE created_ts>=? AND created_ts<? AND is_bot=0",
                (start_ts, end_ts),
            ).fetchone()
        return row["c"] if row else 0

    def message_count(self, start_ts: float, end_ts: float) -> int:
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM messages WHERE created_ts>=? AND created_ts<? AND is_bot=0",
                (start_ts, end_ts),
            ).fetchone()
        return row["c"] if row else 0

    # -------------------------------------------------------------------- 推送
    def alert_exists(self, fingerprint: str, cooldown_ts: float) -> bool:
        with self._lock:
            row = self.conn.execute(
                "SELECT created_ts FROM alerts WHERE fingerprint=?", (fingerprint,)
            ).fetchone()
        return bool(row and row["created_ts"] >= cooldown_ts)

    def add_alert(self, fingerprint: str, kind: str, channel_id: str | None, body: str) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO alerts(fingerprint,kind,channel_id,body,created_ts) "
                "VALUES(?,?,?,?,?) ON CONFLICT(fingerprint) DO UPDATE SET "
                "created_ts=excluded.created_ts, body=excluded.body",
                (fingerprint, kind, channel_id, body, time.time()),
            )

    # -------------------------------------------------------------------- 保留
    def prune_messages(self, older_than_ts: float) -> int:
        """删除早于给定时间的消息，并同步清掉 FTS 索引。返回删除条数。"""
        with self._lock, self.conn:
            ids = [
                r["id"]
                for r in self.conn.execute(
                    "SELECT id FROM messages WHERE created_ts < ?", (older_than_ts,)
                ).fetchall()
            ]
            for mid in ids:
                self.conn.execute("DELETE FROM messages_fts WHERE msg_id=?", (mid,))
            self.conn.execute("DELETE FROM messages WHERE created_ts < ?", (older_than_ts,))
            self.conn.execute("DELETE FROM digests WHERE window_end < ?", (older_than_ts,))
            self.conn.execute("DELETE FROM alerts WHERE created_ts < ?", (older_than_ts,))
        return len(ids)

    # -------------------------------------------------------------------- 其他
    def label_for(self, channel_id: str, thread_id: str | None = None) -> str:
        """频道/帖子的可读名称，用于简报与引用。"""
        with self._lock:
            if thread_id:
                row = self.conn.execute(
                    "SELECT name,parent_id FROM threads WHERE id=?", (thread_id,)
                ).fetchone()
                if row:
                    parent = self.conn.execute(
                        "SELECT name FROM channels WHERE id=?", (row["parent_id"],)
                    ).fetchone()
                    parent_name = parent["name"] if parent else "?"
                    return f"{parent_name} › {row['name']}"
            row = self.conn.execute(
                "SELECT name FROM channels WHERE id=?", (channel_id,)
            ).fetchone()
            return row["name"] if row else f"#{channel_id}"

    def stats(self) -> dict[str, int]:
        with self._lock:
            q = self.conn.execute
            return {
                "messages": q("SELECT COUNT(*) c FROM messages").fetchone()["c"],
                "channels": q("SELECT COUNT(*) c FROM channels").fetchone()["c"],
                "threads": q("SELECT COUNT(*) c FROM threads").fetchone()["c"],
                "kb_chunks": q("SELECT COUNT(*) c FROM kb_docs").fetchone()["c"],
                "digests": q("SELECT COUNT(*) c FROM digests").fetchone()["c"],
                "alerts": q("SELECT COUNT(*) c FROM alerts").fetchone()["c"],
            }

    def close(self) -> None:
        with self._lock:
            self.conn.close()
