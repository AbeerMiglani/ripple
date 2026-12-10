import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiFetch, apiFetchAllPages, errorDetail, isNotFound, readErrorMessage, recordExists } from "./client";

describe("errorDetail", () => {
  it("returns a plain string detail", () => {
    expect(errorDetail({ detail: "Network not found" })).toBe("Network not found");
  });

  it("flattens FastAPI validation issues instead of printing [object Object]", () => {
    const body = {
      detail: [
        { loc: ["body", "initial_failures"], msg: "List should have at least 1 item", type: "too_short" },
        { loc: ["body", "modifications", 0, "node_id"], msg: "Input should be a valid UUID" },
      ],
    };
    expect(errorDetail(body)).toBe(
      "initial_failures: List should have at least 1 item; modifications.0.node_id: Input should be a valid UUID"
    );
  });

  it("returns null when there is nothing readable", () => {
    expect(errorDetail(null)).toBeNull();
    expect(errorDetail("oops")).toBeNull();
    expect(errorDetail({ detail: "   " })).toBeNull();
    expect(errorDetail({ detail: [{ nope: true }] })).toBeNull();
    expect(errorDetail({ detail: { status: "degraded" } })).toBeNull();
  });
});

describe("readErrorMessage", () => {
  it("prefers the server's reason", async () => {
    const res = new Response(JSON.stringify({ detail: "Rate limit exceeded" }), { status: 429 });
    expect(await readErrorMessage(res, "Failed")).toBe("Rate limit exceeded");
  });

  it("survives a non-JSON body from a proxy", async () => {
    const res = new Response("<html>Bad Gateway</html>", { status: 502 });
    expect(await readErrorMessage(res, "Failed to start simulation")).toBe(
      "Failed to start simulation (HTTP 502)"
    );
  });

  it("survives an empty body", async () => {
    const res = new Response(null, { status: 503 });
    expect(await readErrorMessage(res, "Failed")).toBe("Failed (HTTP 503)");
  });
});

afterEach(() => vi.unstubAllGlobals());

const respond = (status: number, body: unknown = {}) =>
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status })));

describe("API errors", () => {
  it("carry the HTTP status, so a 404 can be told apart", async () => {
    respond(404, { detail: "Simulation not found" });
    const err = await apiFetch("/api/simulations/x", "Failed").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(404);
    expect((err as ApiError).message).toBe("Simulation not found");
    expect(isNotFound(err)).toBe(true);
  });

  it("does not treat other failures as not found", async () => {
    respond(500);
    const err = await apiFetch("/api/simulations/x", "Failed").catch((e: unknown) => e);
    expect(isNotFound(err)).toBe(false);
    expect(isNotFound(new Error("network down"))).toBe(false);
  });
});

describe("recordExists", () => {
  it("is false only on a 404", async () => {
    respond(404);
    expect(await recordExists("/api/scenarios/x")).toBe(false);
    respond(200);
    expect(await recordExists("/api/scenarios/x")).toBe(true);
    respond(503);
    expect(await recordExists("/api/scenarios/x")).toBe(true);
  });

  it("assumes the record exists when the request itself fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("offline"))));
    expect(await recordExists("/api/scenarios/x")).toBe(true);
  });
});

/** A fake API that pages `rows` the way app/api/networks.py does. */
function pagedServer(rows: number[], options: { headers?: boolean } = {}) {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      calls.push(url);
      const q = new URL(url, "http://test").searchParams;
      const limit = Number(q.get("limit"));
      const offset = Number(q.get("offset"));
      const page = rows.slice(offset, offset + limit);
      const headers: Record<string, string> =
        options.headers === false
          ? {}
          : { "X-Total-Count": String(rows.length), "X-Has-More": offset + page.length < rows.length ? "true" : "false" };
      return new Response(JSON.stringify(page), { status: 200, headers });
    })
  );
  return calls;
}

describe("apiFetchAllPages (regression: topology above one page)", () => {
  const rows = Array.from({ length: 12 }, (_, i) => i);

  it("reads every page, not only the first", async () => {
    const calls = pagedServer(rows);
    expect(await apiFetchAllPages<number>("/api/networks/n/nodes", "Failed", 5)).toEqual(rows);
    expect(calls).toEqual([
      "/api/networks/n/nodes?limit=5&offset=0",
      "/api/networks/n/nodes?limit=5&offset=5",
      "/api/networks/n/nodes?limit=5&offset=10",
    ]);
  });

  it("makes one request when everything fits in one page", async () => {
    const calls = pagedServer(rows);
    expect(await apiFetchAllPages<number>("/api/networks/n/nodes", "Failed", 50)).toEqual(rows);
    expect(calls).toHaveLength(1);
  });

  it("keeps query parameters that are already in the URL", async () => {
    const calls = pagedServer(rows);
    await apiFetchAllPages<number>("/api/x?metric=pagerank", "Failed", 50);
    expect(calls).toEqual(["/api/x?metric=pagerank&limit=50&offset=0"]);
  });

  it("stops after one page when the server sends no paging headers", async () => {
    const calls = pagedServer(rows, { headers: false });
    expect(await apiFetchAllPages<number>("/api/x", "Failed", 5)).toEqual([0, 1, 2, 3, 4]);
    expect(calls).toHaveLength(1);
  });

  it("stops at an empty page even if the server says there is more", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("[]", { status: 200, headers: { "X-Has-More": "true" } }))
    );
    expect(await apiFetchAllPages<number>("/api/x", "Failed", 5)).toEqual([]);
  });

  it("fails, and does not loop forever, when every page says there is more", async () => {
    // A cache that ignores the query string sends the same page for every offset.
    const fetchMock = vi.fn(
      async () => new Response("[1,2]", { status: 200, headers: { "X-Has-More": "true" } })
    );
    vi.stubGlobal("fetch", fetchMock);
    await expect(apiFetchAllPages<number>("/api/x", "Failed to fetch", 2, 4)).rejects.toThrow(
      "Failed to fetch: the server sent more than 4 pages"
    );
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("raises the server's error for a failed page", async () => {
    let n = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        n++ === 0
          ? new Response("[1,2]", { status: 200, headers: { "X-Has-More": "true" } })
          : new Response(JSON.stringify({ detail: "Rate limit exceeded" }), { status: 429 })
      )
    );
    const err = await apiFetchAllPages<number>("/api/x", "Failed", 2).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(429);
    expect((err as ApiError).message).toBe("Rate limit exceeded");
  });
});
