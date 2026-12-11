"""统一时间格式化。

之前 stats / transcript / utils 各写一套 UTC，digest 用配置时区，
同一个时间点在四处显示相差 8 小时。这里收口：对外展示一律走配置时区。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache


@lru_cache(maxsize=8)
def get_tz(name: str):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name or "Asia/Shanghai")
    except Exception:                                  # noqa: BLE001
        return timezone(timedelta(hours=8))


def fmt(ts: float | None, tz_name: str = "Asia/Shanghai",
        pattern: str = "%Y-%m-%d %H:%M") -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=get_tz(tz_name)).strftime(pattern)
