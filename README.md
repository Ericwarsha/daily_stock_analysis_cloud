# 📈 每日股票分析 · 云端部署（公开仓库）

个人自选股每日分析系统的云端版本，基于 [ZhuLinsen/daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis)（MIT），
叠加了持仓档位规则、午盘速览、离线重渲染与补跑脚本。

- 定时：每个工作日 **北京时间 18:00** 全量分析 + **12:00** 午盘速览
- 输出：邮件推送 + GitHub Pages 报告站点 + Actions 运行产物
- 运行方式：GitHub Actions（零服务器成本）

> ⚠️ 本项目仅供学习和研究使用，不构成任何投资建议。

## 🔒 关于持仓隐私

**本仓库不包含任何真实持仓数据。** 成本价、股数、加减仓档位、止损位、场外基金账户
都只存在于你的 GitHub Secret 里，运行时写入 `rules/review_config.py`（该路径已被 `.gitignore` 忽略）。

仓库里只有结构模板 `rules/review_config.example.py`，字段全部为空。

## 一、必须手动完成的三件事

### 1. 上传工作流文件

仓库的 `.github/workflows/` 需要你手动放入 `daily_analysis.yml`（`Add file` → `Upload files`，
建议本地先建好 `.github/workflows/` 目录再整体拖入）。

### 2. 配置 Secrets

`Settings` → `Secrets and variables` → `Actions` → `New repository secret`

| Secret 名称 | 内容 | 必填 |
|---|---|---|
| `REVIEW_CONFIG` | 你的 `rules/review_config.py` **全文**（见下方准备方法） | ✅ |
| `STOCK_LIST` | 自选股代码，如 `600519,000001` | ✅ |
| `LLM_MINIMAX_API_KEY` | MiniMax API Key | ✅ |
| `EMAIL_SENDER` | 发件邮箱 | ✅ |
| `EMAIL_PASSWORD` | 邮箱授权码 | ✅ |
| `EMAIL_RECEIVERS` | 收件邮箱 | ✅ |
| `MINIMAX_API_KEYS` / `ANSPIRE_API_KEYS` / `GEMINI_API_KEY` | 其他模型渠道 | 可选 |
| `TUSHARE_TOKEN` | Tushare 数据源 | 可选 |
| `TAVILY_API_KEYS` / `SERPAPI_API_KEYS` / `BRAVE_API_KEYS` | 新闻搜索源 | 可选 |

其余非敏感配置（行情源优先级、报告类型、LLM 通道与模型等）已写进工作流的 `env` 块。

#### 准备 `REVIEW_CONFIG`

```bash
cp rules/review_config.example.py rules/review_config.py
# 编辑 rules/review_config.py，填入你的持仓与档位
# 然后把文件全文复制，粘贴到 GitHub Secret REVIEW_CONFIG
```

未配置该 Secret 时工作流会直接报错退出，不会发出缺少持仓内容的报告。

### 3. 启用 Actions 与 Pages

- `Actions` 标签页 → `I understand my workflows, go ahead and enable them`
- `Settings` → `Pages` → `Build and deployment` → `Source` 选 **GitHub Actions**

## 二、Pages 站点的隐私说明（重要）

**GitHub Pages 站点是公开可访问的。** 因此：

- 默认**只发布脱敏摘要**：日期 + 每只标的的评分/结论/趋势，不含成本、仓位、加减仓档位、止损位。
- 完整报告请看邮件，或在 Actions 运行记录里下载 `analysis-reports-*` 产物。
- 添加仓库变量 `PAGES_PUBLISH_FULL=true` 可发布完整报告，
  **但这会把持仓成本与档位公开到互联网上**（`Settings → Secrets and variables → Actions → Variables`）。

## 三、验证

上传工作流并配好 Secrets 后：

1. `Actions` → `每日股票分析（云端）` → `Run workflow`
2. `mode` 选 `midday`（轻量，只一次批量 LLM 调用）或 `full`；`force_run` 可跳过交易日检查
3. 观察日志：应看到规则注入成功、分析完成、邮件发送成功、报告提交回仓库、Pages 部署成功

## 四、定制文件说明

| 路径 | 作用 |
|---|---|
| `rules/review_config.example.py` | 持仓规则模板（真实文件由 Secret 注入） |
| `position_plan.py` | 档位触发判定与方案表渲染；规则为空时自动降级 |
| `_midday_push.py` | 12:00 午盘速览（只读行情 + 一次批量 LLM 点评） |
| `_backfill_trade_date.py` | 指定交易日/指定标的定向补跑 |
| `_rerender_report.py` | 离线重渲染报告（不调用 LLM） |
| `scripts/build_report_site.py` | 把 `reports/*.md` 渲染成 Pages 静态站点（默认脱敏） |
| `.github/workflows/daily_analysis.yml` | 云端定时 + Pages 发布 |

## 五、同步上游更新

```bash
git clone <本仓库地址> && cd <仓库名>
git remote add upstream https://github.com/ZhuLinsen/daily_stock_analysis.git
git fetch upstream
git merge upstream/main   # 冲突主要出现在 src/core/pipeline.py、src/notification.py、src/analyzer.py
```

这三个文件被定制改过（接入 `rules/review_config.py` 与 `position_plan.py`），合并时需人工确认。

## 📄 License

沿用上游 [MIT License](LICENSE) © 2026 ZhuLinsen。
