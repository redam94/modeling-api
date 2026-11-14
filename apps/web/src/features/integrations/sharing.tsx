/**
 * Saved plots, static renders and embed links. A saved plot keeps a model version's plot (or
 * one you wrote) under a name; it can be downloaded as PNG, SVG or PDF (rendered in the
 * sandbox) and - for platform recipes only - shared by a tokenised, expiring, read-only link.
 * A Plotly plot on a server that does not render Plotly is exported in the browser instead
 * (PNG and SVG, from the plot sandbox on the card).
 */
import { BarChart3, Download, ExternalLink, Link2, Plus, Share2, Trash2 } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useRef, useState, type FormEvent } from "react";

import { can } from "@/api/access";
import { ApiError, errorMessage, newIdempotencyKey } from "@/api/client";
import { getPlotRender, startPlotRender, useCreateEmbed, useCreateSavedPlot, useDeleteSavedPlot, usePlotEmbeds, useRevokeEmbed, useSavedPlot, useSavedPlots } from "@/api/integrations";
import { modelArtifactLink, useModels, useModelVersions, usePlots, useProjectScope } from "@/api/queries";
import type { PlotEmbed, PlotEmbedCreated, PlotRender, SavedPlot } from "@/api/types";
import { EmptyState, ErrorNotice, Mono, QueryView, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Checkbox, Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "@/components/ui/overlays";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, NativeSelect, TBody, TD, TH, THead, TR, Table, Textarea } from "@/components/ui/primitives";
import { useWorkspace } from "@/features/auth/workspace";
import { resolvePlotDatasets } from "@/features/plots/plot-data";
import { PlotFrame, type ExportFormat } from "@/features/plots/plot-frame";
import { fetchArtifactBytes } from "@/lib/artifacts";
import { saveBytes } from "@/lib/download";
import { absoluteTime, relativeTime } from "@/lib/format";
import { iframeSnippet, parseAllowedOrigins } from "@/lib/integrations";
import { isTerminal } from "@/lib/run-state";
import { toast } from "@/stores/toast";

import { CodeBlock } from "./endpoint-schema";
import { ShownOnceDialog } from "./shown-once";

const FORMATS = ["png", "svg", "pdf"] as const;
type Format = (typeof FORMATS)[number];
const MAX_RENDER_BYTES = 32 * 1024 * 1024;
const RENDER_POLL_MS = 1500;
const RENDER_TIMEOUT_MS = 3 * 60_000;
export const EXPIRY_DAYS = [7, 30, 90, 180, 365] as const;

const NOT_EMBEDDABLE = "You can share only plots of the platform recipes by link. A shared view must never run code from a plugin or a person.";

function fileStem(title: string): string {
  return title.replace(/[^A-Za-z0-9_.-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 80) || "plot";
}

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      reject(new DOMException("aborted", "AbortError"));
    });
  });

// ----------------------------------------------------------------------- render

/**
 * A saved plot drawn in the plot sandbox on its card, for the export the browser can do
 * itself. The list leaves the spec out, so this reads the saved plot again; the data of a
 * plot saved from a model comes from that model version, as on its Plots tab.
 */
function BrowserExport({ plot, onRendered }: { plot: SavedPlot; onRendered: (exportAs: (format: ExportFormat) => void) => void }) {
  const saved = useSavedPlot(plot.id);
  const spec = saved.data?.spec ?? null;
  const source = plot.source ?? null;
  const data = useQuery({
    queryKey: ["saved-plot-data", plot.id, plot.updated_at],
    enabled: Boolean(spec),
    staleTime: 10 * 60_000,
    queryFn: ({ signal }) =>
      resolvePlotDatasets(
        spec!,
        (path) => (source ? modelArtifactLink(source.model_id, source.version, path) : Promise.reject(new Error("This plot has no model version to read its data from."))),
        signal,
      ),
  });
  if (saved.isError) return <ErrorNotice error={saved.error} title="The app could not load the plot" />;
  if (data.isError) return <ErrorNotice error={data.error} title="The app could not load the plot data" />;
  if (saved.data && !spec) return <ErrorNotice error={new Error("The server returned this saved plot without its spec.")} title="The app could not load the plot" />;
  if (!spec || !data.data) {
    return (
      <p role="status" className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Spinner className="size-3" /> Drawing the plot to export it…
      </p>
    );
  }
  return (
    <PlotFrame
      kind={spec.kind}
      spec={spec.spec as Parameters<typeof PlotFrame>[0]["spec"]}
      datasets={data.data}
      title={plot.title}
      height={280}
      exportName={fileStem(plot.title)}
      toolbar="always"
      onRendered={onRendered}
    />
  );
}

