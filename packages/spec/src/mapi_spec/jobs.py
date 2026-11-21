"""Run job payloads: what ``RunSpec.spec`` holds for each run kind, plus the input and
output object names shared by the control plane (which writes RunSpecs and reads outputs)
and the runner (which reads RunSpecs and writes outputs).

========== ============================================ ======================================
kind       ``RunSpec.spec``                             inputs (``RunSpec.inputs`` names)
========== ============================================ ======================================
ingest     :class:`IngestJob` (a bare ``IngestMapping`` ``upload`` (the raw file; ``dataset``
           is also accepted)                            is accepted as a fallback); M4
                                                        assemblies: ``upload.<i>`` per source
inspect    :class:`InspectJob` (M4)                     ``upload``; output ``inspection.json``
describe   :class:`DescribeJob`                         none
validate   a ``ModelSpec`` document                     ``dataset``, optional ``schema``,
                                                        ``side.<name>``
fit        a ``ModelSpec`` document                     ``dataset``, optional ``schema``,
                                                        ``side.<name>``
score      a ``ScoreRequest`` document, or              ``bundle``, optional
           :class:`ScoreJob`                            ``bundle.manifest``, ``dataset`` (the
                                                        request's ``data``), ``scenario``,
                                                        ``side.<name>``, ``history`` (M3: the
                                                        fit dataset, for ``carry_last`` /
                                                        ``seasonal_naive`` future covariates)
evaluate   :class:`EvaluateJob`                         ``bundle``, ``dataset``, ...
derive     :class:`DeriveJob`                           ``bundle``, ``dataset``, ``side.<name>``
render     :class:`RenderJob`                           ``plots`` (a ``plots.json``); v0.18:
                                                        none for a recipe preview (``recipe``
                                                        set), output ``preview/plot.json``
translate_ :class:`~mapi_spec.calibration.Prior-         ``dataset``, optional ``schema``,
priors     TranslationJob` (M3)                         ``side.<name>``; output ``priors.json``
workflow_  :class:`~mapi_spec.workflow.WorkflowNode-    ``in.<port>.<k>`` (each bound input);
node       Job` (M3.5)                                  output ``node_result.json``
explore    :class:`~mapi_spec.explore.ExploreJob`       ``dataset`` (+ ``schema``) or
           (M3.5)                                       ``bundle``, ``bundle.manifest``,
                                                        ``compare.<k>``; output ``ui/explore/``
optimize   :class:`~mapi_spec.optimize.OptimizeJob`     ``bundle``, ``bundle.manifest``; output
           (M3.5)                                       ``optimize.json``
governance :class:`~mapi_spec.governance.Governance-    ``bundle``, ``bundle.manifest``,
           Job` (M3.5)                                  ``dataset``, optional ``evaluation``
                                                        (+ ``evaluation.manifest``); output
                                                        ``governance.json``
plugin_    :class:`PluginInspectJob` (v0.19)            ``plugin.whl`` (the uploaded wheel, read
inspect                                                 as an archive, never imported); output
                                                        ``plugin/inspection.json``
plugin_    :class:`PluginDescribeJob` (v0.19)           none (the wheel is mounted as an
describe                                                overlay from ``RunSpec.overlays``);
                                                        output ``plugin/describe.json``
template_  :class:`~mapi_spec.reports.TemplateCheck-    ``template`` (the uploaded file, read as
check      Job` (v0.23)                                 data); output ``template/inspection.json``
                                                        and, when accepted, the checked copy
                                                        and a sample report
report     :class:`~mapi_spec.reports.ReportJob`        ``plots`` (a ``plots.json``),
           (v0.23)                                      ``chart.<i>.plotdata.<n>``,
                                                        ``chart.<i>.png``, ``template`` (a stored
                                                        template); outputs
                                                        ``report/report.<format>`` and
                                                        ``report/report.json``
========== ============================================ ======================================

``workflow`` runs are parents (the orchestrator walks the DAG) and never execute.

Datasets are single-object ``*.zarr.zip`` files (M4: a tree dataset is a ``data.tree.zip``
with a ``tree_schema.json``; see :mod:`mapi_spec.tree`). A dataset's raw schema comes from the
``schema`` input, else the zarr root attribute ``mapi_schema`` (written by ingest), else it is
inferred. ``bundle`` is the ``bundle.zarr.zip`` of a fit and ``bundle.manifest`` the SDK
bundle manifest that the fit uploaded as ``bundle.manifest.json``.

This module is pure Pydantic (no numpy/xarray): the control plane imports it.
"""

