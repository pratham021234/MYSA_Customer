"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { AuthShell } from "@/components/auth/AuthShell";
import styles from "@/components/auth/AuthShell.module.css";
import { registerUser } from "@/lib/api/auth";
import { ApiClientError } from "@/lib/api/client";

export default function RegisterPage() {
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{ message: string; delivered: boolean } | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    setResult(null);
    try {
      const response = await registerUser({
        full_name: fullName,
        email,
        password,
      });
      setResult({
        message: response.message,
        delivered: response.email_delivery_configured,
      });
      setPassword("");
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Registration failed. Please try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthShell
      eyebrow="MYSA Identity"
      title="Create account"
      subtitle="Register a global MYSA identity. Organization access is granted separately through authorized invitations."
      footer={
        <span>
          Already registered? <Link href="/login">Sign in</Link>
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
            <label htmlFor="fullName" className={styles.label}>
              Full name
            </label>
            <input
              id="fullName"
              name="fullName"
              type="text"
              autoComplete="name"
              required
              className={styles.input}
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
            />
          </div>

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

          <div className={styles.field}>
            <label htmlFor="password" className={styles.label}>
              Password
            </label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="new-password"
              required
              minLength={12}
              className={styles.input}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <p className={styles.hint}>
              Minimum 12 characters with uppercase, lowercase, number, and symbol.
            </p>
          </div>

          <button type="submit" className={styles.button} disabled={submitting}>
            {submitting ? "Creating account…" : "Create account"}
          </button>
        </form>
      )}
    </AuthShell>
  );
}
