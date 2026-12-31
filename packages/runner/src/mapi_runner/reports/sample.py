"""The sample report a ``template_check`` run makes with a template it accepted, so the
person who uploaded it sees every kind of page on it before any real export: a cover, a
headline, a summary of cards, key numbers as tiles (one with a signal, two without), a
chart with its finding and its "so what", what to do next, and the appendix (its divider
page, the checks, method notes and caveats) before the closing page. The words and the
chart are fixed; nothing of a tenant's data is in it."""

from __future__ import annotations

import io
from functools import lru_cache
from typing import Final

from mapi_spec.reports import (
    BuiltinTemplateRef,
    PdfOptions,
    ReportFormat,
    ReportJob,
    StoredTemplateRef,
)

from mapi_runner.reports.content import ChartPicture, ChartResult

__all__ = ["SAMPLE_DATE", "sample_charts", "sample_job"]

SAMPLE_DATE: Final = "2026-01-01"
_SIZE: Final = (1600, 800)
_BARS: Final = (0.42, 0.55, 0.50, 0.66, 0.72, 0.69, 0.81, 0.88)


@lru_cache(maxsize=1)
def _chart_png() -> bytes:
    """A small bar chart with a trend line, drawn with Pillow (no text: the fonts of the
    machine are not used)."""
    from PIL import Image, ImageDraw

    width, height = _SIZE
    image = Image.new("RGB", _SIZE, (255, 255, 255))
    draw = ImageDraw.Draw(image)
    left, right, top, bottom = 120, width - 80, 80, height - 110
    for i in range(5):
        grid = bottom - (bottom - top) * i // 4
        draw.line([(left, grid), (right, grid)], fill=(225, 228, 232), width=2)
    step = (right - left) / len(_BARS)
    points = []
    for i, value in enumerate(_BARS):
        x0 = left + step * i + step * 0.18
        x1 = left + step * (i + 1) - step * 0.18
        y = bottom - (bottom - top) * value
        draw.rectangle([(x0, y), (x1, bottom)], fill=(0, 114, 178))
        points.append(((x0 + x1) / 2, y - 36))
    draw.line(points, fill=(213, 94, 0), width=6)
    draw.line([(left, top), (left, bottom), (right, bottom)], fill=(60, 64, 72), width=4)
    out = io.BytesIO()
    image.save(out, format="PNG", compress_level=6)
    return out.getvalue()


def sample_charts() -> list[ChartResult]:
    """The picture of the one chart of :func:`sample_job`."""
    return [ChartResult(picture=ChartPicture(_chart_png(), *_SIZE))]


def sample_job(
    fmt: ReportFormat,
    template: BuiltinTemplateRef | StoredTemplateRef,
    pdf: PdfOptions | None = None,
) -> ReportJob:
    """The fixed job of the sample report, on ``template``."""
    return ReportJob.model_validate(
        {
            "format": fmt,
            "template": template.model_dump(mode="json"),
            "pdf": None if pdf is None else pdf.model_dump(mode="json"),
            "content": {
                "title": "Sample report",
                "subtitle": "This is how a report looks on your template",
                "model_ref": "Sample model, version 1",
                "data_description": "Sample data: weekly sales, 2023 to 2025",
                "date": SAMPLE_DATE,
                "scorecard": {
                    "overall": "warn",
                    "items": [
                        {
                            "code": "RHAT_OK",
                            "status": "pass",
                            "title": "The model settled on one answer",
                            "message_plain": "Every run of the model gave the same result.",
                            "category": "convergence",
                        },
                        {
                            "code": "MAPE_WARN",
                            "status": "warn",
                            "title": "Forecast error",
                            "message_plain": "On weeks the model did not see, its forecast "
                            "was off by 14 percent on average.",
                            "suggested_action": "Add more history, or use the forecast as a "
                            "range and not as one number.",
                            "category": "holdout",
                            # the check names the metric: its tile shows the warning
                            "metric": "mape",
                        },
                    ],
                },
                "metrics": [
                    {
                        "name": "mape",
                        "label": "Average forecast error",
                        "text": "14%",
                        "description": "How far the forecast was from what happened.",
                    },
                    {
                        "name": "coverage",
                        "label": "Weeks inside the range",
                        "text": "91%",
                        "description": "How often the real value was inside the forecast range.",
                    },
                    {"name": "n_obs", "label": "Weeks of data", "value": 156},
                ],
                "method": {
                    "family": "Sample model",
                    "inference": "Fitted on the sample data",
                    "fitted_at": SAMPLE_DATE,
                    "notes": ["This page lists how the model was made."],
                },
                "narrative": {
                    "summary": [
                        "This sample shows each type of page of a report on your template. "
                        "The model and its numbers are not real.",
                        "The sample model passed most of its checks. One check has a warning.",
                        "The largest caveat: on weeks the model did not see, its forecast was "
                        "off by 14 percent on average.",
                    ],
                    "chart_notes": [
                        {
                            "chart_id": "sample.chart",
                            "finding": "The title of a chart page says what the chart shows",
                            "so_what": "This text says what the chart means for the reader. "
                            "The chart is made as large as its area allows. It is never "
                            "stretched or cut. The name of the chart is in the line below.",
                        }
                    ],
                    "order": ["sample.chart"],
                    "recommendations": [
                        "Forecast error: Add more history, or use the forecast as a range and "
                        "not as one number.",
                    ],
                    "source": "template",
                },
            },
            "charts": [
                {
                    "id": "sample.chart",
                    "title": "A chart takes one page",
                    "caption": "The chart is made as large as its area allows. It is never "
                    "stretched or cut. Its caption is under it.",
                    "kind": "plotly",
                    "source": "image",
                }
            ],
        }
    )
