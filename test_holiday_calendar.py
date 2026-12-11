#!/usr/bin/env python3
"""
节假日日历 + 定时任务门控测试。

依赖 config/holidays.yaml 中 2026 年：
  - 9/20（周日）国庆调休上班
  - 9/25-9/27 中秋放假
  - 10/1-10/7 国庆放假，10/10（周六）调休上班

测试范围：
  - HolidayHelper：get_day_type / get_week_calendar / get_last_workday_of_week / count_workdays
  - 请假天数只计工作日（get_employee_leaves）
  - schedule_gate.should_run：reminder / report 两种判定
  - schedule_gate 在仅装 pyyaml 的 CI gate 环境下可运行

使用方法：
  python test_holiday_calendar.py
"""

import os
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

import src.preprocessor as preprocessor
from schedule_gate import should_run
from src.holiday_helper import get_helper


def test_day_type():
    h = get_helper()
    assert h.get_day_type(date(2026, 9, 20)) == "调休工作日"
    assert h.get_day_type(date(2026, 9, 25)) == "法定假日"
    assert h.get_day_type(date(2026, 9, 19)) == "周末"
    assert h.get_day_type(date(2026, 9, 24)) == "工作日"
    print("✅ get_day_type")


def test_week_calendar():
    cal = get_helper().get_week_calendar(date(2026, 9, 17))
    assert [d["date"] for d in cal][0] == "2026-09-14" and len(cal) == 7
    sunday = cal[6]
    assert sunday["date"] == "2026-09-20" and sunday["day_type"] == "调休工作日"
    assert sunday["weekday"] == "周日" and sunday["name"] == "国庆调休"
    print("✅ get_week_calendar（9/20 调休工作日）")


def test_last_workday_of_week():
    h = get_helper()
    cases = {
        date(2026, 9, 24): date(2026, 9, 24),   # 中秋周：周四
        date(2026, 9, 18): date(2026, 9, 20),   # 调休周：周日
        date(2026, 9, 30): date(2026, 9, 30),   # 国庆前：周三
        date(2026, 10, 8): date(2026, 10, 10),  # 国庆后：调休周六
        date(2026, 9, 11): date(2026, 9, 11),   # 普通周：周五
    }
    for d, expected in cases.items():
        got = h.get_last_workday_of_week(d)
        assert got == expected, f"{d}: 期望 {expected}，实际 {got}"
    print("✅ get_last_workday_of_week")


def test_leave_counts_workdays_only():
    cfg = {"employees": [{"name_cn": "测试", "leaves": [
        {"start": "2026-09-24", "end": "2026-09-28", "type": "年假"}]}]}
    with patch.object(preprocessor, "get_employees_config", return_value=cfg):
        this_week = preprocessor.get_employee_leaves("测试", date(2026, 9, 21), date(2026, 9, 27))
        whole = preprocessor.get_employee_leaves("测试", date(2026, 9, 21), date(2026, 10, 4))
    assert this_week[0]["days"] == 1, this_week   # 仅 9/24
    assert whole[0]["days"] == 2, whole           # 9/24 + 9/28
    print("✅ 请假只计工作日（9/24-9/28 → 2 天）")


def test_gate_reminder():
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        gate = lambda d: should_run("reminder", d, state_dir=state)[0]
        assert gate(date(2026, 9, 24)) is True
        assert gate(date(2026, 9, 25)) is False   # 中秋
        assert gate(date(2026, 9, 18)) is False   # 调休周周五不是最后工作日
        assert gate(date(2026, 9, 20)) is True
        assert gate(date(2026, 10, 10)) is True   # 调休周六

    print("✅ schedule_gate reminder")


