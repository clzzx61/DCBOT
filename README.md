# Discord 社区助理

盯频道、答问题、出简报。个人自用、单进程、SQLite。

- 功能逐项说明（能做什么 / 怎么实现）→ [功能说明.md](功能说明.md)
- 完整设计（架构 / 分期 / 取舍）→ [完整方案.md](完整方案.md)
- 代码来源与移植记录 → [PROVENANCE.md](PROVENANCE.md)
- 许可证 → [LICENSE](LICENSE)

---

## 快速开始（Windows）

```powershell
cd "D:\Codex app\Done\Discord-Bot"

# 1. 依赖
python -m venv .venv
.venv\Scripts\pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

# 2. 配置
Copy-Item .env.example .env
notepad .env                      # 填 DISCORD_TOKEN / LLM_* / 频道 ID

# 3. 拿频道 ID（自动列出并生成 .env 片段）
.venv\Scripts\python scripts\setup_ids.py

# 4. 启动
start.bat
```

Linux / 服务器：

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
python -m dcbot.main
# 或
docker compose up -d --build
```

---

## ⚠ 数据流向

模型调用会把**知识库片段 + 频道消息摘要 + 提问原文**发到 `LLM_BASE_URL`。
默认示例是 DeepSeek 官方地址；如果你填的是第三方中转站，等于把社区内容
和 API Key 一起交给了对方。`.env` 里改之前先确认对方可信。

Discord 侧只存数据库（`data/bot.db`），不外传；备份用 `scripts/backup_db.py`。

---

## 脚本一览

| 脚本 | 什么时候用 |
|---|---|
| `scripts/setup_ids.py` | 第一次建 `.env`：列出所有频道并生成配置片段 |
| `scripts/check_llm.py` | 换模型端点后：按 DNS→TCP→TLS→鉴权→对话 五层定位问题 |
| `scripts/ask.py "<问题>"` | 不进 Discord 直接测知识库检索与回答（会打印覆盖率） |
| `scripts/audit_scope.py` | 审计采集范围：逐频道判定采/不采（按分类分组）+ 已落库数据量 |
| `scripts/backup_db.py` | 在线备份主库，默认保留最近 14 份到 `data/backups/` |
| `scripts/selftest.py` | 离线自检（75 项，不连网不调模型，用临时库） |
| `scripts/loadtest.py` | cog 装载与命令注册自检（25 项，用临时库） |
| `scripts/verify.ps1` | 一键跑：自检 + 装载 + ruff + BOM 检查 |

改了代码先跑一键自检（PowerShell 默认禁止运行未签名脚本，用下面的方式调用）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify.ps1
# 或双击 scripts\verify.bat
```

`ruff` 未安装时会自动跳过（`pip install ruff` 后生效）。

---

## 知识库

`knowledge/` 放 `.md` / `.txt`，支持多层子目录。

- **路径中任意一段以 `_` 或 `.` 开头的都不参与索引**，用来放素材、原始导出、草稿
- `_assets/` 放流程截图，`_raw/` 放原始导出归档（含社区作者信息，**不进版本库**）
- 改完执行 `!kb-reload`，不用重启

写法要点（详细见模板）：一节一个 `##`，每节 1000 字内，写用户会搜到的口语说法。

---

## Bot 需要开的权限

Developer Portal → Bot：

- **Message Content Intent**（必须，否则采到的都是空字符串）
- **Server Members Intent**（成员相关功能）
- **Presence Intent**（可选）

邀请权限只要这些，不要给 Administrator：

```
View Channels             查看频道
Send Messages             发送消息
Send Messages in Threads  在子区中发送消息
Create Public Threads     创建公共子区（兜底开帖需要）
Read Message History      阅读消息历史记录
Add Reactions             添加反应
Attach Files              附加文件
Embed Links               嵌入链接
Manage Messages           管理消息
```

等价权限位：`309237771328`

邀请链接（把 `APP_ID` 换成你的应用 ID）：

```text
https://discord.com/api/oauth2/authorize?client_id=APP_ID&permissions=309237771328&scope=bot%20applications.commands
```

> 注意：`create_public_threads` 缺了会导致「AI 答不上时开帖」静默失败。

---

## 命令

