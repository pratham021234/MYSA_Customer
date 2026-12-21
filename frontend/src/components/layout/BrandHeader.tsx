import styles from "./BrandHeader.module.css";

interface BrandHeaderProps {
  environment: string;
}

export function BrandHeader({ environment }: BrandHeaderProps) {
  return (
    <header className={styles.header}>
      <div className={styles.inner}>
        <div className={styles.brand}>
          <span className={styles.wordmark}>MYSA</span>
          <span className={styles.divider} aria-hidden="true" />
          <span className={styles.vertical}>White · Dining Operations</span>
        </div>
        <div className={styles.meta}>
          <span className={styles.envLabel}>{environment}</span>
        </div>
      </div>
    </header>
  );
}