/**
 * Download buttons for PNG, SVG and PDF. A render that takes longer than the wait comes back
 * `done: false` and is polled; the file is checked against its CRC32C before it is saved.
 *
 * When the server refuses Plotly (`MODE_NOT_SUPPORTED`), PNG and SVG are exported in the
 * browser instead: the plot is drawn in the sandbox on the card and the sandbox makes the
 * file, so the click that was refused still ends in a download. Only PDF is turned off (the
 * sandbox makes no PDF). A person who cannot start runs gets the browser export at once.
 */
export function RenderButtons({ plot, plotlyRefusal, onPlotlyRefused }: { plot: SavedPlot; plotlyRefusal: string | null; onPlotlyRefused: (reason: string) => void }) {
  const scope = useProjectScope();
  const ws = useWorkspace();
  const canRender = can(ws.grants, "run", "plot");
  const [busy, setBusy] = useState<Format | null>(null);
  const [error, setError] = useState<unknown>(null);
  const refused = plot.kind === "plotly" ? plotlyRefusal : null;
  const inBrowser = plot.kind === "plotly" && (refused !== null || !canRender);
  // The browser export: `drawn` is the sandbox's export function once the plot is on the card;
  // `wanted` is the format asked for before that, exported as soon as the plot is drawn.
  const [frame, setFrame] = useState(false);
  const drawn = useRef<((format: ExportFormat) => void) | null>(null);
  const wanted = useRef<ExportFormat | null>(null);

  const exportInBrowser = (format: ExportFormat) => {
    if (drawn.current) {
      drawn.current(format);
      return;
    }
    wanted.current = format;
    setFrame(true);
  };
  const onRendered = (exportAs: (format: ExportFormat) => void) => {
    drawn.current = exportAs;
    const format = wanted.current;
    wanted.current = null;
    if (format) exportAs(format);
  };

  const download = async (format: Format) => {
    if (inBrowser && format !== "pdf") {
      exportInBrowser(format);
      return;
    }
    setBusy(format);
    setError(null);
    try {
      let r: PlotRender = await startPlotRender(scope, { saved_plot_id: plot.id, format }, { key: newIdempotencyKey(), waitSeconds: 20 });
      const started = Date.now();
      while (!r.done) {
        if (isTerminal(r.run.state) && r.run.state !== "succeeded") break;
        if (Date.now() - started > RENDER_TIMEOUT_MS) throw new Error("The render takes more time than usual. It continues to run. Open the Runs page to monitor it.");
        await sleep(RENDER_POLL_MS);
        r = await getPlotRender(scope, r.run.id);
      }
      if (r.run.state !== "succeeded") {
        throw new Error(r.run.problem ? `${r.run.problem.title}${r.run.problem.detail ? `: ${r.run.problem.detail}` : ""}` : `The render run ended ${r.run.state}.`);
      }
      const link = r.outputs?.find((o) => o.name.endsWith(`.${format}`)) ?? r.outputs?.[0];
      if (!link) throw new Error("The render finished, but it did not make a file.");
      const bytes = await fetchArtifactBytes(link, { maxBytes: MAX_RENDER_BYTES });
      saveBytes(bytes, `${fileStem(plot.title)}.${format}`, link.content_type ?? "application/octet-stream");
      toast.success("Downloaded", `${plot.title} (${format.toUpperCase()})`);
    } catch (e) {
      if (e instanceof ApiError && e.code === "MODE_NOT_SUPPORTED" && plot.kind === "plotly") {
        onPlotlyRefused(e.problem?.detail ?? "This server does not render Plotly figures.");
        // The click still ends in a file when the browser can make it.
        if (format !== "pdf") exportInBrowser(format);
      } else {
        setError(e);
      }
    } finally {
      setBusy(null);
    }
  };

  const disabled = (f: Format): boolean => {
    if (busy !== null) return true;
    if (inBrowser) return f === "pdf";
    return !canRender;
  };
  const why = (f: Format): string | undefined => {
    if (inBrowser) return f === "pdf" ? (refused ?? "A PDF needs a render run. You need the runner role.") : "Exported in your browser";
    return canRender ? undefined : "A render starts a run. You need the runner role.";
  };

  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={`Download ${plot.title}`}>
          {FORMATS.map((f) => (
            <Button key={f} size="sm" variant="outline" disabled={disabled(f)} onClick={() => void download(f)} aria-label={`Download ${f.toUpperCase()}`} title={why(f)}>
              {busy === f ? <Spinner /> : <Download />} {f.toUpperCase()}
            </Button>
          ))}
        </div>
        {plot.source ? (
          <Button size="sm" variant="ghost" asChild>
            <Link to="/models/$modelId/versions/$version" params={{ modelId: plot.source.model_id, version: String(plot.source.version) }} search={{ tab: "plots" }}>
              <ExternalLink /> Open on the model's Plots tab
            </Link>
          </Button>
        ) : null}
      </div>
      {refused ? (
        <div className="grid gap-0.5 text-xs text-muted-foreground" data-testid="plotly-refused">
          <p>PNG and SVG are exported here, in your browser, from the plot below. This server does not make static files of Plotly plots, so PDF is not available.</p>
          <p>The server's message: {refused}</p>
        </div>
      ) : null}
      {frame ? <BrowserExport plot={plot} onRendered={onRendered} /> : null}
      {error ? <ErrorNotice error={error} title="The app could not render the plot" /> : null}
    </div>
  );
}

