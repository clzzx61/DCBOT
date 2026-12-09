"""规则化消息分类：不调模型，纯词表 + 形态判断。

用于：日报筛选（只把「决策 / 冲突 / 提问」计入要点）、推送判定、
挖掘候选筛选。先用规则挡掉 90% 噪音，剩下的才值得花 token。
"""

from __future__ import annotations

import re

QUESTION = re.compile(
    r"[?？]|怎么|如何|为什么|为啥|报错|失败|无法|求|请问|有没有|能否|是否|"
    r"求助|咋整|咋办|求助|帮我看看|求指导"
)
RESOURCE = re.compile(r"https?://\S+", re.IGNORECASE)
CONFLICT = (
    "傻逼", "sb", "骗", "滚", "垃圾", "有病", "闭嘴", "别bb", "吵架",
    "拉黑", "举报你", "假货", "跑路", "退钱",
)
DECISION = (
    "决定", "确定", "就按", "定了", "结论", "改成", "拍板", "通过",
    "已修复", "已解决", "解决了", "好了", "可以了",
)
NOISE_EXACT = {
    "+1", "1", "同问", "dd", "顶", "哈哈", "哈哈哈", "收到", "ok", "okay",
    "好的", "谢谢", "感谢", "mark", "cy", "打卡", "沙发", "路过",
}
EMOJI_ONLY = re.compile(r"^[\W_]+$")


def is_noise(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return True
    if t.lower() in NOISE_EXACT:
        return True
    if len(t) <= 2:
        return True
    if EMOJI_ONLY.match(t) and not RESOURCE.search(t):
        return True
    return False


def classify(text: str, *, has_attachment: bool = False) -> str:
    """返回 question / conflict / decision / resource / noise / chat。"""
    t = (text or "").strip()
    low = t.lower()
    if not t:
        return "noise"
    # 冲突优先于噪音：两字脏话不能因为短就被判成 noise
    if any(w in low for w in CONFLICT):
        return "conflict"
    if is_noise(t):
        return "noise"
    if any(w in t for w in DECISION):
        return "decision"
    if QUESTION.search(t):
        return "question"
    if RESOURCE.search(t) or has_attachment:
        return "resource"
    return "chat"


def extract_keywords(text: str, limit: int = 8) -> list[str]:
    """粗提关键词：英文词 + 中文 2~4 字片段，用于检索改写。"""
    t = (text or "").strip()
    words = re.findall(r"[A-Za-z][A-Za-z0-9_\-.]{1,}", t)
    cjk = re.findall(r"[\u4e00-\u9fff]{2,}", t)
    out: list[str] = []
    seen: set[str] = set()
    for w in words:
        if w.lower() not in seen:
            seen.add(w.lower())
            out.append(w)
    for run in cjk:
        for n in (4, 3, 2):
            for i in range(0, max(1, len(run) - n + 1)):
                piece = run[i : i + n]
                if len(piece) == n and piece not in seen:
                    seen.add(piece)
                    out.append(piece)
                    break
            if len(out) >= limit:
                break
    return out[:limit]
