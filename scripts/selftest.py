"""离线自检：不连 Discord、不调模型，验证存储 / 范围 / 检索 / 判定链路。

用法： .venv\\Scripts\\python.exe scripts\\selftest.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dcbot.db import Database
from dcbot.kb import sync_kb
from dcbot.scope import Scope
from dcbot.utils import fts_query, split_text

ROOT = Path(__file__).resolve().parent.parent

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="dcbot-"))
    db = Database(tmp / "test.db")
    ok = True

    def check(name: str, cond: bool, extra: str = "") -> None:
        nonlocal ok
        print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))
        ok = ok and bool(cond)

    # ---------------------------------------------------------------- 查询构造
    print("[1] FTS 查询构造")
    q = fts_query("ERR_LICENSE_401 怎么解决")
    check("中文切 bigram 并 OR", q is not None and "OR" in q, (q or "")[:60])
    check("单字返回 None", fts_query("a") is None)

    # ------------------------------------------------------------------ 范围
    print("[2] 采集范围判定")
    s = Scope.load(ROOT / "config" / "scope.yaml")
    check("默认全采", s.allows(channel_id=1, guild_id=1))
    s.exc_channels.add(10)
    check("排除频道", not s.allows(channel_id=10, guild_id=1))
    check("排除继承到帖子", not s.allows(channel_id=10, parent_id=10, thread_id=20, guild_id=1))
    s.exc_categories.add(30)
    check("排除分类", not s.allows(channel_id=31, category_id=30, guild_id=1))
    s2 = Scope(mode="allowlist")
    check("白名单默认拒绝", not s2.allows(channel_id=1, guild_id=1))
    s2.inc_channels.add(1)
    check("白名单允许指定频道", s2.allows(channel_id=1, guild_id=1))
    s3 = Scope(mode="allowlist")
    s3.inc_channels.add(5)
    s3.inc_tags[5] = {"避雷"}
    check("标签不匹配则拒绝", not s3.allows(channel_id=5, parent_id=5, thread_id=6, tags=["教程"], guild_id=1))
    check("标签匹配则允许", s3.allows(channel_id=5, parent_id=5, thread_id=6, tags=["避雷"], guild_id=1))
    s4 = Scope(guilds={99})
    check("服务器过滤", not s4.allows(channel_id=1, guild_id=1))

    # -------------------------------------------------------------- 知识库
    print("[3] 知识库索引与中文检索")
    n = sync_kb(db, ROOT / "knowledge")
    check("索引出分块", n > 0, f"{n} chunks")
    for query, expect in [
        ("八达通怎么领150", "八达通"),
        ("SoSIM 保号", "SoSIM"),
        ("LemFi 邀请奖励", "LemFi"),
        ("Roam Control 怎么装", "iloader"),
    ]:
        hits = db.search_kb(query, 5)
        blob = "\n".join(r["heading"] + "\n" + r["body"] for r in hits)
        check(f"检索『{query}』", bool(hits) and expect in blob, f"{len(hits)} hits")

    # ---------------------------------------------------------------- 消息
    print("[4] 消息归档 / 帖子元信息")
    now = time.time()
    db.upsert_channel("100", "1", "general", "text")
    db.upsert_thread(
        "200", "1", "100", "安装失败怎么解决", "42", now - 3600, False, ["bug"],
        message_count=2, last_msg_id="2", last_activity_ts=now - 50,
    )
    db.add_message(
        mid="1", guild_id="1", channel_id="100", thread_id=None,
        author_id="9", author_name="alice", is_bot=False,
        content="今天服务器又炸了，ERR_LICENSE_401 一直报", created_ts=now - 100,
    )
    db.add_message(
        mid="2", guild_id="1", channel_id="100", thread_id="200",
        author_id="8", author_name="bob", is_bot=False,
        content="安装包下不下来，提示 403", created_ts=now - 50,
    )
    check("对账游标可读", db.thread_last_msg_id("200") == "2")
    check("只有游标不算有首楼", db.thread_has_starter("200") is False)
    db.set_starter("200", "这是首楼正文")
    check("写入首楼后可判定", db.thread_has_starter("200") is True)
    check("帖子消息计数", db.count_thread_messages("200") == 1)

    rows = db.messages_between(now - 200, now + 1)
    check("时间范围查询", len(rows) == 2, f"{len(rows)}")
    hits = db.search_messages("LICENSE_401", 5)
    check("消息全文检索", any(h["id"] == "1" for h in hits))

    label = db.label_for("100", "200")
    check("帖子路径标签", label == "general › 安装失败怎么解决", label)

    print("[5] 软删除与游标更新")
    db.mark_deleted("1", time.time())
    row = db.query("SELECT deleted_ts FROM messages WHERE id='1'")[0]
    check("软删留痕", row["deleted_ts"] is not None)
    check("软删后正文仍在", bool(db.query("SELECT content FROM messages WHERE id='1'")[0]["content"]))

    db.touch_thread("200", last_msg_id="9", message_count=5)
    check("游标推进", db.thread_last_msg_id("200") == "9")

    print("[6] 文本切分")
    parts = split_text("\n".join(f"第 {i} 行内容" for i in range(400)), 1000)
    check("长文本切分", len(parts) > 1, f"{len(parts)} parts")
    check("每段不超限", all(len(p) <= 1000 for p in parts))

    print("[7] 统计")
    st = db.stats()
    print("        ", st)
    check("统计可读", st["messages"] >= 2 and st["kb_chunks"] == n)

    # ------------------------------------------------------------ 分类规则
    print("[8] 消息分类")
    from dcbot.classify import classify, extract_keywords

    cases = [
        ("这个怎么安装？", "question"),
        ("安装失败报错 401", "question"),
        ("哈哈", "noise"),
        ("+1", "noise"),
        ("你这个骗子", "conflict"),
        ("那就按 B 方案定了", "decision"),
        ("看这个 https://example.com", "resource"),
        ("今天天气不错", "chat"),
        # 回归：ASCII 冲突词必须带词边界
        ("USB 口坏了怎么办", "question"),
        ("adsb 信号", "chat"),
        # 回归：提问优先于决策
        ("这个好了吗", "question"),
        ("已经解决了", "decision"),
        ("sb", "conflict"),
        ("你是煞笔嘛", "conflict"),
    ]
    for text, want in cases:
        got = classify(text)
        check(f"classify({text[:12]}) = {want}", got == want, got)
    kws = extract_keywords("ERR_LICENSE_401 安装失败怎么办")
    check("关键词提取含错误码", any("ERR_LICENSE_401" in k for k in kws), str(kws[:4]))

    # -------------------------------------------------------------- 会话上下文
    print("[9] 多轮上下文")
    from dcbot.conversation import ConversationStore

    conv = ConversationStore(db, max_turns=4)
    ck = conv.key(1, 2, 3)
    conv.append(ck, "user", "第一个问题")
    conv.append(ck, "assistant", "第一个回答")
    conv.append(ck, "user", "第二个问题")
    check("历史可读回", len(conv.history(ck)) == 3)
    check("首条是 user", conv.history(ck)[0]["role"] == "user")
    conv.reset(ck)
    check("重置后为空", conv.history(ck) == [])

    # ---------------------------------------------------------------- 转录
    print("[10] 转录渲染")
    from dcbot.transcript import render_html, render_markdown

    msgs = [
        {"author_name": "alice", "content": "第一行\n第二行", "created_ts": now - 10},
        {"author_name": "bob", "content": "被删的", "created_ts": now - 5, "deleted_ts": now},
    ]
    md = render_markdown("测试帖", msgs)
    check("markdown 含作者", "alice" in md and "bob" in md)
    check("markdown 标记删除", "已删除" in md)
    htm = render_html("测试帖", msgs, {"频道": "#test"})
    check("html 结构完整", htm.startswith("<!doctype html>") and "</html>" in htm)
    escaped = render_html("t", [{"author_name": "x", "content": "a<b"}])
    check("html 转义", "a&lt;b" in escaped and "a<b" not in escaped)
    check("本地时区渲染", "08:00" in render_markdown("t", [{"content": "x", "created_ts": 1.0}]))

    # ---------------------------------------------------------------- 聚合
    print("[11] 统计聚合")
    hot = db.top_threads(now - 3600, now + 60, 5)
    check("热帖榜", isinstance(hot, list))
    check("独立作者数", db.distinct_authors(now - 3600, now + 60) >= 1)
    check("消息计数", db.message_count(now - 3600, now + 60) >= 2)
    created = db.threads_created_between(now - 7200, now + 60)
    check("帖子按时间取", len(created) >= 1)
    rstats = db.thread_reply_stats(["200"])
    check("帖子回复统计", rstats["200"]["replies"] == 1)

    # ------------------------------------------------------------ 修复回归
    print("[12] 修复回归")
    check("WAL 已开启", db.query("PRAGMA journal_mode")[0][0].lower() == "wal")

    # 重放消息不能清掉 edited_ts
    db.add_message(
        mid="77", guild_id="1", channel_id="100", thread_id=None, author_id="9",
        author_name="alice", is_bot=False, content="先写一版", created_ts=now - 10,
    )
    db.edit_message("77", "改过了", now - 5)
    db.add_message(
        mid="77", guild_id="1", channel_id="100", thread_id=None, author_id="9",
        author_name="alice", is_bot=False, content="对账重放", created_ts=now - 10,
    )
    edited = db.query("SELECT edited_ts FROM messages WHERE id='77'")[0]["edited_ts"]
    check("重放不清 edited_ts", edited is not None, str(edited))

    # 时间窗超限时保留最近的
    base = now + 100
    for i in range(5):
        db.add_message(
            mid=str(300 + i), guild_id="1", channel_id="700", thread_id=None,
            author_id="9", author_name="bob", is_bot=False,
            content=f"第{i}条", created_ts=base + i,
        )
    picked = db.messages_between(base - 1, base + 100, limit=3)
    check("超限保留最新三条", [r["content"] for r in picked] == ["第2条", "第3条", "第4条"],
          str([r["content"] for r in picked]))
    oldest = db.messages_between(base - 1, base + 100, limit=3, newest_first=False)
    check("newest_first=False 仍可取最老", [r["content"] for r in oldest] == ["第0条", "第1条", "第2条"],
          str([r["content"] for r in oldest]))
    with_bots_rows = db.messages_between(base - 1, base + 100, limit=3, include_bots=True)
    check("include_bots=True 不拼错 SQL", len(with_bots_rows) == 3, str(len(with_bots_rows)))

    # 机器人消息默认不进检索
    db.add_message(
        mid="900", guild_id="1", channel_id="100", thread_id=None, author_id="7",
        author_name="Bot", is_bot=True, content="ZHXQ 机器人自己的历史回答",
        created_ts=now - 3,
    )
    db.add_message(
        mid="901", guild_id="1", channel_id="100", thread_id=None, author_id="9",
        author_name="alice", is_bot=False, content="ZHXQ 人类提问", created_ts=now - 2,
    )
    bot_hits = db.search_messages("ZHXQ", 10)
    check("检索默认排除机器人", [r["id"] for r in bot_hits] == ["901"],
          str([r["id"] for r in bot_hits]))
    with_bots = db.search_messages("ZHXQ", 10, include_bots=True)
    check("显式开关可取机器人消息", len(with_bots) == 2)

    # 可见性过滤
    check("无权频道返回空", db.search_messages("ZHXQ", 10, allowed_channels={"other"}) == [])
    check("有权频道正常返回",
          len(db.search_messages("ZHXQ", 10, allowed_channels={"100"})) == 1)

    # 私有帖不进公共检索
    db.upsert_thread("800", "1", "100", "私密帖", None, now - 10, False, None,
                     is_private=True)
    db.add_message(
        mid="801", guild_id="1", channel_id="100", thread_id="800", author_id="9",
        author_name="alice", is_bot=False, content="ZHXQ 私密内容", created_ts=now - 1,
    )
    pub = [r["id"] for r in db.search_messages("ZHXQ", 10)]
    check("私有帖不进公共检索", "801" not in pub, str(pub))

    # 提问本身不能当证据（真机踩坑：自己的提问被当成证据，兜底永不触发）
    db.add_message(
        mid="950", guild_id="1", channel_id="100", thread_id=None, author_id="9",
        author_name="alice", is_bot=False, content="ZHXQ 这是提问本身", created_ts=now - 0.5,
    )
    check("默认能检索到提问本身",
          any(r["id"] == "950" for r in db.search_messages("ZHXQ", 10)))
    check("exclude_ids 排除提问",
          not any(r["id"] == "950" for r in db.search_messages("ZHXQ", 10, exclude_ids={"950"})))

    # 兜底块去重标记（真机实测：帖内会无限套娃）
    check("未兜底前无兜底块", db.thread_has_escalation("200") is False)
    db.add_message(
        mid="210", guild_id="1", channel_id="100", thread_id="200", author_id="7",
        author_name="Bot", is_bot=True,
        content="人工 有条问题需要确认\n\n**提问**：测试", created_ts=now - 40,
    )
    check("发过兜底块后能识别", db.thread_has_escalation("200") is True)

    # 覆盖率判据（附录 A 校准表）
    from dcbot.relevance import answerable
    from dcbot.timeutil import fmt as tfmt

    good = ["八达通怎么领150", "SoSIM 保号", "LemFi 邀请奖励", "Roam Control 怎么装"]
    bad = ["我想买台新电脑", "显卡驱动怎么装", "今天天气怎么样", "量子纠缠的哲学意义"]
    for question in good:
        texts = [r["body"] for r in db.search_kb(question, 3)]
        got, cov = answerable(question, texts)
        check(f"应回答『{question}』", got, f"cov={cov:.2f}")
    for question in bad:
        texts = [r["body"] for r in db.search_kb(question, 3)]
        got, cov = answerable(question, texts)
        check(f"应兜底『{question}』", not got, f"cov={cov:.2f}")

    check("时区格式化", tfmt(1, "Asia/Shanghai") == "1970-01-01 08:00",
          tfmt(1, "Asia/Shanghai"))

    # ---------------------------------------------------------------- 清理
    db.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("结果：" + ("全部通过" if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
