#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从 analysis_history 离线重渲染指定交易日的个股复盘报告（不重跑 LLM）。

用途：
  raw_result 里存着完整的 LLM JSON，所以报告可以完全离线重建。
  典型场景：补跑某天之后想修正报告里的某个字段（例如「行情来源」标签），
  不必再烧一遍额度重跑 13 只股票的 AI 分析。

目标日期的识别：读 context_snapshot.enhanced_context.today.date ——
那是该次分析真正使用的交易日（补跑历史日期时与运行日不同）。

用法:
  python _rerender_report.py 2026-12-16              # 重渲染 + 发邮件
  python _rerender_report.py 2026-12-16 --no-send    # 只重渲染到本地文件
"""
import argparse
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from src.config import get_config  # noqa: E402
from src.enums import ReportType  # noqa: E402
from src.notification import NotificationService  # noqa: E402
from src.analyzer import AnalysisResult  # noqa: E402

DB = os.path.join(ROOT, "data", "stock_analysis.db")


def _row_target_date(raw_row):
    """从 context_snapshot 里取该次分析实际使用的交易日。"""
    try:
        cs = json.loads(raw_row or "{}")
    except (TypeError, ValueError):
        return None
    ec = cs.get("enhanced_context") or {}
    today = ec.get("today") or {}
    return today.get("date") or ec.get("date")


def build(raw_result, rec):
    """从 raw_result JSON 还原 AnalysisResult。"""
    return AnalysisResult(
        code=raw_result.get("code", rec["code"]),
        name=raw_result.get("name", rec["name"]),
        sentiment_score=raw_result.get("sentiment_score", rec["sentiment_score"] or 50),
        trend_prediction=raw_result.get("trend_prediction", rec["trend_prediction"] or ""),
        operation_advice=raw_result.get("operation_advice", rec["operation_advice"] or ""),
        decision_type=raw_result.get("decision_type", "hold"),
        confidence_level=raw_result.get("confidence_level", "中"),
        report_language=raw_result.get("report_language", "zh"),
        dashboard=raw_result.get("dashboard", {}),
        trend_analysis=raw_result.get("trend_analysis", ""),
        short_term_outlook=raw_result.get("short_term_outlook", ""),
        medium_term_outlook=raw_result.get("medium_term_outlook", ""),
        technical_analysis=raw_result.get("technical_analysis", ""),
        ma_analysis=raw_result.get("ma_analysis", ""),
        volume_analysis=raw_result.get("volume_analysis", ""),
        pattern_analysis=raw_result.get("pattern_analysis", ""),
        fundamental_analysis=raw_result.get("fundamental_analysis", ""),
        sector_position=raw_result.get("sector_position", ""),
        company_highlights=raw_result.get("company_highlights", ""),
        news_summary=raw_result.get("news_summary", rec["news_content"] or ""),
        market_sentiment=raw_result.get("market_sentiment", ""),
        hot_topics=raw_result.get("hot_topics", ""),
        analysis_summary=raw_result.get("analysis_summary", rec["analysis_summary"] or ""),
        key_points=raw_result.get("key_points", ""),
        risk_warning=raw_result.get("risk_warning", ""),
        buy_reason=raw_result.get("buy_reason", ""),
        market_snapshot=raw_result.get("market_snapshot"),
        search_performed=raw_result.get("search_performed", False),
        data_sources=raw_result.get("data_sources", ""),
        success=raw_result.get("success", True),
        error_message=raw_result.get("error_message"),
        current_price=raw_result.get("current_price"),
        change_pct=raw_result.get("change_pct"),
        model_used=raw_result.get("model_used"),
    )


def main():
    ap = argparse.ArgumentParser(description="离线重渲染指定交易日的个股复盘报告")
    ap.add_argument("date", help="目标交易日 YYYY-MM-DD")
    ap.add_argument("--no-send", action="store_true", help="只重渲染到本地文件，不发邮件")
    args = ap.parse_args()
    from datetime import datetime as _dt
    today_str = _dt.now().strftime("%Y-%m-%d")

    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.execute("""select id, code, name, sentiment_score, operation_advice,
                           trend_prediction, analysis_summary, news_content,
                           raw_result, context_snapshot
                    from analysis_history
                    where report_type='full'
                    order by id""")
    all_rows = cur.fetchall()
    con.close()

    picked = []
    for row in all_rows:
        rid, code, name, score, advice, trend, summary, news, raw, ctx = row
        if _row_target_date(ctx) != args.date:
            continue
        picked.append((rid, code, name, score, advice, trend, summary, news, raw))

    print("%s 的分析记录: %d 条" % (args.date, len(picked)))
    if not picked:
        print("!! 没有找到目标日为 %s 的记录" % args.date)
        return 2

    results = []
    for (rid, code, name, score, advice, trend, summary, news, raw) in picked:
        r = build(json.loads(raw) if raw else {}, {
            "code": code, "name": name, "sentiment_score": score,
            "operation_advice": advice, "trend_prediction": trend,
            "analysis_summary": summary, "news_content": news,
        })
        # 历史补跑（目标日早于本机当前日期）时，行情来自本地日线库而非实时接口，
        # 来源标签要改准确；当天跑的报告保持真实来源不动。
        if isinstance(r.market_snapshot, dict) and args.date != today_str:
            if r.market_snapshot.get("source") == "fallback":
                r.market_snapshot["source"] = "db_history"
        results.append(r)
        print("  id=%-4s %-8s %-16s 评分=%-4s %-8s %s" % (
            rid, code, name, score, advice, trend))

    notifier = NotificationService()
    report = notifier.generate_aggregate_report(
        results, ReportType.FULL, report_date=args.date
    )
    print("\n报告统计行: %s" % report.split("\n")[2].strip())

    path = os.path.join(ROOT, "reports", "report_%s.md" % args.date.replace("-", ""))
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(report)
    print("本地报告已更新 -> %s (%d bytes)" % (path, os.path.getsize(path)))

    if args.no_send:
        print("--no-send，跳过发送。")
        return 0

    subject = "📈 股票智能分析报告 - %s（补跑·重渲染）" % args.date
    ok = notifier.send_to_email(report, subject=subject)
    print("邮件发送: %s（主题: %s）" % ("成功" if ok else "失败", subject))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
