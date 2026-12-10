import { describe, expect, it } from "vitest";
import { vendorChunk } from "../../vite.config";

const nm = (path: string) => `/repo/frontend/node_modules/${path}`;

describe("vendorChunk", () => {
  it.each([
    [nm("maplibre-gl/dist/maplibre-gl.mjs"), "vendor-maplibre"],
    [nm("pmtiles/dist/esm/index.js"), "vendor-maplibre"],
    [nm("protomaps-themes-base/dist/index.js"), "vendor-maplibre"],
    [nm("@deck.gl/core/dist/index.js"), "vendor-deckgl"],
    [nm("@luma.gl/webgl/dist/index.js"), "vendor-deckgl"],
    [nm("mjolnir.js/dist/esm/index.js"), "vendor-deckgl"],
    [nm("react-dom/cjs/react-dom.production.min.js"), "vendor-react"],
    [nm("@tanstack/query-core/build/modern/index.js"), "vendor-react"],
    ["\0commonjsHelpers.js", "vendor-react"],
  ])("puts %s in %s", (id, chunk) => {
    expect(vendorChunk(id)).toBe(chunk);
  });

  it("leaves Cytoscape to the lazy topology graph chunk", () => {
    expect(vendorChunk(nm("cytoscape/dist/cytoscape.esm.mjs"))).toBeUndefined();
  });

  it("does not match a package whose name only starts like a vendor", () => {
    expect(vendorChunk(nm("react-is/index.js"))).toBeUndefined();
    expect(vendorChunk(nm("maplibre-gl-extra/index.js"))).toBeUndefined();
  });

  it("leaves app code to Rollup", () => {
    expect(vendorChunk("/repo/frontend/src/components/MapView.tsx")).toBeUndefined();
  });
});
