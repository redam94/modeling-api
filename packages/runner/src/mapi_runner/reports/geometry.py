"""Where a report puts things when a template does not say: boxes in fractions of the page
(``x``, ``y``, ``width``, ``height``; the origin is the top left corner).

These are the safe areas of the built-in templates (``report_templates/PROVENANCE.md``): a
5 percent outer margin; on a cover the text stays in the left 60 percent; on a section or
closing page it stays in the top 65 percent; on a content page a title band, a body and a
footer band. A PowerPoint template without a fitting layout or placeholder gets its text at
these positions, and the built-in templates and the samples are built with them."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from mapi_spec.reports import ReportLayoutRole

__all__ = ["DEFAULT_BOXES", "FOOTER_BOXES", "Box", "fit_inside"]

Box = tuple[float, float, float, float]

DEFAULT_BOXES: Final[Mapping[ReportLayoutRole, Mapping[str, Box]]] = {
    "cover": {"title": (0.05, 0.30, 0.52, 0.24), "second": (0.05, 0.56, 0.52, 0.22)},
    "section": {"title": (0.05, 0.14, 0.90, 0.26), "second": (0.05, 0.42, 0.90, 0.18)},
    "content": {"title": (0.05, 0.05, 0.90, 0.126), "body": (0.05, 0.204, 0.90, 0.694)},
    "closing": {"title": (0.05, 0.14, 0.90, 0.26), "second": (0.05, 0.42, 0.90, 0.18)},
}
FOOTER_BOXES: Final[Mapping[str, Box]] = {
    "date": (0.05, 0.926, 0.20, 0.046),
    "footer": (0.30, 0.926, 0.40, 0.046),
    "slide_number": (0.75, 0.926, 0.20, 0.046),
}


def fit_inside(width: float, height: float, box_w: float, box_h: float) -> tuple[float, float]:
    """The largest size with the proportions of ``width`` x ``height`` that fits in the box
    (a picture is never stretched or cut)."""
    if width <= 0 or height <= 0 or box_w <= 0 or box_h <= 0:
        return 0.0, 0.0
    scale = min(box_w / width, box_h / height)
    return width * scale, height * scale
