import type { AllergenStatus, ModifierSelectionType } from "@/types/menu";

const MONEY_REGEX = /^\d{1,10}(\.\d{1,2})?$/;
const SIGNED_MONEY_REGEX = /^-?\d{1,10}(\.\d{1,2})?$/;

export function isValidNonNegativeMoney(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed || !MONEY_REGEX.test(trimmed)) return false;
  return true;
}

export function isValidSignedMoney(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed || !SIGNED_MONEY_REGEX.test(trimmed)) return false;
  return true;
}

export function normalizeDecimalInput(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  if (!trimmed.includes(".")) return `${trimmed}.00`;
  const [intPart, fracPart = ""] = trimmed.split(".");
  return `${intPart}.${fracPart.padEnd(2, "0").slice(0, 2)}`;
}

export function validateItemPricing(params: {
  hasVariants: boolean;
  basePrice: string;
  variants: Array<{ name: string; price: string; is_default?: boolean }>;
}): string | null {
  if (!params.hasVariants) {
    if (!isValidNonNegativeMoney(params.basePrice)) {
      return "Enter a valid non-negative base price with up to 2 decimal places.";
    }
    return null;
  }
  if (params.variants.length === 0) {
    return "Add at least one variant when variant pricing is enabled.";
  }
  let defaults = 0;
  for (const v of params.variants) {
    if (!v.name.trim()) return "Each variant must have a name.";
    if (!isValidNonNegativeMoney(v.price)) {
      return `Variant "${v.name.trim()}" must have a valid non-negative price (up to 2 decimals).`;
    }
    if (v.is_default) defaults += 1;
  }
  if (defaults > 1) return "At most one variant can be marked as default.";
  return null;
}

export function validateAllergenConfiguration(
  status: AllergenStatus,
  codes: string[],
): string | null {
  if (status === "declared" && codes.length === 0) {
    return "Select at least one allergen code when status is 'declared'.";
  }
  if (status !== "declared" && codes.length > 0) {
    return "Allergen codes must be cleared unless status is 'declared'.";
  }
  return null;
}

export function validateModifierGroupRules(params: {
  name: string;
  selectionType: ModifierSelectionType;
  isRequired: boolean;
  minSelections: number;
  maxSelections: number;
  options: Array<{ name: string; price_adjustment: string }>;
}): string | null {
  if (!params.name.trim()) return "Modifier group name is required.";
  if (params.minSelections < 0) return "Minimum selections cannot be negative.";
  if (params.maxSelections < 1) return "Maximum selections must be at least 1.";
  if (params.maxSelections < params.minSelections) {
    return "Maximum selections must be greater than or equal to minimum selections.";
  }
  if (params.isRequired && params.minSelections < 1) {
    return "Required modifier groups must have minimum selections of at least 1.";
  }
  if (params.selectionType === "single" && params.maxSelections !== 1) {
    return "Single-select modifier groups must have maximum selections equal to 1.";
  }
  for (const opt of params.options) {
    if (!opt.name.trim()) return "Each modifier option must have a name.";
    if (!isValidSignedMoney(opt.price_adjustment)) {
      return `Option "${opt.name.trim()}" price adjustment must have at most 2 decimal places.`;
    }
  }
  return null;
}

export function formatLabel(raw: string): string {
  return raw
    .split("_")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}
