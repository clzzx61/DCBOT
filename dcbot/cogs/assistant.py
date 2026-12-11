"""答疑：工作区触发 → 多路召回 → 覆盖率判定 → 带引用回答 → 兜底转人工。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time

import discord
from discord.ext import commands

from ..acl import visible_containers
from ..classify import classify
from ..conversation import ConversationStore
from ..kb import catalog_text, is_catalog_question
from ..notify import notify_owner
from ..prompts import ANSWER_USER, REWRITE_SYSTEM, REWRITE_USER, build_answer_system
from ..relevance import answerable
from ..utils import iso, split_text

log = logging.getLogger(__name__)

_MENTION = re.compile(r"<@!?\d+>")
NO_MENTIONS = discord.AllowedMentions.none()
NO_EVIDENCE_NOTE = "\n\n> 知识库里没有找到可靠依据，以上为通用建议。"


class Assistant(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.cfg = bot.cfg
        self.db = bot.db
        self.llm = bot.llm
        self.system_prompt = build_answer_system(self.cfg.system_persona)
        self.conv = ConversationStore(self.db)
        self._sem = asyncio.Semaphore(max(1, self.cfg.assist_concurrency))
        self._last_ask: dict[int, float] = {}

    # ------------------------------------------------------------ 触发判定
    def _in_assist_scope(self, message: discord.Message) -> bool:
        cfg = self.cfg
        ch = message.channel
        ch_id = int(ch.id)
        parent = int(getattr(ch, "parent_id", 0) or 0)
        return (
            ch_id in cfg.assist_channel_ids
            or ch_id in cfg.assist_thread_ids
            or ch_id in cfg.assist_forum_ids
            or parent in cfg.assist_forum_ids
            or parent in cfg.assist_channel_ids
        )

    def should_answer(self, message: discord.Message) -> bool:
        cfg = self.cfg
        if message.author.bot or message.webhook_id:
            return False
        if message.guild is None:
            return cfg.answer_dms
        if self._in_assist_scope(message):
            return True
        if cfg.reply_on_mention and self.bot.user in message.mentions:
            # 默认只在答疑区回答；任意频道 @bot 需显式开启
            return cfg.reply_on_mention_anywhere
        return False

    @staticmethod
    def clean_question(message: discord.Message) -> str:
        return _MENTION.sub("", message.content or "").strip()

    # -------------------------------------------------------------- 节流
    def _throttle(self, user_id: int) -> float:
        """返回还需等待的秒数；0 表示放行。"""
        cooldown = self.cfg.assist_cooldown_seconds
        if cooldown <= 0:
            return 0.0
        now = time.monotonic()
        last = self._last_ask.get(user_id, 0.0)
        remain = cooldown - (now - last)
        if remain > 0:
            return remain
        self._last_ask[user_id] = now
        if len(self._last_ask) > 4096:
            cutoff = now - cooldown * 8
            self._last_ask = {k: v for k, v in self._last_ask.items() if v > cutoff}
        return 0.0

    # -------------------------------------------------------------- 可见性
    def _visible(self, ctx_or_message) -> set[str] | None:
        return visible_containers(
            getattr(ctx_or_message, "guild", None),
            getattr(ctx_or_message, "author", None),
            self.cfg.owner_id,
        )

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

    def _retrieve(
        self,
        query: str,
        allowed: set[str] | None,
        exclude_ids: set[str] | None = None,
        own: tuple[str, str] | None = None,
    ) -> dict:
        """召回知识库 + 历史讨论。

        exclude_ids — 排除提问本身；own=(author_id, container) 时再排除提问者
        在同一容器里的近期发言。否则"自己的提问"会被当证据，覆盖率恒为 1.0，
        兜底永远不触发（真机实测踩到）。
        """
        msgs = self.db.search_messages(
            query,
            self.cfg.msg_top_k,
            since_ts=time.time() - 90 * 86400,
            allowed_channels=allowed,
            exclude_ids=exclude_ids,
        )
        if own:
            author_id, container = own
            msgs = [
                r for r in msgs
                if not (str(r["author_id"]) == author_id
                        and str(r["channel_id"]) == container)
            ]
        return {"kb": self.db.search_kb(query, self.cfg.kb_top_k), "msgs": msgs}

    def _blocks(self, hit: dict) -> tuple[str, str]:
        kb_lines: list[str] = []
        msg_lines: list[str] = []

        for i, row in enumerate(hit["kb"], 1):
            kb_lines.append(f"[K{i}] {row['path']} › {row['heading']}\n{row['body'].strip()}")
        for i, row in enumerate(hit["msgs"], 1):
            label = self.db.label_for(row["channel_id"], row["thread_id"])
            body = (row["content"] or "").replace("\n", " ")[:200]
            msg_lines.append(
                f"[C{i}] {label} · {iso(row['created_ts'], self.cfg.timezone)} "
                f"{row['author_name']}: {body}"
            )

        kb_block = "\n\n".join(kb_lines) if kb_lines else "（知识库无命中）"
        ctx_block = "\n".join(msg_lines) if msg_lines else "（无相关历史讨论）"
        return kb_block, ctx_block

    def _evidence(self, hit: dict) -> list[str]:
        return [r["body"] for r in hit["kb"]] + [
            (r["content"] or "") for r in hit["msgs"]
        ]

    def _recent(self, message: discord.Message) -> str:
        ch = message.channel
        thread_id = str(ch.id) if isinstance(ch, discord.Thread) else None
        channel_id = str(ch.parent_id) if thread_id else str(ch.id)
        rows = self.db.recent_messages(channel_id, thread_id, self.cfg.context_messages)
        lines = []
        for row in rows:
            if row["id"] == str(message.id) or not (row["content"] or "").strip():
                continue
            lines.append(
                f"{iso(row['created_ts'], self.cfg.timezone)} "
                f"{row['author_name']}: {row['content'][:150]}"
            )
        return "\n".join(lines[-8:]) if lines else "（无）"

    def _trim_history(self, history: list[dict[str, str]]) -> list[dict[str, str]]:
        """按总字数裁剪多轮上下文，避免超过模型上下文窗口。"""
        budget = self.cfg.context_char_budget
        out: list[dict[str, str]] = []
        used = 0
        for turn in reversed(history):
            used += len(turn.get("content") or "")
            if used > budget:
                break
            out.append(turn)
        out.reverse()
        while out and out[0]["role"] != "user":
            out.pop(0)
        return out

    # ---------------------------------------------------------------- 生成
    async def answer(self, message: discord.Message, question: str) -> tuple[str, bool]:
        if is_catalog_question(question):
            return catalog_text(self.db), True

        query = await self._rewrite(question)
        ch = message.channel
        container = str(ch.parent_id) if isinstance(ch, discord.Thread) else str(ch.id)
        hit = self._retrieve(
            query,
            self._visible(message),
            exclude_ids={str(message.id)},
            own=(str(message.author.id), container),
        )
        kb_block, ctx_block = self._blocks(hit)
        ok, _cov = answerable(question, self._evidence(hit), self.cfg.min_answer_coverage)

        key = self.conv.key(
            message.guild.id if message.guild else None,
            message.channel.id,
            message.author.id,
        )
        history = self._trim_history(self.conv.history(key))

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

        if not ok:
            text += NO_EVIDENCE_NOTE
        return text, ok

    async def answer_from_text(
        self, author: str, question: str, allowed: set[str] | None = None
    ) -> tuple[str, bool]:
        if is_catalog_question(question):
            return catalog_text(self.db), True

        query = await self._rewrite(question)
        hit = self._retrieve(query, allowed)
        kb_block, ctx_block = self._blocks(hit)
        ok, _cov = answerable(question, self._evidence(hit), self.cfg.min_answer_coverage)

        prompt = ANSWER_USER.format(
            kb=kb_block, context=ctx_block, author=author, question=question
        )
        text = await self.llm.chat(
            [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": prompt},
            ],
            temperature=self.cfg.llm_temperature,
            max_tokens=self.cfg.llm_max_tokens,
        )
        if not ok:
            text += NO_EVIDENCE_NOTE
        return text, ok

    # ---------------------------------------------------------------- 兜底
    @staticmethod
    def _thread_capable(channel) -> bool:
        return isinstance(channel, (discord.TextChannel, discord.ForumChannel))

    def _handoff_target(self, message: discord.Message):
        """兜底落到哪：原频道能开帖就用原频道，否则回落到 HANDOFF_CHANNEL_ID。"""
        ch = message.channel
        if message.guild is not None and self._thread_capable(ch):
            return ch
        if self.cfg.handoff_channel_id:
            target = self.bot.get_channel(self.cfg.handoff_channel_id)
            if self._thread_capable(target):
                return target
        return None

    async def handoff(
        self, message: discord.Message, question: str, attempt: str
    ) -> str | None:
        ch = message.channel
        thread = ch if isinstance(ch, discord.Thread) else None
        target = None

        if thread is not None:
            # 已经在「待人工」帖里：兜底块只发一次，别在帖子里无限套娃。
            # （真机实测：用户在兜底帖里连发三句，帖子被塞了 3 个兜底块）
            if thread.name.startswith("待人工") or self.db.thread_has_escalation(
                str(thread.id)
            ):
                return None

        # 同一个问题在冷却窗口内只开一次帖、只通知一次
        cooldown = max(1, self.cfg.handoff_cooldown_minutes) * 60
        qhash = hashlib.sha1(question.strip().encode("utf-8")).hexdigest()[:12]
        fp = f"handoff:{ch.id}:{message.author.id}:{qhash}"
        if thread is None and self.db.alert_exists(fp, time.time() - cooldown):
            log.info("同一问题刚开过帖，跳过重复兜底：%s", question[:40])
            return None

        if thread is None:
            target = self._handoff_target(message)
            if target is None:
                log.warning(
                    "无处兜底：频道 %s 不能开帖，且 HANDOFF_CHANNEL_ID 未配置或不可用",
                    ch.id,
                )
                return None

        origin = ""
        if thread is None and target is not None and target.id != ch.id:
            origin = f"（来自 `{ch}` · {message.author}）\n\n"

        name = f"待人工 · {question[:50]}"
        if thread is None:
            try:
                if isinstance(target, discord.ForumChannel):
                    created = await target.create_thread(
                        name=name, content=origin + f"**问题**：{question}"
                    )
                    thread = created.thread
                else:
                    # 注意：discord.py 的 create_thread(type=None) 默认建**私密帖**，
                    # 提问者根本看不见（12-10 的三条兜底帖就是这样废掉的）。
                    thread = await target.create_thread(
                        name=name,
                        auto_archive_duration=1440,
                        type=discord.ChannelType.public_thread,
                    )
            except discord.Forbidden:
                # 没有「创建公开子区」权限：退回私密帖，并把提问者拉进去
                try:
                    thread = await target.create_thread(
                        name=name, auto_archive_duration=1440
                    )
                    await thread.add_user(message.author)
                    log.info("公开帖权限不足，已建私密帖并邀请提问者 %s", thread.id)
                except (discord.Forbidden, discord.HTTPException, AttributeError) as exc:
                    log.warning("开帖失败：%s", exc)
                    return None
            except (discord.HTTPException, AttributeError) as exc:
                log.warning("开帖失败：%s", exc)
                return None

        role = (
            discord.Object(id=self.cfg.handoff_role_id)
            if self.cfg.handoff_role_id
            else None
        )
        ping = f"<@&{self.cfg.handoff_role_id}>" if self.cfg.handoff_role_id else "人工"
        body = (
            f"{ping} 有条问题需要确认\n\n"
            f"{origin}**提问**：{question}\n\n"
            f"**AI 尝试**：\n{attempt[:1200]}"
        )
        try:
            await thread.send(
                body[:1900],
                allowed_mentions=discord.AllowedMentions(
                    roles=[role] if role else [], everyone=False, users=[]
                ),
            )
        except discord.HTTPException:
            log.exception("兜底帖发送失败")
            return None

        url = getattr(thread, "jump_url", None)

        # 通知闭环：同一问题同一冷却窗口只通知一次（fp 已含问题指纹）
        if not self.db.alert_exists(fp, time.time() - cooldown):
            self.db.add_alert(fp, "handoff", str(ch.id), question[:200])
            await notify_owner(
                self.bot, self.cfg,
                f"**需要人工**（{message.author}）\n{question[:400]}\n{url or ''}",
            )
        return url

    # ---------------------------------------------------------------- 发送
    def _llm_error_text(self, exc: Exception) -> str:
        """把模型故障转成可定位的一行提示（旧版只给 `LLMError: `，什么也看不出）。"""
        detail = (str(exc) or repr(exc) or "（无详细信息）").strip()
        return (
            f"模型调用失败：`{type(exc).__name__}: {detail[:300]}`\n"
            f"> 模型 `{self.cfg.llm_model}` · 端点 `{self.cfg.llm_base_url}`"
            "（本机跑 `python scripts/check_llm.py` 可分层定位）"
        )

    async def _send(self, message: discord.Message, text: str) -> None:
        for i, chunk in enumerate(split_text(text, 1900) or ["（空回答）"]):
            try:
                if i == 0:
                    try:
                        await message.reply(
                            chunk, mention_author=False, allowed_mentions=NO_MENTIONS
                        )
                    except discord.HTTPException:
                        # 提问已被 AUTO_DELETE_SECONDS 清掉或用户撤回：引用会失败，降级直发
                        log.warning("引用回复失败，降级为普通发送")
                        await message.channel.send(chunk, allowed_mentions=NO_MENTIONS)
                else:
                    await message.channel.send(chunk, allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                log.exception("发送回答失败")
                return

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
        if not self.cfg.assist_answer_noise and classify(question) == "noise":
            return

        remain = self._throttle(message.author.id)
        if remain > 0:
            await self._send(message, f"先等一下（{remain:.0f}s 后可以再问）。")
            return

        reaction = None
        try:
            reaction = await message.add_reaction("⏳")
        except discord.HTTPException:
            pass

        ok = False
        failed = False
        text = ""
        try:
            async with self._sem:
                async with message.channel.typing():
                    text, ok = await self.answer(message, question)
        except Exception as exc:                          # noqa: BLE001
            log.exception("回答失败")
            failed = True
            text = self._llm_error_text(exc)

        await self._send(message, text)

        # 只在"回答成功但证据不足"时兜底；模型故障时不要把错误也开成帖子
        if not ok and not failed:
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
        remain = self._throttle(ctx.author.id)
        if remain > 0:
            await ctx.send(f"先等一下（{remain:.0f}s 后可以再问）。")
            return
        try:
            text, _ok = await self.answer_from_text(
                ctx.author.display_name, question, self._visible(ctx)
            )
        except Exception as exc:                          # noqa: BLE001
            log.exception("ask 失败")
            text = self._llm_error_text(exc)
        for chunk in split_text(text, 1900):
            await ctx.send(chunk, allowed_mentions=NO_MENTIONS)

    @commands.hybrid_command(name="reset", description="清空与我的对话上下文")
    async def reset(self, ctx: commands.Context) -> None:
        key = self.conv.key(
            ctx.guild.id if ctx.guild else None, ctx.channel.id, ctx.author.id
        )
        self.conv.reset(key)
        await ctx.reply("上下文已清空。", ephemeral=True, mention_author=False)