// ----------------------------------------------------------------------- embeds

const EMBED_STATUS = { active: "success", expired: "outline", revoked: "danger" } as const;

export function EmbedsTable({ plot }: { plot: SavedPlot }) {
  const ws = useWorkspace();
  const canRevoke = can(ws.grants, "delete", "embed");
  const embeds = usePlotEmbeds(plot.id);
  const revoke = useRevokeEmbed(plot.id);
  const [confirm, setConfirm] = useState<PlotEmbed | null>(null);
  return (
    <QueryView query={embeds}>
      {(page) =>
        page.items.length ? (
          <>
            <Table aria-label={`Embed links of ${plot.title}`}>
              <THead>
                <TR>
                  <TH>Link</TH>
                  <TH>Status</TH>
                  <TH>Expires</TH>
                  <TH>Views</TH>
                  <TH>Sites</TH>
                  <TH>
                    <span className="sr-only">Actions</span>
                  </TH>
                </TR>
              </THead>
              <TBody>
                {page.items.map((e) => (
                  <TR key={e.id} data-status={e.status}>
                    <TD>
                      <span className="font-medium">{e.label ?? "Unnamed link"}</span>
                      <Mono className="block text-muted-foreground">{e.display}</Mono>
                    </TD>
                    <TD>
                      <Badge variant={EMBED_STATUS[e.status]}>{e.status}</Badge>
                    </TD>
                    <TD title={absoluteTime(e.expires_at)}>{e.status === "revoked" ? `revoked ${relativeTime(e.revoked_at)}` : relativeTime(e.expires_at)}</TD>
                    <TD className="tabular">
                      {e.views ?? 0}
                      {e.last_viewed_at ? <span className="block text-xs text-muted-foreground">last {relativeTime(e.last_viewed_at)}</span> : null}
                    </TD>
                    <TD className="text-xs">{e.allowed_origins?.length ? e.allowed_origins.join(", ") : <span className="text-muted-foreground">any site</span>}</TD>
                    <TD className="text-right">
                      {e.status === "active" ? (
                        <Button variant="ghost" size="sm" disabled={!canRevoke} onClick={() => setConfirm(e)} aria-label={`Revoke ${e.label ?? e.display}`}>
                          <Trash2 /> Revoke
                        </Button>
                      ) : null}
                    </TD>
                  </TR>
                ))}
              </TBody>
            </Table>
            {confirm ? (
              <Dialog open onOpenChange={(o) => !o && setConfirm(null)}>
                <DialogContent>
                  <DialogTitle>Revoke “{confirm.label ?? confirm.display}”?</DialogTitle>
                  <DialogDescription>From the next view, all persons with the link see “This link has expired”. You cannot undo this. To share again, create a new link.</DialogDescription>
                  {revoke.isError ? <ErrorNotice error={revoke.error} /> : null}
                  <DialogFooter>
                    <Button variant="ghost" onClick={() => setConfirm(null)}>
                      Keep it
                    </Button>
                    <Button
                      variant="destructive"
                      disabled={revoke.isPending}
                      onClick={() =>
                        revoke.mutate(confirm.id, {
                          onSuccess: () => {
                            toast.success("Link revoked", confirm.label ?? confirm.display);
                            setConfirm(null);
                          },
                        })
                      }
                    >
                      <Trash2 /> Revoke link
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>
            ) : null}
          </>
        ) : (
          <p className="text-sm text-muted-foreground">This plot has no links.</p>
        )
      }
    </QueryView>
  );
}

