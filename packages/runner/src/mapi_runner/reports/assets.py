"""The files of the built-in templates that ship inside the runner package: the background
pictures (``report_templates/<template>/<role>.jpg``, see ``PROVENANCE.md``) and the Inter
fonts a PDF report is drawn with (``report_templates/fonts``, SIL OFL 1.1, see
``FONTS.md``)."""

from __future__ import annotations

from pathlib import Path
from typing import Final, Literal

from mapi_spec.errors import ErrorCode, MapiError

__all__ = ["FONT_BOLD", "FONT_REGULAR", "ROOT", "background", "font_files"]

ROOT: Final = Path(__file__).resolve().parent.parent / "report_templates"
FONT_REGULAR: Final = "Inter"
FONT_BOLD: Final = "Inter-SemiBold"
_FONT_FILES: Final = {FONT_REGULAR: "Inter-Regular.ttf", FONT_BOLD: "Inter-SemiBold.ttf"}

BackgroundImage = Literal["cover", "section", "content"]


def _packaged(path: Path) -> Path:
    if not path.is_file():
        raise MapiError(
            f"the runner image does not hold {path.name!r} of the report templates",
            code=ErrorCode.INTERNAL_ERROR,
        )
    return path


def background(template: str, image: BackgroundImage) -> Path:
    """The background picture ``image`` of the built-in template ``template``."""
    return _packaged(ROOT / template / f"{image}.jpg")


def font_files() -> dict[str, Path]:
    """Font name to its TrueType file."""
    return {name: _packaged(ROOT / "fonts" / file) for name, file in _FONT_FILES.items()}
