# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

团队工时分析系统：从 Notion 工时数据库拉取数据，生成包含人员分析、项目分析、图表、下周安排、AI 深度分析的完整周报。已部署到 Streamlit Community Cloud。

> 🧾 架构重构与工程改进待办见 [TODO.md](TODO.md)（2026-12-08 仓库 review 产出，分了 P0/P1/P2）。开始做其中任何一条前先读它，那里写了改法和验收标准。

## Commands

```bash
# 启动 Streamlit Web 应用
streamlit run app.py

# CLI 生成报告
python main.py --input data/timesheet.csv --output output/ --date 2026-02-18

# 自动化周报（从 Notion 拉取 + 生成报告）
# ⚠️ 默认输出到 ~/Documents/MIH_Reports；本地重生供前端/仓库用必须加 --output-dir ./reports
# ⚠️ 邮件仅当显式传 --email 才发（不带地址=默认收件人），手动重生默认静默
python auto_weekly_report.py --output-dir ./reports           # 本地重生(不发邮件)
python auto_weekly_report.py --output-dir ./reports --email    # 同时发邮件
python auto_weekly_report.py --week-offset -1 --output-dir ./reports

# 钉钉推送本地手测（需先 export DINGTALK_WEBHOOK / DINGTALK_SECRET）
python dingtalk_reminder.py
python dingtalk_report_push.py

# 测试
python -m pytest -q                           # 全量（PR 与 push main 由 .github/workflows/tests.yml 自动跑）
python test_spring_festival_weeks.py          # 节假日逻辑测试
python test_github_sync.py                    # 请假 GitHub 同步测试（mock，无需 token）
python test_holiday_calendar.py               # 节假日日历 + 请假工作日计数 + 定时门控测试（含仅 pyyaml 环境回归）
python test_dingtalk_report_push.py           # 钉钉推送分支选择（完整/兜底/门控告警，不发网络请求）
python test_degraded.py                       # 失败降级清单进 sidecar + 钉钉正文（不调 Gamma/网络）
python test_rd_split.py                       # 研发项目剥离 + 按周生效标准工时（依赖当前 employees.yaml 配置）
python schedule_gate.py report --date 2026-09-24   # 手动查看门控判定
NOTION_API_TOKEN=xxx python test_notion_connection.py  # Notion 连接测试

# 语法检查（无 lint 工具配置）
python -c "import py_compile; py_compile.compile('app.py', doraise=True)"
```

## Architecture

数据流水线：**数据源 → 加载 → 预处理 → 分析 → 输出**

### 入口脚本

