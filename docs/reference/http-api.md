# HTTP API (v1) <span class="mapi-badge">v0.2</span>

This page describes the platform API of v0.2 (milestone M1, the local vertical slice). Each
request body and each response body is a Pydantic model in
[`mapi_spec.api`](api/spec.md#rest-dtos). The server serves an OpenAPI 3.1 document that it
makes from those models. Each model has examples. The endpoint table on this page agrees with
`mapi_spec.api.M1_ENDPOINTS`. If the two are different, a test fails.

| See also | |
|---|---|
| [OpenAPI explorer](openapi.md) | The OpenAPI 3.1 document, which you can browse, with all schemas and examples ([full screen](openapi-viewer.html)) |
| [HTTP API guide](../guides/http-api.md) | The main flow with `curl` and `jq`: upload, validate, fit, follow, score |
| [Python client](../guides/python-client.md) | The same flow with `mapi_client` |

!!! info "M1 is single-tenant"
    A local installation has one tenant and one project. Their names are `default`. Each
    resource has a `tenant_id` and a `project_id`, and each storage key starts with
    `t/{tenant}/`. Thus, the multi-tenancy of v0.3 adds row-level security and does not change
    the schema. M1 has no authentication. The API listens only on `127.0.0.1`.
    [Multi-tenant API](#multi-tenant-api) describes the tenants, sign-in, tokens and quotas
    that v0.3 adds.

## Conventions

| Topic | Rule |
|---|---|
| Base URL | `http://127.0.0.1:8000` locally. Resource paths start with `/v1`. |
| Bodies | `application/json` (UTF-8). The spec text is a string field (`yaml`) in the JSON. |
| Unknown fields | Request bodies **reject** unknown fields (`SCHEMA_INVALID`). Clients **ignore** unknown response fields. Thus, the server can add fields and not make a new version. |
| Timestamps | RFC 3339, with a timezone, in UTC (`2026-10-15T09:30:00Z`). |
| Ids | `<prefix>_<26 lowercase Crockford base32>`, with the ULID layout. You can sort them by the time of creation (`run_01jaf3q2x8m9v7k5h4g3f2e1d0`). The prefixes are `ds`, `upl`, `spc`, `run`, `mdl` and `mv`. Projects and tenants use slugs (`default`). |
| Durations | `"45m"`, `"1h30m"`, `"90s"`. |
| Actions | Actions that are not CRUD use a colon suffix: `POST /v1/runs/{run_id}:cancel`. |
| Untrusted text | Log lines, tracebacks and plugin messages occur only in `untrusted_text` or `LogLine.line`. Render them as text. Do not render them as HTML or markdown. |

### Errors

Each error is an [RFC 7807](https://www.rfc-editor.org/rfc/rfc7807) problem document
(`application/problem+json`, model `mapi_spec.Problem`). It has a stable `code`:

```json
{
  "type": "urn:mapi:error:LEAKAGE_RISK",
  "title": "A stateful step runs before the split",
  "status": 422,
  "code": "LEAKAGE_RISK",
  "detail": "validation failed with 1 error; first at /pipeline/2: …",
  "errors": [
    {"code": "LEAKAGE_RISK", "severity": "error", "pointer": "/pipeline/2",
     "message": "stateful step 'scale_y' runs before the split"}
  ]
}
```

- Incorrect request bodies, path parameters and query parameters return **422
  `SCHEMA_INVALID`**. Each problem goes in `errors[]`, with an RFC 6901 `pointer` into the
  request (`/body/kind`, `/query/limit`).
- All endpoints can also return `RATE_LIMITED` (429), `INTERNAL_ERROR` (500) and
  `INFRA_ERROR` (503). The table does not show these codes again.
- [Error codes](generated/error-codes.md) has the full list of codes and their HTTP statuses.

### Pagination

List endpoints return `Page[T]`:

```json
{"items": [ … ], "next_cursor": "eyJpZCI6InJ1bl8wMWphZiJ9"}
```

- To get the next page, send `?limit=` (default 50, maximum 200) and `?cursor=<next_cursor>`.
  A `null` cursor tells you that the current page is the last page.
- Cursors are opaque. A cursor is valid only for the same list and the same filters.
- The items are in order of id, with the newest item first.

### Idempotency

`POST /v1/runs`, `…:score`, `…:retry`, `…:dry-run` and `POST …/versions` (ingest) accept an
`Idempotency-Key` header. The key has 1–255 printable ASCII characters. Its scope is the
project, and the server keeps it for 24 hours:

| Situation | Response |
|---|---|
| First request with the key | The usual response, for example `201 Created` with the `Run` |
| Same key, same body (the bytes are equal after canonical JSON) | **`200 OK`** with the resource that the first request made. The server does not make a second run. |
| Same key, different body | **`409 IDEMPOTENCY_CONFLICT`** |
| Same key while the first request is in progress | `409 CONFLICT`. Try again later. |

Clients must make one key for each user intent, for example a UUIDv4 when the user clicks
**Fit**. They must use that key again on each network retry.

### Long-running work and `Prefer: wait`

Runs are asynchronous. When you make a run, the response gives the `Run` immediately, in the
state `created` or `queued`. `POST /v1/models/{model_id}/versions/{version}:score` also
obeys the [RFC 7240](https://www.rfc-editor.org/rfc/rfc7240) header `Prefer: wait=N`. The
maximum value of N is 60 seconds:

- If the score run gets to a terminal state in N seconds, the response is **200** with
  `ScoreCallResult{done: true, run, outputs: [ArtifactLink…]}`.
- If not, the response is **202** with `done: false` and the run. Follow the run with
  `GET /v1/runs/{run_id}` or with its event stream.
- The response header `Preference-Applied: wait=N` gives the wait time that the server used.

### Forecasts with actuals

A `forecast` request (on a model version or on an endpoint) can send **actuals**. Actuals are
target values for periods after the fit, or new values for the last periods of the fit. The
request can also send the **periods to forecast**, with an empty target. The model uses its
fitted parameters to update its state with the actuals. Then it forecasts from the last
actual. The model does not estimate its parameters again.
[Forecasts with actuals](../concepts/forecasting-with-actuals.md) gives the rules, the plugin
hook and examples.

- The model forecasts exactly the periods after the last actual that have an empty target.
  When the payload ends with an actual, the model adds `horizon.periods` periods after it.
- `ScoreCallResult.summary.conditioning` (`ForecastConditioning`) tells what the model used
  to condition each forecast. It has `fit_end`, `conditioned`, `n_actuals`,
  `actuals_through`, `revised`, `horizon_source` (`rows` or `horizon`), details for each
  series and a plain `message`.
- A model without `capabilities.conditions_on_actuals` refuses actuals with
  **422 `ACTUALS_NOT_SUPPORTED`**. The suggested action is to fit again with the new data, or
  to keep the target empty.
- Gaps that the model cannot filter, and actuals without their drivers, give
  **422 `ACTUALS_INVALID`**.
- `EndpointSchema.actuals_example` is a forecast call that you can use immediately. It has
  inline data for the periods after the fit, and all values are empty. Endpoints have this
  example only when their model conditions on actuals.

## Run events (server-sent events)

`GET /v1/runs/{run_id}/events` has two representations:

- **`Accept: text/event-stream`**: a live SSE stream.
- **All other `Accept` values**: a JSON `Page[RunEventView]` of the persisted events. To read
  the events after a given id, send `?after=<id>`.

The stream sends these frames, in this order:

1. `event: snapshot` with the full `Run` JSON. It is the first frame on each connection. It
   has no `id:`.
2. A replay of the persisted events that have an `id` greater than the request header
   `Last-Event-ID`. If the request has no header, the replay starts from the start. Each
   replayed frame has `id: <RunEventView.id>`. The ids increase for each run. Thus, a client
   that connects again continues exactly where it stopped. This is also true after the
   60-minute request limit on Cloud Run.
3. Live frames when the events occur: `state`, `progress`, `log`, `diagnostic`, `warning`,
   `checkpoint`, `metric`, `complete` and `error`. The `data:` of each frame is one line of
   compact JSON (`RunEventView`). From v0.11, the stream also sends `tracking` frames (see
   [Run tracking](#run-tracking)).
4. `event: end` when the run is terminal (data: the final `Run`). Then the server closes the
   stream. A client that gets `end` must not connect again.

When the state, the name or the note of the run changes, the server also sends a new
`event: snapshot` (no `id:`).
Thus, a client can show the latest `Run` again and does not have to assemble it from events.
The server does *not* persist `progress` and `log` frames. It sends them live without an
`id:` (data: `{run_id,
attempt, seq, ts, type, payload}`) and does not replay them. `Last-Event-ID` applies only to
persisted events. From v0.11, the payload of a `log` frame also has `level` and `fields` when
the line has stream `user`.

Between events, the server writes a heartbeat comment (`: keepalive`) each 15 seconds. The
first frame also has `retry: 3000`.

An open stream does a check of the credential of its caller again each minute
(`MAPI_SSE_REAUTH_S`). The server closes the stream without `end` in these conditions:

- The token is revoked or expired.
- The session has ended.
- The caller does not have access to the project now.

Then the new connection gets `401` or `403`. Clients must stop at that point and not try
again.

The server combines progress frames into a maximum of one frame each 2–5 seconds. The server
persists only state changes, warnings, diagnostics, checkpoints, metrics and terminal events.
Only these events can replay. A client that connects again gets the latest progress from the
`snapshot` frame. To get the log lines in pages, use `GET /v1/runs/{run_id}/logs`.

```text
retry: 3000
event: snapshot
data: {"id":"run_01jaf3q2x8m9v7k5h4g3f2e1d0","state":"running", …}

id: 17
event: state
data: {"id":17,"run_id":"run_01jaf3q2x8m9v7k5h4g3f2e1d0","attempt":1,"seq":3,"type":"state", …}

: keepalive

```

## Endpoints

The columns: **Request** and **Response** are DTO names in `mapi_spec.api`, but some are
catalog or plot models from `mapi_spec`. **Errors** lists the codes that are special to the
endpoint. This table does not show the common codes from the [Errors](#errors) section again.

### Health

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /healthz` | The process is live | — | `Health` | 200 | — |
| `GET /readyz` | The API can connect to Postgres and the object store. If not, it sends 503 with the same body | — | `Health` | 200 | — |

### Projects and catalog

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/projects` | List the projects | — | `Page[Project]` | 200 | — |
| `GET /v1/projects/{project_id}` | Get a project | — | `Project` | 200 | `NOT_FOUND` |
| `GET /v1/catalog` | The full catalog with its digest | — | `CatalogResponse` | 200 | — |
| `GET /v1/catalog/models` | Model plugins | — | `Page[ModelCatalogEntry]` | 200 | — |
| `GET /v1/catalog/models/{model_id}/{version}` | One plugin version (manifest, sanitized schemas, schema template) | — | `ModelCatalogEntry` | 200 | `NOT_FOUND` |
| `GET /v1/catalog/steps` | Steps | — | `Page[StepCatalogEntry]` | 200 | — |
| `GET /v1/catalog/plots` | Plot recipes | — | `Page[PlotCatalogEntry]` | 200 | — |
| `GET /v1/catalog/plots/{plot_id}/{version}/example` | The recipe drawn on synthetic example data (datasets inline), made by the describe run | — | `PlotSpec` | 200 | `NOT_FOUND` |
| `GET /v1/schemas/{name}` | An exported JSON Schema, for example `modelspec.json`. Monaco and JSON Forms use it | — | JSON Schema | 200 | `NOT_FOUND` |

### Datasets

Data goes into the platform in three steps:

1. Create the dataset.
2. `PUT` the file to the signed URL from an upload session. The URL points into the
   quarantine bucket. The API does not see the bytes.
3. Create a version. A **sandboxed ingest run** parses the upload and validates it. Then it
   writes the content-addressed `data.zarr.zip` with its schema, profile and preview.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/datasets` | Create a dataset | `DatasetCreate` | `Dataset` | 201 | `CONFLICT` (the name is in use) |
| `GET /v1/datasets` | List the datasets | — | `Page[Dataset]` | 200 | — |
| `GET /v1/datasets/{dataset_id}` | Get a dataset | — | `Dataset` | 200 | `NOT_FOUND` |
| `POST /v1/datasets/{dataset_id}/uploads` | Get a signed PUT URL into quarantine | `UploadCreate` | `UploadSession` | 201 | `NOT_FOUND`, `PAYLOAD_TOO_LARGE`, `QUOTA_EXCEEDED` |
| `POST /v1/datasets/{dataset_id}/versions` | Ingest an upload as a new version. This starts an `ingest` run. From v0.8, `assembly` makes one version from several uploads ([tree datasets](#m4)). From v0.15, `collection` makes an [image collection](#v015). Accepts `Idempotency-Key`. | `DatasetVersionCreate` | `DatasetVersion` (status `ingesting`) | 202 | `NOT_FOUND`, `CONFLICT` (the upload is not complete, or a version already uses it), `PAYLOAD_TOO_LARGE` (the uploads of an assembly are larger than 5 GB together) |
| `GET /v1/datasets/{dataset_id}/versions` | List the versions | — | `Page[DatasetVersion]` | 200 | `NOT_FOUND` |
| `GET /v1/datasets/{dataset_id}/versions/{version}` | Schema, summary, and references to the profile and the preview | — | `DatasetVersion` | 200 | `NOT_FOUND` |
| `GET /v1/datasets/{dataset_id}/versions/{version}/artifacts/{name}` | Signed URL for `data.zarr.zip`, `schema.json`, `profile.json` or `preview.json`. A tree version (v0.8) has `data.tree.zip` and `tree_schema.json` | — | `ArtifactLink` | 200 | `NOT_FOUND` |

### Specs

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/specs:validate` | Synchronous static validation. It returns all issues at one time with JSON pointers. It also returns the schema at each pipeline stage. | `ValidateRequest` | `ValidateResponse` | 200 | `SPEC_PARSE_ERROR`, `PAYLOAD_TOO_LARGE`, `SCHEMA_INVALID` |
| `POST /v1/specs` | Create a spec and its revision 1 | `SpecCreate` | `SpecDoc` | 201 | `SPEC_PARSE_ERROR`, `PAYLOAD_TOO_LARGE`, `SCHEMA_INVALID`, `CONFLICT` |
| `GET /v1/specs` | List the specs. Each item has its latest revision in `latest` when the text of the spec has at most 32,768 characters (v0.24). A larger spec has `latest: null`; get it with `GET /v1/specs/{spec_id}` | — | `Page[SpecDoc]` | 200 | — |
| `GET /v1/specs/{spec_id}` | Get a spec with its latest revision | — | `SpecDoc` | 200 | `NOT_FOUND` |
| `POST /v1/specs/{spec_id}/revisions` | Add an immutable revision | `SpecRevisionCreate` | `SpecRevision` | 201 | `NOT_FOUND`, `SPEC_PARSE_ERROR`, `PAYLOAD_TOO_LARGE`, `SCHEMA_INVALID`, `CONFLICT` (the `parent_revision` is not the latest) |
| `GET /v1/specs/{spec_id}/revisions` | List the revisions | — | `Page[SpecRevision]` | 200 | `NOT_FOUND` |
| `GET /v1/specs/{spec_id}/revisions/{revision}` | Get one revision | — | `SpecRevision` | 200 | `NOT_FOUND` |
| `POST /v1/specs/{spec_id}/revisions/{revision}:dry-run` | An explicit sandboxed dry run. It is the same as `POST /v1/runs` with `kind: validate`. Accepts `Idempotency-Key`. | — | `Run` | 202 | `NOT_FOUND`, `QUOTA_EXCEEDED` |

How validation gives its results:

- `POST /v1/specs:validate` returns **200 also when the document is not valid**. The result
  is in `ValidateResponse.valid` and `issues`.
- The API uses the statuses that are not 2xx only for requests that it cannot validate. These
  are YAML that it cannot parse, a document that is too large, and a request body that is not
  correct.
- When you create a spec or a revision, the API also stores revisions that are not valid. They
  have `valid: false` and their `issues`. Thus, the editor can save work that is not complete.
- `POST /v1/runs` refuses revisions that are not valid. It uses the code of the first error.
  Examples: `LEAKAGE_RISK`, `UNSEEN_LEVELS`.

### Runs

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/runs` | Submit a run. It returns 200 on an idempotent replay. Accepts `Idempotency-Key`. | `RunCreate` | `Run` | 201 | `NOT_FOUND`, `IDEMPOTENCY_CONFLICT`, `QUOTA_EXCEEDED`, `MODE_NOT_SUPPORTED`, `LEAKAGE_RISK`, `UNSEEN_LEVELS`, `COORD_NOT_ALLOWED`, `HORIZON_EXCEEDS_FIT`, `MISSING_FUTURE_COVARIATE`, `RECURSIVE_UNSUPPORTED` |
| `GET /v1/runs` | List the runs. Filters: `kind`, `state`, `spec_id`. From v0.11 also `parent_run_id`, `name`, `tag`, `filter`, `order_by` and `column` (see [Search runs](#search-runs)) | — | `Page[Run]` | 200 | `SCHEMA_INVALID` (a `filter`, `order_by` or `column` value that is not correct) |
| `GET /v1/runs/{run_id}` | Get a run: state, failure class and problem, attempt, progress snapshot and cost. The cost has placeholders in v0.2. From v0.3, the platform meters it | — | `Run` | 200 | `NOT_FOUND` |
| `GET /v1/runs/{run_id}/events` | An SSE stream or a JSON page of the persisted events (see [Run events](#run-events-server-sent-events)). Accepts `Last-Event-ID`. | — | `Page[RunEventView]` | 200 | `NOT_FOUND` |
| `GET /v1/runs/{run_id}/logs` | The captured log lines. Filters: `attempt`, `stream` and, from v0.11, `level` (the minimum level) and `include_user` (see [Log levels](#log-levels)) | — | `Page[LogLine]` | 200 | `NOT_FOUND` |
| `GET /v1/runs/{run_id}/plots` | The plots that a run rendered (`plots.json`: forecast fans, counterfactual bands, classifier plots). The response comes from the newest attempt that has a verified `plots.json`. Thus succeeded and partial runs have plots, and so do failed or cancelled runs with an earlier partial attempt that wrote plots (v0.10). The plot sanitizer does a check of them at each read. The response does not include rejected plots. The list is empty while no attempt has plots, for example while the run is active. | — | `Page[PlotSpec]` | 200 | `NOT_FOUND`, `INTEGRITY_FAILURE` |
| `POST /v1/runs/{run_id}:cancel` | Request cancellation. It is idempotent. It returns the run in `cancelling`, or in its terminal state if the run is already complete. The API does not change a `finalizing` run and returns it as it is, because its execution is already complete. | — | `Run` | 202 | `NOT_FOUND`, `CONFLICT` |
| `POST /v1/runs/{run_id}:resume` | Resume a `partial` run from its checkpoints (new attempt) | — | `Run` | 202 | `NOT_FOUND`, `CONFLICT` (the run is not `partial`) |
| `POST /v1/runs/{run_id}:retry` | Start a **new** run from a failed run. For example, use the next larger resource class after `RESOURCE_EXHAUSTED`. Accepts `Idempotency-Key`. | `RunRetry` | `Run` | 201 | `NOT_FOUND`, `CONFLICT` (the run did not fail, or it is a workflow, workflow node or governance run. For these, start the workflow again or submit the validation again) |

The fields that `RunCreate` needs change with `kind`:

| `kind` | Required | Not permitted |
|---|---|---|
| `fit`, `validate` (sandboxed dry run) | `spec_id`, `revision` | `model_version_id`, `request` |
| `score` | `model_version_id`, `request` (a `ScoreRequest` document) | `spec_id`, `revision` |
| `evaluate`, `derive`, `render` | `model_version_id` (`params` is optional) | `spec_id`, `revision`, `request` |

`POST /v1/datasets/{dataset_id}/versions` creates the `ingest` runs. In v0.2, you cannot
create `describe` runs, `optimize` runs or the fan-out parents (`sweep`, `backtest`, `sbc`,
`campaign`). [Run protocol](run-protocol.md#run-states) lists the run states and the
transitions between them.

### Models and scoring

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/models` | List the models | — | `Page[Model]` | 200 | — |
| `GET /v1/models/{model_id}` | Get a model | — | `Model` | 200 | `NOT_FOUND` |
| `GET /v1/models/{model_id}/versions` | List the versions | — | `Page[ModelVersion]` | 200 | `NOT_FOUND` |
| `GET /v1/models/{model_id}/versions/{version}` | Signed bundle manifest, diagnostics, scorecard, lineage, metrics | — | `ModelVersion` | 200 | `NOT_FOUND` |
| `GET /v1/models/{model_id}/versions/{version}/artifacts/{name}` | Signed URL for a bundle object or a `ui/…` view. `name` can contain `/` | — | `ArtifactLink` | 200 | `NOT_FOUND`, `INTEGRITY_FAILURE` |
| `POST /v1/models/{model_id}/versions/{version}:score` | Score with replayed preprocessing. Accepts `Prefer: wait=N` (200 if the run is complete, if not 202) and `Idempotency-Key`. `inline` holds `data`/`scenario` that you type in (XrJSON, maximum 5 MB each). The API does a check of them against the inputs of the version. | `ScoreCall` | `ScoreCallResult` | 200 | `NOT_FOUND`, `MODE_NOT_SUPPORTED`, `UNSEEN_LEVELS`, `COORD_NOT_ALLOWED`, `HORIZON_EXCEEDS_FIT`, `MISSING_FUTURE_COVARIATE`, `NON_CONTIGUOUS_EXTENSION`, `CAPABILITY_UNSUPPORTED`, `RECURSIVE_UNSUPPORTED`, `QUOTA_EXCEEDED`, `ACTUALS_NOT_SUPPORTED`, `ACTUALS_INVALID`, `PAYLOAD_TOO_LARGE` |
| `GET /v1/models/{model_id}/versions/{version}/inputs` | The data that a score call can send. This is the input contract (canonical names, variables that the future needs, fitted coordinates) and the input table. Use `?periods=N` (1-200) for the number of periods after the fit | — | `ModelInputSchema` | 200 | `NOT_FOUND`, `CAPABILITY_UNSUPPORTED` |

**Score summaries.** When a score run succeeds, `ScoreCallResult.summary` (`ScoreSummary`)
holds the requested summary as plain tables (the `summary.json` of the run). Each
`ScoreSummaryTable` has the coordinate columns (one for each dim), then one column for each
statistic. `dims` names the coordinate columns, and `time_dim` names the dim that is time
when there is one. A server that predates these two fields leaves them out. The tables are in
the order of their size. If the summary has more than 100 000 cells, `truncated` is `true`. Use the
`score.zarr.zip` output for all the values. From v0.9, the table of a circular output
(`OutputDecl.circular`, for example a direction) has the field `period` (one turn, in the
units of the output). The statistics are then on the circle:

- `mean` is the circular mean, and the intervals are centred on it.
- The mean, the median, the quantiles and the interval bounds are in `[0, period)`. An
  interval with `lower` more than `upper` crosses the seam (from 350 to 10 degrees).
- `sd` is the circular standard deviation.

Other tables do not have the field. Refer to [Circular outputs](sdk.md#circular-outputs).

A score call needs data. If the request has no `data`, no `inline` values, no `scenario` and
no `horizon`, the API refuses it with **422 `SCHEMA_INVALID`** at `/data` ("the score request
has no data"). A mode that the model does not support gives **422 `MODE_NOT_SUPPORTED`**.

The API makes artifact links only after two checks are satisfactory:

1. The authorization check.
2. The verification of the **signed bundle manifest** of the model version. The tenant, model
   version, digests and object generations must all agree.

If the second check fails, the response is `INTEGRITY_FAILURE` and the API gives no URL. Each
link is pinned to an object generation. It expires after 15 minutes. It supports HTTP `Range`
requests.

### Plots

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/models/{model_id}/versions/{version}/plots` | The plots of a model version | — | `Page[PlotListItem]` | 200 | `NOT_FOUND` |
| `GET /v1/models/{model_id}/versions/{version}/plots/{plot_id}` | A sanitized `PlotSpec`. Render it only in the plot-sandbox iframe, which has its own origin. | — | `PlotSpec` | 200 | `NOT_FOUND` |
| `POST /v1/plots:validate` | Run the server-side plot sanitizer on a spec that a user wrote | `PlotSpec` | `PlotValidateResponse` | 200 | `SCHEMA_INVALID` |

## Multi-tenant API <span class="mapi-badge">v0.3</span> { #multi-tenant-api }

v0.3 (milestone M2) adds tenants, projects, members, API tokens, quotas, cost and an operator
console. The models are in these modules:

- `mapi_spec.api`
- `mapi_spec.tenancy`
- `mapi_spec.tokens`
- `mapi_spec.quotas`
- `mapi_spec.cost`
- `mapi_spec.audit`
- `mapi_spec.admin`
- `mapi_spec.auth`

The endpoint table below agrees with `mapi_spec.api.M2_ENDPOINTS`. `mapi_spec.api.ROUTE_ACCESS`
gives each operation its scope and the permission that it checks. This includes the v0.2
operations. If the code, this page and the server are different, tests fail.
[Tenancy and authentication](../concepts/tenancy-and-auth.md) explains roles, tokens and
scopes. [Quotas and cost](../concepts/quotas-and-cost.md) explains limits and prices.

### Authentication

| Caller | Credential | Notes |
|---|---|---|
| Browser (the web app) | Session cookie `__Host-mapi_session` (`HttpOnly; Secure; SameSite=Strict; Path=/`). `GET /auth/callback` sets it | OpenID Connect Authorization Code flow with PKCE (S256) and a `nonce`. The API runs the flow as a backend-for-frontend. The browser does not hold an OAuth token. |
| Programs, SDKs, CLI | `Authorization: Bearer mapi_<prefix>_<secret><checksum>` | An API token. It acts as its owner, with only its scopes, in the one project that it is bound to. |
| Google Pub/Sub | A Google-signed OIDC ID token on `POST /internal/events` | The API does a check of the audience, the issuer and the push service account. No data in the body gives authentication. |

Responses for authentication and authorization:

| Situation | Response |
|---|---|
| No credential, or an expired session, on a route that is not public | `401 UNAUTHENTICATED` |
| A token that is not correctly formed, or a token with a bad checksum | `401 UNAUTHENTICATED`. The API does not show the value in the response. |
| A revoked or expired token | `401 UNAUTHENTICATED` |
| A resource in a project or tenant that the caller cannot see | `404 NOT_FOUND`, the same as for a resource that does not exist. Thus, callers cannot find ids by tests |
| The caller can see the resource, but the role or the token scopes do not permit the action | `403 FORBIDDEN` |
| A token used outside the project that it is bound to | `403 FORBIDDEN` |
| The tenant is `suspended` | Reads work. All other requests return `403 FORBIDDEN`. |

### Selecting the project

Each v0.2 resource (datasets, specs, runs, models, plots) is part of a project. From v0.3, a
request identifies its project in one of these ways. The list order is the order of
precedence:

1. **Path parameters**, on routes under `/v1/tenants/{tenant_id}/projects/{project_id}`.
2. **The `X-Mapi-Project` header**: `X-Mapi-Project: <tenant_id>/<project_id>`, for example
   `X-Mapi-Project: acme/growth`. The API also accepts only the project, for example
   `X-Mapi-Project: growth`, when the tenant is clear. This is when the caller is a member of
   one tenant, or uses a token.
3. **The token binding.** A token always acts in its own project. Thus, token clients do not
   have to send the header. A header that identifies a different project returns
   `403 FORBIDDEN`.
4. **The deployment default**, only in the single-tenant local profile (`default/default`, as
   in v0.2).

If no rule applies, or the path and the header are different, the request fails with
`422 SCHEMA_INVALID`. `mapi_spec.tenancy.resolve_project_scope` implements these rules.

The scope of each v0.2 endpoint (by operation id) and the permission that the API checks:

| Scope | Operations | Permission |
|---|---|---|
| Public | `health`, `ready`, `get_schema` | None |
| Authenticated | `list_projects`, `get_catalog`, `list_catalog_models`, `get_catalog_model`, `list_catalog_steps`, `list_catalog_plots` | All signed-in callers. The lists show only what the caller can see. |
| Project | `get_project` | `read` `project` |
| Project | `create_dataset` / `create_upload`, `create_dataset_version` | `create` / `update` `dataset` (editor) |
| Project | `list_datasets`, `get_dataset`, `list_dataset_versions`, `get_dataset_version`, `get_dataset_artifact` | `read` `dataset` |
| Project | `validate_spec`, `list_specs`, `get_spec`, `list_spec_revisions`, `get_spec_revision` | `read` `spec` |
| Project | `create_spec` / `create_spec_revision` | `create` / `update` `spec` (editor) |
| Project | `create_run`, `dry_run_spec`, `resume_run`, `retry_run` | `create` `run` (runner). Runs on a model version also need `run` `model`. |
| Project | `cancel_run` | `cancel` `run` (runner) |
| Project | `list_runs`, `get_run`, `run_events`, `run_logs`, `list_run_plots` | `read` `run` |
| Project | `list_run_metrics`, `get_metric_history`, `list_run_params` (v0.11) | `read` `run` |
| Project | `update_run`, `log_run_metrics`, `log_run_params` (v0.11) | `update` `run` (runner). A token needs the `runs:write` scope. |
| Project | `list_models`, `get_model`, `list_model_versions`, `get_model_version`, `get_model_artifact` | `read` `model` |
| Project | `score_model` | `run` `model` (runner) |
| Project | `list_plots`, `get_plot`, `validate_plot` | `read` `plot` |

In v0.2, the storage keys and rows already had the tenant and the project (`t/{tenant}/…`).
Thus, the change needs no data migration. Postgres enforces the boundary with row-level
security on `tenant_id` in all tables.

### Endpoints

#### Identity, tenants and projects

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/me` | The caller (`Principal`), with their tenants, projects and roles. For a token, the response also includes the token | — | `Me` | 200 | `UNAUTHENTICATED` |
| `GET /v1/tenants` | The tenants that the caller is a member of | — | `Page[Tenant]` | 200 | — |
| `GET /v1/tenants/{tenant_id}` | Get a tenant | — | `Tenant` | 200 | `NOT_FOUND` |
| `PATCH /v1/tenants/{tenant_id}` | Change the name of a tenant (tenant admin) | `TenantUpdate` | `Tenant` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/tenants/{tenant_id}/projects` | The projects of the tenant that the caller can see | — | `Page[Project]` | 200 | `NOT_FOUND` |
| `POST /v1/tenants/{tenant_id}/projects` | Create a project (tenant admin) | `ProjectCreate` | `Project` | 201 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` (the id is in use) |
| `PATCH /v1/tenants/{tenant_id}/projects/{project_id}` | Change the name or the description of a project (project admin) | `ProjectUpdate` | `Project` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `DELETE /v1/tenants/{tenant_id}/projects/{project_id}` | Delete an empty project (tenant admin) | — | — | 204 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` (the project still has data) |

#### Members

A membership gives one role. A tenant-wide membership gives the role on the tenant and on all
projects in it. A project membership gives the role only on that project. The effective role
in a project is the higher of the two. Add a member by `principal_id`. To invite a person who
did not sign in before, add the member by `email`. At the first sign-in with that verified
e-mail, the person gets the invitation. If you remove or demote the last admin, the API
returns `409 CONFLICT`.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/tenants/{tenant_id}/members` | Tenant-wide members | — | `Page[Membership]` | 200 | `NOT_FOUND` |
| `POST /v1/tenants/{tenant_id}/members` | Give a tenant-wide role (tenant admin) | `MembershipCreate` | `Membership` | 201 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `PATCH /v1/tenants/{tenant_id}/members/{principal_id}` | Change a tenant-wide role | `MembershipUpdate` | `Membership` | 200 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `DELETE /v1/tenants/{tenant_id}/members/{principal_id}` | Remove a tenant-wide role | — | — | 204 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `GET /v1/tenants/{tenant_id}/projects/{project_id}/members` | Project members, with the tenant-wide grants | — | `Page[Membership]` | 200 | `NOT_FOUND` |
| `POST /v1/tenants/{tenant_id}/projects/{project_id}/members` | Give a project role (project admin) | `MembershipCreate` | `Membership` | 201 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `PATCH /v1/tenants/{tenant_id}/projects/{project_id}/members/{principal_id}` | Change a project role | `MembershipUpdate` | `Membership` | 200 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `DELETE /v1/tenants/{tenant_id}/projects/{project_id}/members/{principal_id}` | Remove a project role | — | — | 204 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |

#### API tokens

Tokens are part of the project that `X-Mapi-Project` selects. `POST /v1/tokens` returns the
full token **one time**, in `TokenCreated.secret`. The API cannot show it again. Lists show
the redacted form `mapi_<prefix>_…`. Each member can mint, list and revoke their own tokens.
To list the tokens of all members (`?all=true`) or to revoke the token of a different person,
you need `manage` on `token` (project admin).

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/tokens` | The tokens of the caller. Filters: `all`, `status` | — | `Page[ApiToken]` | 200 | — |
| `POST /v1/tokens` | Mint a token with scopes and an expiry. A rate limit and a vCPU-second budget are optional | `TokenCreate` | `TokenCreated` | 201 | `FORBIDDEN` |
| `GET /v1/tokens/{token_id}` | Get a token (the response never includes its secret) | — | `ApiToken` | 200 | `NOT_FOUND` |
| `DELETE /v1/tokens/{token_id}` | Revoke a token. It is idempotent. | — | — | 204 | `NOT_FOUND`, `FORBIDDEN` |

#### Usage

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/usage` | The cost and the quota of the selected project for a UTC `period` (`day` or `month`). You can also put them in groups (`group_by`: `resource_class`, `project`, `day`, `token`, `run`) | — | `UsageReport` | 200 | — |
| `GET /v1/tenants/{tenant_id}/usage` | The same data for the full tenant (tenant admin) | — | `UsageReport` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/tenants/{tenant_id}/audit` | The audit log of the tenant (tenant admin). Filters: `project_id`, `actor_id`, `action`, `outcome`, `since`, `until` | — | `Page[AuditEvent]` | 200 | `NOT_FOUND`, `FORBIDDEN` |

Each `Run` now has a `cost` with values (`RunCost`):

- `estimated` is `true` until the platform meters the first attempt of the run.
- `amount_micros` is in `currency` (1 USD = 1,000,000 micros).
- `price_version` identifies the price table that the platform used.

The v0.2 fields `vcpu_seconds`, `gib_seconds` and `usd` keep their meaning.

#### Operators

Operator endpoints need a platform operator. Tenant admins get `403 FORBIDDEN`. Operators see
tenant metadata, usage and audit logs. They do not see tenant content (datasets, specs,
models, plots). The API writes each change to the audit log.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/admin/tenants` | All tenants. Filters: `status`, `trust_tier` | — | `Page[Tenant]` | 200 | `FORBIDDEN` |
| `POST /v1/admin/tenants` | Create a tenant. You can also invite its first admin | `TenantCreate` | `Tenant` | 201 | `FORBIDDEN`, `CONFLICT` |
| `GET /v1/admin/tenants/{tenant_id}` | Get a tenant | — | `Tenant` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `PATCH /v1/admin/tenants/{tenant_id}` | Change the trust tier, the status or the data residency. The statuses `suspended` and `deleting` need a reason | `TenantAdminUpdate` | `Tenant` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/admin/quotas` | Quota policies. Filters: `scope`, `subject_id` | — | `Page[QuotaPolicy]` | 200 | `FORBIDDEN` |
| `PUT /v1/admin/quotas` | Create or replace the policy for one `(scope, subject_id)` | `QuotaPolicyUpsert` | `QuotaPolicy` | 200 | `FORBIDDEN` |
| `DELETE /v1/admin/quotas/{scope}/{subject_id}` | Remove a policy. The tier default then applies again. For the global policy, `subject_id` is `*` | — | — | 204 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/admin/kill-switches` | The kill switches | — | `KillSwitches` | 200 | `FORBIDDEN` |
| `PUT /v1/admin/kill-switches` | Change the kill switches. Fields that you do not send keep their value. `reason` is necessary. `cancel_untrusted_runs` (with `untrusted_execution_enabled=false`) also cancels all runs of uploaded code that are not complete. Without it, the runs that are in progress continue | `KillSwitchUpdate` | `KillSwitches` | 200 | `FORBIDDEN` |
| `GET /v1/admin/executors` | All executors: caps, health, submit rate, 429s, conformance report | — | `Page[ExecutorHealth]` | 200 | `FORBIDDEN` |
| `GET /v1/admin/executors/{name}` | One executor | — | `ExecutorHealth` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/admin/executors/{name}/evidence` | The reports of the conformance suite and the security suite for an executor | — | `ExecutorEvidence` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `PUT /v1/admin/executors/{name}/evidence` | Record the suite results (audited). Shared tiers need the two reports, with a pass, for the current caps | `ExecutorEvidenceUpdate` | `ExecutorEvidence` | 200 | `SCHEMA_INVALID`, `FORBIDDEN` |
| `GET /v1/admin/usage` | The cost for each tenant for a UTC `period` (`day` or `month`, with `start` in it). The tenant that spends most is first. The response also has the current spend against the global spend cap (`spend_cap`). This is always the current window of the cap, with `fraction` = spent / cap | — | `AdminUsageReport` | 200 | `FORBIDDEN` |
| `PUT /v1/admin/executors/{name}` | Enable or disable an executor (audited, `reason` is necessary). The platform does not lease new work to a disabled executor. Orchestrator reports never enable it again | `ExecutorUpdate` | `ExecutorHealth` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/admin/audit` | The platform audit log. Filters: `tenant_id`, `project_id`, `actor_id`, `action`, `outcome`, `since`, `until` | — | `Page[AuditEvent]` | 200 | `FORBIDDEN` |

#### Browser session (backend-for-frontend)

These routes have no version. They are at the root, next to the web app.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /auth/login` | Start the sign-in. It redirects to the identity provider with `response_type=code`, a PKCE `code_challenge` (S256), `state` and `nonce`. `?return_to=` must be a path on the same origin. If it is not, the API uses `/`. | — | — | 302 | — |
| `GET /auth/callback` | Do a check of `state`. Exchange the code with the PKCE verifier. Verify the ID token (issuer, audience, `nonce`, expiry). Set the session cookie and redirect to `return_to` | — | — | 302 | `UNAUTHENTICATED` |
| `POST /auth/logout` | End the session and clear the cookies. It works without a valid session. With a valid session, it needs `X-CSRF-Token`. | — | — | 204 | — |
| `GET /auth/session` | Tells if the browser is signed in, the identity, and the expiry time. `authenticated: false` is a 200, not a 401. | — | `SessionInfo` | 200 | — |

The server keeps the login transaction (state, nonce, PKCE verifier) for 10 minutes. A
`__Host-mapi_login` cookie with `SameSite=Lax` refers to it. The cookie uses this setting because the
redirect back from the identity provider is a cross-site navigation, and that navigation does
not send a `Strict` cookie. Sessions expire after 2 hours with no activity or after 12 hours
in total. Each API route that changes state accepts only JSON. A cross-site form cannot send
JSON without a CORS preflight. The session cookie is `SameSite=Strict`, thus cross-site
requests never send it.

Also, each **cookie-authenticated** `POST`, `PUT`, `PATCH` and `DELETE` must send the CSRF
token of the session in an `X-CSRF-Token` header. This includes `POST /auth/logout` when a
session is live. The API refuses the request (`403 FORBIDDEN`) in these conditions:

- Its `Origin` is not the web app or the API.
- It has `Sec-Fetch-Site: cross-site`.

The web app reads the token from the `__Host-mapi_csrf` cookie (readable, `SameSite=Strict`)
or from the `X-CSRF-Token` header of `GET /auth/session`. Requests with an API token do not
need a CSRF token.

#### Internal

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /internal/events` | Pub/Sub push of run events from the Cloud Logging sink | `PubSubPushEnvelope` | Ingest result | 200 | `UNAUTHENTICATED`, `SCHEMA_INVALID` |

The push envelope is `{message: {data, attributes, messageId, publishTime}, subscription,
deliveryAttempt}`. `message.data` is a base64 Cloud Logging entry. Its `jsonPayload.mapi_event`
is one HMAC-signed run event (see [Run protocol](run-protocol.md)). The request must have
`Authorization: Bearer <Google-signed ID token>`. After the server verifies the signature, it
does a check of the claims with `mapi_spec.auth.check_push_claims`:

- The issuer is `https://accounts.google.com`.
- The audience is the configured audience.
- The verified e-mail is the e-mail of the push service account.
- The token is not expired.

If an event fails its HMAC, the server acknowledges it with 200, because a new delivery
cannot help. The server records it in the audit log as `event.rejected`.

### Quotas and rate limits on every endpoint

The platform does a check of requests and submissions against three levels of quota: token,
tenant and global (see [Quotas and cost](../concepts/quotas-and-cost.md)).

- If a request goes above a requests-per-minute limit, the API returns
  **`429 RATE_LIMITED`** with a `Retry-After` header. Try again after that number of seconds.
- If a submission goes above a compute, concurrency, fan-out, resource-class, storage or
  egress limit, the API returns **`429 QUOTA_EXCEEDED`**. The API sets `Retry-After` when the
  limit resets with a window (the UTC day or month). The `detail` of the problem gives the
  level and the limit.
- The platform kill switches (uploaded code paused, global spend cap reached) also return
  `QUOTA_EXCEEDED`, at the global level.

## Guided mode and integrations <span class="mapi-badge">v0.4</span> { #guided-and-integrations }

v0.4 (milestone M3) adds the contracts for Guided mode and for the connection of other
applications. These contracts are:

- Guided templates and drafts.
- Business priors and lift tests.
- What-if scenarios.
- Endpoints and aliases.
- Code snippets.
- Webhooks.
- Saved and rendered plots, with embed links.
- The trust lifecycle (sign-up, verification, tenant deletion and export).

The endpoint table agrees with `mapi_spec.api.M3_ENDPOINTS`. `mapi_spec.api.ROUTE_ACCESS`
gives the scope and the permission of each operation. `mapi_spec.api.ENDPOINTS` is the full
v0.4 surface (M1, M2 and M3). The route-table test of the server makes sure that the server
serves each row. [Guided mode](../concepts/guided-mode.md) and
[Integrations](../concepts/integrations.md) explain the ideas.

Project-scoped M3 routes get the project from `X-Mapi-Project`, as all v0.3 routes do.

### Guided mode

`GET /v1/guided/templates` lists the built-in templates (`GuidedTemplate`). Each template has
these items:

- Questions in plain language.
- The built-in plugin that the questions are for.
- A `ModelSpec` template with `{{placeholder}}` strings.
- Default settings.
- The scorecard checks that apply.
- `x-ui-level` hints.

Role detection (`POST /v1/guided/detect-roles`) ranks the columns of an upload for each
question. It uses `ColumnProfile`s that the browser calculates. It can also use a stored
dataset version: the `columns.json` of its ingest, or else its schema and summary. It returns
`RoleSuggestions`. Each candidate has a confidence and a `reason_plain`.

A draft (`POST /v1/guided/drafts`) changes `GuidedAnswers` into an `IngestMapping` for the
upload, a `ModelSpec` document and its YAML ("View as YAML"). It does not store anything. The
findings of the static validator are in `issues`. To save the draft, use `POST /v1/specs`.

A sandboxed `translate_priors` run changes business priors into model-space priors
(`PriorTranslationRequest` → `PriorTranslation`). The `result` of the translation is a
`PriorTranslationResult`, with a prior-predictive preview in business units.

`POST /v1/guided/requests:compile` changes a what-if scenario, a forecast or an intervention
preset (`GuidedCompile`) into the equivalent `ScoreRequest`. Thus, "Run exact" sends a real
score run.

The persona lock is `Project.guided_locked`. To change it, use
`PATCH /v1/tenants/{tenant_id}/projects/{project_id}` (`ProjectUpdate.guided_locked`). In a
locked project, members below admin get `403 FORBIDDEN` from `POST /v1/specs` and
`POST /v1/specs/{spec_id}/revisions`. The only exception is Guided specs that keep the
advanced and hidden fields of their template.

This release serves the templates, role detection, drafts and the lock (see
[From a spreadsheet to a Guided draft](../guides/guided-data.md)).

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/guided/templates` | Guided templates (geo marketing mix, weekly forecast, demand by store, choice) | — | `Page[GuidedTemplate]` | 200 | — |
| `GET /v1/guided/templates/{template_id}` | One template: questions, spec template, scorecard checks, UI levels | — | `GuidedTemplate` | 200 | `NOT_FOUND` |
| `POST /v1/guided/detect-roles` | Suggest a column for each question from column profiles | `DetectRolesRequest` | `RoleSuggestions` | 200 | `SCHEMA_INVALID`, `NOT_FOUND` |
| `POST /v1/guided/drafts` | Answers → ingest mapping + ModelSpec draft (+ YAML). It stores nothing | `GuidedAnswers` | `GuidedDraft` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `GUIDED_ANSWERS_INVALID` |
| `POST /v1/guided/requests:compile` | What-if scenario, forecast or preset → the equivalent ScoreRequest ('Run exact') | `GuidedCompile` | `ScoreRequest` | 200 | `SCHEMA_INVALID`, `MISSING_FUTURE_COVARIATE` |
| `POST /v1/guided/prior-translations` | Business priors → model-space priors + prior predictive (a translate_priors run) | `PriorTranslationRequest` | `PriorTranslation` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `BUSINESS_PRIORS_INVALID`, `CALIBRATION_UNSUPPORTED`, `QUOTA_EXCEEDED` |
| `GET /v1/guided/prior-translations/{run_id}` | The translation run. When it is done, also its priors and preview | — | `PriorTranslation` | 200 | `NOT_FOUND` |

### Endpoints and aliases

An endpoint is a stable alias (`endpoint://<project>/<alias>`) for one model version. `PUT`
promotes a version. The promotion gate (`PromotionGateDecision`) does a check of the
scorecard:

- If the scorecard passes, the gate permits the promotion.
- If the scorecard has a warning, the gate asks for `override: true` with a `reason` from a
  signed-in project admin (`409 OVERRIDE_REQUIRED`). The audit log records the override as
  `endpoint.promote_override`.
- If the scorecard fails, the gate blocks the promotion (`409 PROMOTION_BLOCKED`).

By default, the `EvaluationPolicy` of the endpoint needs `evaluate_then_refit` fits. It also
blocks changes to the input schema that would break callers.

`POST …/score` takes an `EndpointScoreCall`. This is a score request without `model`. Its
`data` and `scenario` can be inline XrJSON datasets of up to 5 MB. The answer is the same as
for `…:score` on a model version. With `Prefer: wait=60`, you get `200` with the result if the
run completes in time. If not, you get `202` with the run.

A `score:<alias>` token can read the endpoint, its schema, history and snippets, and can score
it. `endpoints:promote` tokens can promote and roll back, but they cannot override the gate.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/endpoints` | Endpoints of the project | — | `Page[Endpoint]` | 200 | — |
| `GET /v1/endpoints/{alias}` | An endpoint and the version that it serves | — | `Endpoint` | 200 | `NOT_FOUND` |
| `PUT /v1/endpoints/{alias}` | Create or promote. The scorecard is the gate. An override needs an admin and a reason, and goes into the audit log | `EndpointPromote` | `Endpoint` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `CONFLICT`, `PROMOTION_BLOCKED`, `OVERRIDE_REQUIRED`, `NOT_VALIDATED` |
| `DELETE /v1/endpoints/{alias}` | Delete the alias (the model versions stay) | — | — | 204 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/endpoints/{alias}/history` | Promotions and rollbacks, newest first | — | `Page[EndpointRevision]` | 200 | `NOT_FOUND` |
| `POST /v1/endpoints/{alias}/score` | Score the current version (Prefer: wait=N → 200 if done, else 202 with the run) | `EndpointScoreCall` | `ScoreCallResult` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `MODE_NOT_SUPPORTED`, `UNSEEN_LEVELS`, `COORD_NOT_ALLOWED`, `HORIZON_EXCEEDS_FIT`, `MISSING_FUTURE_COVARIATE`, `NON_CONTIGUOUS_EXTENSION`, `CAPABILITY_UNSUPPORTED`, `RECURSIVE_UNSUPPORTED`, `QUOTA_EXCEEDED`, `PAYLOAD_TOO_LARGE`, `ACTUALS_NOT_SUPPORTED`, `ACTUALS_INVALID` |
| `GET /v1/endpoints/{alias}/schema` | Input schema of the current version and an example payload | — | `EndpointSchema` | 200 | `NOT_FOUND` |
| `POST /v1/endpoints/{alias}/validate` | Static checks of a score call. It does not run the call | `EndpointScoreCall` | `EndpointValidation` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `PAYLOAD_TOO_LARGE` |
| `POST /v1/endpoints/{alias}/rollback` | Set the alias back to the version of an earlier revision (audited) | `EndpointRollback` | `Endpoint` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `CONFLICT`, `NOT_VALIDATED` |
| `GET /v1/endpoints/{alias}/snippets` | Python, TypeScript, curl, R, Apps Script and notebook code for the endpoint | — | `SnippetSet` | 200 | `NOT_FOUND` |

### Webhooks

`POST /v1/webhooks` returns the signing secret one time only (`WebhookCreated`). Each delivery
has a `WebhookEnvelope` and the header `Mapi-Signature: t=<unix>,v1=<hex>`. For verification
and the SSRF policy, see [Integrations](../concepts/integrations.md#webhooks). To manage
webhooks, you must be a project admin or have a `webhooks:manage` token.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/webhooks` | Webhooks of the project | — | `Page[Webhook]` | 200 | `FORBIDDEN` |
| `POST /v1/webhooks` | Add a webhook (the API shows the secret one time only) | `WebhookCreate` | `WebhookCreated` | 201 | `SCHEMA_INVALID`, `FORBIDDEN`, `WEBHOOK_URL_BLOCKED` |
| `GET /v1/webhooks/{webhook_id}` | A webhook (never its secret) | — | `Webhook` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `PATCH /v1/webhooks/{webhook_id}` | Change URL, events or active | `WebhookUpdate` | `Webhook` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `WEBHOOK_URL_BLOCKED` |
| `DELETE /v1/webhooks/{webhook_id}` | Delete a webhook and its delivery log | — | — | 204 | `NOT_FOUND`, `FORBIDDEN` |
| `POST /v1/webhooks/{webhook_id}:rotate-secret` | New secret (shown one time only). The old secret also signs for 24 h | — | `WebhookCreated` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/webhooks/{webhook_id}/deliveries` | Delivery log, newest first (filter: status) | — | `Page[WebhookDelivery]` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `POST /v1/webhooks/{webhook_id}/deliveries/{delivery_id}:replay` | Send an event again (a new delivery, with replay_of set) | — | `WebhookDelivery` | 202 | `NOT_FOUND`, `FORBIDDEN`, `WEBHOOK_URL_BLOCKED` |

### Saved plots, rendering and embeds

A `SavedPlot` keeps a plot of a model version or a `PlotSpec` that a user wrote. Rendering
(`PlotRenderRequest` → `PlotRender`) makes PNG, SVG or PDF in the sandbox. Embed links
(`PlotEmbedCreate` → `PlotEmbedCreated`, listed as `PlotEmbed`) have tokens, are read-only and
expire. You can embed only plots of platform recipes (`422 EMBED_NOT_ALLOWED`).

The public `GET /v1/embeds/{embed_token}` returns an `EmbedView` with all datasets inline, or
`410 LINK_EXPIRED`. It does not read credentials. It answers cross-origin reads only from the
plot sandbox origin. See [Sharing plots](../guides/sharing-plots.md).

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/plots` | Save a plot of a model version or a PlotSpec that a user wrote | `SavedPlotCreate` | `SavedPlot` | 201 | `SCHEMA_INVALID`, `NOT_FOUND`, `PLOT_UNSAFE` |
| `GET /v1/plots` | Saved plots | — | `Page[SavedPlot]` | 200 | — |
| `GET /v1/plots/{plot_id}` | A saved plot with its sanitized spec | — | `SavedPlot` | 200 | `NOT_FOUND` |
| `DELETE /v1/plots/{plot_id}` | Delete a saved plot (this revokes its embeds) | — | — | 204 | `NOT_FOUND`, `FORBIDDEN` |
| `POST /v1/plots:render` | PNG, SVG or PDF in the sandbox (Prefer: wait=N → 200 if done, else 202) | `PlotRenderRequest` | `PlotRender` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `PLOT_UNSAFE`, `MODE_NOT_SUPPORTED`, `QUOTA_EXCEEDED` |
| `GET /v1/plots/renders/{run_id}` | A render run and links to its files | — | `PlotRender` | 200 | `NOT_FOUND` |
| `POST /v1/plots/{plot_id}/embeds` | Read-only link with a token (platform recipes only, shown one time only) | `PlotEmbedCreate` | `PlotEmbedCreated` | 201 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `EMBED_NOT_ALLOWED` |
| `GET /v1/plots/{plot_id}/embeds` | Embed links of a plot | — | `Page[PlotEmbed]` | 200 | `NOT_FOUND` |
| `DELETE /v1/plots/{plot_id}/embeds/{embed_id}` | Revoke an embed link (idempotent) | — | — | 204 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/embeds/{embed_token}` | Public: the embedded plot with inline data (410 when expired or revoked) | — | `EmbedView` | 200 | `NOT_FOUND`, `LINK_EXPIRED`, `RATE_LIMITED` |

### Sign-up, verification, deletion and export

Self-service sign-up (`SignupRequest` → `SignupAccepted`) gives the same answer for new and
known addresses. Verification of the e-mail (`EmailVerify` → `VerificationResult`) creates a
`public`-tier tenant.

`VerificationStatus` tells if the tenant can upload code. Public tenants cannot upload code
before cut line B. After cut line B, they can upload code only after identity verification.
Operators record the identity verification with `VerificationUpdate`.

Deletion starts after a grace period (`TenantDeletionRequest` → `TenantDeletion`, with the
progress for each store). During the grace period, the tenant is suspended and can cancel the
deletion. A GDPR export (`GdprExportRequest` → `GdprExport`) puts all the data that the tenant
stored into a package.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /auth/signup` | Self-service sign-up (same answer for new and known addresses) | `SignupRequest` | `SignupAccepted` | 202 | `SCHEMA_INVALID`, `EMAIL_NOT_ALLOWED`, `TERMS_NOT_ACCEPTED`, `RATE_LIMITED` |
| `POST /auth/verify-email` | Verify the address. This creates a public-tier tenant | `EmailVerify` | `VerificationResult` | 200 | `SCHEMA_INVALID`, `LINK_EXPIRED`, `RATE_LIMITED` |
| `GET /v1/tenants/{tenant_id}/verification` | E-mail and identity verification, and if code upload is permitted | — | `VerificationStatus` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `PUT /v1/admin/tenants/{tenant_id}/verification` | Record identity verification (operators, audited) | `VerificationUpdate` | `VerificationStatus` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN` |
| `POST /v1/tenants/{tenant_id}/deletion` | Schedule deletion of the full tenant (grace period, then purge) | `TenantDeletionRequest` | `TenantDeletion` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `GET /v1/tenants/{tenant_id}/deletion` | Deletion state and progress for each store | — | `TenantDeletion` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `DELETE /v1/tenants/{tenant_id}/deletion` | Cancel a scheduled deletion (during the grace period) | — | `TenantDeletion` | 200 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `POST /v1/tenants/{tenant_id}/exports` | GDPR export of all the data that the tenant stored | `GdprExportRequest` | `GdprExport` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `QUOTA_EXCEEDED` |
| `GET /v1/tenants/{tenant_id}/exports` | The GDPR exports of the tenant, newest first (`GET` one export to get its download link) | — | `Page[GdprExport]` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/tenants/{tenant_id}/exports/{export_id}` | An export. When it is ready, also its download link | — | `GdprExport` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/admin/signups` | Sign-ups, newest first. Filter by `review` state (the Sybil review queue) or `tenant_id` | — | `Page[SignupReview]` | 200 | `FORBIDDEN` |
| `POST /v1/admin/signups/{signup_id}/review` | Approve or reject a sign-up (a rejection suspends its tenant, audited) | `SignupReviewDecision` | `SignupReview` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `POST /v1/admin/tenants/{tenant_id}/deletion/retry` | Start a failed tenant purge again (operators, audited) | — | `TenantDeletion` | 202 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |

## Workflows, governance, explorers and About cards <span class="mapi-badge">v0.5</span> { #m35 }

v0.5 (milestone M3.5) adds the contracts for these items:

- Automated **workflows**: statistical tests, data processing, splits, searches and models in
  one versioned DAG.
- Model **governance**: policies, checks with evidence, validation and approval.
- The **Data Explorer** and the **Model Explorer**.
- **Budget optimisation** with mmm-framework.
- The plain-language **About cards**, with the **Help me choose** chooser.

The endpoint table agrees with `mapi_spec.api.M35_ENDPOINTS`. `mapi_spec.api.ENDPOINTS` is the
full v0.5 surface (`V04_ENDPOINTS` + `M35_ENDPOINTS`). `ROUTE_ACCESS` gives the scope and the
permission of each operation. [How workflows work](../concepts/workflows.md),
[Governance](../concepts/governance.md) and
[About cards and choosing](../concepts/about-and-choosing.md) explain the ideas.

v0.5 also **removes** an importer route of v0.4, its ingest preset and one snippet language
(see the CHANGELOG). Thus, mmm-framework is the only MMM engine. The contract version is `0.2`.

**Permissions.** These rules apply:

- Viewers read workflows. Editors write them. Runners run and schedule them. Admins delete
  them.
- Project admins manage project policies. Tenant admins manage tenant-wide policies. All
  members of the project can read the policies.
- To submit a model version for validation, you need `run` rights (`validate` on `model`).
- To approve or reject, you need the **reviewer** capability (`Membership.capabilities`, given
  with `MembershipUpdate`). Project admins have this capability automatically.
- The person who submitted a model version cannot approve or reject it
  (`403 SELF_APPROVAL_FORBIDDEN`).
- No API token can approve.

The new token scopes are `workflows:write`, `workflows:run`, `models:validate` and
`policies:manage`.

**Long-running work.** A workflow run, an explore run and an optimize run are the same as
other runs (`Idempotency-Key`, the quota checks, cost). `POST …:optimize` obeys
`Prefer: wait=N`. Workflow runs stream their node events on
`GET /v1/workflow-runs/{run_id}/events` (SSE with `Last-Event-ID`, event types in
`WorkflowEventType`). The terminal events also go to webhooks (`workflow.run.succeeded`,
`workflow.run.failed`). These events also go to webhooks: validation transitions
(`model.validated`, `model.rejected`, ...), `dataset.version.created` and
`optimize.completed`.

**Plot outputs (v0.9).** The node kind `plot` is new. The nodes `plot.render`,
`model.forecast` and `evaluate.residuals` give `plot` outputs, and a `report.summary` can have
`plot` sections. The server sends each plot output through the plot sanitizer two times:

1. When it collects the outputs of a node. An unsafe plot fails the node with `PLOT_UNSAFE`.
2. When it serves node runs, run outputs and the plot sections of reports. If a stored plot
   is not safe, the response has `null` in its place.

Workflow validation finds the `recipe` of `plot.render` in the bundled recipes and in the
plot catalog. If it does not find the recipe, it reports `REF_UNRESOLVED` at
`/nodes/<i>/with/recipe`.

**Promotion.** A governance policy that applies to a model can set
`require_validated_for_promotion`. In this case, `PUT /v1/endpoints/{alias}` refuses a version
if its validation status is not `validated` (`409 NOT_VALIDATED`). No override can pass this
check.

### Endpoints { #m35-endpoints }

#### About cards and the chooser

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/catalog/abouts` | About cards of catalog items (filter: kind) | — | `Page[CatalogAbout]` | 200 | — |
| `GET /v1/catalog/chooser` | The Help-me-choose questions | — | `ChooserQuestionnaire` | 200 | — |
| `GET /v1/catalog/recommendations` | Ranked recommendations for chooser answers (query: one parameter for each question) | — | `ChooserResult` | 200 | `CHOOSER_ANSWER_INVALID` |
| `GET /v1/catalog/workflow-nodes` | Workflow node implementations with ports, parameters and About cards | — | `Page[NodeImplementation]` | 200 | — |
| `GET /v1/catalog/workflow-nodes/{node_id}` | One node implementation | — | `NodeImplementation` | 200 | `NOT_FOUND` |
| `GET /v1/catalog/governance-checks` | The governance check catalog | — | `Page[GovernanceCheckDef]` | 200 | — |

#### Datasets: About and the Data Explorer

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/datasets/{dataset_id}/about` | The description of the owner and the generated summary of the latest version | — | `DatasetAbout` | 200 | `NOT_FOUND` |
| `PATCH /v1/datasets/{dataset_id}/about` | Change the description of the owner | `DatasetAboutUpdate` | `DatasetAbout` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN` |
| `POST /v1/datasets/{dataset_id}/versions/{version}/explore` | Calculate Data Explorer sections (an explore run) | `DataExploreRequest` | `Exploration` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `EXPLORE_INVALID`, `QUOTA_EXCEEDED` |
| `GET /v1/explorations/{run_id}` | An explore run. When it is done, also links to its views | — | `Exploration` | 200 | `NOT_FOUND` |

#### Models: the Model Explorer and budget optimisation

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/models/{model_id}/versions/{version}/explore` | Calculate Model Explorer sections (an explore run) | `ModelExploreRequest` | `Exploration` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `EXPLORE_INVALID`, `CAPABILITY_UNSUPPORTED`, `QUOTA_EXCEEDED` |
| `GET /v1/models/{model_id}/versions/{version}/explorations` | The finished explore runs of a model version, newest first, with their indexes | — | `Page[Exploration]` | 200 | `NOT_FOUND` |
| `POST /v1/models:compare` | Compare two or more model versions side by side (an explore run: metrics, ranking, Diebold-Mariano tests) | `ModelCompareRequest` | `Exploration` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `EXPLORE_INVALID`, `QUOTA_EXCEEDED` |
| `POST /v1/models/{model_id}/versions/{version}:optimize` | Optimise a budget across channels (Prefer: wait=N -> 200 if done, else 202) | `OptimizeRequest` | `Optimization` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `OPTIMIZE_INFEASIBLE`, `CAPABILITY_UNSUPPORTED`, `QUOTA_EXCEEDED` |
| `GET /v1/optimizations/{run_id}` | An optimize run. When it is done, also its plan | — | `Optimization` | 200 | `NOT_FOUND` |

#### Workflows

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/workflows` | Workflows of the project | — | `Page[Workflow]` | 200 | — |
| `POST /v1/workflows` | Create a workflow from a document, YAML text or a gallery template | `WorkflowCreate` | `Workflow` | 201 | `SCHEMA_INVALID`, `NOT_FOUND`, `WORKFLOW_INVALID`, `CONFLICT`, `SPEC_PARSE_ERROR`, `PAYLOAD_TOO_LARGE` |
| `POST /v1/workflows:validate` | Static checks of a workflow document (JSON pointers). It stores nothing | `WorkflowValidateRequest` | `WorkflowValidation` | 200 | `SCHEMA_INVALID`, `SPEC_PARSE_ERROR`, `PAYLOAD_TOO_LARGE` |
| `GET /v1/workflows/{workflow_id}` | A workflow | — | `Workflow` | 200 | `NOT_FOUND` |
| `PATCH /v1/workflows/{workflow_id}` | Change the description or archive the workflow | `WorkflowUpdate` | `Workflow` | 200 | `SCHEMA_INVALID`, `NOT_FOUND` |
| `DELETE /v1/workflows/{workflow_id}` | Delete a workflow (this also deletes its runs, schedules and triggers) | — | — | 204 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT` |
| `GET /v1/workflows/{workflow_id}/revisions` | Revisions, newest first | — | `Page[WorkflowRevision]` | 200 | `NOT_FOUND` |
| `POST /v1/workflows/{workflow_id}/revisions` | Save a new revision (validated. If it has errors, you cannot run it) | `WorkflowRevisionCreate` | `WorkflowRevision` | 201 | `SCHEMA_INVALID`, `NOT_FOUND`, `CONFLICT`, `SPEC_PARSE_ERROR`, `PAYLOAD_TOO_LARGE` |
| `GET /v1/workflows/{workflow_id}/revisions/{revision}` | A revision with its validation | — | `WorkflowRevision` | 200 | `NOT_FOUND` |
| `POST /v1/workflows/{workflow_id}/runs` | Run a revision (a workflow parent run) | `WorkflowRunCreate` | `WorkflowRun` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `WORKFLOW_INVALID`, `WORKFLOW_NOT_RUNNABLE`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT` |
| `GET /v1/workflows/{workflow_id}/runs` | Runs of a workflow, newest first | — | `Page[WorkflowRun]` | 200 | `NOT_FOUND` |
| `GET /v1/workflow-runs/{run_id}` | A workflow run with all its nodes, decisions and outputs | — | `WorkflowRun` | 200 | `NOT_FOUND` |
| `POST /v1/workflow-runs/{run_id}:cancel` | Cancel a workflow run and its child runs that are in progress | — | `WorkflowRun` | 202 | `NOT_FOUND`, `CONFLICT` |
| `GET /v1/workflow-runs/{run_id}/events` | Workflow run events (SSE, Last-Event-ID) | — | SSE stream | 200 | `NOT_FOUND` |
| `GET /v1/workflow-runs/{run_id}/nodes` | The node runs of a workflow run | — | `Page[NodeRun]` | 200 | `NOT_FOUND` |
| `GET /v1/workflow-runs/{run_id}/nodes/{node_id}` | The status, result and outputs of one node | — | `NodeRun` | 200 | `NOT_FOUND` |
| `GET /v1/workflow-runs/{run_id}/nodes/{node_id}/outputs/{port}` | A signed link to the object of a node output | — | `ArtifactLink` | 200 | `NOT_FOUND` |
| `GET /v1/workflows/{workflow_id}/schedules` | Cron schedules | — | `Page[WorkflowSchedule]` | 200 | `NOT_FOUND` |
| `POST /v1/workflows/{workflow_id}/schedules` | Run the workflow on a cron schedule | `ScheduleCreate` | `WorkflowSchedule` | 201 | `SCHEMA_INVALID`, `NOT_FOUND`, `SCHEDULE_INVALID` |
| `PATCH /v1/workflows/{workflow_id}/schedules/{schedule_id}` | Change or pause a schedule | `ScheduleUpdate` | `WorkflowSchedule` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `SCHEDULE_INVALID` |
| `DELETE /v1/workflows/{workflow_id}/schedules/{schedule_id}` | Delete a schedule | — | — | 204 | `NOT_FOUND` |
| `GET /v1/workflows/{workflow_id}/triggers` | Dataset triggers | — | `Page[WorkflowTrigger]` | 200 | `NOT_FOUND` |
| `POST /v1/workflows/{workflow_id}/triggers` | Run the workflow when a dataset gets a new version | `TriggerCreate` | `WorkflowTrigger` | 201 | `SCHEMA_INVALID`, `NOT_FOUND`, `SCHEDULE_INVALID` |
| `DELETE /v1/workflows/{workflow_id}/triggers/{trigger_id}` | Delete a trigger | — | — | 204 | `NOT_FOUND` |
| `GET /v1/workflow-templates` | The gallery of workflow templates | — | `Page[WorkflowTemplate]` | 200 | — |
| `GET /v1/workflow-templates/{template_id}` | One gallery template | — | `WorkflowTemplate` | 200 | `NOT_FOUND` |

#### Governance policies

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/governance/policies` | Policies that apply in the project (its own policies and the policies of the tenant) | — | `Page[GovernancePolicy]` | 200 | — |
| `POST /v1/governance/policies` | Add a project policy (version 1) | `GovernancePolicyCreate` | `GovernancePolicy` | 201 | `SCHEMA_INVALID`, `FORBIDDEN`, `POLICY_INVALID` |
| `GET /v1/governance/policies/{policy_id}` | The latest version of a policy | — | `GovernancePolicy` | 200 | `NOT_FOUND` |
| `PUT /v1/governance/policies/{policy_id}` | Save a new version (expected_version prevents conflicts between concurrent edits) | `GovernancePolicyUpdate` | `GovernancePolicy` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `CONFLICT`, `POLICY_INVALID` |
| `DELETE /v1/governance/policies/{policy_id}` | Retire a policy (its versions stay for audit) | — | — | 204 | `NOT_FOUND`, `FORBIDDEN` |
| `GET /v1/governance/policies/{policy_id}/versions` | All versions of a policy, newest first | — | `Page[GovernancePolicy]` | 200 | `NOT_FOUND` |
| `GET /v1/tenants/{tenant_id}/governance/policies` | Tenant-wide policies (the minimum for each project) | — | `Page[GovernancePolicy]` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `POST /v1/tenants/{tenant_id}/governance/policies` | Add a tenant-wide policy | `GovernancePolicyCreate` | `GovernancePolicy` | 201 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `POLICY_INVALID` |
| `GET /v1/tenants/{tenant_id}/governance/policies/{policy_id}` | A tenant-wide policy | — | `GovernancePolicy` | 200 | `NOT_FOUND`, `FORBIDDEN` |
| `PUT /v1/tenants/{tenant_id}/governance/policies/{policy_id}` | Save a new version of a tenant-wide policy | `GovernancePolicyUpdate` | `GovernancePolicy` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `CONFLICT`, `POLICY_INVALID` |
| `DELETE /v1/tenants/{tenant_id}/governance/policies/{policy_id}` | Retire a tenant-wide policy | — | — | 204 | `NOT_FOUND`, `FORBIDDEN` |

#### Validations, approvals and evidence

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/models/{model_id}/versions/{version}/validations` | Submit a model version. This runs the policy checks as a governance workflow | `ValidationRequest` | `ModelValidation` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `VALIDATION_TRANSITION_INVALID`, `POLICY_INVALID`, `QUOTA_EXCEEDED` |
| `GET /v1/models/{model_id}/versions/{version}/validations` | Validations of a model version, newest first | — | `Page[ModelValidation]` | 200 | `NOT_FOUND` |
| `GET /v1/validations` | Validations of the project (filter: status, for example the queue of the reviewers) | — | `Page[ModelValidation]` | 200 | — |
| `GET /v1/validations/{validation_id}` | A validation: status, results, approvals, history | — | `ModelValidation` | 200 | `NOT_FOUND` |
| `GET /v1/validations/{validation_id}/evidence` | All check results with their evidence | — | `Page[CheckResult]` | 200 | `NOT_FOUND` |
| `POST /v1/validations/{validation_id}:cancel` | Stop the checks that are in progress (back to draft) | `ValidationNote` | `ModelValidation` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `VALIDATION_TRANSITION_INVALID` |
| `POST /v1/validations/{validation_id}:resubmit` | Run the checks again after a failure or a rejection | `ValidationNote` | `ModelValidation` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `VALIDATION_TRANSITION_INVALID`, `QUOTA_EXCEEDED` |
| `POST /v1/validations/{validation_id}/approvals` | A reviewer approves or rejects (never the submitter, audited) | `ApprovalCreate` | `ModelValidation` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `SELF_APPROVAL_FORBIDDEN`, `VALIDATION_TRANSITION_INVALID`, `CONFLICT` |
| `POST /v1/validations/{validation_id}:deprecate` | Retire a validated model version (audited with the reason) | `ValidationNote` | `ModelValidation` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `VALIDATION_TRANSITION_INVALID` |
| `POST /v1/validations/{validation_id}/evidence-pack` | The audit export (JSON, and a signed link to the HTML version) | `EvidencePackRequest` | `EvidencePack` | 200 | `SCHEMA_INVALID`, `NOT_FOUND` |

## Tree datasets and multi-file versions <span class="mapi-badge">v0.8</span> { #m4 }

A dataset version can hold an `xr.DataTree` (layout `tree`) instead of one `xr.Dataset`
(layout `dataset`, the default). `DatasetVersion` then has `layout: "tree"`, the
`tree_schema` (a `TreeSchema`: one `DataSchema` per node such as `/` or `/instrument/psf`)
and the `sources` it was built from, and `data_schema` is the schema of the root node.

- **Several files in one version.** `DatasetVersionCreate` takes either `upload_id` +
  `mapping` (one file, as before) or `assembly` (an `IngestAssembly`): each source names its
  upload, its own `IngestMapping`, the `node` it goes to and how it joins the other sources
  of that node: `node` (the only source), `concat` (along `concat_dim`, one `concat_label`
  per file) or `merge` (variables on shared coords, aligned per `join`).
- **Raw HDF5.** Format `hdf5` needs `mapping.hdf5` (an `Hdf5Mapping`): which HDF5 dataset
  becomes which variable of which node, with its dims (`Hdf5Var`) and coords (`Hdf5Coord`).
  To see what is in a file first, inspect the upload (below). NetCDF and xarray-written HDF5
  files keep format `netcdf`; their groups become nodes.
- **Inspection.** An `inspect` run reads only the metadata of an upload (after the HDF5
  safety checks) and lists its groups and arrays. It is idempotent per upload: while an
  inspection runs, or after it succeeded, the server returns that run. If the run failed or
  was cancelled, a new request starts a new run. The run has the resource class that an ingest
  of the upload would get (the smallest class that holds the upload, so S, M or L), interactive
  priority and the timeout `MAPI_INSPECT_TIMEOUT_S` (300 s).
- **Assemblies.** The server checks every upload of an `assembly` before it uses any of them:
  each upload belongs to the dataset, is complete, is used one time and is not in another
  version. Otherwise it answers `409 CONFLICT` with a pointer to the source
  (`/body/assembly/sources/<i>/upload_id`), and all the uploads stay available. The uploads of
  one version are a maximum of 5 GB together (`413 PAYLOAD_TOO_LARGE`). One `ingest` run reads
  them all.
- **Unsafe files.** If the HDF5 guard refuses a file, the ingest or inspect run fails with
  `INGEST_UNSAFE_FILE` (422) in its `problem`, and the version becomes `failed`.

The full guide, with examples, is
[Tree datasets, HDF5 and multi-file versions](../guides/tree-data.md).

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/datasets/{dataset_id}/uploads/{upload_id}/inspect` | List the groups and arrays of an upload (an `inspect` run). The server returns the current run, or the run of a finished inspection. Accepts `Idempotency-Key`. | — | `Run` | 202 | `NOT_FOUND`, `CONFLICT` (the file did not arrive, the upload expired, or a version used the upload before an inspection), `QUOTA_EXCEEDED` |
| `GET /v1/datasets/{dataset_id}/uploads/{upload_id}/inspection` | What the inspect run found | — | `UploadInspection` | 200 | `NOT_FOUND` (never inspected, or the run ended without an inspection: the `problem` of the run tells why), `NOT_READY` (409, the run has not finished) |

## Run tracking <span class="mapi-badge">v0.11</span> { #run-tracking }

A run keeps a log of what happened in it. The log has these parts:

- **Metrics.** A metric is a series of points. A series has a key (for example `loss`) and
  labels (for example `{"chain": "0"}`). A point has a value, a time and, if it is part of a
  curve, a step. A point without a step is a scalar. For a scalar, the newest value is kept.
- **Params.** A param is a key and a value that does not change: the first value is kept.
  The runner logs the params of the spec (`model`, `fit.*`, `settings.*`) automatically.
- **Tags.** A tag is a key and a text value that you can change at any time. Tag keys that
  start with `mapi.` are for the platform only.
- **The name and the note.** A run can have a display name (a maximum of 200 characters) and
  a note (free text, a maximum of 20 000 characters).
- **Structured log lines.** Model code can write log lines with a `level` (`debug`, `info`,
  `warning` or `error`) and `fields`. These lines have stream `user` in `LogLine`.

Metric keys must match `^[a-z][a-z0-9_]{0,63}$`. Do not write qualifiers such as
`train/loss` in the key. Use labels: key `loss` with `labels={"split": "train"}`. Label keys
match `^[a-z][a-z0-9_]{0,31}$`, label values match `^[A-Za-z0-9_.\-]{1,63}$`, and a series has
a maximum of 8 labels. Param keys and tag keys can have `.`, `-` and `/`. The guide
[Track metrics, params and tags](../guides/tracking.md) shows how to log from model code,
workflow nodes and notebooks.

### Endpoints { #tracking-endpoints }

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `PATCH /v1/runs/{run_id}` | Set the name, the note or the tags of a run. This is a merge patch: a field that is not in the body does not change. `null` clears the name or the note. A tag with the value `null` is deleted. A run has a maximum of 100 tags. The labels of a run do not change. From v0.14, `experiment_id` moves the run to an experiment (`null` takes it out of its experiment). | `RunPatch` | `Run` | 200 | `NOT_FOUND`, `SCHEMA_INVALID` |
| `GET /v1/runs/{run_id}/metrics` | The metric series of a run, with a summary of each (`count`, `last`, `last_step`, `min`, `max`). The order is key, then labels. Filters: `key`, `attempt` | — | `Page[MetricSeries]` | 200 | `NOT_FOUND` |
| `GET /v1/runs/{run_id}/metrics/{key}` | The points of one metric key, for each series (a maximum of 64 series). The server downsamples each series to `max_points` (10 to 10 000, default 1000) with LTTB and keeps the first and the last point. Filters: `attempt`, `label` (`k:v`, repeatable, all must match) | — | `MetricHistory` | 200 | `NOT_FOUND`, `SCHEMA_INVALID` |
| `POST /v1/runs/{run_id}/metrics` | Log metric points to a run. The run can be in any state, thus you can log a KPI after the run finished. A maximum of 1000 points for each request. A point that repeats a stored (series, step) is ignored and counted in `duplicates`. | `MetricsWrite` | `MetricsWriteResult` | 200 | `NOT_FOUND`, `SCHEMA_INVALID`, `QUOTA_EXCEEDED` (the tracking budget of the run is full) |
| `GET /v1/runs/{run_id}/params` | The params of a run, in key order. Filter: `prefix` | — | `Page[RunParam]` | 200 | `NOT_FOUND` |
| `POST /v1/runs/{run_id}/params` | Log params to a run (a maximum of 500 for each request). A param that has the same value again is `unchanged`. | `ParamsWrite` | `ParamsWriteResult` | 200 | `NOT_FOUND`, `SCHEMA_INVALID`, `CONFLICT` (a key has a different stored value: the server writes nothing and names a maximum of 10 keys), `QUOTA_EXCEEDED` |

The write endpoints need `update` on `run` (the runner role or higher). An API token needs the
`runs:write` scope: `runs:create` does not give it. Each write makes an audit event:
`run.update` for `PATCH` (the changed fields and the number of tags, never the note text), and
`run.log` for metric and param writes (the number of points or params).

`Run` has the fields `name`, `note` and `tags` (v0.11). `MetricSeries` gives the newest
attempt that logged the series. `MetricHistorySeries` has three lists of equal length:
`steps`, `values` and `ts`. A scalar series has one point with the step `null`.
`MetricPointIn` has `key`, `value` (a finite number), `step` (optional, 0 or more), `ts`
(optional, the default is the time of the request) and `labels`.

### Search runs { #search-runs }

`GET /v1/runs` has these query parameters for search (v0.11):

| Parameter | Value |
|---|---|
| `parent_run_id` | Only the child runs of this run (for example, the node runs of a workflow run). |
| `experiment_id` | v0.14: only the runs of this experiment. |
| `name` | The runs whose name contains this text (case-insensitive). |
| `tag` | `key` (the run has the tag) or `key:value` (exact value). Repeatable: all must match. |
| `filter` | A comparison, for example `metric.rmse < 0.5`. Repeatable, a maximum of 8: all must match. |
| `order_by` | One ref. A `-` before the ref gives descending order. The default is `-created_at`. |
| `column` | A ref whose value the server adds to `Run.columns`. Repeatable, a maximum of 16. |

A ref has one of these forms:

```text
metric.KEY[{label=value,...}][.AGG]     AGG: last (default), min, max, count
param.KEY
tag.KEY
name
created_at                              (only in order_by and column)
```

A filter is `ref OP value`. The operators are `<`, `<=`, `>`, `>=`, `=`, `!=` and `~`.
`~` finds text that contains the value (case-insensitive).

| Ref | Operators | Value |
|---|---|---|
| `metric.…` | `<` `<=` `>` `>=` `=` `!=` | A number. The server compares it with the summary of that exact series. `metric.loss` is the series without labels. `metric.loss{split=val}` is the series with exactly that label. |
| `param.…` | `=` `!=` `~` | Text, compared with the text form of the param. |
| `param.…` | `<` `<=` `>` `>=` | A number, compared with the numeric value of the param. |
| `tag.…` | `=` `!=` `~` | Text. |
| `name` | `=` `~` | Text. |

A run that does not have the series, the param or the tag does not match the filter. This is
also true for `!=`. Runs that do not have the value of `order_by` come last. Equal values sort
by run id (descending). When `order_by` is a param, the server sorts by the numeric value of
the param first, then by its text. `Run.columns` uses the canonical text of each ref as its key (labels
in key order, `.last` left out), for example `metric.loss{chain=0,split=val}`. The server
returns `422 SCHEMA_INVALID` for a value that does not have this grammar.
`mapi_spec.tracking.parse_run_filter`, `parse_run_order` and `parse_run_ref` implement the
grammar. The Python client and the CLI use them to do a check of the values before they send
the request.

```bash
curl -G "$MAPI/v1/runs" -H "Authorization: Bearer $MAPI_TOKEN" \
  --data-urlencode 'filter=metric.rmse < 12' \
  --data-urlencode 'filter=param.fit.engine = nutpie' \
  --data-urlencode 'order_by=metric.rmse' \
  --data-urlencode 'column=metric.rmse' --data-urlencode 'column=param.settings.adstock.l_max'
```

### Log levels { #log-levels }

`GET /v1/runs/{run_id}/logs?level=warning` returns the lines with the level `warning` or
`error`. The order of the levels is `debug`, `info`, `warning`, `error`. A line without a
level (stdout, stderr and system lines) counts as `info`. `LogLine` has `level` and `fields`
only for stream `user`.

The server sends the lines of stream `user` only when the request has `stream=user` or
`include_user=true`. A client before v0.11 knows only the streams `stdout`, `stderr` and
`system`, thus it continues to read the logs of all runs. The v0.11 Python client, the CLI
and the web app send `include_user=true`.

### The `tracking` frame { #tracking-frame }

The event stream (`GET /v1/runs/{run_id}/events`, SSE) sends `event: tracking` when the
metrics, the params or the tags of the run change. The `data:` is a `TrackingFrame`:

- `series`: the `MetricSeries` summaries that changed after the last frame (a maximum of
  200).
- `params` and `tags`: `true` if the params or the tags changed. Get them again.
- `media` (v0.14): `true` if the run logged images or tables. Get them again from
  `GET /v1/runs/{run_id}/media-keys`.

A `tracking` frame has no `id:`, and the server does not replay it. A client that connects
again gets the current values from the endpoints above. The run events `metrics`, `params` and
`tags` (see [Run protocol](run-protocol.md#tracking-events)) are not persisted as events. Thus,
they are not in `Page[RunEventView]` and have no frame name of their own.

```text
event: tracking
data: {"run_id":"run_01jaf3q2x8m9v7k5h4g3f2e1d0","series":[{"key":"step_size","labels":{"chain":"0"},"attempt":1,"count":1400,"last":0.31,"last_step":1400, …}],"params":false,"tags":false}
```

### Retention { #tracking-retention }

The setting `MAPI_TRACKING_RETENTION_DAYS` (no default: keep all) deletes the metric points
and the `user` log lines of runs that finished more days ago than the setting. The server
keeps the summaries, the params, the tags, the name and the note. Thus, search and comparison
of old runs continue to work. See [Configuration](../operations/configuration.md). The setting
does not delete media (v0.14).

## Media, comparison, experiments and saved views <span class="mapi-badge">v0.14</span> { #v014 }

v0.14 adds these parts to run tracking:

- **Media.** A run can log images (PNG or JPEG) and small tables (JSON). The runner uploads
  them during the run (see [Run protocol: Media](run-protocol.md#media)). You can also log them
  through the API, also after the run finished.
- **Comparison.** One request gets the summaries, the metric histories, the params and the
  media of 2 to 10 runs.
- **Experiments.** An experiment is a named group of runs. A run is in a maximum of one
  experiment.
- **Saved views.** A saved view is a `list_runs` query with a name, shared in the project.

The guide [Compare runs and use experiments](../guides/run-comparison.md) shows the web app,
the client and the CLI.

### Endpoints { #v014-endpoints }

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/runs/{run_id}/media` | The media of a run. The order is key, labels, step. Filters: `key`, `kind`, `attempt`. With `links` (default `true`), each item has a signed `url` and `expires_at`. | — | `Page[RunMedia]` | 200 | `NOT_FOUND` |
| `GET /v1/runs/{run_id}/media/{media_id}` | One media item, always with a signed `url` | — | `RunMedia` | 200 | `NOT_FOUND` |
| `POST /v1/runs/{run_id}/media` | Log one image or table to a run (any state). `data` is the standard base64 of the bytes, a maximum of 4 MiB after decoding. The server checks `Content-Length` before it reads the body. | `MediaWrite` | `RunMedia` | 201 | `NOT_FOUND`, `SCHEMA_INVALID` (bad base64, the bytes are not the content type, an image side is more than 4096), `QUOTA_EXCEEDED` (the media budget of the run is full), `PAYLOAD_TOO_LARGE` |
| `GET /v1/runs/{run_id}/media-keys` | The media series of a run (key and labels), with the number of items and the first and last step. Filter: `attempt` | — | `Page[MediaKeySummary]` | 200 | `NOT_FOUND` |
| `GET /v1/run-compare` | Compare runs. `run` (repeatable, 2 to 10, no duplicates), `key` (a maximum of 12 metric keys; the default is the 12 keys that most of the runs have), `media_key` (a maximum of 4), `max_points` (10 to 2000, default 300), `params` (default `true`) | — | `RunCompare` | 200 | `NOT_FOUND` (a run is not in the project), `SCHEMA_INVALID` |
| `GET /v1/run-keys` | The metric series, the param keys and the tag keys of the runs of the project, or of one experiment (`experiment_id`), with the number of runs that have each. `prefix` keeps the keys that start with the text. | — | `RunKeys` | 200 | `SCHEMA_INVALID` |
| `GET /v1/experiments` | The experiments of the project, newest first. Filters: `name` (contains, case-insensitive), `archived` | — | `Page[Experiment]` | 200 | — |
| `POST /v1/experiments` | Make an experiment. Names are unique in a project (case is ignored). | `ExperimentCreate` | `Experiment` | 201 | `SCHEMA_INVALID`, `CONFLICT` (the name is in use) |
| `GET /v1/experiments/{experiment_id}` | One experiment, with `run_count` and `last_run_at` | — | `Experiment` | 200 | `NOT_FOUND` |
| `PATCH /v1/experiments/{experiment_id}` | Rename, describe, archive or unarchive (merge patch) | `ExperimentPatch` | `Experiment` | 200 | `NOT_FOUND`, `SCHEMA_INVALID`, `CONFLICT` |
| `DELETE /v1/experiments/{experiment_id}` | Delete an experiment. Its runs stay, with no experiment. Its saved views are deleted. | — | — | 204 | `NOT_FOUND` |
| `POST /v1/experiments/{experiment_id}/runs` | Move runs into the experiment (`add`) or out of it (`remove`), a maximum of 200 ids each. A run that is added leaves its earlier experiment. `missing` lists the ids that are not runs of the project. | `ExperimentRunsWrite` | `ExperimentRunsResult` | 200 | `NOT_FOUND`, `SCHEMA_INVALID`, `CONFLICT` (the experiment is archived) |
| `GET /v1/run-views` | The saved views of the project, in name order. Filter: `experiment_id` | — | `Page[RunView]` | 200 | — |
| `POST /v1/run-views` | Save a view. Names are unique for each project and experiment (case is ignored). A project has a maximum of 200 views. | `RunViewCreate` | `RunView` | 201 | `SCHEMA_INVALID` (a filter, an order or a column is not valid: the pointer is `/query/filters/<i>`), `CONFLICT`, `QUOTA_EXCEEDED` |
| `PATCH /v1/run-views/{view_id}` | Rename a view or change its query | `RunViewPatch` | `RunView` | 200 | `NOT_FOUND`, `SCHEMA_INVALID`, `CONFLICT` |
| `DELETE /v1/run-views/{view_id}` | Delete a saved view | — | — | 204 | `NOT_FOUND` |

All these endpoints need the `X-Mapi-Project` header (or a project in the token). Reads need
`read` on `run` (a viewer can read). Writes need `update` on `run` (the runner role or higher,
or an API token with the `runs:write` scope). The writes make audit events:
`experiment.create`, `experiment.update` (also bulk moves, with the numbers added and
removed), `experiment.delete`, `run_view.save` (create and update) and `run_view.delete`.
A media write through the API is a `run.log` event. A `PATCH` of a run that moves it is a
`run.update` event with `experiment_id` in the fields.

`RunCreate` and `PATCH /v1/runs/{run_id}` take `experiment_id`. An unknown experiment is
`422 SCHEMA_INVALID` with the pointer `/experiment_id`. An archived experiment is
`409 CONFLICT`. `Run` has the field `experiment_id`. A workflow node run gets the experiment
of its workflow run. A retry gets the experiment of the run that it retries.

### The DTOs { #v014-dtos }

- `RunMedia`: `id` (`rm_…`), `run_id`, `attempt`, `key`, `labels`, `step`, `kind` (`image` or
  `table`), `content_type` (`image/png`, `image/jpeg` or `application/json`), `size`,
  `sha256` (`sha256:<hex>`), `crc32c`, `width` and `height` (images), `caption` (untrusted
  text), `source` (`runner` or `api`), `created_at`, and with links `url` and `expires_at`.
  Do a check of `size` and `crc32c` after the download.
- `MediaKeySummary`: `key`, `labels`, `kind`, `count`, `first_step`, `last_step`,
  `last_created_at`.
- `MediaWrite`: `key`, `kind`, `content_type`, `data` (base64), `step`, `labels`, `caption`
  (a maximum of 500 characters). A table is UTF-8 JSON of a `MediaTable` (`mapi_spec.media`):
  `{"columns": [...], "rows": [[...], ...]}`.
- `Experiment`: `id` (`exp_…`), `name`, `description`, `archived`, `created_by`,
  `created_at`, `updated_at`, `run_count`, `last_run_at`. `ExperimentCreate` has `name`
  (1 to 200 characters, no control characters) and `description` (a maximum of 20 000
  characters). `ExperimentPatch` has `name`, `description` (`null` clears it) and `archived`.
- `ExperimentRunsWrite`: `add` and `remove` (a minimum of one id in all, no id in both).
  `ExperimentRunsResult`: `added`, `removed`, `missing`.
- `RunView`: `id` (`rv_…`), `name`, `experiment_id`, `query`, `created_by`, `created_at`,
  `updated_at`. `RunViewCreate` has `name`, `experiment_id` and `query`. `RunViewPatch` has
  `name` or `query`.
- `RunViewQuery`: the query of `list_runs`: `kind`, `state`, `name`, `spec_id`,
  `experiment_id`, `parent_run_id`, `tags` (`key` or `key:value`, a maximum of 16),
  `filters` (a maximum of 8), `order_by` and `columns` (a maximum of 16). The
  [search grammar](#search-runs) applies.
- `RunKeys`: `metrics` (a maximum of 500), `params` (a maximum of 500) and `tags` (a maximum
  of 200), each a list of `RunKeyCount` (`key`, `labels`, `runs`), most common first.
  `truncated` is `true` when a list is cut.
- `RunCompare`: `runs` (in the order of the `run` values), `summaries` (`CompareSummary`: a
  `MetricSeries` with `run_id`; a maximum of 1000), `metrics` (`CompareMetric`: `key` and
  `series`, a list of `CompareSeries` with `run_id`, `labels`, `attempt`, `count`,
  `downsampled`, `steps` and `values`; a maximum of 16 series for each run and key),
  `params` (`CompareParam`: `key`, `values` (run id to text, `null` when the run did not log
  it) and `differs`; a maximum of 2000), `media` (`CompareMedia`: `run_id`, `key`, `labels`,
  `kind` and `items`, a maximum of 50 `RunMedia` with links for each series, thinned evenly,
  the last item kept) and `truncated` (`summaries`, `series`, `params` or `media` when cut).

```bash
curl -G "$MAPI/v1/run-compare" -H "Authorization: Bearer $MAPI_TOKEN" \
  -H "X-Mapi-Project: growth" \
  --data-urlencode run=run_01jaf3q2x8m9v7k5h4g3f2e1d0 \
  --data-urlencode run=run_01jaf3q2x8m9v7k5h4g3f2e1d1 \
  --data-urlencode key=loss --data-urlencode media_key=samples
```

## Resumable uploads and image collections <span class="mapi-badge">v0.15</span> { #v015 }

v0.15 adds these parts to the dataset API:

- **Resumable uploads.** `get_upload` tells you if the file of an upload arrived. `renew_upload`
  signs a fresh PUT URL for an upload whose URL expired. An upload whose file arrived has the
  status `uploaded`. You can use it in a version also after its PUT URL expired. If no
  version uses it, the server deletes it 7 days after its PUT URL expired. When you renew an
  `expired` upload, the server does a check of the storage quota again.
- **Image collections.** A collection version is made from a manifest upload and image part
  uploads (`DatasetVersionCreate.collection`). `find_missing_images` tells you which images
  a base version does not have, so you upload only these images.

The guide [Image data: collections](../guides/image-data.md#large-image-sets-collections)
shows the CLI, the client and the web app.

### Endpoints { #v015-endpoints }

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/datasets/{dataset_id}/uploads/{upload_id}` | An upload and whether its file arrived (`received`). `upload` is the current signed PUT. | — | `UploadSession` | 200 | `NOT_FOUND` |
| `POST /v1/datasets/{dataset_id}/uploads/{upload_id}/renew` | Sign a fresh PUT URL (TTL 1 h) for an upload whose file did not arrive. `received` is `false`. | — | `UploadSession` | 200 | `NOT_FOUND`, `CONFLICT` (a version used the upload, or the file arrived) |
| `POST /v1/datasets/{dataset_id}/blobs/missing` | Which images (by SHA-256) the base version does not have | `BlobQuery` | `BlobMissing` | 200 | `NOT_FOUND` (the base version), `SCHEMA_INVALID`, `CONFLICT` (the base version is not a ready collection) |

All three need the `X-Mapi-Project` header (or a project in the token).
`find_missing_images` needs `read` on `dataset`, as `get_dataset`. `get_upload` and
`renew_upload` need `update` on `dataset`, as `create_upload`, because their answer holds a
signed PUT URL. A user who can only read the dataset cannot write its uploads.

`POST /v1/datasets/{dataset_id}/versions` takes `collection` (a `CollectionSource`) in place
of `upload_id` + `mapping` or `assembly`. The server:

- makes sure that the manifest upload has a maximum of 256 MB and each part a maximum of
  2 GB − 64 MB, and that each part has an MD5 (else `409`, pointer
  `/body/collection/part_upload_ids/<i>`);
- finds the base version: with `base_version` set, the version must exist, be ready and have
  the layout `collection` (else `409`); with `null`, the latest ready collection version (or
  none); with `0`, no base;
- starts a collection ingest run of class `M`. The run reads the parts in ranges, so the
  class does not depend on the size of the upload.

`get_dataset_artifact` also gives `manifest.parquet` and `collection.json` of a collection
version.

### The DTOs { #v015-dtos }

- `UploadSession` gains `received` (only in the answers of `get_upload` and `renew_upload`).
- `DatasetVersionCreate` gains `collection` (a `CollectionSource`). Give exactly one of
  `upload_id` + `mapping`, `assembly` or `collection`. `upload_ids` is the manifest, then the
  parts.
- `CollectionSource` (`mapi_spec.collection`): `manifest_upload_id`, `part_upload_ids` (a
  maximum of 64, unique, not the manifest), `base_version` (`null`: the latest ready
  collection version; `0`: none) and `options` (a `CollectionOptions`).
- `CollectionOptions` (`mapi_spec.collection`): `sha256_column` (default `sha256`),
  `id_column`, `path_column` (default `path`), `label_column`, `split_column`, `columns` (a
  maximum of 64; not the reserved names of `manifest.parquet`), `var` (`pixels`), `dim`
  (`image`), `mode` (`auto`, `gray` or `rgb`), `size` (height, width), `resize` (`stretch`,
  `crop` or `pad`) and `max_images` (default 100 000, a maximum of 1 000 000).
- `DatasetVersion.layout` can be `collection`. `DatasetVersion.collection` is then a
  `CollectionInfo` (`mapi_spec.collection`): `n_images`, `dim`, `var`, `label`, `split`,
  `classes` (a maximum of 1000 `ClassCount`, by count), `other_classes`, `splits`, `mode`,
  `size`, `min_size`, `max_size`, `formats`, `total_bytes`, `packs` (`PackInfo`: `digest`,
  `size`, `crc32c`, `md5`, `entries`, `images`, `source` (`upload` or `base`) and `input`),
  `new_images`, `reused_images`, `base_version`, `columns` and `manifest_sha256`.
- `BlobQuery`: `sha256` (1 to 5000 unique lowercase hex digests) and `base_version`
  (`null`: the latest ready collection version; `0`: none, so all images are missing).
- `BlobMissing`: `base_version` (the version compared with, or `null`), `missing` (in the
  order of the query) and `present` (the number of the other digests).

```bash
curl -X POST "$MAPI/v1/datasets/$DATASET/blobs/missing" -H "Authorization: Bearer $MAPI_TOKEN" \
  -H "X-Mapi-Project: growth" -H "Content-Type: application/json" \
  -d '{"sha256": ["'"$(sha256sum photo.jpg | cut -c1-64)"'"]}'
```

## Client dashboards and share links <span class="mapi-badge">v0.16</span> { #v016 }

v0.16 adds client dashboards: an analyst publishes a dashboard on a model version or an
endpoint, gives it to client users (the project role `client`) and makes share links for
persons without an account. Each dashboard keeps an append-only history of readouts.
[Client dashboards](../concepts/client-dashboards.md) tells how the parts work. The guides
are [Build a client dashboard](../guides/client-dashboards.md) and
[Share dashboards securely with a share link](../guides/sharing-dashboards-securely.md).

The contracts are in `mapi_spec.dashboards` (DTOs) and `mapi_spec.dashboard_tools` (the
read-only tool surface). `mapi_spec.api.V016_ENDPOINTS` lists the routes below.

### Project routes { #v016-endpoints }

All of them need the `X-Mapi-Project` header (or a project in the token). The access column
of each route is in the [permissions reference](generated/permissions.md):

- `dashboard` `read`: lists, `get_dashboard`, revisions and readouts. A client sees only the
  published dashboards that a grant gives them. Other dashboards answer `404`.
- `dashboard` `run`: the grid, what-ifs, scenarios, the actuals template and uploads (client
  and higher).
- `dashboard` `update` (editor): the draft, validate, publish, refresh, readout review and
  refit requests. `publish_dashboard` also needs the `runner` role (`403 FORBIDDEN`), and the
  caller becomes the run-as owner. `approve_dashboard_refit_request` also needs `run` on
  `workflow` and `create` on `run`.
- `dashboard` `delete` (editor): archive. It revokes all share links.
- `dashboard_grant` and `dashboard_share` (editor): grants and share links. A share link that
  allows inputs needs the `runner` role.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/dashboards` | Dashboards of the project (a client sees only the published ones granted to them) | — | `Page[DashboardSummary]` | 200 | — |
| `POST /v1/dashboards` | Create a dashboard draft | `DashboardCreate` | `Dashboard` | 201 | `SCHEMA_INVALID`, `CONFLICT` |
| `GET /v1/dashboards/{dashboard_id}` | A dashboard (viewers and up: Dashboard; a client: ClientDashboard) | — | `Dashboard` | 200 | `NOT_FOUND` |
| `PUT /v1/dashboards/{dashboard_id}/draft` | Replace the draft spec (If-Match: the draft_etag) | `DashboardDraftUpdate` | `Dashboard` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `DASHBOARD_SPEC_STALE`, `PRECONDITION_FAILED`, `DASHBOARD_LAYOUT_RETIRED` |
| `POST /v1/dashboards/{dashboard_id}:validate` | Check whether the draft can be published | — | `DashboardValidation` | 200 | `NOT_FOUND` |
| `POST /v1/dashboards/{dashboard_id}:publish` | Publish the draft as a new revision (needs runner; queues a baseline readout). Optional `If-Match`: the `draft_etag` you checked | — | `Dashboard` | 200 | `NOT_FOUND`, `FORBIDDEN`, `SCHEMA_INVALID`, `NOT_READY`, `CONFLICT`, `DASHBOARD_SPEC_STALE` |
| `POST /v1/dashboards/{dashboard_id}:archive` | Archive a dashboard (revokes its share links) | — | `Dashboard` | 200 | `NOT_FOUND` |
| `GET /v1/dashboards/{dashboard_id}/revisions` | Published revisions (newest first) | — | `Page[DashboardRevision]` | 200 | `NOT_FOUND` |
| `GET /v1/dashboards/{dashboard_id}/grants` | Client users who see the dashboard | — | `Page[DashboardGrant]` | 200 | `NOT_FOUND` |
| `PUT /v1/dashboards/{dashboard_id}/grants/{user_id}` | Grant the dashboard to a member of the project (idempotent) | — | `DashboardGrant` | 200 | `NOT_FOUND`, `CONFLICT` |
| `DELETE /v1/dashboards/{dashboard_id}/grants/{user_id}` | Take the dashboard away from a user (idempotent) | — | — | 204 | `NOT_FOUND` |
| `GET /v1/dashboards/{dashboard_id}/shares` | Share links (never their tokens) | — | `Page[DashboardShare]` | 200 | `NOT_FOUND` |
| `POST /v1/dashboards/{dashboard_id}/shares` | Create a share link (its token is shown once) | `DashboardShareCreate` | `DashboardShareCreated` | 201 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `DASHBOARD_NOT_PUBLISHED` |
| `POST /v1/dashboards/{dashboard_id}/shares/{share_id}:revoke` | Revoke a share link (idempotent; the next request with it fails) | — | `DashboardShare` | 200 | `NOT_FOUND` |
| `GET /v1/dashboards/{dashboard_id}/grid` | The response grid of the pinned version, clipped to the dashboard's channels | — | `DashboardGrid` | 200 | `NOT_FOUND`, `DASHBOARD_INPUT_DISABLED` |
| `POST /v1/dashboards/{dashboard_id}/whatif:evaluate` | Evaluate a spend plan on the grid (no run, nothing saved) | `WhatIfRequest` | `WhatIfResult` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `SCENARIO_OUT_OF_RANGE`, `DASHBOARD_INPUT_DISABLED` |
| `POST /v1/dashboards/{dashboard_id}/scenarios` | Save a scenario as a private readout (exact: a score run; Prefer: wait=N -> 200 with the readout if done, else 202 with its header) | `ScenarioSave` | `Readout` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `SCENARIO_OUT_OF_RANGE`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT` |
| `GET /v1/dashboards/{dashboard_id}/actuals/template` | The table an actuals upload fills in, and what happens to the numbers | — | `ActualsTemplate` | 200 | `NOT_FOUND`, `DASHBOARD_INPUT_DISABLED` |
| `POST /v1/dashboards/{dashboard_id}/actuals` | Send new actuals: a readout compares (or conditions) the model on them; optionally ask the analyst for a refit | `ActualsSubmit` | `ReadoutHeader` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `ACTUALS_INVALID`, `ACTUALS_NOT_SUPPORTED`, `PAYLOAD_TOO_LARGE`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT` |
| `GET /v1/dashboards/{dashboard_id}/readouts` | Readouts newest first (published, plus the caller's private ones; analysts: all) | — | `ReadoutList` | 200 | `NOT_FOUND` |
| `GET /v1/dashboards/{dashboard_id}/readouts/{seq}` | One readout with its snapshot (poll it while it is being built) | — | `Readout` | 200 | `NOT_FOUND` |
| `POST /v1/dashboards/{dashboard_id}/readouts/{seq}:publish` | Publish a readout that waits for review into the history | — | `ReadoutHeader` | 200 | `NOT_FOUND`, `CONFLICT` |
| `POST /v1/dashboards/{dashboard_id}/readouts/{seq}:hide` | Hide a readout from clients (kept for audit) | — | `ReadoutHeader` | 200 | `NOT_FOUND`, `CONFLICT` |
| `POST /v1/dashboards/{dashboard_id}:refresh` | Queue a refresh readout of the published revision | — | `ReadoutHeader` | 202 | `NOT_FOUND`, `DASHBOARD_NOT_PUBLISHED`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT` |
| `GET /v1/dashboards/{dashboard_id}/refit-requests` | Refit requests (newest first) | — | `Page[DashboardRefitRequest]` | 200 | `NOT_FOUND` |
| `POST /v1/dashboards/{dashboard_id}/refit-requests/{request_id}:approve` | Approve a refit request: publish its readout, ingest the numbers as a dataset version and start the refit workflow as you | `RefitRequestDecision` | `DashboardRefitRequest` | 200 | `NOT_FOUND`, `FORBIDDEN`, `CONFLICT`, `WORKFLOW_NOT_RUNNABLE`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT` |
| `POST /v1/dashboards/{dashboard_id}/refit-requests/{request_id}:reject` | Reject a refit request (nothing runs) | `RefitRequestDecision` | `DashboardRefitRequest` | 200 | `NOT_FOUND`, `CONFLICT` |

`get_dashboard` gives a `Dashboard` to viewers and higher roles, and a `ClientDashboard` to a
client user. `update_dashboard_draft` needs `If-Match: <draft_etag>` (`412
PRECONDITION_FAILED` if a different edit came first). `save_dashboard_scenario` takes
`Prefer: wait=N` (a maximum of 30): `200` with the `Readout` if it is ready, else `202` with
its `ReadoutHeader`. Poll `GET …/readouts/{seq}` until `status` is `ready` or `failed`.
`submit_dashboard_actuals`, `refresh_dashboard` and `approve_dashboard_refit_request` accept
`Idempotency-Key`. `list_dashboard_readouts` takes `kind`, `visibility`, `before_seq` and
`limit` (a maximum of 50) and pages back with `next_before_seq`.

`CLIENT_OPERATIONS` is the set of operations that a `client` can call: `list_dashboards`,
`get_dashboard`, `get_dashboard_grid`, `evaluate_dashboard_whatif`,
`save_dashboard_scenario`, `get_dashboard_actuals_template`, `submit_dashboard_actuals`,
`list_dashboard_readouts`, `get_dashboard_readout`, `get_me` and the `/auth/*` session routes.
All other operations answer `404` to a client
([Tenancy and authentication](../concepts/tenancy-and-auth.md#the-client-role)).

### Public share routes { #v016-share }

These routes are public. They take no project, no cookie and no `Authorization` header: the
server removes `Cookie` and `Authorization`, and allows only the origin of the web app, with
no credentials. `create_share_session` exchanges the token (and the passcode) for a session
`mps_…`. All other share routes need the session in `X-Mapi-Share`. Each request looks up the
link again, so a revoked or expired link answers `410 LINK_EXPIRED` on the next request.
Answers set `Cache-Control: private, no-store` and `Referrer-Policy: no-referrer`.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/share-sessions` | Public: exchange a share token (and its passcode) for a short-lived session | `ShareSessionCreate` | `ShareSession` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `LINK_EXPIRED`, `SHARE_PASSCODE_REQUIRED`, `SHARE_PASSCODE_INVALID`, `SHARE_LOCKED`, `RATE_LIMITED` |
| `POST /v1/share-sessions:refresh` | Public: a fresh session while the link is valid | — | `ShareSession` | 200 | `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED` |
| `GET /v1/shared/dashboard` | Public: the shared dashboard (published revision) | — | `ClientDashboard` | 200 | `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED` |
| `GET /v1/shared/readouts` | Public: published readouts and this link's private ones | — | `ReadoutList` | 200 | `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED` |
| `GET /v1/shared/readouts/{seq}` | Public: one readout | — | `Readout` | 200 | `NOT_FOUND`, `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED` |
| `GET /v1/shared/grid` | Public: the response grid (the link must allow what-ifs) | — | `DashboardGrid` | 200 | `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `DASHBOARD_INPUT_DISABLED` |
| `POST /v1/shared/whatif:evaluate` | Public: evaluate a spend plan on the grid (no run) | `WhatIfRequest` | `WhatIfResult` | 200 | `SCHEMA_INVALID`, `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `SCENARIO_OUT_OF_RANGE`, `DASHBOARD_INPUT_DISABLED` |
| `POST /v1/shared/scenarios` | Public: save a scenario as this link's private readout (Prefer: wait=N) | `ScenarioSave` | `Readout` | 200 | `SCHEMA_INVALID`, `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `SCENARIO_OUT_OF_RANGE`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT` |
| `GET /v1/shared/actuals/template` | Public: the actuals template (the link must allow uploads) | — | `ActualsTemplate` | 200 | `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `DASHBOARD_INPUT_DISABLED` |
| `POST /v1/shared/actuals` | Public: send new actuals (the readout waits for the analyst's review) | `ActualsSubmit` | `ReadoutHeader` | 202 | `SCHEMA_INVALID`, `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `ACTUALS_INVALID`, `ACTUALS_NOT_SUPPORTED`, `PAYLOAD_TOO_LARGE`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT` |

Rate limits: 120 requests each minute from one client address, valid or not, counted before
the token check (`MAPI_SHARE_IP_RATE_PER_MINUTE`), and 300 each minute for each link
(`MAPI_SHARE_RATE_PER_MINUTE`). After 5 wrong passcodes, the link answers `429 SHARE_LOCKED`
with `Retry-After` for 15 minutes. The grid, what-if and scenario routes need a link that
allows `whatif`. The actuals routes need `actuals`. Else the answer is
`409 DASHBOARD_INPUT_DISABLED`. A share link sees the published readouts and the private
readouts that it made itself.

### The DTOs { #v016-dtos }

All of these are in `mapi_spec.dashboards`, except the tool DTOs.

- `DashboardSpec`: `layout_version` (1), `title`, `client_name`, `summary`, `period_label`
  (`week`, `month` or `period`), `source` (`DashboardSource`: `model_version` with `model_id`
  and `version`, or `endpoint` with `alias`), `kpi` (`KpiDef`: `variable`, `label`, `unit`,
  `currency`, `decimals`, `value_per_unit`), `channels` (`ChannelDef`: `name`, `label`,
  `min_mult`, `max_mult`, `step`; a maximum of 40), `tiles` (a maximum of 4), `tabs`, `whatif`
  (`WhatIfInputs`: `enabled`, `exact`), `actuals` (`ActualsInputs`: `enabled`, `publish`
  (`review` or `auto`), `refit_workflow_id`, `allow_refit_requests`), `refresh`
  (`RefreshPolicy`: `workflow_id`, `follow_endpoint`), `limits` (`DashboardLimits`:
  `exact_runs_per_day`, default 20), `show_technical` and `note`. Plain text only; a maximum
  of 64 KiB.
- `DashboardCreate` (`name`, `spec`), `DashboardDraftUpdate` (`spec`) and
  `DashboardValidation` (`ok`, `issues`).
- `Dashboard`: `id` (`dsh_…`), `name`, `status` (`draft`, `published`, `archived`),
  `draft_spec`, `draft_etag`, `published_revision` (a `DashboardRevision`: `id` `dsr_…`,
  `seq`, `spec`, `spec_hash`, `model_version_id`, `model_ref`, `endpoint_alias`,
  `endpoint_revision`), `run_as`, `live_inputs` (`ok` or `paused`), `problem` and
  `latest_readout`. `DashboardSummary` is the list item.
- `ClientDashboard`: what a client or a share link sees: `title`, `client_name`, `summary`,
  `note`, `period_label`, `kpi`, `channels`, `tiles`, `tabs`, `inputs` (`EffectiveInputs`:
  `whatif`, `exact`, `actuals`, `actuals_mode` (`compared` or `conditioned`),
  `refit_requests`), `live_inputs`, `show_technical`, `latest_readout` and `ends_at` (the
  expiry of a share link).
- `ReadoutHeader`: `seq`, `kind` (`baseline`, `refresh`, `scenario`, `actuals`), `trigger`,
  `visibility` (`published`, `private`, `pending_review`, `hidden`), `status` (`queued`,
  `running`, `materialising`, `ready`, `failed`), `title`, `period`, `model_version_id`,
  `model_ref`, `endpoint_revision`, `created_at`, `ready_at` and `refit_status`. `Readout`
  adds `snapshot` and `problem`. `ReadoutList` has `items` and `next_before_seq`.
- `ReadoutSnapshot` (a maximum of 256 KiB): `lead`, `tiles` (`KpiValue`), `channels`
  (`ChannelReadout`: `spend`, `contribution`, `share`, `roi`, `roi_low`, `roi_high`, `mroi`,
  `zone`), `series` (`Series` of `SeriesPoint`: `t`, `mean`, `low`, `high`, `actual`; a
  maximum of 520 points), `accuracy` (`ActualsAccuracy`: `mape`, `bias`, `band_hit_rate`, `n`),
  `conditioning`, `scenario`, `source_run_ids`, `input_fingerprint`, `notes_plain` and
  `technical`.
- `DashboardGrid` (a `ResponseGridView` clipped to the channels of the dashboard),
  `WhatIfRequest` (`multipliers`: channel to multiplier, 1 is the current plan),
  `WhatIfResult` (`tiles`, `channels`, `delta_kpi`, `lead`) and `ScenarioSave` (`multipliers`,
  `exact`, `label`).
- `ActualsTemplate` (`mode`, `input_table`, `kpi_column`, `example_csv`, `max_rows` (520)) and
  `ActualsSubmit` (`inputs` as XrJSON, `label`, `request_refit`).
- `DashboardGrant` (`user_id`, `email`, `display_name`, `granted_by`, `created_at`).
- `DashboardShareCreate` (`label`, `expires_in_days` 1 to 365, default 30, `passcode` 8 to 128
  characters, `allowed_inputs`: `whatif`, `actuals`), `DashboardShare` (`id` `dss_…`, `label`,
  `display` `mpd_…x7k2`, `status`, `has_passcode`, `allowed_inputs`, `views`,
  `last_viewed_at`, `locked_until`, `expires_at`, `revoked_at`) and `DashboardShareCreated`
  (adds `token` and `url_fragment`, one time only).
- `ShareSessionCreate` (`token`, `passcode`) and `ShareSession` (`session`, `expires_at`,
  `dashboard`).
- `DashboardRefitRequest` (`id` `drr_…`, `dashboard_id`, `readout_seq`, `status` (`open`,
  `approved`, `rejected`, `superseded`, `failed`), `requested_by_kind` (`member`, `client`,
  `share`), `requested_by`, `decided_by`, `decided_at`, `note`, `workflow_run_id`,
  `dataset_version_id`, `problem`) and `RefitRequestDecision` (`note`).

```bash
curl -s "$MAPI/v1/dashboards/$DASHBOARD/readouts?kind=actuals&limit=10" \
  -H "Authorization: Bearer $MAPI_TOKEN" -H "X-Mapi-Project: growth"
```

## Dashboards for any model type <span class="mapi-badge">v0.17</span> { #v017 }

v0.17 adds layout 2 dashboards: a dashboard for any model family (media planner, forecast,
regression, classifier, causal impact, field map, image, generic), made of panels and built
from a preset. New dashboards are layout 2 (`MAPI_DASHBOARD_LAYOUT1_CREATE`, default `false`,
refuses a new layout 1 spec with `422 DASHBOARD_LAYOUT_RETIRED`), and a worker moves every
layout 1 dashboard to layout 2 once (`MAPI_DASHBOARD_AUTO_UPGRADE`). Layout 1 revisions,
stored readouts and share links keep working. [What's new in 0.17](../whats-new-0.17.md) and
[Client dashboards](../concepts/client-dashboards.md) tell how the parts work.

The contracts are in `mapi_spec.dashboard_v2` (DTOs), `mapi_spec.dashboard_presets` (the
presets) and `mapi_spec.dashboard_tools` (six new read-only tools).
`mapi_spec.api.V017_ENDPOINTS` lists the routes below; the v0.16 routes take a layout 2 spec
and give layout 2 readouts (`ReadoutHeader.kind` adds `prediction` and `batch`).

### Project routes { #v017-endpoints }

They need the `X-Mapi-Project` header, as the v0.16 routes. Presets are `dashboard` `create`
with `model` `read`; sources and upgrade are `dashboard` `update` (editor); predictions, keep,
the batch template and batch scoring are `dashboard` `run` (client and higher); the
predictions download and pictures are `dashboard` `read`. Keep and the predictions download
also need the readout's owner or an editor. `CLIENT_OPERATIONS`
adds `submit_dashboard_predictions`, `keep_dashboard_readout`, `get_dashboard_batch_template`,
`submit_dashboard_batch`, `download_dashboard_predictions` and `get_dashboard_asset`. A client
or a share link cannot score image files (`409 DASHBOARD_INPUT_DISABLED`).

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `GET /v1/dashboards:presets` | Presets that fit a model version (or an endpoint), best first, and the compiled layout 2 spec of the first (nothing is saved) | — | `DashboardPresets` | 200 | `NOT_FOUND`, `SCHEMA_INVALID` |
| `GET /v1/dashboards/{dashboard_id}/sources` | What the draft's model version offers to panels and inputs (outputs, metrics, scorecard checks, pictures, inputs) | — | `SourceCatalog` | 200 | `NOT_FOUND` |
| `POST /v1/dashboards/{dashboard_id}:upgrade` | Convert a layout 1 draft to layout 2 and save it as the draft (If-Match: the draft_etag; SCHEMA_INVALID with the issues when it cannot be converted); publish it as usual | — | `DashboardUpgrade` | 200 | `NOT_FOUND`, `SCHEMA_INVALID`, `DASHBOARD_SPEC_STALE`, `PRECONDITION_FAILED`, `CONFLICT` |
| `POST /v1/dashboards/{dashboard_id}/predictions` | Score scenario rows (values checked against the published revision): a private prediction readout (Prefer: wait=N -> 200 with the readout if done, else 202 with its header) | `ScenarioRowsRequest` | `Readout` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT`, `DASHBOARD_INPUT_INVALID`, `PAYLOAD_TOO_LARGE` |
| `POST /v1/dashboards/{dashboard_id}/readouts/{seq}:keep` | Keep a tried case (a private prediction readout): it no longer expires and waits for an editor's review before it can enter the history (its owner or an editor) | — | `ReadoutHeader` | 200 | `NOT_FOUND`, `CONFLICT` |
| `GET /v1/dashboards/{dashboard_id}/batch/template` | The columns of a batch file, an example CSV and the row cap | — | `BatchTemplate` | 200 | `NOT_FOUND`, `DASHBOARD_INPUT_DISABLED` |
| `POST /v1/dashboards/{dashboard_id}/batch` | Score a file of new cases: a private batch readout with a summary and a predictions download (Prefer: wait=N -> 200 with the readout if done, else 202 with its header) | `BatchSubmit` | `Readout` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT`, `DASHBOARD_INPUT_INVALID`, `PAYLOAD_TOO_LARGE`, `DASHBOARD_BATCH_TOO_LARGE` |
| `GET /v1/dashboards/{dashboard_id}/readouts/{seq}/predictions.csv` | The predictions of a batch readout as CSV (its owner or an editor) | — | `text/csv` | 200 | `NOT_FOUND`, `DASHBOARD_DOWNLOAD_GONE` |
| `GET /v1/dashboards/{dashboard_id}/assets/{asset_id}` | A picture of the dashboard (PNG): a client reads only those of the published revision, members those of any revision | — | `image/png` | 200 | `NOT_FOUND` |

`list_dashboard_presets` takes `model_id` and `version`, or `alias`. `upgrade_dashboard` needs
`If-Match: <draft_etag>` (`412 PRECONDITION_FAILED` without it); a draft that cannot be
converted answers `422 SCHEMA_INVALID` with the issues. `update_dashboard_draft` answers `422
DASHBOARD_LAYOUT_RETIRED` for a layout 1 spec on a layout 2 draft (unless
`MAPI_DASHBOARD_LAYOUT1_CREATE` is on). `submit_dashboard_predictions` and
`submit_dashboard_batch` accept `Idempotency-Key` and `Prefer: wait=N` (a maximum of 30); they
answer `202` with the readout's header, or `200` with the `Readout` when a cached readout is
ready at once or the run finished within the wait (`Preference-Applied` says so). Poll `GET …/readouts/{seq}` until `status` is `ready` or `failed`. A tried case is
private and expires after `MAPI_DASHBOARD_PRIVATE_TTL_DAYS`; `keep_dashboard_readout` moves it
to `pending_review`, and an editor's `:publish` puts it in the history. The predictions CSV
prefixes a cell that looks like a formula with `'`.

### Public share routes { #v017-share }

The same rules as the [v0.16 share routes](#v016-share): no project, no cookie, the session
in `X-Mapi-Share`. A link must allow `scenario_rows` for predictions and `batch` for batch
scoring (`DashboardShareCreate.allowed_inputs`). A share link cannot keep a case.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/shared/predictions` | Public: score scenario rows as this link's private readout (Prefer: wait=N -> 200 with the readout if done, else 202 with its header) | `ScenarioRowsRequest` | `Readout` | 202 | `SCHEMA_INVALID`, `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT`, `DASHBOARD_INPUT_INVALID`, `PAYLOAD_TOO_LARGE` |
| `GET /v1/shared/batch/template` | Public: the batch file template (the link must allow batch scoring) | — | `BatchTemplate` | 200 | `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `DASHBOARD_INPUT_DISABLED` |
| `POST /v1/shared/batch` | Public: score a file of new cases as this link's private readout (Prefer: wait=N -> 200 with the readout if done, else 202 with its header) | `BatchSubmit` | `Readout` | 202 | `SCHEMA_INVALID`, `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `DASHBOARD_INPUT_DISABLED`, `DASHBOARD_LIVE_PAUSED`, `DASHBOARD_RUN_LIMIT`, `QUOTA_EXCEEDED`, `IDEMPOTENCY_CONFLICT`, `DASHBOARD_INPUT_INVALID`, `PAYLOAD_TOO_LARGE`, `DASHBOARD_BATCH_TOO_LARGE` |
| `GET /v1/shared/readouts/{seq}/predictions.csv` | Public: the predictions CSV of this link's own batch readout | — | `text/csv` | 200 | `NOT_FOUND`, `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED`, `DASHBOARD_DOWNLOAD_GONE` |
| `GET /v1/shared/assets/{asset_id}` | Public: a picture of the shared dashboard (PNG) | — | `image/png` | 200 | `NOT_FOUND`, `UNAUTHENTICATED`, `LINK_EXPIRED`, `RATE_LIMITED` |

### The DTOs { #v017-dtos }

All of these are in `mapi_spec.dashboard_v2`.

- `DashboardSpecV2`: `layout_version` (2), `preset` (`mmm_planner`, `forecast`, `regression`,
  `classifier`, `causal_impact`, `field_map`, `image`, `generic`), `title`, `client_name`,
  `summary`, `note`, `period_label`, `source`, `subject` (the result the dashboard is about),
  `panels` (KPI, chart, table, note, recipe and media planner panels), `mmm`, `scenario_rows`,
  `actuals`, `batch`, `refresh`, `limits` and `show_technical`.
- `DashboardPresets` (`suggestions`: `PresetSuggestion` with `preset`, `reasons` and
  `blocked_inputs`; `spec`: the compiled spec of the first; `issues`) and `SourceCatalog`
  (`outputs`, `metrics`, `scorecard`, `pictures`, `inputs`, `score_modes`, `family` and the
  shape of the model's input).
- `DashboardUpgrade` (`dashboard`, `issues`, `notes`). A dashboard whose upgrade stopped has
  `problem` `upgrade_needs_review` and `upgrade_issues`.
- `ScenarioRowsRequest` (`rows`: the values of each case, checked against the published
  inputs with pointers `/rows/<i>/<name>`; `label`).
- `BatchTemplate` (`columns`: `BatchColumn` with `name`, `role`, `type`, `required`, `min`,
  `max`, `choices`; `id_column`, `example_csv`, `max_rows`) and `BatchSubmit` (`inputs` as a
  one-dim XrJSON table along the id column, `label`).
- `Readout` and `ReadoutHeader` (as v0.16) carry layout 2 snapshots: panel blocks,
  `PredictionResult` (`rows`, `band`, `approximate`), `BatchSummary` and the accuracy of an
  actuals readout by kind: `ErrorAccuracy` (`mae`, `rmse`, `mape`, `wape`, `smape`, `bias`,
  `r2`, `band_hit_rate`; the percentages in percent), `ClassAccuracy` (`accuracy`, `brier`,
  `log_score`, `auc`, calibration `bins`, `confusion`) and `EffectAccuracy` (`total`, `low`,
  `high`, `relative` in percent).
- `ClientDashboard` adds `layout_version`, `preset`, `subject`, `panels_meta`,
  `scenario_form`, `batch_form`, `sections` and `upgrade_note` (the one-time note after an
  automatic upgrade).

```bash
curl -s "$MAPI/v1/dashboards:presets?model_id=$MODEL&version=3" \
  -H "Authorization: Bearer $MAPI_TOKEN" -H "X-Mapi-Project: growth"
```

## Report templates and report export <span class="mapi-badge">v0.23</span> { #v023 }

v0.23 adds the export of the results of a model version as a report: a PowerPoint file
(`.pptx`) or a PDF file. A report uses a built-in template (`light`, `midnight`) or a
template that a project member uploaded. [Make a report template](../guides/report-templates.md)
tells how to make a template and what the check refuses.
[Export a report](../guides/model-explorer.md#export-a-report) tells what a report holds.

The contracts are in `mapi_spec.reports`. `mapi_spec.api.V023_ENDPOINTS` lists the routes
below.

### Endpoints { #v023-endpoints }

The routes need the `X-Mapi-Project` header. These access rules apply:

| Routes | Access | Lowest project role |
|---|---|---|
| List the templates, read one template, get the sample report | `library` `read` | viewer |
| Get an upload ticket, start the check | `library` `create` | editor |
| Delete a template | `library` `delete` | editor |
| Export a report, read an export, download the file | `model` `read` | viewer |

`CLIENT_OPERATIONS` has none of these routes. A client user, a share link and a dashboard
read token cannot use them.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/report-templates/uploads` | Get a signed PUT for one template file (.pptx or .pdf, at most 20 MiB; at most 20 templates in a project) | `ReportTemplateUploadRequest` | `ReportTemplateUploadTicket` | 201 | `SCHEMA_INVALID`, `PAYLOAD_TOO_LARGE`, `QUOTA_EXCEEDED` |
| `POST /v1/report-templates` | The file is uploaded: start its check in the sandbox (202, state checking) | `ReportTemplateCreate` | `ReportTemplate` | 202 | `SCHEMA_INVALID`, `NOT_FOUND`, `CONFLICT`, `PAYLOAD_TOO_LARGE`, `QUOTA_EXCEEDED` |
| `GET /v1/report-templates` | The built-in templates and the templates of the project, newest first | — | list of `ReportTemplate` | 200 | — |
| `GET /v1/report-templates/{template_id}` | One template with the result of its check (the problems of a refused file, in plain words) | — | `ReportTemplate` | 200 | `NOT_FOUND` |
| `DELETE /v1/report-templates/{template_id}` | Delete an uploaded template and its files (reports made with it stay) | — | — | 204 | `NOT_FOUND`, `CONFLICT` |
| `GET /v1/report-templates/{template_id}/preview` | The sample report made with a ready template, as a file (the layouts found are in the template's inspection) | — | the file (`.pptx` or `.pdf`) | 200 | `NOT_FOUND`, `CONFLICT` |
| `POST /v1/models/{model_id}/versions/{version}/reports` | Export the report of a model version as a PowerPoint or PDF file (Prefer: wait=N -> 200 if ready, else 202; an identical request returns the stored export) | `ReportExportRequest` | `ReportExport` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `CONFLICT`, `PAYLOAD_TOO_LARGE`, `QUOTA_EXCEEDED` |
| `GET /v1/reports/{report_id}` | An export and, once it is ready, what is in the file | — | `ReportExport` | 200 | `NOT_FOUND` |
| `GET /v1/reports/{report_id}/download` | The exported file (until it expires, 30 days after the export) | — | the file (`.pptx` or `.pdf`) | 200 | `NOT_FOUND`, `CONFLICT` |

These rules apply to the routes:

- **Upload.** `create_report_template_upload` answers with a signed `PUT` address
  (`upload.url`). Send the file to that address with each header of `upload.headers`. The
  file does not go through the API. Then `create_report_template` starts the check.
- **Check.** The `template_check` run opens the file in the sandbox. Read the template
  until `state` is `ready`, `refused` or `failed`. A refused template has its problems in
  `inspection.problems`. Each problem has a `code` and a plain `message`.
- **Template ids.** A built-in template has its name as its id (`light`, `midnight`). An
  uploaded template has an `rtp_...` id. A built-in template has no sample report, and you
  cannot delete it (`409 CONFLICT`).
- **Export.** `create_model_report` accepts `Idempotency-Key` and `Prefer: wait=N` (a
  maximum of 60). It answers `200` when the export is ready or failed, and `202` while the
  export runs. Then poll `GET /v1/reports/{report_id}` until `state` is not `running`.
- **Pictures.** `images` holds PNG pictures of interactive (Plotly) charts, one picture for
  each chart. The platform draws the other charts. A report holds the first 24 charts of
  the model version: the charts for business readers first, then the charts by id. The API
  refuses a request with `422 SCHEMA_INVALID`, and the message names the chart, when a
  picture is for one of these:
    - an id that is not a chart of the model version
    - a chart that the platform draws (a Vega-Lite chart)
    - a chart that is not in the first 24 charts
- **Reuse.** An identical request of the project returns the stored export (`reused` is
  `true`) and starts no run.
- **Files.** `preview_report_template` and `download_report` answer with the bytes of the
  file and a `Content-Disposition` header. They do not answer with a link to storage.
- **Limits.** A template file has a maximum of 20 MiB (`413 PAYLOAD_TOO_LARGE`). A project
  has a maximum of 20 templates, and a user can start 30 exports in 24 hours
  (`429 QUOTA_EXCEEDED`). The platform keeps an exported file for 30 days. After that time,
  `download_report` answers `409 CONFLICT`.

### The DTOs { #v023-dtos }

All of these are in `mapi_spec.reports`.

- `ReportTemplateUploadRequest` (`name`, `format`: `pptx` or `pdf`, `size_bytes`, `pdf`:
  `PdfOptions` with `margins` in percent and `text_tone`) and `ReportTemplateUploadTicket`
  (`template_id`, `upload`, `expires_at`).
- `ReportTemplateCreate` (`template_id`).
- `ReportTemplate` (`id`, `name`, `builtin`, `formats`, `state`: `uploading`, `checking`,
  `ready`, `refused` or `failed`, `pdf`, `size_bytes`, `check_run_id`, `inspection`,
  `has_sample`, `created_by`, `created_at`).
- `TemplateInspection` (`ok`, `layouts`: `TemplateLayout` with `role`, `layout`, `found_by`
  and `placeholders`; `warnings`: `TemplateWarning`; `problems`: `TemplateProblem` with
  `code`, `message`, `path` and `detail`).
- `ReportExportRequest` (`format`, `template`: `{"kind": "builtin", "name": ...}` or
  `{"kind": "uploaded", "template_id": ...}`, `images`: `ReportChartImage` with `plot_id`
  and `png_base64`).
- `ReportExport` (`id`, `state`: `running`, `ready`, `failed` or `expired`, `format`,
  `template`, `model_id`, `model_name`, `version`, `run_id`, `reused`, `filename`, `pages`,
  `size_bytes`, `charts`: `ReportChartOutcome` with `drawn`, `reason` and `message`;
  `charts_left_out`, `problem`, `created_at`, `expires_at`).

```bash
curl -s -X POST "$MAPI/v1/models/$MODEL/versions/3/reports" \
  -H "Authorization: Bearer $MAPI_TOKEN" -H "X-Mapi-Project: growth" \
  -H "Content-Type: application/json" -H "Prefer: wait=30" \
  -d '{"format": "pdf", "template": {"kind": "builtin", "name": "light"}}'
```

### The narrative of a report <span class="mapi-badge">v0.24</span> { #v024-report-narrative }

v0.24 gives each report a narrative: a summary, a finding for each chart and
recommendations. [The narrative of a report](../guides/model-explorer.md#report-narrative)
tells what a reader sees. One route plans a narrative, and the export route carries it.

| Endpoint | Purpose | Request | Response | Success | Errors |
|---|---|---|---|---|---|
| `POST /v1/models/{model_id}/versions/{version}/report-narrative` | Plan the narrative of the report of a model version. The answer is the narrative of the template when the assistant does not write it | `ReportNarrativeRequest` | `ReportNarrativePlan` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `FORBIDDEN`, `RATE_LIMITED` |
| `POST /v1/models/{model_id}/versions/{version}/reports` | The export route of v0.23. Its request can hold a `narrative` | `ReportExportRequest` | `ReportExport` | 200 | `SCHEMA_INVALID`, `NOT_FOUND`, `CONFLICT`, `PAYLOAD_TOO_LARGE`, `QUOTA_EXCEEDED` |

These access rules apply to `create_report_narrative`:

- It needs `model` `read`, as the export does. The lowest project role is viewer.
- It needs a web session. An API token gets `403 FORBIDDEN`, with each scope.
- A client user, a share link and a dashboard read token cannot use it.
- It stores nothing. The answer is a document for the person to read and change.

These rules apply to the plan:

- **The charts.** The narrative names only the charts of the report. These are the first 24
  charts of the model version, in the sequence that the export uses.
- **The template.** `use_assistant: false` asks for the narrative of the template. The
  template writes the `full` length only. Its narrative has `length: "full"` for each
  request.
- **The assistant.** `use_assistant: true` (the default) asks the assistant. When the
  assistant is not available to the caller, or its answer does not pass the checks below,
  the answer is the narrative of the template with a `fallback`. `fallback.kind` gives the
  cause. In this release the route does not call the assistant, and the kind is `off`.
- **The checks on a narrative of the assistant.** The platform accepts it only as a whole.
  One of these problems rejects it, and the kind is then `invalid_output`:
    - a chart id that is not a chart of the report, or a chart that a list names two times
    - a text that is empty, or longer than its limit, after the platform removes links,
      markup and control characters (the platform does not cut a text to make it fit)
    - a number that is not in the stored metrics or the scorecard of the model version
- **The number rule.** A number is correct when it is equal to a stored value after
  rounding to the digits that it shows. A number with `%` can also be 100 times a stored
  value, because the platform reads each stored value as a fraction. Thus a stored `mape`
  of 2.785 (in percent) permits "2.8%" and does not permit "278.5%". A whole number from 0
  to 10 without a unit is a count, and the platform does not check it. A date must be in a
  message of the scorecard. A number that is only in the caption of a chart, or in the name
  of the model or the dataset, rejects the narrative.

These rules apply to an export with a `narrative`:

- **Without a narrative.** The platform writes the narrative of the template. Thus each
  report has a narrative. A request without a narrative and a request that sends the
  narrative of the template without changes are the same request, and the second one
  returns the stored export.
- **A report without the narrative pages.** Send a narrative that has no summary, no chart
  notes and no recommendations: `{"source": "template"}`.
- **What the export checks.** The shape of the narrative, its chart ids, the lengths of its
  texts and the characters of its texts. A chart id that is not a chart of the report gets
  `422 SCHEMA_INVALID`, and `pointer` gives the place, for example
  `/body/narrative/order/1`. The platform removes links, markup and control characters. It
  cuts a text that is too long at its limit.
- **What the export does not check.** The numbers. The platform checks the numbers when it
  plans a narrative. After a person changes the text, the person is responsible for it.
- **`source`.** The export uses the `source` of the request. A narrative with
  `source: "assistant"` gets this line on the Summary page: "Written with an AI model.
  Check the numbers against the pages that follow."
- **Reuse.** The narrative is a part of the request. Two requests with different narratives
  are two exports.
- **A chart that the narrative leaves out.** It has no page. The Caveats page lists it, and
  its entry in `ReportExport.charts` has `drawn: false` and `reason: "left_out"`.
- **A runner from before v0.24.** It refuses a job that has a narrative. Deploy the runner
  image of v0.24 before the server.

The DTOs:

- `ReportNarrativeRequest` (`audience`: `business` or `analyst`, `length`: `executive` or
  `full`, `use_assistant`) and `ReportNarrativePlan` (`narrative`, `fallback`, `usage`).
  These two are in `mapi_spec.assistant`.
- `ReportNarrative` (`audience`, `length`, `summary`: a maximum of 5 texts of 400
  characters, `chart_notes`: `ReportChartNote` with `chart_id`, `finding` of a maximum of
  200 characters and `so_what` of a maximum of 400 characters, `order`, `leave_out`,
  `recommendations`: a maximum of 5 texts of 400 characters, `source`: `template` or
  `assistant`). It is in `mapi_spec.reports`.

```bash
curl -s -X POST "$MAPI/v1/models/$MODEL/versions/3/reports" \
  -H "Authorization: Bearer $MAPI_TOKEN" -H "X-Mapi-Project: growth" \
  -H "Content-Type: application/json" -H "Prefer: wait=30" \
  -d '{"format": "pptx", "narrative": {"source": "template",
       "summary": ["Sales follow the season. The forecast is correct for the last 8 weeks."],
       "leave_out": ["core.convergence"]}}'
```

## DTO index

All of these models are in `mapi_spec.api`, unless the table gives a different module. Each
model has a schema in the OpenAPI document and in `export_schemas()` as `api-<Name>.json`.

| Area | Models |
|---|---|
| Envelope | `Page[T]`, `ObjectRef`, `ArtifactLink`, `Health`, `HealthCheck`, `Problem` (`mapi_spec`) |
| Projects | `Project` |
| Datasets | `DatasetCreate`, `Dataset`, `UploadCreate`, `UploadSession`, `IngestMapping`, `DimMapping`, `VarMapping`, `ImageFolderOptions` (v0.14, `mapi_spec.ingest`), `DatasetVersionCreate`, `DatasetVersion`, `DatasetVersionStatus` |
| Specs | `SpecCreate`, `SpecDoc`, `SpecRevisionCreate`, `SpecRevision`, `ValidateRequest`, `ValidateResponse`, `StageSchema` |
| Runs | `RunCreate`, `RunRetry`, `Run`, `RunCost`, `ProgressSnapshot`, `RunEventView`, `LogLine`, `SseEventName` |
| Run tracking (v0.11) | `RunPatch`, `MetricSeries`, `MetricHistory`, `MetricHistorySeries`, `MetricPointIn`, `MetricsWrite`, `MetricsWriteResult`, `RunParam`, `ParamsWrite`, `ParamsWriteResult`, `TrackingFrame`, `TrackingLimits`, `RunRef`, `RunFilter`, `RunOrder` (`mapi_spec.tracking`) |
| Media, comparison, experiments and views (v0.14) | `RunMedia`, `MediaKeySummary`, `MediaWrite`, `MediaTable` (`mapi_spec.media`), `Experiment`, `ExperimentCreate`, `ExperimentPatch`, `ExperimentRunsWrite`, `ExperimentRunsResult`, `RunView`, `RunViewCreate`, `RunViewPatch`, `RunViewQuery`, `RunKeys`, `RunKeyCount`, `RunCompare`, `CompareSummary`, `CompareSeries`, `CompareMetric`, `CompareParam`, `CompareMedia` |
| Models | `Model`, `ModelVersion`, `Scorecard`, `ScorecardItem`, `Lineage`, `ScoreCall`, `ScoreInline`, `ScoreCallResult`, `ModelInputSchema`, `BundleManifest` (`mapi_spec.run`) |
| Plots and catalog | `PlotListItem`, `PlotSpec` (`mapi_spec`), `PlotValidateResponse`, `CatalogResponse`, `ModelCatalogEntry`, `StepCatalogEntry`, `PlotCatalogEntry` (`mapi_spec`) |
| Identity (v0.3) | `Me`, `MeTenant`, `MeProject`, `Tenant`, `TenantCreate`, `TenantUpdate`, `TenantAdminUpdate`, `ProjectCreate`, `ProjectUpdate`, `Membership`, `MembershipCreate`, `MembershipUpdate`, `Principal` (`mapi_spec.tenancy`) |
| Tokens (v0.3) | `TokenCreate`, `TokenCreated`, `ApiToken` (`mapi_spec.tokens`) |
| Usage and cost (v0.3) | `UsageReport`, `CostTotals`, `RunCost`, `CostLedgerEntry`, `CostEstimate` (`mapi_spec.cost`), `QuotaLimitStatus` (`mapi_spec.quotas`) |
| Operators (v0.3) | `QuotaPolicy`, `QuotaPolicyUpsert`, `QuotaDecision` (`mapi_spec.quotas`), `KillSwitches`, `KillSwitchUpdate`, `ExecutorHealth` (`mapi_spec.admin`), `AdminUsageReport`, `TenantCost`, `GlobalSpend`, `AuditEvent` (`mapi_spec.audit`), `ConformanceReport` (`mapi_spec.conformance_executor`) |
| Session and internal (v0.3) | `SessionInfo`, `PubSubPushEnvelope` (`mapi_spec.auth`) |
| Guided mode (v0.4) | `GuidedTemplate`, `DetectRolesRequest`, `ColumnProfile`, `RoleSuggestions`, `GuidedAnswers`, `GuidedDraft` (`mapi_spec.guided`), `WideVarMapping`, `MeridianColumns`, `MffOptions` (`mapi_spec.ingest`) |
| Calibration and what-if (v0.4) | `PriorTranslationRequest`, `PriorTranslation`, `BusinessPriors`, `LiftTest`, `Calibration`, `PriorTranslationResult` (`mapi_spec.calibration`), `GuidedCompile`, `WhatIfScenario`, `WhatIfResult` (`mapi_spec.whatif`), `ResponseGridView` (`mapi_spec.views`), `ScoreRequest` (`mapi_spec`) |
| Endpoints (v0.4) | `Endpoint`, `EndpointPromote`, `EndpointRevision`, `EndpointRollback`, `EndpointScoreCall`, `EndpointSchema`, `EndpointValidation`, `EvaluationPolicy` (`mapi_spec.endpoints`), `PromotionGateDecision` (`mapi_spec.scorecard`), `Snippet`, `SnippetSet` (`mapi_spec.snippets`), `XrJsonDataset` (`mapi_spec.xrjson`) |
| Webhooks (v0.4) | `Webhook`, `WebhookCreate`, `WebhookCreated`, `WebhookUpdate`, `WebhookDelivery`, `WebhookEnvelope` (`mapi_spec.webhooks`) |
| Plots (v0.4) | `SavedPlot`, `SavedPlotCreate`, `PlotRenderRequest`, `PlotRender`, `PlotEmbed`, `PlotEmbedCreate`, `PlotEmbedCreated`, `EmbedView` (`mapi_spec.sharing`) |
| Trust lifecycle (v0.4) | `SignupRequest`, `SignupAccepted`, `EmailVerify`, `VerificationResult`, `VerificationStatus`, `VerificationUpdate`, `SignupReview`, `SignupReviewDecision`, `TenantDeletionRequest`, `TenantDeletion`, `GdprExportRequest`, `GdprExport` (`mapi_spec.trust`) |
| About cards (v0.5) | `About`, `CatalogAbout`, `ChooserQuestionnaire`, `ChooserResult`, `DatasetAbout`, `DatasetAboutUpdate` (`mapi_spec.about`) |
| Workflows (v0.5) | `Workflow`, `WorkflowCreate`, `WorkflowUpdate`, `WorkflowRevision`, `WorkflowRevisionCreate`, `WorkflowValidateRequest`, `WorkflowValidation`, `WorkflowRun`, `WorkflowRunCreate`, `NodeRun`, `ScheduleCreate`, `ScheduleUpdate`, `WorkflowSchedule`, `TriggerCreate`, `WorkflowTrigger` (`mapi_spec.workflow`), `NodeImplementation` (`mapi_spec.workflow_nodes`), `WorkflowTemplate` (`mapi_spec.workflow_templates`) |
| Governance (v0.5) | `GovernanceCheckDef`, `GovernancePolicy`, `GovernancePolicyCreate`, `GovernancePolicyUpdate`, `ValidationRequest`, `ValidationNote`, `ModelValidation`, `CheckResult`, `ApprovalCreate`, `EvidencePackRequest`, `EvidencePack` (`mapi_spec.governance`) |
| Tree datasets (v0.8) | `TreeSchema`, `NodeSelect` (`mapi_spec.tree`), `IngestAssembly`, `AssemblySource`, `Hdf5Mapping`, `Hdf5Var`, `Hdf5Coord`, `UploadInspection`, `InspectedArray` (`mapi_spec.ingest`) |
| Image collections (v0.15) | `BlobQuery`, `BlobMissing`, `CollectionSource`, `CollectionOptions`, `CollectionInfo`, `PackInfo`, `ClassCount`, `CollectionRead` (`mapi_spec.collection`), `WeightsOptions` (`mapi_spec.ingest`) |
| Client dashboards (v0.16) | `DashboardSpec`, `DashboardSource`, `KpiDef`, `ChannelDef`, `WhatIfInputs`, `ActualsInputs`, `RefreshPolicy`, `DashboardLimits`, `DashboardCreate`, `DashboardDraftUpdate`, `DashboardValidation`, `Dashboard`, `DashboardSummary`, `DashboardRevision`, `ClientDashboard`, `EffectiveInputs`, `ReadoutHeader`, `Readout`, `ReadoutList`, `ReadoutSnapshot`, `KpiValue`, `ChannelReadout`, `Series`, `SeriesPoint`, `ActualsAccuracy`, `DashboardGrid`, `WhatIfRequest`, `WhatIfResult`, `ScenarioSave`, `ActualsTemplate`, `ActualsSubmit`, `DashboardGrant`, `DashboardShareCreate`, `DashboardShare`, `DashboardShareCreated`, `ShareSessionCreate`, `ShareSession`, `DashboardRefitRequest`, `RefitRequestDecision` (`mapi_spec.dashboards`), `ToolDecl` and the tool DTOs (`mapi_spec.dashboard_tools`) |
| Explorers and optimisation (v0.5) | `DataExploreRequest`, `ModelExploreRequest`, `ModelCompareRequest` (`mapi_spec.explore`), `Exploration`, `ExplorerIndex` (`mapi_spec.views`), `OptimizeRequest`, `OptimizeResult` (`mapi_spec.optimize`), `Optimization` |
| Report templates and report export (v0.23) | `ReportTemplateUploadRequest`, `ReportTemplateUploadTicket`, `ReportTemplateCreate`, `ReportTemplate`, `TemplateInspection`, `TemplateLayout`, `TemplateWarning`, `TemplateProblem`, `PdfOptions`, `PdfMargins`, `ReportExportRequest`, `ReportChartImage`, `ReportExport`, `ReportChartOutcome` (`mapi_spec.reports`) |