export function CreateEmbedDialog({ plot, onClose, onCreated }: { plot: SavedPlot; onClose: () => void; onCreated: (c: PlotEmbedCreated) => void }) {
  const create = useCreateEmbed(plot.id);
  const [label, setLabel] = useState("");
  const [days, setDays] = useState<number>(30);
  const [origins, setOrigins] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const parsed = parseAllowedOrigins(origins);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (parsed.error) return;
    create.mutate({ expires_in_days: days, allowed_origins: parsed.origins, ...(label.trim() ? { label: label.trim() } : {}) }, { onSuccess: onCreated });
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent wide>
        <DialogTitle>Share “{plot.title}” by link</DialogTitle>
        <DialogDescription>All persons with the link can see this plot until it expires or you revoke it. They can only read it, and they do not sign in. Paste the link into a BI tool or Notion. Slack shows only a link card. Post the PNG in Slack.</DialogDescription>
        <form className="grid gap-5" onSubmit={submit} noValidate>
          <div className="grid gap-4 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
            <Field label="Label (optional)" htmlFor="emb-label" hint="Type the name of the person or group that gets the link. Only you can see the label.">
              <Input id="emb-label" autoFocus maxLength={200} placeholder="Q4 board deck" value={label} onChange={(e) => setLabel(e.target.value)} />
            </Field>
            <Field label="Expires after" htmlFor="emb-exp">
              <NativeSelect id="emb-exp" value={days} onChange={(e) => setDays(Number(e.target.value))}>
                {EXPIRY_DAYS.map((d) => (
                  <option key={d} value={d}>
                    {d} days{d === 30 ? " (default)" : ""}
                  </option>
                ))}
              </NativeSelect>
            </Field>
          </div>
          <Field
            label="Sites that can frame it (optional)"
            htmlFor="emb-origins"
            error={submitted ? parsed.error : null}
            hint="Type https origins, one on each line, for example https://acme.notion.site. The maximum is 10. If you type no origins, all sites can frame the link."
          >
            <Textarea id="emb-origins" className="min-h-16 font-mono text-xs" value={origins} onChange={(e) => setOrigins(e.target.value)} />
          </Field>
          {create.isError ? <ErrorNotice error={create.error} title="The link was not created" /> : null}
          <DialogFooter>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? <Spinner /> : <Link2 />} Create link
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function EmbedCreatedDialog({ created, title, onClose }: { created: PlotEmbedCreated; title: string; onClose: () => void }) {
  return (
    <ShownOnceDialog
      title="Copy the link now"
      description={
        <>
          The app shows the link only one time, because it contains its own token. It works until {absoluteTime(created.embed.expires_at)}
          {created.embed.allowed_origins?.length ? `, framed only by ${created.embed.allowed_origins.join(", ")}` : ""}.
        </>
      }
      label="Embed link"
      value={created.url}
      copyLabel="Copy embed link"
      acknowledge="I have copied the link"
      onClose={onClose}
    >
      <div className="grid gap-2">
        <p className="text-sm font-medium">Embed code</p>
        <CodeBlock code={iframeSnippet(created.url, title)} label="Embed code" language="html" wrap />
        <a href={created.url} target="_blank" rel="noopener noreferrer" className="link inline-flex items-center gap-1 text-sm">
          <ExternalLink className="size-3.5" /> Open the link in a new tab
        </a>
      </div>
    </ShownOnceDialog>
  );
}

