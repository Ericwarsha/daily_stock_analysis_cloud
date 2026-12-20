# -*- coding: utf-8 -*-
"""午盘速览推送（DSA-MiddayPush，每个工作日 12:00）。

与 18:00 的《股票智能分析报告》完全隔离，互不干扰：
  * 只读行情（腾讯实时接口），**不写 stock_daily**，不触发 14 只全量 LLM 分析
    —— 因此不会污染 18:00 那轮的「断点续传」判断（该判断只看当日 bar 是否已入库）
  * 唯一一次 LLM 调用是**批量**生成 13 只各一句话点评（约 1.5K token）

内容结构：
  ① 指数概览      ② 阶梯/预警触发判定  ③ 持仓实时快照  ④ 每只一句 LLM 点评

阶梯与预警规则不在本文件硬编码，统一从复盘工程
  C:\\Users\\Senkazw\\Documents\\a-stock-review-actions\\scripts\\config.py
导入（单一真相源），该文件可独立 import，无外部依赖。

用法：
    python _midday_push.py                 # 正常推送（非交易日/非窗口自动跳过）
    python _midday_push.py --force         # 跳过交易日与时间窗检查（自测用）
    python _midday_push.py --dry-run       # 只打印不发送
"""
import argparse
import importlib.util
import logging
import os
import re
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

setup_logging(log_prefix="midday_push", log_dir=config.log_dir)
logger = logging.getLogger("midday_push")  # noqa: E405

from src.core.trading_calendar import is_market_open  # noqa: E402
from src.notification import NotificationService  # noqa: E402

REVIEW_CONFIG_WINDOWS = r"C:\Users\Senkazw\Documents\a-stock-review-actions\scripts\config.py"
# 阶梯/预警规则文件（复盘工程 config.py）的候选位置，按优先级取第一个存在的：
#   1) 环境变量 MIDDAY_RULES_PATH —— 迁移到其它机器时用这个指向规则副本
#   2) 项目内 rules/review_config.py —— 随项目携带的规则副本（跨机部署用）
#   3) 原 Windows 路径 —— 本机开发时的原始位置
RULES_CANDIDATES = [
    os.environ.get("MIDDAY_RULES_PATH"),
    os.path.join(ROOT, "rules", "review_config.py"),
    REVIEW_CONFIG_WINDOWS,
]
SUBJECT_PREFIX = "📉 午盘速览"


# --------------------------------------------------------------------------- 配置
def load_review_config():
    """导入阶梯/预警规则文件（复盘工程 config.py 的跨机副本）。"""
    for cand in RULES_CANDIDATES:
        if cand and os.path.isfile(cand):
            logger.info("使用规则文件: %s", cand)
            spec = importlib.util.spec_from_file_location("review_config", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise FileNotFoundError(
        "找不到阶梯规则文件，已尝试: %s。请设置环境变量 MIDDAY_RULES_PATH 指向规则副本。"
        % ", ".join(str(c) for c in RULES_CANDIDATES if c)
    )


# --------------------------------------------------------------------------- 行情
def tx_code(code: str) -> str:
    """A 股代码 -> 腾讯行情代码（沪/深/北）。"""
    if code.startswith(("5", "6", "9")):
        return "sh" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sz" + code


def tx_index(secid: str) -> str:
    """复盘配置的 secid（1.xxxxx=沪 / 0.xxxxx=深）-> 腾讯行情代码。"""
    mkt, num = secid.split(".")
    if num.startswith(("4", "8")):
        return "bj" + num
    return ("sh" if mkt == "1" else "sz") + num


def fetch_quotes(codes):
    """批量拉腾讯实时行情。返回 {腾讯代码: {字段}}。

    字段序号（实测 2026-12-02）：
      1=名称 3=现价 4=昨收 5=开盘 6=成交量(手) 30=时间 31=涨跌额 32=涨跌幅%
      33=最高 34=最低 37=成交额(万元) 38=换手率% 43=振幅%
    """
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

        # 腾讯返回的 key 形如 v_sh600219，去掉 v_ 前缀再入库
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
            "open": num(5),
            "time": f[30] if len(f) > 30 else "",
            "chg": num(31),
            "pct": num(32),
            "high": num(33),
            "low": num(34),
            "amount_wan": num(37),
            "turnover": num(38),
        }
    return out


