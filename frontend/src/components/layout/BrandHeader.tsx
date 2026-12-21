import Link from "next/link";

import styles from "./BrandHeader.module.css";

interface BrandHeaderProps {
  environment: string;
}

export function BrandHeader({ environment }: BrandHeaderProps) {
  return (
    <header className={styles.header}>
      <div className={styles.inner}>
        <div className={styles.brand}>
          <Link href="/" className={styles.wordmark}>
            MYSA
          </Link>
          <span className={styles.divider} aria-hidden="true" />
          <span className={styles.vertical}>White · Dining Operations</span>
        </div>
        <nav className={styles.meta} aria-label="Primary navigation">
          <Link href="/login" className={styles.navLink}>
            Sign in
          </Link>
          <Link href="/register" className={styles.navLink}>
            Register
          </Link>
          <Link href="/app" className={styles.navLinkStrong}>
            Workspace
          </Link>
          <span className={styles.envLabel}>{environment}</span>
        </nav>
      </div>
    </header>
  );
}