from __future__ import annotations

import json
import re
from typing import Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    field_validator,
    model_validator,
)

from mapi_spec._dto import Id, RequestModel, ResponseModel, Sha256, dto_examples
from mapi_spec._types import StrictModel
from mapi_spec.api import IngestMapping
from mapi_spec.calibration import PRIOR_TRANSLATION_OUTPUT, PriorTranslationJob
from mapi_spec.collection import CollectionIngest
from mapi_spec.errors import ErrorCode, MapiError, Problem
from mapi_spec.executor import RunKind
from mapi_spec.explore import ExploreJob
from mapi_spec.governance import GOVERNANCE_OUTPUT, GovernanceJob
from mapi_spec.ingest import (
    MAX_ASSEMBLY_SOURCES,
    MAX_INSPECT_ARRAYS,
    IngestAssembly,
    IngestFormat,
    MffOptions,
)
from mapi_spec.loader import parse_document
from mapi_spec.optimize import OPTIMIZE_OUTPUT, OptimizeJob
from mapi_spec.plots import PlotSpec
from mapi_spec.plugins import (
    PLUGIN_VERSION_ID_RE,
    UPLOAD_NAMESPACE_RE,
    ArchiveLimits,
    upload_dist_name,
)
from mapi_spec.refs import UseRef
from mapi_spec.reports import ReportJob, TemplateCheckJob
from mapi_spec.run import INPUT_BUNDLE, INPUT_DATASET
from mapi_spec.spec import ModelSpec, ScoreRequest
from mapi_spec.tree import MAX_TREE_NODES
from mapi_spec.workflow import NODE_RESULT_OUTPUT, WorkflowNodeJob

__all__ = [
    "BUNDLE_MANIFEST_OUTPUT",
    "DATASET_OUTPUTS",
    "DATASET_SCHEMA_ATTR",
    "DATATREE_OUTPUT",
    "DESCRIBE_OUTPUT",
    "FIT_BUNDLE",
    "FIT_SIDECARS",
    "GOVERNANCE_OUTPUT",
    "INGEST_COLUMNS",
    "INGEST_DATA",
    "INGEST_OPTIONAL",
    "INGEST_SCHEMA",
    "INPUT_BUNDLE",
    "INPUT_BUNDLE_MANIFEST",
    "INPUT_COMPARE_PREFIX",
    "INPUT_DATASET",
    "INPUT_EVALUATION",
    "INPUT_EVALUATION_MANIFEST",
    "INPUT_EXTEND_BASE",
    "INPUT_HISTORY",
    "INPUT_METRICS_SUFFIX",
    "INPUT_PLOTS",
    "INPUT_SCENARIO",
    "INPUT_SCHEMA",
    "INPUT_UPLOAD",
    "INPUT_UPLOAD_PREFIX",
    "INSPECT_OUTPUT",
    "MAX_PLOT_DATA_INPUTS",
    "NODE_RESULT_OUTPUT",
    "OPTIMIZE_OUTPUT",
    "PLOT_DATA_INPUT_PREFIX",
    "PLOT_EXAMPLES_OUTPUT",
    "PLUGIN_DESCRIBE_OUTPUT",
    "PLUGIN_INPUT",
    "PLUGIN_INSPECTION_OUTPUT",
    "PREVIEW_LABEL",
    "PREVIEW_OUTPUT",
    "PREVIEW_SETTINGS_MAX_BYTES",
    "PRIOR_TRANSLATION_OUTPUT",
    "RENDER_OUTPUT_PREFIX",
    "SCORE_INPUTS",
    "SCORE_OUTPUT",
    "SIDE_TABLE_PREFIX",
    "TREE_DATASET_OUTPUTS",
    "TREE_SCHEMA_OUTPUT",
    "DeriveJob",
    "DescribeJob",
    "EvaluateJob",
    "ExploreJob",
    "GovernanceJob",
    "IngestJob",
    "IngestSource",
    "InspectJob",
    "Job",
    "MetricsSidecar",
    "MffOptions",
    "OptimizeJob",
    "PluginDescribeJob",
    "PluginInspectJob",
    "PriorTranslationJob",
    "RecipePreview",
    "RecipePreviewRequest",
    "RecipePreviewResult",
    "RenderJob",
    "ReportJob",
    "ScoreJob",
    "TemplateCheckJob",
    "WorkflowNodeJob",
    "parse_job",
    "parse_model_job_params",
    "plot_data_input",
    "render_output",
    "side_table_input",
    "upload_input",
]

