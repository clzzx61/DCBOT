"""用 SQLite 在线备份接口备份主库，并保留最近 N 份。

用法：
    .venv\\Scripts\\python.exe scripts\\backup_db.py
    .venv\\Scripts\\python.exe scripts\\backup_db.py --keep 30
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "bot.db"))
    ap.add_argument("--out", default=str(ROOT / "data" / "backups"))
    ap.add_argument("--keep", type=int, default=14)
    args = ap.parse_args()

    src_path = Path(args.db)
    if not src_path.exists():
        print(f"找不到数据库：{src_path}")
        return 1

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"bot-{time.strftime('%Y%m%d-%H%M%S')}.db"

    with sqlite3.connect(str(src_path)) as src, sqlite3.connect(str(dst)) as out:
        src.backup(out)

    old = sorted(out_dir.glob("bot-*.db"))
    for path in old[: max(0, len(old) - args.keep)]:
        path.unlink()

    size = dst.stat().st_size / 1048576
    print(f"备份完成：{dst}（{size:.1f} MB，保留 {args.keep} 份）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
