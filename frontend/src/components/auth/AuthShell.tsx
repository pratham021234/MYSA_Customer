import Link from "next/link";
import type { ReactNode } from "react";

import styles from "./AuthShell.module.css";

interface AuthShellProps {
  eyebrow: string;
  title: string;
  subtitle: string;
  children: ReactNode;
  footer?: ReactNode;
}

export function AuthShell({ eyebrow, title, subtitle, children, footer }: AuthShellProps) {
  return (
    <div className={styles.wrapper}>
      <header className={styles.topBar}>
        <Link href="/" className={styles.brand}>
          <span className={styles.wordmark}>MYSA</span>
          <span className={styles.divider} aria-hidden="true" />
          <span className={styles.vertical}>White · Identity</span>
        </Link>
        <Link href="/" className={styles.backLink}>
          System Status
        </Link>
      </header>

      <main className={styles.main}>
        <section className={styles.card}>
          <p className={styles.eyebrow}>{eyebrow}</p>
          <h1 className={styles.title}>{title}</h1>
          <p className={styles.subtitle}>{subtitle}</p>
          <div className={styles.body}>{children}</div>
          {footer ? <div className={styles.footer}>{footer}</div> : null}
        </section>
      </main>
    </div>
  );
}