# ------------------------------------------------------------------------------- input names
INPUT_UPLOAD: Final = "upload"
INPUT_UPLOAD_PREFIX: Final = "upload."
"""M4 (``ingest`` with an :class:`~mapi_spec.ingest.IngestAssembly`): ``upload.<i>`` is the
raw file of source ``i``."""
INPUT_EXTEND_BASE: Final = "base"
"""v0.16 (``ingest`` with ``extend_dim``): the data of the dataset version the new version
extends (a plain ``data.zarr.zip`` written by an earlier ingest)."""
INPUT_SCHEMA: Final = "schema"
INPUT_SCENARIO: Final = "scenario"
INPUT_BUNDLE_MANIFEST: Final = "bundle.manifest"
INPUT_PLOTS: Final = "plots"
INPUT_HISTORY: Final = "history"
"""Score input (M3): the model's fit dataset, from which a forecast extends the covariates
its payload lacks (``ScoreRequest.future_covariates``: ``carry_last``, ``seasonal_naive``)."""
INPUT_EVALUATION: Final = "evaluation"
"""M3.5 (``governance``, ``explore``): the train-only evaluation bundle of an
``evaluate_then_refit`` fit (``evaluation/bundle.zarr.zip``), which holdout benchmarks and
backtests score with."""
INPUT_EVALUATION_MANIFEST: Final = "evaluation.manifest"
INPUT_COMPARE_PREFIX: Final = "compare."
"""M3.5 (``explore``): ``compare.<k>`` (+ ``compare.<k>.manifest``) are the bundles of the
other model versions in a comparison, in request order."""
INPUT_METRICS_SUFFIX: Final = ".metrics"
"""v0.10 (``explore``): ``<bundle input>.metrics`` (``bundle.metrics``,
``compare.<k>.metrics``) is the ``metrics.json`` sidecar of that bundle (holdout metrics and
elpd estimates), which the bundle archive does not hold."""
SIDE_TABLE_PREFIX: Final = "side."
PLOT_DATA_INPUT_PREFIX: Final = "plotdata."
"""``render`` runs: a ``data_ref`` dataset whose ``path`` is ``plotdata.<n>`` is read from the
run input of the same name (the control plane pins the bundle object it points at)."""
MAX_PLOT_DATA_INPUTS: Final = 64
RENDER_OUTPUT_PREFIX: Final = "renders/"
"""``render`` runs write ``renders/<plot id>.<format>``."""

SCORE_INPUTS: Final = {"data": INPUT_DATASET, "scenario": INPUT_SCENARIO}
"""``ScoreRequest`` dataset fields → the input name the runner reads them from."""

_SIDE_NAME = re.compile(r"^[a-z][a-z0-9_\-]{0,57}$")


def plot_data_input(index: int) -> str:
    """The run input (and ``data_ref`` path) of a render run's ``index``-th external dataset."""
    if not 0 <= index < MAX_PLOT_DATA_INPUTS:
        raise ValueError(f"a render run takes at most {MAX_PLOT_DATA_INPUTS} data inputs")
    return f"{PLOT_DATA_INPUT_PREFIX}{index}"


def render_output(plot_id: str, fmt: str) -> str:
    """``renders/<plot id>.<format>``: the object a render run writes for one plot."""
    return f"{RENDER_OUTPUT_PREFIX}{plot_id}.{fmt}"


