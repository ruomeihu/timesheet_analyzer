#!/usr/bin/env python3
"""
失败降级清单测试。

覆盖：
  - render_report_artifacts 接收上游 degraded（如 AI 失败），写入 sidecar 的 degraded 字段
  - call_gamma=False 时自动补记「Gamma PPT」
  - dingtalk_report_push 在 sidecar 有 degraded 时，正文带「⚠️ 本次降级」一行
  - 老 sidecar 无 degraded 字段时不出现该行（不误报、不触发兜底）

用 reports/timesheet_20260925.csv 真实数据跑，不调 Gamma、不发网络请求。

使用方法：
  python test_degraded.py
"""

import json
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

import dingtalk_report_push
from src.analyzer import TimesheetAnalyzer
from src.data_loader import load_timesheet
from src.preprocessor import preprocess_data
from src.report_pipeline import render_report_artifacts

SAMPLE_CSV = ROOT / "reports" / "timesheet_20260925.csv"
REF = date(2026, 9, 25)


def _artifacts(degraded):
    df_raw = load_timesheet(str(SAMPLE_CSV))
    df, meta = preprocess_data(df_raw, REF)
    analyzer = TimesheetAnalyzer(df, rd_df=meta.get("rd_df"))
    with tempfile.TemporaryDirectory() as out:
        art = render_report_artifacts(
            df=df,
            summary=analyzer.get_summary("本周"),
            member_results=analyzer.analyze_members("本周"),
            project_results=analyzer.analyze_projects("本周"),
            insights=analyzer.generate_insights("本周"),
            next_week_summary=analyzer.get_summary("下周"),
            next_week_members=analyzer.analyze_members("下周"),
            next_week_projects=analyzer.analyze_projects("下周"),
            ai_insights=None,
            reference_date=REF,
            output_dir=out,
            call_gamma=False,
            source="ci",
            rd_summary=analyzer.get_rd_summary("本周"),
            degraded=degraded,
        )
        return art, json.loads(Path(art["sidecar_path"]).read_text(encoding="utf-8"))


def test_degraded_written_to_sidecar():
    art, sidecar = _artifacts(["AI 深度分析"])
    assert art["degraded"] == ["AI 深度分析", "Gamma PPT"], art["degraded"]
    assert sidecar["degraded"] == ["AI 深度分析", "Gamma PPT"], sidecar["degraded"]
    print("✅ 上游降级 + Gamma 跳过 → sidecar.degraded 正确")


def test_degraded_in_dingtalk_message():
    sc = json.loads((ROOT / "reports" / "report_20260925.json").read_text(encoding="utf-8"))
    _, text, _ = dingtalk_report_push.build_message(sc, 39, datetime(2026, 9, 25))
    assert "本次降级" not in text, "老 sidecar 无 degraded 时不应出现降级行"

    sc = dict(sc)
    sc["degraded"] = ["AI 深度分析", "Gamma PPT", "邮件"]
    _, text, at_all = dingtalk_report_push.build_message(sc, 39, datetime(2026, 9, 25))
    assert "本次降级" in text and "邮件" in text, text
    assert at_all is True, "降级不应触发兜底分支"
    print("✅ 钉钉正文：有 degraded 才带降级行，且不触发兜底")


if __name__ == "__main__":
    test_degraded_written_to_sidecar()
    test_degraded_in_dingtalk_message()
    print("\n全部通过")
