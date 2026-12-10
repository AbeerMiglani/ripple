import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import path from "path";

// Where the dev server proxies /api to. Defaults to the host-based workflow
// (`npm run dev` alongside `docker compose up`); the containerised demo sets
// VITE_API_TARGET=http://backend:8000 so the proxy reaches the Compose service.
const apiTarget = process.env.VITE_API_TARGET ?? "http://localhost:8000";
const wsTarget = apiTarget.replace(/^http/, "ws");

/**
 * The vendor chunk a module goes into, or undefined to let Rollup decide.
 *
 * Without this, MapLibre, deck.gl and React went into one 2.1 MB chunk with the
 * app code, so every deploy made each user download all of it again. Separate
 * vendor chunks keep their hashed names (and the browser cache) until the
 * libraries change, and the browser downloads them in parallel. Cytoscape is
 * left out on purpose: only the lazy topology graph uses it, so it must stay in
 * that chunk and not load with the page.
 */
const VENDOR_CHUNKS: Array<[string, RegExp]> = [
  ["vendor-maplibre", /\/node_modules\/(maplibre-gl|pmtiles|protomaps-themes-base|@mapbox\/[^/]+)\//],
  ["vendor-deckgl", /\/node_modules\/(@deck\.gl|@luma\.gl|@loaders\.gl|@math\.gl|@probe\.gl)\/|\/node_modules\/(mjolnir\.js|gl-matrix|fflate|hammerjs)\//],
  ["vendor-react", /\/node_modules\/(react|react-dom|scheduler|@tanstack\/[^/]+|zustand|use-sync-external-store)\//],
];

export function vendorChunk(id: string): string | undefined {
  // Rollup's CommonJS helpers serve React (published as CommonJS). In the app
  // chunk they would make vendor-react import the app chunk and back.
  if (id.includes("commonjsHelpers")) return "vendor-react";
  return VENDOR_CHUNKS.find(([, pattern]) => pattern.test(id))?.[0];
}

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: { manualChunks: vendorChunk },
    },
    // maplibre-gl is one prebuilt file of about 1 MB that cannot be split
    // further. A limit just above it keeps the warning for a chunk that grows
    // past the largest vendor chunk, in place of a warning on every build.
    chunkSizeWarningLimit: 1_100,
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "src"),
    },
  },
  worker: {
    // MapLibre starts its worker as an ES module (see MapView.tsx).
    format: "es",
  },
  optimizeDeps: {
    // maplibre-gl ships a separate worker bundle that it loads at runtime via
    // `new URL(..., import.meta.url)`. Vite's dep pre-bundler only sees the
    // main entry point, rewrites its import.meta.url, and never copies the
    // sibling worker file alongside it -- so the worker 404s in dev (fine in
    // `vite build`, which bundles it correctly). Excluding it makes Vite serve
    // the package straight from node_modules, where the relative path holds.
    exclude: ["maplibre-gl"],
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/api/ws": {
        target: wsTarget,
        ws: true,
      },
    },
  },
  test: {
    // Pure-logic coverage only (stores, derivations) — no jsdom/RTL yet, so
    // the default "node" environment is enough and keeps this fast.
    include: ["src/**/*.test.ts"],
  },
});
