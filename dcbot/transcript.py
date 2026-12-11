# ported from: modmail-dev/Modmail/core/utils.py（transcript 结构）
#             discord-tickets/bot（HTML 模板布局，仅参考）
# 改动：剥离 cog 与权限体系，改为纯函数；消息来自本地库而非实时拉取。

"""把采集到的消息渲染成 Markdown / HTML 转录。"""

from __future__ import annotations

import html

from .timeutil import fmt as _fmt


def render_markdown(
    title: str,
    messages: list[dict],
    meta: dict | None = None,
    tz_name: str = "Asia/Shanghai",
) -> str:
    def stamp(ts: float | None) -> str:
        return _fmt(ts, tz_name, "%Y-%m-%d %H:%M:%S") or "-"

    lines = [f"# {title}", ""]
    if meta:
        for k, v in meta.items():
            lines.append(f"- **{k}**：{v}")
        lines.append("")
    lines.append(f"共 {len(messages)} 条")
    lines.append("")
    lines.append("---")
    lines.append("")
    for m in messages:
        who = m.get("author_name") or m.get("author_id") or "?"
        deleted = " ~~[已删除]~~" if m.get("deleted_ts") else ""
        body = (m.get("content") or "").replace("\n", "  \n")
        lines.append(f"**{who}** · {stamp(m.get('created_ts'))}{deleted}")
        lines.append("")
        lines.append(body or "_（无文本内容）_")
        lines.append("")
    return "\n".join(lines)


def render_html(
    title: str,
    messages: list[dict],
    meta: dict | None = None,
    tz_name: str = "Asia/Shanghai",
) -> str:
    def stamp(ts: float | None) -> str:
        return _fmt(ts, tz_name, "%Y-%m-%d %H:%M:%S") or "-"

    rows = []
    for m in messages:
        who = html.escape(str(m.get("author_name") or m.get("author_id") or "?"))
        body = html.escape(str(m.get("content") or "")).replace("\n", "<br>")
        deleted = ' <span class="del">[已删除]</span>' if m.get("deleted_ts") else ""
        rows.append(
            f'<div class="msg"><div class="meta"><b>{who}</b>'
            f'<span>{stamp(m.get("created_ts"))}</span>{deleted}</div>'
            f'<div class="body">{body or "（无文本内容）"}</div></div>'
        )

    meta_html = ""
    if meta:
        meta_html = "<ul>" + "".join(
            f"<li><b>{html.escape(str(k))}</b>: {html.escape(str(v))}</li>"
            for k, v in meta.items()
        ) + "</ul>"

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#313338;color:#dbdee1;margin:0;padding:24px}}
h1{{font-size:20px;margin:0 0 12px}}
.msg{{border-left:3px solid #4e5058;padding:8px 12px;margin:0 0 10px;background:#2b2d31;border-radius:4px}}
.meta{{font-size:12px;color:#949ba4;margin-bottom:4px;display:flex;gap:10px;align-items:center}}
.body{{white-space:pre-wrap;line-height:1.5}}
.del{{color:#f23f43}}
ul{{color:#b5bac1;font-size:13px}}
</style></head><body>
<h1>{html.escape(title)}</h1>
{meta_html}
<p>共 {len(messages)} 条</p>
{"".join(rows)}
</body></html>"""
