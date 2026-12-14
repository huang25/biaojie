export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(`/api${path}`, { ...options, headers, credentials: "include" });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail
      : Array.isArray(data.detail) ? data.detail.map((v: { msg: string }) => v.msg).join("；")
      : `请求失败 (${response.status})`;
    if (response.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event("session-expired"));
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}

export function post<T>(path: string, body?: unknown): Promise<T> {
  return api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
}
export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "操作未完成，请重试";
}
export function dateText(value: string | null) {
  if (!value) return "—";
  return new Date(value.endsWith("Z") || /[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`)
    .toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}
export function elapsedText(started: string | null, finished: string | null, now = Date.now()) {
  if (!started) return "—";
  const timestamp = (value: string) => Date.parse(value.endsWith("Z") || /[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`);
  const seconds = Math.max(0, Math.floor(((finished ? timestamp(finished) : now) - timestamp(started)) / 1000));
  if (!Number.isFinite(seconds)) return "—";
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60].map(v => String(v).padStart(2, "0")).join(":");
}
export function previewUrl(id: number, thumbnail = false, version?: number) {
  return `/api/images/${id}/preview?thumbnail=${thumbnail}${version !== undefined ? `&v=${version}` : ""}`;
}
