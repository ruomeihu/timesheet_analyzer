# === 定时任务节假日门控 ===
# 目标: GitHub cron 每天触发, 由本脚本判断「今天该不该跑」, 让周报/提醒跟随
#       「本周最后一个工作日」(考虑法定节假日与调休), 而不是写死周五。
# 用法: python schedule_gate.py reminder|report [--date YYYY-MM-DD]
#       python schedule_gate.py reminder --mark-sent   # 发送成功后记录「本周已提醒」
# 输出: 打印判定原因; 在 GitHub Actions 中写 should_run=true/false 到 $GITHUB_OUTPUT

import argparse
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

from src.holiday_helper import get_helper
from src.week import report_artifact_date, week_key

REPORTS_DIR = ROOT / "reports"
STATE_DIR = ROOT / "state"
BEIJING = ZoneInfo("Asia/Shanghai")

# 提醒只在北京时间这个窗口内发送。cron 是 UTC 00:17（北京 08:17），GitHub schedule
# 会偶发延迟十几小时，迟到到下午才跑的 run 发「中午 12:00 前」的提醒已无意义。
# 上界 14:00：实测多数 run 落在 12:58–15:43，12:00 太窄会把本该送达的提醒静默吃掉。
REMINDER_WINDOW = (time(5, 0), time(14, 0))

# 周报只在「本周最后工作日的 13:00 之后」发送。cron 是 UTC 05:17（北京 13:17），
# GitHub schedule 实测延迟 +0.6h ~ +23.4h，曾把一次周五的生成推到北京 04:24
# （2026-12-11 W50），凌晨推送整群 + 产物缺当天全部工时。
# 下界必须 >= 13:00：门控的「今天 == 最后工作日」条件从北京 08:00 就成立，
# 下界更低会放行周五上午的 run，照样生成缺当天工时的残报告。
# 上界 23:00 而不是 22:00：近 14 次真实到达有 4 次落在 21:44–22:34，
# 22:00 会把这批正常送达的 run 推到次日。
REPORT_WINDOW = (time(13, 0), time(23, 0))


def sidecar_path_for(d: date) -> Path:
    """本周 sidecar 路径（文件名固定用本周周五，取自 src.week）。"""
    return REPORTS_DIR / f"report_{report_artifact_date(d).strftime('%Y%m%d')}.json"


def iso_week_key(d: date) -> str:
    """保留本模块内的短名，实现统一走 src.week.week_key。"""
    return week_key(d)


def reminder_state_path(state_dir: Path = STATE_DIR) -> Path:
    """提醒发送状态（单文件，每次覆盖写，不会随周数累积）。由 --mark-sent 写入。"""
    return state_dir / "reminder_sent.json"


def reminder_already_sent(d: date, state_dir: Path = STATE_DIR) -> bool:
    """本周是否已发过提醒（读 state/reminder_sent.json 的 isoWeek）。"""
    path = reminder_state_path(state_dir)
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("isoWeek") == iso_week_key(d)
    except (OSError, ValueError):
        return False  # 无文件 / 内容损坏 → 视为未发过


def should_run(
    task: str,
    today: date,
    reports_dir: Path = REPORTS_DIR,
    now: datetime | None = None,
    state_dir: Path = STATE_DIR,
) -> tuple:
    """返回 (bool, 原因)。

    reminder: 今天 == 本周最后工作日, 且本周尚未提醒过, 且运行时刻在北京 05:00–14:00 窗口内
              —— 防止 GitHub schedule 延迟跨午夜后, 两个 cron 日的 run 落在同一个北京日期
              各发一条（2026-12-04 W49 踩坑）
    report:   今天 >= 本周最后工作日 (同一 ISO 周内) 且本周 sidecar 尚未生成, 且运行时刻
              在北京 13:00–23:00 窗口内 —— cron 延迟跨过午夜也能补跑, 已生成则跳过,
              失败则次日自动重试; 窗口挡住延迟到凌晨/上午的 run, 否则会推送整群
              并生成缺当天工时的残报告（2026-12-11 W50 踩坑）

    now: 传入时额外校验发送时间窗（CLI / CI 传真实时刻；单元测试可省略）
    """
    last_workday = get_helper().get_last_workday_of_week(today)
    if last_workday is None:
        return False, f"{today} 所在周没有工作日（整周放假），跳过"

    if task == "reminder":
        if today != last_workday:
            return False, f"{today} 不是本周最后工作日（{last_workday}），跳过"
        if reminder_already_sent(today, state_dir):
            return False, f"本周（{iso_week_key(today)}）已提醒过，跳过"
        if now is not None:
            start, end = REMINDER_WINDOW
            if not (start <= now.time() <= end):
                return False, (
                    f"运行时刻 {now.strftime('%H:%M')} 不在提醒窗口 "
                    f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}（北京时间）内，跳过"
                )
        return True, f"{today} 是本周最后工作日，发送提醒"

    if task == "report":
        if today < last_workday:
            return False, f"{today} 早于本周最后工作日（{last_workday}），跳过"
        sidecar = reports_dir / sidecar_path_for(today).name
        if sidecar.exists():
            return False, f"本周周报已生成（{sidecar.name}），跳过"
        if now is not None:
            start, end = REPORT_WINDOW
            if not (start <= now.time() <= end):
                return False, (
                    f"运行时刻 {now.strftime('%H:%M')} 不在报告窗口 "
                    f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}（北京时间）内，跳过"
                    "（次日同周内自动补跑）"
                )
        return True, f"{today} 已到本周最后工作日（{last_workday}）且周报未生成，运行"

    raise ValueError(f"未知任务: {task}")


def main() -> None:
    parser = argparse.ArgumentParser(description="定时任务节假日门控")
    parser.add_argument("task", choices=["reminder", "report"])
    parser.add_argument("--date", help="覆盖今天日期（测试用）, YYYY-MM-DD")
    parser.add_argument(
        "--at",
        help="配合 --date 模拟运行时刻 HH:MM（北京时间）。不传则 --date 模式跳过时间窗校验，"
        "只看日期/节假日判定；CI 永远用真实时刻",
    )
    parser.add_argument(
        "--mark-sent",
        action="store_true",
        help="提醒发送成功后调用：写入本周已提醒标记（state/reminder_sent.json，单文件覆盖写）",
    )
    args = parser.parse_args()

    now = datetime.now(BEIJING)
    check_now = now  # 传给 should_run 的时刻；--date 且未给 --at 时为 None（跳过时间窗）

    if args.at and not args.date:
        parser.error("--at 需要配合 --date 使用")

    if args.date:
        today = datetime.strptime(args.date, "%Y-%m-%d").date()
        check_now = (
            datetime.combine(today, datetime.strptime(args.at, "%H:%M").time(), tzinfo=BEIJING)
            if args.at
            else None
        )
    else:
        today = now.date()

    if args.mark_sent:
        if args.task != "reminder":
            parser.error("--mark-sent 只用于 reminder")
        marker = reminder_state_path()
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(
            json.dumps(
                {
                    "isoWeek": iso_week_key(today),
                    "lastWorkday": today.isoformat(),
                    "sentAt": now.isoformat(timespec="seconds"),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"📝 已记录本周提醒标记: {marker.relative_to(ROOT)}（{iso_week_key(today)}）")
        return

    run, reason = should_run(args.task, today, now=check_now)
    print(f"{'✅' if run else '⏭️'} [{args.task}] {reason}")

    github_output = os.getenv("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"should_run={'true' if run else 'false'}\n")


if __name__ == "__main__":
    main()
