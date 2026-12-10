"""SQLite 存储层：消息归档 + 知识库分块 + 简报记录。

设计要点：
- messages / kb_docs 存正文，配套 FTS5(trigram) 虚表做检索，中文可召回。
- created_ts 用 epoch 浮点存储，范围查询不依赖字符串比较。
"""

from __future__ import annotations

import json
import sqlite3
import threading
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
    is_forum INTEGER DEFAULT 0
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
    last_activity_ts REAL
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

-- 待审核问答（知识库沉淀流水线）
CREATE TABLE IF NOT EXISTS qa_pending(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    steps TEXT,
    caveats TEXT,
    sources TEXT,
    confidence REAL DEFAULT 0,
    status TEXT DEFAULT 'pending',
    created_ts REAL
);

-- 已入库问答
CREATE TABLE IF NOT EXISTS qa_approved(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    steps TEXT,
    caveats TEXT,
    sources TEXT,
    verified_ts REAL
);
CREATE VIRTUAL TABLE IF NOT EXISTS qa_fts USING fts5(
    question, answer, qa_id UNINDEXED, tokenize='unicode61'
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
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.executescript(SCHEMA)
            # 清理历史遗留表（早期版本创建、现已废弃）
            for legacy in ("ticket_messages", "tickets"):
                self.conn.execute(f"DROP TABLE IF EXISTS {legacy}")
            self.conn.commit()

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
    ) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO channels(id,guild_id,name,kind,topic,is_forum) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, kind=excluded.kind, "
                "topic=excluded.topic, is_forum=excluded.is_forum",
                (channel_id, guild_id, name, kind, topic, int(is_forum)),
            )
            self.conn.commit()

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
    ) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO threads(id,guild_id,parent_id,name,owner_id,created_ts,archived,tags,"
                "starter_text,message_count,last_msg_id,last_activity_ts) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "name=excluded.name, archived=excluded.archived, tags=excluded.tags, "
                "starter_text=COALESCE(excluded.starter_text, threads.starter_text), "
                "message_count=COALESCE(excluded.message_count, threads.message_count), "
                "last_msg_id=COALESCE(excluded.last_msg_id, threads.last_msg_id), "
                "last_activity_ts=COALESCE(excluded.last_activity_ts, threads.last_activity_ts)",
                (
                    thread_id, guild_id, parent_id, name, owner_id, created_ts, int(archived),
                    json.dumps(list(tags or []), ensure_ascii=False),
                    starter_text, message_count, last_msg_id, last_activity_ts,
                ),
            )
            self.conn.commit()

    # ---------------------------------------------------------------- 帖子辅助
    def thread_last_msg_id(self, thread_id: str) -> str | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT last_msg_id FROM threads WHERE id=?", (thread_id,)
            ).fetchone()
        return row["last_msg_id"] if row and row["last_msg_id"] else None

    def thread_has_starter(self, thread_id: str) -> bool:
        with self._lock:
            row = self.conn.execute(
                "SELECT starter_text, last_msg_id FROM threads WHERE id=?", (thread_id,)
            ).fetchone()
        return bool(row and (row["starter_text"] or row["last_msg_id"]))

    def set_starter(self, thread_id: str, text: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE threads SET starter_text=? WHERE id=?", (text[:4000], thread_id)
            )
            self.conn.commit()

    def touch_thread(
        self,
        thread_id: str,
        last_msg_id: str | None = None,
        message_count: int | None = None,
        last_activity_ts: float | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE threads SET "
                "last_msg_id=COALESCE(?, last_msg_id), "
                "message_count=MAX(COALESCE(?, message_count), COALESCE(message_count,0)), "
                "last_activity_ts=COALESCE(?, last_activity_ts) "
                "WHERE id=?",
                (last_msg_id, message_count, last_activity_ts, thread_id),
            )
            self.conn.commit()

    def mark_deleted(self, mid: str, ts: float) -> None:
        with self._lock:
            self.conn.execute("UPDATE messages SET deleted_ts=? WHERE id=?", (ts, mid))
            self.conn.commit()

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
        with self._lock:
            self.conn.execute(
                "INSERT INTO messages(id,guild_id,channel_id,thread_id,author_id,author_name,"
                "is_bot,content,created_ts,edited_ts,attachments,reference_id,jump_url) "
                "VALUES(?,?,?,?,?,?,?,?,?,NULL,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "content=excluded.content, edited_ts=excluded.edited_ts, "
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
            self.conn.commit()

    def edit_message(self, mid: str, content: str, edited_ts: float) -> None:
        body = clean(content)[:8000]
        with self._lock:
            self.conn.execute(
                "UPDATE messages SET content=?, edited_ts=? WHERE id=?", (body, edited_ts, mid)
            )
            self.conn.execute("DELETE FROM messages_fts WHERE msg_id=?", (mid,))
            if body:
                self.conn.execute(
                    "INSERT INTO messages_fts(content, msg_id) VALUES(?,?)", (tokenize_cjk(body), mid)
                )
            self.conn.commit()

    def delete_message(self, mid: str) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM messages WHERE id=?", (mid,))
            self.conn.execute("DELETE FROM messages_fts WHERE msg_id=?", (mid,))
            self.conn.commit()

    def messages_between(
        self,
        start_ts: float,
        end_ts: float,
        limit: int = 20000,
        include_bots: bool = False,
    ) -> list[sqlite3.Row]:
        clause = "" if include_bots else " AND is_bot=0 "
        with self._lock:
            return self.conn.execute(
                "SELECT * FROM messages WHERE created_ts>=? AND created_ts<?"
                + clause
                + "ORDER BY created_ts ASC LIMIT ?",
                (start_ts, end_ts, limit),
            ).fetchall()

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
        self, query: str, limit: int = 5, since_ts: float | None = None
    ) -> list[sqlite3.Row]:
        match = fts_query(query)
        if not match:
            return []
        sql = (
            "SELECT m.* FROM messages_fts f JOIN messages m ON m.id=f.msg_id "
            "WHERE messages_fts MATCH ?"
        )
        params: list[Any] = [match]
        if since_ts:
            sql += " AND m.created_ts>=?"
            params.append(since_ts)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit * 3)
        with self._lock:
            try:
                rows = self.conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                return []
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
        with self._lock:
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
            self.conn.commit()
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
        with self._lock:
            self.conn.execute(
                "INSERT INTO digests(created_ts,window_start,window_end,scope,body) "
                "VALUES(?,?,?,?,?)",
                (created_ts, window_start, window_end, scope, body),
            )
            self.conn.commit()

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
        import time as _t

        with self._lock:
            self.conn.execute(
                "INSERT INTO alerts(fingerprint,kind,channel_id,body,created_ts) "
                "VALUES(?,?,?,?,?) ON CONFLICT(fingerprint) DO UPDATE SET "
                "created_ts=excluded.created_ts, body=excluded.body",
                (fingerprint, kind, channel_id, body, _t.time()),
            )
            self.conn.commit()

    # -------------------------------------------------------------------- 问答库
    def add_qa_pending(
        self,
        question: str,
        answer: str,
        steps: str = "",
        caveats: str = "",
        sources: str = "",
        confidence: float = 0.0,
    ) -> int:
        import time as _t

        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO qa_pending(question,answer,steps,caveats,sources,confidence,"
                "status,created_ts) VALUES(?,?,?,?,?,?, 'pending', ?)",
                (question, answer, steps, caveats, sources, confidence, _t.time()),
            )
            self.conn.commit()
            return int(cur.lastrowid or 0)

    def list_qa_pending(self, limit: int = 10) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(
                "SELECT * FROM qa_pending WHERE status='pending' ORDER BY confidence DESC, id ASC "
                "LIMIT ?",
                (limit,),
            ).fetchall()

    def approve_qa(self, qa_id: int) -> bool:
        import time as _t

        with self._lock:
            row = self.conn.execute("SELECT * FROM qa_pending WHERE id=?", (qa_id,)).fetchone()
            if not row:
                return False
            cur = self.conn.execute(
                "INSERT INTO qa_approved(question,answer,steps,caveats,sources,verified_ts) "
                "VALUES(?,?,?,?,?,?)",
                (row["question"], row["answer"], row["steps"], row["caveats"],
                 row["sources"], _t.time()),
            )
            new_id = str(cur.lastrowid)
            self.conn.execute(
                "INSERT INTO qa_fts(question, answer, qa_id) VALUES(?,?,?)",
                (tokenize_cjk(row["question"]), tokenize_cjk(row["answer"]), new_id),
            )
            self.conn.execute("UPDATE qa_pending SET status='approved' WHERE id=?", (qa_id,))
            self.conn.commit()
            return True

    def reject_qa(self, qa_id: int) -> None:
        with self._lock:
            self.conn.execute("UPDATE qa_pending SET status='rejected' WHERE id=?", (qa_id,))
            self.conn.commit()

    def search_qa(self, query: str, limit: int = 4) -> list[sqlite3.Row]:
        match = fts_query(query)
        if not match:
            return []
        with self._lock:
            try:
                return list(
                    self.conn.execute(
                        "SELECT a.* FROM qa_fts f JOIN qa_approved a ON a.id=CAST(f.qa_id AS INTEGER) "
                        "WHERE qa_fts MATCH ? ORDER BY bm25(qa_fts, 6.0, 1.0) LIMIT ?",
                        (match, limit),
                    ).fetchall()
                )
            except sqlite3.OperationalError:
                return []

    def qa_count(self) -> int:
        with self._lock:
            row = self.conn.execute("SELECT COUNT(*) c FROM qa_approved").fetchone()
        return row["c"]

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
                "qa": q("SELECT COUNT(*) c FROM qa_approved").fetchone()["c"],
                "alerts": q("SELECT COUNT(*) c FROM alerts").fetchone()["c"],
            }

    def close(self) -> None:
        with self._lock:
            self.conn.close()