def test_gate_reminder_window_and_marker():
    """提醒发送时间窗 + 「本周已提醒」幂等标记（2026-12-04 W49 重复发送回归）。"""
    from schedule_gate import reminder_state_path

    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        d = date(2026, 12, 4)  # W49 周五，最后工作日
        bj = ZoneInfo("Asia/Shanghai")
        ok = datetime(2026, 12, 4, 6, 57, tzinfo=bj)
        late = datetime(2026, 12, 4, 20, 11, tzinfo=bj)

        # 时间窗：05:00–14:00 内发，迟到到晚上跳过
        assert should_run("reminder", d, now=ok, state_dir=state)[0] is True
        assert should_run("reminder", d, now=late, state_dir=state)[0] is False
        assert should_run("reminder", d, now=datetime(2026, 12, 4, 4, 59, tzinfo=bj), state_dir=state)[0] is False
        assert should_run("reminder", d, now=datetime(2026, 12, 4, 12, 0, tzinfo=bj), state_dir=state)[0] is True
        assert should_run("reminder", d, now=datetime(2026, 12, 4, 13, 59, tzinfo=bj), state_dir=state)[0] is True
        assert should_run("reminder", d, now=datetime(2026, 12, 4, 14, 1, tzinfo=bj), state_dir=state)[0] is False

        # 幂等标记：本周已发过 → 同日再跑（哪怕在窗口内）也跳过
        marker = reminder_state_path(state)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('{"isoWeek": "2026W49"}', encoding="utf-8")
        assert should_run("reminder", d, now=ok, state_dir=state)[0] is False
        # 标记按 ISO 周隔离：下一周不受影响
        assert should_run("reminder", date(2026, 12, 11), now=ok.replace(day=11), state_dir=state)[0] is True
        # 单文件覆盖写：--mark-sent 后同周跳过、下一周恢复
        marker.write_text("损坏内容", encoding="utf-8")
        assert should_run("reminder", d, now=ok, state_dir=state)[0] is True

    print("✅ reminder 时间窗 + 幂等标记")


def test_gate_report():
    with tempfile.TemporaryDirectory() as tmp:
        reports = Path(tmp)
        assert should_run("report", date(2026, 9, 23), reports)[0] is False  # 早于最后工作日
        assert should_run("report", date(2026, 9, 24), reports)[0] is True
        assert should_run("report", date(2026, 9, 25), reports)[0] is True   # cron 延迟跨午夜补跑
        (reports / "report_20260925.json").write_text("{}")                  # 本周 sidecar 用周五命名
        assert should_run("report", date(2026, 9, 24), reports)[0] is False  # 已生成则跳过
        assert should_run("report", date(2026, 9, 26), reports)[0] is False
    print("✅ schedule_gate report")


def test_gate_report_window():
    """报告发送时间窗：挡住延迟到凌晨/上午的 run（2026-12-11 W50 凌晨 4:24 推送回归）。

    事故事实：cron 北京 13:17 的 run 被 GitHub 推迟 15.4h，落在 12-11 04:24。
    旧门控只看「今天 >= 最后工作日 + sidecar 不存在」，于是放行，推送整群，
    且产物缺当天全部工时（报告自述「数据截至周四」）。
    """
    with tempfile.TemporaryDirectory() as tmp:
        reports = Path(tmp)
        bj = ZoneInfo("Asia/Shanghai")
        d = date(2026, 9, 24)  # W39 周四，本周最后工作日（9/25 起中秋放假）

        def run_at(h, m, day=d):
            return should_run("report", day, reports, now=datetime(day.year, day.month, day.day, h, m, tzinfo=bj))[0]

        # 窗口 13:00–23:00
        assert run_at(4, 24) is False   # 事故复现：凌晨到达
        assert run_at(8, 0) is False    # 周五上午同样会生成缺当天工时的残报告
        assert run_at(12, 59) is False
        assert run_at(13, 0) is True
        assert run_at(13, 38) is True
        assert run_at(22, 34) is True   # 实测常见延迟带，不能拦
        assert run_at(23, 0) is True
        assert run_at(23, 30) is False

        # now 省略时不做窗口校验（向后兼容 --date 手查 / 既有调用）
        assert should_run("report", d, reports)[0] is True

        # 已生成优先于窗口：周末上午补跑也跳过
        (reports / "report_20260925.json").write_text("{}")
        assert should_run("report", d, reports)[0] is False
        assert run_at(14, 0) is False
    print("✅ schedule_gate report 时间窗")