def upload_input(index: int) -> str:
    """The input name of assembly source ``index`` (``upload.<index>``; M4)."""
    if not 0 <= index < MAX_ASSEMBLY_SOURCES:
        raise ValueError(f"an assembly has at most {MAX_ASSEMBLY_SOURCES} sources")
    return f"{INPUT_UPLOAD_PREFIX}{index}"


def side_table_input(name: str) -> str:
    """The input name of side table ``name`` (``side.<name>``)."""
    if not _SIDE_NAME.match(name):
        raise MapiError(
            f"side table name {name!r} cannot be used as an input name",
            code=ErrorCode.SCHEMA_INVALID,
        )
    return SIDE_TABLE_PREFIX + name


DATASET_SCHEMA_ATTR: Final = "mapi_schema"
"""Root attribute of a ``*.zarr.zip`` dataset holding its raw ``DataSchema`` as JSON. Ingest
writes it; uploads of self-describing datasets may carry it (dim policies, roles, units) —
otherwise ingest infers a schema (every dim ``fixed``, every variable a ``covariate``)."""

# ------------------------------------------------------------------------------ output names
INGEST_DATA: Final = "data.zarr.zip"
INGEST_SCHEMA: Final = "schema.json"
INGEST_COLUMNS: Final = "columns.json"
INGEST_OPTIONAL: Final = ("summary.json", "profile.json", "preview.json", INGEST_COLUMNS)
DATASET_OUTPUTS: Final = (INGEST_DATA, INGEST_SCHEMA, *INGEST_OPTIONAL)
"""What an ingest run uploads: the data, its ``DataSchema``, its ``DataSummary`` (used for
CoordPlan checks of score payloads), the profile, the UI preview and (M3) ``columns.json``:
one :class:`~mapi_spec.guided.ColumnProfile` per column of the uploaded table (for MFF
uploads: per pivoted ``VariableName``), which Guided role detection reads."""

DATATREE_OUTPUT: Final = "data.tree.zip"
"""M4: the data of a tree-layout version (an ``xr.DataTree`` zarr zip, written with
``mapi_sdk.wire.write_datatree_zip``). A tree version also writes ``schema.json`` (the root
node's schema, possibly empty) so readers that predate trees fail soft."""
TREE_SCHEMA_OUTPUT: Final = "tree_schema.json"
"""M4: the :class:`~mapi_spec.tree.TreeSchema` of a tree-layout version."""
TREE_DATASET_OUTPUTS: Final = (DATATREE_OUTPUT, TREE_SCHEMA_OUTPUT, INGEST_SCHEMA, *INGEST_OPTIONAL)
"""What an ingest run uploads for a tree-layout version (dataset-layout versions keep
:data:`DATASET_OUTPUTS`)."""
INSPECT_OUTPUT: Final = "inspection.json"
PLUGIN_INPUT: Final = "plugin.whl"
"""v0.19: the input name of the uploaded wheel of a ``plugin_inspect`` run."""
PLUGIN_INSPECTION_OUTPUT: Final = "plugin/inspection.json"
"""v0.19: the :class:`~mapi_spec.plugins.PluginInspection` of a ``plugin_inspect`` run."""
PLUGIN_DESCRIBE_OUTPUT: Final = "plugin/describe.json"
"""v0.19: the :class:`~mapi_spec.plugins.PluginDescribe` of a ``plugin_describe`` run."""
"""M4: the :class:`~mapi_spec.ingest.UploadInspection` an ``inspect`` run writes."""

FIT_BUNDLE: Final = "bundle.zarr.zip"
FIT_SIDECARS: Final = ("diagnostics.json", "metrics.json", "plots.json", "coords.json")
"""JSON sidecars of a fit: ``list[Diagnostic]``, :class:`MetricsSidecar`, ``list[PlotSpec]``
and the fit coordinates ``{stage: {dim: CoordSummary}}`` (``ScoreMetadata.fit_coords``)."""
BUNDLE_MANIFEST_OUTPUT: Final = "bundle.manifest.json"
"""The SDK bundle manifest (content hashes, lineage). ``manifest.json`` is reserved for the
runner's :class:`~mapi_spec.run.OutputManifest`."""

