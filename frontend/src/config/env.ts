/**
 * Public frontend runtime configuration.
 * Only NEXT_PUBLIC_* variables are read here; never place secrets in frontend config.
 */

export interface FrontendConfig {
  readonly apiBaseUrl: string;
  readonly apiV1Prefix: string;
  readonly appEnv: string;
  readonly requestTimeoutMs: number;
}

function normalizeBaseUrl(raw: string | undefined): string {
  const fallback = "http://localhost:8000";
  const value = (raw ?? fallback).trim();
  return value.replace(/\/+$/, "");
}

function normalizePrefix(raw: string | undefined): string {
  const fallback = "/api/v1";
  const value = (raw ?? fallback).trim();
  const withLeadingSlash = value.startsWith("/") ? value : `/${value}`;
  return withLeadingSlash.replace(/\/+$/, "") || fallback;
}

export const frontendConfig: FrontendConfig = {
  apiBaseUrl: normalizeBaseUrl(process.env.NEXT_PUBLIC_API_BASE_URL),
  apiV1Prefix: normalizePrefix(process.env.NEXT_PUBLIC_API_V1_PREFIX),
  appEnv: (process.env.NEXT_PUBLIC_APP_ENV ?? "development").trim(),
  requestTimeoutMs: 6000,
};

export function buildApiV1Url(path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${frontendConfig.apiBaseUrl}${frontendConfig.apiV1Prefix}${normalizedPath}`;
}
