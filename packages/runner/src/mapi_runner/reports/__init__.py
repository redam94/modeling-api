"""Report export (v0.23): templates, the layout of a report, and the two file writers.

Everything here runs in the sandboxed worker of a ``template_check`` or ``report`` run. The
modules, in the order a file passes through them:

* :mod:`mapi_runner.template_inspect` (outside this package, standard library only): stage 1
  of the template check. Nothing in this package opens a file that stage 1 refused.
* :mod:`.template`: stage 2. python-pptx, pypdf and Pillow read the file: slide layouts and
  placeholders, page sizes, picture sizes; and the checked copy is written.
* :mod:`.check`: both stages and the sample report, as one call.
* :mod:`.builtin`: the built-in templates and the sample files of the guide, made by code
  from the background pictures in ``mapi_runner/report_templates``. They pass through the
  same two stages as an upload.
* :mod:`.content`: a report job as pages (cover, headline, summary, key numbers, one chart
  per page, what to do next; then the appendix: the checks, method notes and caveats; and
  the closing page), and how text, tiles and cards are cut into continuation pages.
* :mod:`.layout`: where the tiles of the key numbers and the cards of the summary and of
  the recommendations go on a page, the same for both file formats.
* :mod:`.pptx_out` and :mod:`.pdf_out`: the pages as a PowerPoint or a PDF file.
* :mod:`.render`: a job and its chart pictures to a file and its result document.

No module here reads the network, the clock or the environment: one job gives one file.
"""
