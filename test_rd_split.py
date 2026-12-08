#!/usr/bin/env python3
"""
研发项目剥离 + 按周生效标准工时测试。

依赖 config/employees.yaml 当前配置（W50 = 2026-12-07 所在周起生效）：
  - 胡若玫：rd_split_from 2026-12-07，standard_hours 20（此前 40）
  - 魏超：rd_split_from 2026-12-07，standard_hours 36（此前 40）
  - 田继超：offboard_date 2026-12-07（调岗 AgeLens）
  - rd_split.keywords = ["AgeLens"]

测试范围：
  - W49（生效前）：AgeLens 不剥离、标准工时 40（历史口径不变）
  - W50（生效周）：胡若玫/魏超的 AgeLens 行进 rd_df、非 AgeLens 行保留；
    聂鑫的 AgeLens 行留在部门数据；田继超整周剔除；标准工时 20 / 36
  - 跨周：报告周 W49 时，下周（W50）的预填数据按新口径
  - AI 数据包：员工档案剔除田继超、剥离成员带 rd_split_note、prompt 含剥离段
  - 报告 Markdown / sidecar weekStats.rdSplit

使用方法：
  python test_rd_split.py
"""

import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

from src.preprocessor import preprocess_data, summarize_rd_split
from src.analyzer import TimesheetAnalyzer

AGELENS = "研究院 · 生理年龄评估 AgeLens · 公司孵化 (https://www.notion.so/abc123)"
OTHER = "科研数据中台"


def _make_df(rows):
    """rows: list of (成员, 'YYYY-MM-DD', 工时h, 项目)"""
    return pd.DataFrame(
        [
            {"成员": m, "日期": d, "工时 h": float(h), "MIH Projects 项目库": p,
             "项目属性": "战略项目", "工作内容": "测试"}
            for m, d, h, p in rows
        ]
    )


def _week_rows(monday_str_days):
    """生成一周的标准测试数据，monday_str_days = ['2026-12-07', ..., '2026-12-11']"""
    rows = []
    for d in monday_str_days:
        rows += [
            ("Iris Hu", d, 4, AGELENS),
            ("Iris Hu", d, 4, OTHER),
            ("Weichao", d, 1, AGELENS),
            ("Weichao", d, 7, OTHER),
            ("xin nie", d, 3, AGELENS),
            ("Raymon Land", d, 8, AGELENS),
        ]
    return rows


W49 = ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
W50 = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]


def _members(analyzer, period):
    return {m.name: m for m in analyzer.analyze_members(period)}


def test_before_effective_week_unchanged():
    """W49：旧口径，不剥离，标准工时 40，田继超仍在。"""
    df, meta = preprocess_data(_make_df(_week_rows(W49)), reference_date=date(2026, 12, 4))
    assert len(meta["rd_df"]) == 0, f"W49 不应剥离，实际 {len(meta['rd_df'])} 行"
    a = TimesheetAnalyzer(df, rd_df=meta["rd_df"])
    ms = _members(a, "本周")
    assert ms["胡若玫"].total_hours == 40 and ms["胡若玫"].standard_hours == 40, ms["胡若玫"]
    assert ms["魏超"].standard_hours == 40, ms["魏超"]
    assert "田继超" in ms, "W49 田继超应保留"
    assert a.get_rd_summary("本周") is None
    print("  ✅ W49：AgeLens 未剥离，标准工时 40，田继超保留")


def test_effective_week_split():
    """W50：胡若玫/魏超的 AgeLens 剥离，聂鑫保留，田继超剔除，标准工时 20/36。"""
    df, meta = preprocess_data(_make_df(_week_rows(W50)), reference_date=date(2026, 12, 10))
    rd_df = meta["rd_df"]

    assert set(rd_df["成员_中文"]) == {"胡若玫", "魏超"}, set(rd_df["成员_中文"])
    assert "田继超" not in set(df["成员_中文"]), "田继超应整周剔除"
    nie_agelens = df[(df["成员_中文"] == "聂鑫") & df["项目名称_清理"].str.contains("AgeLens")]
    assert nie_agelens["工时 h"].sum() == 15, "聂鑫的 AgeLens 工时应留在部门数据"
    for who in ("胡若玫", "魏超"):
        left = df[(df["成员_中文"] == who) & df["项目名称_清理"].str.contains("AgeLens")]
        assert len(left) == 0, f"{who} 的 AgeLens 行应全部剥离"

    a = TimesheetAnalyzer(df, rd_df=rd_df)
    ms = _members(a, "本周")
    assert ms["胡若玫"].total_hours == 20 and ms["胡若玫"].standard_hours == 20, ms["胡若玫"]
    assert ms["胡若玫"].achievement_rate == 100.0, ms["胡若玫"]
    assert ms["魏超"].total_hours == 35 and ms["魏超"].standard_hours == 36, ms["魏超"]

    summary = a.get_summary("本周")
    assert summary["total_hours"] == 20 + 35 + 15, summary

    rd = a.get_rd_summary("本周")
    assert rd["project_name"] == "AgeLens 研发项目", rd
    assert rd["total_hours"] == 25, rd
    assert rd["members"] == [{"name": "胡若玫", "hours": 20.0}, {"name": "魏超", "hours": 5.0}], rd
    print(f"  ✅ W50：剥离 {rd['total_hours']}h，胡若玫 20/20h，魏超 35/36h，聂鑫保留，田继超剔除")


