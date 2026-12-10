"""列出 Bot 所在服务器的所有频道 ID，并生成可直接粘贴的 .env 片段。

只需要 DISCORD_TOKEN，不连 Gateway、不调模型。

用法：
    .venv\\Scripts\\python scripts\\setup_ids.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import httpx

ROOT = Path(__file__).resolve().parent.parent
API = "https://discord.com/api/v10"

KIND = {
    0: "text",
    2: "voice",
    4: "category",
    5: "announcement",
    13: "stage",
    15: "forum",
    16: "media",
}


def load_token() -> str:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("DISCORD_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def main() -> int:
    token = load_token()
    if not token:
        print("未找到 DISCORD_TOKEN。")
        print(f"请先复制 .env.example 为 .env，并填好 DISCORD_TOKEN：{ROOT / '.env'}")
        return 1

    headers = {"Authorization": f"Bot {token}"}
    from dcbot.utils import detect_proxy

    proxy = detect_proxy() or None
    if proxy:
        print(f"使用代理：{proxy}")
    with httpx.Client(
        base_url=API, headers=headers, timeout=30, trust_env=False, proxy=proxy
    ) as cli:
        me = cli.get("/users/@me")
        if me.status_code == 401:
            print("Token 无效（401）。去 Developer Portal 重新 Reset Token。")
            return 1
        me.raise_for_status()
        bot = me.json()
        print(f"Bot：{bot['username']}#{bot.get('discriminator', '0')}  (id={bot['id']})")
        print()

        guilds = cli.get("/users/@me/guilds").json()
        if not guilds:
            print("这个 Bot 还没加入任何服务器。先用邀请链接把它拉进去。")
            return 1

        assist, digest, owner = [], "", ""

        for g in guilds:
            detail = cli.get(f"/guilds/{g['id']}").json()
            print(f"服务器：{detail.get('name')}   (id={g['id']})")
            if not owner:
                owner = str(detail.get("owner_id") or "")
                if owner:
                    print(f"  所有者 user_id：{owner}   ← 这个填 OWNER_ID")

            channels = cli.get(f"/guilds/{g['id']}/channels").json()
            by_cat: dict[str | None, list] = {}
            cat_name = {}
            for ch in channels:
                if ch["type"] == 4:
                    cat_name[ch["id"]] = ch["name"]
            for ch in channels:
                if ch["type"] == 4:
                    continue
                by_cat.setdefault(ch.get("parent_id"), []).append(ch)

            for cat_id, items in by_cat.items():
                label = cat_name.get(cat_id, "（无分类）") if cat_id else "（无分类）"
                print(f"  📁 {label}")
                for ch in sorted(items, key=lambda c: c.get("position", 0)):
                    kind = KIND.get(ch["type"], str(ch["type"]))
                    flag = ""
                    if kind in {"forum", "media"}:
                        flag = "  ← 论坛型，可作为答疑区"
                    print(f"     #{ch['name']:<24} {kind:<11} id={ch['id']}{flag}")
                    if any(k in ch["name"].lower() for k in ("答疑", "回答", "求助", "ask", "support")):
                        assist.append(ch["id"])
                    if any(k in ch["name"].lower() for k in ("日报", "简报", "digest", "report")):
                        digest = ch["id"]
            print()

        print("=" * 60)
        print("把下面几行填进 .env（按你的实际频道改）：")
        print("=" * 60)
        print(f"ASSIST_CHANNEL_IDS={','.join(assist) if assist else '答疑频道ID'}")
        print(f"ASSIST_FORUM_IDS={'答疑论坛ID' if not assist else ''}")
        print(f"DIGEST_CHANNEL_ID={digest or '日报频道ID'}")
        print(f"OWNER_ID={owner or '你的用户ID'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
