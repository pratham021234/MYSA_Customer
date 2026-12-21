"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type FormEvent, Suspense, useState } from "react";

import { AuthShell } from "@/components/auth/AuthShell";
import styles from "@/components/auth/AuthShell.module.css";
import { completePasswordReset } from "@/lib/api/auth";
import { ApiClientError } from "@/lib/api/client";

function ResetPasswordInner() {
  const params = useSearchParams();
  const initialToken = params.get("token") ?? "";
  const [token, setToken] = useState(initialToken);
  const [newPassword, setNewPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [doneMessage, setDoneMessage] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const res = await completePasswordReset({ token, new_password: newPassword });
      setDoneMessage(res.message);
      setNewPassword("");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Password reset failed.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthShell
      eyebrow="Account Recovery"
      title="Reset password"
      subtitle="Completing a reset revokes all active sessions across devices."
      footer={
        <span>
          <Link href="/login">Return to sign in</Link>
        </span>
      }
    >
      {error ? (
        <div className={styles.alertError} role="alert">
          {error}
        </div>
      ) : null}

      {doneMessage ? (
        <div className={styles.alertSuccess} role="status">
          {doneMessage}
        </div>
      ) : (
        <form className={styles.form} onSubmit={handleSubmit}>
          <div className={styles.field}>
            <label htmlFor="token" className={styles.label}>
              Reset token
            </label>
            <input
              id="token"
              name="token"
              type="text"
              required
              className={styles.input}
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
          </div>

          <div className={styles.field}>
            <label htmlFor="newPassword" className={styles.label}>
              New password
            </label>
            <input
              id="newPassword"
              name="newPassword"
              type="password"
              autoComplete="new-password"
              required
              minLength={12}
              className={styles.input}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
            />
            <p className={styles.hint}>
              Minimum 12 characters with uppercase, lowercase, number, and symbol.
            </p>
          </div>

          <button type="submit" className={styles.button} disabled={submitting}>
            {submitting ? "Updating…" : "Update password"}
          </button>
        </form>
      )}
    </AuthShell>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense fallback={null}>
      <ResetPasswordInner />
    </Suspense>
  );
}
