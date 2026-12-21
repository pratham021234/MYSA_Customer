import { apiGet, type ApiJsonResult } from "@/lib/api/client";
import type { HealthResponse, ReadinessResponse } from "@/types/system";

export async function fetchHealth(signal?: AbortSignal): Promise<ApiJsonResult<HealthResponse>> {
  return apiGet<HealthResponse>("/health", { signal });
}

/**
 * Calls /api/v1/ready. HTTP 503 is allowed through because the backend returns
 * structured ReadinessResponse diagnostics when PostgreSQL is unavailable.
 */
export async function fetchReadiness(
  signal?: AbortSignal,
): Promise<ApiJsonResult<ReadinessResponse>> {
  return apiGet<ReadinessResponse>("/ready", {
    signal,
    allowStatuses: [503],
  });
}
