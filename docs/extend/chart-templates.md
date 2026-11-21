---
description: Draw a model's data your own way with a chart template - start from a chart as the platform draws it (Vega-Lite or Plotly) or from a model's tables, restyle it or make another kind of chart, previewed live and shown on run and model pages.
---

# Chart templates <span class="mapi-badge">v0.18</span>

A **chart template** draws the data of a platform chart in your own way. You keep the numbers
that a plot recipe already computes (the fit, the bands, the actual values) and change how
they look: your titles and colours on the same chart, or another kind of chart from the same
data (small multiples instead of one panel, a histogram, a heatmap), with your caption.

A template starts in one of two ways:

- **From a chart type.** It is a chart of that one chart's data, and it works on every run
  and model that has that chart.
- **From a model's tables** <span class="mapi-badge">v0.22</span>. It is tied to no chart. It
  reads the tables behind one or more of a model's charts, so one chart can show two tables
  together, for example the fit over the response.

Chart templates show on run and model pages under **Your charts**, on the real data of each
fit. They are for your team: share links, client portals and dashboard pictures never show
them.

## Make one

- **Catalog › Plots:** on a recipe card, **Make a chart template**.
- **Make your own › Charts › Make a chart template:** under **How to start**, choose
  **From a chart type** and pick the source recipe, or choose
  **[From a model's tables](#start-from-a-models-tables)**.

### Start from a chart type

The preview starts as that chart, exactly as the platform draws it on the recipe's catalog
example. This is the first starting point, **As the platform draws it**, and it works for
every chart type, the ones drawn with Plotly included (a vector field stays a vector field).
From there:

- **Change how it looks** changes the chart in the preview and nothing else: the title of each
  axis, the heading inside the chart, the colours (from the platform's palette, so they read
  in light and dark mode), the colour scale, the height and the width of the chart (of each
  small chart, for small multiples), thinner or thicker lines, smaller or larger dots, and the
  legend. Only the controls that the chart has are shown.
- **The other starting points** make another kind of chart from the same data: lines over
  time, a line with a band, small multiples, a curve, bars, a scatter, a histogram, a box plot,
  a heatmap or stacked bars. Which ones you get depends on the columns of the data. With one
  of these, **Choose what goes where** picks the columns and **Draw it as** changes the kind.
  Columns carry the names that the chart itself uses for them, where it has any.
- **Advanced: edit the spec** opens the current spec as JSON, whatever it is: a Vega-Lite
  spec, or a Plotly figure for a chart drawn with Plotly. The controls above keep working on
  a spec that you edited by hand.
- The **chart title** and the **caption** show with the preview, as they will on a run page.

The preview redraws a quarter of a second after you stop typing
(`POST /v1/library/charts:preview`: pure JSON work, no run). Under it you see what the safety
check found, when there is something for you to do.

One chart type, **Wrong validation images** (`ml.misclassified`), keeps its pictures inside
the chart itself. A template cannot carry data, so it cannot start from that chart as drawn.
The builder says so and starts from a chart of its data.

### Start from a model's tables

A **table** is the data behind one of a model's charts: one dataset of one chart type, such as
the table `points` of **Predicted vs actual**.

1. Under **How to start**, choose **From a model's tables**.
2. Pick a **chart type** and one of its **tables**. The table gets a **name**, which is how
   your chart reads it. The name starts as the table's own; change it to one that says what
   the table is, such as `fit`.
3. **Add a table** for each further table that the chart needs, up to eight.
4. Pick a starting point. They are the same kinds of chart as above, made from your tables.
   With two tables, **Two tables, layered** draws the first as a line and the second as dots
   on top. Under **Choose what goes where**, **Second table** adds, changes or removes that
   second layer.
5. **Change how it looks**, **Advanced: edit the spec**, the title and the caption work as
   they do for a chart type. In the advanced editor, each layer of a Vega-Lite spec can read
   another table.

The preview draws on the catalog examples of the chart types whose tables you picked.

!!! note "What a chart from tables can reach"
    It reads only tables that some chart of the model already carries. It does not reach
    data that no chart has. So it works on every model version that has those charts, and
    **Your charts** offers it only on those versions. For numbers that no chart has yet,
    write a [plot recipe](develop/plot-recipes.md).

## The document

```yaml
--8<-- "extend_chart_template.yaml"
```

- `source_recipe` names a plot recipe and a version range. Its stored plot gives the data.
- `reads` (<span class="mapi-badge">v0.22</span>) takes the place of `source_recipe` in a
  template that starts from a model's tables. A template has one or the other, never both.
  Each entry gives a table a name: `fit: core.fit_vs_actual@^1/points` is the dataset
  `points` of the plot that `core.fit_vs_actual` made, read as `fit`. The version range is
  optional. A name has letters, digits, `_` and `-`, and a template reads at most eight
  tables:

    ```yaml
    reads:
      fit: core.fit_vs_actual@^1/points
      fan: core.ppc_fan/fan
    plot:
      layer:
        - data: {name: fan}
          mark: {type: area, opacity: 0.3}
          encoding:
            x: {field: x, type: temporal}
            y: {field: lo_90, type: quantitative}
            y2: {field: hi_90}
        - data: {name: fit}
          mark: point
          encoding:
            x: {field: x, type: temporal}
            y: {field: observed, type: quantitative}
    ```
- `plot` is the spec of the chart: a Vega-Lite spec, unless `plot_kind` says Plotly. It reads
  data **only by name** (`data: {name: points}`), from the datasets of the source recipe's
  plot. It cannot load a URL, embed data or add a link.
- `plot_kind` (optional, <span class="mapi-badge">v0.22</span>) says what `plot` is:
  `vega-lite` (the default, and what every template saved before v0.22 is) or `plotly`. A
  Plotly template is a figure (`data`, `layout`) whose traces read the same datasets by
  reference, as the platform's own Plotly recipes do: `x: {"$ref": "arrows.x__0"}` is the
  column `x__0` of the dataset `arrows`. The kind of the template decides the kind of the
  chart: a Vega-Lite template of a Plotly chart draws a Vega-Lite chart from its data.
- `bindings` (optional) fill role and dim placeholders from the model's schema when the
  template is applied to a real model version.
- `caption_plain` is the text under the chart. Write it for the person who reads the chart.

## Check and apply

This is what happens when you preview and when a run page draws the chart
(`mapi_plots.chart_templates`):

```python
--8<-- "extend_library.py:chart"
```

- `check_chart_template` refuses a dataset name that the source recipe does not have and, for
  the recipes with published columns, a column that its dataset does not have. Each issue
  points at the field in your spec, for example `/plot/spec/encoding/x/field` or
  `/plot/data/0/x/$ref`.
- In a Plotly template, every value that a trace holds for each point (`x`, `y`, `z`, `text`,
  a list of marker colours or sizes) must be a `$ref`. A list or a typed array there, or a
  picture in an `image` trace, is data in the template, and it is refused. One colour or one
  size for a whole trace, a colour scale and tick positions are styling, and they are fine.
  Role `bindings` fill Vega-Lite fields only, so a Plotly template cannot have them.
- For a template that reads tables, the two functions take the plots by recipe id
  (`{"core.fit_vs_actual": plot, "core.ppc_fan": plot}`) in place of the one source plot.
  The result holds, for each name, that one dataset reference of its plot, and no other
  dataset of those plots. When a model version has no plot of a recipe, or the plot has no
  such table, the template is refused with `LIBRARY_INVALID` at `/reads/<name>`, and the
  message names what is missing. The data is never copied or decoded: only the stored
  plots' JSON is read.
- `apply_chart_template` swaps the spec, keeps the datasets byte for byte, and runs the plot
  sanitizer. The result has the id `lib.<name>` and `provenance.author` set to the item and
  revision. That author is what keeps the chart out of shared pages.

The columns of four recipes are published for the pickers and the checks:
`core.fit_vs_actual`, `core.ppc_fan`, `core.residuals_over_time` and `mmm.response_curves`
(`mapi_plots.templates.STARTERS`). For other recipes, the platform checks the dataset names
and the sanitizer still runs.

!!! warning "What a template cannot do"
    A template cannot read data from a URL or carry its own values, and `href` links are
    refused. This holds for a Vega-Lite spec and for a Plotly figure. The plot sanitizer then
    checks the result like every platform chart, and the chart renders in the sandboxed plot
    frame. See
    [Plots and the sanitizer](../reference/plots.md).

## Share it

Chart templates follow the same rules as [model recipes](your-model.md#share-a-recipe). A
model recipe can name chart templates (`charts:`); the platform checks that each one is in
the library when the recipe is used.

## What next

- Need a chart whose numbers do not exist yet? Write a plot recipe in Python:
  [Develop a plot recipe](develop/plot-recipes.md).