| 命令 | 权限 | 作用 |
|---|---|---|
| `/ask <问题>` | 所有人 | 知识库问答（斜杠命令仅自己可见） |
| `!status [小时]` | 所有人 | 当前态势：热点、待办、累计 |
| `!who <关键词>` | 所有人 | 谁在讨论这个话题、时间线、扩散范围 |
| `!reset` | 所有人 | 清空多轮上下文 |
| `!bot-stats` | Bot 所有者 | 采集与知识库统计 |
| `!ids` | Bot 所有者 | 打印当前频道/分类/服务器/用户 ID |
| `!digest [小时]` | Bot 所有者 | 立即生成简报 |
| `!export <频道> [小时] [md\|html]` | Bot 所有者 | 导出转录 |
| `!backfill <频道> [天]` | Bot 所有者 | 回填历史（含归档帖与频道历史） |
| `!reconcile` | Bot 所有者 | 立即对账（帖子 + 文字频道） |
| `!kb-reload` | Bot 所有者 | 重建知识库索引 |
| `!sync` | Bot 所有者 | 重新同步斜杠命令 |
| `!prune [天]` | Bot 所有者 | 清理早于 N 天的消息 |
| `!bot-perm` | Bot 所有者 | 自检：哪些频道读不到 |

「Bot 所有者」= `.env` 里的 `OWNER_ID`。没填时所有运维命令都不可用。

> 前缀命令（`!xxx`）的回执**无法**设为仅自己可见——`ephemeral` 只对斜杠命令生效。
> 频道内想保持干净只能靠 `AUTO_DELETE_SECONDS` 定时删除，或改用 `/ask`。

---

## 代理

Bot 需要访问 Discord，模型端点如果也在墙外同样需要代理。

自动探测顺序：`PROXY_URL` → `HTTPS_PROXY` → `HTTP_PROXY`，**含 `*` 的条目会被跳过**（`NO_PROXY` 里的 `127.0.0.1:*` 会让 httpx 解析崩溃）。

要指定就写：

```ini
PROXY_URL=http://127.0.0.1:7897
```

httpx 用 `trust_env=False` + 显式代理；discord.py 的 `Client(proxy=...)` 同步生效。

---

## 目录结构

```
dcbot/
├── main.py         入口，装配 7 个 cog
├── config.py       .env + scope.yaml（含配置校验）
├── scope.py        采集范围判定（分类/频道/帖子/标签）
├── db.py           唯一存储（SQLite + WAL + FTS5 bigram）
├── ai.py           模型客户端（OpenAI 兼容）
├── kb.py           知识库索引
├── classify.py     消息分类（规则，零 token）
├── relevance.py    查询词覆盖率判定（决定回答还是转人工）
├── acl.py          检索侧可见性过滤（谁能看哪个频道）
├── notify.py       通知所有者（私信 → 频道兜底）
├── timeutil.py     统一时区格式化
├── conversation.py ← 移植：多轮上下文
├── transcript.py   ← 移植：转录渲染
├── prompts.py      提示词
├── utils.py        切分、中文分词、代理探测
└── cogs/
    ├── collector.py  采集 + 对账（帖子/频道）+ 回填
    ├── assistant.py  答疑 + 兜底转人工
    ├── stats.py      态势 / 话题追踪 / 导出
    ├── alerts.py     推送（@我 / 冲突 / 关键词）
    ├── digest.py     日报
    ├── admin.py      运维命令（含 !sync / !prune）
    └── cleanup.py    答疑频道自动清理
```

---

## 七个关键设计

**中文检索用 bigram，不用 trigram。**
FTS5 的 `trigram` 只索引 3 字序列，「退款」「安装」这类两字词永远零结果。写入时把中文切成重叠 bigram，用 `unicode61` 索引，两字查询也能命中。

**兜底判据用「查询词覆盖率」，不用「命中条数」。**
OR 检索几乎总能命中一两条，按条数判断等于永不兜底；覆盖率低于 `MIN_ANSWER_COVERAGE`（默认 0.25）才转人工，实测能把该答与该兜底两组分开。

**采集三层保障，覆盖帖子与文字频道。**
Gateway 实时 → 每 10 分钟按游标对账（帖子 + 文字频道）→ 手动回填扫归档帖与频道历史。游标只跟随**真正写进库**的消息，触到单次上限时停在断点，下一轮续翻。