# --------------------------------------------------------------------------- 触发判定
def ladder_state(price: float, prev_close: float, level: float) -> str:
    """档位相对当前价的状态。

    today  = 今日盘中跌破（昨收在档位上方）
    below  = 早已跌破（昨收已在档位下方）
    above  = 未跌破
    """
    if price > level:
        return "above"
    if prev_close <= level:
        return "below"
    return "today"


def evaluate_alerts(rc, holdings):
    """按复盘配置判定所有阶梯/预警触发情况。

    holdings: [{code, name, price, prev_close, pct, cost, shares, ...}]
    返回 [(kind, code, name, 描述, 金额或None, 状态)]
    """
    by_code = {h["code"]: h for h in holdings}
    alerts = []

    # ---- 1) 下行加仓触发档位 ----
    for code, levels in rc.ADD_LADDER.items():
        h = by_code.get(code)
        if not h:
            continue
        amounts = rc.ADD_AMOUNT.get(code, [])
        for i, level in enumerate(levels):
            st = ladder_state(h["price"], h["prev_close"], level)
            if st == "above":
                continue
            amt = amounts[i] if i < len(amounts) else None
            when = "今日盘中跌破" if st == "today" else "早已跌破"
            alerts.append((
                "下行加仓", code, h["name"],
                "跌破第%d档 %.3f 元（%s）" % (i + 1, level, when),
                amt,
                st,
            ))

    # ---- 2) 上行预警（描述含「跌破/下方」为下行触发，否则上行触发）----
    for code, level, desc in rc.UP_ALERTS:
        h = by_code.get(code)
        if not h:
            continue
        is_down = ("跌破" in desc) or ("下方" in desc)
        if is_down:
            fired = h["price"] <= level
            st = "today" if (h["prev_close"] > level >= h["price"]) else "below"
        else:
            fired = h["price"] >= level
            st = "today" if (h["prev_close"] < level <= h["price"]) else "below"
        if not fired:
            continue
        alerts.append((
            "下行预警" if is_down else "上行预警", code, h["name"],
            "%s（阈值 %.2f 元，现价 %.3f 元）" % (desc, level, h["price"]),
            None,
            st,
        ))

    # ---- 3) 建仓观察档 ----
    for code, levels in getattr(rc, "WATCH_LADDER", {}).items():
        h = by_code.get(code)
        if not h:
            continue
        amounts = getattr(rc, "WATCH_AMOUNT", {}).get(code, [])
        for i, level in enumerate(levels):
            st = ladder_state(h["price"], h["prev_close"], level)
            if st == "above":
                continue
            amt = amounts[i] if i < len(amounts) else None
            alerts.append((
                "建仓观察", code, h["name"],
                "触及观察档 %.3f 元（%s）" % (level, "今日盘中触及" if st == "today" else "早已跌破"),
                amt,
                st,
            ))

    # ---- 4) 做 T ----
    # 做 T 规则对 rules 里的 T_CODES 生效（配置 T_BUY / T_SELL / T_STOP / T_BUY_MAX_DROP）
    for t_code in (getattr(rc, "T_CODES", []) or []):
        h = by_code.get(t_code)
        if not h:
            continue
        if h["price"] <= rc.T_STOP:
            alerts.append(("做T", t_code, h["name"],
                           "现价 %.3f 元已跌破停止做T线 %.2f 元" % (h["price"], rc.T_STOP), None, "below"))
        elif h["price"] <= rc.T_BUY and h["pct"] <= rc.T_BUY_MAX_DROP:
            alerts.append(("做T", t_code, h["name"],
                           "触及做T买点 %.2f 元且当日跌幅 %.2f%%（需 ≤ %.1f%%）"
                           % (rc.T_BUY, h["pct"], rc.T_BUY_MAX_DROP), None, "today"))
        else:
            for sell in rc.T_SELL:
                if h["price"] >= sell:
                    alerts.append(("做T", t_code, h["name"],
                                   "触及做T卖点 %.2f 元" % sell, None, "today"))
                    break
    return alerts


