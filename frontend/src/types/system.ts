/** Shared API contract types mirroring backend Pydantic schemas. */

export type DependencyStatus = "ok" | "unavailable" | "not_configured";

export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
  environment: string;
  vertical: "WHITE";
  timestamp: string;
}

export interface DependencyCheck {
  status: DependencyStatus;
  required: boolean;
  latency_ms: number | null;
  error: string | null;
}

export interface ReadinessResponse {
  status: "ready" | "degraded" | "not_ready";
  service: string;
  version: string;
  environment: string;
  timestamp: string;
  checks: Record<string, DependencyCheck>;
}

export interface ApiErrorDetail {
  field: string | null;
  reason: string;
}

export interface ApiErrorEnvelope {
  code: string;
  message: string;
  details: ApiErrorDetail[];
  request_id: string | null;
}
