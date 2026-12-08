#!/usr/bin/env python3
"""
钉钉周报推送分支选择测试（不发网络请求）。

覆盖：
  - sidecar 完整 → 完整周报 + @所有人
  - sidecar 缺失 → 兜底提示，不 @所有人
  - gate 崩溃（--gate-failed）→ 门控告警；即便本周 sidecar 已存在也绝不重发完整周报
  - weekStats.rdSplit 有值 → 加一行研发项目剥离工时；缺失/0 → 不显示、不走兜底

使用方法：
  python test_dingtalk_report_push.py
"""

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

from dingtalk_report_push import build_message, is_payload_valid

REF = datetime(2026, 9, 25)
VALID_SIDECAR = json.loads((ROOT / "reports" / "report_20260925.json").read_text(encoding="utf-8"))


def test_valid_sidecar_sends_full_report():
    assert is_payload_valid(VALID_SIDECAR)
    title, text, at_all = build_message(VALID_SIDECAR, 39, REF)
    assert title == "工时周报 · 第 39 周" and at_all is True
    print("✅ sidecar 完整 → 完整周报")


def test_missing_sidecar_sends_fallback():
    title, text, at_all = build_message(None, 39, REF)
    assert "推送失败" in title and at_all is False
    print("✅ sidecar 缺失 → 兜底提示")


def test_gate_failed_never_resends_report():
    run_url = "https://github.com/ruomeihu/timesheet_analyzer/actions/runs/1"
    for sidecar in (VALID_SIDECAR, None):
        title, text, at_all = build_message(sidecar, 39, REF, gate_failed=True, run_url=run_url)
        assert "门控" in title and at_all is False
        assert run_url in text
    print("✅ gate 崩溃 → 门控告警（sidecar 已存在也不重发周报）")


def test_rd_split_line():
    import copy
    sidecar = copy.deepcopy(VALID_SIDECAR)
    sidecar["weekStats"]["rdSplit"] = {
        "projectName": "AgeLens 研发项目",
        "totalHours": 24.0,
        "members": [{"name": "胡若玫", "hours": 20.0}, {"name": "魏超", "hours": 4.0}],
    }
    assert is_payload_valid(sidecar)
    _, text, at_all = build_message(sidecar, 50, REF)
    assert at_all is True
    assert "🧪 另有 AgeLens 研发项目 **24.0 小时**（胡若玫 20.0h、魏超 4.0h），单独统计，不计入以上数据。" in text

    # 字段缺失（老 sidecar）或为 null → 不显示
    _, text_old, _ = build_message(VALID_SIDECAR, 39, REF)
    assert "🧪" not in text_old
    sidecar["weekStats"]["rdSplit"] = None
    _, text_null, at_all = build_message(sidecar, 50, REF)
    assert "🧪" not in text_null and at_all is True
    print("✅ rdSplit 有值 → 加剥离行；缺失/null → 不显示")


if __name__ == "__main__":
    test_valid_sidecar_sends_full_report()
    test_missing_sidecar_sends_fallback()
    test_gate_failed_never_resends_report()
    test_rd_split_line()
    print("\n全部通过")
