"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { AuthShell } from "@/components/auth/AuthShell";
import styles from "@/components/auth/AuthShell.module.css";
import { ApiClientError } from "@/lib/api/client";
import { loginWithPassword, verifyMfaChallenge } from "@/lib/api/auth";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challengeToken, setChallengeToken] = useState<string | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handlePasswordLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const result = await loginWithPassword({ email, password });
      if (result.mfa_required && result.challenge_token) {
        setChallengeToken(result.challenge_token);
        setPassword("");
      } else {
        router.push("/app");
      }
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Unable to sign in. Please try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleMfaVerify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!challengeToken) return;
    setSubmitting(true);
    setError(null);
    try {
      await verifyMfaChallenge({ challenge_token: challengeToken, code: mfaCode });
      router.push("/app");
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Unable to verify authentication code.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthShell
      eyebrow="MYSA Access"
      title={challengeToken ? "Verify Identity" : "Sign in"}
      subtitle={
        challengeToken
          ? "Enter the 6-digit code from your authenticator app or a single-use recovery code."
          : "Access your authorized organizations, branches, and hospitality operations."
      }
      footer={
        <>
          <span>
            New to MYSA? <Link href="/register">Create an account</Link>
          </span>
          <span>
            Forgot your password? <Link href="/forgot-password">Reset password</Link>
          </span>
        </>
      }
    >
      {error ? (
        <div className={styles.alertError} role="alert">
          {error}
        </div>
      ) : null}

      {!challengeToken ? (
        <form className={styles.form} onSubmit={handlePasswordLogin}>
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
              autoComplete="current-password"
              required
              className={styles.input}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          <button type="submit" className={styles.button} disabled={submitting}>
            {submitting ? "Signing in…" : "Sign in"}
          </button>
        </form>
      ) : (
        <form className={styles.form} onSubmit={handleMfaVerify}>
          <div className={styles.field}>
            <label htmlFor="mfaCode" className={styles.label}>
              Authentication or recovery code
            </label>
            <input
              id="mfaCode"
              name="mfaCode"
              type="text"
              autoComplete="one-time-code"
              required
              className={styles.input}
              value={mfaCode}
              onChange={(e) => setMfaCode(e.target.value)}
              placeholder="123456 or XXXX-XXXX-XXXX"
            />
          </div>

          <button type="submit" className={styles.button} disabled={submitting}>
            {submitting ? "Verifying…" : "Verify & continue"}
          </button>
        </form>
      )}
    </AuthShell>
  );
}