DESCRIBE_OUTPUT: Final = "catalog.json"
PLOT_EXAMPLES_OUTPUT: Final = "plot_examples.json"
"""Optional output of a describe run: :class:`~mapi_spec.plots.PlotExamples`."""
SCORE_OUTPUT: Final = "score.zarr.zip"
PREVIEW_OUTPUT: Final = "preview/plot.json"
"""v0.18: the sanitized PlotSpec of a recipe preview (a render run with ``recipe`` set)."""
PREVIEW_LABEL: Final = "mapi.preview"
"""v0.18: the run label holding a recipe preview's cache key (indexed for render runs)."""
PREVIEW_SETTINGS_MAX_BYTES: Final = 4096
"""v0.18: the largest settings object of a recipe preview (compact JSON)."""


# ------------------------------------------------------------------------------------- jobs


class IngestSource(StrictModel):
    """What the uploader declared about the raw file (informational; never trusted)."""

    filename: str = Field(..., min_length=1, max_length=255)
    content_type: str | None = Field(None, max_length=255)
    size_bytes: int | None = Field(None, ge=0)


class IngestJob(StrictModel):
    """An ingest run: an explicit column mapping, the MFF preset, an assembly of uploads (M4)
    or an image collection (v0.15, :class:`~mapi_spec.collection.CollectionIngest`).

    From M3 the mapping itself may name a preset (``mapping.preset``: ``mff`` or
    ``meridian``, with its options in the mapping); the top-level
    ``preset``/``mff`` pair stays for v0.2 callers.
    """

    mapping: IngestMapping | None = None
    preset: Literal["mff"] | None = None
    mff: MffOptions = Field(default_factory=MffOptions)
    preview_rows: int = Field(50, ge=1, le=1000)
    max_rows: int = Field(50_000_000, ge=1)
    max_columns: int = Field(
        4096, ge=1, le=100_000, description="M3: columns of a tabular upload (MFF: variables)"
    )
    max_cell_chars: int = Field(
        4096, ge=16, le=1_048_576, description="M3: characters in one text cell or header"
    )
    max_decompression_ratio: float = Field(
        50.0,
        gt=1,
        le=10_000,
        description="M3: uncompressed / stored bytes of a compressed upload (gzip CSV, "
        "Parquet, zarr zip, netCDF)",
    )
    max_uncompressed_bytes: int = Field(
        8 * 1024**3, ge=1, description="M3: uncompressed bytes of an upload, in any format"
    )
    dataset: str | None = Field(
        None, max_length=512, description="dataset://project/name@vN being created (lineage)"
    )
    source: IngestSource | None = None
    # M4 fields are left out of serialized jobs unless used, so older runners keep
    # accepting the jobs they understand
    assembly: IngestAssembly | None = Field(
        None,
        description="M4: a multi-file version (inputs upload.<i>, one per source)",
        exclude_if=lambda v: v is None,
    )
    max_nodes: int = Field(
        MAX_TREE_NODES,
        ge=1,
        le=MAX_TREE_NODES,
        description="M4: nodes of a tree dataset",
        exclude_if=lambda v: v == MAX_TREE_NODES,
    )
    max_sources: int = Field(
        MAX_ASSEMBLY_SOURCES,
        ge=1,
        le=MAX_ASSEMBLY_SOURCES,
        description="M4: sources of an assembly",
        exclude_if=lambda v: v == MAX_ASSEMBLY_SOURCES,
    )
    max_hdf5_objects: int = Field(
        10_000,
        ge=1,
        le=1_000_000,
        description="M4: groups, datasets and links walked in one HDF5 file",
        exclude_if=lambda v: v == 10_000,
    )
    max_ndim: int = Field(
        32, ge=1, le=64, description="M4: dims of one array", exclude_if=lambda v: v == 32
    )
    max_attr_bytes: int = Field(
        65_536,
        ge=64,
        le=16 * 1024**2,
        description="M4: bytes of one attribute value",
        exclude_if=lambda v: v == 65_536,
    )
    collection: CollectionIngest | None = Field(
        None,
        description="v0.15: an image collection (inputs manifest, part.<i>, base.*)",
        exclude_if=lambda v: v is None,
    )
    extend_dim: str | None = Field(
        None,
        max_length=128,
        description="v0.16: the new version is the dataset of input 'base' plus the upload's "
        "labels along this dim (an upload label replaces the base's); it keeps the base's "
        "schema, and is validated with it",
        exclude_if=lambda v: v is None,
    )

    @model_validator(mode="after")
    def _one_of(self) -> IngestJob:
        given = sum(
            x is not None for x in (self.mapping, self.preset, self.assembly, self.collection)
        )
        if given != 1:
            raise ValueError("give exactly one of 'mapping', 'preset', 'assembly' or 'collection'")
        if self.extend_dim is not None and self.mapping is None:
            raise ValueError("'extend_dim' extends a base dataset with one mapped upload")
        if self.assembly is not None and len(self.assembly.sources) > self.max_sources:
            raise ValueError(f"the assembly has more than max_sources ({self.max_sources})")
        return self


