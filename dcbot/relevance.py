"""检索相关性判定：用「查询词覆盖率」代替「命中条数」。

bm25 只能排序，不能回答"这份片段到底在不在讲这件事"。实测在本地知识库上，
无关问题（如「我想买台新电脑」）也能靠字形碰撞拿到 4 条片段，于是
`min_answer_score`（数条数）永远 >= 1，兜底转人工几乎不触发。

覆盖率与语料规模无关、零 token 成本，并且在真实知识库上能把
"该回答"与"该兜底"两组完全分开（见 FIX-PLAN 附录 A 的校准表）。
"""

from __future__ import annotations

from typing import Sequence

from .utils import tokenize_cjk


def _tokens(text: str) -> set[str]:
    return {
        t for t in tokenize_cjk(text or "").split()
        if not (len(t) == 1 and t.isascii())        # 单个英文字母是噪音
    }


def coverage(question: str, texts: Sequence[str]) -> tuple[float, int, int]:
    """返回 (覆盖率, 命中词数, 查询词数)。"""
    q = _tokens(question)
    if not q:
        return 0.0, 0, 0
    if not texts:
        return 0.0, 0, len(q)
    blob = _tokens("\n".join(t for t in texts if t))
    matched = len(q & blob)
    return matched / len(q), matched, len(q)


def answerable(
    question: str, texts: Sequence[str], min_cov: float = 0.25
) -> tuple[bool, float]:
    """是否达到「可以基于这些片段作答」的门槛。

    规则：
    - 查询词 >= 3：覆盖率 >= min_cov，且至少命中 2 个词；
    - 查询词 <  3：必须全部命中。
    """
    cov, matched, total = coverage(question, texts)
    if total == 0:
        return False, 0.0
    if total < 3:
        return matched == total, cov
    return (cov >= min_cov and matched >= 2), cov
