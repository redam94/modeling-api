"""The picture of each chart of a ``report`` run, or the reason there is none.

* A Vega-Lite chart is drawn here, in process, by :func:`mapi_runner.worker.render.render_plot`
  (vl-convert with no base URL allowed, after the plot is sanitized again). Its plot
  document comes from the run input ``plots`` (:func:`read_plots`), and its pinned datasets
  are the run inputs ``chart.<i>.plotdata.<n>``; the plot document names them
  ``plotdata.<n>``, as in a ``render`` run.
* A Plotly chart is never drawn here: that needs a browser, and a report run starts none.
  The web app attaches a PNG picture of it (run input ``chart.<i>.png``, decision D1). The
  picture is untrusted: its size comes from its header before anything decodes it, and
  Pillow then decodes it and writes it again, so nothing but pixels reaches the report.
* Every picture is put on a white ground (plots are drawn on a transparent one, which a
  dark template would make unreadable) and made no wider than :data:`MAX_WIDTH` pixels.

A chart that cannot be drawn does not raise: it gets a
:class:`~mapi_runner.reports.content.ChartResult` with a reason, and the report shows a
note in its place. Only a failure to *read* a run input is raised (a cancelled run, storage
that does not answer): that is not about the chart, and a retry of the run can succeed. An
input over its size limit is the chart's own fault, and gives the reason ``too_large``.
"""

from __future__ import annotations

import io
import json
import re
import struct
from collections.abc import Callable, Mapping
from typing import Any, Final

from mapi_plots.sanitize import SanitizeError, sanitize_plot
from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.plots import DataRef, PlotSpec
from mapi_spec.reports import (
    MAX_REPORT_CHART_PIXELS,
    MAX_REPORT_CHART_PNG_BYTES,
    ChartOmitReason,
    ReportChart,
    report_chart_data_input,
    report_chart_image_input,
)
from pydantic import ValidationError

from mapi_runner.reports.content import ChartPicture, ChartResult
from mapi_runner.worker.render import render_plot

__all__ = [
    "CHART_HEIGHT",
    "CHART_WIDTH",
    "MAX_WIDTH",
    "chart_result",
    "clean_png",
    "read_plots",
]

LoadInput = Callable[[str], bytes | None]
"""The bytes of a run input by name, or ``None`` when the run has no such input."""

CHART_WIDTH: Final = 960
CHART_HEIGHT: Final = 480
"""The size a single-view chart is drawn at, in CSS pixels before the scale of 2 (the shape
of the chart area of a 16:9 page). A chart of several views keeps its own size."""
_SCALE: Final = 2.0
MAX_WIDTH: Final = 2400
_COMPOSITE: Final = ("hconcat", "vconcat", "concat", "facet", "repeat")
"""A chart of several views (the list of ``worker.render``): its views have their own sizes.
A layered chart is one view."""
_PLOT_DATA_PATH: Final = re.compile(r"^plotdata\.(0|[1-9][0-9]?)$")
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_REASONS: Final[dict[ErrorCode, ChartOmitReason]] = {
    ErrorCode.PLOT_UNSAFE: "unsafe",
    ErrorCode.PAYLOAD_TOO_LARGE: "too_large",
    ErrorCode.MODE_NOT_SUPPORTED: "renderer_missing",
}


class _Refused(Exception):
    def __init__(self, reason: ChartOmitReason) -> None:
        super().__init__(reason)
        self.reason = reason


class _InputFailure(Exception):
    """A run input could not be read (``error`` is raised again, outside the drawing)."""

    def __init__(self, error: BaseException) -> None:
        super().__init__(str(error))
        self.error = error


def _read(load: LoadInput, name: str) -> bytes | None:
    try:
        return load(name)
    except MapiError as exc:
        if exc.code is ErrorCode.PAYLOAD_TOO_LARGE:
            raise _Refused("too_large") from None
        raise _InputFailure(exc) from exc


def _png_size(raw: bytes) -> tuple[int, int]:
    """Width and height from the header of a PNG file (nothing is decoded)."""
    if len(raw) < 33 or not raw.startswith(_PNG_SIGNATURE) or raw[12:16] != b"IHDR":
        raise _Refused("image_invalid")
    width, height = struct.unpack(">II", raw[16:24])
    if width < 1 or height < 1:
        raise _Refused("image_invalid")
    return int(width), int(height)