- `app.py` — Streamlit Web 前端（8 个 tab），支持三种数据源：预生成报告 / Notion 直连 / CSV 上传。首页双入口：「🏖️ 请假登记」（`app_mode='leave'` 独立模式，免加载数据秒开）和「📊 工时分析」（原有流程）。请假表单 `render_leave_form` 由独立请假页与 Tab 7 复用，提交成功后 `st.rerun()` 让已加载分析即时按新请假重算达成率
- `main.py` — 命令行入口，读 CSV 输出报告+图表
- `auto_weekly_report.py` — 定时任务入口，从 Notion 拉数据 → 分析 → 可选邮件通知。邮件 **opt-in**（`CONFIG.email.enabled` 默认 False，仅 `--email` 时发；CI `weekly_report.yml` 已显式传 `--email`）。默认输出目录是 `~/Documents/MIH_Reports`，CI/本地重生靠 `--output-dir ./reports`。GitHub Actions 在**本周最后一个工作日**北京时间 13:00 起（13:00–23:00 报告窗口内，见下方 schedule_gate）自动运行
- `dingtalk_reminder.py` — 本周最后工作日 9:00 钉钉群提醒填工时，无数据依赖，问候语按北京时间动态星期。Workflow: `.github/workflows/dingtalk_reminder.yml`
- `dingtalk_report_push.py` — 周报生成后立即推送钉钉群，读 `reports/report_YYYYMMDD.json` sidecar 的 `weekStats` + `gammaUrl`。sidecar 缺失/字段不全 → 走兜底分支并 @胡若玫。定时推送是 `weekly_report.yml` 的 `push` job（紧跟 `generate`，生成失败也推兜底；gate job 崩溃时带 `--gate-failed` 只发门控告警，绝不重发完整周报）；`dingtalk_report_push.yml` 仅保留手动重发
- `schedule_gate.py` — 定时任务节假日门控。reminder / weekly_report 的 cron 每天触发，由它按 `holidays.yaml` 判定：reminder 仅在本周最后工作日跑，且**要求 (a) 本周尚未提醒过（`state/reminder_sent.json` 的 `isoWeek`，发送成功后由 `--mark-sent` 写入并随 workflow 提交回仓库）、(b) 运行时刻在北京 05:00–14:00 窗口内**——GitHub schedule 会偶发延迟 12–23h，两个 cron 日的 run 可能落在同一个北京日期导致重复发送（2026-12-04 W49 连发两条，6:57 与 20:12），迟到到下午的提醒也失去意义；report 在「今天 >= 本周最后工作日（同 ISO 周）且本周 sidecar 未生成」且**运行时刻在北京 13:00–23:00 报告窗口内**时跑（cron 延迟跨午夜可补跑、失败次日自动重试；窗口下界必须 >=13:00，见 Known Issues 的 2026-12-11 凌晨推送）。最后工作日可能是周四（周五放假）或调休的周六/周日。手动 `workflow_dispatch` 跳过门控；weekly_report 手动触发有 `push_dingtalk` 开关，仅重生不想打扰群时取消勾选。⚠️ 不要把推送改回 `workflow_run` 触发——门控跳过的 run 结论仍是 success，会每天误发兜底 @。⚠️ gate job 只装 `pyyaml`（reminder 另有 requests/dotenv），`schedule_gate.py` 的导入链（`src/__init__` → `holiday_helper` → `config`）**不能引入 pandas 等重依赖**——`src/__init__.py` 包级导出是惰性加载（PEP 562），勿改回顶层 import；本地有 pandas 测不出来，靠 `test_holiday_calendar.py` 的仅 pyyaml 子进程回归兜住

### 状态文件 (`state/`)

- `state/reminder_sent.json` — 钉钉提醒幂等标记（`isoWeek` / `lastWorkday` / `sentAt`）。**必须在仓库里**（不要加 `.gitignore`）：提醒 workflow 发送成功后由 `schedule_gate.py reminder --mark-sent` 写入并提交回 `main`，下次同周触发才能跳过。删掉它 = 当周可能再发一条
- 本地跑 `schedule_gate.py --mark-sent` 会在工作区留下同样的文件；本地验证后不需要保留，可自行删除（不要提交本地试跑产生的过期周标记）

### 核心模块 (`src/`)

