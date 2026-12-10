/**
 * The one place the frontend turns an HTTP response into data or an error.
 *
 * Failed requests used to be handled ad hoc at each call site: some threw a
 * fixed string and discarded the server's explanation, and others read
 * `data.detail` straight into `new Error(...)`. That rendered FastAPI's 422
 * validation errors (a list of objects) as "[object Object]", and it threw a
 * JSON parse error instead of the intended message whenever a proxy answered
 * with HTML or an empty body.
 */

interface ValidationIssue {
  loc?: unknown;
  msg?: unknown;
}

/**
 * The human-readable part of an error body, or null if there isn't one.
 *
 * FastAPI sends `detail` as a string for an HTTPException and as a list of
 * `{loc, msg}` for request-validation failures.
 */
export function errorDetail(body: unknown): string | null {
  if (!body || typeof body !== "object") return null;
  const detail = (body as { detail?: unknown }).detail;

  if (typeof detail === "string") return detail.trim() || null;

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item: unknown) => {
        if (typeof item === "string") return item;
        const issue = item as ValidationIssue | null;
        if (!issue || typeof issue.msg !== "string") return null;
        // "body" is where every POST field lives; naming it adds nothing.
        const path = Array.isArray(issue.loc) ? issue.loc.filter((p) => p !== "body").join(".") : "";
        return path ? `${path}: ${issue.msg}` : issue.msg;
      })
      .filter((m): m is string => !!m);
    return messages.length > 0 ? messages.join("; ") : null;
  }

  return null;
}

/** A message for a failed response, falling back to `fallback` plus the status code. */
export async function readErrorMessage(res: Response, fallback: string): Promise<string> {
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    // Not JSON (an HTML error page from a proxy, an empty 502): use the fallback.
  }
  return errorDetail(body) ?? `${fallback} (HTTP ${res.status})`;
}

/** A failed API call: the server's reason as the message, plus the HTTP status. */
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

/** True when `err` is an API response saying the requested record does not exist. */
export function isNotFound(err: unknown): boolean {
  return err instanceof ApiError && err.status === 404;
}

/** `fetch` + status check + JSON decode. Throws an `ApiError` carrying the server's reason. */
export async function apiFetch<T>(url: string, fallback: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) throw new ApiError(await readErrorMessage(res, fallback), res.status);
  return (await res.json()) as T;
}

/** The most pages `apiFetchAllPages` reads before it stops with an error. */
export const MAX_PAGES = 100;

/**
 * Every item of a collection that the server sends in pages (`limit`/`offset`
 * query parameters, `X-Has-More` response header).
 *
 * The network endpoints cut a response at the page size. The frontend once
 * read only the first page, so a network with more than 5000 assets or 10000
 * links showed part of the network and gave no warning. This reads the next
 * page while the server says `X-Has-More: true`. It stops at an empty page,
 * and it fails after `maxPages` pages, because a cache that ignores the query
 * string would send the same page forever.
 */
export async function apiFetchAllPages<T>(
  url: string,
  fallback: string,
  pageSize: number,
  maxPages: number = MAX_PAGES
): Promise<T[]> {
  const separator = url.includes("?") ? "&" : "?";
  const items: T[] = [];
  for (let page = 0; page < maxPages; page++) {
    const res = await fetch(`${url}${separator}limit=${pageSize}&offset=${items.length}`);
    if (!res.ok) throw new ApiError(await readErrorMessage(res, fallback), res.status);
    const batch = (await res.json()) as T[];
    for (const item of batch) items.push(item);
    if (batch.length === 0 || res.headers.get("X-Has-More") !== "true") return items;
  }
  throw new Error(`${fallback}: the server sent more than ${maxPages} pages`);
}

/** Whether a record still exists: false only on a definite 404, true otherwise (including network errors). */
export async function recordExists(url: string): Promise<boolean> {
  try {
    const res = await fetch(url);
    return res.status !== 404;
  } catch {
    return true;
  }
}

/** `apiFetch` for a JSON POST. */
export function apiPost<T>(url: string, body: unknown, fallback: string): Promise<T> {
  return apiFetch<T>(url, fallback, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
