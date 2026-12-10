# Discord 社区助理

盯频道、答问题、出简报。个人自用、单进程、SQLite。

- 功能逐项说明（能做什么 / 怎么实现）→ [功能说明.md](功能说明.md)
- 完整设计（架构 / 分期 / 取舍）→ [完整方案.md](完整方案.md)
- 代码来源与移植记录 → [PROVENANCE.md](PROVENANCE.md)

---

## 快速开始（Windows）

```powershell
cd "D:\Codex app\000\003\Discord-Bot"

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

## 脚本一览

| 脚本 | 什么时候用 |
|---|---|
| `scripts/setup_ids.py` | 第一次建 `.env`：列出所有频道并生成配置片段 |
| `scripts/check_llm.py` | 换模型端点后：按 DNS→TCP→TLS→鉴权→对话 五层定位问题 |
| `scripts/ask.py "<问题>"` | 不进 Discord 直接测知识库检索与回答 |
| `scripts/audit_scope.py` | 审计采集范围：逐频道判定采/不采 + 已落库数据量 |
| `scripts/selftest.py` | 离线自检（53 项，不连网不调模型） |
| `scripts/loadtest.py` | cog 装载与命令注册自检（23 项） |

改了代码先跑后两个，改配置先跑前四个中的对应项。

---

## 知识库

`knowledge/` 放 `.md` / `.txt`，支持多层子目录。

- **路径中任意一段以 `_` 或 `.` 开头的都不参与索引**，用来放素材、原始导出、草稿
- `_assets/` 放流程截图，`_raw/` 放原始导出归档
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
View Channels          查看频道
Send Messages          发送消息
Send Messages in Threads  在子区中发送消息
Create Public Threads  创建公共子区
Read Message History   阅读消息历史记录
Add Reactions          添加反应
Attach Files           附加文件
Embed Links            嵌入链接
Manage Messages        管理消息
```

等价权限位：`292057902144`

---

## 命令

| 命令 | 权限 | 作用 |
|---|---|---|
| `/ask <问题>` | 所有人 | 知识库问答（仅自己可见） |
| `!status [小时]` | 所有人 | 当前态势：热点、待办、累计 |
| `!who <关键词>` | 所有人 | 谁在讨论这个话题、时间线、扩散范围 |
| `!reset` | 所有人 | 清空多轮上下文 |
| `!bot-stats` | 所有人 | 采集与知识库统计 |
| `!ids` | 所有人 | 打印当前频道/分类/服务器/用户 ID |
| `!digest [小时]` | 管理服务器 | 立即生成简报 |
| `!export <频道> [小时] [md\|html]` | 管理服务器 | 导出转录 |
| `!backfill <频道> [天]` | 管理服务器 | 回填历史（含归档帖） |
| `!reconcile` | 管理服务器 | 立即对账 |
| `!kb-reload` | 管理服务器 | 重建知识库索引 |
| `!mine [天] [条数]` | 管理服务器 | 从历史帖子抽取问答进待审队列 |
| `!review` | 管理服务器 | 逐条审核待入库问答 |
| `!bot-perm` | 管理服务器 | 自检：哪些频道读不到 |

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
├── config.py       .env + scope.yaml
├── scope.py        采集范围判定（分类/频道/帖子/标签）
├── db.py           唯一存储（SQLite + FTS5 bigram）
├── ai.py           模型客户端（OpenAI 兼容）
├── kb.py           知识库索引
├── classify.py     消息分类（规则，零 token）
├── conversation.py ← 移植：多轮上下文
├── transcript.py   ← 移植：转录渲染
├── prompts.py      提示词
├── utils.py        切分、中文分词、代理探测
└── cogs/
    ├── collector.py  采集 + 对账 + 回填
    ├── assistant.py  答疑 + 兜底转人工
    ├── stats.py      态势 / 话题追踪 / 导出
    ├── alerts.py     推送（@我 / 冲突 / 关键词）
    ├── digest.py     日报
    ├── mining.py     问答挖掘 + 审核
    └── admin.py      运维命令
```

---

## 五个关键设计

**中文检索用 bigram，不用 trigram。**
FTS5 的 `trigram` 只索引 3 字序列，「退款」「安装」这类两字词永远零结果。写入时把中文切成重叠 bigram，用 `unicode61` 索引，两字查询也能命中。

**采集三层保障。**
Gateway 实时 → 每 10 分钟按 `last_message_id` 对账 → 手动回填扫归档帖。只靠事件流一定漏数据，而且你不会知道漏了。

**论坛帖的正文是首楼。**
`thread.starter_message` 不在评论流里，必须单独取。漏了它，采到的帖子只有评论没有正文。

**删除是软删。**
`deleted_ts` 打标记但保留正文，因为删掉的内容往往是重点情报。

**ephemeral 的限制。**
`ephemeral` 只对交互（斜杠命令）有效，`message.reply()` 发出去的消息无法设为仅自己可见。频道内想保持干净只能靠 `AUTO_DELETE_SECONDS` 定时删除。

---

## 状态

| 阶段 | 状态 |
|---|---|
| Phase 1 · 采集 + 对账 + 回填 + 中文检索 | ✅ 已完成 |
| Phase 2 · 态势 / 日报 / 推送 | ✅ 代码完成 |
| Phase 3 · 答疑（多路召回 + 引用 + 兜底） | ✅ 已完成 |
| Phase 4 · 问答挖掘 + 审核入库 | ✅ 代码完成 |

### 已真机验证

- 登录、Gateway 连接、14 条斜杠命令同步
- 频道快照（12 个频道落库）
- 实时消息采集（正文非空）
- 论坛首楼抓取（帖子 `starter_text` 已写入）
- 知识库检索 + 模型生成 + 引用（`#题外-话` 里回答正确）
- 兜底开帖（`Create Public Threads` 权限生效）
- 代理穿透（`127.0.0.1:7897`）

### 尚未验证

- 增量对账的实际补齐（需要制造漏数据）
- 归档帖 `archived_threads()` 分页回填
- 日报完整生成与私信推送
- 推送触发（@你 / 冲突 / 关键词）
- `!mine` 挖掘与 `!review` 审核
- `!export` 转录导出

---

## 已知限制

- **知识库为空或召回 0 条时会走兜底**（开「待人工」帖）。知识库有内容时正常；临时清空知识库的话，把 `ASSIST_CHANNEL_IDS` 清空可只保留 `@bot` 与 `/ask` 触发。
- **中文检索只有字面匹配**：「装不上」搜不到「安装失败」。文档里同时写两种说法可以缓解，彻底解决要上向量检索。
- **单次回答约 6 秒**（当前用 `agnes-3.0-flash`）。日报要对每个频道跑一次分组摘要，频道多了会慢，可给 `LLM_SMALL_MODEL` 配更快的模型。
- **只覆盖 Bot 能看到的范围**：没有 `View Channel` + `Read Message History` 的频道配了也采不到（`!bot-perm` 可查）；私密帖采不到。