- **week.py** — 周次计算单一来源：`monday_of(d)`（所在 ISO 周的周一）、`week_key(d)`（`"2026W50"`，与 `state/reminder_sent.json` 的 `isoWeek` 一致）、`report_artifact_date(ref)`（产物命名用的周五）。无第三方依赖，gate job 只装 pyyaml 也能导入
- **data_loader.py** — `load_timesheet()` 加载 CSV，`validate_data()` 校验必需列（成员、日期、工时 h）
- **preprocessor.py** — `preprocess_data(df, reference_date)` 标准化姓名、清理项目名、按 ISO 周划分周期类型（本周/下周/往期/未来），挂载员工配置。`filter_by_period(df, "本周")` 按周期过滤
- **analyzer.py** — `TimesheetAnalyzer(df)` 核心分析引擎。返回 `MemberAnalysis` 和 `ProjectAnalysis` dataclass。状态判定阈值：超负荷 >1.2x 标准工时，偏低 <0.7x。标准工时会根据节假日和请假自动调整
- **ai_analyzer.py** — Claude API 深度分析（4 维度 10 指标）。`generate_quick_scan()` 是纯本地规则计算，不调 API。`analyze()` 调用 Claude API 返回 `AIInsightResult`。模型/max_tokens/effort 在 `config/employees.yaml` 的 `defaults.ai_analysis` 配置（当前模型 `claude-sonnet-4-6`，由 `_load_ai_config()` 读取，**无 `CLAUDE_MODEL` 等环境变量覆盖**——升级模型改这一处即可，dataclass 默认值和 `.get()` 兜底值同步即可）。⚠️ **不要给 `messages.create()` 加回 `temperature`/`top_p`/`top_k`**——anthropic SDK 1.x 已移除这些参数（2026-08 曾因此 CI 连续两周静默失败）
- **notion_connector.py** — `NotionConnector` 封装 Notion API（2025-09-03 版本，使用 data_sources 端点）。`fetch_timesheet(start, end)` 返回与 CSV 格式一致的 DataFrame
- **github_sync.py** — `push_leave_to_github()` 把请假记录经 GitHub Contents API 直接 commit 到仓库 main 的 `config/employees.yaml`（安全写路径：GET 仓库最新内容 → `config.add_leave_to_yaml_text` 纯变换 → 带 sha PUT，冲突自动重拉重试一次，成功后回写本地文件）。解决 Streamlit Cloud 文件系统易失、周报 CI 看不到前端录入请假的问题。⚠️ 请假数据直接 commit main 是**设计行为**（产品数据），区别于代码改动必须走 feature branch + PR 的约定。⚠️ 前端提交按钮被连点会产生两条相同 leaves 记录 + 两个 commit（重复请假会双倍扣减标准工时、虚高达成率）——用户报请假后核对 `config/employees.yaml`，重复则删一条直接提交 main
- **visualizer.py** — matplotlib 图表生成，`create_visualizations()` 生成组合图，`create_single_chart()` 生成单图
- **report_generator.py** — `generate_markdown_report()` 生成 Markdown 报告，支持 next_week 和 ai_insights 可选参数

### 主题与样式

- `.streamlit/config.toml` — Streamlit 主题配置（indigo 主色、浅色背景、slate 文字色）
- `assets/app.css` — 自定义 metric 卡片、tab 栏、按钮、侧边栏等组件样式（约 450 行）；`app.py` 启动时 `read_text()` 注入 `<style>`，改样式只改这个文件
- `src/visualizer.py` 中 `COLORS` dict 和 `PALETTE` list — 图表统一调色板，所有图表颜色从此处引用

### 配置 (`config/`)

- `employees.yaml` — 员工列表（中英文名、类型、标准工时、入职日期 onboard_date、离职日期 offboard_date、请假记录）+ 全局默认值（阈值、AI 模型配置）+ 项目分类关键词
- `holidays.yaml` — 中国法定节假日，type: `holiday`（放假）或 `workday`（调休上班）。⚠️ **每年国务院发布次年放假安排后（通常 11 月）必须录入次年数据**——缺失时调休日被当普通周末、假日被当工作日，标准工时、AI 洞察、定时任务触发日会同时出错
- `__init__.py` — `get_employees_config()` / `get_holidays_config()` 加载 YAML

### 周期判定逻辑

基于 `reference_date` 的 ISO 周数：同 ISO 周 = 本周，ISO 周 +1 = 下周，更早 = 往期，更远 = 未来。周一是每周第一天。Notion 直连模式拉取 reference_date 所在周一到下周日共 14 天数据。

## Key Conventions

