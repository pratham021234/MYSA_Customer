"use client";

import { Card } from "@/components/ui/Card";

interface GlobalErrorProps {
  error: Error & { digest?: string };
  reset: () => void;
}

export default function GlobalError({ error, reset }: GlobalErrorProps) {
  return (
    <main
      style={{
        maxWidth: "40rem",
        margin: "4rem auto",
        padding: "0 1.5rem",
      }}
    >
      <Card>
        <h1
          style={{
            fontFamily: "var(--font-display)",
            fontSize: "2rem",
            fontWeight: 500,
            margin: "0 0 0.75rem",
          }}
        >
          Application Error
        </h1>
        <p style={{ color: "var(--color-text-secondary)", margin: "0 0 1.5rem" }}>
          {error.message || "An unexpected error occurred while rendering this view."}
        </p>
        <button
          type="button"
          onClick={reset}
          style={{
            backgroundColor: "var(--color-charcoal)",
            color: "var(--color-ivory)",
            border: "1px solid var(--color-charcoal)",
            borderRadius: "2px",
            padding: "0.5rem 1rem",
            cursor: "pointer",
          }}
        >
          Retry
        </button>
      </Card>
    </main>
  );
}
