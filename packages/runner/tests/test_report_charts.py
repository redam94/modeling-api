"""The picture of each chart of a report run, or the reason it has none
(``mapi_runner.worker.report_charts``). Vega-Lite is drawn in process by ``render_plot``;
a Plotly chart comes as an attached PNG that is decoded and written again; nothing raises
for a single chart."""

from __future__ import annotations

import base64
import io
import json
import struct
import zlib
from typing import Any

import pyarrow as pa
import pytest
from mapi_runner.worker import report_charts
from mapi_runner.worker.render import render_plot
from mapi_runner.worker.report_charts import MAX_WIDTH, chart_result, clean_png, read_plots
from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.plots import PlotSpec
from mapi_spec.reports import (
    MAX_REPORT_CHART_PIXELS,
    MAX_REPORT_CHART_PNG_BYTES,
    ReportChart,
)
from PIL import Image, PngImagePlugin
from test_report_corpus import png_header

pytestmark = pytest.mark.unit

GENERATED = "2026-10-15T09:40:00Z"
ROWS = [{"t": i, "y": float(i * i)} for i in range(10)]
LINE = {
    "mark": "line",
    "data": {"name": "fan"},
    "encoding": {"x": {"field": "t", "type": "quantitative"},
                 "y": {"field": "y", "type": "quantitative"}},
}  # fmt: skip


def _arrow(rows: list[dict[str, Any]]) -> bytes:
    table = pa.Table.from_pylist(rows)
    sink = io.BytesIO()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue()


INLINE = {"fan": {"kind": "inline_arrow", "data": base64.b64encode(_arrow(ROWS)).decode()}}
PINNED = {"fan": {"kind": "data_ref", "path": "plotdata.0", "format": "arrow"}}


def _plot(
    spec: dict[str, Any], datasets: dict[str, Any], kind: str = "vega-lite"
) -> dict[str, Any]:
    return {"id": "core.ppc_fan", "title": "Fan", "kind": kind, "schema_version": "v5",
            "spec": spec, "datasets": datasets,
            "provenance": {"recipe": "core.ppc_fan@1.0.0", "generated_at": GENERATED}}  # fmt: skip


def _chart(**kw: Any) -> ReportChart:
    doc = {"id": "core.ppc_fan", "title": "C", "kind": "vega-lite", "source": "spec", **kw}
    return ReportChart.model_validate(doc)


def _drawn(
    plot: dict[str, Any] | None = None, index: int = 0, load: Any = None, **chart: Any
) -> Any:
    """The result of the chart whose plot document is ``plot`` (the ``plots`` input holds
    it; the job names its pinned data inputs)."""
    doc = plot if plot is not None else _plot(LINE, INLINE)
    pinned = sum(1 for d in doc.get("datasets", {}).values() if d.get("kind") == "data_ref")
    chart.setdefault("data_inputs", pinned)
    plots = read_plots(json.dumps([doc]).encode())
    return chart_result(_chart(**chart), index, load or _none, plots)


def _png(size: tuple[int, int] = (64, 32), mode: str = "RGBA", **save: Any) -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, (10, 20, 30, 0) if mode == "RGBA" else (10, 20, 30)).save(
        out, format="PNG", **save
    )
    return out.getvalue()


def _none(_name: str) -> bytes | None:
    return None


def _never(*_a: Any, **_k: Any) -> Any:
    raise AssertionError("this must not be called")


# ------------------------------------------------------------------------------ Vega-Lite


def test_a_vega_lite_chart_is_drawn_in_process_on_a_white_ground() -> None:
    pytest.importorskip("vl_convert", reason="vl-convert-python is not installed")
    result = _drawn()
    assert result.reason is None and result.picture is not None
    picture = result.picture
    assert (picture.width, picture.height) == (1920, 960)  # 960 x 480 at a scale of 2
    with Image.open(io.BytesIO(picture.png)) as image:
        assert image.mode == "RGB" and image.size == (1920, 960)
        assert image.getpixel((2, 2)) == (255, 255, 255)  # not transparent: readable on black


def test_a_layered_chart_is_one_view_and_fills_the_chart_area() -> None:
    pytest.importorskip("vl_convert", reason="vl-convert-python is not installed")
    layers = [{"mark": kind, "encoding": LINE["encoding"]} for kind in ("line", "point")]
    picture = _drawn(_plot({"data": {"name": "fan"}, "layer": layers}, INLINE)).picture
    assert picture is not None and (picture.width, picture.height) == (1920, 960)


def test_a_chart_of_several_views_keeps_its_own_size() -> None:
    pytest.importorskip("vl_convert", reason="vl-convert-python is not installed")
    view = {"mark": "line", "encoding": LINE["encoding"], "width": 100, "height": 80}
    spec = {"data": {"name": "fan"}, "hconcat": [view, view]}
    picture = _drawn(_plot(spec, INLINE)).picture
    assert picture is not None and picture.width < 800  # not forced to 1920 for each view


