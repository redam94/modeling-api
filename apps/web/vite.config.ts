/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin } from "vite";

import { bundleBudget, CHAT_PANEL_ONLY, MOTION_PATTERNS, SIGNED_IN_ONLY } from "./bundle-budget";
import { canonicalHost } from "./canonical-host";
import { buildAppCsp, type AppCspOptions } from "./csp";
import { DEV_PREBUNDLE } from "./dev-prebundle";

const HOST = "127.0.0.1";
const PORT = 5173;

const PNPM = String.raw`node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?`;
const pkg = (names: string) => new RegExp(`${PNPM}(?:${names})\\/`);

// v0.18 (plan D27, I-8): `MOTION_PATTERNS` (the animation library and lib/motion.tsx) stay out
// of the entry; `SIGNED_IN_ONLY` (those plus the onboarding, library and extension features,
// the interactive controls and the illustrations) stay out of share links and the portal.

/** What no lazy signed-in chunk may pull in statically (they have their own lazy chunks). */
const HEAVY = [pkg("monaco-editor|monaco-yaml"), pkg("apache-arrow"), pkg("@xyflow")];

/**
 * v0.16: what a share link (`/s#…`) and the client portal download. Each budget covers the lazy
 * chunk and everything it imports statically (the entry included), and lists what must never be
 * in that closure: the expert app's router, tables, editors, Arrow and the workflow canvas, and
 * the signed-in session middleware (share links send no cookie, CSRF or project header).
 */
/**
 * v0.21: the generated art of signed-in pages (the empty-state glyphs, Start here, not found).
 * A share link and the client portal show the mark only (`components/brand/logo.tsx`).
 */
const SIGNED_IN_ART = [/\/src\/components\/brand\/empty-art\.tsx$/, /\/src\/assets\/brand\/(?:empty-|start-here|not-found)/];

const SHARE_FORBIDDEN = [
  pkg("@tanstack\\/react-router"),
  pkg("@tanstack\\/react-table"),
  /\/src\/api\/queries\.ts$/,
  /\/src\/api\/client\.ts$/,
  /\/src\/components\/shell\//,
  pkg("monaco-editor|monaco-yaml"),
  pkg("apache-arrow"),
  pkg("@xyflow"),
  ...SIGNED_IN_ART,
  ...SIGNED_IN_ONLY,
];

/** v0.20: what the share link and the portal may load only with the lazy chat panel. */
const SHARE_STATIC_FORBIDDEN = [...SHARE_FORBIDDEN, ...CHAT_PANEL_ONLY];

/**
 * What every page may download before first paint: the entry chunk and its static imports.
 * Monaco, monaco-yaml and Arrow load only on the pages that use them (lazy routes + import()).
 * The entry only picks the surface (share link, public pages, signed-in app) and loads it lazily.
 */
