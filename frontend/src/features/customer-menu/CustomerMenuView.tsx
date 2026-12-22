"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { buildApiV1Url } from "@/config/env";
import { formatLabel } from "@/features/menus/validation";
import { ApiClientError } from "@/lib/api/client";
import {
  cancelGuestOrderItem,
  confirmGuestOrder,
  listGuestOrders,
  requestPostDispatchCancellation,
  submitGuestOrder,
  validateGuestCart,
} from "@/lib/api/orders";
import type {
  CartLineDraft,
  CartValidateResponse,
  PublicOrderItemResponse,
  PublicOrderResponse,
} from "@/types/order";
import type { PublicCustomerMenuResponse, PublicMenuItem } from "@/types/qr";

import {
  cartSubtotalMinorUnits,
  formatMinorUnits,
  generateIdempotencyKey,
  moneyToMinorUnits,
  validateModifierSelectionsForItem,
} from "./cartPricing";
import { CustomerBillingPanel } from "./CustomerBillingPanel";
import styles from "./CustomerMenuView.module.css";

interface CustomerMenuViewProps {
  data: PublicCustomerMenuResponse;
}

type ViewMode = "menu" | "cart" | "orders" | "bill";

export function CustomerMenuView({ data }: CustomerMenuViewProps) {
  const storageKey = `mysa:cart:${data.public_reference}`;
  const [mode, setMode] = useState<ViewMode>("menu");
  const [selectedCategory, setSelectedCategory] = useState<string>("all");
  const [search, setSearch] = useState("");

  // Cart & checkout state (hydrated lazily from guest-session-scoped sessionStorage)
  const [cart, setCart] = useState<CartLineDraft[]>(() => {
    if (typeof window === "undefined") return [];
    try {
      const raw = window.sessionStorage.getItem(`mysa:cart:${data.public_reference}`);
      if (!raw) return [];
      const parsed = JSON.parse(raw) as unknown;
      return Array.isArray(parsed) ? (parsed as CartLineDraft[]) : [];
    } catch {
      return [];
    }
  });
  const [validatedCart, setValidatedCart] = useState<CartValidateResponse | null>(null);
  const [orderNote, setOrderNote] = useState("");
  const [submitIdempKey, setSubmitIdempKey] = useState<string>(() =>
    generateIdempotencyKey("ord"),
  );
  const [pendingOrder, setPendingOrder] = useState<PublicOrderResponse | null>(null);

  // Add-to-cart item modal state
  const [activeItem, setActiveItem] = useState<PublicMenuItem | null>(null);
  const [selVariantRef, setSelVariantRef] = useState<string | null>(null);
  const [selOptionRefs, setSelOptionRefs] = useState<string[]>([]);
  const [selQty, setSelQty] = useState(1);
  const [selNote, setSelNote] = useState("");

  // Orders & cancellation state
  const [orders, setOrders] = useState<PublicOrderResponse[]>([]);
  const [cancelTarget, setCancelTarget] = useState<{
    orderRef: string;
    item: PublicOrderItemResponse;
    mode: "direct" | "request";
  } | null>(null);
  const [cancelQty, setCancelQty] = useState(1);
  const [cancelReason, setCancelReason] = useState("");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const persistCart = useCallback(
    (next: CartLineDraft[]) => {
      setCart(next);
      setValidatedCart(null);
      setSubmitIdempKey(generateIdempotencyKey("ord"));
      try {
        window.sessionStorage.setItem(storageKey, JSON.stringify(next));
      } catch {
        // Non-fatal.
      }
    },
    [storageKey],
  );

  const loadOrders = useCallback(async () => {
    try {
      const list = await listGuestOrders();
      setOrders(list);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not load your orders.");
    }
  }, []);

  // Guest-cookie-scoped live SSE stream + graceful fallback when viewing My Orders.
  useEffect(() => {
    if (mode !== "orders" || typeof EventSource === "undefined") return;
    const url = buildApiV1Url("/public/orders/stream");
    const es = new EventSource(url, { withCredentials: true });
    es.addEventListener("update", () => {
      loadOrders().catch(() => {});
    });
    const poll = window.setInterval(() => {
      loadOrders().catch(() => {});
    }, 15000);
    return () => {
      es.close();
      window.clearInterval(poll);
    };
  }, [mode, loadOrders]);

  const categories = useMemo(() => data.menu?.categories ?? [], [data.menu]);
  const showSearch = useMemo(() => {
    const count = categories.reduce((sum, c) => sum + c.items.length, 0);
    return count >= 6;
  }, [categories]);

  const filteredCategories = useMemo(() => {
    const q = search.trim().toLowerCase();
    return categories
      .filter((c) => selectedCategory === "all" || c.name === selectedCategory)
      .map((c) => ({
        ...c,
        items: q
          ? c.items.filter(
              (it) =>
                it.name.toLowerCase().includes(q) ||
                (it.short_description ?? "").toLowerCase().includes(q) ||
                (it.full_description ?? "").toLowerCase().includes(q),
            )
          : c.items,
      }))
      .filter((c) => c.items.length > 0);
  }, [categories, selectedCategory, search]);

  function openItemSheet(item: PublicMenuItem) {
    setError(null);
    setNotice(null);
    setActiveItem(item);
    const defaultVar = item.variants.find((v) => v.is_default) ?? item.variants[0] ?? null;
    setSelVariantRef(item.has_variants ? (defaultVar?.variant_ref ?? null) : null);
    const defaultOpts: string[] = [];
    for (const grp of item.modifier_groups) {
      for (const opt of grp.options) {
        if (opt.is_default) defaultOpts.push(opt.option_ref);
      }
    }
    setSelOptionRefs(defaultOpts);
    setSelQty(1);
    setSelNote("");
  }

  function toggleModifierOption(groupRef: string, optionRef: string) {
    if (!activeItem) return;
    const grp = activeItem.modifier_groups.find((g) => g.group_ref === groupRef);
    if (!grp) return;
    if (grp.selection_type === "single") {
      const siblingRefs = new Set(grp.options.map((o) => o.option_ref));
      const kept = selOptionRefs.filter((r) => !siblingRefs.has(r));
      setSelOptionRefs([...kept, optionRef]);
    } else {
      setSelOptionRefs((prev) =>
        prev.includes(optionRef) ? prev.filter((r) => r !== optionRef) : [...prev, optionRef],
      );
    }
  }

  function handleAddToCart() {
    if (!activeItem) return;
    if (activeItem.has_variants && !selVariantRef) {
      setError("Please select a size/variant.");
      return;
    }
    const modErr = validateModifierSelectionsForItem(activeItem, selOptionRefs);
    if (modErr) {
      setError(modErr);
      return;
    }

    const chosenVar = activeItem.variants.find((v) => v.variant_ref === selVariantRef) ?? null;
    let unitCents = chosenVar
      ? moneyToMinorUnits(chosenVar.price)
      : moneyToMinorUnits(activeItem.base_price);

    const modLabels: string[] = [];
    for (const grp of activeItem.modifier_groups) {
      for (const opt of grp.options) {
        if (selOptionRefs.includes(opt.option_ref)) {
          unitCents += moneyToMinorUnits(opt.price_adjustment);
          modLabels.push(opt.name);
        }
      }
    }

    const newLine: CartLineDraft = {
      cart_line_id: generateIdempotencyKey("ln"),
      item_ref: activeItem.item_ref,
      item_name: activeItem.name,
      variant_ref: chosenVar?.variant_ref ?? null,
      variant_name: chosenVar?.name ?? null,
      modifier_option_refs: [...selOptionRefs].sort(),
      modifier_labels: modLabels,
      unit_price_cents: unitCents,
      currency_code: activeItem.currency_code,
      quantity: selQty,
      note: selNote.trim(),
    };
    persistCart([...cart, newLine]);
    setActiveItem(null);
    setError(null);
    setNotice(`Added "${newLine.item_name}" to cart.`);
  }

  function toPayloadLines() {
    return cart.map((ln) => ({
      item_ref: ln.item_ref,
      variant_ref: ln.variant_ref,
      modifier_option_refs: ln.modifier_option_refs,
      quantity: ln.quantity,
      note: ln.note.trim() || null,
    }));
  }

  async function handleValidateCart() {
    if (!data.menu || cart.length === 0) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await validateGuestCart({
        expected_menu_version_number: data.menu.published_version_number,
        lines: toPayloadLines(),
      });
      setValidatedCart(res);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not validate cart.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSubmitOrder() {
    if (!data.menu || cart.length === 0) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const order = await submitGuestOrder({
        idempotency_key: submitIdempKey,
        expected_menu_version_number: data.menu.published_version_number,
        lines: toPayloadLines(),
        customer_note: orderNote.trim() || null,
      });
      setPendingOrder(order);
      setNotice(`Order ${order.order_number} submitted. Please confirm to finalize.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not submit order.");
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirmOrder() {
    if (!pendingOrder) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const confirmed = await confirmGuestOrder(pendingOrder.order_ref);
      setPendingOrder(null);
      setOrderNote("");
      persistCart([]);
      setNotice(
        `Order ${confirmed.order_number} confirmed. Direct cancellation is available for 2 minutes before dispatch.`,
      );
      await loadOrders();
      setMode("orders");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not confirm order.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCancelSubmit() {
    if (!cancelTarget) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (cancelTarget.mode === "direct") {
        const updated = await cancelGuestOrderItem(
          cancelTarget.orderRef,
          cancelTarget.item.item_ref,
          {
            idempotency_key: generateIdempotencyKey("cn"),
            quantity: cancelQty,
            reason: cancelReason.trim() || null,
          },
        );
        setOrders((prev) =>
          prev.map((o) => (o.order_ref === updated.order_ref ? updated : o)),
        );
        setNotice(
          `Cancelled ${cancelQty} × ${cancelTarget.item.item_name}. Order updated.`,
        );
      } else {
        if (cancelReason.trim().length < 3) {
          setError("Please enter a short reason for your cancellation request.");
          setBusy(false);
          return;
        }
        const updated = await requestPostDispatchCancellation(
          cancelTarget.orderRef,
          cancelTarget.item.item_ref,
          {
            idempotency_key: generateIdempotencyKey("cr"),
            quantity: cancelQty,
            reason: cancelReason.trim(),
          },
        );
        setOrders((prev) =>
          prev.map((o) => (o.order_ref === updated.order_ref ? updated : o)),
        );
        setNotice("Cancellation request submitted for staff review.");
      }
      setCancelTarget(null);
      setCancelReason("");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Cancellation action failed.");
    } finally {
      setBusy(false);
    }
  }

  const totalItemsInCart = cart.reduce((sum, ln) => sum + ln.quantity, 0);
  const cartSubtotalStr = formatMinorUnits(cartSubtotalMinorUnits(cart));

  return (
    <div className={styles.page}>
      <header className={styles.hero}>
        <div className={styles.heroInner}>
          <p className={styles.eyebrow}>MYSA Digital Menu</p>
          <h1 className={styles.brandName}>{data.venue.brand_name}</h1>
          <p className={styles.venueMeta}>
            {data.venue.branch_name} · {data.venue.city}, {data.venue.state_region}
          </p>
          <div className={styles.metaPills}>
            {data.table ? (
              <span className={`${styles.pill} ${styles.pillAccent}`}>
                {data.table.label}
                {data.table.area_section ? ` · ${data.table.area_section}` : ""}
              </span>
            ) : null}
            {data.menu ? (
              <span className={styles.pill}>
                {data.menu.name} · v{data.menu.published_version_number}
              </span>
            ) : null}
          </div>
          {data.menu ? (
            <div className={styles.modeTabs} role="tablist" aria-label="Customer menu navigation">
              <button
                type="button"
                className={mode === "menu" ? styles.modeBtnActive : styles.modeBtn}
                onClick={() => {
                  setMode("menu");
                  setError(null);
                }}
              >
                Menu
              </button>
              <button
                type="button"
                className={mode === "cart" ? styles.modeBtnActive : styles.modeBtn}
                onClick={() => {
                  setMode("cart");
                  setError(null);
                }}
              >
                Cart ({totalItemsInCart})
              </button>
              <button
                type="button"
                className={mode === "orders" ? styles.modeBtnActive : styles.modeBtn}
                onClick={() => {
                  setMode("orders");
                  setError(null);
                  loadOrders();
                }}
              >
                My Orders
              </button>
              <button
                type="button"
                className={mode === "bill" ? styles.modeBtnActive : styles.modeBtn}
                onClick={() => {
                  setMode("bill");
                  setError(null);
                }}
              >
                My Bill
              </button>
            </div>
          ) : null}
        </div>
      </header>

      {mode === "menu" && data.menu && categories.length > 0 ? (
        <nav className={styles.stickyNav} aria-label="Menu categories">
          <div className={styles.stickyInner}>
            <div className={styles.catRail} role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={selectedCategory === "all"}
                className={
                  selectedCategory === "all" ? styles.catChipActive : styles.catChip
                }
                onClick={() => setSelectedCategory("all")}
              >
                All
              </button>
              {categories.map((cat) => (
                <button
                  key={cat.name}
                  type="button"
                  role="tab"
                  aria-selected={selectedCategory === cat.name}
                  className={
                    selectedCategory === cat.name ? styles.catChipActive : styles.catChip
                  }
                  onClick={() => setSelectedCategory(cat.name)}
                >
                  {cat.name}
                </button>
              ))}
            </div>
            {showSearch ? (
              <input
                type="search"
                className={styles.searchInput}
                placeholder="Search dishes…"
                aria-label="Search menu items"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            ) : null}
          </div>
        </nav>
      ) : null}

      <main className={styles.main}>
        {error ? (
          <div className={styles.alertError} role="alert">
            {error}
          </div>
        ) : null}
        {notice ? (
          <div className={styles.alertOk} role="status">
            {notice}
          </div>
        ) : null}

        {mode === "menu" ? (
          !data.menu || categories.length === 0 ? (
            <div className={styles.stateCard} role="status">
              <p className={styles.eyebrow}>Menu Unavailable</p>
              <h2 className={styles.categoryTitle}>No published menu yet</h2>
              <p className={styles.venueMeta}>
                This restaurant has not published a digital menu for this venue yet. Please ask
                your host for assistance.
              </p>
            </div>
          ) : filteredCategories.length === 0 ? (
            <div className={styles.stateCard} role="status">
              <h2 className={styles.categoryTitle}>No matching dishes</h2>
              <p className={styles.venueMeta}>
                Try clearing your search or selecting another category.
              </p>
            </div>
          ) : (
            filteredCategories.map((cat) => (
              <section key={cat.name} className={styles.categorySection}>
                <h2 className={styles.categoryTitle}>{cat.name}</h2>
                {cat.description ? (
                  <p className={styles.categoryDesc}>{cat.description}</p>
                ) : null}
                <div className={styles.itemsList}>
                  {cat.items.map((item) => {
                    const unavailable = item.availability_status === "temporarily_unavailable";
                    return (
                      <article
                        key={`${cat.name}-${item.item_ref}`}
                        className={`${styles.itemCard} ${
                          unavailable ? styles.itemCardUnavailable : ""
                        }`}
                      >
                        <div className={styles.itemHeader}>
                          <h3 className={styles.itemName}>{item.name}</h3>
                          {!item.has_variants && item.base_price !== null ? (
                            <span className={styles.price}>
                              {item.currency_code} {item.base_price}
                            </span>
                          ) : null}
                        </div>

                        {unavailable ? (
                          <span className={styles.unavailableNote}>
                            Currently unavailable
                            {item.availability_reason ? ` — ${item.availability_reason}` : ""}
                          </span>
                        ) : null}

                        {item.short_description ? (
                          <p className={styles.itemDesc}>{item.short_description}</p>
                        ) : null}

                        {item.has_variants && item.variants.length > 0 ? (
                          <div className={styles.infoBlock}>
                            <span className={styles.infoLabel}>Sizes &amp; options</span>
                            {item.variants.map((v) => (
                              <div key={v.variant_ref} className={styles.variantRow}>
                                <span>
                                  {v.name}
                                  {v.is_default ? " (Standard)" : ""}
                                </span>
                                <span className={styles.price}>
                                  {item.currency_code} {v.price}
                                </span>
                              </div>
                            ))}
                          </div>
                        ) : null}

                        <div className={styles.tagRow}>
                          {item.dietary_labels.map((lbl) => (
                            <span key={lbl} className={styles.tagDietary}>
                              {formatLabel(lbl)}
                            </span>
                          ))}
                          {item.allergen_status === "declared" &&
                          item.allergen_codes.length > 0 ? (
                            <span className={styles.tagAllergen}>
                              Contains: {item.allergen_codes.map(formatLabel).join(", ")}
                            </span>
                          ) : item.allergen_status === "none_declared" ? (
                            <span className={styles.tagUnknown}>No allergens declared</span>
                          ) : (
                            <span className={styles.tagUnknown}>
                              Allergens: unverified — ask staff
                            </span>
                          )}
                        </div>

                        {!unavailable ? (
                          <div className={styles.actionRow}>
                            <button
                              type="button"
                              className={styles.secondaryBtn}
                              onClick={() => openItemSheet(item)}
                            >
                              Add to cart
                            </button>
                          </div>
                        ) : null}
                      </article>
                    );
                  })}
                </div>
              </section>
            ))
          )
        ) : null}

        {mode === "cart" ? (
          pendingOrder ? (
            <div className={styles.orderCard}>
              <p className={styles.eyebrow}>Explicit Confirmation Required</p>
              <h2 className={styles.categoryTitle}>
                Review Order {pendingOrder.order_number}
              </h2>
              <p className={styles.venueMeta}>
                {data.venue.brand_name} · {data.venue.branch_name}
                {pendingOrder.table_label ? ` · ${pendingOrder.table_label}` : ""}
              </p>
              {pendingOrder.items.map((it) => (
                <div key={it.item_ref} className={styles.summaryRow}>
                  <span>
                    {it.quantity_ordered} × {it.item_name}
                    {it.variant_name ? ` (${it.variant_name})` : ""}
                  </span>
                  <span className={styles.price}>
                    {pendingOrder.currency_code} {it.line_subtotal}
                  </span>
                </div>
              ))}
              <div className={styles.summaryTotal}>
                <span>Total</span>
                <span>
                  {pendingOrder.currency_code} {pendingOrder.total_amount}
                </span>
              </div>
              <div className={styles.policyBox}>
                <strong>Cancellation policy:</strong> Orders are NOT dispatched until you
                explicitly confirm below. After confirmation, direct item or partial-quantity
                cancellation is allowed for 2 minutes before staff dispatch.{" "}
                {pendingOrder.tax_disclosure}
              </div>
              <div className={styles.actionRow}>
                <button
                  type="button"
                  className={styles.primaryBtn}
                  disabled={busy}
                  onClick={handleConfirmOrder}
                >
                  {busy ? "Confirming…" : "Confirm order"}
                </button>
                <button
                  type="button"
                  className={styles.secondaryBtn}
                  onClick={() => {
                    setPendingOrder(null);
                    setMode("orders");
                    loadOrders();
                  }}
                >
                  Review later
                </button>
              </div>
            </div>
          ) : cart.length === 0 ? (
            <div className={styles.stateCard}>
              <h2 className={styles.categoryTitle}>Your cart is empty</h2>
              <p className={styles.venueMeta}>
                Browse the menu to add dishes to your independent guest cart.
              </p>
              <div>
                <button
                  type="button"
                  className={styles.primaryBtn}
                  onClick={() => setMode("menu")}
                >
                  Browse menu
                </button>
              </div>
            </div>
          ) : (
            <div className={styles.orderCard}>
              <div className={styles.itemHeader}>
                <h2 className={styles.categoryTitle}>Your Cart</h2>
                <button
                  type="button"
                  className={styles.secondaryBtn}
                  onClick={() => persistCart([])}
                >
                  Clear cart
                </button>
              </div>
              {cart.map((ln) => (
                <div key={ln.cart_line_id} className={styles.infoBlock}>
                  <div className={styles.itemHeader}>
                    <div>
                      <strong>{ln.item_name}</strong>
                      {ln.variant_name ? ` (${ln.variant_name})` : ""}
                      {ln.modifier_labels.length > 0 ? (
                        <div className={styles.venueMeta}>{ln.modifier_labels.join(", ")}</div>
                      ) : null}
                      {ln.note ? <div className={styles.venueMeta}>Note: {ln.note}</div> : null}
                    </div>
                    <span className={styles.price}>
                      {ln.currency_code}{" "}
                      {formatMinorUnits(ln.unit_price_cents * ln.quantity)}
                    </span>
                  </div>
                  <div className={styles.actionRow}>
                    <div className={styles.qtyControls}>
                      <button
                        type="button"
                        className={styles.qtyBtn}
                        aria-label={`Decrease ${ln.item_name}`}
                        onClick={() => {
                          if (ln.quantity <= 1) {
                            persistCart(cart.filter((x) => x.cart_line_id !== ln.cart_line_id));
                          } else {
                            persistCart(
                              cart.map((x) =>
                                x.cart_line_id === ln.cart_line_id
                                  ? { ...x, quantity: x.quantity - 1 }
                                  : x,
                              ),
                            );
                          }
                        }}
                      >
                        −
                      </button>
                      <span>{ln.quantity}</span>
                      <button
                        type="button"
                        className={styles.qtyBtn}
                        aria-label={`Increase ${ln.item_name}`}
                        onClick={() =>
                          persistCart(
                            cart.map((x) =>
                              x.cart_line_id === ln.cart_line_id
                                ? { ...x, quantity: x.quantity + 1 }
                                : x,
                            ),
                          )
                        }
                      >
                        +
                      </button>
                    </div>
                    <button
                      type="button"
                      className={styles.dangerBtn}
                      onClick={() =>
                        persistCart(cart.filter((x) => x.cart_line_id !== ln.cart_line_id))
                      }
                    >
                      Remove
                    </button>
                  </div>
                </div>
              ))}

              <input
                className={styles.noteInput}
                placeholder="Order note for the restaurant (optional)"
                maxLength={500}
                value={orderNote}
                onChange={(e) => setOrderNote(e.target.value)}
              />

              <div className={styles.summaryRow}>
                <span>Estimated subtotal</span>
                <span className={styles.price}>
                  {data.venue.currency_code} {validatedCart?.subtotal_amount ?? cartSubtotalStr}
                </span>
              </div>
              <div className={styles.policyBox}>
                {validatedCart
                  ? `Server-verified total: ${validatedCart.currency_code} ${validatedCart.total_amount}. ${validatedCart.tax_disclosure}`
                  : "Prices are verified authoritatively by the server before submission. Taxes and service charges are not configured for this venue."}
              </div>

              <div className={styles.actionRow}>
                <button
                  type="button"
                  className={styles.secondaryBtn}
                  disabled={busy}
                  onClick={handleValidateCart}
                >
                  Validate prices
                </button>
                <button
                  type="button"
                  className={styles.primaryBtn}
                  disabled={busy}
                  onClick={handleSubmitOrder}
                >
                  {busy ? "Submitting…" : "Submit order for confirmation"}
                </button>
              </div>
            </div>
          )
        ) : null}

        {mode === "orders" ? (
          <div className={styles.itemsList}>
            <div className={styles.itemHeader}>
              <h2 className={styles.categoryTitle}>My Orders</h2>
              <button
                type="button"
                className={styles.secondaryBtn}
                onClick={loadOrders}
              >
                Refresh
              </button>
            </div>
            {orders.length === 0 ? (
              <div className={styles.stateCard}>
                <p className={styles.venueMeta}>
                  No orders in this browser session yet. Orders remain private to your session.
                </p>
              </div>
            ) : (
              orders.map((ord) => (
                <div key={ord.order_ref} className={styles.orderCard}>
                  <div className={styles.itemHeader}>
                    <div>
                      <strong>{ord.order_number}</strong>
                      <div className={styles.venueMeta}>
                        {formatLabel(ord.status)} · Menu v{ord.menu_version_number}
                        {ord.table_label ? ` · ${ord.table_label}` : ""}
                      </div>
                    </div>
                    <span className={styles.price}>
                      {ord.currency_code} {ord.total_amount}
                    </span>
                  </div>

                  {ord.status === "awaiting_confirmation" ? (
                    <div className={styles.actionRow}>
                      <button
                        type="button"
                        className={styles.primaryBtn}
                        disabled={busy}
                        onClick={() => {
                          setPendingOrder(ord);
                          setMode("cart");
                        }}
                      >
                        Review &amp; confirm
                      </button>
                    </div>
                  ) : null}

                  {ord.items.map((it) => (
                    <div key={it.item_ref} className={styles.infoBlock}>
                      <div className={styles.itemHeader}>
                        <div>
                          <strong>
                            {it.quantity_ordered} × {it.item_name}
                          </strong>
                          {it.variant_name ? ` (${it.variant_name})` : ""}
                          <div className={styles.venueMeta}>
                            Status: {formatLabel(it.status)}
                            {it.quantity_cancelled > 0
                              ? ` · ${it.quantity_cancelled} cancelled`
                              : ""}
                            {it.quantity_dispatched > 0
                              ? ` · ${it.quantity_dispatched} dispatched`
                              : ""}
                          </div>
                        </div>
                        <span className={styles.price}>
                          {ord.currency_code} {it.line_subtotal}
                        </span>
                      </div>
                      {it.quantity_cancellable > 0 ? (
                        <div className={styles.actionRow}>
                          <button
                            type="button"
                            className={styles.dangerBtn}
                            onClick={() => {
                              setCancelTarget({
                                orderRef: ord.order_ref,
                                item: it,
                                mode: "direct",
                              });
                              setCancelQty(1);
                              setCancelReason("");
                            }}
                          >
                            Cancel qty (up to {it.quantity_cancellable})
                          </button>
                        </div>
                      ) : it.quantity_ordered - it.quantity_cancelled > 0 &&
                        ord.status !== "awaiting_confirmation" ? (
                        <div className={styles.actionRow}>
                          <button
                            type="button"
                            className={styles.secondaryBtn}
                            onClick={() => {
                              setCancelTarget({
                                orderRef: ord.order_ref,
                                item: it,
                                mode: "request",
                              });
                              setCancelQty(1);
                              setCancelReason("");
                            }}
                          >
                            Request cancellation
                          </button>
                        </div>
                      ) : null}
                      {it.cancellations.map((c, idx) => (
                        <div key={idx} className={styles.venueMeta}>
                          {formatLabel(c.cancellation_type)} ({formatLabel(c.status)}):{" "}
                          {c.quantity_requested} requested
                          {c.quantity_approved > 0 ? `, ${c.quantity_approved} approved` : ""}
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              ))
            )}
          </div>
        ) : mode === "bill" ? (
          <CustomerBillingPanel currencyFallback={data.venue.currency_code} />
        ) : null}
      </main>

      {mode === "menu" && totalItemsInCart > 0 ? (
        <div className={styles.cartBar}>
          <span>
            {totalItemsInCart} item(s) · {data.venue.currency_code} {cartSubtotalStr}
          </span>
          <button
            type="button"
            className={styles.cartBarBtn}
            onClick={() => setMode("cart")}
          >
            View cart
          </button>
        </div>
      ) : null}

      {activeItem ? (
        <div className={styles.modalBackdrop} role="dialog" aria-modal="true">
          <div className={styles.modalSheet}>
            <div className={styles.itemHeader}>
              <h2 className={styles.categoryTitle}>{activeItem.name}</h2>
              <button
                type="button"
                className={styles.secondaryBtn}
                onClick={() => setActiveItem(null)}
              >
                Close
              </button>
            </div>
            {activeItem.has_variants ? (
              <div className={styles.infoBlock}>
                <span className={styles.infoLabel}>Choose size / variant</span>
                {activeItem.variants.map((v) => (
                  <label key={v.variant_ref} className={styles.variantRow}>
                    <span>
                      <input
                        type="radio"
                        name="variant"
                        checked={selVariantRef === v.variant_ref}
                        onChange={() => setSelVariantRef(v.variant_ref)}
                      />{" "}
                      {v.name}
                    </span>
                    <span className={styles.price}>
                      {activeItem.currency_code} {v.price}
                    </span>
                  </label>
                ))}
              </div>
            ) : null}
            {activeItem.modifier_groups.map((grp) => (
              <div key={grp.group_ref} className={styles.infoBlock}>
                <span className={styles.infoLabel}>
                  {grp.name} ({grp.is_required ? "Required" : "Optional"})
                </span>
                {grp.options.map((opt) => (
                  <label key={opt.option_ref} className={styles.variantRow}>
                    <span>
                      <input
                        type={grp.selection_type === "single" ? "radio" : "checkbox"}
                        name={`mod-${grp.group_ref}`}
                        checked={selOptionRefs.includes(opt.option_ref)}
                        onChange={() => toggleModifierOption(grp.group_ref, opt.option_ref)}
                      />{" "}
                      {opt.name}
                    </span>
                    <span>
                      {opt.price_adjustment === "0.00"
                        ? "Included"
                        : `+${activeItem.currency_code} ${opt.price_adjustment}`}
                    </span>
                  </label>
                ))}
              </div>
            ))}
            <div className={styles.actionRow}>
              <span className={styles.infoLabel}>Quantity</span>
              <div className={styles.qtyControls}>
                <button
                  type="button"
                  className={styles.qtyBtn}
                  onClick={() => setSelQty((q) => Math.max(1, q - 1))}
                >
                  −
                </button>
                <span>{selQty}</span>
                <button
                  type="button"
                  className={styles.qtyBtn}
                  onClick={() => setSelQty((q) => Math.min(50, q + 1))}
                >
                  +
                </button>
              </div>
            </div>
            <input
              className={styles.noteInput}
              placeholder="Special note for this dish (optional)"
              maxLength={300}
              value={selNote}
              onChange={(e) => setSelNote(e.target.value)}
            />
            <button type="button" className={styles.primaryBtn} onClick={handleAddToCart}>
              Add to cart
            </button>
          </div>
        </div>
      ) : null}

      {cancelTarget ? (
        <div className={styles.modalBackdrop} role="dialog" aria-modal="true">
          <div className={styles.modalSheet}>
            <h2 className={styles.categoryTitle}>
              {cancelTarget.mode === "direct"
                ? `Cancel ${cancelTarget.item.item_name}`
                : `Request cancellation`}
            </h2>
            <p className={styles.venueMeta}>
              {cancelTarget.mode === "direct"
                ? "Direct cancellation within the 2-minute pre-dispatch window."
                : "Submitted requests require staff approval before changing your order."}
            </p>
            <input
              type="number"
              className={styles.noteInput}
              aria-label="Cancellation quantity"
              min={1}
              max={
                cancelTarget.mode === "direct"
                  ? cancelTarget.item.quantity_cancellable
                  : cancelTarget.item.quantity_ordered - cancelTarget.item.quantity_cancelled
              }
              value={cancelQty}
              onChange={(e) => setCancelQty(Math.max(1, Number(e.target.value)))}
            />
            <input
              className={styles.noteInput}
              placeholder="Reason"
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
            />
            <div className={styles.actionRow}>
              <button
                type="button"
                className={styles.dangerBtn}
                disabled={busy}
                onClick={handleCancelSubmit}
              >
                {cancelTarget.mode === "direct"
                  ? "Confirm cancellation"
                  : "Submit request"}
              </button>
              <button
                type="button"
                className={styles.secondaryBtn}
                onClick={() => setCancelTarget(null)}
              >
                Keep item
              </button>
            </div>
          </div>
        </div>
      ) : null}

      <footer className={styles.footerNote}>
        Guest ordering enabled · Payment collection is not enabled in this release · Prices in{" "}
        {data.venue.currency_code}
      </footer>
    </div>
  );
}