# --------------------------------------------------------------------------- LLM 点评
def ladder_context(rc, h):
    """给 LLM 的每只股票的档位/阈值事实描述。

    必须显式告知「有没有档位」，否则模型会为没配档位的标的臆造档位。
    """
    code = h["code"]
    parts = []
    levels = rc.ADD_LADDER.get(code)
    if levels:
        marks = []
        for lv in levels:
            st = ladder_state(h["price"], h["prev_close"], lv)
            marks.append("%.3f(%s)" % (lv, {"above": "未跌破", "today": "今日跌破", "below": "已跌破"}[st]))
        parts.append("下行加仓档 " + "/".join(marks))
    else:
        parts.append("无下行加仓档")
    wl = getattr(rc, "WATCH_LADDER", {}).get(code)
    if wl:
        marks = ["%.3f(%s)" % (lv, "未触及" if ladder_state(h["price"], h["prev_close"], lv) == "above"
                              else "已触及") for lv in wl]
        parts.append("建仓观察档 " + "/".join(marks))
    rl = getattr(rc, "REDUCE_LADDER", {}).get(code)
    if rl:
        marks = []
        for lv, pct in rl:
            marks.append("%.3f减%d%%(%s)" % (lv, int(pct), "已到" if h["price"] >= lv else "未到"))
        parts.append("上行减仓档 " + "/".join(marks))
    sl = getattr(rc, "STOP_LOSS", {}).get(code)
    if sl is not None:
        parts.append("止损%.3f(%s)" % (sl, "已破" if h["price"] < sl else "未破"))
    pn = getattr(rc, "PLAN_NOTE", {}).get(code)
    if pn:
        parts.append("研判：" + pn)
    for c2, lv2, desc2 in rc.UP_ALERTS:
        if c2 == code:
            is_down = ("跌破" in desc2) or ("下方" in desc2)
            reached = (h["price"] <= lv2) if is_down else (h["price"] >= lv2)
            # 状态放最前，描述只作为「阈值含义」附在后面 ——
            # 否则模型会把「站上5日线」这类条件描述当成已发生的事实。
            parts.append("预警阈值%.2f[%s]（该阈值含义：%s）"
                         % (lv2, "已触发" if reached else "未触发", desc2))
    if code in (getattr(rc, "T_CODES", []) or []):
        # 做T 是复合条件：买点还要求「当日跌幅 <= T_BUY_MAX_DROP」，只看价格会误判
        if h["price"] <= rc.T_STOP:
            t_state = "停止线%.2f已触及，做T暂停" % rc.T_STOP
        elif h["price"] <= rc.T_BUY and h["pct"] <= rc.T_BUY_MAX_DROP:
            t_state = "买点%.2f已触发(当日跌幅%.2f%%)" % (rc.T_BUY, h["pct"])
        elif h["price"] <= rc.T_BUY:
            t_state = ("价格已到买点%.2f但当日跌幅仅%.2f%%，未达≤%.1f%%的额外条件，未触发"
                       % (rc.T_BUY, h["pct"], rc.T_BUY_MAX_DROP))
        elif h["price"] >= rc.T_SELL[0]:
            t_state = "卖点%.2f已触发" % rc.T_SELL[0]
        else:
            t_state = "买点%.2f未达/卖点%s未达/停止线%.2f未触及" % (
                rc.T_BUY, "/".join("%.2f" % s for s in rc.T_SELL), rc.T_STOP)
        parts.append("做T：" + t_state)
    return "；".join(parts)