def test_pinned_data_is_read_from_the_input_of_this_chart() -> None:
    pytest.importorskip("vl_convert", reason="vl-convert-python is not installed")
    asked: list[str] = []

    def load(name: str) -> bytes | None:
        asked.append(name)
        return _arrow(ROWS) if name == "chart.7.plotdata.0" else None

    pinned = _plot(LINE, PINNED)
    assert _drawn(pinned, 7, load).picture is not None
    assert asked == ["chart.7.plotdata.0"]  # the per-chart prefix; the plot says plotdata.0
    assert _drawn(pinned, 3, load).reason == "data_missing"  # another chart's input


def test_a_plot_reads_only_the_pinned_inputs_the_job_names() -> None:
    asked: list[str] = []

    def load(name: str) -> bytes | None:
        asked.append(name)
        return _arrow(ROWS)

    # the job pins no dataset for this chart, but its plot document asks for one
    assert _drawn(_plot(LINE, PINNED), load=load, data_inputs=0).reason == "data_missing"
    far = {"fan": {"kind": "data_ref", "path": "plotdata.5", "format": "arrow"}}
    assert _drawn(_plot(LINE, far), load=load, data_inputs=2).reason == "data_missing"
    bundle = {"fan": {"kind": "data_ref", "path": "ui/plotdata/fan.arrow", "format": "arrow"}}
    assert _drawn(_plot(LINE, bundle), load=load, data_inputs=1).reason == "data_missing"
    assert asked == []  # refused before anything is read


def test_the_plot_document_of_a_chart_comes_from_the_plots_input() -> None:
    chart = _chart()
    assert chart_result(chart, 0, _none, {}).reason == "data_missing"  # no plot with its id
    assert chart_result(chart, 0, _none).reason == "data_missing"
    other = read_plots(json.dumps([{**_plot(LINE, INLINE), "id": "another.plot"}]).encode())
    assert chart_result(chart, 0, _none, other).reason == "data_missing"
    broken = read_plots(json.dumps([{"id": "core.ppc_fan", "title": 5}, "junk", {}]).encode())
    assert chart_result(chart, 0, _none, broken).reason == "render_failed"  # one note, no crash
    plotly = _plot({"data": [], "layout": {}}, {}, "plotly")
    mixed = read_plots(json.dumps([{**plotly, "schema_version": "2.35.2"}]).encode())
    assert chart_result(chart, 0, _none, mixed).reason == "render_failed"  # not the job's kind
    assert read_plots(None) == {}
    for bad in (b"not json", b'{"id": "x"}', b"\xff\xfe"):
        with pytest.raises(MapiError) as refused:
            read_plots(bad)
        assert refused.value.code is ErrorCode.SCHEMA_INVALID


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (MapiError("x", code=ErrorCode.PLOT_UNSAFE), "unsafe"),
        (MapiError("x", code=ErrorCode.PAYLOAD_TOO_LARGE), "too_large"),
        (MapiError("x", code=ErrorCode.MODE_NOT_SUPPORTED), "renderer_missing"),
        (MapiError("x", code=ErrorCode.SCHEMA_INVALID), "render_failed"),
        (NotImplementedError("no vl-convert"), "renderer_missing"),
        (ValueError("anything else"), "render_failed"),
    ],
)
def test_each_way_a_drawing_fails_gives_its_reason(
    error: Exception, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_a: Any, **_k: Any) -> bytes:
        raise error

    monkeypatch.setattr(report_charts, "render_plot", fail)
    result = _drawn()
    assert result.picture is None and result.reason == reason