- 所有中文字段名与 Notion 数据库一致：`成员`、`日期`、`工时 h`、`MIH Projects 项目库`、`工作阶段`、`优先级`、`项目属性`
- 员工中英文名映射在 `preprocessor.py` 的 `_standardize_member_names()` 中处理
- 新增员工（2026-09-10 先例：杨星）：**没有前端入口**，唯一路径是在 `config/employees.yaml` 的 `employees` 列表按文件末尾模板追加一条（`name_cn` / `name_en` / `type` / `standard_hours` / `department` / `position` / `responsibilities` / `onboard_date`）。`name_en` 是 Notion 成员名 → 中文名的映射键（`preprocessor.py:_standardize_member_names` 小写去空格后匹配），**必须与 Notion 账号名完全一致**，Notion 账号本身是中文时 `name_en` 直接填中文即可。填 `onboard_date` 后入职周之前不会因零工时误标偏低。加人不需要改代码：前端「预生成报告」实时重算、重启即生效；md/sidecar/PDF/Gamma 静态产物需重生。请假登记 + 新增员工同属 yaml 配置数据，可放同一分支一个 PR 合并，**只向 main 推一次**（多次连推会触发云端脏挂载 ImportError）；合并后打开应用「🏖️ 请假登记」下拉框看到新人即部署完成
- 请假登记（Claude Code 手动路径）：不走前端时直接改 `config/employees.yaml` 该员工的 `leaves` 列表（`start` / `end` / `type` / 可选 `note`，单日请假 start=end），格式与前端 `add_leave_to_yaml_text` 写入的一致。⚠️ 验证请假扣减时注意 `analyzer.py:analyze_members` 的 `date_range` 取的是**本周实际有数据的最小/最大日期**，不是整周——构造测试数据只到周三、请假在周五，会看到请假天数 0、标准工时未扣，这是既有行为不是配置错误；真实周报只要周五有人填工时就会计入。快速验证：构造含请假日的 DataFrame 跑 `preprocess_data(df, date)` → `TimesheetAnalyzer(df).analyze_members()`，看 `leave_days` / `standard_hours`
- 员工离职：在 `config/employees.yaml` 给该员工加 `offboard_date: "YYYY-MM-DD"`（离职生效日，含；与 `onboard_date` 对称）。`preprocessor.py:_filter_departed_members` 按 **ISO 报告周** 粒度整周剔除其工时（含离职前几天），离职生效周及之后全链路（分析/图表/AI/sidecar/钉钉）不出现，离职前历史周不受影响。⚠️ 分析是**数据驱动**的（按 DataFrame 里实际有数据的成员，非 yaml 名单）——仅从 Notion 删人但工时记录仍在时，本周报告仍会拉到他并可能误标「📉 偏低」，必须靠 offboard_date 剔除。测试：`python test_offboard_filter.py`
- ⚠️ offboard 是**按名字匹配**剔除的，但离职后**删除 Notion 账号**会抹掉工时行的成员名（person `name=null`→「未知」，或 people 空数组→`""`/CSV 往返后 NaN→「未知」），此时名字匹配漏剔，会冒出幻影「未知/按需」成员。兜底在 `preprocessor.py:_filter_unidentified_members`（step 2.5，姓名标准化后）：丢弃 `成员_中文` 为 未知/空/NaN 的行并打印告警。语义安全——未映射的真实人名会原样透传，绝不会变「未知」。测试：`python test_unidentified_filter.py`
- Streamlit「预生成报告」模式是**实时从 CSV 重算**（`app.py:803-806` `preprocess_data`+`TimesheetAnalyzer`），不读 md/json。改预处理/分析逻辑后**前端重启即生效**；但 md/sidecar/PDF/Gamma 是静态产物，需 `auto_weekly_report.py` 重生才更新。前端表里若仍有旧数据，先分清看的是实时重算（重启 app）还是静态产物（重生）
- **研发项目剥离（AgeLens，W50 = 2026-12-07 起）**：`employees.yaml` 顶层 `rd_split`（`project_name` + 项目名关键词 `keywords: ["AgeLens"]`）+ 员工 `rd_split_from`。`preprocessor.py:_split_rd_rows`（step 6）把**配置了 `rd_split_from` 的成员**在生效周起、项目名含关键词的行移出部门 df，放进 `meta['rd_df']`；部门总工时/项目排名/四分类/达成率/图表/AI 原始条目都不含。**只剥离配置的人**（胡若玫、魏超）——聂鑫/张治宇/杨星的 AgeLens 工时仍算部门战略项目，所以部门里的 AgeLens 项目行≠项目全部投入。单独展示：`TimesheetAnalyzer(df, rd_df=meta['rd_df']).get_rd_summary(period)` → 周报执行摘要一行 + 项目投入总览页小节、前端项目分析 Tab 卡片、sidecar `weekStats.rdSplit`、钉钉一行、AI prompt「研发项目剥离」段 + system prompt「研发项目剥离规则」+ 员工档案 `rd_split_note`。⚠️ 新增 `TimesheetAnalyzer(...)` 调用点必须传 `rd_df`，否则剥离段静默消失（部门口径仍正确）
- **标准工时按周生效**：员工 `standard_hours` 是当前值，`standard_hours_history: [{before, hours}]` 让早于 `before` 所在 ISO 周的报告周用旧值（`preprocessor.py:resolve_standard_hours`，按行日期取值）——改标准工时**必须加 history**，否则前端回看往期周会按新值重算历史达成率。2026-12 先例：胡若玫 40→20、魏超 40→36（差额划归 AgeLens）
- 调岗离开部门统计（2026-12 先例：田继超调 AgeLens）复用 `offboard_date`，加 `offboard_label: "调岗·AgeLens"` 让侧边栏显示该文案而非「离职」。AI 员工档案 `employee_profiles` 会剔除分析周已离职/调岗的人（避免 AI 报其「无工时」）
- 离职判定共享函数 `app.py:_is_departed`（模块级，`offboard_date <= date.today()` 即离职，独立于报告周）：① 侧边栏「员工配置预览」——离职员工类型显示「离职」、整行置灰、稳定排序到表末（在职原顺序不变）；② 请假登记表单（独立页 + Tab 7）——离职员工从「员工姓名」和「查看已有请假记录」两个下拉框中剔除，不可再登记请假。给员工加 `offboard_date` 后这两处与周报剔除（`_filter_departed_members`）同时生效
- API Token 通过 Streamlit secrets (`st.secrets`) 或环境变量 (`os.getenv`) 读取，优先 secrets
- `@st.cache_data` 用于缓存数据加载，Notion 直连 TTL=300 秒
- GitHub Actions 生成的报告提交到 `reports/` 目录，文件名格式 `timesheet_YYYYMMDD.csv` / `report_YYYYMMDD.md`
- `reference_date` in `app.py` is independent of the "预生成报告" CSV picker. When matching dated artifacts (e.g., `reports/report_YYYYMMDD.json` sidecar), match by ISO week not exact date — derive Monday-of-week from both sides.
- AI 深度分析的日历感知：`ai_analyzer.py:_build_work_calendar` 把本周逐日 `day_type`（工作日/调休工作日/法定假日/周末）、工作日数、全职标准工时、数据截至日 `as_of` 注入 user prompt，每条 raw_entry 也带 `day_type`；system prompt「日历与出勤判定规则」规定调休日上班不算加班、假日无工时不算缺勤、`as_of` 之后的日期不判出勤、工时高低以调整后 `standard_hours` 为准。请假 `leave_days` 只计工作日（`HolidayHelper.count_workdays`）
- 周报产物文件名**固定用本周周五的日期**，与实际运行日无关——周四跑出的是 `report_20260925.*`，但 CI commit 信息是运行日 `Weekly report 2026-09-24`，查找产物按 ISO 周而非 commit 日期。「周几」与「第几周」的统一来源是 `src/week.py`（`monday_of` / `week_key` / `report_artifact_date`），`auto_weekly_report` / `dingtalk_report_push` / `schedule_gate` / `app.py` / `preprocessor.py` 都从这里取；改命名规则只改 `src/week.py` 一处
- 节假日相关 AI 判定的已知表现（2026-09-24 验证）：成员在**尚未到来的法定假日**预填计划工时（如中秋 9/27 预填 8h），AI 会按规则判为「假日加班」——这是数据问题不是 bug，让本人改日期即可。门控跑在最后工作日 13:00，当天下午工时不在统计内，属既有口径
- AI 深度分析默认从 sidecar 复用,不调 Claude API。仅当用户在 Tab 6 勾选「🔁 强制重跑 AI 深度分析」时才重跑。新增/删除 `ai_insights` session_state 时同步处理 `ai_insights_source` 标签
- PPT/PDF 下载文件名固定为 `工时分析周报_数据平台部_YYYYMMDD.pdf`(Streamlit Tab 6 下载按钮 + 邮件附件),日期取 `reference_date` / `ref_date`
- `send_email(attachments=...)` 支持 `str` 或 `(path, display_name)` 元组;中文文件名走 RFC 2231 `filename*=utf-8''…` 头(已在 `auto_weekly_report.py:send_email` 内部封装)
- 未立项 / 临时指派 工时口径统一在 `src/report_pipeline.py:UNALIGNED_KEYWORDS = ("未立项", "临时指派")`，改这里会同步影响 sidecar `weekStats.unalignedHours` 和钉钉推送内容
- Sidecar `reports/report_YYYYMMDD.json` 的 `weekStats` 字段（weekNum / totalHours / projectCount / top3Projects / categories / unalignedHours / unalignedPct / nextWeek）由 `src/report_pipeline.py:_compute_week_stats` 生成，是 `dingtalk_report_push.py` 的稳定契约，删字段会触发兜底分支
- Sidecar 顶层 `degraded`（list[str]）是**失败降级清单**：`auto_weekly_report.py` 的 AI 深度分析 / Gamma / 邮件任一失败或跳过都 append 一条（如 `"AI 深度分析"`、`"Gamma PPT"`、`"邮件"`），`render_report_artifacts(degraded=...)` 写进 sidecar，钉钉正文据此加一行「⚠️ 本次降级: …」。邮件发生在 sidecar 落盘之后，由 `_merge_degraded_into_sidecar` 补写。空列表或字段缺失 = 全链路正常，钉钉不显示该行、不触发兜底。新增降级分支时记得同时 append，否则失败仍会静默（历史踩坑见 Known Issues 的 AI/Gamma 静默失败）
- `weekStats.categories` 是按 `项目属性` 的四分类（顺序固定 `战略项目 / 付费项目 / 售前项目 / 支持/运营项目`，见 `report_pipeline.py:CATEGORY_ORDER`），每类含 `hours` + `top1{name,hours}`；不属于这 4 类的项目计入 totalHours 但不进 categories（四类之和可能 < 总工时）。`weekStats.nextWeek` = 下周 `{totalHours, projectCount}`，来自 `next_week_summary`，缺失时为 null。`weekStats.rdSplit` = `{projectName, totalHours, members:[{name,hours}]}` 剥离出部门统计的研发项目工时（可选，无剥离时 null，钉钉缺失/0 时不显示、不触发兜底）。`未立项/临时指派`(unalignedHours) 与 categories **不去重**——它当前归在「支持/运营项目」属性下，会被同时计入。钉钉推送 `categories`/`nextWeek` 缺失时回退到 Top3 段落、省略下周段（不触发 @胡若玫 兜底）

