// Turns a failed request into one sentence a person can act on, instead of a
// status code followed by raw JSON.

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function sentence(detail: unknown): string {
  if (typeof detail === "string") return detail.trim();
  if (Array.isArray(detail)) {
    // FastAPI validation errors: one entry per rejected field.
    return detail
      .map((e) => {
        if (!isRecord(e)) return "";
        const where = Array.isArray(e.loc) ? e.loc.filter((p) => p !== "body").join(".") : "";
        const msg = typeof e.msg === "string" ? e.msg : "is not valid";
        return where ? `${where}: ${msg}` : msg;
      })
      .filter(Boolean)
      .join("; ");
  }
  if (isRecord(detail)) {
    for (const key of ["detail", "message", "error_description", "error"]) {
      const v = detail[key];
      if (typeof v === "string" && v.trim()) return v.trim();
    }
    const inner = isRecord(detail.body) ? sentence(detail.body) : "";
    if (typeof detail.github_status === "number") {
      return `GitHub answered HTTP ${detail.github_status}${inner ? `: ${inner}` : "."}`;
    }
    return inner;
  }
  return "";
}

/** The reason a response with a non-2xx status gave, in plain words. */
export function describeHttpError(status: number, statusText: string, text: string): string {
  let parsed: unknown;
  let isJson = true;
  try {
    parsed = JSON.parse(text);
  } catch {
    isJson = false;
  }
  if (isJson) {
    const said = sentence(isRecord(parsed) && "detail" in parsed ? parsed.detail : parsed);
    if (said) return said;
  }
  // The dev proxy answers 500 with an empty body when nothing listens on port 8000.
  if (!isJson && status >= 500) {
    return `The MindMirror backend did not answer (HTTP ${status}). Check that it is still running.`;
  }
  const plain = isJson ? "" : text.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
  return plain ? plain.slice(0, 240) : `The request failed (HTTP ${status}${statusText ? ` ${statusText}` : ""}).`;
}

/** fetch, with a network failure reported in plain words rather than "Failed to fetch". */
export async function request(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(path, init);
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    const err = new Error(
      "Cannot reach the MindMirror backend. Check that it is still running, then try again.",
    ) as Error & { status: number; payload: unknown };
    err.status = 0;
    err.payload = null;
    throw err;
  }
}
