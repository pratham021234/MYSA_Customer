import { BrandHeader } from "@/components/layout/BrandHeader";
import { Card } from "@/components/ui/Card";
import { frontendConfig } from "@/config/env";
import { SystemStatusPanel } from "@/features/system-status/SystemStatusPanel";

import styles from "./page.module.css";

const IMPLEMENTED_ITEMS = [
  "Strict TypeScript Next.js App Router shell with unified MYSA design tokens",
  "FastAPI versioned API foundation (/api/v1/health and /api/v1/ready)",
  "PostgreSQL SQLAlchemy 2.x session manager and Alembic migration baseline",
  "Optional Redis connectivity probe and Docker Compose local infrastructure",
  "Validated environment configuration, structured logging, and error envelopes",
];

const NOT_IMPLEMENTED_ITEMS = [
  "Authentication, password hashing, and session/token issuance",
  "Role-based access control (RBAC) and organization/branch tenant isolation",
  "WHITE domain modules (menus, orders, tables, kitchen, billing, inventory)",
  "Audit trail persistence and notification delivery pipelines",
  "Future BLACK (nightlife) and GREY (events) vertical modules",
];

export default function HomePage() {
  return (
    <div className={styles.page}>
      <BrandHeader environment={frontendConfig.appEnv} />

      <main className={styles.main}>
        <section className={styles.hero}>
          <p className={styles.eyebrow}>Step 1 · Engineering Foundation</p>
          <h1 className={styles.heading}>MYSA Hospitality Operating System</h1>
          <p className={styles.lead}>
            Core technical baseline for the WHITE restaurant and dining operations vertical.
            No fabricated business records, placeholder workflows, or simulated operational
            dashboards are included at this stage.
          </p>
        </section>

        <SystemStatusPanel />

        <div className={styles.detailsGrid}>
          <Card>
            <p className={styles.cardEyebrow}>Implemented in Step 1</p>
            <h2 className={styles.cardTitle}>Verified Foundation</h2>
            <ul className={styles.list}>
              {IMPLEMENTED_ITEMS.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </Card>

          <Card>
            <p className={styles.cardEyebrow}>Deferred to Later Steps</p>
            <h2 className={styles.cardTitle}>Not Yet Implemented</h2>
            <ul className={styles.listMuted}>
              {NOT_IMPLEMENTED_ITEMS.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </Card>
        </div>
      </main>

      <footer className={styles.footer}>
        <span>MYSA · WHITE Vertical Foundation</span>
        <span>Multi-vertical modular monolith baseline</span>
      </footer>
    </div>
  );
}