## Environment Variables

All read via `os.getenv()` (Streamlit also accepts `st.secrets`):

- `NOTION_API_TOKEN` — required for Notion API
- `GITHUB_TOKEN` — fine-grained PAT（仅本仓库 Contents 读写权限），前端请假登记同步到仓库 main 用；missing → 仅写本地 yaml 并提示（云端环境重启会丢）。需配到 **Streamlit Cloud Secrets**（周报 CI 不需要它，CI 用 Actions 自带 token）。可选 `GITHUB_REPO` 覆盖默认仓库 `ruomeihu/timesheet_analyzer`
- `ANTHROPIC_API_KEY` — Claude AI deep analysis; missing → graceful skip
- `MAIL_SENDER` — 126 邮箱授权码 (not login password); missing → email skipped
- `GAMMA_API_KEY` — Gamma Pro+ key for online PPT; missing → skip with warning
- `DINGTALK_WEBHOOK` / `DINGTALK_SECRET` — 钉钉群机器人 webhook URL + 加签密钥；任一缺失 → `dingtalk_reminder.py` / `dingtalk_report_push.py` 抛 ValueError

All of the above must also live in GitHub Actions secrets for the weekly CI workflows to use them.

## When Making Changes

- Always read existing code before modifying — understand the context first
- Show me a brief plan before writing code, wait for confirmation
- Use `git diff` to show me what you changed after each file modification
- Run a quick smoke test if applicable (e.g., `streamlit run app.py` to verify UI loads)
- For new external API integrations: verify in this order — (1) env-var-missing path returns None gracefully, (2) minimal isolated call (e.g. `python -c "from src.X import fn; fn(minimal_input)"`), (3) full pipeline e2e
- Make small, focused commits — one logical change per commit
- Use Conventional Commits prefixes: feat: / fix: / chore: / docs: / refactor:

