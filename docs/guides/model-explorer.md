---
description: Explore a fitted model - parameters, diagnostics, model plots, fit against actuals, residual tests, decomposition, response curves, impulse responses, forecasts, backtests and side-by-side comparison.
---

# Explore a model <span class="mapi-badge">v0.5</span>

The **Model Explorer** shows what a fitted model learned and how well it works. It does this
for all model families:

- Bayesian: posterior means with highest-density intervals, and R-hat.
- Frequentist: estimates with confidence intervals and p-values, and information criteria.
- Machine learning: coefficients or importances.

From v0.22, the explorer also shows the plots that the fit made and the diagnostics that are
relevant to each model. See [Model plots](#model-plots) and
[Diagnostics for each kind of model](#diagnostics-for-each-kind-of-model).

The sandbox calculates the views from the bundle and the data that the fit used. The views
come with Vega-Lite plots. The [web app](#in-the-web-app) shows each section with governance
evidence and lineage. It also compares versions and optimises budgets. The rest of this guide
uses the HTTP API that the web app calls.

## In the web app

The page of a model version has **Explore** and **Compare**. For marketing-mix models, it also
has **Optimise budget**. The Model Explorer (`/models/<model>/versions/<n>/explore`) puts its
sections into groups by the question that they answer:

| Group | Sections |
|---|---|
| Overview | *At a glance*: the plain readings of the diagnostics and the fit, the holdout metrics and the [About card](../concepts/about-and-choosing.md) of the model. *Model plots* (v0.22): each plot of the Plots tab, and *Your charts* |
| What it learned | Parameters (a table that you can sort and filter, with intervals, p-values, R-hat and ESS, and a forest plot for each parameter), contributions, response curves, impulse responses, variance decomposition and fields (the outputs of the model on a 2-D grid) |
| Can you trust it? | Diagnostics (convergence, fit statistics for each series, the tests of the model and, from v0.22, the diagnostics table and the diagnostic plots of the version), fit vs actual (with the coverage of the band in plain words), residuals (over time, ACF, histogram, QQ plot, Ljung-Box, Jarque-Bera, Breusch-Pagan and ARCH-LM), backtest |
| Looking ahead | Forecast (a fan for each series) |
| Trust and origin | Governance (the status badge of the latest validation, each check with its evidence, the status history) and lineage (dataset, spec revision, fit run and workflow run, and also plugin, image, seed and libraries) |

The explorer lists the sections that do not apply to the model last, with the reason. For
example, an MMM has no impulse responses. From v0.22, a section applies when the version has
something for it: a computed view, or a stored plot that belongs to the section. The explorer
calculates forecasts and backtests only when you ask:

- Click **Compute forecast and backtest**.
- Or click **Explore with options**. Then set the horizon, the interval and the backtest plan.
  The plan has these items: expanding window or rolling origin, horizons, folds, minimum
  training periods and gap.

As in the Data Explorer, Guided mode shows the plain reading first. Expert mode shows all the
numbers.

### Saved results <span class="mapi-badge">v0.23</span> { #saved-results }

The explorer keeps the views that it calculates. When you open the explorer of a model
version, the page shows each view that an explore run calculated before. You do not click a
button, and the address does not need a run. Thus a forecast or a backtest from last week is
on the page immediately.

- **The newest good result shows.** If more than one explore run calculated a section, the
  page shows the newest result that is good. A newer result that failed, or that the run
  skipped, does not hide an older good result.
- **An explore run is newer than the fit.** If you calculated a section of the fit again (for
  example the parameters with 95% intervals), the page shows that result.
- **A run in the address comes first.** An address with `run=<run id>` shows the results of
  that run, as before. The other sections come from the saved results.
- **The page tells you.** A section from an explore run has the line "This is a saved result"
  and tells you when the sandbox calculated it.
- **The same request starts no new run.** If you ask for the same views with the same options,
  the answer comes from the earlier run. To calculate a view with other options, use
  **Explore with options** (Expert mode).

The saved results are those of your project. The page shows only the results that the current
version of the explorer views made. After an upgrade that changes the views, the page does
not show the older results. Calculate them again. The runs of **Compare** stay on the Compare
page.

The platform keeps the files of a run for a limited time. When the files of an explore run
are gone, its result does not show. The results of the other runs stay on the page. Calculate
the view again: the same request then starts a new run, and the page shows the new result.

If the page cannot load the saved results, it tells you: "The app could not load the saved
results". It then shows the views of the fit. It does not tell you that no view was
calculated. Click **Try again**, or load the page again.

![At a glance: the plain readings, the holdout metrics and the model's About card](../assets/screenshots/explorer-model-summary.png){ .mapi-shot }

![Parameters: estimates with their 90% intervals, R-hat and ESS](../assets/screenshots/explorer-model-params.png){ .mapi-shot }

![Residuals: over time, their ACF, histogram and QQ plot, and the tests per series](../assets/screenshots/explorer-model-residuals.png){ .mapi-shot }

![Impulse responses of a VECM: pick the shock and the response](../assets/screenshots/explorer-model-irf.png){ .mapi-shot }

![Governance evidence: each check's result, measured value, limit and evidence](../assets/screenshots/explorer-model-governance.png){ .mapi-shot }

### Model plots <span class="mapi-badge">v0.22</span> { #model-plots }

**Model plots** shows each plot that the Plots tab of the version lists. The same viewer draws
the plots, so you get the same export buttons and the same **Share** link. *Your charts* (the
chart templates of your team, drawn on this version) is under the list. As on the Plots tab,
*Your charts* shows only to signed-in users. Share links and client portals do not show it.

The list puts the plots into groups by the question that they answer:

| Group | Plots (recipe ids) | Also on the page of |
|---|---|---|
| Estimates | `core.posterior_forest`, `core.ridge`, `ml.feature_importance`, `causal.donor_weights`, `mmm.prior_beliefs`, `mmm.cross_effects`, `mmm.mediation` | Parameters |
| Contributions and effects | `core.decomposition`, `mmm.decomposition`, `mmm.waterfall`, `mmm.spend_effect`, `causal.impact`, `causal.event_study` | Contributions |
| Response curves | `mmm.response_curves`, `mmm.roi`, `mmm.marginal_cost`, `mmm.adstock`, `mmm.effectiveness` | Response curves |
| Fit and forecast | `core.fit_vs_actual`, `core.ppc_fan`, `causal.pre_fit` | Fit vs actual |
| Residuals | `core.residuals_over_time` | Residuals |
| Sampling | `core.convergence`, `core.energy`, `core.pair`, `core.rank_matrix` | Diagnostics |
| Fit and predictive checks | `core.ppc`, `core.loo_pit`, `core.prior_posterior`, `core.prior_predictive`, `core.calibration`, `mmm.lift_tests`, `sci.ppc_image_grid`, `sci.image_residuals` | Diagnostics |
| Classification | `core.confusion`, `core.roc_pr`, `ml.confusion_epochs`, `ml.misclassified` | Diagnostics |
| Training | `core.loss_curve`, `ml.training_curves` | Diagnostics |
| Hidden states | `core.state_sequence` | Diagnostics |
| Model plots | Each other plot: the maps and pictures of the science models, the plots of a plugin, the recipes of your team | (only *Model plots*) |

A plot that belongs to a section is also on the page of that section, under the computed
view. The explorer gets the group from the recipe id of the plot. For a recipe that it does
not know, it uses the tags of the recipe in the catalog: `classification`, `training` or
`diagnostic`. A plot with no group stays in the last group, *Model plots*. Thus no plot goes
out of the list.

The plots come from the stored plots of the version, not from a new artifact. Thus a version
that you fitted before v0.22 shows them, with no new fit. To get more plots for a new fit, add
their recipes to `outputs.plots` of the spec.

### Diagnostics for each kind of model <span class="mapi-badge">v0.22</span> { #diagnostics-for-each-kind-of-model }

The **Diagnostics** page shows what the model made. It does not show one fixed list:

- **The computed view**: the plain reading, the notes of the fit and the statistics. For new
  fits, the statistics include what the kind of fit recorded (see
  [What each kind of fit adds](#what-each-kind-of-fit-adds)).
- **What the fit reported**: the diagnostics table of the Diagnostics tab of the version (one
  row for each check of each variable, with its value and its limit). Expert mode shows the
  table. In Guided mode, click **Show the diagnostics table**.
- **Diagnostic plots**: the stored plots of the groups *Sampling*, *Fit and predictive checks*,
  *Classification*, *Training* and *Hidden states*. The page shows only the groups that the
  version has. For example, a Bayesian model shows its sampling checks, and a classifier
  shows its confusion matrix and its ROC curves.

If a version has no computed views (a fit from before v0.5, or a fit whose explorer step
failed), *At a glance* shows the model plots and the diagnostics table directly.

The header shows the validation status of the version. It has a link to the validations of the
version, where you can request a new validation. Under *Governance evidence*, these links
show:

- **Open this validation** goes to the latest validation: its status path, the decisions of the
  reviewers and the evidence pack.
- **Policies** goes to the governance policies. See [Validate models with governance
  policies](governance.md#in-the-web-app).

If a workflow fitted the version, *Lineage* has a link to the monitor of the workflow run.

**Compare** (`/models/compare`) shows two to eleven versions side by side. To use it:

1. Select each model and version. The tests use the first version as the reference.
2. Click **Compare**.

The page shows these items:

- The holdout metrics, with a mark on the best value of each metric.
- The Diebold-Mariano tests in plain words. For example, "about equally accurate", or an
  advantage that is more than chance.
- The ranking for each metric.
- The fit statistics of each version.
- **Which version predicts new data best?** (v0.10): the `core.model_comparison` plot. It shows
  the expected log predictive density (elpd) of each version and its difference to the best
  version. The card shows only when two or more versions have `elpd_loo` (or `elpd_waic`) on
  the same number of observations. The description of the card tells you which of the two
  estimates the plot shows.

Time-series forecasters (statsmodels and the other `ts` models) forecast the full held-out
period from one origin. Thus their errors make a single path, and no test of equal accuracy is
valid on it. For these models, the page shows the metrics and rankings. It tells you to
compare their backtests. You can also run a `compare.diebold_mariano` workflow node on
rolling-origin backtest errors.

![Three versions side by side with Diebold-Mariano tests](../assets/screenshots/explorer-model-compare.png){ .mapi-shot }

**Compare** compares model versions on held-out data. To compare the runs of a study (the
metrics, params, curves and images that each run logged), use the compare page of the runs
table. See [Compare runs and use experiments](run-comparison.md#compare-runs).

**Optimise budget** (`/models/<model>/versions/<n>/optimize`) is only for marketing-mix
models. It asks for these items:

- How much to spend: the current total, a new total, a change in percent, or the total that
  the model would select. The last option is only in Expert mode.
- How careful to be: the expected result, the 25th or 10th percentile, or the average of the
  worst 10%.
- Limits for each channel: multiples of the current spend, an amount of money, or no change.
- Portfolio groups and the frontier.

If the page cannot meet a bound, it tells you why before anything runs. The plan reads like
this: "Move money from tv (−7,491) to search (+7,491). That adds about +3,063 to revenue (90%
likely between +674 and +6,030)…". The plan also shows these items:

- The allocation for each channel (and market).
- The expected result now and with the plan.
- The probability that the plan is better than the current allocation.
- The return of the next unit for each channel.
- The efficient frontier.

The expected results show the number of digits that is necessary to make the two ends of each
range different. For example, "1.305M – 1.312M", not "1.3M – 1.3M". In Guided mode, the *What
if…* step goes to this page with **Optimise my budget**. The page gives the goal and the notes
of the optimiser in plain words, for example "Goal: the most likely revenue". The text of the
optimiser itself is under *For experts: how the plan was found*. The request and the result
are the request and result of
[`POST …:optimize`](../models/mmm-framework.md#budget-optimisation).

![A budget plan: the allocation, the expected result and the efficient frontier](../assets/screenshots/explorer-optimize.png){ .mapi-shot }

### Export a report <span class="mapi-badge">v0.23</span> { #export-a-report }

You can export the results of a model version as a report file: a PowerPoint file (`.pptx`)
or a PDF file. All members of the project can export, viewers too.

1. Open the page of the model version, or open its Model Explorer.
2. Click **Export report**.
3. Select the format: PowerPoint or PDF.
4. Select a template.
5. Start the export and wait until the file is ready.
6. Download the file.

The report holds these pages, in this sequence. The main part comes first. The appendix
is at the end, and it holds what tells you how far you can trust the results.

| Page | What it holds |
|---|---|
| Cover | The title, the model, the data and the date |
| Headline | The result of the scorecard as one plain sentence. One line below it tells how many checks passed, and that the details are in the appendix |
| Summary <span class="mapi-badge">v0.24</span> | What the report says, in a maximum of five points. Each point is a card |
| Key numbers | A maximum of six metrics. Each metric is a tile with its name, its value and, if the platform has one, a short text that tells what it means |
| Charts | One chart on each page. The title of the page is the finding of the chart. Below the chart are the text that tells what the finding means, and the name of the chart |
| What to do next <span class="mapi-badge">v0.24</span> | A maximum of five recommendations, each one a card. A report with no recommendation has no such page |
| Appendix | A page that starts the appendix |
| Can you trust this? | The checks of the scorecard, by category |
| Method notes | How the platform made the model |
| Caveats | The checks that need attention, each chart that is a note, and each chart that the narrative left out |
| Closing | A closing line |

A tile of the Key numbers page has a signal only if a check of the scorecard is about that
number. The signal is a shape and a word: "Passed", "Warning" or "Failed". A number with no
check has no signal, because the platform does not make its own limits.
[Tiles and cards](report-templates.md#tiles-and-cards) gives the rules.

#### The narrative of a report <span class="mapi-badge">v0.24</span> { #report-narrative }

Each report has a narrative. The narrative is the text that tells the story of the report
to a business reader: the summary, the finding of each chart, and the recommendations.

| Part | Where the template gets it |
|---|---|
| Summary | The name of the model and of the data. One plain message of a check. A sentence that tells how far you can trust the model, from the result of the scorecard. The message of the check that needs the most attention |
| Finding of a chart | The sentence of the chart's caption that gives a result with a number. If there is none, the title of the chart |
| Text below a chart | The other sentences of the caption |
| Recommendations | The suggested action of each check that did not pass, with its reason |

The template does not write a result that the platform did not store. Each number in its
text comes from the scorecard, the metrics or the caption of a chart. A stored percentage
error of 2.785 shows as 2.8%.

These rules apply to the narrative:

- **You can change it.** Before the export starts, you can read the narrative and change
  its text, the sequence of the charts, and the charts that the report leaves out.
- **A chart that you leave out.** The chart has no page. The Caveats page lists it below
  "Charts left out of this report by choice". The report never drops a chart silently.
- **A narrative from the assistant.** If the assistant wrote the narrative, the Summary
  page has this line: "Written with an AI model. Check the numbers against the pages that
  follow." A narrative from the template has no such line.
- **Numbers.** The platform accepts a narrative from the assistant only if each number in
  it is in the metrics or the scorecard of the model version. After you change the text,
  the platform does not make this check again. You are responsible for the numbers that
  you write.
- **Text.** The report shows the narrative as plain text. The platform removes links,
  markup and control characters.

These rules apply to the export:

- **Templates.** The built-in templates **Light** and **Midnight** make PowerPoint reports
  and PDF reports. A PowerPoint template that your team uploaded makes only PowerPoint
  reports. An uploaded PDF template makes only PDF reports.
  [Make a report template](report-templates.md) tells how to make and upload a template.
- **Interactive charts.** The platform draws the Vega-Lite charts itself. Your browser draws
  each interactive chart, and the web app puts it in the report as a picture.
- **A chart that cannot be drawn.** The chart becomes a note on its page. The note gives
  the title, the caption and the reason. The Caveats page lists each of these charts. The
  report never drops a chart silently.
- **More than 24 charts.** A report holds a maximum of 24 charts. The Caveats page lists
  the charts that are not in the report.
- **The limit for a day.** Each user can start 30 exports in 24 hours. If you export the
  same report again, you get the stored file, and this does not count.
- **How long the file stays.** The platform keeps an exported file for 30 days. After that
  time, export the report again.
- **Who sees it.** A share link or a client portal cannot export a report.

A program exports with `POST /v1/models/{model_id}/versions/{version}/reports` and then
downloads the file from `GET /v1/reports/{report_id}/download`. A program has no browser.
Thus each interactive chart becomes a note, unless the program sends a PNG picture of the
chart in `images`. In the Python client, `client.reports.export(...)` starts the export and
waits, and `client.reports.download(...)` gets the file. See the
[HTTP API reference](../reference/http-api.md#v023).

A program that sends no `narrative` gets the narrative of the template. To get a report
without the Summary page and the other narrative pages, send a narrative that has no
summary, no chart notes and no recommendations: `{"source": "template"}`. The
[HTTP API reference](../reference/http-api.md#v024-report-narrative) gives the rules.

## From Python and the command line

```python
--8<-- "client_v05_more.py:model-explorer"
```

```bash
mapi explore model model://growth/sales-arimax@v2 -s params -s residuals -s irf --horizon 12
mapi explore compare model://growth/sales-arimax@v2 model://growth/sales-ets@v1 --horizon 4
```

## Views written at fit

Each fit writes `params`, `diagnostics`, `fit`, `residuals`, `decomposition`,
`response_curves`, `irf`, `fevd` and `fields`. The fit lists the sections that do not apply to the model
as `skipped`, with the reason. The stored plots of the version are not part of these views.
List them with `GET /v1/models/{id}/versions/{n}/plots`. Read the index and the views through the UI route of the model
version:

```bash
api "$API/v1/models/$MODEL_ID/versions/3/artifacts/ui/explore/index.json"
api "$API/v1/models/$MODEL_ID/versions/3/artifacts/ui/explore/residuals.json"
```

## Forecasts, backtests and more, on demand

```bash
api -X POST "$API/v1/models/$MODEL_ID/versions/3/explore" -d '{
  "sections": ["forecast", "backtest"],
  "horizon": 12,
  "backtest": {"kind": "expanding_window", "horizons": [1, 4, 12], "n_folds": 5,
               "min_train": 104}
}'
```

The answer (`202`) is an `Exploration`. Poll `GET /v1/explorations/{run_id}` to get the index
and the signed view links. If you send the same request again, the answer is `200` from the
last run. This is also true for a dataset and for a comparison.

The last run answers only while its index file is there. The platform keeps the files of a
run for a limited time. If the index file is gone, the same request starts a new run (`202`).
`GET /v1/explorations/{run_id}` of the old run stays `404`. A run that is in progress answers
the request. A run that is being cancelled does not: the request starts a new run.

### List the saved results <span class="mapi-badge">v0.23</span> { #list-the-saved-results }

`GET /v1/models/{id}/versions/{n}/explorations` gives the finished explore runs of a model
version, newest first. This is the list that the web app reads when the explorer opens.

```bash
api "$API/v1/models/$MODEL_ID/versions/3/explorations"
```

In Python, `client.models.explorations(model_id, 3)` gives the same list.

- The answer is one page (`items`, and a `next_cursor` that is always `null`). Each item is an
  `Exploration` with its `index`. Its `views` list is empty. Get the signed view links of one
  run from `GET /v1/explorations/{run_id}`.
- The list has only the runs of your project, and a maximum of 24 runs. `?limit=` asks for
  fewer.
- The list does not have the runs of an earlier version of the explorer views, and it does not
  have comparison runs.
- The list has only the runs that can show. For each section, this is the run with the newest
  good result. If a section has no good result, it is the run with the newest result. The
  number of newer runs does not change this.
- The list does not have a run whose index file is gone. The other runs stay in the list.
- To get one state for each section, read the items in sequence. Use the first good result of
  each section. If a section has no good result, use its first result: it tells why.
- One request reads a maximum of 64 index files. The server reads an index only for a run that
  asked for a section with no good result in a newer run. Thus the limit applies only when
  64 newer runs gave such a section no good result. The list then has the results that the
  server found.

### Error by horizon <span class="mapi-badge">v0.11</span> { #error-by-horizon }

The backtest view has the error metrics for each horizon, pooled over all the folds
(`BacktestView.by_horizon`, for example `by_horizon["4"]["mae"]`). Each fold also keeps its
own `by_horizon`. If the plan has no `horizons`, the backtest uses the horizons 1 to the
length of the first test window (a maximum of 32).

The backtest section has a second chart, "Backtest error by horizon". It shows the pooled MAE
for each number of periods ahead, and a light line for each fold. The chart shows only when
two or more horizons have a pooled MAE. The error usually increases with the horizon. A fast
increase tells you that the model is good only for short forecasts.

## Compare model versions

```bash
api -X POST "$API/v1/models:compare" -d '{
  "models": ["model://growth/sales-arimax@v3", "model://growth/sales-ets@v1",
             "model://growth/sales-mmm@v2"]
}'
```

This call explores the first version with the other versions as `compare_with`. It writes the
`comparison` view, which has these items:

- The holdout metrics of each version, side by side.
- A ranking for each error metric. A lower value is better.
- Pairwise **Diebold-Mariano** tests on the held-out periods of the first version. The tests
  use the Harvey-Leybourne-Newbold small-sample correction and a Newey-West number of
  autocovariances. They answer the question "is the difference in accuracy more than chance?".
- The `core.model_comparison` plot (v0.10), in `ui/explore/plots/comparison.json` after the
  metric bars. The view adds it when two or more versions have `elpd_loo` estimates on the same
  number of observations (else `elpd_waic`). The difference to the best version has a standard
  error when the two versions keep their pointwise values. To get `elpd_loo`, fit each version
  with `keep: {log_likelihood: true}` and `evaluate.metrics: [elpd_loo]`.

If a version forecasts the held-out periods from one origin (time-series forecasters), the
view does not include the tests. It gives a warning. For more sections, add
`"sections": ["comparison", "params"]`.

## The sections

| Section | What you see | Families |
|---|---|---|
| `params` | One row for each parameter cell: mean, sd, interval (`hdi_90` for Bayesian, `ci_90` for other models), p-value, R-hat, bulk ESS. From v0.22: the importance of each feature for a tree model, and the effect of the intervention for a causal model | all with parameters, importances or an effect |
| `diagnostics` | R-hat max, ESS min, divergences, optimiser status, AIC/BIC, holdout metrics, the diagnostics of the plugin, warnings in plain words. From v0.22: the training history, the time in each hidden state and the number of classes, for the models that have them | all |
| `fit` | Actual against fitted with a 90% band, and the split line at the first held-out period | models over time. From v0.22, also models with one value for each row |
| `residuals` | Residuals over time, their ACF, Ljung-Box, Jarque-Bera, Breusch-Pagan and ARCH-LM tests, a histogram and a normal QQ plot | models over time. From v0.22, also models with one value for each row (without the ACF and the tests that need an order) |
| `decomposition` | The contributions of the model over time (added over markets) and the share of each part. From v0.22, for a causal model: the result without the intervention, and the effect of the intervention | models with a `component` output (MMMs, linear models), and causal models |
| `response_curves` | Mean contribution for each channel at each spend level, with a 90% band | MMMs with a response grid |
| `irf` | Impulse responses (response × shock × horizon) with bands | VAR, VARMAX, VECM |
| `fevd` | Forecast-error variance decomposition | VAR, VARMAX, VECM |
| `fields` | Each output on a 2-D grid as an image: the mean, the sd, the mean÷sd, the 5% and 95% quantiles and some posterior draws for each frame, with arrows for a vector field. Play the draws to see some possible fields that agree with the data. From v0.10, when the quantiles and draws go much wider than the posterior means, the colours cover the 1% to 99% range of the means. Thus a log-scale intensity does not look flat. **Colours for the full range** shows all of it. | models with an output that has a `grid` (maps, images, space-time fields) |
| `forecast` | A forecast fan over `horizon` periods after the history. The drivers stay at their last values | models that forecast |
| `backtest` | New fits on a rolling-origin or expanding-window plan: metrics for each fold and horizon, against "same as last period" and "same as last season" | models over time |
| `comparison` | More than one version side by side (above) | all |

### What each kind of fit adds <span class="mapi-badge">v0.22</span> { #what-each-kind-of-fit-adds }

The sections read a bundle by what it holds, not by the family of the model. A new fit gets
these additions when its bundle has the data. A bundle that has none of them (a marketing-mix
model, a statsmodels model, a regression) gets the same views as before.

| The bundle has | The explorer adds | Examples |
|---|---|---|
| A `feature_importance` group (`importance` along one dim) and no parameter estimates | `params`: one `importance` row for each feature, the largest first. No interval | `tabular.regressor` with gradient boosting |
| An `impact` group (`effect` and `counterfactual` draws, and the `post` mask, over `time`) | `params`: two `intervention effect` rows first, the average for each period and the total after the start of the intervention, with the range of the draws. `decomposition`: *without the intervention* and *effect of the intervention* (zero before the start), when the model has no `component` output | `causal.impact`, `causal.synthetic_control`, `causal.did` |
| Loss or accuracy curves in `metrics_history` or `fit_history` | `diagnostics`: the table *Training history* (steps, first, last and best value, and the best step of each curve). A warning when a validation loss increased again after its best step | models that train in steps (`mapi_jax`, ADVI fits) |
| A `hidden_states` group (`state_prob` with a `state` dim) | `diagnostics`: the table *Time in each hidden state* (the share of periods where each state is the most probable one, and its mean probability), the statistic `state_certainty_mean`, and a warning for a state that is never the most probable one | `ts.gaussian_hmm` |
| `learned["class_labels"]`, and the metrics `accuracy` and `accuracy_naive` | `diagnostics`: the statistic `n_classes`. A warning when the held-out accuracy is not above the accuracy of "always the most common class" | classifiers and choice models |
| No time dimension, and a numeric target with one value for each row (one dim) | `fit` and `residuals` along that dim: the actual value and the fit for each row, the residuals, their histogram and QQ plot, and the Jarque-Bera and Breusch-Pagan tests. The rows have no order. Thus the views have no split line, no ACF, and no Ljung-Box or ARCH-LM test | `sci.areal_bym2` (areas), `sci.phylo_regression` (species) |

The statistics of a sampler in `metrics_history` (`step_size`, `tree_depth`, `divergences`)
are not training curves. The explorer does not add them to the table.

The tables are `items` of the diagnostics view with `kind: "summary_row"`: a `table` id, a
`title_plain`, a `label` and `values`. A client that does not know this kind can ignore it.

The science models have many outputs on a grid. Some examples:

- `sci.heat_plate`: `field`, the temperature of each cell for each run.
- `sci.turing_pattern`: `pattern`, `settled` and `turing_space`.
- `sci.storm_localisation`: `render`, `patch_fit` and `frames_hat`.
- `sci.ibp_features`: `ink_hat` and `features`.
- `sci.graphical_model`: `pcor` and `edge_prob`.
- `sci.network_latent_space`: `tie_prob` and `tie`.
- `sci.circular_regression`: `density` and `overlap`.

The `fields` section calculates its statistics on a line. It does not use the circular rules
of an output that is an angle (`OutputDecl.circular`), as the score summaries do. At this
time, no circular output of a bundled model has a `grid`. The section does not show an output
that is not numeric, or an output that does not have the dims of its `grid`.

## For plugin authors: what the explorer reads

The explorer does not depend on the model. Plugins get these views if they follow some
conventions:

- **Predictions** come from the score path (`predict`, expected values). Thus each plugin gets
  `fit` and `residuals` automatically, over time or (v0.22) along the one dim of a target that
  has one numeric value for each row. A target over two or more dims without time (an image,
  a matrix of pairs) or a target of text labels has no such view, and the fit does not score
  for it. Give a grid output a `grid` to show it in `fields`.
- **Parameters**: The explorer reads them from these sources, in this sequence:
    1. The `posterior` group (chain, draw).
    2. A `params` or `coefficients` group. This group is a *table* (variables `estimate`, and
       optionally `std_err`, `p_value`, `ci_lower`, `ci_upper` along one parameter dim). Or it
       has one variable for each parameter.
    3. `learned["params"]` as `{name: number}` or `{name: {estimate, std_err, p_value,
       ci_lower, ci_upper}}`.

    Confidence intervals without explicit bounds are `estimate ± z · std_err`.

- **Convergence**: Diagnostics with the code `RHAT`/`ESS_BULK`, `sample_stats.diverging`,
  `learned["converged"]` (a bool) or a `NOT_CONVERGED` diagnostic, and
  `learned["aic"|"bic"|"llf"]`.
- **Decomposition**: An output with a `component` dim (contributions). Without one, an
  `impact` group gives the two parts of an intervention model (v0.22).
- **More for each kind of fit** (v0.22): the groups and `learned` keys of the table in
  [What each kind of fit adds](#what-each-kind-of-fit-adds). Write them with these names and
  the explorer shows them. A plugin that needs a different view can return its own from
  `explorer_views(fitted)` on the model class, as the statsmodels plugin does.
- **Plots**: The recipes in `plots` of the manifest and in `outputs.plots` of the spec. The
  explorer shows each stored plot in *Model plots*, and in the section that it belongs to.
- **Impulse responses**: A group or derived quantity `irf` with the variable `irf` over
  `(response, shock, horizon)` (optional `lower`/`upper`), and `fevd` over
  `(variable, horizon, shock)`.
- **Response curves**: The `response_curves` derived quantity that the what-if sliders use.

The governance checks use the same reads (see
[Validate models with governance policies](governance.md)).
