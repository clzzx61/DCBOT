"""配置加载：.env + config/scope.yaml -> Config。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .scope import Scope
from .utils import detect_proxy

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _ids(name: str) -> set[int]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return set()
    out: set[int] = set()
    for part in raw.replace(" ", "").replace(";", ",").split(","):
        if not part:
            continue
        try:
            out.add(int(part))
        except ValueError:
            pass
    return out


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise SystemExit(f"{name} 必须是数字，当前值：{raw!r}") from None


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "y", "on"}


def _opt_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _opt_str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip() or default


@dataclass
class Config:
    # --- 账号 ---
    token: str = ""
    command_prefix: str = "!"
    timezone: str = "Asia/Shanghai"

    # --- 范围（来自 scope.yaml，env 里只做兜底） ---
    scope: Scope = field(default_factory=Scope)

    # --- 问答工作区 ---
    assist_channel_ids: set[int] = field(default_factory=set)
    assist_forum_ids: set[int] = field(default_factory=set)
    assist_thread_ids: set[int] = field(default_factory=set)
    reply_on_mention: bool = True
    reply_on_mention_anywhere: bool = False   # false=只在答疑区响应 @bot
    answer_dms: bool = True
    auto_delete_seconds: int = 0          # >0 则频道内问答N秒后自动清理
    handoff_role_id: int | None = None    # AI 答不上时 @ 谁
    handoff_channel_id: int | None = None # 转人工落到哪个频道
    handoff_cooldown_minutes: int = 30    # 同人同频道兜底帖冷却

    # --- 答疑行为 ---
    assist_cooldown_seconds: int = 8
    assist_concurrency: int = 2
    assist_answer_noise: bool = False
    context_char_budget: int = 12000      # 多轮上下文总字数预算

    # --- 简报 ---
    digest_channel_id: int | None = None
    digest_hour: int = 9
    digest_minute: int = 0
    digest_lookback_hours: int = 24
    digest_min_messages: int = 4
    digest_group_char_limit: int = 12000
    digest_enabled: bool = True
    digest_dm_owner: bool = True
    owner_id: int | None = None

    # --- 模型 ---
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_small_model: str = ""
    llm_temperature: float = 0.2
    llm_max_tokens: int = 1600
    llm_timeout: float = 180.0
    proxy_url: str = ""

    # --- 检索 ---
    kb_dir: str = "knowledge"
    kb_top_k: int = 6
    msg_top_k: int = 4
    context_messages: int = 12
    min_answer_coverage: float = 0.25     # 查询词覆盖率低于此值就转人工
    min_answer_score: int = 1             # 已弃用，保留读取以兼容旧 .env

    # --- 推送 ---
    alert_enabled: bool = True
    alert_keywords: set[str] = field(default_factory=set)
    alert_cooldown_minutes: int = 30
    status_hours: int = 3

    # --- 答疑 ---
    rewrite_with_llm: bool = False

    # --- 其他 ---
    db_path: str = "data/bot.db"
    scope_path: str = "config/scope.yaml"
    sync_commands: bool = True
    sync_guild_id: int | None = None      # 开发期只同步测试服，秒生效
    message_retention_days: int = 0       # 0 = 不自动清理
    system_persona: str = ""

    @classmethod
    def load(cls) -> "Config":
        _load_dotenv(ROOT / ".env")
        scope_rel = _opt_str("SCOPE_PATH", "config/scope.yaml")
        scope_file = Path(scope_rel)
        if not scope_file.is_absolute():
            scope_file = ROOT / scope_file
        if not scope_file.exists():
            raise SystemExit(
                f"采集范围文件不存在：{scope_file}\n"
                "缺失会导致全量采集（含被排除的频道），这里直接拒绝启动。\n"
                "请确认 SCOPE_PATH，或从仓库恢复 config/scope.yaml。"
            )

        cfg = cls(
            token=os.getenv("DISCORD_TOKEN", "").strip(),
            command_prefix=_opt_str("COMMAND_PREFIX", "!"),
            timezone=_opt_str("TIMEZONE", "Asia/Shanghai"),
            scope=Scope.load(scope_file),
            assist_channel_ids=_ids("ASSIST_CHANNEL_IDS"),
            assist_forum_ids=_ids("ASSIST_FORUM_IDS"),
            assist_thread_ids=_ids("ASSIST_THREAD_IDS"),
            reply_on_mention=_bool("REPLY_ON_MENTION", True),
            reply_on_mention_anywhere=_bool("REPLY_ON_MENTION_ANYWHERE", False),
            answer_dms=_bool("ANSWER_DMS", True),
            auto_delete_seconds=_int("AUTO_DELETE_SECONDS", 0),
            handoff_role_id=_opt_int("HANDOFF_ROLE_ID"),
            handoff_channel_id=_opt_int("HANDOFF_CHANNEL_ID"),
            handoff_cooldown_minutes=_int("HANDOFF_COOLDOWN_MINUTES", 30),
            assist_cooldown_seconds=_int("ASSIST_COOLDOWN_SECONDS", 8),
            assist_concurrency=_int("ASSIST_CONCURRENCY", 2),
            assist_answer_noise=_bool("ASSIST_ANSWER_NOISE", False),
            context_char_budget=_int("CONTEXT_CHAR_BUDGET", 12000),
            digest_channel_id=_opt_int("DIGEST_CHANNEL_ID"),
            digest_hour=_int("DIGEST_HOUR", 9),
            digest_minute=_int("DIGEST_MINUTE", 0),
            digest_lookback_hours=_int("DIGEST_LOOKBACK_HOURS", 24),
            digest_min_messages=_int("DIGEST_MIN_MESSAGES", 4),
            digest_group_char_limit=_int("DIGEST_GROUP_CHAR_LIMIT", 12000),
            digest_enabled=_bool("DIGEST_ENABLED", True),
            digest_dm_owner=_bool("DIGEST_DM_OWNER", True),
            owner_id=_opt_int("OWNER_ID"),
            llm_base_url=_opt_str("LLM_BASE_URL", "https://api.deepseek.com/v1"),
            llm_api_key=_opt_str("LLM_API_KEY"),
            llm_model=_opt_str("LLM_MODEL", "deepseek-chat"),
            llm_small_model=_opt_str("LLM_SMALL_MODEL"),
            llm_temperature=_float("LLM_TEMPERATURE", 0.2),
            llm_max_tokens=_int("LLM_MAX_TOKENS", 1600),
            llm_timeout=_float("LLM_TIMEOUT", 180.0),
            proxy_url=_opt_str("PROXY_URL") or detect_proxy(),
            kb_dir=_opt_str("KB_DIR", "knowledge"),
            kb_top_k=_int("KB_TOP_K", 6),
            msg_top_k=_int("MSG_TOP_K", 4),
            context_messages=_int("CONTEXT_MESSAGES", 12),
            min_answer_coverage=_float("MIN_ANSWER_COVERAGE", 0.25),
            min_answer_score=_int("MIN_ANSWER_SCORE", 1),
            rewrite_with_llm=_bool("REWRITE_WITH_LLM", False),
            alert_enabled=_bool("ALERT_ENABLED", True),
            alert_keywords={
                k.strip().lower()
                for k in os.getenv("ALERT_KEYWORDS", "").split(",")
                if k.strip()
            },
            alert_cooldown_minutes=_int("ALERT_COOLDOWN_MINUTES", 30),
            status_hours=_int("STATUS_HOURS", 3),
            db_path=_opt_str("DB_PATH", "data/bot.db"),
            scope_path=scope_rel,
            sync_commands=_bool("SYNC_COMMANDS", True),
            sync_guild_id=_opt_int("SYNC_GUILD_ID"),
            message_retention_days=_int("MESSAGE_RETENTION_DAYS", 0),
            system_persona=_opt_str("SYSTEM_PERSONA"),
        )
        cfg.validate()
        return cfg

    @property
    def kb_path(self) -> Path:
        p = Path(self.kb_dir)
        return p if p.is_absolute() else ROOT / p

    @property
    def db_file(self) -> Path:
        p = Path(self.db_path)
        return p if p.is_absolute() else ROOT / p

    def validate(self) -> None:
        missing = []
        if not self.token:
            missing.append("DISCORD_TOKEN")
        if (
            not self.llm_api_key
            and "localhost" not in self.llm_base_url
            and "127.0.0.1" not in self.llm_base_url
        ):
            missing.append("LLM_API_KEY")
        if missing:
            raise SystemExit(
                "缺少必要配置：" + ", ".join(missing) + "\n请复制 .env.example 为 .env 并填写。"
            )

        if self.scope.mode not in {"denylist", "allowlist"}:
            raise SystemExit(
                f"scope.mode 只能是 denylist 或 allowlist，当前：{self.scope.mode}"
            )
        if not 0 <= self.digest_hour <= 23:
            raise SystemExit(f"DIGEST_HOUR 必须在 0-23 之间，当前：{self.digest_hour}")
        if not 0 <= self.digest_minute <= 59:
            raise SystemExit(f"DIGEST_MINUTE 必须在 0-59 之间，当前：{self.digest_minute}")
        if self.kb_top_k <= 0:
            raise SystemExit(f"KB_TOP_K 必须大于 0，当前：{self.kb_top_k}")
        if self.msg_top_k < 0:
            raise SystemExit(f"MSG_TOP_K 不能为负，当前：{self.msg_top_k}")
        if not 0.0 <= self.min_answer_coverage <= 1.0:
            raise SystemExit(
                f"MIN_ANSWER_COVERAGE 必须在 0-1 之间，当前：{self.min_answer_coverage}"
            )
        if self.assist_concurrency < 1:
            raise SystemExit(f"ASSIST_CONCURRENCY 至少为 1，当前：{self.assist_concurrency}")
        if self.context_char_budget < 1000:
            raise SystemExit(
                f"CONTEXT_CHAR_BUDGET 太小（至少 1000），当前：{self.context_char_budget}"
            )
