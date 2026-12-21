"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { AuthShell } from "@/components/auth/AuthShell";
import styles from "@/components/auth/AuthShell.module.css";
import { verifyEmailToken } from "@/lib/api/auth";
import { ApiClientError } from "@/lib/api/client";

function VerifyEmailInner() {
  const params = useSearchParams();
  const token = params.get("token");
  const [phase, setPhase] = useState<"idle" | "verifying" | "success" | "error">(
    token ? "verifying" : "error",
  );
  const [message, setMessage] = useState<string>(
    token ? "Verifying your email token…" : "Missing verification token in URL.",
  );

  useEffect(() => {
    if (!token) return;
    let active = true;
    verifyEmailToken(token)
      .then((res) => {
        if (!active) return;
        setPhase("success");
        setMessage(res.message);
      })
      .catch((err) => {
        if (!active) return;
        setPhase("error");
        setMessage(
          err instanceof ApiClientError ? err.message : "Email verification failed.",
        );
      });
    return () => {
      active = false;
    };
  }, [token]);

  return (
    <AuthShell
      eyebrow="Email Verification"
      title="Confirm your email"
      subtitle="Account activation requires a valid, single-use verification token."
      footer={
        <span>
          <Link href="/login">Return to sign in</Link>
        </span>
      }
    >
      <div
        className={
          phase === "success"
            ? styles.alertSuccess
            : phase === "error"
              ? styles.alertError
              : styles.alertInfo
        }
        role={phase === "error" ? "alert" : "status"}
      >
        {message}
      </div>
    </AuthShell>
  );
}

export default function VerifyEmailPage() {
  return (
    <Suspense fallback={null}>
      <VerifyEmailInner />
    </Suspense>
  );
}
