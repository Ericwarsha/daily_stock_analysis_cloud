# -*- coding: utf-8 -*-
"""持仓与档位规则模板（公开仓库版本，**不含任何真实持仓**）。

本文件是 `rules/review_config.py` 的结构模板。真实规则文件不会提交进仓库，
而是在云端运行时从 GitHub Secret `REVIEW_CONFIG` 写入 `rules/review_config.py`。

本地开发：
    cp rules/review_config.example.py rules/review_config.py
    # 然后填入你自己的持仓与档位（该文件已在 .gitignore 中）

云端部署：
    把填好的 rules/review_config.py 全文粘贴到 GitHub Secret `REVIEW_CONFIG`，
    工作流会在每次运行前写入 rules/review_config.py 并校验语法。

所有个人数据留空也能正常运行：
  * position_plan 在规则为空时自动降级——不注入持仓上下文、不输出方案表；
  * _midday_push 需要本文件存在；PORTFOLIO 为空则只推送指数概览，
    T_CODES 为空则不做 T 提醒。
"""

# ---- 持仓表：(代码, 名称, 成本价, 股数, 类型 stock/etf) ----
PORTFOLIO = []

# ---- 下行加仓档位：代码 -> [档位价, ...] ----
ADD_LADDER = {}

# ---- 各档下单金额（元）：代码 -> [金额, ...]，与 ADD_LADDER 等长 ----
ADD_AMOUNT = {}

# ---- 上行减仓档位：代码 -> [(价位, 减仓比例%), ...] ----
REDUCE_LADDER = {}

# ---- 止损位：代码 -> 价位 ----
STOP_LOSS = {}

# ---- 人工研判备注：代码 -> 文本 ----
PLAN_NOTE = {}

# ---- 做 T 规则 ----
T_CODES = []            # 做 T 规则生效的标的代码
T_BUY = 0.0             # 做 T 买点
T_SELL = []             # 做 T 卖点（可多个）
T_STOP = 0.0            # 跌破此价停止做 T
T_BUY_SHARES = 0        # 做 T 使用的浮动仓股数
T_BUY_MAX_DROP = -3.0   # 买点额外条件：当日跌幅需 ≤ 该值（%）

# ---- 上行预警：(代码, 阈值价, 含义描述) ----
UP_ALERTS = []

# ---- 午盘指数概览：(腾讯 secid, 名称) ----
INDEXES = [
    ("1.000001", "上证指数"),
    ("0.399001", "深证成指"),
    ("0.399006", "创业板指"),
    ("1.000688", "科创50"),
    ("0.899050", "北证50"),
]

NA = "数据暂未获取"
