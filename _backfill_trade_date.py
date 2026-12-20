#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""补跑某个错过的交易日的完整「个股持仓复盘」并发出邮件。

背景：
  · 2026-11-27：PC 当天关机，18:00 定时任务没跑；补跑时被交易日检查拦下
  · 2026-12-15：MiniMax Token Plan 额度耗尽，13 只个股 AI 分析全失败，
    报告未能生成、邮件未能推送（静默失败）→ 需要补跑完整 AI 版

与普通定时任务的区别：
  1. 目标交易日被**钉死**：把 current_time 设成目标日收盘后，
     pipeline 的「断点续传」判断、上下文日期、日线区间全部以目标日为准。
  2. 行情口径一致：实时接口只会返回「现在」的价格，历史复跑时
     pipeline 会改用 stock_daily 里目标日的收盘价当行情快照，
     避免出现「报告头写 12-15、内容却是 12-16 价格」的错位。
  3. 报告头/文件名/邮件主题由目标日显式指定，不受运行时刻影响。

已知限制：
  · 舆情搜索是「运行当天」的新闻窗口，不是目标日之前的历史新闻，
    所以 AI 的舆情部分对历史日期只能当作参考。
  · 大盘复盘不在本脚本范围内（大盘复盘按运行当天生成，历史日期的
    大盘复盘需要另行处理）。12-15 的大盘复盘当时已经发出，无需补。

用法:
  python _backfill_trade_date.py 2026-12-15
  python _backfill_trade_date.py 2026-12-15 --dry-run
"""
import argparse
import os
import sys
import uuid
from datetime import datetime, time, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from src.config import get_config  # noqa: E402
from src.core.pipeline import StockAnalysisPipeline  # noqa: E402
from src.enums import ReportType  # noqa: E402

CN_TZ = timezone(timedelta(hours=8))


def main():
    ap = argparse.ArgumentParser(description="补跑某个交易日的完整个股复盘并发送")
    ap.add_argument("date", help="目标交易日 YYYY-MM-DD")
    ap.add_argument("--dry-run", action="store_true", help="只渲染，不保存不发送")
    ap.add_argument("--no-send", action="store_true", help="只跑分析，不渲染不发送（结果会写入 analysis_history）")
    ap.add_argument("--stocks", type=str, help="只补跑指定股票代码（逗号分隔），默认全量")
    args = ap.parse_args()

    target = datetime.strptime(args.date, "%Y-%m-%d").date()
    compact = target.strftime("%Y%m%d")

    # 把「当前时刻」钉在目标日收盘后一刻 → 目标交易日被钉死为目标日
    frozen_now = datetime.combine(target, time(15, 30), tzinfo=CN_TZ)

    config = get_config()
    config.refresh_stock_list()
    codes = list(config.stock_list)
    if args.stocks:
        wanted = [c.strip() for c in args.stocks.split(",") if c.strip()]
        unknown = [c for c in wanted if c not in codes]
        if unknown:
            print("!! 不在自选股里的代码: %s" % ",".join(unknown))
            return 2
        codes = wanted
    print("目标交易日: %s ｜ 冻结时刻: %s ｜ 本次 %d 只: %s"
          % (target, frozen_now, len(codes), ",".join(codes)))

    query_id = uuid.uuid4().hex
    pipeline = StockAnalysisPipeline(
        config=config,
        max_workers=None,
        query_id=query_id,
        query_source="cli",
    )

    results = pipeline.run(
        stock_codes=codes,
        dry_run=False,
        send_notification=False,
        merge_notification=False,
        current_time=frozen_now,
    )
    print("\n个股分析完成: %d / %d" % (len(results or []), len(codes)))
    for r in sorted(results or [], key=lambda x: x.sentiment_score, reverse=True):
        print("  %-8s %-16s 评分=%-4s %-8s %s" % (
            r.code, r.name, r.sentiment_score, r.operation_advice, r.trend_prediction))

    if not results:
        print("!! 无分析结果（LLM 额度可能仍未恢复），终止")
        return 2

    if args.no_send:
        print("\n--no-send：分析结果已写入 analysis_history，跳过渲染与发送。")
        return 0

    report = pipeline.notifier.generate_aggregate_report(
        results, ReportType.FULL, report_date=target.isoformat()
    )
    head = report.split("\n")[0]
    print("\n报告头: %s" % head)
    print("统计行: %s" % report.split("\n")[2].strip())

    if args.dry_run:
        print(report)
        return 0

    path = os.path.join(ROOT, "reports", "report_%s.md" % compact)
    with open(path, "w", encoding="utf-8") as f:
        f.write(report)
    print("\n已保存 -> %s (%d bytes)" % (path, len(report.encode("utf-8"))))

    subject = "📈 股票智能分析报告 - %s（补跑）" % target.isoformat()
    ok = pipeline.notifier.send_to_email(report, subject=subject)
    print("邮件发送: %s（主题: %s）" % ("成功" if ok else "失败", subject))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