def build_llm_prompt(rc, holdings, idx_rows, alerts):
    """拼装批量点评的 prompt：一次请求产出 13 句。"""
    lines = []
    lines.append("【午盘时段 · %s】" % datetime.now().strftime("%Y-%m-%d %H:%M"))
    lines.append("")
    lines.append("指数：")
    for name, pct, price in idx_rows:
        lines.append("  %s %.2f %+.2f%%" % (name, price, pct))
    lines.append("")
    lines.append("持仓（代码 名称 现价 涨跌幅 持仓成本 浮盈率 市值元 | 档位事实）：")
    for h in holdings:
        lines.append("  %s %s %.3f %+.2f%% 成本%.3f 浮盈%+.2f%% 市值%.0f | %s"
                     % (h["code"], h["name"], h["price"], h["pct"], h["cost"],
                        h["pnl_pct"], h["mv"], ladder_context(rc, h)))
    if alerts:
        lines.append("")
        lines.append("本次已触发的档位/预警（仅陈述事实，不要重复罗列金额）：")
        for kind, code, name, desc, amt, st in alerts:
            lines.append("  [%s] %s %s：%s" % (kind, code, name, desc))
    else:
        lines.append("")
        lines.append("本次已触发的档位/预警：无。")

    lines.append("")
    lines.append("要求：")
    lines.append("1) 为上述每一只持仓各写**一句话**点评，30-45 个汉字，中文。")
    lines.append("2) 每句 30-45 字，先讲方向与位置感，再落到对档位的含义。"
                 "需要提及时直接引用给定的涨跌幅数值（如 +3.19%），"
                 "但不要每句都以数字开头，也不要改写成「三成」「翻倍」等含糊说法；"
                 "句式自然多样，避免全部套用同一个模板。")
    lines.append("3) **只能依据该行「档位事实」字段描述档位**。"
                 "若写的是「无下行加仓档」，就不得出现加仓档位相关表述；"
                 "档位字段里没有的阈值一律不得臆造。"
                 "方括号内的触发状态（已触发/未触发/已跌破/未跌破）必须如实反映，不得说反；"
                 "括号里「该阈值含义」后面的文字只是阈值的定义，**不等于当前已发生**，"
                 "未触发时不得当作事实陈述。")
    lines.append("4) 只描述已发生的盘面事实，不对未来走势作判断："
                 "不得出现「空间有限」「有望」「值得关注」「必将」等前瞻性表述；"
                 "语气克制，不要出现「必涨/稳赚/建议重仓」等绝对化措辞。")
    lines.append("5) 严格按以下格式逐行输出，全部 %d 只，一只都不能少，不要写任何其它内容："
                 % len(holdings))
    lines.append("   代码|一句话点评")
    return "\n".join(lines)


def _parse_comments(content: str, expect_codes):
    """从 LLM 文本里解析「代码|点评」。

    模型可能写成 "515880|点评" / "515880 | 点评" / "**515880**：点评"，
    因此按「行首 6 位代码 + 其余部分」来切，比严格 split('|') 稳。
    """
    result = {}
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^[\*\-\s]*([0-9]{6})\s*[|：:\-—\s]+\s*(.+)$", line)
        if not m:
            continue
        code, comment = m.group(1), m.group(2).strip()
        if code in expect_codes and comment and code not in result:
            result[code] = comment.strip(" |｜")
    return result


def call_llm(prompt, expect_codes, timeout=150):
    """一次批量调用生成点评。失败或缺项时返回 None，由调用方回落到模板。"""
    try:
        from src.agent.llm_adapter import LLMToolAdapter
        adapter = LLMToolAdapter(config)
        if not adapter.is_available:
            logger.warning("LLM 不可用，跳过点评生成")
            return None
        resp = adapter.call_text(
            [{"role": "system",
              "content": "你是 A 股持仓的午盘播报助手，严格按用户要求的格式输出，不加任何解释。"},
             {"role": "user", "content": prompt}],
            temperature=0.4,
            max_tokens=2400,
            timeout=timeout,
        )
        if resp.provider == "error":
            logger.warning("LLM 调用失败: %s", (resp.content or "")[:200])
            return None
        content = (resp.content or "").strip()
        logger.info("LLM 点评生成完成，用量: %s", resp.usage)
        result = _parse_comments(content, expect_codes)
        missing = [c for c in expect_codes if c not in result]
        if missing:
            logger.warning("LLM 点评缺失 %d 只: %s", len(missing), ",".join(missing))
            logger.warning("LLM 原始输出(前1500字):\n%s", content[:1500])
        return result
    except Exception as e:
        logger.warning("LLM 点评异常: %r", e)
        return None


