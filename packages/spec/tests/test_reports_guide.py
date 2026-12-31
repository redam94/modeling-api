"""The report template guide (``docs/guides/report-templates.md``) cannot drift from the
contract: its table of refusals has every code of ``TEMPLATE_REFUSALS`` with the sentence
the upload dialog shows, it names the four layouts and the limits, and the sample files it
links exist. The pages that tell how to export link the guide, and the HTTP reference lists
the nine routes."""

from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest
from mapi_spec.api import V023_ENDPOINTS
from mapi_spec.reports import (
    BUILTIN_TEMPLATES,
    LAYOUT_NAMES,
    MAX_REPORT_CHARTS,
    MAX_TEMPLATES_PER_PROJECT,
    REPORT_EXPORT_TTL_DAYS,
    REPORT_EXPORTS_PER_USER_PER_DAY,
    TEMPLATE_REFUSALS,
    TemplateCheck,
    TemplateLimits,
    template_refusal,
)

GUIDE = "guides/report-templates.md"
SAMPLES = ("sample.pptx", "sample-4x3.pptx", "sample-backgrounds.pdf")
_MIB = 1024 * 1024


def _docs() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "docs" / "reference" / "http-api.md").exists():
            return parent / "docs"
    pytest.skip("docs/ not available")  # an sdist without the docs tree


def _guide() -> str:
    path = _docs() / GUIDE
    assert path.is_file(), f"docs/{GUIDE} does not exist"
    return path.read_text("utf-8")


def _refusal_rows(text: str) -> list[tuple[str, str]]:
    """``(code, sentence)`` of each row of the table of the refusals section."""
    section = re.search(r"^## What the check refuses\b.*?(?=^## |\Z)", text, re.M | re.S)
    assert section is not None, "the guide has no 'What the check refuses' section"
    return re.findall(r"^\| `([a-z0-9_]+)` \| (.+?) \|$", section.group(0), re.M)


def test_the_guide_lists_every_refusal_with_its_sentence() -> None:
    rows = _refusal_rows(_guide())
    codes = [code for code, _ in rows]
    assert sorted(codes) == sorted(set(codes)), "a code is in the table more than one time"
    assert set(codes) == set(TEMPLATE_REFUSALS) == set(get_args(TemplateCheck))
    for code, sentence in rows:
        assert sentence == template_refusal(code), code  # type: ignore[arg-type]
    # the table follows the order of the contract, so a new code has an obvious place
    assert codes == list(TEMPLATE_REFUSALS)


def test_the_guide_names_the_layouts_and_the_built_in_templates() -> None:
    text = _guide()
    for name in LAYOUT_NAMES.values():
        assert f"`{name}`" in text, name
    for template in BUILTIN_TEMPLATES:
        assert f"**{template.title}**" in text, template.title


def test_the_guide_gives_the_limits_of_the_contract() -> None:
    text = _guide()
    limits = TemplateLimits()
    for phrase in (
        f"{limits.max_bytes // _MIB} MiB",
        f"{MAX_TEMPLATES_PER_PROJECT} templates",
        f"{REPORT_EXPORTS_PER_USER_PER_DAY} exports",
        f"{REPORT_EXPORT_TTL_DAYS} days",
        f"{MAX_REPORT_CHARTS} charts",
        f"{limits.max_pdf_pages} pages",
        f"{limits.max_slide_masters} slide masters",
        f"{limits.max_slide_layouts} slide layouts",
        f"{limits.max_layout_placeholders} placeholders",
        f"{limits.max_layout_shapes} shapes",
        f"{limits.max_xml_elements:,} elements",
        f"{limits.max_image_pixels // 1_000_000} million pixels",
        f"{limits.max_pdf_stream // _MIB} MiB",
        f"{limits.max_pdf_unpacked // _MIB} MiB",
    ):
        assert phrase in text, phrase


def test_the_sample_files_that_the_guide_links_exist() -> None:
    docs = _docs()
    text = _guide()
    folder = (docs / GUIDE).parent
    links = re.findall(r"\]\(([^)\s#]+\.(?:pptx|pdf))\)", text)
    assert {Path(link).name for link in links} == set(SAMPLES)
    for link in links:
        assert not re.match(r"[a-z]+:|/", link), f"{link} is not a relative link"
        target = (folder / link).resolve()
        assert target.is_file(), f"the guide links a missing file: {link}"
        assert target.parent == (docs / "assets" / "report-templates").resolve()
        assert target.stat().st_size > 0


def test_every_page_link_of_the_guide_resolves() -> None:
    docs = _docs()
    folder = (docs / GUIDE).parent
    for link in re.findall(r"(?<!\!)\[[^\]]*\]\(([^)#\s]+)(?:#[^)]*)?\)", _guide()):
        if not re.match(r"[a-z]+:", link):
            assert (folder / link).resolve().is_file(), f"the guide links a missing file: {link}"


@pytest.mark.parametrize("page", ["guides/model-explorer.md", "guides/guided-modelling.md"])
def test_the_pages_that_export_a_report_link_the_guide(page: str) -> None:
    text = (_docs() / page).read_text("utf-8")
    section = re.search(r"^#{2,3} Export a report\b.*?(?=^#{1,3} |\Z)", text, re.M | re.S)
    assert section is not None, f"{page} has no 'Export a report' section"
    body = section.group(0)
    assert "](report-templates.md" in body, f"{page} does not link the template guide"
    for word in ("PowerPoint", "PDF", "Caveats", f"{REPORT_EXPORTS_PER_USER_PER_DAY} "):
        assert word in body, (page, word)
    assert f"{REPORT_EXPORT_TTL_DAYS} days" in body, page


def test_the_http_reference_lists_the_v023_routes() -> None:
    text = (_docs() / "reference" / "http-api.md").read_text("utf-8")
    assert "{ #v023 }" in text
    assert len(V023_ENDPOINTS) == 9
    for e in V023_ENDPOINTS:
        assert f"| `{e.method} {e.path}` |" in text, f"http-api.md is missing {e.method} {e.path}"
        for dto in filter(None, (e.request, e.response)):
            name = dto.removeprefix("list[").removesuffix("]")
            assert f"`{name}`" in text, dto
