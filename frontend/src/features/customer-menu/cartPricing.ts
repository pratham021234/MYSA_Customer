import type { CartLineDraft } from "@/types/order";
import type { PublicMenuItem } from "@/types/qr";

/** Parse an exact decimal money string (e.g. "320.50") to integer minor units (cents/paise). */
export function moneyToMinorUnits(raw: string | null | undefined): number {
  if (!raw) return 0;
  const trimmed = raw.trim();
  const negative = trimmed.startsWith("-");
  const unsigned = negative ? trimmed.slice(1) : trimmed;
  const [intPart = "0", fracPart = ""] = unsigned.split(".");
  const parsed = Number.parseInt(intPart, 10) * 100 + Number.parseInt(fracPart.padEnd(2, "0").slice(0, 2), 10);
  if (Number.isNaN(parsed)) return 0;
  return negative ? -parsed : parsed;
}

/** Format integer minor units back to an exact 2-decimal display string. */
export function formatMinorUnits(cents: number): string {
  const negative = cents < 0;
  const abs = Math.abs(cents);
  const whole = Math.floor(abs / 100);
  const rem = String(abs % 100).padStart(2, "0");
  return `${negative ? "-" : ""}${whole}.${rem}`;
}

export function cartSubtotalMinorUnits(lines: CartLineDraft[]): number {
  return lines.reduce((sum, ln) => sum + ln.unit_price_cents * ln.quantity, 0);
}

export function validateModifierSelectionsForItem(
  item: PublicMenuItem,
  selectedOptionRefs: string[],
): string | null {
  const selectedSet = new Set(selectedOptionRefs);
  for (const grp of item.modifier_groups) {
    const count = grp.options.filter((o) => selectedSet.has(o.option_ref)).length;
    if (grp.is_required && count < Math.max(1, grp.min_selections)) {
      return `Select at least ${Math.max(1, grp.min_selections)} option(s) for ${grp.name}.`;
    }
    if (count < grp.min_selections || count > grp.max_selections) {
      return `${grp.name} allows between ${grp.min_selections} and ${grp.max_selections} selection(s).`;
    }
  }
  return null;
}

export function generateIdempotencyKey(prefix: string): string {
  const rand =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${rand}`;
}
