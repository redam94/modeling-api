---
description: Make your own report template - a PowerPoint file with four named layouts, or a PDF file of background pages - then upload it, read the check result and export reports with it.
---

# Make a report template <span class="mapi-badge">v0.23</span>

A report template gives the look of the reports that you export: the colours, the fonts, the
logo and the backgrounds. The platform puts the results of a model version on the template.
You make a template in the presentation program that you know. Then you upload the file one
time, and all members of the project can use it.

| Template | What it is | Reports that it makes |
|---|---|---|
| PowerPoint (`.pptx`) | A presentation file with slide layouts | PowerPoint reports only |
| PDF (`.pdf`) | A file of one, two or three background pages | PDF reports only |
| Built-in | **Light** and **Midnight**, which come with the platform | PowerPoint reports and PDF reports |

You do not need your own template to export a report. The built-in templates are always
available. [Export a report](model-explorer.md#export-a-report) tells how to export.

!!! note "What was tested with this release"
    An automatic test does the full upload check on the three sample files and on the two
    built-in templates. Nobody opened these files in PowerPoint, Keynote, Google Slides or
    Canva for this release. The steps for these four programs on this page are marked
    **not tested with this release**.

## Quick path

1. Download a sample file from the table below.
2. Open the file in your presentation program.
3. Change the colours, the fonts, the logo and the backgrounds.
4. Keep the names of the four layouts and keep their placeholders.
5. Save the file as a PowerPoint presentation (`.pptx`), or export it as a PDF file.
6. In the web app, open **Report templates** and upload the file.
7. Read the check result. When the status is **Ready**, the template is available.
8. Open a model version and click **Export report**.
9. Select the format and your template.

| Sample file | Use it for |
|---|---|
| [sample.pptx](../assets/report-templates/sample.pptx) | A PowerPoint template with wide slides (16:9) |
| [sample-4x3.pptx](../assets/report-templates/sample-4x3.pptx) | A PowerPoint template with 4:3 slides |
| [sample-backgrounds.pdf](../assets/report-templates/sample-backgrounds.pdf) | A PDF template with three background pages (cover, content, closing) |

Each sample file passes the upload check with no problems and no warnings. The two
PowerPoint samples have the four layouts and no slides.

## The pages of a report { #pages }

A report has the same pages for each template. Each page uses one of four layouts. The
main part comes first. The appendix follows: it holds the checks, the method notes and the
caveats.

| Page | Layout | What the platform puts on the page |
|---|---|---|
| Cover | `MAPI Cover` | The title, the model, the data and the date |
| Headline | `MAPI Section` | The result of the scorecard as one plain sentence. Below it, one line tells how many checks passed, and one line says that the details are in the appendix |
| Summary <span class="mapi-badge">v0.24</span> | `MAPI Summary` if the template has it, else `MAPI Content` | A maximum of five points. Each point is a card and has a maximum of 400 characters |
| Key numbers | `MAPI Content` | A maximum of six metrics. Each metric is a tile. See [Tiles and cards](#tiles-and-cards) |
| Charts | `MAPI Content` | One chart on each page. See [A chart page](#chart-page) |
| What to do next <span class="mapi-badge">v0.24</span> | `MAPI Content` | A maximum of five recommendations. Each recommendation is a card |
| Appendix | `MAPI Section` | The title "Appendix" and one line that tells what the appendix holds |
| Can you trust this? | `MAPI Content` | The checks of the scorecard, by category |
| Method notes | `MAPI Content` | How the platform made the model |
| Caveats | `MAPI Content` | The checks that need attention, each chart that is a note, and each chart that the narrative left out |
| Closing | `MAPI Closing` | A closing line |

The Summary page, the text of a chart page and the "What to do next" page come from the
narrative of the report. [The narrative of a report](model-explorer.md#report-narrative)
tells what the narrative is. A report with no summary has no Summary page, and a report
with no recommendation has no "What to do next" page. A model with no checks has no "Can
you trust this?" page.

Content that is too long for a page continues on the next page. The title then shows the
count, for example "Caveats (2 of 3)". A chart keeps its proportions. The platform makes the
chart as large as its area permits, and it does not cut the chart.

### Tiles and cards <span class="mapi-badge">v0.24</span> { #tiles-and-cards }

The platform draws each key number as a tile, and each point of the summary and each
recommendation as a card. Tiles and cards are shapes that the platform draws in the content
area of the page. Your template does not need a placeholder for them.

| Item | What it shows | Rules |
|---|---|---|
| Tile | The name of the number, the value, one short text that tells what the number means, and a signal | A page holds a maximum of six tiles, in a maximum of three columns. A name has a maximum of two lines and the text has a maximum of three lines. A longer name or text ends with "…". The platform does not cut a value |
| Card | One point or one recommendation, with its number | Each card is as wide as the content area. A page holds the cards that fit. No word is left out |

These rules apply to tiles and cards:

- **Signal.** A tile has a signal only if a check of the scorecard is about that number.
  The signal shows the result of that check: a circle and "Passed", a triangle and
  "Warning", or a diamond and "Failed". If more than one check is about the number, the
  tile shows the worst result. A number with no check has no signal. The platform does not
  make its own limits.
- **Colours.** The tiles and the cards use the text colour of your template: a light tint
  of that colour for the surface, and that colour for the text. Thus they are readable on a
  light template and on a dark template. Only a signal has a fixed colour (green, amber or
  red), and a signal always has a shape and a word.
- **More than one page.** If the content area is small, a page holds fewer tiles or cards
  and the others continue on the next page. The pages then hold almost the same number of
  tiles.
- **Size of the text.** In a PowerPoint report, the text of tiles and cards has the size of
  the text placeholder of the layout, but not less than 12 points and not more than 18
  points.

### A chart page { #chart-page }

A chart page has a maximum of four items. Make sure that your content layout has room for
them.

| Item | Where it goes | Length |
|---|---|---|
| The finding of the chart | The title | A maximum of 200 characters. A title that is too long for its placeholder ends with "…" |
| The chart | The picture placeholder, or the text placeholder if there is none | The chart keeps its proportions |
| The text that tells what the finding means | Below the chart | A maximum of 400 characters. On a small page, text that does not fit ends with "…" |
| The name of the chart | Below that text, in small letters | One or two lines |

The texts below the chart use a maximum of 45% of the height of the chart area. The chart
uses the remaining height. If the layout has a picture placeholder and a text placeholder,
the two texts go into the text placeholder, in the font of the template.

A chart that the narrative has no finding for keeps its own title, and its caption is
below it. A chart that the platform cannot draw becomes a note page with the reason.

## PowerPoint templates { #powerpoint }

### The four layouts and their placeholders { #layouts }

A PowerPoint template is a `.pptx` file. The platform reads its slide layouts, not its
slides. Give these names to four layouts:

| Layout name | Used for | Placeholders that it needs | Placeholders that it can have |
|---|---|---|---|
| `MAPI Cover` | The cover | A title, and a subtitle or a text placeholder | Date, footer, slide number |
| `MAPI Section` | The headline page | A title | A subtitle or a text placeholder, date, footer, slide number |
| `MAPI Content` | All content pages | A title, and a text or a picture placeholder | Table, date, footer, slide number |
| `MAPI Closing` | The closing page | A title | A subtitle or a text placeholder, date, footer, slide number |

- The platform compares the names without a difference between capital and small letters.
  It ignores spaces before and after a name.
- On a content page, a chart goes into the area of the picture placeholder. If the layout
  has no picture placeholder, the chart goes into the area of the text placeholder.
- Tiles and cards go into the largest of these areas of the layout: the text placeholder,
  the picture placeholder and the table placeholder. The report puts no table on a page.
- If a layout has more than one text placeholder, the report uses the largest one.
- The report fills the date, the footer and the slide number only when the layout has
  these placeholders. The footer shows the title of the report.
- The platform removes each placeholder that stays empty. No "Click to add text" stays in
  the report.
- The report uses the fonts of the template. The computer that opens the report must have
  these fonts.

### The optional summary layout <span class="mapi-badge">v0.24</span> { #summary-layout }

You can add a fifth layout with the name `MAPI Summary`. The Summary page then uses this
layout, and you can give that page its own look. A template does not need this layout.

| Layout name | Used for | Placeholders that it needs | Placeholders that it can have |
|---|---|---|---|
| `MAPI Summary` | The Summary page | A title and a text placeholder | Date, footer, slide number |

- The platform finds this layout by its name only. It does not look for it by placeholders.
- If the template has no layout with this name, the Summary page uses `MAPI Content`. This
  is not a warning.
- The summary has a maximum of five points, and each point is a card in the area of the
  text placeholder. If the text placeholder is small, the summary continues on a second
  Summary page.
- The check result shows the four layouts of the table above. It does not show the summary
  layout. Look at the sample report of your template to see the Summary page.
- The sample files and the built-in templates do not have this layout.

### When a layout or a placeholder is missing { #missing }

A missing layout or a missing placeholder is a warning. It is never a refusal. For each of
the four layouts, the platform looks in this sequence:

1. **By name.** The platform uses the layout that has the name, for example `MAPI Cover`.
2. **By placeholders.** If no layout has the name, the platform uses the first layout that
   has the necessary placeholders:
    - Cover: a title and a subtitle.
    - Content: a title and a text placeholder, and no subtitle. If there is none, a title
      with a text or a picture placeholder.
    - Headline and closing: a title only. If there is none, the layout of the cover.
3. **Standard positions.** If no layout is applicable, the platform uses the layout with
   the fewest placeholders. It puts the text in text boxes at the
   [standard positions](#standard-positions).

When the platform finds the layout but a necessary placeholder is missing, it puts only
that text at its standard position. The check result shows which layout the platform will
use for each page, and how it found the layout.

### Standard positions and safe areas { #standard-positions }

The table gives each standard position in percent of the slide. The origin is the top left
corner. The pixel numbers are for a background picture of 1920 by 1080 pixels.

| Page | Item | Left | Top | Width | Height | At 1920 by 1080 pixels |
|---|---|---|---|---|---|---|
| Cover | Title | 5% | 30% | 52% | 24% | x 96 to 1094, y 324 to 583 |
| Cover | Second text | 5% | 56% | 52% | 22% | x 96 to 1094, y 605 to 842 |
| Headline, closing | Title | 5% | 14% | 90% | 26% | x 96 to 1824, y 151 to 432 |
| Headline, closing | Second text | 5% | 42% | 90% | 18% | x 96 to 1824, y 454 to 648 |
| Content | Title | 5% | 5% | 90% | 12.6% | x 96 to 1824, y 54 to 190 |
| Content | Text, chart or table | 5% | 20.4% | 90% | 69.4% | x 96 to 1824, y 220 to 970 |

The sample files and the built-in templates have a date, a footer and a slide number in one
line at the bottom of each layout. Keep this line free of art:

| Item | Left | Top | Width | Height | At 1920 by 1080 pixels |
|---|---|---|---|---|---|
| Date | 5% | 92.6% | 20% | 4.6% | x 96 to 480, y 1000 to 1050 |
| Footer | 30% | 92.6% | 40% | 4.6% | x 576 to 1344, y 1000 to 1050 |
| Slide number | 75% | 92.6% | 20% | 4.6% | x 1440 to 1824, y 1000 to 1050 |

Use these rules for the art of a background, so that the text stays easy to read:

- Keep an outer margin of 5% free: 96 pixels on the left and right, 54 pixels at the top
  and bottom.
- Cover: put the art in the right 40% of the slide (x from 1150). The text is on the left.
- Headline and closing: put the art in the bottom 35% of the slide (y from 700).
- Content: keep the page flat. A faint texture in one corner is permitted.

### Wide slides and 4:3 slides { #slide-size }

The slide size comes from your file. A 16:9 template makes a 16:9 report, and a 4:3
template makes a 4:3 report. The standard positions are in percent, so they are correct for
each slide size.

### What the platform keeps { #what-the-platform-keeps }

The platform does not keep the file that you uploaded. It keeps a copy that it makes after
the check. The copy has the layouts, the slide masters, the themes and the pictures of your
file. The platform removes these items from the copy:

- the slides
- the comment authors
- the thumbnail picture
- the author details and the other properties of the file

### Steps in PowerPoint { #steps-powerpoint }

!!! note "Not tested with this release"
    These are the usual Slide Master steps of PowerPoint. Nobody did them on the sample
    files for this release. The names of the menus can be different in your version.

1. Open `sample.pptx`, or open your own presentation.
2. Click **View**, then click **Slide Master**.
3. In the list on the left, right-click a layout.
4. Click **Rename Layout** and type the name, for example `MAPI Cover`.
5. Do steps 3 and 4 again for `MAPI Section`, `MAPI Content` and `MAPI Closing`.
6. To add a placeholder to a layout, click **Insert Placeholder** and select its type.
7. Change the theme colours, the theme fonts, the backgrounds and the logo.
8. Click **Close Master View**.
9. Click **File**, then **Save As**, and select **PowerPoint Presentation (.pptx)**.

Do not save the file as a template (`.potx`), as a show (`.ppsx`) or with macros (`.pptm`).
Embed each picture in the file. Do not link to a picture.

### Steps in Keynote, Google Slides and Canva { #steps-other-tools }

!!! note "Not tested with this release"
    Nobody did these steps for this release, and the names of the menus can be different
    in your version. When one of these programs exports a `.pptx` file, it can change the
    names of the layouts or remove layouts. The platform then selects the layouts by their
    placeholders. The check result shows which layout the platform will use.

**Keynote**

1. Open `sample.pptx` in Keynote.
2. Click **View**, then click **Edit Slide Layouts**.
3. Change the look of each layout.
4. Make sure that each layout keeps its name and its placeholders.
5. Click **File**, then **Export To**, then **PowerPoint**.

**Google Slides**

1. Upload `sample.pptx` to Google Drive and open it with Google Slides.
2. Click **Slide**, then click **Edit theme**.
3. Change the look of each layout.
4. To change the name of a layout, select the layout and click **Rename**.
5. Click **File**, then **Download**, then **Microsoft PowerPoint (.pptx)**.

**Canva**

1. Make your design as a presentation.
2. To make a PDF template, download the design as a PDF file with one, two or three pages.
3. To make a PowerPoint template, download the design as a `.pptx` file.

For each of the three programs, upload the file and read the warnings. If the platform
used standard positions, look at the sample report before you use the template.

## PDF templates { #pdf }

A PDF file has no placeholders. Thus a PDF template is a set of background pages, and the
platform draws the report on top of them.

| Pages in the file | How the platform uses them |
|---|---|
| 1 | The page is the background of each page of the report |
| 2 | Page 1 is the cover. Page 2 is the background of all other pages |
| 3 | Page 1 is the cover, page 2 is the content page and page 3 is the closing page |
| 4 to 10 pages | The report uses only the first three pages. The check result gives a warning |
| More than 10 | The platform refuses the file |

- **One page size.** All pages must have the same size. Each side must be between 1 inch
  and 200 inches. The report has the page size and the orientation of your file, so a
  portrait file makes a portrait report.
- **Margins.** When you upload the file, you set the top, right, bottom and left margins in
  percent of the page. The default is 10%, and the maximum is 40%. The platform draws all
  content inside the margins.
- **Dark or light text.** When you upload the file, you select the colour of the text.
  Select dark text for a light background and light text for a dark background. The tiles
  and the cards have a light tint of the same colour. See
  [Tiles and cards](#tiles-and-cards).
- **Where the text goes.** On the cover, the text stays in the left 60% of the content
  area. On the headline and closing pages, it stays in the top 60%. A content page has a
  title at the top and one footer line at the bottom.
- **Font.** The platform draws the text in the Inter font. Inter has Latin, Greek and
  Cyrillic letters. A letter of a different script shows as an empty box.
- **What the platform keeps.** The platform keeps a copy that has only the drawings of the
  pages. It removes the annotations and the details of the file, for example the author.

You cannot change the margins or the text colour of a template after the upload. To change
them, upload the file again as a new template.

## Upload a template { #upload }

A project editor uploads and deletes templates. All members of the project, viewers too,
can see the templates and export reports with them. A template never shows in a share link
or in a client portal.

1. In the web app, open **Report templates**.
2. Select the file. The name must end in `.pptx` or `.pdf`.
3. Type a name for the template.
4. For a PDF file, set the margins and select dark or light text.
5. Click the upload button and wait for the check.

A program can do the same steps with the API:

1. `POST /v1/report-templates/uploads` with the name, the format and the exact size of the
   file. The answer has a signed upload address.
2. `PUT` the file to `upload.url`. Send each header of `upload.headers` without changes.
3. `POST /v1/report-templates` with the `template_id` of step 1. The check starts.
4. `GET /v1/report-templates/{template_id}` until `state` is not `checking`.

The [HTTP API reference](../reference/http-api.md#v023) lists the routes. In the Python
client, they are `client.report_templates` and `client.reports`.

## Read the check result { #check-result }

The check runs in the sandbox. The control plane never opens your file.

| Status | What it means | What to do |
|---|---|---|
| **Checking** | The check runs | Wait until the status changes |
| **Ready** | The check found no problem | Read the warnings, then download the sample report |
| **Refused** | The check found one or more problems | Correct the file as each sentence tells you, then upload it again |
| **Check failed** | The check could not run | Upload the file again |

A **Ready** template has a sample report. The sample report shows each type of page on your
template, with fixed example text and one example chart. Look at it before you export a
real report.

A warning does not stop you. It tells you what the platform will do:

| Warning | What it means |
|---|---|
| `layout_by_placeholders` | No layout has the name. The platform uses a layout that has the necessary placeholders |
| `layout_fallback` | No layout is applicable. The platform puts the text at the standard positions |
| `placeholder_missing` | The layout has no title, subtitle or text placeholder. The platform puts that text at its standard position |
| `slides_removed` | Your file has slides. The copy that the platform keeps has no slides |
| `extra_pages` | Your PDF file has more than three pages. A report uses only the first three |
| `picture_not_checked` | The platform could not read a picture. The picture stays in the template without changes |

## What the check refuses { #refusals }

The check refuses a file that can be dangerous, that is damaged or that is too large. Each
refusal has a code and a sentence. The table shows the sentence that the check result
shows, with the standard limits.

| Code | What the check result says |
|---|---|
| `sha_mismatch` | The file changed after the upload. Upload it again. |
| `wrong_format` | The file is not the type of file that its name shows. Upload a PowerPoint file (.pptx) or a PDF file (.pdf). |
| `file_too_large` | The file is larger than 20 MB. Make the pictures in it smaller. Then upload the file again. |
| `not_a_zip` | The file is not a PowerPoint file, or it is damaged. Save it again as a PowerPoint presentation (.pptx). |
| `too_many_files` | The file contains more than 1,000 parts. Remove the slides, layouts and pictures that the template does not need. |
| `expands_too_much` | The file becomes larger than 100 MB when a program opens it. Make the pictures in it smaller. |
| `part_too_large` | One part of the file is larger than 30 MB. Make the largest picture smaller. |
| `compression_ratio` | A part of the file is more than 100 times larger than its compressed size. Dangerous files hide their size this way. Save the file again from PowerPoint, Keynote or Google Slides. |
| `compression_method` | The file uses a type of compression that presentation programs do not use. Save the file again from PowerPoint, Keynote or Google Slides. |
| `encrypted` | The file has a password. Remove the password. Then upload the file again. |
| `zip64` | The file uses a format for very large files. A template does not need this format. Save the file again from PowerPoint, Keynote or Google Slides. |
| `duplicate_name` | The file contains two parts with the same name. Save the file again from PowerPoint, Keynote or Google Slides. |
| `case_collision` | The file contains two parts with names that are different only in their capital letters. Save the file again from PowerPoint, Keynote or Google Slides. |
| `path_unsafe` | A part of the file has a name that points to a location outside the file. Save the file again from PowerPoint, Keynote or Google Slides. |
| `special_member` | The file contains a link or a device, not a usual part. Save the file again from PowerPoint, Keynote or Google Slides. |
| `nested_archive` | The file contains a second compressed file. Remove the embedded file. Then upload the file again. |
| `zip_structure` | The file is damaged, or a person changed it by hand. Save the file again from PowerPoint, Keynote or Google Slides. |
| `not_a_presentation` | The file is not a PowerPoint presentation. Save it as a PowerPoint presentation (.pptx). Do not save it as a template (.potx) or a show (.ppsx). |
| `macro_enabled` | The file is a presentation with macros (.pptm, .potm or .ppsm). Save it as a PowerPoint presentation (.pptx) without macros. |
| `macro_project` | The file contains macros. Remove the macros. Then save the file as a PowerPoint presentation (.pptx). |
| `embedded_object` | The file contains an embedded document or object, for example a spreadsheet. Replace it with a picture. Then upload the file again. |
| `activex_control` | The file contains an ActiveX control. Remove the control. Then upload the file again. |
| `custom_ui` | The file changes the PowerPoint ribbon. Remove the add-in parts. Then upload the file again. |
| `audio_video` | The file contains sound or video. Remove the sound and the video. A report template contains only pictures and text. |
| `external_link` | The file gets a picture or other content from a location outside the file. Embed the picture in the file. Do not link to it. Then upload the file again. |
| `missing_part` | The file refers to a part that it does not contain, for example a picture. Save the file again from PowerPoint, Keynote or Google Slides. |
| `program_action` | A shape in the file starts a program or a macro when a person clicks it. Remove the action from the shape. Then upload the file again. |
| `svg_active_content` | An SVG picture in the file contains a script, or it gets content from a location outside the file. Replace it with a PNG picture. Then upload the file again. |
| `xml_too_large` | A text part of the file is larger than 8 MB. Remove the slides and layouts that the template does not need. |
| `xml_encoding` | A part of the file is not UTF-8 text. Save the file again from PowerPoint, Keynote or Google Slides. |
| `xml_doctype` | A part of the file contains a document type or an entity declaration. Presentation programs do not write these. Save the file again from PowerPoint, Keynote or Google Slides. |
| `xml_malformed` | A part of the file is not correct XML. Save the file again from PowerPoint, Keynote or Google Slides. |
| `too_many_elements` | The text parts of the file have more than 2,000,000 elements together. Remove the slides and layouts that the template does not need. |
| `too_many_masters` | The file has more than 20 slide masters. Delete the slide masters that the template does not need. Then upload the file again. |
| `too_many_layouts` | The file has more than 200 slide layouts. Delete the slide layouts that the template does not need. Then upload the file again. |
| `too_many_placeholders` | A slide layout or a slide master has more than 100 placeholders. Delete the placeholders that it does not need. Then upload the file again. |
| `too_many_shapes` | A slide layout or a slide master has more than 500 shapes. Delete shapes from it, or replace a group of shapes with one picture. Then upload the file again. |
| `image_too_large` | A picture in the file has more than 40 million pixels. Make the picture smaller. A slide background needs only 1920 by 1080 pixels. |
| `template_unreadable` | The platform cannot open the file. Open the file in the program that made it. Save it again. Then upload the file again. |
| `template_unusable` | The platform cannot make a sample report with this file. Start from one of the sample templates in the guide. |
| `not_a_pdf` | The file is not a PDF file. Export your background pages as a PDF file. Then upload the file again. |
| `pdf_structure` | The PDF file is not complete, or it is damaged. Export it again from the program that made it. |
| `pdf_encrypted` | The PDF file has a password or restrictions. Export it again without protection. |
| `pdf_active_content` | The PDF file contains a script or an action that starts when the file opens. Export it again as a PDF file without scripts or actions. |
| `pdf_embedded_file` | The PDF file contains attached files or media. Export it again as a PDF file without attachments. |
| `pdf_external_content` | The PDF file gets content from a location outside the file. Export it again with all pictures and pages inside the file. |
| `pdf_part_too_large` | A picture or a drawing in the PDF file is larger than 64 MB when a program opens it, or the platform cannot measure it. All pictures and drawings together can have a maximum of 256 MB. Make the pictures smaller. Then export the file again. |
| `pdf_form` | The PDF file contains a form. Export it again as a PDF file without form fields. |
| `pdf_page_count` | The PDF file must have between 1 and 10 pages. Use 1 page as the background of all pages. Use 2 pages for a cover and a content page. Use 3 pages to add a closing page. |
| `pdf_page_size` | The pages of the PDF file do not all have the same size, or the size of a page is not permitted. A page must be between 1 inch and 200 inches on each side. Make all pages the same size. Then export the file again. |

## Limits { #limits }

| Limit | Value |
|---|---|
| Size of a template file | 20 MiB |
| Templates in a project | 20 templates |
| Pages in a PDF template | 10 pages (a report uses the first three) |
| Exports for each user in 24 hours | 30 exports |
| Time that the platform keeps an exported file | 30 days |
| Charts in a report | 24 charts, one on each page |
| Slide masters in a PowerPoint template | 20 slide masters |
| Slide layouts in a PowerPoint template | 200 slide layouts |
| Placeholders on one slide layout or slide master | 100 placeholders |
| Shapes on one slide layout or slide master | 500 shapes (a placeholder is a shape) |
| Elements in all text parts of a PowerPoint template | 2,000,000 elements |
| Pixels in one picture of a template | 40 million pixels |
| One picture or drawing of a PDF template, when a program opens it | 64 MiB |
| All pictures and drawings of a PDF template, when a program opens them | 256 MiB |

These are the standard limits. The operator of the platform can change the size of a file,
the number of templates, the number of exports and the number of days.

- The built-in templates, the refused templates and the templates with a failed check do
  not count against the limit of 20 templates.
- When you export the same report again, the platform gives you the stored file. This does
  not count against the limit of 30 exports.
- After 30 days, the exported file is not available. Export the report again.
- If a model version has more than 24 charts, the Caveats page lists the charts that are
  not in the report.
- A chart that the platform cannot draw becomes a note on its page. The note gives the
  title, the caption and the reason. The Caveats page lists each of these charts.

## Checklist

- [ ] The file is a `.pptx` presentation or a `.pdf` file, and it is not larger than 20 MiB.
- [ ] A PowerPoint file has the layouts `MAPI Cover`, `MAPI Section`, `MAPI Content` and
      `MAPI Closing`.
- [ ] Each picture is embedded, and no picture has more than 40 million pixels.
- [ ] The file has no macros, no embedded documents, no sound, no video and no password.
- [ ] The status of the template is **Ready**, and you looked at the sample report.

## Next step

Export a report from a model version: see
[Export a report](model-explorer.md#export-a-report) in the Model Explorer guide, or
[Export a report](guided-modelling.md#export-a-report) for a Guided analysis.
