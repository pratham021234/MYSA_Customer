import { buildApiV1Url, frontendConfig } from "@/config/env";
import type { ApiErrorEnvelope } from "@/types/system";

const CSRF_COOKIE_NAME = "mysa_csrf_token";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const NO_REFRESH_PATHS = new Set([
  "/auth/login",
  "/auth/register",
  "/auth/refresh",
  "/auth/mfa/verify-login",
  "/auth/verify-email",
  "/auth/password/forgot",
  "/auth/password/reset",
]);

export class ApiClientError extends Error {
  readonly status: number | null;
  readonly code: string;
  readonly requestId: string | null;

  constructor(
    message: string,
    options: { status?: number | null; code?: string; requestId?: string | null } = {},
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = options.status ?? null;
    this.code = options.code ?? "network_error";
    this.requestId = options.requestId ?? null;
  }
}

export interface ApiJsonResult<T> {
  status: number;
  ok: boolean;
  data: T;
  requestId: string | null;
}

function isErrorEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (typeof value !== "object" || value === null) return false;
  return "code" in value && "message" in value;
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${name}=`;
  const parts = document.cookie.split(";");
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

let inflightRefresh: Promise<boolean> | null = null;

async function tryRefreshSession(): Promise<boolean> {
  if (inflightRefresh) return inflightRefresh;
  inflightRefresh = (async () => {
    try {
      const csrf = readCookie(CSRF_COOKIE_NAME);
      const res = await fetch(buildApiV1Url("/auth/refresh"), {
        method: "POST",
        credentials: "include",
        headers: {
          Accept: "application/json",
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
        cache: "no-store",
      });
      return res.ok;
    } catch {
      return false;
    } finally {
      inflightRefresh = null;
    }
  })();
  return inflightRefresh;
}

interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  allowStatuses?: number[];
  skipRefresh?: boolean;
}

/**
 * Perform a typed request against the versioned MYSA API using HttpOnly cookies
 * and double-submit CSRF protection. Never stores tokens in localStorage and never
 * fabricates fallback responses on failure.
 */
export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {},
): Promise<ApiJsonResult<T>> {
  const method = options.method ?? "GET";
  const url = buildApiV1Url(path);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), frontendConfig.requestTimeoutMs);

  const forwardAbort = () => controller.abort();
  options.signal?.addEventListener("abort", forwardAbort, { once: true });

  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (UNSAFE_METHODS.has(method)) {
    const csrf = readCookie(CSRF_COOKIE_NAME);
    if (csrf) {
      headers["X-CSRF-Token"] = csrf;
    }
  }

  try {
    const response = await fetch(url, {
      method,
      headers,
      credentials: "include",
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
      signal: controller.signal,
    });

    if (
      response.status === 401 &&
      !options.skipRefresh &&
      !NO_REFRESH_PATHS.has(path) &&
      typeof window !== "undefined"
    ) {
      const refreshed = await tryRefreshSession();
      if (refreshed) {
        return apiRequest<T>(path, { ...options, skipRefresh: true });
      }
    }

    const requestId = response.headers.get("X-Request-ID");
    const contentType = response.headers.get("content-type") ?? "";
    const isJson = contentType.includes("application/json");
    const parsed: unknown = isJson ? await response.json() : null;

    const allowed = options.allowStatuses?.includes(response.status) ?? false;
    if (!response.ok && !allowed) {
      if (isErrorEnvelope(parsed)) {
        const detailSummary =
          parsed.details.length > 0
            ? ` ${parsed.details.map((d) => d.reason).join(" ")}`
            : "";
        throw new ApiClientError(`${parsed.message}${detailSummary}`.trim(), {
          status: response.status,
          code: parsed.code,
          requestId: parsed.request_id ?? requestId,
        });
      }
      throw new ApiClientError(`API responded with HTTP ${response.status}.`, {
        status: response.status,
        code: `http_${response.status}`,
        requestId,
      });
    }

    if (parsed === null) {
      throw new ApiClientError("API returned a non-JSON response.", {
        status: response.status,
        code: "invalid_response",
        requestId,
      });
    }

    return {
      status: response.status,
      ok: response.ok,
      data: parsed as T,
      requestId,
    };
  } catch (error) {
    if (error instanceof ApiClientError) {
      throw error;
    }
    if (error instanceof Error && error.name === "AbortError") {
      throw new ApiClientError("Request timed out or was cancelled.", {
        code: "timeout",
      });
    }
    throw new ApiClientError(
      "Unable to reach the MYSA backend API. Confirm the service is running and CORS allows this origin.",
      { code: "network_error" },
    );
  } finally {
    clearTimeout(timeout);
    options.signal?.removeEventListener("abort", forwardAbort);
  }
}

export async function apiGet<T>(
  path: string,
  options: { signal?: AbortSignal; allowStatuses?: number[] } = {},
): Promise<ApiJsonResult<T>> {
  return apiRequest<T>(path, { method: "GET", ...options });
}
