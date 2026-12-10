# Discord 社区助理

盯频道、答问题、出简报。个人自用、单进程、SQLite。

完整设计见 [完整方案.md](完整方案.md)，代码来源见 [PROVENANCE.md](PROVENANCE.md)。

---

## 快速开始

```bash
# 1. 配置
cp .env.example .env
#   填 DISCORD_TOKEN / LLM_API_KEY / 频道 ID

# 2. 范围
vim config/scope.yaml        # 用 exclude 排掉闲聊和 bot 频道

# 3. 知识库
#   把 md/txt 丢进 knowledge/

# 4. 本地跑
python -m venv .venv
.venv\Scripts\pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
.venv\Scripts\python -m dcbot.main

# 5. 或用 Docker
docker compose up -d --build
docker compose logs -f
```

启动前先自检（不连 Discord、不调模型）：

```bash
.venv\Scripts\python scripts\selftest.py    # 存储 / 范围 / 检索
.venv\Scripts\python scripts\loadtest.py    # cog 装载与命令注册
```

---

## Bot 需要开的权限

Developer Portal → Bot → 打开：

- **Message Content Intent**（必须，否则采到的都是空字符串）
- **Server Members Intent**（成员相关功能）
- **Presence Intent**（可选）

邀请链接权限位建议只给：

```
View Channels, Read Message History, Send Messages, Add Reactions,
Create Public Threads, Send Messages in Threads, Manage Messages
```

**不要给 Administrator。**

---

## 命令

| 命令 | 权限 | 作用 |
|---|---|---|
| `/ask <问题>` | 所有人 | 知识库问答（仅自己可见） |
| `!status [小时]` | 所有人 | 当前态势：热点、待办、累计 |
| `!who <关键词>` | 所有人 | 谁在讨论这个话题、时间线、扩散范围 |
| `!reset` | 所有人 | 清空多轮上下文 |
| `!digest [小时]` | 管理服务器 | 立即生成简报 |
| `!export <频道> [小时] [md\|html]` | 管理服务器 | 导出转录 |
| `!backfill <频道> [天]` | 管理服务器 | 回填历史（含归档帖） |
| `!reconcile` | 管理服务器 | 立即对账 |
| `!kb-reload` | 管理服务器 | 重建知识库索引 |
| `!mine [天] [条数]` | 管理服务器 | 从历史帖子抽取问答进待审队列 |
| `!review` | 管理服务器 | 逐条审核待入库问答 |
| `!bot-stats` | 所有人 | 采集与知识库统计 |
| `!ids` | 所有人 | 打印当前频道/分类/服务器的 ID，填配置用 |
| `!bot-perm` | 管理服务器 | 自检：哪些频道读不到 |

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
├── utils.py        切分与中文分词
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

## 几个关键设计

**中文检索用 bigram，不用 trigram。**
FTS5 的 `trigram` 只索引 3 字序列，「退款」这种两字词永远搜不到。
这里在写入时把中文切成重叠 bigram，用 `unicode61` 索引，两字查询也能命中。

**采集三层保障。**
Gateway 实时 → 每 10 分钟按 `last_message_id` 对账 → 手动回填扫归档帖。
只靠事件流一定漏数据，而且你不会知道漏了。

**论坛帖的正文是首楼。**
`thread.starter_message` 不在评论流里，必须单独取。漏了它，采到的帖子只有评论没有正文。

**删除是软删。**
`deleted_ts` 打标记但保留正文，因为删掉的内容往往是重点。

**eternal 限制。**
`ephemeral` 只对交互（斜杠命令）有效，`message.reply()` 发出去的消息无法设为仅自己可见。
频道内想保持干净只能靠 `AUTO_DELETE_SECONDS` 定时删除。

---

## 进度

| 阶段 | 状态 |
|---|---|
| Phase 1 · 采集 + 对账 + 回填 + 中文检索 | ✅ 代码完成 |
| Phase 2 · 态势 / 日报 / 推送 | ✅ 代码完成 |
| Phase 3 · 答疑（多路召回 + 引用 + 兜底） | ✅ 代码完成 |
| Phase 4 · 问答挖掘 + 审核入库 | ✅ 代码完成 |

离线自检覆盖存储、范围、检索、分类、上下文、转录、问答流水线、聚合统计；
**涉及 Discord 网络与模型调用的部分需要填好 `.env` 后真机验证**。

### 待真机验证的项

- Gateway 事件采集与增量对账（需 Bot 在线）
- 论坛首楼的 `starter_message` 抓取
- 归档帖 `archived_threads()` 分页
- 斜杠命令同步与 ephemeral 行为
- 模型调用、日报生成、私信推送
- 兜底开帖（需要 `Create Public Threads` 权限）
