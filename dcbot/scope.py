"""采集范围：分类 / 频道 / 帖子 / 标签 四级白名单 + 排除优先。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def _ids(value: Any) -> set[int]:
    out: set[int] = set()
    if value is None:
        return out
    if isinstance(value, (int, str)):
        value = [value]
    for item in value:
        try:
            out.add(int(item))
        except (TypeError, ValueError):
            continue
    return out


def _tag_map(value: Any) -> dict[int, set[str]]:
    out: dict[int, set[str]] = {}
    if not isinstance(value, dict):
        return out
    for key, tags in value.items():
        try:
            cid = int(key)
        except (TypeError, ValueError):
            continue
        names = {str(t).strip().lower() for t in (tags or []) if str(t).strip()}
        if names:
            out[cid] = names
    return out


@dataclass
class Scope:
    mode: str = "denylist"                      # denylist=全采只排 / allowlist=只采白名单
    guilds: set[int] = field(default_factory=set)

    inc_categories: set[int] = field(default_factory=set)
    inc_channels: set[int] = field(default_factory=set)
    inc_threads: set[int] = field(default_factory=set)
    inc_tags: dict[int, set[str]] = field(default_factory=dict)

    exc_categories: set[int] = field(default_factory=set)
    exc_channels: set[int] = field(default_factory=set)
    exc_threads: set[int] = field(default_factory=set)

    include_starter_message: bool = True
    include_archived: bool = True
    backfill_enabled: bool = True
    backfill_days: int = 90
    reconcile_minutes: int = 10

    @classmethod
    def load(cls, path: Path) -> "Scope":
        if not path.exists():
            return cls()
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        inc = raw.get("include") or {}
        exc = raw.get("exclude") or {}
        forum = raw.get("forum") or {}
        backfill = raw.get("backfill") or {}
        return cls(
            mode=str(raw.get("mode", "denylist")).lower(),
            guilds=_ids(raw.get("guilds")),
            inc_categories=_ids(inc.get("categories")),
            inc_channels=_ids(inc.get("channels")),
            inc_threads=_ids(inc.get("threads")),
            inc_tags=_tag_map(inc.get("tags")),
            exc_categories=_ids(exc.get("categories")),
            exc_channels=_ids(exc.get("channels")),
            exc_threads=_ids(exc.get("threads")),
            include_starter_message=bool(forum.get("include_starter_message", True)),
            include_archived=bool(forum.get("include_archived", True)),
            backfill_enabled=bool(backfill.get("enabled", True)),
            backfill_days=int(backfill.get("since_days", 90) or 90),
            reconcile_minutes=int(raw.get("reconcile_minutes", 10) or 10),
        )

    # ------------------------------------------------------------------ 判定
    def allows(
        self,
        *,
        channel_id: int,
        guild_id: int | None = None,
        parent_id: int | None = None,
        category_id: int | None = None,
        thread_id: int | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        """逐条消息判定；排除优先级最高。"""
        # 服务器过滤
        if self.guilds and guild_id is not None and guild_id not in self.guilds:
            return False

        # 1) 排除
        if thread_id is not None and thread_id in self.exc_threads:
            return False
        if channel_id in self.exc_channels:
            return False
        if parent_id is not None and parent_id in self.exc_channels:
            return False
        if category_id is not None and category_id in self.exc_categories:
            return False

        # 2) 包含（频道/分类命中后，若该频道配了标签，按标签收紧）
        container = parent_id if parent_id is not None else channel_id
        if thread_id is not None and thread_id in self.inc_threads:
            return True
        if channel_id in self.inc_channels or (
            parent_id is not None and parent_id in self.inc_channels
        ):
            return self._tag_pass(container, channel_id, tags)
        if category_id is not None and category_id in self.inc_categories:
            return self._tag_pass(container, channel_id, tags)

        # 3) 兜底
        return self.mode == "denylist"

    def _tag_pass(self, container: int, channel_id: int, tags: list[str] | None) -> bool:
        """频道/分类已命中时，若配了标签则要求标签交集非空。"""
        wanted = self.inc_tags.get(channel_id) or self.inc_tags.get(container)
        if not wanted:
            return True
        have = {t.strip().lower() for t in (tags or []) if t and str(t).strip()}
        return bool(wanted & have)
