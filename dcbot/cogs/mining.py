"""知识库挖掘：候选筛选 → 模型抽取 → 人工审核 → 入库。"""

from __future__ import annotations

import json
import logging
import re
import time

import discord
from discord.ext import commands

from ..prompts import MINE_SYSTEM, MINE_USER

log = logging.getLogger(__name__)

QUESTION_TITLE = re.compile(
    r"[?？]|怎么|如何|为什么|为啥|报错|失败|无法|求|请问|有没有|能否|解决"
)
_SOLVED = ("解决了", "好了", "可以了", "谢谢", "找到原因", "已修复", "成功")


def parse_json(text: str) -> dict | None:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


class ReviewView(discord.ui.View):
    def __init__(self, cog: "Mining", qa: dict) -> None:
        super().__init__(timeout=900)
        self.cog = cog
        self.qa = dict(qa)

    @discord.ui.button(label="通过入库", style=discord.ButtonStyle.success)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        ok = self.cog.db.approve_qa(int(self.qa["id"]))
        for child in self.children:
            child.disabled = True
        await interaction.edit_original_response(
            content=("✅ 已入库 #%s\n\n%s" % (self.qa["id"], self._render()) if ok else "已处理"),
            view=self,
        )
        await self.cog.send_next(interaction.channel)

    @discord.ui.button(label="驳回", style=discord.ButtonStyle.danger)
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        self.cog.db.reject_qa(int(self.qa["id"]))
        for child in self.children:
            child.disabled = True
        await interaction.edit_original_response(
            content="❌ 已驳回 #%s" % self.qa["id"], view=self
        )
        await self.cog.send_next(interaction.channel)

    def _render(self) -> str:
        return f"Q: {self.qa.get('question','')}\nA: {self.qa.get('answer','')}"[:1200]


class Mining(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db
        self.llm = bot.llm

    # ---------------------------------------------------------------- 候选
    def collect_candidates(self, days: int, limit: int) -> list[dict]:
        since = time.time() - days * 86400
        rows = self.db.query(
            "SELECT * FROM threads WHERE created_ts>=? ORDER BY created_ts DESC LIMIT ?",
            (since, max(50, limit * 6)),
        )
        out: list[dict] = []
        for row in rows:
            title = row["name"] or ""
            if not QUESTION_TITLE.search(title):
                continue
            msgs = self.db.query(
                "SELECT author_name, content, created_ts FROM messages "
                "WHERE thread_id=? AND is_bot=0 ORDER BY created_ts ASC LIMIT 16",
                (row["id"],),
            )
            if len(msgs) < 2:
                continue
            text_blob = " ".join((m["content"] or "") for m in msgs)
            solved = any(s in text_blob for s in _SOLVED)
            out.append(
                {
                    "thread_id": row["id"],
                    "channel_id": row["channel_id"],
                    "title": title,
                    "label": self.db.label_for(row["channel_id"], row["id"]),
                    "messages": msgs,
                    "solved": solved,
                    "score": len(msgs) + (5 if solved else 0),
                }
            )
        out.sort(key=lambda c: -c["score"])
        return out[:limit]

    # ---------------------------------------------------------------- 抽取
    async def extract(self, cand: dict) -> dict | None:
        transcript = "\n".join(
            f"{m['author_name']}: {(m['content'] or '')[:300]}" for m in cand["messages"]
        )
        prompt = MINE_USER.format(label=cand["label"], title=cand["title"], transcript=transcript)
        try:
            raw = await self.llm.chat(
                [
                    {"role": "system", "content": MINE_SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                model=self.llm.small_model,
                temperature=0.1,
                max_tokens=700,
            )
        except Exception as exc:                          # noqa: BLE001
            log.warning("抽取失败 %s: %s", cand["thread_id"], exc)
            return None
        return parse_json(raw)

    # ---------------------------------------------------------------- 命令
    @commands.hybrid_command(name="mine", description="从历史帖子抽取问答，进入待审队列（管理员）")
    @commands.has_guild_permissions(manage_guild=True)
    async def mine(self, ctx: commands.Context, days: int = 0, limit: int = 0) -> None:
        await ctx.defer()
        days = days or self.cfg.mine_days
        limit = limit or self.cfg.mine_limit

        cands = self.collect_candidates(days, limit)
        if not cands:
            await ctx.reply(f"近 {days} 天没有找到像问题的帖子。")
            return

        added = 0
        skipped = 0
        for cand in cands:
            data = await self.extract(cand)
            if not data:
                skipped += 1
                continue
            conf = float(data.get("confidence") or 0)
            if not data.get("is_qa") or conf < self.cfg.mine_min_confidence:
                skipped += 1
                continue
            steps = data.get("steps") or []
            if isinstance(steps, list):
                steps = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
            self.db.add_qa_pending(
                question=str(data.get("question") or cand["title"])[:500],
                answer=str(data.get("answer") or "")[:2000],
                steps=str(steps)[:2000],
                caveats=str(data.get("caveats") or "")[:800],
                sources=f"{cand['label']}（thread {cand['thread_id']}）",
                confidence=conf,
            )
            added += 1

        await ctx.reply(
            f"扫描候选 `{len(cands)}` 个 · 入库待审 `{added}` 条 · 跳过 `{skipped}`\n"
            f"用 `!review` 逐条审核。"
        )

    @commands.hybrid_command(name="review", description="审核待入库的问答（管理员）")
    @commands.has_guild_permissions(manage_guild=True)
    async def review(self, ctx: commands.Context) -> None:
        await ctx.defer()
        await self.send_next(ctx.channel)

    async def send_next(self, channel) -> None:
        rows = self.db.list_qa_pending(1)
        if not rows:
            await channel.send("待审队列已空。")
            return
        row = rows[0]
        steps = (row["steps"] or "").strip()
        caveats = (row["caveats"] or "").strip()
        embed = discord.Embed(
            title=f"待入库问答 #{row['id']}",
            description=f"**Q** {row['question']}\n\n**A** {row['answer']}"[:3900],
            color=0xFEE75C,
        )
        if steps:
            embed.add_field(name="步骤", value=steps[:1024], inline=False)
        if caveats:
            embed.add_field(name="注意", value=caveats[:1024], inline=False)
        source = (row["sources"] or "")[:80]
        embed.set_footer(text=f"置信度 {row['confidence']:.2f} · 来源 {source}")
        await channel.send(embed=embed, view=ReviewView(self, row))
