import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SystemStatusPanel } from "@/features/system-status/SystemStatusPanel";
import { ApiClientError } from "@/lib/api/client";
import * as systemApi from "@/lib/api/system";

vi.mock("@/lib/api/system");

const mockedFetchHealth = vi.mocked(systemApi.fetchHealth);
const mockedFetchReadiness = vi.mocked(systemApi.fetchReadiness);

describe("SystemStatusPanel", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("renders live ready state when API, PostgreSQL, and Redis respond OK", async () => {
    mockedFetchHealth.mockResolvedValue({
      status: 200,
      ok: true,
      requestId: "req-1",
      data: {
        status: "ok",
        service: "MYSA API",
        version: "0.1.0",
        environment: "test",
        vertical: "WHITE",
        timestamp: "2026-12-21T00:00:00Z",
      },
    });
    mockedFetchReadiness.mockResolvedValue({
      status: 200,
      ok: true,
      requestId: "req-2",
      data: {
        status: "ready",
        service: "MYSA API",
        version: "0.1.0",
        environment: "test",
        timestamp: "2026-12-21T00:00:00Z",
        checks: {
          database: { status: "ok", required: true, latency_ms: 2.4, error: null },
          redis: { status: "ok", required: false, latency_ms: 0.8, error: null },
        },
      },
    });

    render(<SystemStatusPanel />);

    expect(screen.getByRole("status")).toHaveTextContent(/Querying the FastAPI backend/i);

    await waitFor(() => {
      expect(screen.getByText("Ready")).toBeInTheDocument();
    });
    expect(screen.getByText("2.4 ms")).toBeInTheDocument();
    expect(screen.getByText("0.8 ms")).toBeInTheDocument();
    expect(screen.getAllByText("Connected")).toHaveLength(2);
  });

  it("honestly displays API unreachable error without fabricated success", async () => {
    mockedFetchHealth.mockRejectedValue(
      new ApiClientError("Unable to reach the MYSA backend API.", { code: "network_error" }),
    );
    mockedFetchReadiness.mockRejectedValue(
      new ApiClientError("Unable to reach the MYSA backend API.", { code: "network_error" }),
    );

    render(<SystemStatusPanel />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Backend service unavailable");
    });
    expect(screen.getByText("API unreachable")).toBeInTheDocument();
    expect(screen.queryByText("Ready")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Re-check status/i }));
    await waitFor(() => {
      expect(mockedFetchHealth).toHaveBeenCalledTimes(2);
    });
  });

  it("surfaces PostgreSQL unavailable diagnostics on HTTP 503 readiness payload", async () => {
    mockedFetchHealth.mockResolvedValue({
      status: 200,
      ok: true,
      requestId: "req-1",
      data: {
        status: "ok",
        service: "MYSA API",
        version: "0.1.0",
        environment: "test",
        vertical: "WHITE",
        timestamp: "2026-12-21T00:00:00Z",
      },
    });
    mockedFetchReadiness.mockResolvedValue({
      status: 503,
      ok: false,
      requestId: "req-2",
      data: {
        status: "not_ready",
        service: "MYSA API",
        version: "0.1.0",
        environment: "test",
        timestamp: "2026-12-21T00:00:00Z",
        checks: {
          database: {
            status: "unavailable",
            required: true,
            latency_ms: 15.1,
            error: "Database connection failed (OperationalError).",
          },
          redis: { status: "not_configured", required: false, latency_ms: null, error: null },
        },
      },
    });

    render(<SystemStatusPanel />);

    await waitFor(() => {
      expect(screen.getByText("Not ready")).toBeInTheDocument();
    });
    expect(
      screen.getByText("Database connection failed (OperationalError)."),
    ).toBeInTheDocument();
    expect(screen.getByText("Not configured")).toBeInTheDocument();
  });
});
