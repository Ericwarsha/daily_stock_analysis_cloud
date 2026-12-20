#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 reports/*.md 渲染成静态报告站点（GitHub Pages 用）。

默认**只发布脱敏摘要**：报告标题 + 「分析结果摘要」里的评分/结论列表，
不含成本、仓位、加减仓档位、止损位等持仓敏感内容。
完整报告请走邮件或 Actions 运行产物。

设置仓库变量 PAGES_PUBLISH_FULL=true 时，改为发布完整报告（持仓信息会公开）。

用法：
    python scripts/build_report_site.py --reports reports --out _site
"""
from __future__ import annotations

import argparse
import html
import os
import re
from datetime import datetime

import markdown2

REPORT_RE = re.compile(r"^report_(\d{8})\.md$")

PAGE_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; padding: 0 16px 64px; font: 16px/1.7 -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
       max-width: 920px; margin-inline: auto; }
header { padding: 24px 0 8px; border-bottom: 1px solid rgba(128,128,128,.3); margin-bottom: 20px; }
header a { text-decoration: none; color: inherit; }
h1 { font-size: 24px; margin: 0 0 4px; }
.meta { opacity: .7; font-size: 13px; }
.notice { margin: 16px 0; padding: 10px 14px; border-left: 4px solid #d9a400;
          background: rgba(217,164,0,.12); border-radius: 4px; font-size: 14px; }
ul.reports { list-style: none; padding: 0; margin: 0; }
ul.reports li { padding: 14px 0; border-bottom: 1px solid rgba(128,128,128,.2); }
ul.reports .date { font-weight: 600; font-size: 17px; }
ul.reports .sum { opacity: .75; font-size: 14px; margin-top: 2px; }
table { border-collapse: collapse; width: 100%; margin: 12px 0; font-size: 14px; }
th, td { border: 1px solid rgba(128,128,128,.35); padding: 6px 8px; text-align: left; }
code { background: rgba(128,128,128,.15); padding: 1px 4px; border-radius: 3px; }
footer { margin-top: 40px; font-size: 12px; opacity: .6; }
"""


def read_report(path: str, full: bool) -> str:
    """返回用于渲染的 markdown 文本。"""
    text = open(path, encoding="utf-8").read()
    if full:
        return text
    out = []
    for line in text.splitlines():
        # 第一个三级标题（我的加减仓方案 / 档位触发判定）之后即为持仓敏感内容
        if line.startswith("### "):
            break
        out.append(line)
    return "\n".join(out).strip() + "\n"


def extract_summary(md: str) -> str:
    for line in md.splitlines():
        if line.startswith(">"):
            return re.sub(r"[*`]", "", line.lstrip("> ").strip())
    return ""


def render_page(title: str, body_html: str, notice: str) -> str:
    notice_html = f'<div class="notice">{html.escape(notice)}</div>' if notice else ""
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>{PAGE_CSS}</style>
</head>
<body>
<header>
  <a href="index.html"><h1>📈 每日股票分析报告</h1></a>
  <div class="meta">由 GitHub Actions 自动生成 · 内容为 AI 分析参考，不构成投资建议</div>
</header>
{notice_html}
{body_html}
<footer>生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}</footer>
</body>
</html>
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", default="reports")
    ap.add_argument("--out", default="_site")
    args = ap.parse_args()

    full = os.environ.get("PAGES_PUBLISH_FULL", "").lower() in ("1", "true", "yes")
    os.makedirs(args.out, exist_ok=True)

    entries = []
    for name in sorted(os.listdir(args.reports), reverse=True):
        m = REPORT_RE.match(name)
        if not m:
            continue
        raw = os.path.join(args.reports, name)
        md = read_report(raw, full)
        date = m.group(1)
        pretty = f"{date[:4]}-{date[4:6]}-{date[6:]}"
        body = markdown2.markdown(md, extras=["tables", "fenced-code-blocks", "strike", "task_list"])
        notice = "" if full else "本页为脱敏摘要：只含评分与结论，不含成本、仓位与加减仓档位。完整报告见邮件。"
        page = render_page(f"{pretty} 决策仪表盘", body, notice)
        out_name = f"report_{date}.html"
        with open(os.path.join(args.out, out_name), "w", encoding="utf-8") as fh:
            fh.write(page)
        entries.append((pretty, out_name, extract_summary(md)))

    items = "\n".join(
        f'<li><a class="date" href="{html.escape(f)}">{html.escape(d)}</a>'
        f'<div class="sum">{html.escape(s)}</div></li>'
        for d, f, s in entries
    )
    notice = "" if full else '<div class="notice">本站只发布脱敏摘要（评分与结论）。成本、仓位、加减仓档位等持仓信息不公开，完整报告见邮件。</div>'
    index_body = f'<ul class="reports">\n{items}\n</ul>' if entries else "<p>暂无报告。</p>"
    with open(os.path.join(args.out, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(render_page("每日股票分析报告", notice + index_body, ""))

    print(f"reports: {len(entries)} | full={full} | out={args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
