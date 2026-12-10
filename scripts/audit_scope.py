"""审计采集范围：逐频道判定是否在采集范围内，并列出已落库的数据量。

用法：
    .venv\\Scripts\\python scripts\\audit_scope.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from dcbot.config import Config
from dcbot.db import Database
from dcbot.scope import Scope

KIND = {
    "text": "文字",
    "forum": "论坛",
    "voice": "语音",
    "category": "分类",
    "announcement": "公告",
    "media": "媒体",
    "stage": "舞台",
}


def main() -> int:
    cfg = Config.load()
    db = Database(cfg.db_file)
    scope: Scope = cfg.scope

    print("=" * 78)
    print("采集范围配置")
    print("=" * 78)
    print(f"  模式: {scope.mode}")
    print(f"  排除频道: {sorted(scope.exc_channels) or '无'}")
    print(f"  排除分类: {sorted(scope.exc_categories) or '无'}")
    print(f"  包含频道: {sorted(scope.inc_channels) or '无（全采）'}")
    print(f"  对账间隔: {scope.reconcile_minutes} 分钟")
    print(f"  回填天数: {scope.backfill_days} 天")
    print(f"  论坛首楼: {'采' if scope.include_starter_message else '不采'}")
    print()

    channels = db.query("SELECT * FROM channels ORDER BY name")
    cats = {r["id"]: r["name"] for r in channels if r["kind"] == "category"}

    counts = {
        r["channel_id"]: r["c"]
        for r in db.query("SELECT channel_id, COUNT(*) c FROM messages GROUP BY channel_id")
    }
    thread_counts = {
        r["parent_id"]: r["c"]
        for r in db.query("SELECT parent_id, COUNT(*) c FROM threads GROUP BY parent_id")
    }

    print("=" * 78)
    print("逐频道判定")
    print("=" * 78)
    cur_cat = None
    for row in channels:
        kind = row["kind"]
        if kind == "category":
            cur_cat = row["name"]
            print(f"\n📁 {row['name']}")
            continue
        cat_id = int(row["id"]) if False else None
        # 从库里的分类归属反查：channels 表没存 parent，用 category 判定走 ID 集合
        allowed = scope.allows(
            channel_id=int(row["id"]),
            guild_id=int(row["guild_id"]) if row["guild_id"] else None,
            category_id=None,
        )
        mark = "✅ 采集" if allowed else "⛔ 跳过"
        extra = ""
        if kind == "voice":
            extra = "（语音频道，不产生消息）"
        elif not allowed:
            extra = "（在 exclude 名单里）"
        n = counts.get(row["id"], 0)
        t = thread_counts.get(row["id"], 0)
        print(
            f"   {mark}  #{row['name']:<26} {KIND.get(kind, kind):<5}"
            f" 消息 {n:<5} 帖子 {t:<4} {extra}"
        )

    print()
    print("=" * 78)
    print("已落库的数据")
    print("=" * 78)
    s = db.stats()
    for k, v in s.items():
        print(f"  {k:12s} {v}")

    print()
    print("  最近 5 条消息：")
    for r in db.query(
        "SELECT author_name, content, created_ts, channel_id FROM messages "
        "ORDER BY created_ts DESC LIMIT 5"
    ):
        import datetime

        ts = datetime.datetime.fromtimestamp(r["created_ts"]).strftime("%m-%d %H:%M")
        label = db.label_for(r["channel_id"])
        body = (r["content"] or "").replace("\n", " ")[:50]
        print(f"    {ts} {label} {r['author_name']}: {body}")

    print()
    print("  存储的字段（messages 表）：")
    cols = [c[1] for c in db.query("PRAGMA table_info(messages)")]
    print("    " + ", ".join(cols))

    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
