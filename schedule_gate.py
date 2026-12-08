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

REPORTS_DIR = ROOT / "reports"
STATE_DIR = ROOT / "state"
BEIJING = ZoneInfo("Asia/Shanghai")

# 提醒只在北京时间这个窗口内发送。cron 是 UTC 00:00（北京 08:00），GitHub schedule
# 会偶发延迟十几小时，迟到到下午才跑的 run 发「中午 12:00 前」的提醒已无意义。
REMINDER_WINDOW = (time(5, 0), time(12, 0))


def sidecar_path_for(d: date) -> Path:
    """本周 sidecar 路径 (文件名固定用本周周五, 与 auto_weekly_report.get_week_dates 对齐)"""
    friday = d - timedelta(days=d.weekday()) + timedelta(days=4)
    return REPORTS_DIR / f"report_{friday.strftime('%Y%m%d')}.json"


def iso_week_key(d: date) -> str:
    iso_year, iso_week, _ = d.isocalendar()
    return f"{iso_year}W{iso_week:02d}"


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

    reminder: 今天 == 本周最后工作日, 且本周尚未提醒过, 且运行时刻在北京 05:00–12:00 窗口内
              —— 防止 GitHub schedule 延迟跨午夜后, 两个 cron 日的 run 落在同一个北京日期
              各发一条（2026-12-04 W49 踩坑）
    report:   今天 >= 本周最后工作日 (同一 ISO 周内) 且本周 sidecar 尚未生成
              —— cron 延迟跨过午夜也能补跑, 已生成则跳过, 失败则次日自动重试

    now: 传入时额外校验提醒发送时间窗（CLI / CI 传真实时刻；单元测试可省略）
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
        return True, f"{today} 已到本周最后工作日（{last_workday}）且周报未生成，运行"

    raise ValueError(f"未知任务: {task}")


def main() -> None:
    parser = argparse.ArgumentParser(description="定时任务节假日门控")
    parser.add_argument("task", choices=["reminder", "report"])
    parser.add_argument("--date", help="覆盖今天日期（测试用）, YYYY-MM-DD")
    parser.add_argument(
        "--mark-sent",
        action="store_true",
        help="提醒发送成功后调用：写入本周已提醒标记（state/reminder_YYYYWW.json）",
    )
    args = parser.parse_args()

    now = datetime.now(BEIJING)
    today = (
        datetime.strptime(args.date, "%Y-%m-%d").date()
        if args.date
        else now.date()
    )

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

    run, reason = should_run(args.task, today, now=now)
    print(f"{'✅' if run else '⏭️'} [{args.task}] {reason}")

    github_output = os.getenv("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"should_run={'true' if run else 'false'}\n")


if __name__ == "__main__":
    main()