def retry_missing_comments(rc, holdings, idx_rows, alerts, missing_codes, comments):
    """对首轮缺失的标的单独补一次调用（只带这几只，prompt 更短更稳）。"""
    subset = [h for h in holdings if h["code"] in missing_codes]
    if not subset:
        return comments
    prompt = build_llm_prompt(rc, subset, idx_rows, alerts)
    logger.info("对缺失的 %d 只发起补评: %s", len(subset), ",".join(missing_codes))
    extra = call_llm(prompt, missing_codes)
    if extra:
        comments.update(extra)
    return comments


def fallback_comment(h):
    """LLM 不可用时的模板点评。"""
    if h["pct"] >= 3:
        return "上午盘面明显走强，现价较昨收涨 %.2f%%，短线情绪偏暖。" % h["pct"]
    if h["pct"] <= -3:
        return "上午盘面明显走弱，现价较昨收跌 %.2f%%，需留意下方档位。" % h["pct"]
    if h["pct"] > 0:
        return "上午小幅上行，现价较昨收涨 %.2f%%，波动有限。" % h["pct"]
    if h["pct"] < 0:
        return "上午小幅回落，现价较昨收跌 %.2f%%，波动有限。" % h["pct"]
    return "上午基本平盘，现价与昨收持平，等待方向选择。"


# --------------------------------------------------------------------------- 报告
def _fmt_ts(raw: str) -> str:
    """腾讯行情时间戳 yyyyMMddHHmmss -> yyyy-mm-dd hh:mm。"""
    try:
        return "%s-%s-%s %s:%s" % (raw[0:4], raw[4:6], raw[6:8], raw[8:10], raw[10:12])
    except Exception:
        return raw


def build_report(rc, holdings, idx_rows, alerts, comments, now, quote_ts, session_label="盘中快照", degraded=False):
    L = []
    L.append("# %s · %s" % (SUBJECT_PREFIX, now.strftime("%Y-%m-%d")))
    L.append("")
    if degraded:
        L.append("> ⚠️ **兜底模板 — 本篇午盘点评并非 AI 生成。**")
        L.append("> 大模型调用失败（额度耗尽 / 网络 / 超时），全部个股点评已降级为基于实时行情的模板文案。")
        L.append("> 请勿当作 AI 持仓点评阅读；档位与预警触发数据仍为真实值。")
        L.append("")
    L.append("> 数据时点：%s（%s）｜ 数据源：腾讯财经实时行情 ｜ 点评模型：MiniMax-M3"
             % (quote_ts, session_label))
    L.append("> 持仓 %d 只 ｜ 指数 %d 个 ｜ 触发提醒 %d 条"
             % (len(holdings), len(idx_rows), len(alerts)))
    L.append("")
    L.append("---")
    L.append("")

    # ---- 触发提醒 ----
    L.append("## 🚨 档位与预警触发")
    L.append("")
    if alerts:
        L.append("| 类型 | 代码 | 名称 | 触发内容 | 参考金额 |")
        L.append("|---|---|---|---|---|")
        for kind, code, name, desc, amt, st in alerts:
            L.append("| %s | %s | %s | %s | %s |"
                     % (kind, code, name, desc, ("%d 元" % amt) if amt else "-"))
        L.append("")
    else:
        L.append("本次午盘未触发任何加仓档位、上行预警或做T条件。")
        L.append("")

    # ---- 指数 ----
    L.append("## 📊 指数概览")
    L.append("")
    L.append("| 指数 | 现价 | 涨跌幅 |")
    L.append("|---|---|---|")
    for name, pct, price in idx_rows:
        L.append("| %s | %.2f | %+.2f%% |" % (name, price, pct))
    L.append("")

    # ---- 持仓快照 ----
    L.append("## 💼 持仓实时快照")
    L.append("")
    L.append("| 代码 | 名称 | 现价 | 涨跌幅 | 持仓成本 | 浮盈率 | 市值(元) |")
    L.append("|---|---|---|---|---|---|---|")
    total_mv = 0.0
    total_pnl = 0.0
    for h in sorted(holdings, key=lambda x: -x["pct"]):
        total_mv += h["mv"]
        total_pnl += h["mv"] - h["cost"] * h["shares"]
        L.append("| %s | %s | %.3f | %+.2f%% | %.3f | %+.2f%% | %.0f |"
                 % (h["code"], h["name"], h["price"], h["pct"], h["cost"],
                    h["pnl_pct"], h["mv"]))
    L.append("| **合计** | %d 只 | - | - | - | %+.2f%% | %.0f |"
             % (len(holdings),
                (total_pnl / (total_mv - total_pnl)) * 100 if total_mv - total_pnl else 0.0,
                total_mv))
    L.append("")

    # ---- 点评 ----
    L.append("## 💬 一句话点评")
    L.append("")
    for h in sorted(holdings, key=lambda x: -x["pct"]):
        c = comments.get(h["code"]) or fallback_comment(h)
        L.append("- **%s %s**（%+.2f%%）：%s" % (h["code"], h["name"], h["pct"], c))
    L.append("")
    L.append("---")
    L.append("")
    L.append("*本报告为午盘速览，仅反映%s；当日完整分析见 18:00《股票智能分析报告》。*"
             % session_label)
    L.append("*生成时间：%s*" % now.strftime("%Y-%m-%d %H:%M:%S"))
    return "\n".join(L)