def clean_png(raw: bytes, *, max_pixels: int = MAX_REPORT_CHART_PIXELS) -> ChartPicture:
    """``raw`` (a PNG file) decoded and written again: pixels only, on a white ground, at
    most :data:`MAX_WIDTH` wide. Raises for a file that is not a PNG picture or is over the
    pixel limit, which is checked from the header before Pillow sees the file."""
    from PIL import Image

    width, height = _png_size(raw)
    if width * height > max_pixels:
        raise _Refused("too_large")
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
            if image.size != (width, height):
                raise _Refused("image_invalid")
            image.load()
            rgba = image.convert("RGBA")
    except _Refused:
        raise
    except Exception:  # whatever Pillow raises on a broken picture
        raise _Refused("image_invalid") from None
    flat = Image.new("RGB", rgba.size, (255, 255, 255))
    flat.paste(rgba, mask=rgba.getchannel("A"))
    if flat.width > MAX_WIDTH:
        flat = flat.resize(
            (MAX_WIDTH, max(round(flat.height * MAX_WIDTH / flat.width), 1)),
            Image.Resampling.LANCZOS,
        )
    out = io.BytesIO()
    flat.save(out, format="PNG", compress_level=6)
    return ChartPicture(out.getvalue(), flat.width, flat.height)


def read_plots(raw: bytes | None) -> dict[str, Any]:
    """The plot documents of the ``plots`` input by plot id (each is validated only when its
    chart is drawn, so one bad plot is one note). Raises when the input is not a JSON list:
    then the control plane wrote it wrong, and no chart could be drawn."""
    if raw is None:
        return {}
    try:
        items = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise MapiError(
            "the plots input is not JSON", code=ErrorCode.SCHEMA_INVALID, pointer="/inputs/plots"
        ) from exc
    if not isinstance(items, list):
        raise MapiError(
            "the plots input must hold a list of plots",
            code=ErrorCode.SCHEMA_INVALID,
            pointer="/inputs/plots",
        )
    return {
        item["id"]: item
        for item in items
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }


def _draw(
    chart: ReportChart, index: int, load: LoadInput, plots: Mapping[str, Any]
) -> ChartPicture:
    if chart.kind != "vega-lite":
        raise _Refused("renderer_missing")  # a Plotly chart needs a browser: none is started
    doc = plots.get(chart.id)
    if doc is None:
        raise _Refused("data_missing")

    def load_data(path: str) -> bytes:
        data = _read(load, report_chart_data_input(index, int(path.rsplit(".", 1)[1])))
        if data is None:
            raise _Refused("data_missing")
        return data

    try:
        plot = sanitize_plot(PlotSpec.model_validate(doc)).plot
    except SanitizeError:
        raise _Refused("unsafe") from None
    except ValidationError:
        raise _Refused("render_failed") from None
    if plot.kind != chart.kind:
        raise _Refused("render_failed")
    for ds in plot.datasets.values():
        # a dataset is inline or one of this chart's pinned inputs, never a path of a bundle
        if isinstance(ds, DataRef):
            match = _PLOT_DATA_PATH.match(ds.path)
            if match is None or int(match.group(1)) >= chart.data_inputs:
                raise _Refused("data_missing")
    try:
        single = not any(key in plot.spec for key in _COMPOSITE)
        png = render_plot(
            plot,
            "png",
            scale=_SCALE,
            width=CHART_WIDTH if single else None,
            height=CHART_HEIGHT if single else None,
            load=load_data,
        )
    except MapiError as exc:
        raise _Refused(_REASONS.get(exc.code, "render_failed")) from None
    except NotImplementedError:
        raise _Refused("renderer_missing") from None
    return clean_png(png, max_pixels=50_000_000)


def _attached(index: int, load: LoadInput) -> ChartPicture:
    raw = _read(load, report_chart_image_input(index))
    if raw is None:
        raise _Refused("no_image")
    if len(raw) > MAX_REPORT_CHART_PNG_BYTES:
        raise _Refused("too_large")
    return clean_png(raw)


def chart_result(
    chart: ReportChart, index: int, load: LoadInput, plots: Mapping[str, Any] | None = None
) -> ChartResult:
    """The picture of chart number ``index`` of the job, or the reason it has none.
    ``plots``: the plot documents of the run by id (:func:`read_plots`)."""
    if chart.source == "none":
        assert chart.reason is not None
        return ChartResult(reason=chart.reason)
    try:
        if chart.source == "spec":
            picture = _draw(chart, index, load, plots or {})
        else:
            picture = _attached(index, load)
    except _Refused as refused:
        return ChartResult(reason=refused.reason)
    except _InputFailure as failure:
        raise failure.error from None
    except (MapiError, ValueError, TypeError, KeyError, ArithmeticError, OSError, RuntimeError):
        return ChartResult(reason="render_failed")
    return ChartResult(picture=picture)
