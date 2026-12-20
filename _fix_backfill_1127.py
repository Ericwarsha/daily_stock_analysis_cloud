# -*- coding: utf-8 -*-
"""修正补跑产物：
1. market_review_20261127.md 正文里的日期标题被写成运行当天(2026-11-29) → 改成目标日 2026-11-27 并重发
2. 删掉 pipeline 内部按运行当天命名留下的 report_20261129.md（内容其实是 11-27 的数据，会误导）
"""
import os
import re
import sys

ROOT = r"C:\Users\Senkazw\.minimax\sessions\mvs_a97275c95a724b50ae7b4f924eb74dde\workspace\daily_stock_analysis"
os.chdir(ROOT)
sys.path.insert(0, ROOT)

TARGET = "2026-11-27"
RUN_DAY = "2026-11-29"
REPORTS = os.path.join(ROOT, "reports")
MR = os.path.join(REPORTS, "market_review_20261127.md")
STRAY = os.path.join(REPORTS, "report_20261129.md")

# --- 1. 大盘复盘日期修正 ---
text = open(MR, encoding="utf-8").read()
before = re.findall(r"20\d\d-\d\d-\d\d", text)
print("大盘复盘原文中出现的日期:", sorted(set(before)))
fixed = text.replace(RUN_DAY, TARGET)
after = re.findall(r"20\d\d-\d\d-\d\d", fixed)
print("修正后:", sorted(set(after)))
assert RUN_DAY not in fixed, "仍有 11-29 字样"

data = fixed.replace("\r\n", "\n").replace("\n", "\r\n")
with open(MR, "w", encoding="utf-8", newline="") as f:
    f.write(data)
print("已更新 %s (%d bytes)" % (MR, os.path.getsize(MR)))

# --- 2. 重发大盘复盘邮件 ---
from src.notification import NotificationService

notifier = NotificationService()
ok = notifier.send_to_email(
    fixed,
    subject="📈 股票智能分析报告 - %s（大盘复盘·补发）" % TARGET,
)
print("大盘复盘邮件(修正版): %s" % ("成功" if ok else "失败"))

# --- 3. 清理残留 ---
if os.path.exists(STRAY):
    print("删除残留: %s (%d bytes)" % (STRAY, os.path.getsize(STRAY)))
    os.remove(STRAY)
    print("  已删除:", not os.path.exists(STRAY))

# --- 4. 复核个股报告的分析日期 ---
rep = open(os.path.join(REPORTS, "report_20261127.md"), encoding="utf-8").read()
labels = re.findall(r"\| 分析日期 \| ([^|]+) \|", rep)
print("\n个股报告内「分析日期」取值分布:", {x: labels.count(x) for x in set(labels)})
print("头部:", rep.split("\n")[0])