def send_abort_alert(reason, now=None):
    """午盘速览整体中止时发送告警，避免任务静默失败。

    2026-12-15 的教训：任何一条路径 return 1 都意味着用户收不到午盘邮件，
    但日志里没有别的提示 —— 静默失败必须变成可见失败。
    """
    now = now or datetime.now()
    content = (
        "❌ **午盘速览推送中止**\n\n"
        "- **执行时间**：%s\n"
        "- **原因**：%s\n\n"
        "本次**没有**生成午盘速览报告 —— 请勿把「没有午盘邮件」理解为盘面无变化。\n"
        "完整日志：`~/dsa/logs/midday_push_%s.log`"
        % (now.strftime("%Y-%m-%d %H:%M:%S"), reason, now.strftime("%Y%m%d"))
    )
    try:
        notifier = NotificationService()
        if not notifier.is_available():
            logger.warning("通知渠道不可用，无法推送午盘中止告警")
            return False
        ok = notifier.send(
            content,
            route_type="alert",
            severity="error",
            email_send_to_all=True,
            dedup_key="alert:midday_abort:%s" % now.strftime("%Y%m%d%H"),
            cooldown_key="alert:midday_abort:%s" % now.strftime("%Y%m%d%H"),
            subject="❌ 午盘速览推送中止 - %s" % now.strftime("%Y-%m-%d %H:%M"),
        )
        logger.info("午盘中止告警已推送: %s", ok)
        return bool(ok)
    except Exception as e:
        logger.error("午盘中止告警推送异常: %r", e)
        return False


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="午盘速览推送")
    ap.add_argument("--force", action="store_true", help="跳过交易日与时间窗检查")
    ap.add_argument("--dry-run", action="store_true", help="只打印不发送")
    ap.add_argument("--window", default="11:30-13:30", help="推送时间窗，默认 11:30-13:30")
    args = ap.parse_args()

    now = datetime.now()
    logger.info("=" * 60)
    logger.info("午盘速览启动: %s", now.strftime("%Y-%m-%d %H:%M:%S"))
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

    # ---- 2) 加载规则与行情 ----
    rc = load_review_config()
    codes = [c for c, _n, _cost, _sh, _kind in rc.PORTFOLIO]
    tx_codes = [tx_code(c) for c in codes]
    tx_idx = [tx_index(s) for s, _n in rc.INDEXES]

    quotes = fetch_quotes(tx_codes + tx_idx)
    if not quotes:
        logger.error("腾讯行情接口无返回，放弃推送。")
        if not args.dry_run:
            send_abort_alert("腾讯实时行情接口无返回，持仓行情全部缺失")
        return 1

    holdings = []
    for code, name, cost, shares, _kind in rc.PORTFOLIO:
        q = quotes.get(tx_code(code))
        if not q:
            logger.warning("%s(%s) 未取到行情，跳过该只。", name, code)
            continue
        price = q["price"]
        mv = price * shares
        pnl_pct = (price - cost) / cost * 100 if cost else 0.0
        holdings.append({
            "code": code, "name": name, "cost": cost, "shares": shares,
            "price": price, "prev_close": q["prev_close"], "pct": q["pct"],
            "high": q["high"], "low": q["low"], "open": q["open"],
            "amount_wan": q["amount_wan"], "turnover": q["turnover"],
            "mv": mv, "pnl_pct": pnl_pct,
            "quote_time": q["time"],
        })
    if len(holdings) < len(codes) * 0.6:
        logger.error("仅取到 %d/%d 只持仓行情，数据不完整，放弃推送。", len(holdings), len(codes))
        if not args.dry_run:
            send_abort_alert("仅取到 %d/%d 只持仓行情，数据不完整" % (len(holdings), len(codes)))
        return 1
    if not holdings:
        logger.error("无有效持仓行情，放弃推送。")
        if not args.dry_run:
            send_abort_alert("无有效持仓行情")
        return 1

    idx_rows = []
    for secid, name in rc.INDEXES:
        q = quotes.get(tx_index(secid))
        if q:
            idx_rows.append((name, q["pct"], q["price"]))
    if not idx_rows:
        idx_rows = [("（指数行情未取到）", 0.0, 0.0)]

    logger.info("行情就绪: 持仓 %d 只 / 指数 %d 个", len(holdings), len(idx_rows))

    # ---- 3) 触发判定 ----
    alerts = evaluate_alerts(rc, holdings)
    logger.info("触发判定: %d 条", len(alerts))
    for a in alerts:
        logger.info("  [%s] %s %s %s", a[0], a[1], a[2], a[3])

    # ---- 4) LLM 一句话点评（一次批量调用）----
    prompt = build_llm_prompt(rc, holdings, idx_rows, alerts)
    comments = call_llm(prompt, [h["code"] for h in holdings]) or {}
    missing = [c for c in [h["code"] for h in holdings] if c not in comments]
    if missing:
        comments = retry_missing_comments(rc, holdings, idx_rows, alerts, missing, comments)
    llm_degraded = not comments
    logger.info("LLM 点评命中 %d/%d 只", len(comments), len(holdings))
    if llm_degraded:
        logger.error("LLM 点评全部失败，午盘速览降级为模板文案并显式标注。")

    # ---- 5) 组装 + 落盘 + 发送 ----
    stamps = sorted({q["time"] for q in quotes.values() if q.get("time")})
    if stamps:
        quote_ts = "%s ~ %s" % (_fmt_ts(stamps[0]), _fmt_ts(stamps[-1]))
        hhmm = stamps[-1][8:12]
    else:
        quote_ts = now.strftime("%Y-%m-%d %H:%M")
        hhmm = now.strftime("%H%M")
    session_label = "午间休市快照" if "1130" <= hhmm <= "1300" else "盘中快照"
    content = build_report(rc, holdings, idx_rows, alerts, comments, now, quote_ts, session_label, degraded=llm_degraded)
    notifier = NotificationService()
    fname = "midday_%s.md" % now.strftime("%Y%m%d")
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
        subject="%s - %s%s%s" % (SUBJECT_PREFIX, now.strftime("%Y-%m-%d"),
                                "（测试）" if args.force else "",
                                "（LLM 降级）" if llm_degraded else ""),
    )
    logger.info("邮件发送: %s", "成功" if ok else "失败")
    if not ok:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
