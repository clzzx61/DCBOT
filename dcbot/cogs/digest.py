"""简报：把一段时间内的消息按频道/帖子分组，两段式（map-reduce）用模型汇总。"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands

from discord.ext import commands, tasks

from ..checks import owner_only

from ..prompts import (
    DIGEST_FINAL_SYSTEM,
    DIGEST_FINAL_USER,
    DIGEST_GROUP_SYSTEM,
    DIGEST_GROUP_USER,
)
from ..utils import split_text

log = logging.getLogger(__name__)


def _tz(name: str):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:                                     # noqa: BLE001
        return timezone(timedelta(hours=8))


def _fmt(ts: float, tz, pattern: str = "%Y-%m-%d %H:%M") -> str:
    return datetime.fromtimestamp(ts, tz=tz).strftime(pattern)


class Digest(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db
        self.llm = bot.llm
        self.tz = _tz(self.cfg.timezone)
        self._runner = self._build_runner()
        if self.cfg.digest_enabled:
            self._runner.start()

    def cog_unload(self) -> None:
        self._runner.cancel()

    # ------------------------------------------------------------------ 调度
    def _build_runner(self):
        cfg = self.cfg
        when = datetime(
            2000, 1, 1, hour=cfg.digest_hour, minute=cfg.digest_minute, tzinfo=self.tz
        ).timetz()

        @tasks.loop(time=when)
        async def runner() -> None:
            await self.bot.wait_until_ready()
            try:
                await self.run_digest(cfg.digest_lookback_hours, auto=True)
            except Exception:                             # noqa: BLE001
                log.exception("定时简报失败")

        return runner

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _group(rows) -> dict[tuple[str, str | None], list]:
        groups: dict[tuple[str, str | None], list] = defaultdict(list)
        for row in rows:
            groups[(row["channel_id"], row["thread_id"])].append(row)
        return groups

    def _transcript(self, items: list) -> str:
        limit = self.cfg.digest_group_char_limit
        lines: list[str] = []
        for row in items:
            body = (row["content"] or "").replace("\n", " ").strip()
            if not body:
                if row["attachments"] and row["attachments"] != "[]":
                    body = "（附件）"
                else:
                    continue
            stamp = _fmt(row["created_ts"], self.tz, "%H:%M")
            lines.append(f"{stamp} {row['author_name']}: {body[:400]}")

        if not lines:
            return "（无文本内容）"

        total = sum(len(x) for x in lines)
        if total <= limit:
            return "\n".join(lines)

        head: list[str] = []
        acc = 0
        for line in lines:
            head.append(line)
            acc += len(line)
            if acc > limit * 0.6:
                break
        tail: list[str] = []
        acc = 0
        head_set = set(range(len(head)))
        for i in range(len(lines) - 1, max(len(head) - 1, -1), -1):
            if len(head) + len(tail) >= len(lines):
                break
            tail.append(lines[i])
            acc += len(lines[i])
            if acc > limit * 0.35:
                break
        dropped = len(lines) - len(head) - len(tail)
        if dropped <= 0:
            return "\n".join(lines)
        return "\n".join(head + [f"…（中间 {dropped} 条省略）…"] + list(reversed(tail)))

    # ------------------------------------------------------------------ 主流程
    async def run_digest(self, hours: int, auto: bool = False) -> str:
        end = time.time()
        start = end - max(1, hours) * 3600
        rows = self.db.messages_between(start, end, limit=20000, include_bots=False)

        header = (
            f"## 社区简报 · 近 {hours} 小时\n"
            f"> {_fmt(start, self.tz)} → {_fmt(end, self.tz)} · {len(rows)} 条消息\n\n"
        )

        if not rows:
            body = header + "这段时间没有新消息。"
            await self._publish(body)
            return body

        groups = self._group(rows)
        notes: list[str] = []
        for (channel_id, thread_id), items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            if len(items) < self.cfg.digest_min_messages and len(groups) > 1:
                continue
            label = self.db.label_for(channel_id, thread_id)
            total = len(items)
            if total > 500:                      # 高频频道采样，避免爆上下文
                step = max(1, total // 300)
                items = items[::step]
                label += f"（采样 {len(items)}/{total}）"
            transcript = self._transcript(items)
            try:
                note = await self.llm.chat(
                    [
                        {"role": "system", "content": DIGEST_GROUP_SYSTEM},
                        {
                            "role": "user",
                            "content": DIGEST_GROUP_USER.format(
                                label=label,
                                start=_fmt(start, self.tz, "%m-%d %H:%M"),
                                end=_fmt(end, self.tz, "%m-%d %H:%M"),
                                count=len(items),
                                transcript=transcript,
                            ),
                        },
                    ],
                    model=self.llm.small_model,
                    temperature=0.2,
                    max_tokens=900,
                )
            except Exception as exc:                      # noqa: BLE001
                log.warning("分组摘要失败 %s: %s", label, exc)
                note = f"- （摘要失败：{exc}）"
            notes.append(f"### {label} （{len(items)} 条）\n{note}")

        if not notes:
            body = header + "消息量低于门限，未生成讨论摘要。"
            await self._publish(body)
            return body

        final_user = DIGEST_FINAL_USER.format(
            start=_fmt(start, self.tz),
            end=_fmt(end, self.tz),
            groups=len(notes),
            total=len(rows),
            notes="\n\n".join(notes),
        )

        try:
            final = await self.llm.chat(
                [
                    {"role": "system", "content": DIGEST_FINAL_SYSTEM},
                    {"role": "user", "content": final_user},
                ],
                temperature=0.3,
                max_tokens=self.cfg.llm_max_tokens,
            )
        except Exception as exc:                          # noqa: BLE001
            log.exception("总汇失败")
            final = f"（总汇生成失败：{exc}）\n\n" + "\n\n".join(notes)

        body = header + final
        await self._publish(body)
        self.db.save_digest(end, start, end, "scheduled" if auto else "manual", body)
        return body

    async def _publish(self, body: str) -> None:
        log.info("简报生成完成，长度 %s", len(body))
        channel_id = self.cfg.digest_channel_id
        if channel_id:
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                log.warning("找不到简报频道 %s", channel_id)
            else:
                for chunk in split_text(body, 1900):
                    try:
                        await channel.send(chunk)
                    except discord.HTTPException:
                        log.exception("推送简报失败")
                        break
        else:
            log.warning("未配置 DIGEST_CHANNEL_ID，简报仅落库不推送")

        if self.cfg.digest_dm_owner and self.cfg.owner_id:
            await self._dm_owner(body)

    async def _dm_owner(self, body: str) -> None:
        """私信只给需要决策的部分，不重复全文。"""
        keep = []
        grab = False
        for line in body.splitlines():
            if line.startswith("## 待你决策") or line.startswith("## 风险") or line.startswith("## 建议"):
                grab = True
            elif line.startswith("## ") and grab:
                grab = line.startswith("## 待你决策") or line.startswith("## 风险") or line.startswith("## 建议")
            if grab:
                keep.append(line)
        text = ("**简报要点**\n" + "\n".join(keep)).strip() if keep else body[:1200]
        try:
            user = self.bot.get_user(self.cfg.owner_id) or await self.bot.fetch_user(self.cfg.owner_id)
            await user.send(text[:1900])
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            log.warning("简报私信失败：%s", exc)

    # ------------------------------------------------------------------ 命令
    @commands.hybrid_command(name="digest", description="立即生成一份简报（管理员）")
    @owner_only()
    async def digest_cmd(self, ctx: commands.Context, hours: int = 24) -> None:
        await ctx.defer()
        body = await self.run_digest(max(1, min(hours, 24 * 14)))
        if not self.cfg.digest_channel_id:
            for chunk in split_text(body, 1900):
                await ctx.send(chunk)
