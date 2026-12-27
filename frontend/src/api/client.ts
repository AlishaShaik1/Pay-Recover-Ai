import type { components } from "./schema";

export type Profile = components["schemas"]["Profile"];
export type Buyer = components["schemas"]["BuyerView"];
export type BuyerInput = components["schemas"]["BuyerInput"];
export type BuyerPage = components["schemas"]["BuyerPage"];
export type Job = components["schemas"]["JobView"];
export type Company = components["schemas"]["CompanyView"];

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let token: string | undefined;
let refreshRequest: Promise<void> | undefined;

async function request<T>(path: string, method: string, body?: unknown, extraHeaders?: HeadersInit): Promise<T> {
  const headers = new Headers(extraHeaders);
  if (token) headers.set("Authorization", "Bearer " + token);
  const rawBody = body instanceof Blob;
  if (body !== undefined && !rawBody) headers.set("Content-Type", "application/json");
  const response = await fetch("/api/v1" + path, {
    method, headers, credentials: "same-origin",
    body: body === undefined ? undefined : rawBody ? body : JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const detail = data?.detail;
    const message = typeof detail === "string" ? detail :
      Array.isArray(detail) ? detail.map(item => item.msg).join(". ") : "Request failed";
    throw new ApiError(response.status, message);
  }
  const mediaType = response.headers.get("content-type") || "";
  if (mediaType.startsWith("text/event-stream")) return response as T;
  if (response.headers.get("content-disposition")?.startsWith("attachment") || mediaType.startsWith("application/pdf") || mediaType.startsWith("image/") || mediaType.startsWith("application/zip") || mediaType.startsWith("message/rfc822")) return response.blob() as Promise<T>;
  return response.status === 204 ? undefined as T : response.json();
}

export async function download(path: string, filename?: string) {
  const blob = await api<Blob>(path);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  const extension = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "application/zip": "zip", "message/rfc822": "eml", "text/plain": "txt"};
  const stem = filename?.replace(/\.[^.]*$/, "").replace(/[^\p{L}\p{N} _-]/gu, "_") || "invoice";
  link.download = stem + "." + (extension[blob.type.split(";")[0] as keyof typeof extension] ?? "bin");
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function refresh() {
  refreshRequest ??= request<components["schemas"]["AccessToken"]>("/auth/refresh", "POST")
    .then(result => { token = result.access_token; })
    .finally(() => { refreshRequest = undefined; });
  return refreshRequest;
}

export async function api<T>(path: string, method = "GET", body?: unknown, headers?: HeadersInit): Promise<T> {
  const attemptedToken = token;
  try {
    return await request<T>(path, method, body, headers);
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
    if (!token || token === attemptedToken) await refresh();
    return request<T>(path, method, body, headers);
  }
}

export async function authenticate(mode: "login" | "register", body: unknown) {
  const result = await request<components["schemas"]["AccessToken"]>("/auth/" + mode, "POST", body);
  token = result.access_token;
  return request<Profile>("/auth/me", "GET");
}

export async function authenticateBuyer(body: unknown, invitation?: string) {
  const result = await request<components["schemas"]["AccessToken"]>(
    invitation ? "/buyer-portal/accept" : "/auth/login", "POST",
    invitation ? {...(body as Record<string, unknown>), token: invitation} : body);
  token = result.access_token;
}

export async function signOut() {
  await request("/auth/logout", "POST");
  token = undefined;
}
