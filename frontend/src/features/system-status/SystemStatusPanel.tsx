"use client";

import { useCallback, useEffect, useState } from "react";

import { Card } from "@/components/ui/Card";
import { StatusBadge, type BadgeTone } from "@/components/ui/StatusBadge";
import { buildApiV1Url } from "@/config/env";
import { ApiClientError } from "@/lib/api/client";
import { fetchHealth, fetchReadiness } from "@/lib/api/system";
import type { DependencyCheck, HealthResponse, ReadinessResponse } from "@/types/system";

import styles from "./SystemStatusPanel.module.css";

interface CheckState {
  phase: "loading" | "complete" | "unreachable";
  health: HealthResponse | null;
  readiness: ReadinessResponse | null;
  errorMessage: string | null;
  checkedAt: string | null;
}

const INITIAL_STATE: CheckState = {
  phase: "loading",
  health: null,
  readiness: null,
  errorMessage: null,
  checkedAt: null,
};

function mapDependencyTone(check: DependencyCheck | undefined): BadgeTone {
  if (!check) return "neutral";
  if (check.status === "ok") return "ok";
  if (check.status === "not_configured") return "neutral";
  return check.required ? "error" : "warn";
}

function mapDependencyLabel(check: DependencyCheck | undefined): string {
  if (!check) return "Unknown";
  if (check.status === "ok") return "Connected";
  if (check.status === "not_configured") return "Not configured";
  return "Unavailable";
}

function mapOverallBadge(state: CheckState): { tone: BadgeTone; label: string } {
  if (state.phase === "loading") return { tone: "neutral", label: "Checking" };
  if (state.phase === "unreachable") return { tone: "error", label: "API unreachable" };
  if (state.readiness?.status === "ready") return { tone: "ok", label: "Ready" };
  if (state.readiness?.status === "degraded") return { tone: "warn", label: "Degraded" };
  return { tone: "error", label: "Not ready" };
}

function formatLatency(latencyMs: number | null | undefined): string {
  if (typeof latencyMs !== "number") return "—";
  return `${latencyMs.toFixed(1)} ms`;
}

export function SystemStatusPanel() {
  const [state, setState] = useState<CheckState>(INITIAL_STATE);
  const [attempt, setAttempt] = useState(0);

  const triggerRecheck = useCallback(() => {
    setState(INITIAL_STATE);
    setAttempt((current) => current + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();

    async function runChecks() {
      try {
        const [healthRes, readinessRes] = await Promise.all([
          fetchHealth(controller.signal),
          fetchReadiness(controller.signal),
        ]);

        if (controller.signal.aborted) return;

        setState({
          phase: "complete",
          health: healthRes.data,
          readiness: readinessRes.data,
          errorMessage: null,
          checkedAt: new Date().toLocaleTimeString(),
        });
      } catch (error) {
        if (controller.signal.aborted) return;
        const message =
          error instanceof ApiClientError
            ? error.message
            : "An unexpected error occurred while checking system health.";
        setState({
          phase: "unreachable",
          health: null,
          readiness: null,
          errorMessage: message,
          checkedAt: new Date().toLocaleTimeString(),
        });
      }
    }

    void runChecks();

    return () => {
      controller.abort();
    };
  }, [attempt]);

  const overall = mapOverallBadge(state);
  const dbCheck = state.readiness?.checks.database;
  const redisCheck = state.readiness?.checks.redis;

  return (
    <Card className={styles.panel}>
      <div className={styles.header}>
        <div>
          <p className={styles.eyebrow}>Live Service Verification</p>
          <h2 className={styles.title}>Backend &amp; Infrastructure Status</h2>
        </div>
        <div className={styles.headerActions}>
          <StatusBadge tone={overall.tone} label={overall.label} />
          <button
            type="button"
            className={styles.recheckButton}
            onClick={triggerRecheck}
            disabled={state.phase === "loading"}
          >
            {state.phase === "loading" ? "Checking…" : "Re-check status"}
          </button>
        </div>
      </div>

      <p className={styles.target}>
        Target endpoint: <code>{buildApiV1Url("/ready")}</code>
        {state.checkedAt ? <span className={styles.timestamp}> · Checked {state.checkedAt}</span> : null}
      </p>

      {state.phase === "loading" ? (
        <div className={styles.notice} role="status">
          Querying the FastAPI backend and backing service probes…
        </div>
      ) : null}

      {state.phase === "unreachable" ? (
        <div className={`${styles.notice} ${styles.noticeError}`} role="alert">
          <strong className={styles.noticeHeading}>Backend service unavailable</strong>
          <p className={styles.noticeText}>{state.errorMessage}</p>
        </div>
      ) : null}

      <div className={styles.grid}>
        <div className={styles.row}>
          <div>
            <div className={styles.rowTitle}>API Process</div>
            <div className={styles.rowSub}>
              {state.health
                ? `${state.health.service} v${state.health.version} (${state.health.environment})`
                : "FastAPI liveness endpoint"}
            </div>
          </div>
          <div className={styles.rowRight}>
            <StatusBadge
              tone={state.health ? "ok" : state.phase === "loading" ? "neutral" : "error"}
              label={state.health ? "Online" : state.phase === "loading" ? "Checking" : "Unreachable"}
            />
          </div>
        </div>

        <div className={styles.row}>
          <div>
            <div className={styles.rowTitle}>PostgreSQL Database</div>
            <div className={styles.rowSub}>
              {dbCheck?.error ?? "Required primary datastore (SELECT 1 probe)"}
            </div>
          </div>
          <div className={styles.rowRight}>
            <span className={`${styles.latency} tabular-nums`}>
              {formatLatency(dbCheck?.latency_ms)}
            </span>
            <StatusBadge
              tone={state.phase === "loading" ? "neutral" : mapDependencyTone(dbCheck)}
              label={
                state.phase === "loading"
                  ? "Checking"
                  : state.phase === "unreachable"
                    ? "Unknown"
                    : mapDependencyLabel(dbCheck)
              }
            />
          </div>
        </div>

        <div className={styles.row}>
          <div>
            <div className={styles.rowTitle}>Redis</div>
            <div className={styles.rowSub}>
              {redisCheck?.error ?? "Optional in Step 1 (future cache, queues &amp; realtime)"}
            </div>
          </div>
          <div className={styles.rowRight}>
            <span className={`${styles.latency} tabular-nums`}>
              {formatLatency(redisCheck?.latency_ms)}
            </span>
            <StatusBadge
              tone={state.phase === "loading" ? "neutral" : mapDependencyTone(redisCheck)}
              label={
                state.phase === "loading"
                  ? "Checking"
                  : state.phase === "unreachable"
                    ? "Unknown"
                    : mapDependencyLabel(redisCheck)
              }
            />
          </div>
        </div>
      </div>
    </Card>
  );
}
