# 代码来源与改动记录

`vendor/` 下的仓库**只读**，不 import、不修改。抽取后重写进 `dcbot/`。

| 仓库 | 语言 | 许可证 | 时间点 | 用途 |
|---|---|---|---|---|
| [modmail-dev/Modmail](https://github.com/modmail-dev/Modmail) | Python | AGPL-3.0 | `49330b4` 2026-07-09 | 转录导出结构（`core/utils.py`）、分页 UI（`core/paginator.py`） |
| [Cog-Creators/Red-DiscordBot](https://github.com/Cog-Creators/Red-DiscordBot) | Python | GPL-3.0 | `fb07f3e` 2026-12-08 | 配置持久化与 cog 生命周期参考 |
| [Zero6992/chatGPT-discord-bot](https://github.com/Zero6992/chatGPT-discord-bot) | Python | GPL-2.0 | `213347d` 2026-09-12 | 会话隔离存储（`src/storage.py`） |
| [discord-tickets/bot](https://github.com/discord-tickets/bot) | JS | GPL-3.0 | `f7bc6fa` 2026-11-13 | 转录模板设计（仅参考） |
| [AnswerOverflow/AnswerOverflow](https://github.com/AnswerOverflow/AnswerOverflow) | TS | MIT | `6d8786f` 2026-11-10 | 帖子索引数据模型（仅参考） |
| [Tyrrrz/DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter) | C# | MIT | `249c598` 2026-12-03 | REST 分页与限速算法（仅参考） |

## 已移植

| 目标 | 来源 | 改动 |
|---|---|---|
| `dcbot/conversation.py` | chatgpt-discord-bot `src/storage.py` | `aiosqlite` → 同步 sqlite3；`fcntl` → 去掉（Windows 无）；丢弃 Session 概念；表并入主库 |
| `dcbot/transcript.py` | modmail `core/utils.py` + discord-tickets 模板 | 剥离 cog/权限依赖，改纯函数；数据来源从实时 API 改为本地库 |

## 未移植（评估后放弃）

| 候选 | 原因 |
|---|---|
| modmail `core/thread.py`（155KB） | 与 modmail 的 config / 权限 / i18n 深度耦合，搬入等于拖进半个框架；且工单已砍 |
| Red `core/config.py`（48KB） | 本项目用 `.env` + YAML，无需 JSON 配置系统 |
| chatgpt-discord-bot `src/search.py` | 依赖 xAI 专有能力，与需求无关 |

## 落地前处理

正式投入使用前：文件头注释压缩为一行 `# ported from: <repo>/<path> @ <commit>`，
来源汇总保留在本文件。许可证署名不删除。