const ENTRY_BUDGET = {
  maxEntryBytes: 640 * 1024,
  // M3.5: React Flow (the workflow canvas) loads only with the workflow editor and run graph.
  // v0.18 (critic, D27): the animation library is in lazy signed-in chunks only.
  forbidden: [/node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?(?:monaco-editor|monaco-yaml|apache-arrow|@xyflow)\//, ...MOTION_PATTERNS, ...CHAT_PANEL_ONLY],
  chunkBudgets: [
    // The readout page, the dashboards client and the shared radix/tailwind-merge chunk; 263 KiB at v0.16.
    // v0.20 (plan D22): 288 → 292 KiB, the one deliberate change, for the chat launcher, the share
    // chat transport and the lazy import of the panel (the chunk had ≈ 380 B free at v0.19).
    { match: /(?:^|\/)share-app-[^/]*\.js$/, maxBytes: 292 * 1024, forbidden: SHARE_STATIC_FORBIDDEN },
    // The portal brings its own small router; it loads from the workspace gate, which already
    // holds the session client and `api/queries.ts` (so neither is forbidden here).
    {
      match: /(?:^|\/)client-app-[^/]*\.js$/,
      maxBytes: 260 * 1024,
      forbidden: [pkg("@tanstack\\/react-table"), /\/src\/components\/shell\//, pkg("monaco-editor|monaco-yaml"), pkg("apache-arrow"), pkg("@xyflow"), ...SIGNED_IN_ART, ...SIGNED_IN_ONLY, ...CHAT_PANEL_ONLY],
    },
    // v0.20 (plan D21): "Ask about your dashboard", one lazy chunk for the readout route, the
    // portal and share links, so it has the share link's forbidden list (no session client, no
    // app queries).
    {
      match: /(?:^|\/)chat-panel-[^/]*\.js$/,
      maxBytes: 40 * 1024,
      forbidden: SHARE_FORBIDDEN,
      requiredWhen: /\/src\/features\/dashboards\/chat\/chat-panel\.tsx$/,
    },
    // v0.17: the lazy parts of the layout 2 readout (plan D18): the heavy panels and the
    // results of the inputs, then each input section with what it adds (the shared charts
    // included). Share links load them too, so they have the share link's forbidden list.
    { match: /(?:^|\/)readout-extra-[^/]*\.js$/, maxBytes: 48 * 1024, forbidden: SHARE_FORBIDDEN },
    { match: /(?:^|\/)try-a-case-[^/]*\.js$/, maxBytes: 48 * 1024, forbidden: SHARE_FORBIDDEN },
    { match: /(?:^|\/)check-accuracy-[^/]*\.js$/, maxBytes: 48 * 1024, forbidden: SHARE_FORBIDDEN },
    { match: /(?:^|\/)score-file-[^/]*\.js$/, maxBytes: 48 * 1024, forbidden: SHARE_FORBIDDEN },
    // v0.18 (I-8): the lazy signed-in chunks. Each budget applies once its module is in the
    // build (a feature mounted later in the wave); from then on the chunk must exist under
    // its name, so the module cannot slip into the entry. Motion lives in the tour host.
    { match: /(?:^|\/)tour-host-[^/]*\.js$/, maxBytes: 48 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/features\/onboarding\/tour-host\.tsx$/ },
    {
      match: /(?:^|\/)(?:start-here|checklist)-[^/]*\.js$/,
      maxBytes: 48 * 1024,
      forbidden: HEAVY,
      requiredWhen: /\/src\/features\/onboarding\/(?:start-here|checklist)\.tsx$/,
    },
    // 72 KiB in the plan; 84 KiB after the Catalog mount (demo grid 40 KiB + sliders 14 KiB), E1.
    { match: /(?:^|\/)playground-[^/]*\.js$/, maxBytes: 84 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/features\/onboarding\/playground\.tsx$/ },
    {
      match: /(?:^|\/)recipe-playground-[^/]*\.js$/,
      // 32 KiB in the plan; 36 KiB since v0.23: the shared settings form reads fixed-length
      // arrays (measured 33,540 B with the form's tuple fields).
      maxBytes: 36 * 1024,
      // plot-data (Arrow) comes with the Catalog page that opens the playground (usePlotExample).
      forbidden: [pkg("monaco-editor|monaco-yaml"), pkg("@xyflow")],
      requiredWhen: /\/src\/features\/plots\/recipe-playground\.tsx$/,
    },
    // v0.21: the global search loads its remote result groups and the docs index only when
    // the overlay opens (5 KiB and 67 KiB at v0.21). Neither may slip into the entry.
    { match: /(?:^|\/)remote-sources-[^/]*\.js$/, maxBytes: 16 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/features\/search\/remote-sources\.tsx$/ },
    // v0.23: the watcher that tells the user a run finished loads after the shell (7.7 KiB).
    { match: /(?:^|\/)run-watcher-[^/]*\.js$/, maxBytes: 16 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/features\/notifications\/run-watcher\.tsx$/ },
    // v0.23: the export dialog loads on the first click of "Export report"; the templates page
    // is its own route chunk. The dialog's own chunk is 11 KiB. Its measured addition is 258,123 B
    // because the small button chunk that loads it shares almost nothing with it, so the shared
    // app chunks every signed-in page already has (common 64 KiB, client 39 KiB, logo 23 KiB and
    // the vendor chunks behind them) are counted. The forbidden list is what guards this chunk;
    // the Plotly picture renderer (plot host, plot data) stays behind its own import().
    { match: /(?:^|\/)export-dialog-[^/]*\.js$/, maxBytes: 288 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/features\/reports\/export-dialog\.tsx$/ },
    { match: /(?:^|\/)report-templates-[^/]*\.js$/, maxBytes: 32 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/routes\/report-templates\.tsx$/ },
    // v0.24: the key card and the project's data level load when the settings page shows them.
    { match: /(?:^|\/)assistant-settings-[^/]*\.js$/, maxBytes: 16 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/features\/assistant\/assistant-settings\.tsx$/ },
    // v0.24: the assistant's panel loads when a person opens it. Its own chunk is 44,591 B. Its
    // measured addition is 129,213 B, because the small launcher that loads it shares little
    // with it, so shared app chunks that a signed-in page already has are counted (as for the
    // export dialog above). The forbidden list is what guards this chunk.
    { match: /(?:^|\/)assistant-panel-[^/]*\.js$/, maxBytes: 160 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/features\/assistant\/assistant-panel\.tsx$/ },
    { match: /(?:^|\/)docs-index\.gen-[^/]*\.js$/, maxBytes: 120 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/features\/search\/docs-index\.gen\.json$/ },
    // Make your own: Monaco stays its own lazy chunk (the YAML tab loads it with import()).
    { match: /(?:^|\/)library-[^/]*\.js$/, maxBytes: 160 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/routes\/library\.tsx$/ },
    // v0.19 (D20, I-8): uploaded code (upload, plugin, version and review pages). Recipe examples
    // draw through the plot sandbox from their own lazy chunk (plot data brings Arrow).
    { match: /(?:^|\/)plugins-[^/]*\.js$/, maxBytes: 96 * 1024, forbidden: HEAVY, requiredWhen: /\/src\/routes\/plugins\.tsx$/ },
  ],
};

function cspMeta(opts: AppCspOptions): Plugin {
  return {
      name: "mapi-app-csp",
      apply: "build",
      transformIndexHtml() {
        return [{ tag: "meta", attrs: { "http-equiv": "Content-Security-Policy", content: buildAppCsp(opts) }, injectTo: "head-prepend" }];
      },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  const csp: AppCspOptions = {
    apiBase: env.VITE_API_BASE || "http://127.0.0.1:8000",
    ...(env.VITE_AUTH_BASE ? { authBase: env.VITE_AUTH_BASE } : {}),
    plotsOrigin: env.VITE_PLOTS_ORIGIN || "http://127.0.0.1:5174",
    storageOrigins: (env.VITE_STORAGE_ORIGINS || "http://127.0.0.1:4443").split(",").map((s) => s.trim()).filter(Boolean),
  };
  const headers = {
    "Content-Security-Policy": buildAppCsp({ ...csp, header: true }),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
  };
  return {
    plugins: [react(), tailwindcss(), canonicalHost(HOST), cspMeta(csp), bundleBudget(ENTRY_BUDGET)],
    resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } },
    // `--mode mock` serves the MSW service worker (mock-public/) and enables the mocks;
    // production builds never contain it.
    publicDir: mode === "mock" ? "mock-public" : "public",
    server: { host: HOST, port: PORT, strictPort: true },
    optimizeDeps: { include: [...DEV_PREBUNDLE] },
    preview: { host: HOST, port: PORT, strictPort: true, headers },
    build: {
      target: "es2022",
      sourcemap: false,
      chunkSizeWarningLimit: 4096,
    },
    worker: { format: "es" },
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      include: ["src/**/*.test.{ts,tsx}"],
      css: false,
      restoreMocks: true,
    },
  };
});
