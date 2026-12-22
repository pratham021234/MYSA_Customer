import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CustomerMenuView } from "../CustomerMenuView";
import type { PublicCustomerMenuResponse } from "@/types/qr";

const BASE_VENUE = {
  brand_name: "Maison Test",
  branch_name: "Flagship",
  city: "Bengaluru",
  state_region: "Karnataka",
  timezone: "Asia/Kolkata",
  currency_code: "INR",
};

describe("CustomerMenuView", () => {
  it("renders empty/unpublished state honestly without fake items", () => {
    const data: PublicCustomerMenuResponse = {
      public_reference: "pub-ref-1",
      session_expires_at: "2026-12-22T12:00:00Z",
      venue: BASE_VENUE,
      table: { label: "Table 4", area_section: "Terrace" },
      menu: null,
      unavailable_reason: "no_published_menu",
    };
    render(<CustomerMenuView data={data} />);
    expect(screen.getByText("Maison Test")).toBeInTheDocument();
    expect(screen.getByText(/Table 4/)).toBeInTheDocument();
    expect(screen.getByText("No published menu yet")).toBeInTheDocument();
  });

  it("renders variants, dietary tags, honest allergen states, and unavailable items", () => {
    const data: PublicCustomerMenuResponse = {
      public_reference: "pub-ref-2",
      session_expires_at: "2026-12-22T12:00:00Z",
      venue: BASE_VENUE,
      table: { label: "Table 1", area_section: null },
      menu: {
        name: "All-Day Dining",
        description: null,
        menu_type: "all_day",
        locale: "en-IN",
        timezone: "Asia/Kolkata",
        currency_code: "INR",
        published_version_number: 2,
        published_at: "2026-12-22T09:00:00Z",
        selection_rule: "branch_assignment_order",
        categories: [
          {
            name: "Plates",
            description: "Crafted fresh",
            items: [
              {
                item_ref: "i000000000000001",
                name: "Margherita",
                short_description: "Wood-fired sourdough",
                full_description: null,
                has_variants: true,
                base_price: null,
                currency_code: "INR",
                prep_time_minutes: 15,
                availability_status: "available",
                availability_reason: null,
                allergen_status: "declared",
                dietary_labels: ["vegetarian"],
                allergen_codes: ["milk", "wheat"],
                variants: [
                  { variant_ref: "v000000000000001", name: "Regular", price: "450.00", is_default: true },
                  { variant_ref: "v000000000000002", name: "Large", price: "620.00", is_default: false },
                ],
                modifier_groups: [],
              },
              {
                item_ref: "i000000000000002",
                name: "Chef Special",
                short_description: "Seasonal tasting dish",
                full_description: null,
                has_variants: false,
                base_price: "780.00",
                currency_code: "INR",
                prep_time_minutes: null,
                availability_status: "temporarily_unavailable",
                availability_reason: "Sold out",
                allergen_status: "unknown",
                dietary_labels: [],
                allergen_codes: [],
                variants: [],
                modifier_groups: [],
              },
            ],
          },
        ],
      },
      unavailable_reason: null,
    };

    render(<CustomerMenuView data={data} />);
    expect(screen.getByText("All-Day Dining · v2")).toBeInTheDocument();
    expect(screen.getByText("Margherita")).toBeInTheDocument();
    expect(screen.getByText("INR 450.00")).toBeInTheDocument();
    expect(screen.getByText("Contains: Milk, Wheat")).toBeInTheDocument();
    expect(screen.getByText(/Currently unavailable — Sold out/)).toBeInTheDocument();
    expect(screen.getByText("Allergens: unverified — ask staff")).toBeInTheDocument();
  });
});
