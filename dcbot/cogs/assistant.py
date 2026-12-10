"""答疑：工作区触发 → 查询改写 → 多路召回 → 带引用回答 → 兜底转人工。"""

from __future__ import annotations

import asyncio
import logging
import re

import discord
from discord.ext import commands

from ..conversation import ConversationStore
from ..kb import catalog_text, is_catalog_question
from ..prompts import ANSWER_USER, REWRITE_SYSTEM, REWRITE_USER, build_answer_system
from ..utils import iso, split_text

log = logging.getLogger(__name__)

_MENTION = re.compile(r"<@!?\d+>")


class Assistant(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db
        self.llm = bot.llm
        self.system_prompt = build_answer_system(self.cfg.system_persona)
        self.conv = ConversationStore(self.db)

    # ------------------------------------------------------------ 触发判定
    def should_answer(self, message: discord.Message) -> bool:
        cfg = self.cfg
        if message.author.bot or message.webhook_id:
            return False
        if message.guild is None:
            return cfg.answer_dms
        ch = message.channel
        ch_id = int(ch.id)
        parent = int(getattr(ch, "parent_id", 0) or 0)
        if ch_id in cfg.assist_channel_ids or ch_id in cfg.assist_thread_ids:
            return True
        if ch_id in cfg.assist_forum_ids or parent in cfg.assist_forum_ids:
            return True
        if parent in cfg.assist_channel_ids:
            return True
        if cfg.reply_on_mention and self.bot.user in message.mentions:
            return True
        return False

    @staticmethod
    def clean_question(message: discord.Message) -> str:
        return _MENTION.sub("", message.content or "").strip()

    # ---------------------------------------------------------------- 召回
    async def _rewrite(self, question: str) -> str:
        if not self.cfg.rewrite_with_llm:
            return question
        try:
            out = await self.llm.chat(
                [
                    {"role": "system", "content": REWRITE_SYSTEM},
                    {"role": "user", "content": REWRITE_USER.format(question=question)},
                ],
                model=self.llm.small_model,
                temperature=0.0,
                max_tokens=80,
            )
            return (out or "").strip() or question
        except Exception as exc:                          # noqa: BLE001
            log.warning("查询改写失败，退回原文：%s", exc)
            return question

    def _retrieve(self, query: str) -> dict:
        import time as _t

        return {
            "kb": self.db.search_kb(query, self.cfg.kb_top_k),
            "qa": self.db.search_qa(query, 4),
            "msgs": self.db.search_messages(query, self.cfg.msg_top_k, since_ts=_t.time() - 90 * 86400),
        }

    def _blocks(self, hit: dict) -> tuple[str, str, int]:
        kb_lines, qa_lines, msg_lines, refs = [], [], [], 0

        for i, row in enumerate(hit["kb"], 1):
            kb_lines.append(f"[K{i}] {row['path']} › {row['heading']}\n{row['body'].strip()}")
        for i, row in enumerate(hit["qa"], 1):
            extra = f"\n步骤：{row['steps']}" if row["steps"] else ""
            kb_lines.append(f"[Q{i}] 已验证问答（{row['sources']}）\nQ: {row['question']}\nA: {row['answer']}{extra}")
        for i, row in enumerate(hit["msgs"], 1):
            label = self.db.label_for(row["channel_id"], row["thread_id"])
            body = (row["content"] or "").replace("\n", " ")[:200]
            msg_lines.append(f"[C{i}] {label} · {iso(row['created_ts'])} {row['author_name']}: {body}")

        refs = len(hit["kb"]) + len(hit["qa"]) + len(hit["msgs"])
        kb_block = "\n\n".join(kb_lines) if kb_lines else "（知识库无命中）"
        ctx_block = "\n".join(msg_lines) if msg_lines else "（无相关历史讨论）"
        return kb_block, ctx_block, refs

    def _recent(self, message: discord.Message) -> str:
        ch = message.channel
        thread_id = str(ch.id) if isinstance(ch, discord.Thread) else None
        channel_id = str(ch.parent_id) if thread_id else str(ch.id)
        rows = self.db.recent_messages(channel_id, thread_id, self.cfg.context_messages)
        lines = []
        for row in rows:
            if row["id"] == str(message.id) or not (row["content"] or "").strip():
                continue
            lines.append(f"{iso(row['created_ts'])} {row['author_name']}: {row['content'][:150]}")
        return "\n".join(lines[-8:]) if lines else "（无）"

    # ---------------------------------------------------------------- 生成
    async def answer(self, message: discord.Message, question: str) -> tuple[str, int]:
        if is_catalog_question(question):
            return catalog_text(self.db), 99

        query = await self._rewrite(question)
        hit = self._retrieve(query)
        kb_block, ctx_block, refs = self._blocks(hit)

        key = self.conv.key(
            message.guild.id if message.guild else None,
            message.channel.id,
            message.author.id,
        )
        history = self.conv.history(key)

        user_prompt = ANSWER_USER.format(
            kb=kb_block,
            context=ctx_block + "\n\n【本频道近期】\n" + self._recent(message),
            author=message.author.display_name,
            question=question,
        )
        messages = [{"role": "system", "content": self.system_prompt}]
        messages.extend(history)
        messages.append({"role": "user", "content": user_prompt})

        text = await self.llm.chat(
            messages,
            temperature=self.cfg.llm_temperature,
            max_tokens=self.cfg.llm_max_tokens,
        )

        self.conv.append(key, "user", question)
        self.conv.append(key, "assistant", text[:800])

        if refs == 0:
            text += "\n\n> 知识库里没有找到可靠依据，以上为通用建议。"
        return text, refs

    async def answer_from_text(self, author: str, question: str) -> str:
        if is_catalog_question(question):
            return catalog_text(self.db)

        query = await self._rewrite(question)
        kb_block, ctx_block, _ = self._blocks(self._retrieve(query))
        prompt = ANSWER_USER.format(
            kb=kb_block, context=ctx_block, author=author, question=question
        )
        return await self.llm.chat(
            [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": prompt},
            ],
            temperature=self.cfg.llm_temperature,
            max_tokens=self.cfg.llm_max_tokens,
        )

    # ---------------------------------------------------------------- 兜底
    async def handoff(self, message: discord.Message, question: str, attempt: str) -> str | None:
        ch = message.channel
        thread = ch if isinstance(ch, discord.Thread) else None
        if thread is None:
            name = f"待人工 · {question[:50]}"
            try:
                if isinstance(ch, discord.ForumChannel):
                    created = await ch.create_thread(name=name, content=f"**问题**：{question}")
                    thread = created.thread if hasattr(created, "thread") else created
                else:
                    thread = await ch.create_thread(name=name, auto_archive_duration=1440)
            except (discord.Forbidden, discord.HTTPException) as exc:
                log.warning("开帖失败：%s", exc)
                return None

        ping = f"<@&{self.cfg.handoff_role_id}>" if self.cfg.handoff_role_id else "人工"
        body = (
            f"{ping} 有条问题需要确认\n\n"
            f"**提问**：{question}\n\n"
            f"**AI 尝试**：\n{attempt[:1200]}"
        )
        try:
            await thread.send(body[:1900])
        except discord.HTTPException:
            log.exception("兜底帖发送失败")
            return None
        return thread.jump_url if hasattr(thread, "jump_url") else None

    # ---------------------------------------------------------------- 发送
    async def _purge_later(self, msgs: list[discord.Message], delay: int) -> None:
        await asyncio.sleep(delay)
        for m in msgs:
            try:
                await m.delete()
            except discord.HTTPException:
                pass

    async def _send(self, message: discord.Message, text: str) -> None:
        sent: list[discord.Message] = []
        for i, chunk in enumerate(split_text(text, 1900) or ["（空回答）"]):
            try:
                if i == 0:
                    sent.append(await message.reply(chunk, mention_author=False))
                else:
                    sent.append(await message.channel.send(chunk))
            except discord.HTTPException:
                log.exception("发送回答失败")
                return
        if self.cfg.auto_delete_seconds > 0 and not isinstance(
            message.channel, discord.Thread
        ):
            asyncio.create_task(self._purge_later(sent, self.cfg.auto_delete_seconds))

    # ---------------------------------------------------------------- 事件
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if not self.should_answer(message):
            return
        # 命令消息不参与答疑：`!kb-reload` 这类应只执行命令本身
        try:
            ctx = await self.bot.get_context(message)
            if ctx.valid:
                return
        except Exception:                                 # noqa: BLE001
            pass
        question = self.clean_question(message)
        if not question:
            await self._send(message, "把问题直接打出来就行，我按知识库回答。")
            return

        reaction = None
        try:
            reaction = await message.add_reaction("⏳")
        except discord.HTTPException:
            pass

        refs = 0
        text = ""
        try:
            async with message.channel.typing():
                text, refs = await self.answer(message, question)
        except Exception as exc:                          # noqa: BLE001
            log.exception("回答失败")
            text = f"模型调用失败：`{type(exc).__name__}: {exc}`"

        await self._send(message, text)

        if refs < self.cfg.min_answer_score:
            url = await self.handoff(message, question, text)
            if url:
                await self._send(message, f"已开帖记录，等人工补充 → {url}")

        if reaction is not None:
            try:
                await reaction.remove(self.bot.user)
            except discord.HTTPException:
                pass

    # ---------------------------------------------------------------- 命令
    @commands.hybrid_command(name="ask", description="直接向知识库提一个问题")
    async def ask(self, ctx: commands.Context, *, question: str) -> None:
        await ctx.defer(ephemeral=ctx.interaction is not None)
        try:
            text = await self.answer_from_text(ctx.author.display_name, question)
        except Exception as exc:                          # noqa: BLE001
            log.exception("ask 失败")
            text = f"模型调用失败：`{type(exc).__name__}: {exc}`"
        for chunk in split_text(text, 1900):
            await ctx.send(chunk)

    @commands.hybrid_command(name="reset", description="清空与我的对话上下文")
    async def reset(self, ctx: commands.Context) -> None:
        key = self.conv.key(
            ctx.guild.id if ctx.guild else None, ctx.channel.id, ctx.author.id
        )
        self.conv.reset(key)
        await ctx.reply("上下文已清空。", ephemeral=True, mention_author=False)
