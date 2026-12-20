# -*- coding: utf-8 -*-
"""
持仓加减仓方案生成器。

数据源：rules/review_config.py（用户手工维护的持仓、档位、止损、研判）
产出：
  1) build_position_context(code) —— 给 LLM 的持仓上下文文本，
     注入 Agent 的 user message，让复盘基于真实成本与仓位给建议。
  2) build_plan_section(prices) —— 报告里确定性渲染的「我的加减仓方案」表格。

为什么需要它：复盘链路原本完全不知道用户持有多少、成本多少、按什么档位加减仓，
LLM 只能给泛化的空仓建议（例如"确认后1至2成试仓"）。注入真实持仓后，
核心结论与作战计划才会落在用户自己的成本和仓位上。

档位是用户定的硬约束，LLM 不得改写价位；本模块只负责如实呈现。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_PROJECT_ROOT = Path(__file__).resolve().parent
_RULES_PATH = Path(
    os.getenv("MIDDAY_RULES_PATH") or (_PROJECT_ROOT / "rules" / "review_config.py")
)
_rules_cache: Any = None
_rules_loaded = False


def _load_rules() -> Any:
    """加载 review_config 模块（带缓存）。"""
    global _rules_cache, _rules_loaded
    if _rules_loaded:
        return _rules_cache
    _rules_loaded = True
    if not _RULES_PATH.exists():
        return None
    try:
        spec = importlib.util.spec_from_file_location("dsa_review_config", str(_RULES_PATH))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _rules_cache = mod
    except Exception:
        _rules_cache = None
    return _rules_cache


def _positions() -> Dict[str, Dict[str, Any]]:
    rules = _load_rules()
    if rules is None:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for row in getattr(rules, "PORTFOLIO", []) or []:
        try:
            code, name, cost, shares, kind = row[0], row[1], float(row[2]), int(row[3]), row[4]
        except (TypeError, ValueError, IndexError):
            continue
        out[code] = {"code": code, "name": name, "cost": cost, "shares": shares, "kind": kind}
    return out


def _rule_map(name: str) -> Dict[str, Any]:
    rules = _load_rules()
    if rules is None:
        return {}
    return getattr(rules, name, {}) or {}


def _fmt(value: Any, nd: int = 3) -> str:
    try:
        return f"{float(value):.{nd}f}"
    except (TypeError, ValueError):
        return str(value)


def _price_nd(price: float) -> int:
    return 3 if abs(price) < 10 else 2


def build_position_context(code: str) -> str:
    """生成单只标的的持仓上下文文本，供 LLM 参考。"""
    pos = _positions().get(code)
    if not pos:
        return ""
    add_ladder = _rule_map("ADD_LADDER")
    add_amount = _rule_map("ADD_AMOUNT")
    reduce_ladder = _rule_map("REDUCE_LADDER")
    stop_loss = _rule_map("STOP_LOSS")
    plan_note = _rule_map("PLAN_NOTE")

    lines: List[str] = [
        f"用户实际持仓：{pos['name']}({code})，持仓成本 {_fmt(pos['cost'])} 元，持有 {pos['shares']} 股。"
    ]

    tiers = add_ladder.get(code) or []
    if tiers:
        amounts = add_amount.get(code) or []
        parts = []
        for i, price in enumerate(tiers):
            money = amounts[i] if i < len(amounts) else None
            if money is None:
                parts.append(f"第{i+1}档 {_fmt(price)} 元")
            else:
                parts.append(f"第{i+1}档 {_fmt(price)} 元（买 {int(money)} 元）")
        lines.append("已定立的下行加仓档位：" + "；".join(parts) + "。（跌破该档位才买，不要在档位上方追）")
    else:
        lines.append("当前未设置下行加仓档位。")

    r_tiers = reduce_ladder.get(code) or []
    if r_tiers:
        parts = []
        for price, pct in r_tiers:
            parts.append(f"{_fmt(price)} 元减仓 {int(pct)}%")
        lines.append("已定立的上行减仓档位：" + "；".join(parts) + "。（涨到该价位按比例兑现，不要临时改比例）")

    stop = stop_loss.get(code)
    if stop is not None:
        lines.append(f"止损位 {_fmt(stop)} 元：收盘跌破即停止加仓并离场。")

    note = plan_note.get(code)
    if note:
        lines.append(f"研判结论：{note}")

    lines.append(
        "请严格基于以上真实持仓与档位来写核心结论和作战计划："
        "操作建议要针对已持仓状态（不是空仓试探），"
        "买卖点位必须与上面的档位一致，不要另起一套价位。"
    )
    return "\n".join(lines)


def build_trigger_section(
    prices: Optional[Dict[str, float]] = None,
    language: str = "zh",
) -> str:
    """生成「档位触发判定」Markdown 段落。

    为什么需要它：方案表给出了现价和加仓/减仓/止损档位，但读者要自己比对。
    2026-12-16 时有 2 只标的已连续多日收在首档加仓价下方 —— 这类信号如果
    不主动点破，很容易在长报告里被漏掉。这段把判定结果直接摆出来。
    """
    positions = _positions()
    if not positions:
        return ""
    prices = prices or {}
    add_ladder = _rule_map("ADD_LADDER")
    reduce_ladder = _rule_map("REDUCE_LADDER")
    stop_loss = _rule_map("STOP_LOSS")

    rows: List[str] = []
    for code, pos in positions.items():
        price = prices.get(code)
        if not price:
            continue
        hits: List[str] = []
        stop = stop_loss.get(code)
        if stop is not None and float(price) < float(stop):
            hits.append("stop")
        broken = [
            (i + 1, float(p)) for i, p in enumerate(add_ladder.get(code) or [])
            if float(price) <= float(p)
        ]
        reached = [
            (float(p), float(pct)) for p, pct in (reduce_ladder.get(code) or [])
            if float(price) >= float(p)
        ]
        if not broken and not reached and "stop" not in hits:
            continue
        rows.append((pos["name"], code, price, broken, reached, "stop" in hits))

    if not rows:
        if str(language).strip().lower() == "en":
            return (
                "### 🎯 Tier Trigger Check\n\n"
                "No position closed below its add tier, reached a reduce tier, "
                "or breached its stop-loss level."
            )
        return (
            "### 🎯 档位触发判定\n\n"
            "本次全部标的收盘价均未跌破任何加仓档位、未触及减仓档位、未跌破止损位。"
        )

    L: List[str] = []
    if str(language).strip().lower() == "en":
        L.append("### 🎯 Tier Trigger Check")
        L.append("")
        L.append("| Holding | Close | Trigger |")
        L.append("|---|---|---|")
        for name, code, price, broken, reached, stop_hit in rows:
            items = []
            if stop_hit:
                items.append("🔴 **stop-loss breached**")
            for tier_no, p in broken:
                items.append(f"⚠️ below add tier #{tier_no} {p:.3f}")
            for p, pct in reached:
                items.append(f"🎊 reduce tier {p:.3f} hit (sell {int(pct)}%)")
            L.append(f"| {name}({code}) | {price:.3f} | " + "; ".join(items) + " |")
        L.append("")
        L.append(
            "> Discipline: add only after the close is below that tier; "
            "reduce only after the price reaches that tier; "
            "if the close breaches the stop-loss level, stop adding to that holding."
        )
        return "\n".join(L)

    L.append("### 🎯 档位触发判定")
    L.append("")
    L.append("| 标的 | 收盘 | 触发情况 |")
    L.append("|---|---|---|")
    for name, code, price, broken, reached, stop_hit in rows:
        items = []
        if stop_hit:
            items.append("🔴 **已跌破止损位**")
        for tier_no, p in broken:
            margin = (p - float(price)) / float(p) * 100
            items.append(
                f"⚠️ 已跌破第{tier_no}档加仓价 {p:.3f} 元（低于 {margin:.2f}%）"
            )
        for p, pct in reached:
            items.append(f"🎊 已触及减仓档 {p:.3f} 元 减 {int(pct)}%")
        L.append(f"| {name}({code}) | {price:.3f} | " + "；".join(items) + " |")
    L.append("")
    L.append(
        "> 执行纪律：加仓只在**收盘价已跌破该档位**后执行；减仓只在涨到该价位后执行；"
        "收盘跌破止损位则停止该标的全部加仓动作。"
    )
    return "\n".join(L)


def build_plan_section(
    prices: Optional[Dict[str, float]] = None,
    language: str = "zh",
) -> str:
    """生成报告里的「我的加减仓方案」Markdown 段落。

    language: "zh" / "en"。英文报告里新增说明必须是英文，
    否则会把中文词混进英文版报告。
    """
    positions = _positions()
    if not positions:
        return ""
    prices = prices or {}
    add_ladder = _rule_map("ADD_LADDER")
    add_amount = _rule_map("ADD_AMOUNT")
    reduce_ladder = _rule_map("REDUCE_LADDER")
    stop_loss = _rule_map("STOP_LOSS")
    plan_note = _rule_map("PLAN_NOTE")

    lines: List[str] = []
    total_mv = 0.0
    total_cost = 0.0
    rows: List[str] = []

    for code, pos in positions.items():
        price = prices.get(code)
        cost = pos["cost"]
        shares = pos["shares"]
        cost_amt = cost * shares
        total_cost += cost_amt
        mv = (price * shares) if price else None
        if mv:
            total_mv += mv
        pnl = ((price / cost - 1) * 100) if price else None

        add_parts = []
        tiers = add_ladder.get(code) or []
        amounts = add_amount.get(code) or []
        for i, p in enumerate(tiers):
            money = amounts[i] if i < len(amounts) else None
            nd = _price_nd(p)
            add_parts.append(
                f"{p:.{nd}f}元/{int(money)}元" if money is not None else f"{p:.{nd}f}元"
            )
        add_cell = "<br>".join(add_parts) if add_parts else "—"

        red_parts = []
        for p, pct in (reduce_ladder.get(code) or []):
            nd = _price_nd(p)
            red_parts.append(f"{p:.{nd}f}元减{int(pct)}%")
        red_cell = "<br>".join(red_parts) if red_parts else "—"

        stop = stop_loss.get(code)
        stop_cell = f"{_fmt(stop)}元" if stop is not None else "—"

        note = str(plan_note.get(code) or "").replace("|", "/").replace("\n", " ")

        rows.append(
            "| {name}({code}) | {cost} | {price} | {pnl} | {add} | {red} | {stop} | {note} |".format(
                name=pos["name"],
                code=code,
                cost=_fmt(cost, 3 if cost < 10 else 2),
                price=_fmt(price, _price_nd(price)) if price else "—",
                pnl=f"{pnl:+.1f}%" if pnl is not None else "—",
                add=add_cell,
                red=red_cell,
                stop=stop_cell,
                note=note,
            )
        )

    if not rows:
        return ""

    total_add = sum(sum(_rule_map("ADD_AMOUNT").get(c) or []) for c in positions)
    lines.append("### 📐 我的加减仓方案")
    lines.append("")
    if str(language).strip().lower() == "en":
        lines.append(
            "> Tiers and ratios come from rules/review_config.py (manually set; the model "
            "must not rewrite prices). \"P/L\" is measured at the report generation price. "
            "**The \"Assessment\" column reflects the manual note written on the day the "
            "tiers were set and may be stale; technical state follows the report date.**"
        )
    else:
        lines.append(
            "> 档位与比例来自 rules/review_config.py（人工定立，模型不得改写价位）。"
            "「浮盈亏」按报告生成时点价格测算。"
            "**「研判」列是定立当日的人工研判，可能已滞后；技术面状态以本篇当日数据为准。**"
        )
    lines.append("")
    lines.append(
        "| 标的 | 成本 | 现价 | 浮盈亏 | 下行加仓档位(价/金额) | 上行减仓档位(价/比例) | 止损位 | 研判 |"
    )
    lines.append("|---|---|---|---|---|---|---|---|")
    lines.extend(rows)
    lines.append("")
    if total_cost:
        lines.append(
            f"**组合汇总**：持仓成本 {total_cost:,.0f} 元，市值 {total_mv:,.0f} 元，"
            f"浮动盈亏 {total_mv - total_cost:+,.0f} 元（{(total_mv / total_cost - 1) * 100:+.1f}%）；"
            f"全档加仓合计上限 {total_add:,.0f} 元。"
        )
    lines.append("")
    lines.append(
        "**执行纪律**：加仓只在跌破档位后执行；减仓只在涨到档位后执行；"
        "收盘跌破止损位则停止该标的全部加仓动作。"
    )
    return "\n".join(lines)