def test_next_week_uses_new_rule():
    """报告周 W49 时，下周（W50）预填数据按新口径；本周仍旧口径。"""
    rows = [("Iris Hu", "2026-12-01", 8, AGELENS), ("Iris Hu", "2026-12-08", 8, AGELENS),
            ("Iris Hu", "2026-12-09", 8, OTHER)]
    df, meta = preprocess_data(_make_df(rows), reference_date=date(2026, 12, 4))
    a = TimesheetAnalyzer(df, rd_df=meta["rd_df"])
    assert _members(a, "本周")["胡若玫"].total_hours == 8
    assert _members(a, "本周")["胡若玫"].standard_hours == 40
    nxt = _members(a, "下周")["胡若玫"]
    assert nxt.total_hours == 8 and nxt.standard_hours == 20, nxt
    assert a.get_rd_summary("本周") is None
    assert a.get_rd_summary("下周")["total_hours"] == 8
    print("  ✅ 跨周：本周 W49 旧口径，下周 W50 新口径")


def test_summarize_empty():
    assert summarize_rd_split(None) is None
    assert summarize_rd_split(pd.DataFrame()) is None
    print("  ✅ 无剥离数据时汇总为 None")


def test_ai_payload():
    """AI 数据包：剔除田继超档案、剥离成员带说明、prompt 含剥离段。"""
    from src.ai_analyzer import AIAnalyzer
    from config import get_employees_config

    df, meta = preprocess_data(_make_df(_week_rows(W50)), reference_date=date(2026, 12, 10))
    a = TimesheetAnalyzer(df, rd_df=meta["rd_df"])
    ai = AIAnalyzer.__new__(AIAnalyzer)
    ai.config = get_employees_config()
    data = ai._prepare_analysis_data(
        df, a.analyze_members("本周"), a.analyze_projects("本周"), a.get_summary("本周"),
        "本周", a.get_rd_summary("本周"),
    )
    profiles = {p["name"]: p for p in data["employee_profiles"]}
    assert "田继超" not in profiles, "调岗的田继超不应出现在员工档案"
    assert "赵启" not in profiles, "已离职的赵启不应出现在员工档案"
    assert "20h" in profiles["胡若玫"]["rd_split_note"], profiles["胡若玫"]
    assert "36h" in profiles["魏超"]["rd_split_note"], profiles["魏超"]
    assert "rd_split_note" not in profiles["聂鑫"]

    prompt = ai._build_user_prompt(data)
    assert "## 研发项目剥离（不计入部门统计）" in prompt
    assert "胡若玫 20.0h" in prompt and "25.0 小时" in prompt
    assert "研发项目剥离规则" in ai._build_system_prompt()

    # 生效前的周：剥离成员无说明，田继超仍在档案
    df49, meta49 = preprocess_data(_make_df(_week_rows(W49)), reference_date=date(2026, 12, 4))
    a49 = TimesheetAnalyzer(df49, rd_df=meta49["rd_df"])
    data49 = ai._prepare_analysis_data(
        df49, a49.analyze_members("本周"), a49.analyze_projects("本周"),
        a49.get_summary("本周"), "本周", None,
    )
    p49 = {p["name"]: p for p in data49["employee_profiles"]}
    assert "田继超" in p49 and "rd_split_note" not in p49["胡若玫"]
    print("  ✅ AI 数据包：档案剔除调岗/离职成员，剥离说明与 prompt 段落正确")


def test_report_and_sidecar():
    from src.report_generator import generate_markdown_report
    from src.report_pipeline import _compute_week_stats

    df, meta = preprocess_data(_make_df(_week_rows(W50)), reference_date=date(2026, 12, 10))
    a = TimesheetAnalyzer(df, rd_df=meta["rd_df"])
    rd = a.get_rd_summary("本周")
    md = generate_markdown_report(
        summary=a.get_summary("本周"), member_results=a.analyze_members("本周"),
        project_results=a.analyze_projects("本周"), insights=[], df=df, rd_summary=rd,
    )
    assert "AgeLens 研发项目（剥离工时，不计入部门统计）" in md
    assert "| 胡若玫 | 20.0h |" in md

    stats = _compute_week_stats(a.get_summary("本周"), a.analyze_projects("本周"),
                                date(2026, 12, 11), None, rd)
    assert stats["rdSplit"] == {"projectName": "AgeLens 研发项目", "totalHours": 25.0,
                                "members": rd["members"]}, stats["rdSplit"]
    assert _compute_week_stats(a.get_summary("本周"), [], date(2026, 12, 11))["rdSplit"] is None
    print("  ✅ 周报 Markdown 含剥离小节，sidecar weekStats.rdSplit 正确")


if __name__ == "__main__":
    print("=" * 60)
    print("研发项目剥离 + 按周生效标准工时测试")
    print("=" * 60)
    test_before_effective_week_unchanged()
    test_effective_week_split()
    test_next_week_uses_new_rule()
    test_summarize_empty()
    test_ai_payload()
    test_report_and_sidecar()
    print("=" * 60)
    print("全部通过 ✅")
    print("=" * 60)
