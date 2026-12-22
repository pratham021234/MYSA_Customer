"use client";

import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import styles from "@/features/customer-menu/CustomerMenuView.module.css";
import { ApiClientError } from "@/lib/api/client";
import { resolvePublicQr } from "@/lib/api/qr";

function describeQrError(err: unknown): { title: string; detail: string } {
  if (err instanceof ApiClientError) {
    switch (err.code) {
      case "qr_revoked":
        return {
          title: "QR code revoked",
          detail: "This QR code is no longer valid. Please ask the restaurant for a fresh code.",
        };
      case "qr_inactive":
        return {
          title: "QR code inactive",
          detail: "This QR code is currently paused by the venue.",
        };
      case "qr_expired":
        return {
          title: "QR code expired",
          detail: "This QR code has passed its validity date. Please speak with a host.",
        };
      case "table_inactive":
        return {
          title: "Table unavailable",
          detail: "This table is currently inactive. Please check with a host for seating.",
        };
      case "venue_unavailable":
        return {
          title: "Venue unavailable",
          detail: "This restaurant is not currently open for digital menu browsing.",
        };
      case "rate_limit_exceeded":
        return {
          title: "Too many attempts",
          detail: "Please wait a moment and scan the QR code again.",
        };
      case "invalid_qr":
        return {
          title: "Invalid QR code",
          detail: "We could not recognize this QR code. Please scan the code on your table again.",
        };
      default:
        return {
          title: "Unable to open menu",
          detail: err.message,
        };
    }
  }
  return {
    title: "Connection unavailable",
    detail: "Please check your internet connection and try scanning again.",
  };
}

export default function QrEntryPage() {
  const params = useParams<{ qrToken: string }>();
  const router = useRouter();
  const qrToken = params.qrToken;
  const [errorInfo, setErrorInfo] = useState<{ title: string; detail: string } | null>(null);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    resolvePublicQr(qrToken, controller.signal)
      .then((res) => {
        if (!active) return;
        router.replace(`/menu/${encodeURIComponent(res.public_reference)}`);
      })
      .catch((err) => {
        if (!active || controller.signal.aborted) return;
        setErrorInfo(describeQrError(err));
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [qrToken, router]);

  return (
    <div className={styles.page}>
      <main className={styles.main}>
        <div className={styles.stateCard} role={errorInfo ? "alert" : "status"}>
          <p className={styles.eyebrow}>MYSA Hospitality</p>
          {errorInfo ? (
            <>
              <h1 className={styles.categoryTitle}>{errorInfo.title}</h1>
              <p className={styles.venueMeta}>{errorInfo.detail}</p>
            </>
          ) : (
            <>
              <h1 className={styles.categoryTitle}>Preparing your menu…</h1>
              <p className={styles.venueMeta}>
                Verifying venue QR code and opening the latest published menu.
              </p>
            </>
          )}
        </div>
      </main>
    </div>
  );
}
