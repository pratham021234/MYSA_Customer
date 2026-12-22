"""Pure Decimal-only tax, discount, service-charge, and split calculation engine.

Guarantees:
- Never uses floating point arithmetic.
- Never hardcodes any statutory GST/VAT rate.
- Supports `exclusive` and `inclusive` pricing modes.
- Supports multiple tax components (e.g. CGST/SGST, IGST, or zero-rated/exempt).
- Supports `half_up` and `half_even` rounding deterministically.
- Assigns split rounding remainders deterministically so parts sum exactly to the whole.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from app.core.exceptions import AppError

_QUANT = Decimal("0.01")
_HUNDRED = Decimal("100")


def to_decimal(value: str | int | Decimal, *, field_name: str = "amount") -> Decimal:
    if isinstance(value, float):
        raise AppError(
            code="invalid_decimal_value",
            message=f"Floating-point input is not permitted for {field_name}.",
            status_code=422,
        )
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise AppError(
            code="invalid_decimal_value",
            message=f"Invalid numeric value for {field_name}.",
            status_code=422,
        ) from exc
    if not dec.is_finite():
        raise AppError(
            code="invalid_decimal_value",
            message=f"Non-finite numeric value for {field_name}.",
            status_code=422,
        )
    return dec


def round_money(value: Decimal, rounding_mode: str = "half_up") -> Decimal:
    mode = ROUND_HALF_EVEN if rounding_mode == "half_even" else ROUND_HALF_UP
    return value.quantize(_QUANT, rounding=mode)


def money_str(value: Decimal) -> str:
    return f"{round_money(value)}"


@dataclass(frozen=True)
class TaxComponentRule:
    code: str
    label: str
    rate_percent: Decimal

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "label": self.label,
            "rate_percent": f"{self.rate_percent.quantize(Decimal('0.0001'))}",
        }


@dataclass(frozen=True)
class LineTaxInput:
    line_key: str
    line_subtotal: Decimal  # unit_price * billable_qty (>= 0)
    item_discount: Decimal  # >= 0, <= line_subtotal
    tax_category_code: str | None = None


@dataclass(frozen=True)
class LineTaxResult:
    line_key: str
    line_subtotal: Decimal
    discount_amount: Decimal
    taxable_amount: Decimal
    tax_amount: Decimal
    line_total: Decimal
    components: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class BillTaxResult:
    pricing_mode: str
    rounding_mode: str
    subtotal_amount: Decimal
    discount_amount: Decimal
    taxable_amount: Decimal
    tax_amount: Decimal
    tax_breakdown: list[dict[str, str]]
    service_charge_enabled: bool
    service_charge_label: str | None
    service_charge_amount: Decimal
    rounding_adjustment: Decimal
    grand_total_before_tip: Decimal
    lines: list[LineTaxResult]


def parse_components(raw_components: list[dict[str, Any]] | None) -> list[TaxComponentRule]:
    if not raw_components:
        return []
    parsed: list[TaxComponentRule] = []
    seen_codes: set[str] = set()
    for item in raw_components:
        code = str(item.get("code", "")).strip().upper()
        label = str(item.get("label", code)).strip()
        if not code:
            raise AppError(
                code="invalid_tax_component",
                message="Tax component code must not be empty.",
                status_code=422,
            )
        if code in seen_codes:
            raise AppError(
                code="duplicate_tax_component",
                message=f"Duplicate tax component code '{code}'.",
                status_code=422,
            )
        rate = to_decimal(item.get("rate_percent", "0"), field_name="rate_percent")
        if rate < Decimal("0") or rate > Decimal("100"):
            raise AppError(
                code="invalid_tax_rate",
                message=f"Tax component '{code}' rate_percent must be between 0 and 100.",
                status_code=422,
            )
        seen_codes.add(code)
        parsed.append(TaxComponentRule(code=code, label=label or code, rate_percent=rate))
    return parsed


def resolve_line_components(
    *,
    default_components: list[TaxComponentRule],
    category_overrides: dict[str, Any],
    tax_category_code: str | None,
) -> list[TaxComponentRule]:
    if tax_category_code and tax_category_code in category_overrides:
        override = category_overrides[tax_category_code]
        if isinstance(override, dict):
            if override.get("is_exempt") or override.get("is_zero_rated"):
                return []
            if "components" in override:
                return parse_components(override["components"])
    return default_components


def allocate_bill_discount_across_lines(
    line_nets: list[Decimal], total_bill_discount: Decimal, rounding_mode: str = "half_up"
) -> list[Decimal]:
    """Proportionally allocate a bill-level discount across lines with exact remainder."""
    if not line_nets or total_bill_discount <= Decimal("0.00"):
        return [Decimal("0.00")] * len(line_nets)
    base_sum = sum(line_nets, Decimal("0.00"))
    if base_sum <= Decimal("0.00"):
        return [Decimal("0.00")] * len(line_nets)
    capped = min(total_bill_discount, base_sum)
    allocated: list[Decimal] = []
    running = Decimal("0.00")
    last_nonzero_idx = max(
        (i for i, v in enumerate(line_nets) if v > Decimal("0.00")),
        default=0,
    )
    for idx, net in enumerate(line_nets):
        if net <= Decimal("0.00"):
            allocated.append(Decimal("0.00"))
            continue
        if idx == last_nonzero_idx:
            share = min(capped - running, net)
        else:
            raw_share = (capped * net) / base_sum
            share = min(round_money(raw_share, rounding_mode), net)
        share = max(share, Decimal("0.00"))
        allocated.append(share)
        running += share
    return allocated


def calculate_bill_taxes(
    *,
    lines: list[LineTaxInput],
    bill_discount: Decimal = Decimal("0.00"),
    tax_configured: bool = False,
    pricing_mode: str = "exclusive",
    rounding_mode: str = "half_up",
    default_components_raw: list[dict[str, Any]] | None = None,
    category_overrides_raw: dict[str, Any] | None = None,
    service_charge_enabled: bool = False,
    service_charge_label: str | None = None,
    service_charge_percent: Decimal = Decimal("0.0000"),
) -> BillTaxResult:
    """Compute exact bill totals, line taxes, component rollups, and optional service charge."""
    if pricing_mode not in {"exclusive", "inclusive"}:
        raise AppError(
            code="invalid_pricing_mode",
            message="Tax pricing mode must be 'exclusive' or 'inclusive'.",
            status_code=422,
        )
    if rounding_mode not in {"half_up", "half_even"}:
        raise AppError(
            code="invalid_rounding_mode",
            message="Tax rounding mode must be 'half_up' or 'half_even'.",
            status_code=422,
        )

    default_components = parse_components(default_components_raw) if tax_configured else []
    overrides = category_overrides_raw or {} if tax_configured else {}

    subtotal_sum = Decimal("0.00")
    after_item_disc_list: list[Decimal] = []
    item_disc_list: list[Decimal] = []
    for ln in lines:
        sub = round_money(max(ln.line_subtotal, Decimal("0.00")), rounding_mode)
        idisc = round_money(min(max(ln.item_discount, Decimal("0.00")), sub), rounding_mode)
        subtotal_sum += sub
        item_disc_list.append(idisc)
        after_item_disc_list.append(sub - idisc)

    # Distribute bill-level discount across post-item-discount line values.
    safe_bill_disc = round_money(
        min(max(bill_discount, Decimal("0.00")), sum(after_item_disc_list, Decimal("0.00"))),
        rounding_mode,
    )
    bill_disc_shares = allocate_bill_discount_across_lines(
        after_item_disc_list, safe_bill_disc, rounding_mode
    )

    total_discount = Decimal("0.00")
    total_taxable = Decimal("0.00")
    total_tax = Decimal("0.00")
    component_rollups: dict[str, dict[str, Any]] = {}
    line_results: list[LineTaxResult] = []

    for idx, ln in enumerate(lines):
        sub = round_money(max(ln.line_subtotal, Decimal("0.00")), rounding_mode)
        line_disc = item_disc_list[idx] + bill_disc_shares[idx]
        net_after_disc = max(sub - line_disc, Decimal("0.00"))
        total_discount += line_disc

        comp_rules = (
            resolve_line_components(
                default_components=default_components,
                category_overrides=overrides,
                tax_category_code=ln.tax_category_code,
            )
            if tax_configured
            else []
        )
        sum_rate = sum((c.rate_percent for c in comp_rules), Decimal("0"))
        line_comp_out: list[dict[str, str]] = []
        line_tax_total = Decimal("0.00")

        if net_after_disc == Decimal("0.00") or sum_rate == Decimal("0"):
            taxable_val = net_after_disc
        elif pricing_mode == "exclusive":
            taxable_val = net_after_disc
            for comp in comp_rules:
                ctax = round_money((taxable_val * comp.rate_percent) / _HUNDRED, rounding_mode)
                line_tax_total += ctax
                line_comp_out.append(
                    {
                        "code": comp.code,
                        "label": comp.label,
                        "rate_percent": f"{comp.rate_percent.quantize(Decimal('0.0001'))}",
                        "taxable_amount": money_str(taxable_val),
                        "tax_amount": money_str(ctax),
                    }
                )
                agg = component_rollups.setdefault(
                    f"{comp.code}:{comp.rate_percent}",
                    {
                        "code": comp.code,
                        "label": comp.label,
                        "rate_percent": f"{comp.rate_percent.quantize(Decimal('0.0001'))}",
                        "taxable_amount": Decimal("0.00"),
                        "tax_amount": Decimal("0.00"),
                    },
                )
                agg["taxable_amount"] += taxable_val
                agg["tax_amount"] += ctax
        else:
            # Inclusive pricing: extract taxable base and tax components from net_after_disc.
            divisor = Decimal("1") + (sum_rate / _HUNDRED)
            taxable_val = round_money(net_after_disc / divisor, rounding_mode)
            total_extracted_tax = net_after_disc - taxable_val
            assigned = Decimal("0.00")
            for c_idx, comp in enumerate(comp_rules):
                if c_idx == len(comp_rules) - 1:
                    ctax = total_extracted_tax - assigned
                else:
                    ctax = round_money(
                        (total_extracted_tax * comp.rate_percent) / sum_rate, rounding_mode
                    )
                ctax = max(ctax, Decimal("0.00"))
                assigned += ctax
                line_tax_total += ctax
                line_comp_out.append(
                    {
                        "code": comp.code,
                        "label": comp.label,
                        "rate_percent": f"{comp.rate_percent.quantize(Decimal('0.0001'))}",
                        "taxable_amount": money_str(taxable_val),
                        "tax_amount": money_str(ctax),
                    }
                )
                agg = component_rollups.setdefault(
                    f"{comp.code}:{comp.rate_percent}",
                    {
                        "code": comp.code,
                        "label": comp.label,
                        "rate_percent": f"{comp.rate_percent.quantize(Decimal('0.0001'))}",
                        "taxable_amount": Decimal("0.00"),
                        "tax_amount": Decimal("0.00"),
                    },
                )
                agg["taxable_amount"] += taxable_val
                agg["tax_amount"] += ctax

        line_total = (
            net_after_disc + line_tax_total
            if pricing_mode == "exclusive"
            else net_after_disc
        )
        total_taxable += taxable_val
        total_tax += line_tax_total
        line_results.append(
            LineTaxResult(
                line_key=ln.line_key,
                line_subtotal=sub,
                discount_amount=line_disc,
                taxable_amount=taxable_val,
                tax_amount=line_tax_total,
                line_total=line_total,
                components=line_comp_out,
            )
        )

    # Optional service charge (explicitly opt-in; calculated on net taxable base)
    svc_amount = Decimal("0.00")
    svc_label_out: str | None = None
    if service_charge_enabled and service_charge_percent > Decimal("0"):
        svc_amount = round_money(
            (total_taxable * service_charge_percent) / _HUNDRED, rounding_mode
        )
        svc_label_out = (service_charge_label or "Service Charge").strip()

    grand_total = total_taxable + total_tax + svc_amount
    rounding_adj = Decimal("0.00")

    breakdown_out = [
        {
            "code": v["code"],
            "label": v["label"],
            "rate_percent": v["rate_percent"],
            "taxable_amount": money_str(v["taxable_amount"]),
            "tax_amount": money_str(v["tax_amount"]),
        }
        for v in component_rollups.values()
    ]

    return BillTaxResult(
        pricing_mode=pricing_mode,
        rounding_mode=rounding_mode,
        subtotal_amount=round_money(subtotal_sum, rounding_mode),
        discount_amount=round_money(total_discount, rounding_mode),
        taxable_amount=round_money(total_taxable, rounding_mode),
        tax_amount=round_money(total_tax, rounding_mode),
        tax_breakdown=breakdown_out,
        service_charge_enabled=bool(service_charge_enabled and svc_amount > Decimal("0.00")),
        service_charge_label=svc_label_out if svc_amount > Decimal("0.00") else None,
        service_charge_amount=svc_amount,
        rounding_adjustment=rounding_adj,
        grand_total_before_tip=round_money(grand_total, rounding_mode),
        lines=line_results,
    )


def split_amount_equally(
    total: Decimal, parts: int, rounding_mode: str = "half_up"
) -> list[Decimal]:
    """Split a Decimal total into `parts` shares; deterministic remainder on the last share."""
    if parts < 2:
        raise AppError(
            code="invalid_split_count",
            message="Equal split requires at least 2 parts.",
            status_code=422,
        )
    if total <= Decimal("0.00"):
        raise AppError(
            code="invalid_split_total",
            message="Cannot split a zero or negative bill.",
            status_code=422,
        )
    base = round_money(total / Decimal(parts), rounding_mode)
    # Prevent negative remainder if rounding up pushed base * (parts - 1) above total.
    if base * (parts - 1) > total:
        base = (total // Decimal(parts) * _QUANT) if total >= Decimal("0.01") else Decimal("0.00")
        base = round_money(
            Decimal(int((total * Decimal("100")) // Decimal(parts))) / _HUNDRED,
            rounding_mode,
        )
    shares = [base] * (parts - 1)
    remainder = total - sum(shares, Decimal("0.00"))
    shares.append(round_money(remainder, rounding_mode))
    return shares
