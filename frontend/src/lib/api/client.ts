import { buildApiV1Url, frontendConfig } from "@/config/env";
import type { ApiErrorEnvelope } from "@/types/system";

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

/**
 * Perform a typed GET request against the versioned MYSA API.
 * Never fabricates fallback data when a request fails or times out.
 */
export async function apiGet<T>(
  path: string,
  options: { signal?: AbortSignal; allowStatuses?: number[] } = {},
): Promise<ApiJsonResult<T>> {
  const url = buildApiV1Url(path);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), frontendConfig.requestTimeoutMs);

  const forwardAbort = () => controller.abort();
  options.signal?.addEventListener("abort", forwardAbort, { once: true });

  try {
    const response = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: controller.signal,
    });

    const requestId = response.headers.get("X-Request-ID");
    const contentType = response.headers.get("content-type") ?? "";
    const isJson = contentType.includes("application/json");
    const parsed: unknown = isJson ? await response.json() : null;

    const allowed = options.allowStatuses?.includes(response.status) ?? false;
    if (!response.ok && !allowed) {
      if (isErrorEnvelope(parsed)) {
        throw new ApiClientError(parsed.message, {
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
