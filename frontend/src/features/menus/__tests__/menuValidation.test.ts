import { describe, expect, it } from "vitest";

import {
  isValidNonNegativeMoney,
  normalizeDecimalInput,
  validateAllergenConfiguration,
  validateItemPricing,
  validateModifierGroupRules,
} from "../validation";

describe("Menu & Catalog validation helpers", () => {
  it("validates exact non-negative decimal prices", () => {
    expect(isValidNonNegativeMoney("0")).toBe(true);
    expect(isValidNonNegativeMoney("320.50")).toBe(true);
    expect(isValidNonNegativeMoney("-1.00")).toBe(false);
    expect(isValidNonNegativeMoney("12.345")).toBe(false);
    expect(isValidNonNegativeMoney("abc")).toBe(false);
    expect(normalizeDecimalInput("450")).toBe("450.00");
    expect(normalizeDecimalInput("450.5")).toBe("450.50");
  });

  it("enforces exclusive base vs variant pricing rules", () => {
    expect(
      validateItemPricing({ hasVariants: false, basePrice: "299.00", variants: [] }),
    ).toBeNull();
    expect(
      validateItemPricing({ hasVariants: false, basePrice: "", variants: [] }),
    ).toMatch(/base price/i);
    expect(
      validateItemPricing({ hasVariants: true, basePrice: "", variants: [] }),
    ).toMatch(/at least one variant/i);
    expect(
      validateItemPricing({
        hasVariants: true,
        basePrice: "",
        variants: [
          { name: "Regular", price: "400.00", is_default: true },
          { name: "Large", price: "550.00", is_default: true },
        ],
      }),
    ).toMatch(/At most one variant/i);
    expect(
      validateItemPricing({
        hasVariants: true,
        basePrice: "",
        variants: [
          { name: "Regular", price: "400.00", is_default: true },
          { name: "Large", price: "550.00", is_default: false },
        ],
      }),
    ).toBeNull();
  });

  it("enforces honest allergen status semantics", () => {
    expect(validateAllergenConfiguration("unknown", [])).toBeNull();
    expect(validateAllergenConfiguration("none_declared", [])).toBeNull();
    expect(validateAllergenConfiguration("declared", ["milk"])).toBeNull();
    expect(validateAllergenConfiguration("declared", [])).toMatch(/at least one/i);
    expect(validateAllergenConfiguration("unknown", ["milk"])).toMatch(/cleared/i);
  });

  it("validates modifier group selection constraints and price adjustments", () => {
    expect(
      validateModifierGroupRules({
        name: "Spice Level",
        selectionType: "single",
        isRequired: true,
        minSelections: 1,
        maxSelections: 1,
        options: [
          { name: "Mild", price_adjustment: "0.00" },
          { name: "Hot", price_adjustment: "25.50" },
        ],
      }),
    ).toBeNull();

    expect(
      validateModifierGroupRules({
        name: "Bad Single",
        selectionType: "single",
        isRequired: false,
        minSelections: 0,
        maxSelections: 2,
        options: [],
      }),
    ).toMatch(/equal to 1/i);

    expect(
      validateModifierGroupRules({
        name: "Bad Required",
        selectionType: "multiple",
        isRequired: true,
        minSelections: 0,
        maxSelections: 3,
        options: [],
      }),
    ).toMatch(/at least 1/i);
  });
});
