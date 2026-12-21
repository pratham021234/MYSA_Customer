"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { AuthShell } from "@/components/auth/AuthShell";
import styles from "@/components/auth/AuthShell.module.css";
import { requestPasswordReset } from "@/lib/api/auth";
import { ApiClientError } from "@/lib/api/client";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{ message: string; delivered: boolean } | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    setResult(null);
    try {
      const res = await requestPasswordReset(email);
      setResult({ message: res.message, delivered: res.email_delivery_configured });
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to process request.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthShell
      eyebrow="Account Recovery"
      title="Forgot password"
      subtitle="Request a single-use password reset link for your registered email address."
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

      {result ? (
        <div
          className={result.delivered ? styles.alertSuccess : styles.alertInfo}
          role="status"
        >
          {result.message}
        </div>
      ) : (
        <form className={styles.form} onSubmit={handleSubmit}>
          <div className={styles.field}>
            <label htmlFor="email" className={styles.label}>
              Email address
            </label>
            <input
              id="email"
              name="email"
              type="email"
              autoComplete="email"
              required
              className={styles.input}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <button type="submit" className={styles.button} disabled={submitting}>
            {submitting ? "Submitting…" : "Send reset link"}
          </button>
        </form>
      )}
    </AuthShell>
  );
}
