import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchNetworkTopology } from "./hooks";

afterEach(() => vi.unstubAllGlobals());

/**
 * A fake of GET /api/networks/{id}/nodes and /edges that pages the way
 * app/api/networks.py does, with the same default page sizes.
 */
function fakeNetworkApi(nodeCount: number, edgeCount: number) {
  const nodes = Array.from({ length: nodeCount }, (_, i) => ({ id: `n${i}` }));
  const edges = Array.from({ length: edgeCount }, (_, i) => ({ id: `e${i}` }));
  const fetchMock = vi.fn(async (url: string) => {
    const u = new URL(url, "http://test");
    const isNodes = u.pathname.endsWith("/nodes");
    const rows = isNodes ? nodes : edges;
    const limit = Number(u.searchParams.get("limit") ?? (isNodes ? 5_000 : 10_000));
    const offset = Number(u.searchParams.get("offset") ?? 0);
    const page = rows.slice(offset, offset + limit);
    return new Response(JSON.stringify(page), {
      status: 200,
      headers: {
        "X-Total-Count": String(rows.length),
        "X-Has-More": offset + page.length < rows.length ? "true" : "false",
      },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("fetchNetworkTopology (regression)", () => {
  it("loads a network larger than one page of assets and links", async () => {
    const fetchMock = fakeNetworkApi(12_345, 23_456);
    const { nodes, edges } = await fetchNetworkTopology("net-1");
    // The first page alone would give 5000 assets and 10000 links.
    expect(nodes).toHaveLength(12_345);
    expect(edges).toHaveLength(23_456);
    expect(new Set(nodes.map((n) => n.id)).size).toBe(12_345);
    expect(nodes[12_344].id).toBe("n12344");
    expect(edges[23_455].id).toBe("e23455");
    expect(fetchMock).toHaveBeenCalledTimes(3 + 3);
  });

  it("makes one request each for a network that fits in one page", async () => {
    const fetchMock = fakeNetworkApi(40, 60);
    const { nodes, edges } = await fetchNetworkTopology("net-1");
    expect(nodes).toHaveLength(40);
    expect(edges).toHaveLength(60);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