// ----------------------------------------------------------------------- save a model plot

export interface ModelPlotPick {
  model?: string | undefined;
  version?: number | undefined;
  plot?: string | undefined;
}

/** Save a model version's plot under a name (and optionally go straight on to its link). */
export function SavePlotDialog({ initial, onClose, onSaved }: { initial?: ModelPlotPick; onClose: () => void; onSaved: (plot: SavedPlot, share: boolean) => void }) {
  const models = useModels();
  const [modelId, setModelId] = useState(initial?.model ?? "");
  const model = modelId || models.data?.items[0]?.id || "";
  const versions = useModelVersions(model || undefined);
  const [version, setVersion] = useState<number | null>(initial?.version ?? null);
  const latest = versions.data?.items.reduce((m, v) => Math.max(m, v.version), 0) || 0;
  const v = version ?? latest;
  const plots = usePlots(model, v);
  const [plotId, setPlotId] = useState(initial?.plot ?? "");
  const items = model && v ? (plots.data?.items ?? []) : [];
  const chosen = items.find((p) => p.id === plotId) ?? items[0];
  const [title, setTitle] = useState("");
  const [share, setShare] = useState(Boolean(initial?.plot));
  const create = useCreateSavedPlot();
  const effectiveTitle = title.trim() || (chosen ? `${chosen.title} (v${v})` : "");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!chosen || !model || !v) return;
    create.mutate({ title: effectiveTitle.slice(0, 300), source: { model_id: model, version: v, plot_id: chosen.id } }, { onSuccess: (saved) => onSaved(saved, share) });
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent wide>
        <DialogTitle>Save a model plot</DialogTitle>
        <DialogDescription>The saved plot always points to this model version. A link to the plot does not change when you fit the model again.</DialogDescription>
        <form className="grid gap-4" onSubmit={submit} noValidate>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Model" htmlFor="sp-model">
              <NativeSelect
                id="sp-model"
                value={model}
                onChange={(e) => {
                  setModelId(e.target.value);
                  setVersion(null);
                  setPlotId("");
                }}
              >
                {models.data?.items.length ? null : <option value="">No models yet</option>}
                {models.data?.items.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Version" htmlFor="sp-version">
              <NativeSelect
                id="sp-version"
                value={v || ""}
                onChange={(e) => {
                  setVersion(Number(e.target.value));
                  setPlotId("");
                }}
              >
                {versions.data?.items.map((x) => (
                  <option key={x.id} value={x.version}>
                    v{x.version}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Plot" htmlFor="sp-plot">
              <NativeSelect id="sp-plot" value={chosen?.id ?? ""} onChange={(e) => setPlotId(e.target.value)} disabled={!items.length}>
                {items.length ? null : <option value="">{plots.isPending ? "Loading…" : "No plots"}</option>}
                {items.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title}
                  </option>
                ))}
              </NativeSelect>
            </Field>
          </div>
          <Field label="Title" htmlFor="sp-title" hint="The title shows above the plot in all locations where you share it.">
            <Input id="sp-title" maxLength={300} placeholder={effectiveTitle || "Response curves for the board"} value={title} onChange={(e) => setTitle(e.target.value)} />
          </Field>
          {chosen && !chosen.recipe ? <p className="text-xs text-warning">{NOT_EMBEDDABLE}</p> : null}
          <label className="flex items-center gap-2 text-sm">
            <Checkbox checked={share} disabled={Boolean(chosen && !chosen.recipe)} onCheckedChange={(x) => setShare(x === true)} />
            Create a share link next
          </label>
          {create.isError ? <ErrorNotice error={create.error} title="The plot was not saved" /> : null}
          <DialogFooter>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!chosen || create.isPending}>
              {create.isPending ? <Spinner /> : <Plus />} Save plot
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// ----------------------------------------------------------------------- section

