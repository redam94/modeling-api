/**
 * Report templates (`/library/report-templates`, v0.23 S8): the look of the PowerPoint and PDF
 * reports that a project exports.
 *
 * - The list: the two built-in templates, then the files the team uploaded, each with its
 *   state in plain words (Checking, Ready, Refused, Check failed).
 * - The result of a check: the problems of a refused file as the plain sentences the platform
 *   wrote (the code, the place in the file and the detail are behind "Details"), the things
 *   to know about an accepted file, and which slide layout a PowerPoint template gives each
 *   part of a report.
 * - Upload (editors): a `.pptx` or a `.pdf` file and a name; for a PDF, the four margins in
 *   percent and dark or light text. The file goes to storage with a signed PUT, then the
 *   platform does a check of it in the sandbox. The web never reads the file.
 * - "Download sample report" only for a template that has one (`has_sample`: a built-in
 *   template is ready and has none), and delete (editors) behind a confirmation dialog.
 *
 * A viewer sees the list, the results and the samples. A template's name, a layout's name and
 * the place of a problem come from a person or a file: they are shown as text only.
 *
 * The router registers this page lazily (chunk `report-templates-*`, signed-in only).
 */
import { useMutation } from "@tanstack/react-query";
import { BookOpen, Download, FileUp, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent, type ReactNode } from "react";

