"use client";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { CustomerMenuView } from "@/features/customer-menu/CustomerMenuView";
import styles from "@/features/customer-menu/CustomerMenuView.module.css";
import { ApiClientError } from "@/lib/api/client";
import { fetchPublicMenu } from "@/lib/api/qr";
import type { PublicCustomerMenuResponse } from "@/types/qr";

function describeMenuError(err: unknown): { title: string; detail: string } {
  if (err instanceof ApiClientError) {
    if (err.code === "guest_session_expired" || err.code === "guest_session_required" || err.code === "guest_session_invalid") {
      return {
        title: "Session expired",
        detail: "Please scan the restaurant QR code again to view the latest menu.",
      };
    }
    if (err.code === "qr_revoked" || err.code === "table_inactive" || err.code === "venue_unavailable") {
      return {
        title: "Menu unavailable",
        detail: err.message,
      };
    }
    return {
      title: "Unable to load menu",
      detail: err.message,
    };
  }
  return {
    title: "Network error",
    detail: "Unable to reach the restaurant menu right now. Please try refreshing.",
  };
}

export default function CustomerMenuPage() {
  const params = useParams<{ publicReference: string }>();
  const publicReference = params.publicReference;
  const [data, setData] = useState<PublicCustomerMenuResponse | null>(null);
  const [errorInfo, setErrorInfo] = useState<{ title: string; detail: string } | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    fetchPublicMenu(publicReference, controller.signal)
      .then((res) => {
        if (!active) return;
        setData(res);
        setErrorInfo(null);
      })
      .catch((err) => {
        if (!active || controller.signal.aborted) return;
        setErrorInfo(describeMenuError(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [publicReference]);

  if (loading) {
    return (
      <div className={styles.page}>
        <main className={styles.main}>
          <div className={styles.stateCard} role="status">
            <p className={styles.eyebrow}>MYSA Digital Menu</p>
            <h1 className={styles.categoryTitle}>Loading menu…</h1>
            <p className={styles.venueMeta}>Fetching the latest published dishes.</p>
          </div>
        </main>
      </div>
    );
  }

  if (errorInfo || !data) {
    return (
      <div className={styles.page}>
        <main className={styles.main}>
          <div className={styles.stateCard} role="alert">
            <p className={styles.eyebrow}>MYSA Digital Menu</p>
            <h1 className={styles.categoryTitle}>{errorInfo?.title ?? "Menu unavailable"}</h1>
            <p className={styles.venueMeta}>
              {errorInfo?.detail ?? "Please scan the restaurant QR code again."}
            </p>
          </div>
        </main>
      </div>
    );
  }

  return <CustomerMenuView data={data} />;
}
