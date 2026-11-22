---
description: Every page of the Expert web app - datasets, the spec editor, runs, the model inspector, scoring, the catalog and settings - and what each control does.
---

# The Expert web app <span class="mapi-badge">v0.3</span>

The web app is the Expert-mode front end of the platform. In the app, data scientists upload
data, write and validate specs, fit them, inspect the fitted models and score them. The app
uses the same `/v1` [HTTP API](http-api.md) as the CLI and the Python client. The app has no
special permissions. Each button is one or two API calls.

This page shows each page in the sequence of the navigation. The screenshots come from the
[quickstart](../getting-started/quickstart.md) stack. `make dev` serves the app at
<http://127.0.0.1:5173>.

!!! note "Guided mode"
    The **Guided / Expert** switch in the header changes all of the app to the task flow for
    analysts. [Your first MMM in Guided mode](guided-tutorial.md) describes this flow.
    The two modes edit the same `ModelSpec`.

## The shell

| Element | What it does |
|---|---|
| Project switcher | Shows the tenant and the project for all the actions on the page, and your role there. You can switch to a different project, make a project (tenant admins) or open its members. See [Sign in](authentication.md#browser-sign-in). |
| Sidebar | Home, Guided, Datasets, Build, Runs, Experiments (v0.14), Models, Score, Workflows, Governance, Integrations, Dashboards (v0.16), Catalog and Help me choose. In Guided mode, Guided, **Help me choose** and **Workflows** (which opens on the gallery of ready-made recipes) come first, and Home does not show. A project that is locked to Guided mode shows those three items and Integrations. Under **Project**: Usage, Members and Tokens. Under **Platform**: Admin (operators only). Settings is at the bottom. **Collapse** (++cmd+b++) makes the sidebar narrow, with only icons. |
| **Search** (++cmd+k++, ++ctrl+k++ on Windows and Linux, or ++slash++) | The search of the app <span class="mapi-badge">v0.21</span>. Find a page, an action, one of your items by name or a page of the docs, or paste an id to open it. See [Search](#search). |
| List toolbar | On a list page, a search field and the filters of the page <span class="mapi-badge">v0.21</span>. The text of the search is in the address (`?q=`), so you can copy the address and the Back button keeps your search. A line counts the results while you search. **Clear the search** shows the full list again. The search looks in the items that the page loaded. The filters of Catalog (`?kind=`, `?difficulty=`) and **Show archived** on Make your own (`?archived=true`) are in the address too. |
| Breadcrumbs | On a detail page, the path above the title, for example Models, then the model, then the version <span class="mapi-badge">v0.21</span>. Select a part to go up. |
| **Assistant** | The button with the sparkle icon opens the assistant's panel beside the page <span class="mapi-badge">v0.24</span>. See [The assistant](#assistant). The client portal and the share page have no assistant. |
| Finish notice | When a fit or a different long run that you started in this browser ends, a notice shows at the top right of the page that you are on <span class="mapi-badge">v0.23</span>. It tells you if the run is finished, did not finish or was stopped, and it has a link to the result. See [Finish notices](#finish-notices). |
| **API connected** | Polls `GET /readyz`. It is green when PostgreSQL, the object store and the catalog are ready. Otherwise, it is amber (*API degraded*) or red (*API unreachable*). It links to **Settings**, which shows each check. |
| **Guided / Expert** | The persona switch. This browser remembers it for each user. Until you make a selection, a self-service (`public` tier) workspace starts in Guided mode. All other workspaces (and platform operators) start in Expert mode. In Guided mode, `/` opens the Guided start page. If a project is locked to Guided mode, members below admin do not see the switch. |
| **Theme** | The menu with the sun or moon icon: **System**, **Light** or **Dark**. From v0.21, the controls of the app are monochrome and colour is for data, in the two themes (see [Theme](../reference/web-app.md#theme)). |
| Account menu | The button with your initials. It shows your name and when your session ends. Below **Help** <span class="mapi-badge">v0.21</span> you find **Read the docs** (when your operator set `VITE_DOCS_URL`), **Keyboard shortcuts** and the tours. Below that: **API tokens**, **Admin console** (operators only), **Settings** and **Sign out**. |
| ++question++ | The keyboard shortcuts. Single keys work when no text field has focus: ++g++ then ++h++ Home, ++g++ Guided, ++d++ Datasets, ++b++ Build, ++r++ Runs, ++e++ Experiments, ++m++ Models, ++s++ Score, ++w++ Workflows, ++v++ Governance, ++i++ Integrations, ++c++ Catalog, ++o++ Help me choose, ++comma++ Settings. From v0.21, a shortcut goes only to a page that your sidebar shows, and the list shows only the shortcuts of your navigation mode. |

![The list toolbar on the Catalog page: the search field with the word forecast, the filters, and the line that counts 39 of 245 catalog items](../assets/screenshots/whats-new-021-list-toolbar.png){ .mapi-shot loading=lazy }

### Search <span class="mapi-badge">v0.21</span> { #search }

Select **Search** in the top bar, or press ++cmd+k++ (++ctrl+k++ on Windows and Linux) or
++slash++. The field says **Find a page, a name or an id**.

![The search with the word media: a dataset, a dashboard and catalog cards in their groups](../assets/screenshots/whats-new-021-search.png){ .mapi-shot loading=lazy }

| You do this | The search shows |
|---|---|
| Open it with an empty field | **Recent**: the last 8 items that you opened in this project, from the search or as a page. The list stays in your browser until you sign out. **Clear recent items** removes the items of the project. Then the pages of your sidebar and the actions |
| Type a word | The pages that match. Then your datasets, models, specs, runs, experiments, dashboards, workflows and endpoints by name, the About cards of the catalog and your Make your own items. An item shows only when its name has each word of your text. Then the actions that have your text at the start of a word or as a part of a word. Then the pages of the docs, and **Search the docs for** your text |
| Paste an id | The page of that item. The prefixes are `run_`, `ds_`, `spc_`, `mdl_`, `dsh_`, `exp_`, `wf_`, `val_`, `pol_`, `whk_`, `plg_` and `lib_` |

Each group shows at most 5 results. **See all in** opens the list page of the group with your
text. ++enter++ opens a result. ++cmd+enter++ or ++ctrl+enter++ opens it in a new tab. ++esc++
closes the search.

The search shows only the pages, groups and ids that your sidebar and your role permit. For
datasets, models, specs, dashboards, workflows and endpoints, it reads the first 200 items of
each kind in the project, and it does not find an item after these. The docs pages show only
when your operator set `VITE_DOCS_URL`. The client portal and the share page have no search.

The app always shows text from a run or a plugin as plain text. This text includes log lines,
tracebacks, warning messages and plot captions. The app removes ANSI escapes, control
characters and bidi characters from it. The label **untrusted output** shows next to this
text.

### Error messages <span class="mapi-badge">v0.23</span> { #error-messages }

An error message has three parts:

1. What happened, in plain words.
2. What to do next: try again, change a value, or ask an admin.
3. **Details**. This part is closed at first. It has the error code, the text that the server
   sent and, for a validation problem, the code and the JSON pointer of each item. Give these
   details to support, or use them to find the place in a spec.

A validation problem shows one sentence for each item. The sentence starts with the name of the
field, for example "Seasonal order, item 2" for `/model/settings/seasonal_order/1`. If the
server sent a suggestion, the suggestion shows below the sentence.

To open **Details** with the keyboard, press ++tab++ until it has focus. Then press ++enter++
or ++space++. Each error code of the API has its own message. See
[Error codes](../reference/generated/error-codes.md) for the list of codes.

Short messages at the bottom of the page (toasts) still show the text of the server.

### Finish notices <span class="mapi-badge">v0.23</span> { #finish-notices }

You can go to a different page while a run is active. When the run ends, a notice at the top
right of the page tells you the result:

- The notice gives the kind of work, its name if it has one, and how it ended: finished, did
  not finish, stopped, or stopped before the end.
- The link opens the result: the Guided analysis of a Guided fit, the run monitor of a
  workflow run, or the run page. The reason for a failure is on that page.
- The notice stays until you close it or open its link.

The app follows the runs that **you** started in **this browser**: a new run, a retry, a
resume, a workflow run and a score that continues in the background. It does not follow the
runs of other users or of other projects. The browser keeps the ids of these runs, so the
notice also shows after you load the page again. An exploration, a dry run and a dashboard
refresh have no notice, because their pages show the result.

**Browser notifications**. The first time that you start a run, the app asks one time if you
also want a browser notification for when the tab is in the background. Click **Turn on
browser notifications**. Then your browser asks for permission. The app never asks when a page
loads. If you click **No, thank you**, the notices in the app continue to work. A browser
notification has the same sentence as the notice. It has no data values. To change your
answer later, use the site settings of your browser.

### The assistant <span class="mapi-badge">v0.24</span> { #assistant }

Select **Assistant** in the top bar. A panel opens beside the page (on a phone, from the
bottom). You can continue to work on the page while the panel is open. ++esc++ closes the
panel. Each signed-in member of a project has the button, also in a project that is locked to
Guided mode.

What the assistant looks at: The line **About** at the top of the panel names the thing
on your page, for example *the model weekly-sales, version 3*. The app sends only the kind of
the thing, its id and its version. It sends no text of the page. The server then reads the
thing again with your own permissions. **Do not use this page** stops this for the page that
you are on. The pages of a model, a run, a dataset and a spec, the two Explorers and the
steps of a saved Guided analysis give the panel something to look at.

The panel has four tasks. Each task also works with no key: the panel then shows the app's
own way, in the same place.

| Task | With your key | With no key |
|---|---|---|
| **Explain** | An answer about a result, a number, a failed run or a problem on the page. Below the answer: the words of the answer that the app can define, and what you can do next, as links of the app. | The app's own explanation: the plain words for the problem of a run, the checks of a model that did not pass with what to do, or the definition of a name. |
| **Choose a model** | You say what you want to know. The assistant answers the questions of Help me choose for you. The app ranks the models, and the assistant's reason shows below each one. | A link to **Help me choose**. |
| **Set up an analysis** | The assistant looks at a dataset and proposes a type of analysis and its answers. **Open in Guided to check it** opens Guided with these answers. The app saves nothing until you continue there. | A link to **Guided**. |
| **Write a report** | **Write the words of the report** opens the [export of the report](#report-words) of the model version on your page, where you read and change the words. | The same dialog, with the words that the template writes. |

More ways into the panel: **Explain this** below the definition of a metric or a check,
**Set up an analysis** on the page of a dataset, **Say it in your own words** on Help me
choose, and **Ask the assistant** on a Guided step.

The assistant never starts work by itself. When an answer proposes an action (to save an
analysis, to fit a model, to compute Explorer sections, to export a report or to run a
workflow), the panel shows a card. The card names the action, its target and its settings as
the server checked them. **Start** does the action one time, with your own permissions, and
then shows a link to the run or to the saved item. **Not now** does nothing. A run that you
start from a card gets a [finish notice](#finish-notices) like every other run.

When the assistant cannot answer, the panel says why in one sentence:

| The panel says | What to do |
|---|---|
| You have not added a Gemini API key yet | Select **Add your key in Settings**, or use the app's own way below the sentence. |
| Your Gemini API key does not work any more | Enter a key in [Settings](#assistant-key). |
| This project sends nothing about its data to Google | The assistant can still help you choose a model. A project admin can change [the level](#assistant-data). |
| The assistant is turned off for this workspace | Use the app's own way. An operator controls this switch. |
| The assistant is not available in the region where this workspace keeps its data | Use the app's own way. |
| You used all of your assistant allowance for today | Try again tomorrow. |
| You asked many questions in a short time | Wait as long as the sentence says, then ask again. |
| The AI model did not answer in time, could not answer, or its answer did not pass the app's checks | Select **Ask again**, or use the app's own way. |
| You do not have access to the assistant in this project any more | Select a different project, or ask a project admin. |
| The app cannot continue this conversation | Select **New conversation**. |

The app does not store conversations. A conversation stays in the memory of the open page, and
each task has its own. When you load the page again, change the project or sign out, the
conversation is gone, and the panel starts closed. The browser remembers only the width of the panel.

## Home

![Home: no runs in progress, recently finished runs, models and shortcuts](../assets/screenshots/dashboard.png){ .mapi-shot }

The landing page tells you if work is in progress and if something needs your attention:

- **Running** (the heading shows *Nothing running* when no run is active): the active runs
  with their live progress bars.
- **Needs attention**: the failed, stalled or partial runs in the latest 50. Each one links
  to its run page.
- **Recently finished**: the latest runs of all types, with their state and input.
- **Models**: the registered models with their latest version.
- **Start something**: write a spec from the geo MMM template, upload a dataset or look at the
  catalog. **Upload data** and **New spec** in the header do the same.

## Datasets

![The datasets list](../assets/screenshots/datasets.png){ .mapi-shot }

A *dataset* is a named collection of immutable *versions*.

1. Click **New dataset**.
2. Type a name (lowercase letters, digits, `_` and `-`).
3. If necessary, type a description.

The app then opens the upload panel.

**Upload a file.** Select a file:

- A **zarr zip** (`.zarr.zip`) or **netCDF** (`.nc`) file describes itself. The app uses its
  dims and coordinates without changes. If the file has a `mapi_schema` attribute (roles,
  policies, units), the app also uses it without changes.
- Your browser shows a preview of a **CSV** file. The server never parses the file. Map each
  column:
    - A **dim**: give its kind (`time`, `categorical`, …), its **score-time policy**
      (`fixed`, `extend`, `new_levels`) and its frequency.
    - A **variable**: give its role (`target`, `spend`, `covariate`, …), its units and its
      missing-value rule.

    You map Parquet files in the same way, but without the local preview.

- A **zip of images** with a manifest table (`.zip`) <span class="mapi-badge">v0.14</span> is
  an *image folder*. The format select shows **image folder (zip)**. Type the name of the
  manifest and its columns. The ingest makes one array of 8-bit pixels. Refer to
  [Image data](image-data.md#upload-the-zip). A zip of images must be the only file of the
  version.
- A **NetCDF-4** or **HDF5** file with groups (`.nc`, `.h5`, `.hdf5`, `.he5`) becomes a
  [tree dataset](tree-data.md): one node for each group. A raw HDF5 file has no dim names.
  The app inspects the file first and shows its arrays (path, shape, dtype and dim hints).
  Then you map each array to a variable with its dims, role, units, missing-value rule and
  coords.

**Several files in one version** <span class="mapi-badge">v0.8</span>. You can select more
than one file. For each file, give the node of the tree where it goes and how it joins the
other files of that node: alone, stacked along a new dim (one label for each file), or merged
on shared coords. A label is a number (`2024`) or text (`NL`); a label with a leading zero
(`007`) stays text. The app checks the node paths, the combine rules and the HDF5 mapping
before it uploads, and shows every problem at once, next to the field it is about (a screen
reader announces it). The **Nodes** tree also works with the keyboard: the arrow keys, Home
and End. For NetCDF and Zarr files, **Preview
structure** inspects the file and shows its groups and arrays.

The version page of a tree dataset has a **Nodes** tab: the tree of nodes, with the schema and
the coords of each node, and the preview of the default node. **Explore this node** opens the
Data Explorer, which has a node picker. In the spec editor, the completions and the **Insert**
panel offer the nodes of the dataset for `data.nodes` and their variables for `vars`. Refer to
[Tree datasets, HDF5 and multi-file versions](tree-data.md).

**Upload and ingest** sends the file directly to object storage through a signed PUT URL. The
API never sees the bytes. Then the app starts an *ingest* run in the sandbox. The page
refreshes until the version is `ready`. If the ingest finds issues, the page shows them in
plain language ("3 markets are missing 2 weeks in March").

![A dataset version with its schema](../assets/screenshots/dataset-detail.png){ .mapi-shot }

A version page has five tabs:

| Tab | Shows |
|---|---|
| **Schema** | Dims with kind, score-time policy, frequency and new-level strategy. Variables with dims, dtype, role, units and missing-value rule. |
| **Coordinates** | The coordinate range and values of each dim. You can search them when there are many. |
| **Missingness** | A heatmap of missing values for each variable along the time dim. The plot sandbox renders it. |
| **Preview** | The first rows, as the ingest run wrote them (`preview.json`) |
| **About** | The content hash, the size, the ingest run, the date of creation and the version message |

**Folder of images** <span class="mapi-badge">v0.15</span>. Upload a folder of images as an
[image collection](image-data.md#large-image-sets-collections):

1. Select **Folder of images**, then select the folder.
2. If you have a manifest table, select it too.
3. Select how to get the labels: **Label from folder** or a label column. If necessary,
   select the split column and the id column.
4. If necessary, set the size (height × width), the resize, the mode and the base version
   (**latest** or **none**).
5. Click **Upload**.

The app shows the progress: the images that it hashed, the check for missing images, each
part with its bytes, and the version. A part that fails is sent again up to three times. If
you reload the page, select the same folder again. The app skips the parts that the server
has.

The version page of a collection shows the badge **Image collection** and the counts: the
images (new and reused), the first 10 classes, the splits, the packs, the total size, the
range of image sizes and the base version.

`dataset://default/eu_media_daily@v1` (the copy button next to the title) is the reference
that specs and score requests use. When you submit a run, `@latest` resolves to the newest
ready version. The run records the version that it got.

## Build

**Build** shows a list of the specs with their latest revision. It also shows if each
revision is valid. **New spec** opens the editor on the geo MMM template.

![The spec editor with the seeded spec and its pipeline](../assets/screenshots/editor.png){ .mapi-shot }

**The editor** is Monaco with YAML support. It uses the `modelspec.json` schema of the server.
Thus, it completes keys and shows the documentation of a field when you hover over it. When
you type (and when you push ++cmd+enter++), the app sends the spec to
`POST /v1/specs:validate`. The server then does these steps:

1. It resolves each `dataset://` reference, step and model plugin.
2. It checks the settings against the sanitized JSON Schema of the plugin.
3. It propagates the data schema through the pipeline. For this, it uses the exported schema
   effect of each step.

Problems show as squiggles at the exact YAML path and in the **Issues** tab. From v0.23, each
problem in the tab is a plain sentence with the name of its field. Click a problem to go to its
place in the YAML. **Details** below the list shows the error code (`LEAKAGE_RISK`,
`SCHEMA_INVALID`, …) and the JSON pointer of each problem. The badge below the title shows
`valid` or the number of errors.

**The right-hand panel:**

| Tab | Shows |
|---|---|
| **Pipeline** | The raw data after binding, then one card for each step. Each card shows the plugin and version, and the kind of step (`reshape`, `value`, `feature`). It also shows if the step learns state and is invertible, and the dims that it adds or changes. It also shows the context tail that it keeps for scoring, and **Schema after this step**. The **Train / holdout split** marker is at the position that `data.split.after_step` sets. |
| **Issues** | Each validation issue with its code, JSON pointer and message |
| **Revisions** | Each saved revision, with its message. Select two revisions to see a diff. |

**The buttons:**

- **Save revision** (++cmd+s++) stores the text as a new immutable revision (`r1`, `r2`, …)
  with the optional message. You can also save revisions that are not valid. Thus, you never
  lose work in progress. You cannot fit a revision that is not valid.
- **Dry-run** starts a `validate` run of the saved revision in the sandbox. It checks the real
  data against the spec, one array at a time. It fits the *pipeline* on the data (not the
  model). It records the schema at each stage. Use it when the effect of a step is dynamic.
  Also use it when the static check passes and you want to know if the data really fits.
- **Fit** submits a fit run of the saved revision and opens its run page.

## Runs

![The runs list](../assets/screenshots/runs.png){ .mapi-shot }

Each ingest, describe, dry-run, fit and score is a run. You can filter the list by state and
by type. The list updates live. From v0.11, the **Name** column shows the name of the run (or
its short id) and a maximum of three of its tags.

From v0.14, the runs table has these controls:

- An **Experiment** select, a name search, and a **filter bar** for filters such as
  `metric.rmse < 3`.
- **Columns**: add metrics, params and tags as columns. Click the header of a column to sort
  by it.
- **Views**: save the search as a view, and apply, rename or delete views.
- Check boxes: select 2 to 10 runs and click **Compare**, or click **Add to experiment**.

The page **Experiments** (after **Runs** in the menu) lists the experiments. The page of an
experiment has its description, its runs and its saved views. See
[Compare runs and use experiments](run-comparison.md).

### Run detail

![A fit run while the sampler makes draws](../assets/screenshots/run-progress.png){ .mapi-shot }

The run page subscribes to the server-sent event stream of the run (`Live` next to the state).
After a disconnect, it continues from the point where it stopped.

From v0.11, the run page has tabs. The URL keeps the tab (`?tab=metrics`).

| Tab | What it shows |
|---|---|
| **Overview** | Progress, details, events and plots (the items below) |
| **Metrics** | A chart for each metric key. See [Metrics tab](#metrics-tab). |
| **Params** | The tags and the params of the run. Type in the filter to find a param. |
| **Media** | v0.14. The images and tables that the run logged. See [Media tab](#media-tab). |
| **Logs** | All the log lines, with a level filter |
| **Notes** | The name, the tags and the note. You can change them. |

The **Overview** tab has these cards:

- **Progress**: the current phase (*Starting the sandbox*, *Loading inputs*, *Fitting*,
  *Rendering plots*, *Uploading outputs*, …), the latest message from the runner and a
  progress bar. For a PyMC fit, the message shows the chain, draw and divergence counts.
  From v0.11, a PyMC or `mmm.bayesian` fit also shows one lane for each chain, with its
  draws, divergences and step size.
  *No progress reported recently* shows when a run is quiet for longer than expected. The
  app then marks the run as `stalled`. This is a warning, not a failure. The status from the
  executor tells if the run is alive.
- **Logs** (the **Logs** tab from v0.11): the stdout and stderr that the supervisor captured
  from the worker, and the structured lines that the model wrote (stream **user**). The logs
  have a size limit, and the app removes unsafe characters. Use the **All / stdout / stderr /
  system / user** filters, a text filter and **Follow**. The level filter (**All**, **Info and
  above**, **Warnings**, **Errors**) hides the lines with a lower level. A user line shows its
  level and its fields as `key=value` chips.
- **Details**: the timestamps, and the spec revision, model version or dataset of the run. It
  also shows the spec hash, the run that it retried and its cost (`Not metered locally`).
- **Events**: each persisted event, with diagnostics and metrics. On a laptop, this includes
  the `DEV_MODE_ISOLATION` warning.
- **Plots** (v0.10): the plots of a finished run, under **Progress**. A fit shows the plots of
  its model version. A score, evaluate or other run shows the plots that it rendered. A
  partial run, and a failed or cancelled run with an earlier partial attempt, also show their
  plots. Some plots of a run keep their data in a file of the run. The page cannot open this
  file, so the plot shows the note "The data of this plot is in a file of the run. Open the
  model version to see the plot." The card does not show when the run has no plots.

#### Metrics tab { #metrics-tab }

The **Metrics** tab shows the metrics that the run logged (see
[Track metrics, params and tags](tracking.md)). The charts update while the run is active.

- The **Values** table shows the metrics that have no steps, for example `rmse`.
- A metric name that the app knows (for example `rmse`, `loss` or `divergences`) has a help
  button <span class="mapi-badge">v0.23</span>. Click it to read what the metric means. A name
  that you made up shows as before.
- Each key with steps has a card with a chart, the latest value, the minimum and the maximum.
- **Colour by** gives each value of a label its own colour. The default is `chain` when the
  series have that label.
- **Show** filters the values of each other label.
- The log-scale switch changes the y axis.

If the run did not log metrics, the tab tells you so.

A network of `mapi-jax` (v0.15) logs `loss` and `accuracy` with the label `split`. Select
**Colour by: split** to compare the training and the validation curves. The **Media** tab
shows `val_predictions` and `confusion` at each evaluation. See
[Deep learning](deep-learning.md#read-the-training).

#### Media tab <span class="mapi-badge">v0.14</span> { #media-tab }

The **Media** tab shows the images and the tables that the run logged (see
[Log images, figures and tables](tracking.md#log-images-figures-and-tables)).

- Each media key has a card. A slider selects the step. The default is the last step.
- When the key has labels, a select shows one value of a label.
- The card shows the caption as text, the size and the start of the SHA-256.
- A table shows its first 200 rows. A note gives the number of the other rows.
- The tab updates while the run is active.

If the run did not log media, the tab shows "The run did not log images or tables."

#### Notes tab

Type a name, add or remove tags and type a note. Then click **Save**. The app sends only the
fields that you changed. You need the runner role. Without it, the tab is read-only. Tag keys
that start with `mapi.` are for the platform only. From v0.14, the **Experiment** select moves
the run to an experiment.

**Actions:**

- **Cancel**: stops an active run. Fits with checkpoints stop as `partial`.
- **Resume**: a `partial` run continues from its checkpoints as a new attempt.
- **Retry**: makes a new run from a failed run. After `RESOURCE_EXHAUSTED`, the dialog
  recommends the next resource class. From v0.15 the class select also has **GPU** ("One
  NVIDIA L4 GPU. Only for models that use a GPU."). The dialog never recommends it.

A fit that succeeded links to its model version: **Inspect model://default/eu-geo-mmm@v1**.

## Models

**Models** shows a list of all the models (one for each spec name). The model page shows a
list of its versions. After each fit that succeeds, the platform verifies the outputs of the
run and signs the bundle manifest. Then it registers a new version. The version page has six
tabs and a **Score** button.

### Overview

![The scorecard and metrics of a model version](../assets/screenshots/scorecard.png){ .mapi-shot }

The **Scorecard** collects the diagnostics into pass, warn and fail items. Each item has a
plain-language message, the metric and its threshold, and a suggested action. **Metrics**
are the holdout metrics that the spec asked for (`evaluate.metrics`). The platform calculates
them before the refit. It scores the holdout through the normal score path. **Capabilities**
come from the plugin. They are the score modes, the representation (`draws`, `quantiles`,
`interval`, `point`, `moments`) and how contributions combine. They also tell which
preprocessing the model owns, and if results are deterministic for a seed.

From v0.23, a help button (a question mark) is next to each metric name that the app knows and
next to each row of **Capabilities**. Click it, or move to it with ++tab++ and press
++enter++, to read a definition in plain words. The definition tells you if a higher or a lower
value is better, when that is true. It does not give a pass or fail limit: the scorecard shows
the limits. The same button is in the scorecard and in the **Metric** column of
**Diagnostics**. The definitions cover the forecast errors (MAPE, sMAPE, WAPE, MASE, RMSE,
MAE, CRPS, R squared, bias), the coverage of the ranges, the scores for classes (accuracy, AUC,
Brier score, log loss, precision, recall, F1), the loss of a training run, and the checks of a
Bayesian fit (R-hat, effective sample size, divergences, tree depth, BFMI, ELPD, WAIC,
Pareto k).

### Diagnostics

![The diagnostics for each variable](../assets/screenshots/diagnostics.png){ .mapi-shot }

The table has one row for each check and variable. You can sort and filter the rows. The
checks are R-hat, bulk and tail ESS, divergences and Pareto k. A row can also show "LOO
invalid" with the reason from the plugin.

### Plots

![The posterior predictive check of the holdout weeks](../assets/screenshots/ppc.png){ .mapi-shot }

This tab shows the plot recipes that the spec lists in `outputs.plots`. The app renders them
from the precomputed plot data in the bundle. Each card tells the recipe that made it
(`core.ppc_fan@1.0.0`) and the library (`vega-lite` or `plotly`). Each card also has a
plain-language caption.

All plots, also the first-party plots, render in an `<iframe sandbox="allow-scripts">`. This
iframe comes from the own origin of the plot sandbox (port 5174 locally). The sanitizer of
the server checked the specs when the run finished. It checks them again on each read. Before
a chart library runs, the sandbox refuses URL data, links, external images and tile maps. The
two windows communicate only through a small, validated `postMessage` protocol. See
[Web app and plot sandbox](../reference/web-app.md#security).

### Data tree

![The DataTree browser of the bundle](../assets/screenshots/data-tree.png){ .mapi-shot }

This tab is a browser for the `ui/tree_index.json` file of the bundle. It shows each group of
the fitted bundle with its variables, dims, shapes, units and attributes. The groups are
`binding`, `fit_coords` for each stage, `model/posterior`, `sample_stats`, `log_likelihood`,
`preprocess/<step>/{arrays,context}` and `derived/…`. The tab reads only the index. The
arrays stay in the bundle. You can download the bundle from **Provenance** or with the
client.

### Preprocessing

This tab shows a heatmap of the learned state of each step (for example
`scale(geo, channel)`). The data comes from the `ui/preprocess.json` view of the bundle. The
tab shows each step in sequence with its resolved plugin, and if it is stateful. It also
shows its learned JSON and its numeric state arrays. For larger arrays, the list tells that
they are omitted. You can also see the full state under `preprocess/` in **Data tree**.

### Provenance

![Signature, lineage and bundle objects](../assets/screenshots/provenance.png){ .mapi-shot }

- **Signature**: the signature of the bundle manifest (EC P-256 locally, in place of Cloud
  KMS), its status, and the spec, data and catalog hashes that it binds. Before the server
  gives a download link, it checks the signature, the tenant and each object generation.
- **Lineage**: the fit run and attempt, the plugin and version, and the engine and seed. It
  also shows the executor and resource class, and the dataset and side-table versions. It
  also shows the evaluation bundle that the model was fitted again from, and the library
  versions in the runner.
- **Bundle objects**: each stored object with its size, CRC32C and generation. You can open
  or download each object through a short-lived signed URL. The app compares the download
  with that CRC32C.

## Score

![The score form](../assets/screenshots/score-form.png){ .mapi-shot }

Select a model and a version, or come to this page from a model page. The app makes the page
from the inputs of the version (`GET /v1/models/{id}/versions/{v}/inputs`). Thus, the page shows
only the options that the model can do. The server checks the request statically before a run
starts.

**What this model needs** shows these items:

- The variable that the model predicts.
- The inputs that the model reads. A label shows the inputs that the model needs on future
  periods, for example planned spend.
- The data that the model was fitted on: the fitted date range and each level of the other
  dims.

The names are the canonical names of the spec (its `data.bind`).

Then do the steps of the form:

| Step | Meaning |
|---|---|
| **What do you want to do?** | Select a mode. The page shows only the modes that the plugin declares: **Forecast**, **Predict**, **What if** (counterfactual), **Simulate**, **Evaluate** and, for state-space models, **Update with new data** (filter). |
| **How far ahead?** | For a forecast: type the number of periods after the fitted end. The model uses its own time dim. |
| **Values to score** | Select one: **Type values**, **Use a dataset** or **No new data**. The grid of **Type values** starts with the periods to score and each fitted level. You can paste rows from a spreadsheet. You can also use **Fill blanks** to put one value in all the empty cells of a column. The app sends typed values inline (`ScoreCall.inline`, a maximum of 5 MB). The server checks them against the inputs of the model. You do not upload a file. For **Use a dataset**, **Upload** makes a dataset. Evaluate and filter need a dataset. **No new data** shows only for a forecast, which continues from the end of the fit, or when you give a **Scenario dataset** under **Advanced**. For predict, simulate and what if without a scenario dataset, the server refuses a request without data. The page then does not show the option, and a note tells you why. If the model cannot forecast, the note tells you that the model always needs values to score. |
| **Future values … not given** | For a forecast: select the value that empty future inputs get. The options are the last value, the value of the same period one year before, zero, or none. If you select none, you must give each value. |
| **Changes** | Change a variable on some levels before the model scores, for example multiply `spend` by `1.2` where `channel=tv`. **What if** compares the result with the changes and without them. |

**Advanced** contains the other fields:

| Field | Meaning |
|---|---|
| **Inputs enter at stage** | The position where the data of a dataset goes into the pipeline. This can be `raw` (the units of the dataset), or a later stage, for example `weekly`, to send weekly EUR spend directly. The pipeline skips the steps before the stage and their side tables. Typed values go into the pipeline at `raw`. |
| **Scenario dataset** | A changed copy of the input data. **What if** compares it with the input. |
| **Side tables** | Tables with `score_policy: supplied` (here `fx`) use the version from the fit by default. They must cover the scored dates. The platform uses `pinned` tables again from the fit. |
| **Quantity** | **Expected** (the mean response) or **Predictive** (with observation noise) |
| **Units**, **Names** | Original units (inverted back through the pipeline) or model space. The names of your dataset or the canonical names of the plugin. |
| **Summaries**, **Draws** | The summaries to return (`mean`, `median`, `sd`, `hdi_50`, `hdi_90`, quantiles), and the number of joint draws. 0 returns only summaries. Counterfactual deltas need draws to show their uncertainty. |
| **Variables**, **Seed** | Limit the outputs. Set the seed to get draws that you can reproduce. |

A checklist above the button shows the data that the app will send. It also shows the data
that is missing. The button shows the name of the mode, for example **Forecast** or **Predict**.

The button sends `POST /v1/models/{id}/versions/{v}:score` with `Prefer: wait=30` and an
idempotency key. Then the page follows the run.

You can send actuals with a forecast if the model can use them. The grid then has a column for
the target. The run also returns predictions on the periods of the actuals. These predictions
are one-step-ahead: each one is the value that the model expected before it saw the actual.
**Predictions against your actuals** shows these items:

- The number of actuals that the app compared.
- The typical error and the percentage error.
- The percentage of actuals that are in the band.
- A chart for each series. The actuals show as diamonds. After the last actual, the forecast
  shows as a dashed line.
- A table with the error for each period.

The run returns the actuals that it used in `ScoreSummary.actuals`.

![A forecast for the fitted markets and FR, a market that the model did not see before](../assets/screenshots/score-new-market.png){ .mapi-shot }

**Results** shows these items:

- The plots of the run: a forecast fan for each market, or the scenario against the baseline
  for a counterfactual. The runner picks the plots from the shape of the outputs. A grid
  output, for example the intensity of `sci.lgcp_grid`, gets a map, and not a fan of the sum
  over the grid.
- A view of one output at a time. Select the output. The view follows its shape:
    - a grid: a map with a slider over the frame dim (for example `quarter`), the mean, the
      bands and the draws. This map comes from `ui/fields.json`, and replaces the
      `sci.field_map` and `sci.vector_field` plots in the list above;
    - a map of areas (v0.10): the `sci.area_map` plot of an areal output, for example the
      cases of `sci.areal_bym2`;
    - a classification (v0.10): the `core.roc_pr`, `core.confusion` and `core.calibration`
      plots of an evaluate run with a 0/1 target. If the run did not make a plot, the view
      shows "The run did not make this plot.";
    - a time series: a line with the band;
    - an output with categorical dims: the mean and the band for each level;
    - a scalar: tiles with the mean and the band.
- The outputs with their sizes and signed links. `score.zarr.zip` is the full `xr.DataTree`.
  `ui/summary.arrow` is the summary table.
- The summary as a table, with one row for each coordinate and one column for each statistic.
  A dim with numeric labels stays a key column, for example the grid positions `y_cm` and
  `x_cm` of `sci.heat_plate`. Thus a grid output keeps one row for each cell. The summary
  table names its dims in the schema metadata `mapi.dims`.
- A quick chart. You can plot it again by a different column. If the table has more dims
  than the x axis and the colour, for example a grid with `row` and `col`, select one cell in
  **Cell** (v0.10). The chart then shows one line for that cell, not one line through all the
  cells.

The view of one output starts with a grid, then a map of areas, then a classification, then a
time series. The summary table of an output names the plots that draw it (`plots`). The page
does not show these plots two times: they are only in the view of the output.

If the model did not see a market before (for example FR above), the platform draws it from
the fitted hierarchy. Thus, its band is wider. The `issues` of the result tell this.

## Workflows and governance <span class="mapi-badge">v0.5</span>

**Workflows** builds, runs, schedules and monitors workflows. It has a template gallery, a
visual editor and a live run monitor. The editor has a node palette, typed ports and a YAML
view. See [In the web app](workflows.md#in-the-web-app). **Governance** edits policies,
follows validations and holds the queue of the reviewers. See
[In the web app](governance.md#in-the-web-app).

Since v0.9, the run monitor draws the plots of a workflow run. These are the `plot` outputs of
nodes (`plot.render`, `model.forecast` and `evaluate.residuals`) and the `plot` sections of a
`report.summary`. Each plot of a node shows with its caption. If the data of a plot is in a
file, the app tells you to click **Download**. The HTML report does not show plot sections.

<div class="grid" markdown>

![The workflow editor: palette, canvas with typed ports, node editor](../assets/screenshots/workflows-editor.png){ .mapi-shot }

![A validation that waits for a reviewer, with its checks and evidence](../assets/screenshots/governance-validation.png){ .mapi-shot }

</div>

The screens link to each other:

- A finished workflow run links each model that it fitted to the **Model Explorer**. It also
  links each model to the validations of the version. These links are in the run summary, in
  the runs of the fit step and in its outputs. The run page of a workflow run opens its
  monitor. The lineage of a model links back to the workflow run that fitted it.
- The header of the **Model Explorer** shows the validation status of the version. This is a
  link to the validations of the version. Under *Governance evidence*, the Model Explorer
  links to the latest validation and the policies. A validation links back to the Model
  Explorer and to the run that calculated its checks.
- The **Data Explorer** for data over time offers the readiness workflow, with that data
  already bound. In Guided mode, this is the *Run this recipe* page. In Expert mode, this is
  the template wizard.
- **Start with this** on an About card or on a Help me choose result opens a workflow
  template. In Guided mode, it opens as a recipe. In Expert mode, it opens in the template
  wizard. For a governance check, it opens the check in the check catalog. In Guided mode, a
  model opens the guided template that uses it. If a model has no guided template, the app
  shows **Set up in Expert mode** (a deliberate switch). The app does not open the spec
  editor.

## Catalog

![The catalog: models, steps and plot recipes](../assets/screenshots/catalog.png){ .mapi-shot }

The catalog shows the contents of the runner image. Its sandboxed *describe* run exports
these contents, and its digest identifies them:

- **Models**: inference, representation, score modes and base image. From v0.15, a model
  that can use a GPU (`resources.gpu`) has the badge **GPU**.
- **Steps**: kind, if it learns state, invertibility and summary.
- **Plots**: a card for each plot recipe, with an example plot made from synthetic data, its
  pack, its title, a summary and the bundle groups that it needs. The buttons above the cards
  filter the recipes by pack: **All plots**, **All models** (`core`), **Marketing mix**
  (`mmm`), **Machine learning** (`ml`), **Science** (`sci`) and **Networks** (`net`). A pack
  shows only when the catalog has a recipe of that pack. A pack without a name in this list,
  for example the causal pack (`causal`, v0.13), shows its prefix as the label. You can also
  type words in the search field.

Click a row of **Models** or **Steps** to see its full entry. Click a plot card to see its
About card, a larger interactive example and its technical details. Specs can use only the
items in this list. The [generated catalogs](../reference/generated/models-catalog.md) have
the same data.

Since v0.5, the catalog opens on **Browse**. It shows each item that a user can select, with
its plain-language About card. **Help me choose** is one click away (see [About cards and
choosing](../concepts/about-and-choosing.md#in-the-web-app)).

## Explorers and budget plans <span class="mapi-badge">v0.5</span>

- **Explore this version** on a dataset version opens the
  [Data Explorer](data-explorer.md#in-the-web-app). The sections that the explorer shows
  first agree with the structure of the data. For time series, it shows the time plots and
  the time patterns. For [scientific data](data-explorer.md#scientific-data), it shows
  images and fields, profiles and spectra, maps, networks, trees, roses of directions and
  times of day, and points. For a dataset of images, it also shows the **Image gallery** (v0.14).
  The sections that do not apply to the data go in the closed list **Not for this data**.
- **Explore** on a model version opens the [Model Explorer](model-explorer.md#in-the-web-app).
  It shows parameters, diagnostics, fit, residuals, contributions, response curves,
  IRF/FEVD, forecasts, backtests, governance evidence and lineage.
- **Compare** shows some versions side by side with Diebold-Mariano tests.
- **Optimise budget** makes a plan for a marketing budget.

## Settings

![Settings: appearance, mode and connection](../assets/screenshots/settings.png){ .mapi-shot }

This browser stores **Appearance** and **Mode**. Project admins also see **Lock … to Guided
mode** under Mode <span class="mapi-badge">v0.4</span>. This is the persona lock of the
project. The server stores and audits it (see
[Guided mode](../concepts/guided-mode.md#the-persona-lock)). **Connection** shows the API and
the plot sandbox that the app was built for (`VITE_API_BASE`, `VITE_PLOTS_ORIGIN`). It also
shows the server and contract versions, and the latency of each readiness check.

Organisation admins also see **Data** <span class="mapi-badge">v0.4</span>. Here, they can do
a GDPR export of all the data that the organisation stored. They can also delete the
organisation. The deletion has a 7-day grace period, and they can cancel it in that period.
See [Settings > Data](integrations-hub.md#settings-data).

### Your assistant key <span class="mapi-badge">v0.24</span> { #assistant-key }

Every member of a workspace, from viewer up, has the card **Your assistant key**. The
assistant uses your own Gemini API key. Without a key, the app works the same: each task of
the assistant uses its template.

- Requests go to Google under your own account, and Google bills you for them.
- The assistant's model works only with a paid-tier Gemini API key. The card names the model.
- Paste the key and select **Save key**. The app sends the key one time, stores it sealed and
  clears the field. After that you see only its last four characters, its status and the time
  of the check. The app cannot show a stored key again.
- **Replace key** stores a new key in place of the old one. **Remove key** deletes the stored
  key after a confirmation.

The card shows one of these states:

| State | Meaning |
|---|---|
| **No key** | You have not added a key. |
| **Accepted** | Google accepted the key at the last check. |
| **Not checked yet** | The key is stored, but the model provider could not check it now. The assistant will try it when you next use it. |
| **Does not work** | Google refused the key, or the app can no longer open it. Enter a key again. |

When the assistant is turned off for the workspace, the card says so and takes no key. You can
still remove a stored key.

### What the assistant can send about a project <span class="mapi-badge">v0.24</span> { #assistant-data }

A project admin chooses how much about the project goes to Google when a member uses the
assistant. Other members see the level, and cannot change it. The app never sends rows of
data, at any level.

| Level | What goes to Google |
|---|---|
| **Nothing about the data** | Only catalog text and the person's own words. |
| **Summaries** | Also names, the data's schema, metrics, the scorecard, problems and chart captions. |
| **Details** | Also column profiles, the end of a run log and spec text. |

While no admin has chosen a level, the default of the server applies, and the card names it.

### The words of a report <span class="mapi-badge">v0.24</span> { #report-words }

The **Export report** dialog of a model version shows the words of the report: a summary, a
title and a meaning for each chart, and recommendations. The template writes them, and you
need no key for that.

1. Select **Read and change the words** to change a text, to move a chart up or down, or to
   leave a chart out.
2. Select **Write it for a business reader** to ask the assistant for new words. This needs
   your key and a project level of **Summaries** or **Details**. The dialog marks these words
   with *Written with an AI model. Check the numbers.*
3. Select **Start again from the template** to get the template's words back.

If the assistant cannot write the words, the dialog says why in one sentence and keeps the
template's words. The export always works.

## Integrations <span class="mapi-badge">v0.4</span>

![The Integrations overview](../assets/screenshots/integrations-overview.png){ .mapi-shot }

This is where a model goes out of the platform. It has Guided cards for Google Sheets, a BI
dashboard and a webhook. It also has these Expert pages:

- Endpoints and aliases that you promote through the scorecard gate. These pages have the
  history, rollback, the input contract, **Try it** and snippets in six languages.
- Webhooks with their delivery logs and replays.
- Saved plots with PNG/SVG/PDF downloads and embed links that expire.

The **Share** button of a plot gallery also starts here. [The Integrations
hub](integrations-hub.md) describes each page.

If the server permits self-service sign-up, the sign-in screen links to the public
**sign-up** page. See [Sign-up and e-mail
verification](integrations-hub.md#sign-up-and-e-mail-verification).

## Guided

![Guided mode: what do you want to learn?](../assets/screenshots/guided-templates.png){ .mapi-shot }

This is the task flow for analysts:

1. Select a template.
2. Answer questions about the data.
3. Tell what you believe.
4. Fit the model.
5. Read the report and the sanity scorecard.
6. Try what-if scenarios.
7. Share the result.

Each step has its own URL and **View as YAML**. For a full example, see
[Your first MMM in Guided mode](guided-tutorial.md).

## Usage, Members, Tokens and Admin <span class="mapi-badge">v0.3</span> { #team-pages }

These pages help you operate the platform for many persons and organisations. The
[Administration guide](administration.md) describes them, with screenshots:

| Page | Who sees it | What it is for |
|---|---|---|
| **Usage** | All members of the project. **Organisation** needs a tenant-wide admin. | [Cost and quota use](administration.md#cost-and-usage) for a UTC day or month |
| **Members** | All members. Changes need an admin. | [Who has which role](administration.md#projects-and-members), invitations |
| **Tokens** | All members (their own tokens). Admins see the tokens of all members. | [API tokens](administration.md#api-tokens): create, list, revoke. `?preset=score:<alias>` opens a token for one endpoint. |
| **Admin** | Platform operators | [Tenants](administration.md#tenants), [quotas](administration.md#quotas), [kill switches](administration.md#kill-switches), [executors](administration.md#executors) and the [audit log](administration.md#audit-log). v0.4 adds the [sign-up review queue and tenant trust](integrations-hub.md#admin-console-additions). |

## Dashboards <span class="mapi-badge">v0.16</span>

**Dashboards** lists the client dashboards of the project. Open one to edit its draft on the
tabs **Setup**, **Inputs**, **Access**, **History** and **Preview**, and to publish it.
[Build a client dashboard](client-dashboards.md) gives the steps. A user with the `client`
role does not see this app: they see the client portal ([For clients](for-clients.md)).

![The Dashboards page: the dashboards of the project with their status and latest readout](../assets/screenshots/dashboards-list.png){ .mapi-shot }

## Where next

- [Track metrics, params and tags](tracking.md): what the **Metrics**, **Params**, **Media**,
  **Logs** and **Notes** tabs of a run show.
- [Compare runs and use experiments](run-comparison.md): the runs table, saved views, the
  compare page and the **Experiments** page.
- [Image data](image-data.md) and [Deep learning](deep-learning.md): upload images, look at
  them in the gallery and train a network.
- [Measure the effect of a change](causal.md): the causal models and their plots.
- [Your first model in the web app](first-model-in-the-ui.md): the E33 demo, step by step in
  the app, from upload to counterfactual.
- [Web app and plot sandbox](../reference/web-app.md): build variables, the API client and
  the security headers.
- [Security model](../concepts/security.md): the risks that the sandbox and the plot iframe
  prevent, locally and in production.
