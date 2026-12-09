"""周次与「周五命名」的单一来源。

同一条规则曾散在 auto_weekly_report / dingtalk_report_push / schedule_gate /
app.py / preprocessor.py 多处，靠文档约束「改命名规则必须三处同改」。
之后新增/修改周相关计算，一律从这里取。

⚠️ 本模块不能引入 pandas 等重依赖：schedule_gate.py 在只装 pyyaml 的
CI gate job 里导入它（经 src 包），重依赖会让 gate 崩溃。
"""

import datetime as _dt
from datetime import date


def monday_of(d: date) -> date:
    """d 所在 ISO 周的周一。"""
    return d - _dt.timedelta(days=d.weekday())


def week_key(d: date) -> str:
    """ISO 周标识，形如 "2026W50"（与 state/reminder_sent.json 的 isoWeek 一致）。"""
    iso_year, iso_week, _ = d.isocalendar()
    return f"{iso_year}W{iso_week:02d}"


def report_artifact_date(ref: date) -> date:
    """周报产物命名日期 = ref 所在周的周五。

    报告文件名（CSV / md / PDF / sidecar）固定用这个日期，与实际运行日无关：
    周四跑出的也是周五日期。门控靠它判断「本周产物是否已生成」。
    """
    return monday_of(ref) + _dt.timedelta(days=4)