# 模拟 CI gate job 的环境：除标准库外只装了 pyyaml（2026-09 曾因 src/__init__ 拉起 pandas 而连续 4 周崩溃）
_GATE_ONLY_DEPS = r'''
import importlib.abc, runpy, sys
ALLOWED = set(sys.stdlib_module_names) | {"yaml", "_yaml", "src", "config"}

class _OnlyGateDeps(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        top = name.split(".")[0]
        if top not in ALLOWED and not top.startswith("_sysconfigdata"):
            raise ModuleNotFoundError(f"No module named {name!r} (CI gate 仅安装 pyyaml)")
        return None

sys.meta_path.insert(0, _OnlyGateDeps())
sys.argv = ["schedule_gate.py"] + sys.argv[1:]
runpy.run_path("schedule_gate.py", run_name="__main__")
'''


def test_gate_cli_at_flag():
    """CLI：--date 单独用跳过时间窗（只查日期/节假日），--date + --at 才模拟时刻。

    ⚠️ 用「未来的周五」而不是固定日期：CLI 读的是仓库真实 reports/，
    选中的周一旦已有 sidecar（如已提交的 report_20261211.json），
    「已生成则跳过」会先于窗口判定命中，断言跟仓库内容耦合。
    """
    from src.week import monday_of, report_artifact_date

    future_friday = report_artifact_date(monday_of(date.today()) + timedelta(weeks=52))
    d = future_friday.isoformat()
    assert not (ROOT / "reports" / f"report_{future_friday:%Y%m%d}.json").exists()

    def run(*args):
        return subprocess.run(
            [sys.executable, "schedule_gate.py", *args],
            cwd=ROOT, capture_output=True, text=True,
            env={k: v for k, v in os.environ.items() if k != "GITHUB_OUTPUT"},
        )

    # 只给日期 → 不看窗口，无 sidecar → 放行
    r = run("report", "--date", d)
    assert r.returncode == 0 and "✅" in r.stdout, r.stdout + r.stderr
    # 模拟凌晨 → 被窗口拦下（复现 2026-12-11 W50 事故）
    r = run("report", "--date", d, "--at", "04:24")
    assert r.returncode == 0 and "不在报告窗口" in r.stdout, r.stdout + r.stderr
    # 模拟窗口内 → 放行
    r = run("report", "--date", d, "--at", "13:38")
    assert r.returncode == 0 and "✅" in r.stdout, r.stdout + r.stderr
    # --at 单独用应报错
    r = run("report", "--at", "10:00")
    assert r.returncode != 0
    print("✅ schedule_gate CLI --at")


def test_gate_runs_with_only_pyyaml():
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_OUTPUT"}
    for task in ("reminder", "report"):
        r = subprocess.run(
            [sys.executable, "-c", _GATE_ONLY_DEPS, task, "--date", "2026-10-23"],
            cwd=ROOT, env=env, capture_output=True, text=True,
        )
        assert r.returncode == 0, f"schedule_gate {task} 在仅 pyyaml 环境下崩溃:\n{r.stderr}"
    print("✅ schedule_gate 仅依赖 pyyaml（CI gate 环境）")


if __name__ == "__main__":
    test_day_type()
    test_week_calendar()
    test_last_workday_of_week()
    test_leave_counts_workdays_only()
    test_gate_reminder()
    test_gate_reminder_window_and_marker()
    test_gate_report()
    test_gate_report_window()
    test_gate_cli_at_flag()
    test_gate_runs_with_only_pyyaml()
    print("\n全部通过")
