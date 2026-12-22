import { describe, expect, it } from "vitest";

import type { PublicMenuItem } from "@/types/qr";

import {
  cartSubtotalMinorUnits,
  formatMinorUnits,
  moneyToMinorUnits,
  validateModifierSelectionsForItem,
} from "../cartPricing";

describe("cartPricing helpers", () => {
  it("converts decimal strings to integer minor units without floating-point drift", () => {
    expect(moneyToMinorUnits("0.10") + moneyToMinorUnits("0.20")).toBe(30);
    expect(formatMinorUnits(30)).toBe("0.30");
    expect(moneyToMinorUnits("320.50")).toBe(32050);
    expect(formatMinorUnits(32050)).toBe("320.50");
    expect(moneyToMinorUnits("-15.25")).toBe(-1525);
    expect(formatMinorUnits(-1525)).toBe("-15.25");
  });

  it("computes cart subtotal accurately in minor units", () => {
    const subtotal = cartSubtotalMinorUnits([
      {
        cart_line_id: "1",
        item_ref: "i1",
        item_name: "Dish A",
        variant_ref: null,
        variant_name: null,
        modifier_option_refs: [],
        modifier_labels: [],
        unit_price_cents: 19950,
        currency_code: "INR",
        quantity: 3,
        note: "",
      },
      {
        cart_line_id: "2",
        item_ref: "i2",
        item_name: "Dish B",
        variant_ref: "v1",
        variant_name: "Large",
        modifier_option_refs: ["o1"],
        modifier_labels: ["Extra Cheese"],
        unit_price_cents: 45000,
        currency_code: "INR",
        quantity: 2,
        note: "",
      },
    ]);
    expect(formatMinorUnits(subtotal)).toBe("1498.50");
  });

  it("enforces required and min/max modifier rules client-side", () => {
    const item: PublicMenuItem = {
      item_ref: "i1",
      name: "Pizza",
      short_description: null,
      full_description: null,
      has_variants: false,
      base_price: "400.00",
      currency_code: "INR",
      prep_time_minutes: 15,
      availability_status: "available",
      availability_reason: null,
      allergen_status: "unknown",
      dietary_labels: [],
      allergen_codes: [],
      variants: [],
      modifier_groups: [
        {
          group_ref: "g1",
          name: "Crust",
          description: null,
          selection_type: "single",
          is_required: true,
          min_selections: 1,
          max_selections: 1,
          options: [
            { option_ref: "o1", name: "Thin", price_adjustment: "0.00", is_default: false },
            { option_ref: "o2", name: "Pan", price_adjustment: "50.00", is_default: false },
          ],
        },
      ],
    };

    expect(validateModifierSelectionsForItem(item, [])).toMatch(/Select at least 1/i);
    expect(validateModifierSelectionsForItem(item, ["o1"])).toBeNull();
    expect(validateModifierSelectionsForItem(item, ["o1", "o2"])).toMatch(/between 1 and 1/i);
  });
});