## Important: Never Commit
- `.env` file (contains API keys)
- Any hardcoded API keys, tokens, or passwords in code
- Files matching patterns in `.gitignore`

## Branch Workflow
- Never commit directly to main
- Create feature branch: `git checkout -b feat/xxx` or `fix/xxx`
- Make changes, commit, push, create PR on GitHub
- Self-review the PR before merging

## Known Issues / Tech Debt

- ⚠️ **定时 gate 崩溃 4 周无人察觉**（2026-10-23 踩坑）：`e96827c` 引入 schedule_gate 后，gate job 因 `src/__init__` 连带 import pandas 而 `ModuleNotFoundError`，9/25–10/23 每天失败，周报/AI/邮件/钉钉提醒与推送全停（W40–W43 sidecar 缺失）。当天验证用的是手动触发（跳过门控）所以没暴露。已修：惰性导出 + 回归测试 + gate 失败钉钉告警。教训：**改定时 workflow 后必须看一次真实 `schedule` 触发的 run**（`gh run list --workflow weekly_report.yml --event schedule`），手动触发不等价
- ⚠️ **周报会因 schedule 延迟在凌晨推送整群**（2026-12-11 W50 踩坑）：cron `0 5 * * *`（北京 13:00）的 run 被 GitHub 推迟 **15.4 小时**，落在北京 12-11 04:24。report 门控当时**没有任何时间窗**，只看「今天 >= 本周最后工作日且 sidecar 未生成」，于是放行——生成、发邮件、推钉钉完整版全做了，群里 04:30 收到周报。附带两个后果：① 产物缺当天全部工时（报告自述「数据截至周四」，周五整体缺失），而 sidecar 一落盘后续 run 全跳过，该周永久停在残数据上；② 同批 8 个周里有多达 5 次是在凌晨/深夜到达。已修：`schedule_gate.REPORT_WINDOW = 13:00–23:00` + `now` 为空时跳过校验（保持 `--date` 手查兼容）。下界**必须 >= 13:00**——「今天 == 最后工作日」条件从北京 08:00 就成立，下界更低会放行周五上午的 run，照样出缺当天工时的残报告；上界 23:00 而非 22:00，是因为实测有 4 次到达落在 21:44–22:34，22:00 会把它们推到次日。两个 cron 同时挪到非整点（`17 5 * * *` / `17 0 * * *`），但**非整点降延迟只是社区经验、不是 GitHub 承诺**，真正兜住的是窗口。回归：`test_holiday_calendar.py::test_gate_report_window`（复现 04:24 必须 False）
- ⚠️ **钉钉提醒长期漏发是静默的**（2026-12-11 审计）：近 30 次 reminder run 只有 4 次落在当时的 05:00–12:00 窗口内，其余静默跳过且 workflow 仍 success，无人察觉。已把上界放宽到 14:00（实测多数到达在 12:58–15:43）。⚠️ 仍无「整周都没发出去」的告警——若继续漏发，需要加兜底（与 AI/Gamma 静默失败同类问题）
- ⚠️ **钉钉提醒会因 schedule 延迟重复发送**（2026-12-04 W49 踩坑）：cron `0 0 * * *`（北京 08:00）延迟 12–23h，12/3 的 run 落到北京 12/4 早上、12/4 的 run 落到当晚，门控只看「今天是不是最后工作日」导致各发一条。已修：`state/reminder_sent.json` 幂等标记（workflow 发送成功后提交，`concurrency: dingtalk-reminder` 串行化）+ 北京时间窗（现 05:00–14:00）。⚠️ 标记文件在仓库里（不写 .gitignore），删掉它或在 CI 里推不上去都会让提醒重复；若标记提交失败 workflow 会报错（刻意设置，避免静默重发）。⚠️ 截至 2026-12-11，`origin/main` 上仍没有 `state/` 目录——幂等标记从未真正落过仓库（12-08 起没有一次提醒真的发出去，所以没触发写入），下次提醒成功后才会第一次出现
- ⚠️ **AI 深度分析失败是静默的**（2026-09-04 踩坑）：`analyze()` 抛异常时 `auto_weekly_report.py` 优雅跳过，CI 仍显示 success，唯一可见症状是 sidecar `aiInsights: null` 和钉钉/报告缺 AI 段落——曾因 anthropic SDK 1.0 移除 `temperature` 而连续两周无人察觉。排查入口：`gh run view <id> --log | grep "AI 分析失败"`。预防：`requirements.txt` 依赖必须设上界（现 `anthropic>=1,<2`），CI 每周装最新版，无上界=每周裸奔大版本
- ⚠️ **Streamlit Cloud 脏挂载 ImportError**（2026-06-11 踩坑）：连续多次 push main（如请假同步 + 还原 + 合并在几分钟内连发）会触发多次增量部署互相踩踏，云端挂载可能留下「部分文件新、部分文件旧」的混合状态——典型症状是莫名 `ImportError: cannot import name ...`（traceback 显示新代码行号、却找不到同仓库另一文件里的新名字），而 git 仓库本身完全正确。**再推空 commit 重部署无效，唯一修法：share.streamlit.io → 应用 ⋮ → Reboot app**。注意：现在每次前端请假提交都会产生一个 main commit 并触发云端重部署（活跃会话约 30-60s 后被重启、session_state 清空，属设计内接受的代价），所以这个坑将来可能复现，见 ImportError 先 Reboot 不用慌
- ⚠️ **Gamma 失败是静默的**（2026-11-20 踩坑）：`generate_presentation` 400/超时返回 None，CI 仍 success，唯一症状是钉钉兜底告警 @胡若玫、邮件无 PDF、Streamlit Tab 6 无 PPT。排查入口：`gh run view <id> --log | grep -A1 "Gamma 创建任务失败"`（下一行 `Gamma 响应:` 会给出被拒字段）。只读探测参数：`GET /v1.0/folders`、`GET /v1.0/themes`
- [ ] **历史周产物有已知缺口**（2026-12-08 审计）：`reports/` 里 20260515→20261204 共 30 个 sidecar 周没有整周缺失，但 `weekStats` 结构不全的是 **20260515 / 20260522**（四分类等字段是后加的），`aiInsights` 为 null 的是 **20260619 / 20260626 / 20260821 / 20260828**（对应 AI 静默失败期）。补跑用 `python auto_weekly_report.py --output-dir ./reports --week-offset -N`（不带 `--email`），已确认不影响历史 md/PDF，只是补齐字段。W48/W49 齐全无需补
- [ ] Webhook notifications are coded but disabled (planned activation in Phase 3). Email is active via 126 SMTP (smtp.126.com:465 SSL) using `MAIL_SENDER` env var
- [ ] CI `git add reports/` commits the Gamma PDF every week (~4 MB/week, ~200 MB/year). Consider git LFS or `.gitignore reports/*.pdf` (would break Streamlit Cloud's PDF download button)

## Gamma Integration

`auto_weekly_report.py` calls Gamma Generate API (via `src/gamma_client.py`) to turn the Markdown report into an online presentation. Sidecar `reports/report_YYYYMMDD.json` stores `gammaUrl` / `exportUrl` (so `app.py` Tab 6 can embed the deck via iframe) plus `aiInsights` / `aiInsightsGeneratedAt` (serialized `AIInsightResult` — Streamlit loads it on data load to skip the Claude API call). Requires `GAMMA_API_KEY` env var (Gamma Pro+); falls back to skip with a warning if missing.

`AIInsightResult` (de)serialization helpers live in `src/ai_analyzer.py`: `serialize_ai_insights()` / `deserialize_ai_insights()`. Pipeline-side wiring: `src/report_pipeline.py:render_report_artifacts` writes the field; `app.py` (data-load block) and the Tab 6 regen path read it.

Gamma API quirks: folder 用单值 `folderId`（ID 带 `fo_` 前缀，取自 `GET /v1.0/folders`）——旧的数组 `folderIds` 已被 Gamma 移除，传了直接 400（2026-11-20 W47 踩坑），`themeId` lowercase `d`, generation is async with polling at `GET /v1.0/generations/{id}`, embed URL = `gammaUrl.replace("/docs/", "/embed/")`.
