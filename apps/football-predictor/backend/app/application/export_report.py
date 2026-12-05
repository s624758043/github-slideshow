"""Excel analysis report export."""

from __future__ import annotations

import io
from typing import Any

from openpyxl import Workbook


def build_analysis_workbook(payload: dict[str, Any]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "analysis"
    ws.append(["field", "value"])
    meta = payload.get("match") or {}
    for k in (
        "id",
        "jc_match_no",
        "kickoff_at",
        "home_team",
        "away_team",
        "league_code",
        "handicap_line",
        "data_tier",
        "source_name",
        "collected_at",
    ):
        ws.append([k, meta.get(k)])

    pred = payload.get("prediction") or {}
    ws2 = wb.create_sheet("prediction")
    ws2.append(["metric", "value"])
    for k in (
        "model_version",
        "input_hash",
        "lambda_home",
        "lambda_away",
        "home_sample_size",
        "away_sample_size",
        "research_only",
    ):
        ws2.append([k, pred.get(k)])
    ox = pred.get("one_x_two") or {}
    for k, v in ox.items():
        ws2.append([f"1x2_{k}", v])

    ups = pred.get("upset") or {}
    ws3 = wb.create_sheet("upset")
    ws3.append(["metric", "value"])
    for k, v in ups.items():
        ws3.append([k, v])

    val = payload.get("value") or {}
    ws4 = wb.create_sheet("value")
    ws4.append(["selection", "odds", "model_prob", "fair_odds", "ev", "positive"])
    for q in val.get("quotes") or []:
        ws4.append(
            [
                q.get("selection_key"),
                q.get("odds_decimal"),
                q.get("model_prob"),
                q.get("fair_odds"),
                q.get("ev"),
                q.get("positive_ev"),
            ]
        )
    ws4.append([])
    ws4.append(["message", val.get("message")])
    ws4.append(["code", val.get("code")])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