class InspectJob(StrictModel):
    """An ``inspect`` run (M4): list the groups and arrays of the ``upload`` input from its
    metadata (after the HDF5 safety checks), never its array data. Output:
    ``inspection.json`` (:class:`~mapi_spec.ingest.UploadInspection`)."""

    format: IngestFormat | None = Field(None, description="Default: sniffed from the bytes")
    max_arrays: int = Field(MAX_INSPECT_ARRAYS, ge=1, le=MAX_INSPECT_ARRAYS)
    max_hdf5_objects: int = Field(10_000, ge=1, le=1_000_000)
    max_ndim: int = Field(32, ge=1, le=64)
    max_attr_bytes: int = Field(65_536, ge=64, le=16 * 1024**2)
    max_uncompressed_bytes: int = Field(8 * 1024**3, ge=1)
    source: IngestSource | None = None


class DescribeJob(StrictModel):
    """A describe run exports the image's catalog (``catalog.json``)."""

    image_digest: str | None = Field(
        None,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="The image digest the catalog is cached under by the control plane",
    )


class PluginInspectJob(StrictModel):
    """A ``plugin_inspect`` run (v0.19): check the uploaded wheel (input ``plugin.whl``) as an
    archive, never extracting or importing it. Output ``plugin/inspection.json``."""

    kind: Literal["plugin_inspect"] = "plugin_inspect"
    plugin_version_id: str = Field(..., pattern=PLUGIN_VERSION_ID_RE)
    namespace: str = Field(..., pattern=UPLOAD_NAMESPACE_RE)
    dist_name: str = Field(..., max_length=64, description="The PEP 503 form of the namespace")
    version: str = Field(..., min_length=1, max_length=64)
    expected_sha256: Sha256 = Field(..., description="The sha256 the control plane stored")
    limits: ArchiveLimits = Field(default_factory=ArchiveLimits)

    @model_validator(mode="after")
    def _dist(self) -> PluginInspectJob:
        if self.dist_name != upload_dist_name(self.namespace):
            raise ValueError("dist_name must be the PEP 503 form of the namespace")
        return self


class PluginDescribeJob(StrictModel):
    """A ``plugin_describe`` run (v0.19): mount the overlay, export its catalog entries, run
    the kits (data kits on toy fixtures when ``data_kits``) and render the recipe examples.
    Output ``plugin/describe.json``."""

    kind: Literal["plugin_describe"] = "plugin_describe"
    plugin_version_id: str = Field(..., pattern=PLUGIN_VERSION_ID_RE)
    namespace: str = Field(..., pattern=UPLOAD_NAMESPACE_RE)
    overlay_sha256: Sha256
    data_kits: bool = True
    data_check_timeout_s: int = Field(120, ge=1, le=3600)


class ScoreJob(StrictModel):
    """A score run: the request plus runner-side options."""

    request: ScoreRequest
    plots: list[str] | None = Field(
        None, description="Plot recipes to render from the result (default: by mode)"
    )
    max_draws: int | None = Field(None, ge=0)


class EvaluateJob(StrictModel):
    """Evaluate a bundle on ``dataset`` (default request: the fit-time evaluation request;
    default data: the dataset version the model was fitted on)."""

    request: ScoreRequest | None = None
    metrics: list[str] | None = Field(None, max_length=64)