import { can } from "@/api/access";
import { errorMessage } from "@/api/client";
import { useProjectScope } from "@/api/queries";
import { EmptyState, ErrorNotice, LoadingRows, PageHeader, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "@/components/ui/overlays";
import { Badge, Field, Input, Progress } from "@/components/ui/primitives";
import { env } from "@/env";
import { useGrants } from "@/features/auth/workspace";
import { blobBytes, fetchTemplateSample, useDeleteReportTemplate, useReportTemplates, useUploadReportTemplate } from "@/features/reports/api";
import {
  countOf,
  FORMAT_LABEL,
  FORMAT_MIME,
  formatOfFile,
  guideHref,
  LAYOUT_NAMES,
  LAYOUT_ROLE_LABEL,
  LAYOUT_ROLES,
  MARGIN_DEFAULT,
  MARGIN_LABEL,
  MARGIN_MAX,
  MARGIN_MIN,
  MARGIN_SIDES,
  MAX_TEMPLATE_BYTES,
  MAX_TEMPLATE_NAME,
  sampleFileName,
  TEMPLATE_STATE_HELP,
  TEMPLATE_STATE_LABEL,
  TEXT_TONE_LABEL,
  type MarginSide,
  type PdfOptions,
  type ReportFormat,
  type ReportTemplate,
  type ReportTemplateState,
  type TemplateInspection,
  type TemplateLayout,
  type TextTone,
} from "@/features/reports/types";
import { saveBytes } from "@/lib/download";
import { formatBytes, relativeTime } from "@/lib/format";
import { toast } from "@/stores/toast";

const STATE_TONE: Record<ReportTemplateState, "success" | "warning" | "danger" | "info" | "secondary"> = {
  uploading: "secondary",
  checking: "info",
  ready: "success",
  refused: "danger",
  failed: "warning",
};

const PLACEHOLDER_LABEL: Readonly<Record<string, string>> = { slide_number: "slide number" };

function formatsOf(t: ReportTemplate): string {
  return t.formats.map((f) => FORMAT_LABEL[f]).join(" and ");
}

// ------------------------------------------------------------------------------ check result

function layoutSentence(l: TemplateLayout): string {
  if (l.found_by === "fallback" || !l.layout) return "no layout. The report puts the text at default positions.";
  return l.found_by === "placeholders" ? `the layout "${l.layout}". The platform found it by its placeholders.` : `the layout "${l.layout}".`;
}

function Layouts({ layouts }: { layouts: readonly TemplateLayout[] }) {
  const byRole = new Map(layouts.map((l) => [l.role, l]));
  const rows = LAYOUT_ROLES.map((role) => byRole.get(role)).filter((l): l is TemplateLayout => Boolean(l));
  if (!rows.length) return null;
  return (
    <div className="grid gap-1.5">
      <p className="text-sm font-semibold">What the report uses</p>
      <ul aria-label="Layouts" className="grid gap-1.5 text-sm">
        {rows.map((l) => (
          <li key={l.role} className="[overflow-wrap:anywhere]">
            <span className="font-medium">{LAYOUT_ROLE_LABEL[l.role]}</span>: {layoutSentence(l)}
            {l.placeholders?.length ? <span className="text-muted-foreground"> The report fills: {l.placeholders.map((p) => PLACEHOLDER_LABEL[p] ?? p).join(", ")}.</span> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

function pageSize(i: TemplateInspection): string | null {
  return i.width_pt && i.height_pt ? `${Math.round(i.width_pt)} × ${Math.round(i.height_pt)} pt` : null;
}

function PdfFacts({ t }: { t: ReportTemplate }) {
  const i = t.inspection;
  const m = t.pdf?.margins;
  const facts = [i?.pages ? countOf(i.pages, "page") : null, i ? pageSize(i) : null].filter(Boolean).join(" · ");
  return (
    <div className="grid gap-1 text-sm">
      {facts ? <p>{facts}</p> : null}
      {m ? (
        <p className="text-muted-foreground">
          Margins: top {m.top ?? MARGIN_DEFAULT}%, right {m.right ?? MARGIN_DEFAULT}%, bottom {m.bottom ?? MARGIN_DEFAULT}%, left {m.left ?? MARGIN_DEFAULT}%.
        </p>
      ) : null}
      {t.pdf ? <p className="text-muted-foreground">{TEXT_TONE_LABEL[t.pdf.text_tone ?? "dark"]}</p> : null}
    </div>
  );
}

function CheckResult({ t }: { t: ReportTemplate }) {
  const i = t.inspection;
  const problems = i?.problems ?? [];
  const warnings = i?.warnings ?? [];
  const isPdf = t.formats[0] === "pdf";
  return (
    <>
      {problems.length ? (
        <div className="grid gap-1.5">
          <p className="text-sm font-semibold">{countOf(problems.length, "problem")} to correct</p>
          <ul aria-label="Problems" className="grid gap-2 text-sm">
            {problems.map((p, n) => (
              <li key={n} className="grid gap-1 rounded-xl border border-destructive/35 bg-destructive/6 p-3">
                <p>{p.message}</p>
                <details className="text-xs text-muted-foreground">
                  <summary className="focus-ring w-fit cursor-pointer rounded-sm">Details</summary>
                  <div className="mt-1.5 grid gap-0.5">
                    <p className="font-mono">{p.code}</p>
                    {p.path ? <p className="font-mono [overflow-wrap:anywhere]">{p.path}</p> : null}
                    {p.detail ? <p className="[overflow-wrap:anywhere]">{p.detail}</p> : null}
                  </div>
                </details>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {t.state === "ready" && isPdf ? <PdfFacts t={t} /> : null}
      {t.state === "ready" && !isPdf && i ? <Layouts layouts={i.layouts ?? []} /> : null}
      {warnings.length ? (
        <div className="grid gap-1.5">
          <p className="text-sm font-semibold">Things to know</p>
          <ul aria-label="Things to know" className="grid list-disc gap-1 pl-5 text-sm text-muted-foreground">
            {warnings.map((w, n) => (
              <li key={n}>{w.message}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </>
  );
}

// ------------------------------------------------------------------------------ one template

function SampleButton({ t }: { t: ReportTemplate }) {
  const s = useProjectScope();
  const format: ReportFormat = t.formats[0] ?? "pptx";
  const sample = useMutation({
    mutationFn: async () => {
      const blob = await fetchTemplateSample(s, t.id);
      saveBytes(await blobBytes(blob), sampleFileName(t.name, format), FORMAT_MIME[format]);
    },
    onError: (e) => toast.error("The app could not download the sample report", errorMessage(e)),
  });
  return (
    <Button size="sm" variant="outline" onClick={() => sample.mutate()} disabled={sample.isPending}>
      {sample.isPending ? <Spinner /> : <Download />} Download sample report
    </Button>
  );
}

function TemplateCard({ t, canDelete, onDelete }: { t: ReportTemplate; canDelete: boolean; onDelete: (t: ReportTemplate) => void }) {
  const meta = t.builtin ? null : [t.size_bytes ? formatBytes(t.size_bytes) : null, t.created_at ? `uploaded ${relativeTime(t.created_at)}` : null].filter(Boolean).join(" · ");
  const actions = (t.state === "ready" && t.has_sample) || (canDelete && !t.builtin);
  return (
    <li className="grid content-start gap-3 rounded-2xl border bg-card p-5" data-template={t.id} data-state={t.state}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-lg leading-tight font-semibold [overflow-wrap:anywhere]">{t.name}</h3>
          <p className="text-xs text-muted-foreground">
            {formatsOf(t)}
            {meta ? ` · ${meta}` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {t.builtin ? <Badge variant="outline">Built-in</Badge> : null}
          <Badge variant={STATE_TONE[t.state]} data-testid="template-state">
            {t.state === "checking" ? <Spinner className="size-3" /> : null}
            {TEMPLATE_STATE_LABEL[t.state]}
          </Badge>
        </div>
      </div>
      {t.builtin ? t.description ? <p className="text-sm text-muted-foreground">{t.description}</p> : null : <p className="text-sm text-muted-foreground">{TEMPLATE_STATE_HELP[t.state]}</p>}
      <CheckResult t={t} />
      {actions ? (
        <div className="mt-auto flex flex-wrap gap-2 border-t border-dashed border-border-strong pt-3">
          {t.state === "ready" && t.has_sample ? <SampleButton t={t} /> : null}
          {canDelete && !t.builtin ? (
            <Button size="sm" variant="ghost" onClick={() => onDelete(t)} aria-label={`Delete ${t.name}`}>
              <Trash2 /> Delete
            </Button>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

// ------------------------------------------------------------------------------ delete

function DeleteDialog({ t, onClose }: { t: ReportTemplate; onClose: () => void }) {
  const remove = useDeleteReportTemplate();
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent>
        <DialogTitle>Delete this template?</DialogTitle>
        <DialogDescription>
          The platform deletes <span className="font-medium text-foreground [overflow-wrap:anywhere]">{t.name}</span> and its files. You cannot get the template back. The reports that you made with this template stay.
        </DialogDescription>
        {remove.isError ? <ErrorNotice error={remove.error} title="The app could not delete the template" /> : null}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={remove.isPending}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            disabled={remove.isPending}
            onClick={() =>
              remove.mutate(t.id, {
                onSuccess: () => {
                  toast.success("Template deleted");
                  onClose();
                },
              })
            }
          >
            {remove.isPending ? <Spinner /> : <Trash2 />} Delete template
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ------------------------------------------------------------------------------ upload

const ACCEPT = `.pptx,.pdf,${FORMAT_MIME.pptx},${FORMAT_MIME.pdf}`;
const DEFAULT_MARGINS: Record<MarginSide, string> = { top: String(MARGIN_DEFAULT), right: String(MARGIN_DEFAULT), bottom: String(MARGIN_DEFAULT), left: String(MARGIN_DEFAULT) };

/** The name a template gets from its file: the file name without its ending. */
function nameOfFile(file: File): string {
  const dot = file.name.lastIndexOf(".");
  return (dot > 0 ? file.name.slice(0, dot) : file.name).trim().slice(0, MAX_TEMPLATE_NAME);
}

/** The margins as numbers, or `null` when one is not a number from 0 to 40. */
function parseMargins(text: Record<MarginSide, string>): Record<MarginSide, number> | null {
  const out = {} as Record<MarginSide, number>;
  for (const side of MARGIN_SIDES) {
    const raw = text[side].trim();
    const n = raw === "" ? NaN : Number(raw);
    if (!Number.isFinite(n) || n < MARGIN_MIN || n > MARGIN_MAX) return null;
    out[side] = n;
  }
  return out;
}

function UploadDialog({ onClose }: { onClose: () => void }) {
  const ids = useId();
  const upload = useUploadReportTemplate();
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [margins, setMargins] = useState(DEFAULT_MARGINS);
  const [tone, setTone] = useState<TextTone>("dark");
  const [marginError, setMarginError] = useState(false);
  const [sent, setSent] = useState<number | null>(null);

  const format = file ? formatOfFile(file.name) : null;
  const fileError = !file ? null : !format ? "Select a PowerPoint file (.pptx) or a PDF file (.pdf)." : file.size > MAX_TEMPLATE_BYTES ? "This file is larger than 20 MB. Make the pictures in the file smaller." : file.size === 0 ? "This file is empty. Select a different file." : null;
  const ready = Boolean(file && format && !fileError && name.trim());

  const pick = (next: File | null) => {
    setFile(next);
    setMarginError(false);
    upload.reset();
    if (next && !name.trim()) setName(nameOfFile(next));
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!file || !format || fileError || !name.trim() || upload.isPending) return;
    let pdf: PdfOptions | undefined;
    if (format === "pdf") {
      const parsed = parseMargins(margins);
      if (!parsed) {
        setMarginError(true);
        return;
      }
      pdf = { margins: parsed, text_tone: tone };
    }
    setMarginError(false);
    setSent(0);
    upload.mutate(
      { file, name: name.trim(), format, pdf, onProgress: (p) => setSent(p.total ? p.loaded / p.total : null) },
      {
        onSuccess: () => {
          toast.success("The check started", "The page shows the result when the check is done.");
          onClose();
        },
        onSettled: () => setSent(null),
      },
    );
  };

  return (
    <Dialog open onOpenChange={(open) => (open || upload.isPending ? undefined : onClose())}>
      <DialogContent>
        <DialogTitle>Upload a template</DialogTitle>
        <DialogDescription>Select a PowerPoint file (.pptx) or a PDF file (.pdf) of 20 MB or less. The platform does a check of the file before you can use it.</DialogDescription>
        <form className="grid gap-4" onSubmit={submit} noValidate>
          <Field label="Template file" htmlFor={`${ids}-file`} error={fileError ?? undefined}>
            <Input id={`${ids}-file`} type="file" accept={ACCEPT} className="h-auto py-2" onChange={(e) => pick(e.target.files?.[0] ?? null)} disabled={upload.isPending} />
          </Field>
          <Field label="Name" htmlFor={`${ids}-name`} hint="The name that your team sees when they export a report.">
            <Input id={`${ids}-name`} value={name} maxLength={MAX_TEMPLATE_NAME} onChange={(e) => setName(e.target.value)} disabled={upload.isPending} />
          </Field>
          {format === "pdf" ? (
            <>
              <fieldset className="grid gap-2">
                <legend className="mb-1 text-sm font-medium">Margins</legend>
                <p className="text-xs text-muted-foreground">The space that the report keeps free at each edge of a page, in percent of the page.</p>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  {MARGIN_SIDES.map((side) => (
                    <Field key={side} label={`${MARGIN_LABEL[side]} margin (%)`} htmlFor={`${ids}-m-${side}`}>
                      <Input
                        id={`${ids}-m-${side}`}
                        type="number"
                        inputMode="decimal"
                        min={MARGIN_MIN}
                        max={MARGIN_MAX}
                        step="any"
                        value={margins[side]}
                        onChange={(e) => setMargins((m) => ({ ...m, [side]: e.target.value }))}
                        disabled={upload.isPending}
                      />
                    </Field>
                  ))}
                </div>
                {marginError ? (
                  <p role="alert" className="text-xs font-medium text-destructive">
                    Type a number from {MARGIN_MIN} to {MARGIN_MAX} for each margin.
                  </p>
                ) : null}
              </fieldset>
              <fieldset className="grid gap-2">
                <legend className="mb-1 text-sm font-medium">Text colour</legend>
                {(["dark", "light"] as const).map((v) => (
                  <label key={v} className="flex cursor-pointer items-center gap-2 text-sm">
                    <input type="radio" name={`${ids}-tone`} className="size-4 accent-foreground" checked={tone === v} onChange={() => setTone(v)} disabled={upload.isPending} />
                    {TEXT_TONE_LABEL[v]}
                  </label>
                ))}
              </fieldset>
            </>
          ) : null}
          {upload.isPending ? (
            <div role="status" className="grid gap-1.5 text-sm text-muted-foreground">
              <p>The app uploads the file.</p>
              <Progress value={sent} label="Upload" />
            </div>
          ) : null}
          {upload.isError ? <ErrorNotice error={upload.error} title="The upload did not complete" /> : null}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose} disabled={upload.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={!ready || upload.isPending}>
              {upload.isPending ? <Spinner /> : <FileUp />} Upload and start the check
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// ------------------------------------------------------------------------------ page

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="grid gap-4">
      <h2 className="text-2xl font-semibold">{title}</h2>
      {children}
    </section>
  );
}

export function ReportTemplatesView({ pollMs }: { pollMs?: number }) {
  const grants = useGrants();
  const canUpload = can(grants, "create", "library");
  const canDelete = can(grants, "delete", "library");
  const templates = useReportTemplates(true, pollMs);
  const [uploading, setUploading] = useState(false);
  const [deleting, setDeleting] = useState<ReportTemplate | null>(null);
  const guide = guideHref(env.docsUrl);

  const all = templates.data ?? [];
  const builtin = all.filter((t) => t.builtin);
  const own = all.filter((t) => !t.builtin);
  const uploadButton = canUpload ? (
    <Button onClick={() => setUploading(true)}>
      <FileUp /> Upload a template
    </Button>
  ) : null;

  return (
    <div className="mx-auto grid w-full max-w-[1180px] grid-cols-[minmax(0,1fr)] gap-8">
      <div className="-mb-6">
        <PageHeader
          crumbs={[{ label: "Make your own", to: "/library" }, { label: "Report templates" }]}
          title="Report templates"
          description="A template gives the PowerPoint and PDF reports of your project their look. Use a built-in template, or upload a file with the layouts and the backgrounds of your team."
          actions={
            <>
              {guide ? (
                <Button asChild variant="outline">
                  <a href={guide} target="_blank" rel="noreferrer">
                    <BookOpen /> How to make a template
                  </a>
                </Button>
              ) : null}
              {uploadButton}
            </>
          }
        />
      </div>
      {templates.isPending ? (
        <LoadingRows rows={5} />
      ) : templates.isError ? (
        <ErrorNotice error={templates.error} title="The app could not load the templates" onRetry={() => void templates.refetch()} />
      ) : (
        <>
          <Section title="Built-in templates">
            <ul className="grid gap-4 md:grid-cols-2">
              {builtin.map((t) => (
                <TemplateCard key={t.id} t={t} canDelete={false} onDelete={setDeleting} />
              ))}
            </ul>
          </Section>
          <Section title="Templates of your project">
            {own.length ? (
              <ul className="grid gap-4 md:grid-cols-2" data-testid="report-templates">
                {own.map((t) => (
                  <TemplateCard key={t.id} t={t} canDelete={canDelete} onDelete={setDeleting} />
                ))}
              </ul>
            ) : (
              <EmptyState title="No templates from your team yet" primaryAction={uploadButton ?? undefined}>
                Upload a PowerPoint or a PDF file with your team's look, and every report can use it.
              </EmptyState>
            )}
            {canUpload ? null : <p className="text-sm text-muted-foreground">An editor of this project can upload a template or delete one.</p>}
            <p className="text-xs text-hint">
              A PowerPoint template uses the layouts with the names {LAYOUT_ROLES.map((r) => LAYOUT_NAMES[r]).join(", ")}. A project can have a maximum of 20 templates.
            </p>
          </Section>
        </>
      )}
      {uploading ? <UploadDialog onClose={() => setUploading(false)} /> : null}
      {deleting ? <DeleteDialog t={deleting} onClose={() => setDeleting(null)} /> : null}
    </div>
  );
}

/** The route component. */
export function ReportTemplatesPage() {
  return <ReportTemplatesView />;
}
