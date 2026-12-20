# -*- coding: utf-8 -*-
"""验证「渲染器路径」的日期口径。

背景：generate_dashboard_report / generate_wechat_dashboard 在开启
report_renderer_enabled 时会把内容交给 Jinja 模板渲染。
之前模板分支调用在「基准日解析」之前，于是 render() 收到 report_date=None，
自己回退成 datetime.now() —— 补偿运行时标题又会错位。

本脚本把 render() 替换成探针，直接看它收到的 report_date 是什么。
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

from src.analyzer import AnalysisResult
from src.notification import NotificationService

BASE = "2026-12-03"          # 模拟补偿运行：数据日 12-03，运行日 12-04+


def _make_results():
    return [
        AnalysisResult(
            code="600519",
            name="贵州茅台",
            sentiment_score=70,
            trend_prediction="看多",
            operation_advice="持有",
            decision_type="hold",
            analysis_summary="稳健",
            dashboard={
                "core_conclusion": {"one_sentence": "持有观望"},
                "intelligence": {"risk_alerts": []},
                "battle_plan": {"sniper_points": {"stop_loss": "110元"}},
            },
            market_snapshot={"date": BASE, "close": 1500.0},
        )
    ]


def _probe_render():
    """替换 src.services.report_renderer.render，捕获传进去的 report_date。"""
    captured = {}

    def fake_render(platform, results, report_date=None, summary_only=False, extra_context=None):
        captured["platform"] = platform
        captured["report_date"] = report_date
        return "RENDERED"

    # 先用真实配置构造服务（构造函数要用真实的 email_sender 等字段），
    # 再在生成报告时把 get_config 换成只带 report_renderer_enabled 的假配置。
    svc = NotificationService()
    with patch("src.services.report_renderer.render", side_effect=fake_render):
        with patch("src.notification.get_config") as mock_cfg:
            mock_cfg.return_value = SimpleNamespace(report_renderer_enabled=True)
            out_dash = svc.generate_dashboard_report(_make_results())
            out_wechat = svc.generate_wechat_dashboard(_make_results())
    return captured, out_dash, out_wechat


def _probe_handwritten():
    svc = NotificationService()
    with patch("src.notification.get_config") as mock_cfg:
        mock_cfg.return_value = SimpleNamespace(report_renderer_enabled=False)
        dash = svc.generate_dashboard_report(_make_results())
        wechat = svc.generate_wechat_dashboard(_make_results())
    return dash, wechat


def main():
    ok = True

    print("=== 渲染器路径：模板分支收到的 report_date ===")
    captured, out_dash, out_wechat = _probe_render()
    print("   最后一次 render() 调用 platform = %s" % captured["platform"])
    print("   render() 收到的 report_date = %r" % captured["report_date"])
    if captured["report_date"] != BASE:
        print("   [FAIL] 渲染器分支的日期不是基准日")
        ok = False
    else:
        print("   [OK] 渲染器分支已跟随分析基准日")
    if out_dash != "RENDERED" or out_wechat != "RENDERED":
        print("   [FAIL] 模板分支没有被走到")
        ok = False
    else:
        print("   [OK] 两个报告生成器都走了模板分支")

    print("")
    print("=== 手写分支（关闭模板）===")
    dash, wechat = _probe_handwritten()
    print("   dashboard 首行 = %s" % dash.splitlines()[0])
    print("   wechat   首行 = %s" % wechat.splitlines()[0])
    for name, text in (("dashboard", dash), ("wechat", wechat)):
        if BASE not in text.splitlines()[0]:
            print("   [FAIL] %s 手写分支首行日期不对" % name)
            ok = False
        else:
            print("   [OK] %s 手写分支首行日期正确" % name)

    print("")
    print("=== 结论 ===")
    if ok:
        print("  ALL OK —— 模板分支与手写分支的日期一致且跟随基准日")
        return 0
    print("  FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