class DeriveJob(StrictModel):
    """Compute declared derived quantities of a bundle over the ``dataset`` input."""

    names: list[str] = Field(..., min_length=1, max_length=32)
    draws: int | None = Field(None, ge=1)
    data: str | None = Field(
        None,
        max_length=512,
        description="dataset://… to derive over (default: the model's fit dataset)",
    )


def _settings_size(v: dict[str, JsonValue]) -> dict[str, JsonValue]:
    size = len(json.dumps(v, separators=(",", ":"), ensure_ascii=False).encode())
    if size > PREVIEW_SETTINGS_MAX_BYTES:
        raise ValueError(f"settings are larger than {PREVIEW_SETTINGS_MAX_BYTES} bytes")
    return v


class RecipePreview(StrictModel):
    """v0.18: render a plot recipe's own example data with ``settings`` (the recipe
    playground). The runner merges ``settings`` over the example's options, validates them
    with the recipe's settings model, sanitizes the result and writes :data:`PREVIEW_OUTPUT`.
    No dataset is read."""

    ref: str = Field(..., max_length=200, examples=["core.ppc_fan@1.0.0"])
    settings: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("ref")
    @classmethod
    def _ref(cls, v: str) -> str:
        UseRef.parse(v)
        return v

    @field_validator("settings")
    @classmethod
    def _size(cls, v: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return _settings_size(v)


class RenderJob(StrictModel):
    """Render plots from a ``plots.json`` to static images (``renders/<plot id>.<format>``).

    ``pdf`` (M3) and an explicit ``width``/``height`` in CSS pixels (before ``scale``) are
    for reports; Vega-Lite renders with vl-convert, Plotly with kaleido, in the sandbox.

    v0.18: with ``recipe`` set the run is a recipe preview instead (``plots`` must be
    unset): it writes only :data:`PREVIEW_OUTPUT`.
    """

    plots: list[str] | None = Field(None, description="Plot ids (default: all)")
    format: Literal["png", "svg", "pdf"] = "png"
    scale: float = Field(2.0, gt=0, le=8)
    width: int | None = Field(None, ge=16, le=4096)
    height: int | None = Field(None, ge=16, le=4096)
    recipe: RecipePreview | None = Field(None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _one_source(self) -> RenderJob:
        if self.recipe is not None and self.plots is not None:
            raise ValueError("a recipe preview renders the recipe's example: leave plots unset")
        return self


class RecipePreviewRequest(RequestModel):
    """``POST /v1/catalog/plots/{plot_id}/{version}:preview``: the recipe settings to try
    (validated against the recipe's catalog ``settings_schema`` before any run)."""

    settings: dict[str, JsonValue] = Field(default_factory=dict)

    model_config = dto_examples({"settings": {"title": "Sales: fit and forecast", "var": "y"}})

    @field_validator("settings")
    @classmethod
    def _size(cls, v: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return _settings_size(v)


class RecipePreviewResult(ResponseModel):
    """A recipe preview: done (``plot`` set, or ``problem`` when the run failed) or still
    running (``run_id`` to poll). ``cached``: served from an earlier run with the same key."""

    run_id: Id | None = None
    cached: bool = False
    done: bool
    plot: PlotSpec | None = None
    problem: Problem | None = None

    model_config = dto_examples(
        {"run_id": "run_01jaf3q2x8m9v7k5h4g3f2e1d0", "cached": False, "done": False},
        {"run_id": None, "cached": True, "done": True, "plot": None, "problem": None},
    )


Job = (
    IngestJob
    | InspectJob
    | DescribeJob
    | ModelSpec
    | ScoreJob
    | EvaluateJob
    | DeriveJob
    | RenderJob
    | PriorTranslationJob
    | WorkflowNodeJob
    | ExploreJob
    | OptimizeJob
    | GovernanceJob
    | PluginInspectJob
    | PluginDescribeJob
    | TemplateCheckJob
    | ReportJob
)


class MetricsSidecar(BaseModel):
    """``metrics.json`` as the control plane reads it: holdout metric values (``None`` when a
    metric could not be computed) and why metrics were skipped. Unknown fields are ignored so
    the SDK's report can grow."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    values: dict[str, float | None] = Field(default_factory=dict, max_length=256)
    skipped: dict[str, str] = Field(default_factory=dict, max_length=256)
    n_holdout: int = Field(0, ge=0)

    def finite(self) -> dict[str, float]:
        """The metrics that have a finite value."""
        return {
            k: v
            for k, v in self.values.items()
            if v is not None and v == v and v not in (float("inf"), float("-inf"))
        }


def _invalid(kind: RunKind, exc: Exception, pointer: str = "/spec") -> MapiError:
    return MapiError(
        f"the {kind.value} run's spec is invalid",
        code=ErrorCode.SCHEMA_INVALID,
        pointer=pointer,
        untrusted_text=str(exc)[:8000],
    )


_MODEL_JOBS: dict[RunKind, type[EvaluateJob | DeriveJob | RenderJob]] = {
    RunKind.EVALUATE: EvaluateJob,
    RunKind.DERIVE: DeriveJob,
    RunKind.RENDER: RenderJob,
}


def parse_model_job_params(
    kind: RunKind, params: dict[str, Any]
) -> EvaluateJob | DeriveJob | RenderJob:
    """Validate the ``params`` of an ``evaluate``/``derive``/``render`` run request."""
    model = _MODEL_JOBS.get(kind)
    if model is None:
        raise MapiError(
            f"{kind.value} runs take no params", code=ErrorCode.SCHEMA_INVALID, pointer="/params"
        )
    try:
        return model.model_validate(params)
    except (ValidationError, ValueError) as exc:
        raise _invalid(kind, exc, "/params") from None


def parse_job(kind: RunKind, spec: dict[str, Any]) -> Job:
    """Parse ``RunSpec.spec`` for ``kind`` (raises ``MapiError(SCHEMA_INVALID)``)."""
    try:
        if kind is RunKind.INGEST:
            if "format" in spec:
                return IngestJob(mapping=IngestMapping.model_validate(spec))
            return IngestJob.model_validate(spec)
        if kind is RunKind.INSPECT:
            return InspectJob.model_validate(spec)
        if kind is RunKind.DESCRIBE:
            return DescribeJob.model_validate(spec)
        if kind in (RunKind.FIT, RunKind.VALIDATE):
            doc = parse_document(dict(spec))
            if not isinstance(doc, ModelSpec):
                raise ValueError("expected a ModelSpec document")
            return doc
        if kind is RunKind.SCORE:
            if spec.get("kind") == "ScoreRequest":
                return ScoreJob(request=ScoreRequest.model_validate(spec))
            return ScoreJob.model_validate(spec)
        if kind is RunKind.EVALUATE:
            if spec.get("kind") == "ScoreRequest":
                return EvaluateJob(request=ScoreRequest.model_validate(spec))
            return EvaluateJob.model_validate(spec)
        if kind is RunKind.DERIVE:
            return DeriveJob.model_validate(spec)
        if kind is RunKind.RENDER:
            return RenderJob.model_validate(spec)
        if kind is RunKind.TRANSLATE_PRIORS:
            job = PriorTranslationJob.model_validate(spec)
            doc = parse_document(dict(job.spec))
            if not isinstance(doc, ModelSpec):
                raise ValueError("expected a ModelSpec document")
            return job
        if kind is RunKind.WORKFLOW_NODE:
            return WorkflowNodeJob.model_validate(spec)
        if kind is RunKind.EXPLORE:
            return ExploreJob.model_validate(spec)
        if kind is RunKind.OPTIMIZE:
            return OptimizeJob.model_validate(spec)
        if kind is RunKind.GOVERNANCE:
            return GovernanceJob.model_validate(spec)
        if kind is RunKind.PLUGIN_INSPECT:
            return PluginInspectJob.model_validate(spec)
        if kind is RunKind.PLUGIN_DESCRIBE:
            return PluginDescribeJob.model_validate(spec)
        if kind is RunKind.TEMPLATE_CHECK:
            return TemplateCheckJob.model_validate(spec)
        if kind is RunKind.REPORT:
            return ReportJob.model_validate(spec)
    except (ValidationError, ValueError) as exc:
        raise _invalid(kind, exc) from None
    except MapiError:
        raise
    raise NotImplementedError(
        f"{kind.value!r} runs are fan-out parents: the orchestrator runs their children"
    )
