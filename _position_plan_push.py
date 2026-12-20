# -*- coding: utf-8 -*-
"""持仓方案与档位触发推送（本地，每个交易日收盘后运行）。

与云端 18:00 的《股票智能分析报告》分工：
  * 云端：公开信息层面的完整复盘（行情 / 新闻 / AI 分析 / 大盘复盘），不含个人持仓
  * 本地（本脚本）：只做确定性渲染 —— 「我的加减仓方案」+「档位触发判定」
    **不调用 LLM**，因此不消耗任何模型额度

价格口径：腾讯实时行情接口，15:00 收盘后取到的即为当日收盘价；
止损按收盘价判定（与复盘纪律一致）。

用法：
    python _position_plan_push.py              # 正常推送（非交易日/非窗口自动跳过）
    python _position_plan_push.py --force      # 跳过交易日与时间窗检查（自测用）
    python _position_plan_push.py --dry-run    # 只打印不发送
"""
import argparse
import logging
import os
import sys
import urllib.request
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from src.config import setup_env, get_config  # noqa: E402

setup_env()
config = get_config()

from src.logging_config import setup_logging  # noqa: E402

setup_logging(log_prefix="position_plan_push", log_dir=config.log_dir)
logger = logging.getLogger("position_plan_push")  # noqa: E405

from src.core.trading_calendar import is_market_open  # noqa: E402
from src.notification import NotificationService  # noqa: E402

import position_plan  # noqa: E402

SUBJECT_PREFIX = "📐 持仓方案与档位触发"


# --------------------------------------------------------------------------- 行情
def tx_code(code: str) -> str:
    """A 股代码 -> 腾讯行情代码（沪/深/北）。"""
    if code.startswith(("5", "6", "9")):
        return "sh" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sz" + code


def fetch_quotes(codes):
    """批量拉腾讯实时行情。返回 {腾讯代码: {字段}}。"""
    url = "https://qt.gtimg.cn/q=" + ",".join(codes)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://gu.qq.com/",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read().decode("gbk", errors="ignore")

    out = {}
    for line in raw.strip().split("\n"):
        if "=" not in line:
            continue
        head, body = line.split("=", 1)
        body = body.strip().strip('";')
        f = body.split("~")
        if len(f) < 33:
            continue
        key = head.strip().split("_")[-1]

        def num(idx, default=0.0):
            try:
                return float(f[idx])
            except (IndexError, ValueError):
                return default

        out[key] = {
            "name": f[1],
            "code": f[2],
            "price": num(3),
            "prev_close": num(4),
            "time": f[30] if len(f) > 30 else "",
            "pct": num(32),
        }
    return out


# --------------------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(description="持仓方案与档位触发推送")
    ap.add_argument("--force", action="store_true", help="跳过交易日与时间窗检查")
    ap.add_argument("--dry-run", action="store_true", help="只打印不发送")
    ap.add_argument("--window", default="15:05-16:30", help="推送时间窗，默认 15:05-16:30")
    args = ap.parse_args()

    now = datetime.now()
    logger.info("=" * 60)
    logger.info("持仓方案推送启动: %s", now.strftime("%Y-%m-%d %H:%M:%S"))
    logger.info("=" * 60)

    # ---- 1) 守卫：交易日 + 时间窗 ----
    if now.weekday() >= 5 and not args.force:
        logger.info("周末，跳过。")
        return 2
    if not args.force:
        try:
            if not is_market_open("cn", now.date()):
                logger.info("今日 A 股非交易日，跳过。")
                return 2
        except Exception as e:
            logger.warning("交易日判定异常，按交易日继续: %r", e)
        try:
            hh, mm = args.window.split("-")
            w_start = datetime.strptime(hh, "%H:%M").time()
            w_end = datetime.strptime(mm, "%H:%M").time()
            if not (w_start <= now.time() <= w_end):
                logger.info("当前 %s 不在推送窗口 %s 内，跳过。", now.strftime("%H:%M"), args.window)
                return 2
        except Exception as e:
            logger.warning("时间窗解析异常，按继续处理: %r", e)

    # ---- 2) 规则与持仓 ----
    positions = position_plan._positions()
    if not positions:
        logger.error("未读到持仓规则（rules/review_config.py 缺失或 PORTFOLIO 为空），放弃推送。")
        return 1
    codes = sorted(positions)

    # ---- 3) 行情 ----
    quotes = fetch_quotes([tx_code(c) for c in codes])
    if not quotes:
        logger.error("腾讯行情接口无返回，放弃推送。")
        return 1

    prices, missing, stamps = {}, [], []
    for c in codes:
        q = quotes.get(tx_code(c))
        if not q or not q["price"]:
            missing.append(c)
            continue
        prices[c] = q["price"]
        if q.get("time"):
            stamps.append(q["time"])
    if not prices:
        logger.error("持仓标的行情全部缺失，放弃推送。")
        return 1
    if missing:
        logger.warning("行情缺失 %d 只：%s", len(missing), ",".join(missing))

    quote_ts = now.strftime("%Y-%m-%d %H:%M")
    if stamps:
        stamps.sort()
        quote_ts = "%s ~ %s" % (stamps[0][:4] + "-" + stamps[0][4:6] + "-" + stamps[0][6:8] + " " + stamps[0][8:10] + ":" + stamps[0][10:12],
                                stamps[-1][8:10] + ":" + stamps[-1][10:12])

    # ---- 4) 渲染（确定性，不调用 LLM）----
    plan_md = position_plan.build_plan_section(prices, language="zh")
    trigger_md = position_plan.build_trigger_section(prices, language="zh")
    if not plan_md and not trigger_md:
        logger.error("方案表与档位判定均为空，放弃推送。")
        return 1

    lines = [
        "# 📐 %s 持仓方案与档位触发" % now.strftime("%Y-%m-%d"),
        "",
        "> 价格口径：收盘价（腾讯行情快照 %s）。止损按收盘价判定。" % quote_ts,
        "> 本邮件只做确定性渲染，**不含 AI 分析**；完整复盘见当日 18:00 的《股票智能分析报告》。",
        "",
    ]
    if missing:
        lines += ["> ⚠️ 行情缺失：%s（未参与下方判定）" % "、".join(missing), ""]
    if plan_md:
        lines += [plan_md, ""]
    if trigger_md:
        lines += [trigger_md, ""]
    lines += [
        "---",
        "",
        "*档位与比例来自 rules/review_config.py（人工定立，脚本不改写价位）。本邮件为持仓纪律对照，不构成投资建议。*",
        "*生成时间：%s*" % now.strftime("%Y-%m-%d %H:%M:%S"),
    ]
    content = "\n".join(lines)

    # ---- 5) 落盘 + 发送 ----
    notifier = NotificationService()
    fname = "position_plan_%s.md" % now.strftime("%Y%m%d")
    try:
        path = notifier.save_report_to_file(content, filename=fname)
        logger.info("已保存: %s", path)
    except Exception as e:
        logger.warning("落盘失败（不影响发送）: %r", e)

    if args.dry_run:
        print(content)
        logger.info("--dry-run，跳过发送。")
        return 0

    ok = notifier.send_to_email(
        content,
        subject="%s - %s%s" % (SUBJECT_PREFIX, now.strftime("%Y-%m-%d"),
                               "（测试）" if args.force else ""),
    )
    logger.info("邮件发送: %s", "成功" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