/** A model's name from the project's models (its id while unknown, e.g. a deleted model). */
function ModelName({ id }: { id: string }) {
  const models = useModels();
  const name = models.data?.items.find((m) => m.id === id)?.name;
  return name ? (
    <span title={id} className="font-medium">
      {name}
    </span>
  ) : (
    <Mono>{id}</Mono>
  );
}

function SavedPlotCard({ plot, plotlyRefusal, onPlotlyRefused }: { plot: SavedPlot; plotlyRefusal: string | null; onPlotlyRefused: (r: string) => void }) {
  const ws = useWorkspace();
  const canEmbed = can(ws.grants, "create", "embed");
  const canDelete = can(ws.grants, "delete", "plot");
  const del = useDeleteSavedPlot();
  const [sharing, setSharing] = useState(false);
  const [created, setCreated] = useState<PlotEmbedCreated | null>(null);
  const [deleting, setDeleting] = useState(false);
  return (
    <Card data-testid="saved-plot" className="min-w-0">
      <CardHeader className="flex-wrap">
        <div className="min-w-0">
          <CardTitle>{plot.title}</CardTitle>
          <CardDescription className="break-all">
            {plot.source ? (
              <>
                <Mono>{plot.source.plot_id}</Mono> of <ModelName id={plot.source.model_id} /> v{plot.source.version}
              </>
            ) : (
              "Written by hand"
            )}{" "}
            · saved {relativeTime(plot.created_at)}
          </CardDescription>
        </div>
        <div className="flex flex-wrap gap-1">
          <Badge variant="outline">{plot.kind}</Badge>
          <Badge variant={plot.provenance === "recipe" ? "secondary" : "warning"} title={plot.recipe ?? undefined}>
            {plot.provenance === "recipe" ? "platform recipe" : plot.provenance === "plugin" ? "plugin plot" : "hand-written"}
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="grid gap-4">
        <div className="grid gap-1">
          <p className="text-xs font-medium text-muted-foreground">Download</p>
          <RenderButtons plot={plot} plotlyRefusal={plotlyRefusal} onPlotlyRefused={onPlotlyRefused} />
        </div>
        <div className="grid gap-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs font-medium text-muted-foreground">Share links</p>
            <div className="flex gap-1">
              <Button size="sm" variant="outline" disabled={!plot.embeddable || !canEmbed} title={plot.embeddable ? undefined : NOT_EMBEDDABLE} onClick={() => setSharing(true)}>
                <Share2 /> Create link
              </Button>
              <Button size="sm" variant="ghost" disabled={!canDelete} onClick={() => setDeleting(true)} aria-label={`Delete ${plot.title}`}>
                <Trash2 />
              </Button>
            </div>
          </div>
          {plot.embeddable ? <EmbedsTable plot={plot} /> : <p className="text-xs text-muted-foreground">{NOT_EMBEDDABLE}</p>}
        </div>
      </CardContent>
      {sharing ? (
        <CreateEmbedDialog
          plot={plot}
          onClose={() => setSharing(false)}
          onCreated={(c) => {
            setSharing(false);
            setCreated(c);
          }}
        />
      ) : null}
      {created ? <EmbedCreatedDialog created={created} title={plot.title} onClose={() => setCreated(null)} /> : null}
      {deleting ? (
        <Dialog open onOpenChange={(o) => !o && setDeleting(false)}>
          <DialogContent>
            <DialogTitle>Delete “{plot.title}”?</DialogTitle>
            <DialogDescription>Its share links do not work after this. The app keeps the model version and its plots.</DialogDescription>
            {del.isError ? <ErrorNotice error={del.error} /> : null}
            <DialogFooter>
              <Button variant="ghost" onClick={() => setDeleting(false)}>
                Keep it
              </Button>
              <Button
                variant="destructive"
                disabled={del.isPending}
                onClick={() =>
                  del.mutate(plot.id, {
                    onSuccess: () => toast.success("Plot deleted", plot.title),
                    onError: (e) => toast.error("The plot was not deleted", errorMessage(e)),
                  })
                }
              >
                <Trash2 /> Delete plot
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      ) : null}
    </Card>
  );
}

