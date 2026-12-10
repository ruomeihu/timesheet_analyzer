# TODO — 工程改进待办

> 来源：2026-12-08 仓库整体 review。业务功能本身没问题，这些是结构/防线层面的改进。
> 每条都写了「改法 + 验收」，下次开工不必重新调研。完成一条就在标题前打 `[x]`。

## P0 — 低成本、高杠杆，先做这三件

### [x] 1. 给 PR 加 CI，让测试真正被执行

**问题**：9 个 `test_*.py` 都是手写脚本 + assert + print，没有 pytest，PR 上 `gh pr checks` 返回 "no checks reported"。测试只在「我记得跑」的时候跑。AI/Gamma/gate 三次静默失败，没有一次是被测试拦下的。

**改法**：
1. 新建 `.github/workflows/tests.yml`，触发 `pull_request` + `push` 到 `main`
2. `pip install -r requirements.txt pytest`，然后 `pytest -q`
3. 现有测试大多是函数形式，补 `test_` 前缀即可被 pytest 收集；`test_notion_connection.py` 需要真实 token，用 `pytest.mark.skipif` 跳过

**验收**：开一个 draft PR 能看到 check 跑起来；故意改坏一条断言，check 变红。

**预估**：1–2 小时。

### [x] 2. 周次计算与「周五命名」收敛到单一模块

**问题**：同一条规则散在 6+ 处，靠文档约束代码：
- 周五命名：`auto_weekly_report.get_week_dates` / `dingtalk_report_push.get_reference_date` / `schedule_gate.sidecar_path_for`（CLAUDE.md 自己写着「改命名规则必须三处同改」）
- 周一大：`monday = d - timedelta(days=d.weekday())` 出现在 `app.py` 4 处、`dingtalk_report_push.py`、`preprocessor.py`

**改法**：新建 `src/week.py`，只放三个函数：
```python
def monday_of(d: date) -> date            # 所在 ISO 周的周一
def week_key(d: date) -> str              # "2026W50"
def report_artifact_date(ref: date) -> date   # 本周周五（产物命名用）
```
逐个替换调用点，然后删掉 CLAUDE.md 里那几处「三处同改」的警告。

**验收**：`test_holiday_calendar.py` / `test_rd_split.py` / `test_dingtalk_report_push.py` 全绿；`grep -rn "timedelta(days=4)"` 只剩 `src/week.py`。

**预估**：半天。

### [x] 3. CSS 抽出 + 失败降级可见

**(a) CSS 抽文件**：`app.py` 前 567 行里约 450 行是内嵌 CSS 字符串 → 移到 `assets/app.css`，`app.py` 里 `Path(...).read_text()` 注入。纯搬移，零逻辑风险。

**(b) 降级清单**：`auto_weekly_report.py` 里加 `degraded: list[str]`，AI / Gamma / 邮件 / 钉钉推送每个降级分支都 `append` 一条；结束时非空则
- 钉钉推送正文带一行「⚠️ 本次降级：AI 深度分析 / Gamma PPT」
- sidecar 记 `degraded` 字段

**验收**：本地跑 `python auto_weekly_report.py --output-dir /tmp/wk`（不带 `--email`），人为制造 AI 失败，确认降级行出现在输出与 sidecar 里。

**预估**：半天。

## P0 合并后的验证（下次开工第一件事）

- [ ] 看一次**真实 `schedule` 触发**的 `weekly_report.yml` run（不是 `workflow_dispatch`）：
  ```
  gh run list --workflow weekly_report.yml --event schedule
  gh run view <id> --log | head -50
  ```
  重点：gate job 能导入 `src/week`（经 `schedule_gate` → `src.holiday_helper`），sidecar 仍按本周周五命名、`degraded` 字段落盘。历史上 gate 崩过 4 周没人发现（`e96827c`），手动触发不等价
- [ ] 下一次定时周报的钉钉推送里，确认没有意外的「本次降级」行（全链路正常时应为空）

## P1 — 结构性改进，需要一次专门的 PR

### [ ] 4. `app.py` 拆包（2112 行 / 9 个函数）

**问题**：sidebar、8 个 tab、三种数据源分支全在模块顶层平铺，执行顺序靠行号隐式约定；没有函数边界 = 没有可被测试调用的单元。

**改法**：每个 tab 变成 `render_tab_xxx(df, meta, ...)`，放进 `ui/` 包（`ui/person.py`、`ui/project.py`、`ui/leave.py`、`ui/ai.py`…）；`app.py` 只留 router：读 session_state → 选模式 → 调 render。建议分 2–3 个 PR 逐步搬，先搬请假页（已有函数边界，最容易）再搬 tab。

**验收**：`streamlit run app.py` 8 个 tab 全部正常；AppTest 无异常；`app.py` 降到 300 行以内。

**预估**：1–2 天。

### [ ] 5. 四分类单一来源

**问题**：`report_pipeline.CATEGORY_ORDER` + `dingtalk_report_push` 里另有一份 emoji 标签映射 + AI prompt 里第三份口径描述。

**改法**：`src/categories.py` 放 `CATEGORY_ORDER` 与 `CATEGORY_LABELS`，`report_pipeline` 与 `dingtalk_report_push` 都从这里取；AI prompt 里保留自然语言，但注明引用同一份定义。

**验收**：`test_dingtalk_report_push.py` 绿；grep 只剩一处四类顺序定义。

**预估**：半天。

## P2 — 待你拍板 / 不着急

### [ ] 6. `reports/` 与 PDF 出 git（需产品决策）

现状 127MB，每周约 4MB PDF 进 git。**取舍**：PDF 只做邮件附件、不入库，会让前端「历史周 PDF 下载」失效。确认后可只改 CI 的 `git add` 范围。注意 `*.png` 已在 `.gitignore` 但本地仍有 6 张，规则与实际产物不一致，顺手对齐。

### [ ] 7. 中文字段列名常量（低优先）

`df['工时 h']` / `df['成员_中文']` 在 14 个模块裸传。不建议全量 dataclass 化（单人维护不划算），只在 `src/schema.py` 定义列名常量，让 grep 能找全即可。

### [ ] 8. `_is_departed` 的时区确认

`app.py:607` 用 `date.today()`，Streamlit Cloud 容器一般是 UTC，北京时间早 8 点前可能晚一天判定离职。用 `reference_date` 判定是刻意设计（独立于报告周，不要改），只需确认时区影响是否可接受。

## 已记录的已知缺口（不属于重构，等有空补）

- `reports/` 历史周：`weekStats` 不全的是 **20260515 / 20260522**；`aiInsights` 为空的是 **20260619 / 20260626 / 20260821 / 20260828**。补跑 `python auto_weekly_report.py --output-dir ./reports --week-offset -N`（不带 `--email`）。详见 CLAUDE.md 的 Known Issues。

## 待你处理的小事

- [ ] 本地 `state/` 两个验证遗留文件（`reminder_2026W49.json`、`reminder_sent.json`）可删
- [x] `AGENTS.md` 已改为指向 CLAUDE.md 的指针，已入库（2026-12-09）