def test_a_plot_that_names_an_outside_resource_is_a_note(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = {"mark": "image", "data": {"name": "fan"},
            "encoding": {"url": {"value": "https://attacker.example/beacon.png"}}}  # fmt: skip
    PlotSpec.model_validate(_plot(spec, INLINE))  # the contract takes it; the sanitizer does not
    monkeypatch.setattr(report_charts, "render_plot", _never)  # sanitized again before drawing
    assert _drawn(_plot(spec, INLINE)).reason == "unsafe"


def test_a_plotly_chart_is_never_drawn_here(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(report_charts, "render_plot", _never)  # no browser is ever started
    plotly = _plot({"data": [{"type": "bar", "x": [1], "y": [2]}], "layout": {}}, {}, "plotly")
    result = _drawn({**plotly, "schema_version": "2.35.2"}, kind="plotly")
    assert result.reason == "renderer_missing"


def test_render_plot_itself_is_unchanged() -> None:
    pytest.importorskip("vl_convert", reason="vl-convert-python is not installed")
    bare = {**LINE, "width": 300, "height": 200, "padding": 0, "autosize": {"type": "none"},
            "config": {"view": {"stroke": None}}}  # fmt: skip
    bare["encoding"] = {k: {**v, "axis": None} for k, v in LINE["encoding"].items()}  # type: ignore[attr-defined]
    png = render_plot(PlotSpec.model_validate(_plot(bare, INLINE)), "png", scale=1.0)
    assert struct.unpack(">II", png[16:24]) == (300, 200)
    with Image.open(io.BytesIO(png)) as image:
        assert image.mode == "RGBA"  # as before: transparent, the report flattens its own copy


# ----------------------------------------------------------------------- attached pictures


def _image_chart() -> ReportChart:
    return _chart(kind="plotly", source="image")


def test_an_attached_picture_is_decoded_and_written_again() -> None:
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Comment", "secret note from the browser")
    raw = _png(pnginfo=meta)
    assert b"secret note" in raw
    result = chart_result(_image_chart(), 4, lambda name: raw if name == "chart.4.png" else None)
    assert result.picture is not None and (result.picture.width, result.picture.height) == (64, 32)
    assert b"secret note" not in result.picture.png  # pixels only
    with Image.open(io.BytesIO(result.picture.png)) as image:
        assert image.mode == "RGB" and image.getpixel((0, 0)) == (255, 255, 255)
    assert clean_png(raw).png == result.picture.png  # the same picture, the same bytes


def test_a_wide_picture_is_made_smaller() -> None:
    picture = clean_png(_png((3600, 1200), "RGB"))
    assert (picture.width, picture.height) == (MAX_WIDTH, 800)


def test_a_picture_over_the_pixel_limit_is_refused_from_its_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("PIL.Image.open", _never)  # Pillow never sees it
    huge = png_header(10_000, 10_000)
    assert MAX_REPORT_CHART_PIXELS < 10_000 * 10_000
    assert chart_result(_image_chart(), 0, lambda _n: huge).reason == "too_large"
    big_file = b"\x89PNG\r\n\x1a\n" + b"\x00" * MAX_REPORT_CHART_PNG_BYTES
    assert chart_result(_image_chart(), 0, lambda _n: big_file).reason == "too_large"


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not a picture at all",
        b"\xff\xd8\xff\xe0" + b"\x00" * 64,  # a JPEG file
        b"GIF89a" + b"\x00" * 64,
        png_header(0, 10),
        png_header(64, 32)[:40],  # cut off after the header
        png_header(64, 32).replace(b"IDAT", b"IDAX"),
        b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + zlib.compress(b"x") * 4,
    ],
)
def test_a_file_that_is_not_a_png_picture_is_a_note(raw: bytes) -> None:
    result = chart_result(_image_chart(), 0, lambda _n: raw)
    assert result.picture is None and result.reason in ("image_invalid", "too_large")


def test_the_header_of_a_picture_must_tell_the_truth() -> None:
    raw = bytearray(_png((64, 32), "RGB"))
    raw[16:20] = struct.pack(">I", 32)  # the header says 32 wide, the data is 64 wide
    assert chart_result(_image_chart(), 0, lambda _n: bytes(raw)).reason == "image_invalid"


def test_an_input_over_its_size_limit_is_the_charts_own_note() -> None:
    def too_big(_name: str) -> bytes | None:
        raise MapiError("input is too large", code=ErrorCode.PAYLOAD_TOO_LARGE)

    assert chart_result(_image_chart(), 0, too_big).reason == "too_large"
    pytest.importorskip("vl_convert", reason="vl-convert-python is not installed")
    assert _drawn(_plot(LINE, PINNED), load=too_big).reason == "too_large"


@pytest.mark.parametrize("chart", ["image", "spec"])
def test_a_failure_to_read_an_input_fails_the_run_not_the_chart(chart: str) -> None:
    """A cancelled run or storage that does not answer is not a chart that cannot be drawn:
    a retry can succeed, so nothing is written with a note in the chart's place."""

    def unavailable(_name: str) -> bytes | None:
        raise MapiError("the run was cancelled", code=ErrorCode.CANCELLED)

    if chart == "spec":
        pytest.importorskip("vl_convert", reason="vl-convert-python is not installed")
    with pytest.raises(MapiError) as raised:
        if chart == "image":
            chart_result(_image_chart(), 0, unavailable)
        else:
            _drawn(_plot(LINE, PINNED), load=unavailable)
    assert raised.value.code is ErrorCode.CANCELLED


def test_a_missing_picture_and_a_chart_without_one() -> None:
    assert chart_result(_image_chart(), 0, _none).reason == "no_image"
    told = _chart(kind="plotly", source="none", reason="data_missing")
    assert chart_result(told, 0, _never).reason == "data_missing"