export function SharingSection({ initial, onConsumeInitial }: { initial?: ModelPlotPick | undefined; onConsumeInitial?: () => void }) {
  const ws = useWorkspace();
  const canSave = can(ws.grants, "create", "plot");
  const saved = useSavedPlots();
  const [saving, setSaving] = useState(Boolean(initial?.plot));
  const [shareNext, setShareNext] = useState<SavedPlot | null>(null);
  const [created, setCreated] = useState<{ c: PlotEmbedCreated; title: string } | null>(null);
  const [plotlyRefusal, setPlotlyRefusal] = useState<string | null>(null);
  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <p className="max-w-[68ch] text-muted-foreground">
          Save the plots for your reports. You can download them for slides as PNG, SVG or PDF (the sandbox renders them). You can also share them with a read-only link that expires.
        </p>
        <Button onClick={() => setSaving(true)} disabled={!canSave}>
          <Plus /> Save a model plot
        </Button>
      </div>
      <QueryView query={saved}>
        {(page) =>
          page.items.length ? (
            <div className="grid gap-4">
              {page.items.map((p) => (
                <SavedPlotCard key={p.id} plot={p} plotlyRefusal={plotlyRefusal} onPlotlyRefused={setPlotlyRefusal} />
              ))}
            </div>
          ) : (
            <EmptyState icon={<BarChart3 />} title="This project has no saved plots" action={canSave ? <Button onClick={() => setSaving(true)}>Save a model plot</Button> : null}>
              Save a plot from a fitted model. Then you can download it or share it by link.
            </EmptyState>
          )
        }
      </QueryView>
      {saving ? (
        <SavePlotDialog
          {...(initial ? { initial } : {})}
          onClose={() => {
            setSaving(false);
            onConsumeInitial?.();
          }}
          onSaved={(plot, share) => {
            setSaving(false);
            onConsumeInitial?.();
            toast.success("Plot saved", plot.title);
            if (share && plot.embeddable) setShareNext(plot);
          }}
        />
      ) : null}
      {shareNext ? (
        <CreateEmbedDialog
          plot={shareNext}
          onClose={() => setShareNext(null)}
          onCreated={(c) => {
            setCreated({ c, title: shareNext.title });
            setShareNext(null);
          }}
        />
      ) : null}
      {created ? <EmbedCreatedDialog created={created.c} title={created.title} onClose={() => setCreated(null)} /> : null}
    </div>
  );
}
