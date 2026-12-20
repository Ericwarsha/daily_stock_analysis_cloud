# 📈 每日股票分析 · 云端复盘（公开仓库）

自选股每日复盘的云端版本，基于 [ZhuLinsen/daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis)（MIT）。

- 定时：每个工作日 **北京时间 18:00** 全量复盘
- 输出：邮件推送 + GitHub Pages 报告站点 + Actions 运行产物
- 运行方式：GitHub Actions（零服务器成本）

> ⚠️ 本项目仅供学习和研究使用，不构成任何投资建议。

## 🔒 关于持仓隐私

**本仓库与云端运行过程都不包含任何个人持仓数据。**

云端只做公开信息层面的复盘：行情、新闻、AI 分析、大盘复盘。
成本价、股数、加减仓档位、止损位、场外基金账户都**只存在于本地**，
由本地脚本渲染成「持仓方案与档位触发」邮件。

仓库里只有字段全空的模板 `rules/review_config.example.py`，仅供本地参考结构。

## 一、分工

| 时点 | 位置 | 内容 | 是否含持仓 | 是否调用 LLM |
|---|---|---|---|---|
| 12:00 | 本地 | 午盘速览（盘中快照 + 一句话点评） | ✅ | ✅（一次批量调用） |
| 15:35 | 本地 | 持仓方案与档位触发判定 | ✅ | ❌ 纯确定性渲染 |
| 18:00 | 云端 | 完整复盘（个股分析 + 大盘复盘） | ❌ | ✅ |

本地脚本：`position_plan.py`、`_midday_push.py`、`_position_plan_push.py`、`rules/review_config.py`（不入库）。
云端只跑 `main.py`。

## 二、必须手动完成的两件事

### 1. 上传工作流文件

仓库的 `.github/workflows/` 需要手动放入 `daily_analysis.yml`（`Add file` → `Upload files`，
建议本地先建好 `.github/workflows/` 目录再整体拖入）。

### 2. 配置 Secrets

`Settings` → `Secrets and variables` → `Actions` → `New repository secret`

| Secret 名称 | 内容 | 必填 |
|---|---|---|
| `STOCK_LIST` | 自选股代码，如 `600519,000001` | ✅ |
| `LLM_MINIMAX_API_KEY` | MiniMax API Key | ✅ |
| `EMAIL_SENDER` | 发件邮箱 | ✅ |
| `EMAIL_PASSWORD` | 邮箱授权码 | ✅ |
| `EMAIL_RECEIVERS` | 收件邮箱 | ✅ |
| `MINIMAX_API_KEYS` / `ANSPIRE_API_KEYS` / `GEMINI_API_KEY` | 其他模型渠道 | 可选 |
| `TUSHARE_TOKEN` | Tushare 数据源 | 可选 |
| `TAVILY_API_KEYS` / `SERPAPI_API_KEYS` / `BRAVE_API_KEYS` | 新闻搜索源 | 可选 |

其余非敏感配置（行情源优先级、报告类型、LLM 通道与模型等）已写进工作流的 `env` 块。

## 三、启用 Actions 与 Pages

- `Actions` 标签页 → `I understand my workflows, go ahead and enable them`
- `Settings` → `Pages` → `Build and deployment` → `Source` 选 **GitHub Actions**

## 四、Pages 站点

GitHub Pages 站点是公开可访问的。站点由 `scripts/build_report_site.py` 从 `reports/*.md` 生成，
默认只发布摘要（日期 + 每只标的的评分/结论/趋势）；完整内容看邮件或 Actions 运行产物。

添加仓库变量 `PAGES_PUBLISH_FULL=true` 可发布完整报告内容
（`Settings → Secrets and variables → Actions → Variables`）。

## 五、验证

上传工作流并配好 Secrets 后：

1. `Actions` → `每日股票分析（云端）` → `Run workflow`
2. `mode` 选 `full`（或 `stocks-only` / `market-only`）；`force_run` 可跳过交易日检查
3. 观察日志：应看到分析完成、邮件发送成功、报告提交回仓库、Pages 部署成功

## 六、文件说明

| 路径 | 作用 | 云端是否使用 |
|---|---|---|
| `main.py`、`src/`、`data_provider/`、`templates/`、`strategies/` | 分析主链路 | ✅ |
| `scripts/build_report_site.py` | 把 `reports/*.md` 渲染成 Pages 静态站点 | ✅ |
| `.github/workflows/daily_analysis.yml` | 云端定时 + Pages 发布 | ✅ |
| `position_plan.py` | 档位触发判定与方案表渲染（规则为空时自动降级） | ❌ 本地 |
| `_midday_push.py` | 12:00 午盘速览 | ❌ 本地 |
| `_position_plan_push.py` | 15:35 持仓方案与档位触发推送（不调用 LLM） | ❌ 本地 |
| `_backfill_trade_date.py` / `_rerender_report.py` | 定向补跑 / 离线重渲染 | ❌ 本地 |
| `rules/review_config.example.py` | 持仓规则模板（真实文件只在本地） | ❌ 本地 |

## 七、同步上游更新

```bash
git clone <本仓库地址> && cd <仓库名>
git remote add upstream https://github.com/ZhuLinsen/daily_stock_analysis.git
git fetch upstream
git merge upstream/main   # 冲突主要出现在 src/core/pipeline.py、src/notification.py、src/analyzer.py
```

这三个文件被定制改过（接入 `position_plan.py`），合并时需人工确认。

## 📄 License

沿用上游 [MIT License](LICENSE) © 2026 ZhuLinsen。