**论坛帖的正文是首楼。**
`thread.starter_message` 不在评论流里，必须单独取；判定「有没有首楼」只看 `starter_text`，不能拿 `last_msg_id` 代替。

**删除是软删。**
`deleted_ts` 打标记但保留正文，因为删掉的内容往往是重点情报。

**检索遵守频道可见性。**
提取内容前先算提问者能读哪些频道，私有帖不进公共检索，避免把别人看不到的频道内容引出来。

**发送时统一 `allowed_mentions=none()`。**
只有兜底帖显式 ping `HANDOFF_ROLE_ID`，其余一律不 ping，防止有人用工单正文触发角色/全体提及。

---

## 行为变更（v2，2026-12）

| 变更 | 说明 |
|---|---|
| `@bot` 默认只在答疑区响应 | 要恢复「任意频道 @bot 都答」设 `REPLY_ON_MENTION_ANYWHERE=true` |
| 兜底更频繁 | 判据从「命中 0 条」改为覆盖率不足；闲聊也会转人工（这是设计意图） |
| 兜底会通知所有者 | 开帖成功即私信问题 + 链接，同人同频道 30 分钟内只通知一次 |
| 提问有冷却 | `ASSIST_COOLDOWN_SECONDS=8`，`/ask` 与频道提问共用 |
| 时间显示统一 +8 | 以前 `!status`/`!who`/导出是 UTC |
| 超限取最新 | 日报/态势/导出在消息量超限时保留最近的数据，不再取最老一段 |
| 命令数 14 条 | 新增 `!sync`、`!prune`；`!mine`/`!review` 已删除 |
| 兜底帖改为**公开帖** | discord.py 的 `create_thread(type=None)` 默认建私密帖，提问者根本看不见（12-10 的三条兜底帖就是这样废的）。现在显式要求 `public_thread`；没有公开帖权限时退回私密帖并自动 `add_user(提问者)` |
| 模型故障提示可定位 | 旧的失败提示只有 `LLMError: `，现在带错误详情 + 模型 + 端点，本机可跑 `scripts/check_llm.py` |
| 兜底去重 | 同一个问题 30 分钟内只开一帖、只通知一次；已经在「待人工」帖里就不再重复兜底（实测会在帖内套娃）；系统消息（建帖/加人）不再入库 |

---

## 状态

| 阶段 | 状态 |
|---|---|
| Phase 1 · 采集 + 对账 + 回填 + 中文检索 | ✅ 已完成 |
| Phase 2 · 态势 / 日报 / 推送 | ✅ 代码完成 |
| Phase 3 · 答疑（多路召回 + 引用 + 兜底） | ✅ 已完成 |
| Phase 4 · 问答挖掘 + 审核入库 | ⛔ 已下线（commit `70b9d84`） |

### 已真机验证

- 登录、Gateway 连接、斜杠命令同步
- 频道快照落库、实时消息采集（正文非空）
- 论坛首楼抓取、知识库检索 + 模型生成 + 引用
- 兜底开帖、代理穿透
- 每日简报定时生成并落库

### 尚未验证

- 文字频道断连后的增量补齐（需要制造漏数据）
- 归档帖 `archived_threads()` 分页回填
- 日报私信精简版
- 推送触发（@owner / 冲突 / 关键词）
- `!prune` 与 `MESSAGE_RETENTION_DAYS` 的实际清理

---

## 已知限制

- **知识库为空时所有提问都会转人工**：`MIN_ANSWER_COVERAGE` 是硬门槛，没有依据就是没有依据。
- **中文检索只有字面匹配**：「装不上」搜不到「安装失败」。文档里同时写两种说法可以缓解，彻底解决要上向量检索。
- **单次回答约 6 秒**（当前用 `agnes-3.0-flash`），并发上限 `ASSIST_CONCURRENCY=2`，排队超过体验阈值就调。
- **只覆盖 Bot 能看到的范围**：没有 `View Channel` + `Read Message History` 的频道配了也采不到（`!bot-perm` 可查）；私密帖采不到。
- **自动删除只是表面功夫**：`AUTO_DELETE_SECONDS` 删的是 Discord 上的消息，本地库里仍留正文（按软删设计）。要真正清除用 `!prune`。
