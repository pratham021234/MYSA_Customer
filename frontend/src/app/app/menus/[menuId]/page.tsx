"use client";

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { type ChangeEvent, type FormEvent, Suspense, useCallback, useEffect, useState } from "react";

import { Card } from "@/components/ui/Card";
import { StatusBadge } from "@/components/ui/StatusBadge";
import {
  formatLabel,
  normalizeDecimalInput,
  validateAllergenConfiguration,
  validateItemPricing,
  validateModifierGroupRules,
} from "@/features/menus/validation";
import { fetchMe } from "@/lib/api/auth";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import {
  archiveItem,
  archiveMenu,
  createCategory,
  createItem,
  createModifierGroup,
  getMenu,
  getMenuVersion,
  listCategories,
  listItems,
  listMenuVersions,
  listModifierGroups,
  previewMenu,
  publishMenu,
  reorderCategories,
  replaceItemModifiers,
  replaceItemVariants,
  replaceMenuBranches,
  updateCategory,
  updateItem,
  updateMenu,
  uploadItemImage,
} from "@/lib/api/menus";
import {
  ALLERGEN_CODES,
  type AllergenStatus,
  type AvailabilityStatus,
  type BranchSummary,
  type CategoryResponse,
  DIETARY_LABELS,
  MENU_TYPES,
  type MenuItemResponse,
  type MenuPreviewResponse,
  type MenuResponse,
  type MenuType,
  type MenuVersionDetailResponse,
  type MenuVersionSummaryResponse,
  type ModifierGroupResponse,
  type ModifierSelectionType,
} from "@/types/menu";

import styles from "../menus.module.css";

type EditorTab = "editor" | "modifiers" | "branches" | "preview" | "publish";

interface DraftVariantRow {
  id?: string;
  name: string;
  sku: string;
  price: string;
  is_default: boolean;
  is_active: boolean;
}

interface DraftModifierOptionRow {
  name: string;
  price_adjustment: string;
  is_default: boolean;
}

function statusTone(status: string): "ok" | "warn" | "neutral" {
  if (status === "published" || status === "active" || status === "available") return "ok";
  if (status === "draft" || status === "scheduled" || status === "temporarily_unavailable") {
    return "warn";
  }
  return "neutral";
}

function MenuEditorInner() {
  const router = useRouter();
  const params = useParams<{ menuId: string }>();
  const searchParams = useSearchParams();
  const menuId = params.menuId;

  const [orgId, setOrgId] = useState(searchParams.get("orgId") ?? "");
  const [menu, setMenu] = useState<MenuResponse | null>(null);
  const [categories, setCategories] = useState<CategoryResponse[]>([]);
  const [items, setItems] = useState<MenuItemResponse[]>([]);
  const [modifierGroups, setModifierGroups] = useState<ModifierGroupResponse[]>([]);
  const [branches, setBranches] = useState<BranchSummary[]>([]);
  const [selectedBranchIds, setSelectedBranchIds] = useState<string[]>([]);
  const [preview, setPreview] = useState<MenuPreviewResponse | null>(null);
  const [versions, setVersions] = useState<MenuVersionSummaryResponse[]>([]);
  const [selectedVersion, setSelectedVersion] = useState<MenuVersionDetailResponse | null>(null);

  const [activeTab, setActiveTab] = useState<EditorTab>("editor");
  const [activeCategoryId, setActiveCategoryId] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [availabilityFilter, setAvailabilityFilter] = useState("");
  const [dietaryFilter, setDietaryFilter] = useState("");

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Menu metadata editor state
  const [menuName, setMenuName] = useState("");
  const [menuDesc, setMenuDesc] = useState("");
  const [menuType, setMenuType] = useState<MenuType>("all_day");
  const [showMenuSettings, setShowMenuSettings] = useState(false);

  // Category creation state
  const [newCatName, setNewCatName] = useState("");
  const [newCatDesc, setNewCatDesc] = useState("");

  // Item editor state (null => closed, "new" => creating, MenuItemResponse => editing)
  const [editingItem, setEditingItem] = useState<MenuItemResponse | "new" | null>(null);
  const [itemCatId, setItemCatId] = useState("");
  const [itemName, setItemName] = useState("");
  const [itemShortDesc, setItemShortDesc] = useState("");
  const [itemFullDesc, setItemFullDesc] = useState("");
  const [itemSku, setItemSku] = useState("");
  const [itemHasVariants, setItemHasVariants] = useState(false);
  const [itemBasePrice, setItemBasePrice] = useState("");
  const [itemTaxRef, setItemTaxRef] = useState("");
  const [itemPrepMin, setItemPrepMin] = useState("");
  const [itemVisible, setItemVisible] = useState(true);
  const [itemStatus, setItemStatus] = useState<"active" | "inactive">("active");
  const [itemAvailability, setItemAvailability] = useState<AvailabilityStatus>("available");
  const [itemAvailReason, setItemAvailReason] = useState("");
  const [itemAllergenStatus, setItemAllergenStatus] = useState<AllergenStatus>("unknown");
  const [itemAllergenCodes, setItemAllergenCodes] = useState<string[]>([]);
  const [itemDietaryLabels, setItemDietaryLabels] = useState<string[]>([]);
  const [itemVariants, setItemVariants] = useState<DraftVariantRow[]>([]);
  const [itemModifierIds, setItemModifierIds] = useState<string[]>([]);

  // Modifier group creation state
  const [modName, setModName] = useState("");
  const [modType, setModType] = useState<ModifierSelectionType>("single");
  const [modRequired, setModRequired] = useState(false);
  const [modMin, setModMin] = useState(0);
  const [modMax, setModMax] = useState(1);
  const [modOptions, setModOptions] = useState<DraftModifierOptionRow[]>([
    { name: "", price_adjustment: "0.00", is_default: false },
  ]);

  // Publish state
  const [publishNotes, setPublishNotes] = useState("");
  const [confirmPublish, setConfirmPublish] = useState(false);

  // Warn user on tab close with unsaved edits.
  useEffect(() => {
    function onBeforeUnload(e: BeforeUnloadEvent) {
      if (dirty) {
        e.preventDefault();
        e.returnValue = "";
      }
    }
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [dirty]);

  const hydrateAll = useCallback(
    async (resolvedOrgId: string, signal?: AbortSignal) => {
      const [menuRes, catRes, itemRes, modRes, verRes] = await Promise.all([
        getMenu(resolvedOrgId, menuId, signal),
        listCategories(resolvedOrgId, menuId, signal),
        listItems(resolvedOrgId, menuId, undefined, signal),
        listModifierGroups(resolvedOrgId, signal),
        listMenuVersions(resolvedOrgId, menuId, signal),
      ]);
      setMenu(menuRes);
      setMenuName(menuRes.name);
      setMenuDesc(menuRes.description ?? "");
      setMenuType(menuRes.menu_type);
      setSelectedBranchIds(menuRes.assigned_branch_ids);
      setCategories(catRes);
      setItems(itemRes.items);
      setModifierGroups(modRes);
      setVersions(verRes);
      // Fetch org branches if authorized.
      apiRequest<{ items: BranchSummary[] }>(
        `/organizations/${resolvedOrgId}/branches?limit=100`,
        { method: "GET", signal },
      )
        .then((res) => setBranches(res.data.items))
        .catch(() => setBranches([]));
    },
    [menuId],
  );

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    async function boot() {
      try {
        let resolvedOrg = orgId;
        if (!resolvedOrg) {
          const meRes = await fetchMe(controller.signal);
          resolvedOrg = meRes.memberships[0]?.organization_id ?? "";
          if (!active) return;
          setOrgId(resolvedOrg);
        }
        if (!resolvedOrg) {
          setError("No authorized organization found for this account.");
          return;
        }
        await hydrateAll(resolvedOrg, controller.signal);
        if (!active) return;
        setError(null);
      } catch (err) {
        if (!active || controller.signal.aborted) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Failed to load menu.");
      } finally {
        if (active) setLoading(false);
      }
    }

    boot();
    return () => {
      active = false;
      controller.abort();
    };
  }, [hydrateAll, orgId, router]);

  function openNewItemForm() {
    const defaultCat =
      activeCategoryId !== "all" ? activeCategoryId : (categories[0]?.id ?? "");
    setEditingItem("new");
    setItemCatId(defaultCat);
    setItemName("");
    setItemShortDesc("");
    setItemFullDesc("");
    setItemSku("");
    setItemHasVariants(false);
    setItemBasePrice("");
    setItemTaxRef("");
    setItemPrepMin("");
    setItemVisible(true);
    setItemStatus("active");
    setItemAvailability("available");
    setItemAvailReason("");
    setItemAllergenStatus("unknown");
    setItemAllergenCodes([]);
    setItemDietaryLabels([]);
    setItemVariants([]);
    setItemModifierIds([]);
    setDirty(true);
    setError(null);
    setNotice(null);
  }

  function openEditItemForm(item: MenuItemResponse) {
    setEditingItem(item);
    setItemCatId(item.category_id);
    setItemName(item.name);
    setItemShortDesc(item.short_description ?? "");
    setItemFullDesc(item.full_description ?? "");
    setItemSku(item.sku ?? "");
    setItemHasVariants(item.has_variants);
    setItemBasePrice(item.base_price ?? "");
    setItemTaxRef(item.tax_reference_code ?? "");
    setItemPrepMin(item.prep_time_minutes !== null ? String(item.prep_time_minutes) : "");
    setItemVisible(item.is_visible);
    setItemStatus(item.status === "inactive" ? "inactive" : "active");
    setItemAvailability(item.availability_status);
    setItemAvailReason(item.availability_reason ?? "");
    setItemAllergenStatus(item.allergen_status);
    setItemAllergenCodes(item.allergen_codes);
    setItemDietaryLabels(item.dietary_labels);
    setItemVariants(
      item.variants.map((v) => ({
        id: v.id,
        name: v.name,
        sku: v.sku ?? "",
        price: v.price,
        is_default: v.is_default,
        is_active: v.is_active,
      })),
    );
    setItemModifierIds(item.modifier_groups.map((g) => g.id));
    setDirty(false);
    setError(null);
    setNotice(null);
  }

  async function refreshPreview() {
    if (!orgId) return;
    setBusy(true);
    setError(null);
    try {
      const prev = await previewMenu(orgId, menuId);
      setPreview(prev);
      setMenu(prev.menu);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not load draft preview.");
    } finally {
      setBusy(false);
    }
  }

  async function handleTabChange(nextTab: EditorTab) {
    setActiveTab(nextTab);
    setError(null);
    if (nextTab === "preview" || nextTab === "publish") {
      await refreshPreview();
    }
  }

  async function handleSaveMenuMeta(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!menu || !orgId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await updateMenu(orgId, menu.id, {
        expected_version: menu.version,
        name: menuName.trim(),
        description: menuDesc.trim() || null,
        menu_type: menuType,
      });
      setMenu(updated);
      setShowMenuSettings(false);
      setNotice("Menu details saved.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to save menu details.");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchiveMenu() {
    if (!menu || !orgId) return;
    if (!window.confirm(`Archive menu "${menu.name}"? Archived menus cannot be edited or published.`)) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const archived = await archiveMenu(orgId, menu.id, menu.version);
      setMenu(archived);
      setNotice("Menu archived.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not archive menu.");
    } finally {
      setBusy(false);
    }
  }

  async function handleAddCategory(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!orgId || !newCatName.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createCategory(orgId, menuId, {
        name: newCatName.trim(),
        description: newCatDesc.trim() || null,
        display_order: categories.length,
        is_visible: true,
      });
      setCategories((prev) => [...prev, created]);
      setActiveCategoryId(created.id);
      setNewCatName("");
      setNewCatDesc("");
      setNotice(`Category "${created.name}" created.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not create category.");
    } finally {
      setBusy(false);
    }
  }

  async function handleMoveCategory(index: number, direction: -1 | 1) {
    const target = index + direction;
    if (target < 0 || target >= categories.length) return;
    const reordered = [...categories];
    const [moved] = reordered.splice(index, 1);
    if (!moved) return;
    reordered.splice(target, 0, moved);
    const payload = reordered.map((c, idx) => ({ category_id: c.id, display_order: idx }));
    setBusy(true);
    setError(null);
    try {
      const saved = await reorderCategories(orgId, menuId, payload);
      setCategories(saved);
      setNotice("Category order updated.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not reorder categories.");
    } finally {
      setBusy(false);
    }
  }

  async function handleArchiveCategory(cat: CategoryResponse) {
    if (!window.confirm(`Archive category "${cat.name}"?`)) return;
    setBusy(true);
    setError(null);
    try {
      await updateCategory(orgId, menuId, cat.id, { status: "archived" });
      setCategories((prev) => prev.filter((c) => c.id !== cat.id));
      if (activeCategoryId === cat.id) setActiveCategoryId("all");
      setNotice(`Category "${cat.name}" archived.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not archive category.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveItem(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!orgId || !menu || !editingItem) return;

    const pricingErr = validateItemPricing({
      hasVariants: itemHasVariants,
      basePrice: itemBasePrice,
      variants: itemVariants,
    });
    if (pricingErr) {
      setError(pricingErr);
      return;
    }
    const allergenErr = validateAllergenConfiguration(itemAllergenStatus, itemAllergenCodes);
    if (allergenErr) {
      setError(allergenErr);
      return;
    }
    if (!itemCatId) {
      setError("Select a category for this item.");
      return;
    }

    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const normalizedVariants = itemVariants.map((v, idx) => ({
        ...(v.id ? { id: v.id } : {}),
        name: v.name.trim(),
        sku: v.sku.trim() || null,
        price: normalizeDecimalInput(v.price),
        is_default: v.is_default,
        is_active: v.is_active,
        display_order: idx,
      }));

      if (editingItem === "new") {
        await createItem(orgId, menuId, {
          category_id: itemCatId,
          name: itemName.trim(),
          short_description: itemShortDesc.trim() || null,
          full_description: itemFullDesc.trim() || null,
          sku: itemSku.trim() || null,
          has_variants: itemHasVariants,
          base_price: itemHasVariants ? null : normalizeDecimalInput(itemBasePrice),
          tax_reference_code: itemTaxRef.trim() || null,
          prep_time_minutes: itemPrepMin.trim() ? Number.parseInt(itemPrepMin, 10) : null,
          is_visible: itemVisible,
          status: itemStatus,
          availability_status: itemAvailability,
          availability_reason: itemAvailReason.trim() || null,
          allergen_status: itemAllergenStatus,
          dietary_labels: itemDietaryLabels,
          allergen_codes: itemAllergenCodes,
          variants: itemHasVariants ? normalizedVariants : [],
          modifier_group_ids: itemModifierIds,
        });
        setNotice(`Item "${itemName.trim()}" created in draft.`);
      } else {
        let updated = await updateItem(orgId, menuId, editingItem.id, {
          expected_version: editingItem.version,
          category_id: itemCatId,
          name: itemName.trim(),
          short_description: itemShortDesc.trim() || null,
          full_description: itemFullDesc.trim() || null,
          sku: itemSku.trim() || null,
          has_variants: itemHasVariants,
          base_price: itemHasVariants ? null : normalizeDecimalInput(itemBasePrice),
          tax_reference_code: itemTaxRef.trim() || null,
          prep_time_minutes: itemPrepMin.trim() ? Number.parseInt(itemPrepMin, 10) : null,
          is_visible: itemVisible,
          status: itemStatus,
          availability_status: itemAvailability,
          availability_reason: itemAvailReason.trim() || null,
          allergen_status: itemAllergenStatus,
          dietary_labels: itemDietaryLabels,
          allergen_codes: itemAllergenCodes,
        });
        if (itemHasVariants && normalizedVariants.length > 0) {
          updated = await replaceItemVariants(
            orgId,
            menuId,
            updated.id,
            updated.version,
            normalizedVariants,
          );
        }
        updated = await replaceItemModifiers(
          orgId,
          menuId,
          updated.id,
          updated.version,
          itemModifierIds,
        );
        setNotice(`Item "${updated.name}" saved.`);
      }

      const refreshed = await listItems(orgId, menuId);
      setItems(refreshed.items);
      setEditingItem(null);
      setDirty(false);
    } catch (err) {
      if (err instanceof ApiClientError && err.code === "version_conflict") {
        setError(
          `Conflict: ${err.message} Reload the menu before saving to avoid overwriting changes.`,
        );
      } else {
        setError(err instanceof ApiClientError ? err.message : "Could not save item.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleArchiveItem(item: MenuItemResponse) {
    if (!window.confirm(`Archive item "${item.name}"?`)) return;
    setBusy(true);
    setError(null);
    try {
      await archiveItem(orgId, menuId, item.id, item.version);
      setItems((prev) => prev.filter((i) => i.id !== item.id));
      if (editingItem && editingItem !== "new" && editingItem.id === item.id) {
        setEditingItem(null);
        setDirty(false);
      }
      setNotice(`Item "${item.name}" archived.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not archive item.");
    } finally {
      setBusy(false);
    }
  }

  async function handleUploadItemImage(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || !editingItem || editingItem === "new") return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await uploadItemImage(orgId, menuId, editingItem.id, file);
      const refreshed = await listItems(orgId, menuId);
      setItems(refreshed.items);
      const updated = refreshed.items.find((i) => i.id === editingItem.id);
      if (updated) setEditingItem(updated);
      setNotice("Item image uploaded.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Image upload failed.");
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  }

  async function handleCreateModifierGroup(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!orgId) return;
    const ruleErr = validateModifierGroupRules({
      name: modName,
      selectionType: modType,
      isRequired: modRequired,
      minSelections: modMin,
      maxSelections: modMax,
      options: modOptions,
    });
    if (ruleErr) {
      setError(ruleErr);
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createModifierGroup(orgId, {
        name: modName.trim(),
        selection_type: modType,
        is_required: modRequired,
        min_selections: modMin,
        max_selections: modMax,
        options: modOptions.map((o, idx) => ({
          name: o.name.trim(),
          price_adjustment: normalizeDecimalInput(o.price_adjustment),
          is_default: o.is_default,
          is_active: true,
          display_order: idx,
        })),
      });
      setModifierGroups((prev) => [...prev, created]);
      setModName("");
      setModType("single");
      setModRequired(false);
      setModMin(0);
      setModMax(1);
      setModOptions([{ name: "", price_adjustment: "0.00", is_default: false }]);
      setNotice(`Modifier group "${created.name}" created.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not create modifier group.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveBranches() {
    if (!orgId || !menu) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await replaceMenuBranches(
        orgId,
        menu.id,
        selectedBranchIds.map((bid, idx) => ({
          branch_id: bid,
          is_active: true,
          display_order: idx,
        })),
      );
      const updated = await getMenu(orgId, menu.id);
      setMenu(updated);
      setSelectedBranchIds(updated.assigned_branch_ids);
      setNotice("Branch assignments updated.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not save branch assignments.");
    } finally {
      setBusy(false);
    }
  }

  async function handlePublish() {
    if (!orgId || !menu) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const published = await publishMenu(orgId, menu.id, menu.version, publishNotes.trim());
      setConfirmPublish(false);
      setPublishNotes("");
      setNotice(`Published immutable menu version v${published.version_number}.`);
      await hydrateAll(orgId);
      const prev = await previewMenu(orgId, menuId);
      setPreview(prev);
      setSelectedVersion(published);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Publishing failed.");
      await refreshPreview();
    } finally {
      setBusy(false);
    }
  }

  async function handleInspectVersion(versionId: string) {
    setBusy(true);
    setError(null);
    try {
      const detail = await getMenuVersion(orgId, menuId, versionId);
      setSelectedVersion(detail);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not load version snapshot.");
    } finally {
      setBusy(false);
    }
  }

  const filteredItems = items.filter((item) => {
    if (activeCategoryId !== "all" && item.category_id !== activeCategoryId) return false;
    if (availabilityFilter && item.availability_status !== availabilityFilter) return false;
    if (dietaryFilter && !item.dietary_labels.includes(dietaryFilter)) return false;
    if (searchQuery.trim()) {
      const q = searchQuery.trim().toLowerCase();
      const match =
        item.name.toLowerCase().includes(q) ||
        (item.short_description ?? "").toLowerCase().includes(q) ||
        (item.sku ?? "").toLowerCase().includes(q);
      if (!match) return false;
    }
    return true;
  });

  const isArchived = menu?.status === "archived";

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <div className={styles.brandGroup}>
            <Link href="/app/menus" className={styles.wordmark}>
              MYSA
            </Link>
            <span className={styles.divider} aria-hidden="true" />
            <span className={styles.scopeLabel}>
              {menu ? menu.name : "Menu Editor"}
            </span>
          </div>
          <div className={styles.headerActions}>
            <Link href="/app/menus" className={styles.secondaryBtn}>
              All menus
            </Link>
            {menu && !isArchived ? (
              <button
                type="button"
                className={styles.secondaryBtn}
                onClick={() => setShowMenuSettings((v) => !v)}
              >
                Menu settings
              </button>
            ) : null}
          </div>
        </div>
      </header>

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
        {dirty ? (
          <div className={styles.alertWarn} role="status">
            You have unsaved draft changes in the item editor. Save before leaving this page.
          </div>
        ) : null}

        {loading || !menu ? (
          <Card>
            <p className={styles.muted}>Loading menu catalog…</p>
          </Card>
        ) : (
          <>
            <div className={styles.topBar}>
              <div>
                <div className={styles.row}>
                  <p className={styles.eyebrow}>{formatLabel(menu.menu_type)}</p>
                  <StatusBadge tone={statusTone(menu.status)} label={menu.status} />
                  <StatusBadge
                    tone="neutral"
                    label={
                      menu.current_published_version_number
                        ? `Live v${menu.current_published_version_number}`
                        : "Never published"
                    }
                  />
                  <span className={styles.muted}>
                    {menu.currency_code} · {menu.timezone} · rev {menu.version}
                  </span>
                </div>
                <h1 className={styles.heading}>{menu.name}</h1>
                {menu.description ? <p className={styles.sub}>{menu.description}</p> : null}
              </div>
              {!isArchived ? (
                <button
                  type="button"
                  className={styles.primaryBtn}
                  onClick={() => handleTabChange("publish")}
                >
                  Review &amp; publish
                </button>
              ) : null}
            </div>

            {showMenuSettings && !isArchived ? (
              <Card>
                <p className={styles.eyebrow}>Menu Metadata</p>
                <h2 className={styles.sectionTitle}>Edit menu details</h2>
                <form className={styles.stack} onSubmit={handleSaveMenuMeta}>
                  <div className={styles.grid2}>
                    <div className={styles.field}>
                      <label className={styles.label} htmlFor="editMenuName">
                        Name
                      </label>
                      <input
                        id="editMenuName"
                        className={styles.input}
                        value={menuName}
                        onChange={(e) => setMenuName(e.target.value)}
                        required
                      />
                    </div>
                    <div className={styles.field}>
                      <label className={styles.label} htmlFor="editMenuType">
                        Type
                      </label>
                      <select
                        id="editMenuType"
                        className={styles.select}
                        value={menuType}
                        onChange={(e) => setMenuType(e.target.value as MenuType)}
                      >
                        {MENU_TYPES.map((t) => (
                          <option key={t} value={t}>
                            {formatLabel(t)}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  <div className={styles.field}>
                    <label className={styles.label} htmlFor="editMenuDesc">
                      Description
                    </label>
                    <textarea
                      id="editMenuDesc"
                      className={styles.textarea}
                      value={menuDesc}
                      onChange={(e) => setMenuDesc(e.target.value)}
                    />
                  </div>
                  <div className={styles.spaceBetween}>
                    <div className={styles.row}>
                      <button type="submit" className={styles.primaryBtn} disabled={busy}>
                        Save details
                      </button>
                      <button
                        type="button"
                        className={styles.secondaryBtn}
                        onClick={() => setShowMenuSettings(false)}
                      >
                        Close
                      </button>
                    </div>
                    <button
                      type="button"
                      className={styles.dangerBtn}
                      onClick={handleArchiveMenu}
                      disabled={busy}
                    >
                      Archive menu
                    </button>
                  </div>
                </form>
              </Card>
            ) : null}

            <nav className={styles.tabs} aria-label="Menu workspace sections">
              {(
                [
                  ["editor", "Draft Editor"],
                  ["modifiers", `Modifier Groups (${modifierGroups.length})`],
                  ["branches", `Branches (${menu.assigned_branch_ids.length})`],
                  ["preview", "Draft Preview"],
                  ["publish", `Publish & Versions (${versions.length})`],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className={activeTab === key ? styles.tabBtnActive : styles.tabBtn}
                  onClick={() => handleTabChange(key)}
                >
                  {label}
                </button>
              ))}
            </nav>

            {activeTab === "editor" ? (
              <div className={styles.editorLayout}>
                <Card>
                  <p className={styles.eyebrow}>Categories</p>
                  <h2 className={styles.sectionTitle}>Structure</h2>
                  <div className={styles.catList}>
                    <button
                      type="button"
                      className={activeCategoryId === "all" ? styles.catRowActive : styles.catRow}
                      onClick={() => setActiveCategoryId("all")}
                    >
                      <span className={styles.catName}>All items</span>
                      <span className={styles.muted}>{items.length}</span>
                    </button>
                    {categories.map((cat, idx) => (
                      <div
                        key={cat.id}
                        className={
                          activeCategoryId === cat.id ? styles.catRowActive : styles.catRow
                        }
                        onClick={() => setActiveCategoryId(cat.id)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") setActiveCategoryId(cat.id);
                        }}
                      >
                        <span className={styles.catName}>{cat.name}</span>
                        {!isArchived ? (
                          <span
                            className={styles.row}
                            style={{ gap: "0.2rem" }}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              className={styles.iconBtn}
                              aria-label={`Move ${cat.name} up`}
                              disabled={idx === 0 || busy}
                              onClick={() => handleMoveCategory(idx, -1)}
                            >
                              ↑
                            </button>
                            <button
                              type="button"
                              className={styles.iconBtn}
                              aria-label={`Move ${cat.name} down`}
                              disabled={idx === categories.length - 1 || busy}
                              onClick={() => handleMoveCategory(idx, 1)}
                            >
                              ↓
                            </button>
                            <button
                              type="button"
                              className={styles.iconBtn}
                              aria-label={`Archive ${cat.name}`}
                              disabled={busy}
                              onClick={() => handleArchiveCategory(cat)}
                            >
                              ×
                            </button>
                          </span>
                        ) : null}
                      </div>
                    ))}
                  </div>

                  {!isArchived ? (
                    <form
                      className={styles.stack}
                      style={{ marginTop: "1rem" }}
                      onSubmit={handleAddCategory}
                    >
                      <label className={styles.label} htmlFor="newCategoryName">
                        Add category
                      </label>
                      <input
                        id="newCategoryName"
                        className={styles.input}
                        value={newCatName}
                        onChange={(e) => setNewCatName(e.target.value)}
                        placeholder="e.g. Small Plates"
                        required
                      />
                      <input
                        className={styles.input}
                        value={newCatDesc}
                        onChange={(e) => setNewCatDesc(e.target.value)}
                        placeholder="Optional description"
                      />
                      <button type="submit" className={styles.secondaryBtn} disabled={busy}>
                        Add category
                      </button>
                    </form>
                  ) : null}
                </Card>

                <div className={styles.stack}>
                  <Card>
                    <div className={styles.spaceBetween}>
                      <div>
                        <p className={styles.eyebrow}>Catalog Items</p>
                        <h2 className={styles.sectionTitle}>
                          {filteredItems.length} item(s)
                        </h2>
                      </div>
                      {!isArchived ? (
                        <button
                          type="button"
                          className={styles.primaryBtn}
                          disabled={categories.length === 0}
                          onClick={openNewItemForm}
                        >
                          Add item
                        </button>
                      ) : null}
                    </div>

                    <div className={styles.grid3} style={{ marginBottom: "1rem" }}>
                      <input
                        className={styles.input}
                        placeholder="Search name, SKU…"
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                      />
                      <select
                        className={styles.select}
                        value={availabilityFilter}
                        onChange={(e) => setAvailabilityFilter(e.target.value)}
                      >
                        <option value="">All availability</option>
                        <option value="available">Available</option>
                        <option value="temporarily_unavailable">Temporarily unavailable</option>
                        <option value="scheduled">Scheduled</option>
                      </select>
                      <select
                        className={styles.select}
                        value={dietaryFilter}
                        onChange={(e) => setDietaryFilter(e.target.value)}
                      >
                        <option value="">All dietary labels</option>
                        {DIETARY_LABELS.map((lbl) => (
                          <option key={lbl} value={lbl}>
                            {formatLabel(lbl)}
                          </option>
                        ))}
                      </select>
                    </div>

                    {categories.length === 0 ? (
                      <div className={styles.emptyState}>
                        <p className={styles.muted}>
                          Add at least one category on the left before creating menu items.
                        </p>
                      </div>
                    ) : filteredItems.length === 0 ? (
                      <div className={styles.emptyState}>
                        <p className={styles.muted}>No items match the current view.</p>
                      </div>
                    ) : (
                      <div className={styles.stack}>
                        {filteredItems.map((it) => (
                          <div key={it.id} className={styles.itemRow}>
                            <div className={styles.stack} style={{ gap: "0.3rem" }}>
                              <div className={styles.row}>
                                <h3 className={styles.itemName}>{it.name}</h3>
                                <StatusBadge tone={statusTone(it.status)} label={it.status} />
                                <StatusBadge
                                  tone={statusTone(it.availability_status)}
                                  label={formatLabel(it.availability_status)}
                                />
                              </div>
                              {it.short_description ? (
                                <p className={styles.muted}>{it.short_description}</p>
                              ) : null}
                              <div className={styles.menuCardMeta}>
                                <span>
                                  {it.has_variants
                                    ? `${it.variants.length} variant(s)`
                                    : `${it.currency_code} ${it.base_price}`}
                                </span>
                                {it.modifier_groups.length > 0 ? (
                                  <span>
                                    · {it.modifier_groups.length} modifier group(s)
                                  </span>
                                ) : null}
                                <span>· Allergens: {formatLabel(it.allergen_status)}</span>
                              </div>
                            </div>
                            {!isArchived ? (
                              <div className={styles.row}>
                                <button
                                  type="button"
                                  className={styles.secondaryBtn}
                                  onClick={() => openEditItemForm(it)}
                                >
                                  Edit
                                </button>
                                <button
                                  type="button"
                                  className={styles.dangerBtn}
                                  onClick={() => handleArchiveItem(it)}
                                >
                                  Archive
                                </button>
                              </div>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    )}
                  </Card>

                  {editingItem ? (
                    <Card>
                      <p className={styles.eyebrow}>
                        {editingItem === "new" ? "New Draft Item" : `Editing v${editingItem.version}`}
                      </p>
                      <h2 className={styles.sectionTitle}>
                        {editingItem === "new" ? "Create menu item" : editingItem.name}
                      </h2>
                      <form
                        className={styles.stack}
                        onSubmit={handleSaveItem}
                        onChange={() => setDirty(true)}
                      >
                        <div className={styles.grid2}>
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemNameInput">
                              Item name
                            </label>
                            <input
                              id="itemNameInput"
                              className={styles.input}
                              value={itemName}
                              onChange={(e) => setItemName(e.target.value)}
                              required
                            />
                          </div>
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemCatSelect">
                              Category
                            </label>
                            <select
                              id="itemCatSelect"
                              className={styles.select}
                              value={itemCatId}
                              onChange={(e) => setItemCatId(e.target.value)}
                              required
                            >
                              {categories.map((c) => (
                                <option key={c.id} value={c.id}>
                                  {c.name}
                                </option>
                              ))}
                            </select>
                          </div>
                        </div>

                        <div className={styles.field}>
                          <label className={styles.label} htmlFor="itemShortDesc">
                            Short description
                          </label>
                          <input
                            id="itemShortDesc"
                            className={styles.input}
                            value={itemShortDesc}
                            onChange={(e) => setItemShortDesc(e.target.value)}
                          />
                        </div>

                        <div className={styles.field}>
                          <label className={styles.label} htmlFor="itemFullDesc">
                            Full description
                          </label>
                          <textarea
                            id="itemFullDesc"
                            className={styles.textarea}
                            value={itemFullDesc}
                            onChange={(e) => setItemFullDesc(e.target.value)}
                          />
                        </div>

                        <div className={styles.grid3}>
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemSku">
                              SKU (optional)
                            </label>
                            <input
                              id="itemSku"
                              className={styles.input}
                              value={itemSku}
                              onChange={(e) => setItemSku(e.target.value)}
                            />
                          </div>
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemTaxRef">
                              Tax reference code (optional)
                            </label>
                            <input
                              id="itemTaxRef"
                              className={styles.input}
                              value={itemTaxRef}
                              onChange={(e) => setItemTaxRef(e.target.value)}
                              placeholder="External code only"
                            />
                          </div>
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemPrepMin">
                              Prep time (minutes)
                            </label>
                            <input
                              id="itemPrepMin"
                              type="number"
                              min={0}
                              className={styles.input}
                              value={itemPrepMin}
                              onChange={(e) => setItemPrepMin(e.target.value)}
                            />
                          </div>
                        </div>

                        <div className={styles.stack}>
                          <span className={styles.label}>Pricing mode ({menu.currency_code})</span>
                          <div className={styles.row}>
                            <button
                              type="button"
                              className={!itemHasVariants ? styles.chipActive : styles.chip}
                              onClick={() => {
                                setItemHasVariants(false);
                                setDirty(true);
                              }}
                            >
                              Single base price
                            </button>
                            <button
                              type="button"
                              className={itemHasVariants ? styles.chipActive : styles.chip}
                              onClick={() => {
                                setItemHasVariants(true);
                                if (itemVariants.length === 0) {
                                  setItemVariants([
                                    {
                                      name: "Regular",
                                      sku: "",
                                      price: itemBasePrice || "0.00",
                                      is_default: true,
                                      is_active: true,
                                    },
                                  ]);
                                }
                                setDirty(true);
                              }}
                            >
                              Multiple variants / sizes
                            </button>
                          </div>

                          {!itemHasVariants ? (
                            <div className={styles.field} style={{ maxWidth: "16rem" }}>
                              <label className={styles.label} htmlFor="itemBasePrice">
                                Base price ({menu.currency_code})
                              </label>
                              <input
                                id="itemBasePrice"
                                className={styles.input}
                                inputMode="decimal"
                                placeholder="350.00"
                                value={itemBasePrice}
                                onChange={(e) => setItemBasePrice(e.target.value)}
                                required
                              />
                            </div>
                          ) : (
                            <div className={styles.stack}>
                              {itemVariants.map((v, idx) => (
                                <div key={idx} className={styles.grid3}>
                                  <input
                                    className={styles.input}
                                    placeholder="Variant name (e.g. Large)"
                                    value={v.name}
                                    onChange={(e) => {
                                      const next = [...itemVariants];
                                      next[idx] = { ...v, name: e.target.value };
                                      setItemVariants(next);
                                      setDirty(true);
                                    }}
                                    required
                                  />
                                  <input
                                    className={styles.input}
                                    placeholder="Price (e.g. 420.00)"
                                    inputMode="decimal"
                                    value={v.price}
                                    onChange={(e) => {
                                      const next = [...itemVariants];
                                      next[idx] = { ...v, price: e.target.value };
                                      setItemVariants(next);
                                      setDirty(true);
                                    }}
                                    required
                                  />
                                  <div className={styles.row}>
                                    <label className={styles.muted}>
                                      <input
                                        type="checkbox"
                                        checked={v.is_default}
                                        onChange={(e) => {
                                          setItemVariants(
                                            itemVariants.map((row, i) => ({
                                              ...row,
                                              is_default: i === idx ? e.target.checked : false,
                                            })),
                                          );
                                          setDirty(true);
                                        }}
                                      />{" "}
                                      Default
                                    </label>
                                    <button
                                      type="button"
                                      className={styles.iconBtn}
                                      onClick={() => {
                                        setItemVariants(itemVariants.filter((_, i) => i !== idx));
                                        setDirty(true);
                                      }}
                                    >
                                      Remove
                                    </button>
                                  </div>
                                </div>
                              ))}
                              <div>
                                <button
                                  type="button"
                                  className={styles.secondaryBtn}
                                  onClick={() => {
                                    setItemVariants([
                                      ...itemVariants,
                                      {
                                        name: "",
                                        sku: "",
                                        price: "",
                                        is_default: false,
                                        is_active: true,
                                      },
                                    ]);
                                    setDirty(true);
                                  }}
                                >
                                  Add variant
                                </button>
                              </div>
                            </div>
                          )}
                        </div>

                        <div className={styles.stack}>
                          <span className={styles.label}>Dietary labels</span>
                          <div className={styles.chipGroup}>
                            {DIETARY_LABELS.map((lbl) => {
                              const selected = itemDietaryLabels.includes(lbl);
                              return (
                                <button
                                  key={lbl}
                                  type="button"
                                  className={selected ? styles.chipActive : styles.chip}
                                  onClick={() => {
                                    setItemDietaryLabels(
                                      selected
                                        ? itemDietaryLabels.filter((x) => x !== lbl)
                                        : [...itemDietaryLabels, lbl],
                                    );
                                    setDirty(true);
                                  }}
                                >
                                  {formatLabel(lbl)}
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        <div className={styles.stack}>
                          <label className={styles.label} htmlFor="allergenStatusSelect">
                            Allergen declaration status
                          </label>
                          <select
                            id="allergenStatusSelect"
                            className={styles.select}
                            style={{ maxWidth: "18rem" }}
                            value={itemAllergenStatus}
                            onChange={(e) => {
                              const next = e.target.value as AllergenStatus;
                              setItemAllergenStatus(next);
                              if (next !== "declared") setItemAllergenCodes([]);
                              setDirty(true);
                            }}
                          >
                            <option value="unknown">Unknown / unverified</option>
                            <option value="declared">Contains declared allergens</option>
                            <option value="none_declared">None declared (verified)</option>
                          </select>
                          <p className={styles.muted}>
                            Missing allergen entries do not certify a dish as allergen-free.
                          </p>
                          {itemAllergenStatus === "declared" ? (
                            <div className={styles.chipGroup}>
                              {ALLERGEN_CODES.map((code) => {
                                const selected = itemAllergenCodes.includes(code);
                                return (
                                  <button
                                    key={code}
                                    type="button"
                                    className={selected ? styles.chipActive : styles.chip}
                                    onClick={() => {
                                      setItemAllergenCodes(
                                        selected
                                          ? itemAllergenCodes.filter((x) => x !== code)
                                          : [...itemAllergenCodes, code],
                                      );
                                      setDirty(true);
                                    }}
                                  >
                                    {formatLabel(code)}
                                  </button>
                                );
                              })}
                            </div>
                          ) : null}
                        </div>

                        <div className={styles.stack}>
                          <span className={styles.label}>Attached modifier groups</span>
                          {modifierGroups.length === 0 ? (
                            <p className={styles.muted}>
                              No modifier groups created yet. Use the Modifier Groups tab to create
                              reusable options.
                            </p>
                          ) : (
                            <div className={styles.chipGroup}>
                              {modifierGroups.map((g) => {
                                const checked = itemModifierIds.includes(g.id);
                                return (
                                  <button
                                    key={g.id}
                                    type="button"
                                    className={checked ? styles.chipActive : styles.chip}
                                    onClick={() => {
                                      setItemModifierIds(
                                        checked
                                          ? itemModifierIds.filter((x) => x !== g.id)
                                          : [...itemModifierIds, g.id],
                                      );
                                      setDirty(true);
                                    }}
                                  >
                                    {g.name} ({g.is_required ? "Required" : "Optional"})
                                  </button>
                                );
                              })}
                            </div>
                          )}
                        </div>

                        <div className={styles.grid3}>
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemStatusSelect">
                              Status
                            </label>
                            <select
                              id="itemStatusSelect"
                              className={styles.select}
                              value={itemStatus}
                              onChange={(e) =>
                                setItemStatus(e.target.value as "active" | "inactive")
                              }
                            >
                              <option value="active">Active</option>
                              <option value="inactive">Inactive</option>
                            </select>
                          </div>
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemAvailSelect">
                              Availability
                            </label>
                            <select
                              id="itemAvailSelect"
                              className={styles.select}
                              value={itemAvailability}
                              onChange={(e) =>
                                setItemAvailability(e.target.value as AvailabilityStatus)
                              }
                            >
                              <option value="available">Available</option>
                              <option value="temporarily_unavailable">
                                Temporarily unavailable
                              </option>
                              <option value="scheduled">Scheduled</option>
                            </select>
                          </div>
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemAvailReason">
                              Availability reason
                            </label>
                            <input
                              id="itemAvailReason"
                              className={styles.input}
                              value={itemAvailReason}
                              onChange={(e) => setItemAvailReason(e.target.value)}
                              placeholder="Optional note"
                            />
                          </div>
                        </div>

                        <label className={styles.muted}>
                          <input
                            type="checkbox"
                            checked={itemVisible}
                            onChange={(e) => setItemVisible(e.target.checked)}
                          />{" "}
                          Visible in published menu
                        </label>

                        {editingItem !== "new" ? (
                          <div className={styles.field}>
                            <label className={styles.label} htmlFor="itemImageUpload">
                              Item image (PNG/JPEG/WebP)
                            </label>
                            <input
                              id="itemImageUpload"
                              type="file"
                              accept="image/png,image/jpeg,image/webp"
                              onChange={handleUploadItemImage}
                              disabled={busy}
                            />
                            <p className={styles.muted}>
                              {editingItem.image_asset_id
                                ? "Image asset attached (private tenant-scoped storage)."
                                : "Uploads require STORAGE_PROVIDER configuration; unconfigured environments return 503 honestly."}
                            </p>
                          </div>
                        ) : null}

                        <div className={styles.row}>
                          <button type="submit" className={styles.primaryBtn} disabled={busy}>
                            {busy ? "Saving…" : "Save item to draft"}
                          </button>
                          <button
                            type="button"
                            className={styles.secondaryBtn}
                            onClick={() => {
                              setEditingItem(null);
                              setDirty(false);
                            }}
                          >
                            Cancel
                          </button>
                        </div>
                      </form>
                    </Card>
                  ) : null}
                </div>
              </div>
            ) : null}

            {activeTab === "modifiers" ? (
              <div className={styles.grid2}>
                <Card>
                  <p className={styles.eyebrow}>Reusable Groups</p>
                  <h2 className={styles.sectionTitle}>Organization modifier groups</h2>
                  {modifierGroups.length === 0 ? (
                    <p className={styles.muted}>No modifier groups created yet.</p>
                  ) : (
                    <div className={styles.stack}>
                      {modifierGroups.map((g) => (
                        <div key={g.id} className={styles.tableRow}>
                          <div>
                            <div className={styles.catName}>{g.name}</div>
                            <div className={styles.muted}>
                              {formatLabel(g.selection_type)} ·{" "}
                              {g.is_required ? "Required" : "Optional"} (min {g.min_selections}, max{" "}
                              {g.max_selections})
                            </div>
                            <div className={styles.menuCardMeta} style={{ marginTop: "0.25rem" }}>
                              {g.options.map((o) => (
                                <span key={o.id}>
                                  {o.name} (+{o.price_adjustment})
                                </span>
                              ))}
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </Card>

                {!isArchived ? (
                  <Card>
                    <p className={styles.eyebrow}>New Group</p>
                    <h2 className={styles.sectionTitle}>Create modifier group</h2>
                    <form className={styles.stack} onSubmit={handleCreateModifierGroup}>
                      <div className={styles.field}>
                        <label className={styles.label} htmlFor="modGroupName">
                          Group name
                        </label>
                        <input
                          id="modGroupName"
                          className={styles.input}
                          placeholder="e.g. Spice Level"
                          value={modName}
                          onChange={(e) => setModName(e.target.value)}
                          required
                        />
                      </div>
                      <div className={styles.grid3}>
                        <div className={styles.field}>
                          <label className={styles.label} htmlFor="modSelType">
                            Selection type
                          </label>
                          <select
                            id="modSelType"
                            className={styles.select}
                            value={modType}
                            onChange={(e) => {
                              const next = e.target.value as ModifierSelectionType;
                              setModType(next);
                              if (next === "single") setModMax(1);
                            }}
                          >
                            <option value="single">Single</option>
                            <option value="multiple">Multiple</option>
                          </select>
                        </div>
                        <div className={styles.field}>
                          <label className={styles.label} htmlFor="modMin">
                            Min
                          </label>
                          <input
                            id="modMin"
                            type="number"
                            min={0}
                            className={styles.input}
                            value={modMin}
                            onChange={(e) => setModMin(Number(e.target.value))}
                          />
                        </div>
                        <div className={styles.field}>
                          <label className={styles.label} htmlFor="modMax">
                            Max
                          </label>
                          <input
                            id="modMax"
                            type="number"
                            min={1}
                            className={styles.input}
                            value={modMax}
                            onChange={(e) => setModMax(Number(e.target.value))}
                          />
                        </div>
                      </div>
                      <label className={styles.muted}>
                        <input
                          type="checkbox"
                          checked={modRequired}
                          onChange={(e) => {
                            const req = e.target.checked;
                            setModRequired(req);
                            if (req && modMin < 1) setModMin(1);
                          }}
                        />{" "}
                        Required selection
                      </label>
                      <span className={styles.label}>Options</span>
                      {modOptions.map((o, idx) => (
                        <div key={idx} className={styles.grid2}>
                          <input
                            className={styles.input}
                            placeholder="Option name"
                            value={o.name}
                            onChange={(e) => {
                              const next = [...modOptions];
                              next[idx] = { ...o, name: e.target.value };
                              setModOptions(next);
                            }}
                            required
                          />
                          <div className={styles.row}>
                            <input
                              className={styles.input}
                              placeholder="Price adj (e.g. 40.00)"
                              inputMode="decimal"
                              value={o.price_adjustment}
                              onChange={(e) => {
                                const next = [...modOptions];
                                next[idx] = { ...o, price_adjustment: e.target.value };
                                setModOptions(next);
                              }}
                              required
                            />
                            {modOptions.length > 1 ? (
                              <button
                                type="button"
                                className={styles.iconBtn}
                                onClick={() => setModOptions(modOptions.filter((_, i) => i !== idx))}
                              >
                                ×
                              </button>
                            ) : null}
                          </div>
                        </div>
                      ))}
                      <div className={styles.row}>
                        <button
                          type="button"
                          className={styles.secondaryBtn}
                          onClick={() =>
                            setModOptions([
                              ...modOptions,
                              { name: "", price_adjustment: "0.00", is_default: false },
                            ])
                          }
                        >
                          Add option
                        </button>
                        <button type="submit" className={styles.primaryBtn} disabled={busy}>
                          Create group
                        </button>
                      </div>
                    </form>
                  </Card>
                ) : null}
              </div>
            ) : null}

            {activeTab === "branches" ? (
              <Card>
                <p className={styles.eyebrow}>Multi-branch Assignment</p>
                <h2 className={styles.sectionTitle}>Assigned restaurant venues</h2>
                {branches.length === 0 ? (
                  <p className={styles.muted}>No branches available to assign.</p>
                ) : (
                  <div className={styles.stack}>
                    {branches.map((b) => {
                      const checked = selectedBranchIds.includes(b.id);
                      return (
                        <label key={b.id} className={styles.tableRow} style={{ cursor: "pointer" }}>
                          <span>
                            <input
                              type="checkbox"
                              checked={checked}
                              disabled={isArchived}
                              onChange={(e) => {
                                setSelectedBranchIds(
                                  e.target.checked
                                    ? [...selectedBranchIds, b.id]
                                    : selectedBranchIds.filter((id) => id !== b.id),
                                );
                              }}
                            />{" "}
                            <strong>{b.name}</strong> ({b.branch_code}) · {b.city}, {b.state_region}
                          </span>
                          <StatusBadge tone="neutral" label={b.currency_code} />
                        </label>
                      );
                    })}
                    {!isArchived ? (
                      <div>
                        <button
                          type="button"
                          className={styles.primaryBtn}
                          onClick={handleSaveBranches}
                          disabled={busy}
                        >
                          Save branch assignments
                        </button>
                      </div>
                    ) : null}
                  </div>
                )}
              </Card>
            ) : null}

            {activeTab === "preview" ? (
              <Card>
                <div className={styles.spaceBetween}>
                  <div>
                    <p className={styles.eyebrow}>Draft Snapshot Preview</p>
                    <h2 className={styles.sectionTitle}>{menu.name}</h2>
                  </div>
                  <button
                    type="button"
                    className={styles.secondaryBtn}
                    onClick={refreshPreview}
                    disabled={busy}
                  >
                    Refresh preview
                  </button>
                </div>

                {preview ? (
                  <div className={styles.stack}>
                    {preview.validation_issues.length > 0 ? (
                      <div className={styles.alertError}>
                        <strong>Validation issues preventing publish:</strong>
                        <ul>
                          {preview.validation_issues.map((issue, idx) => (
                            <li key={idx}>{issue.message}</li>
                          ))}
                        </ul>
                      </div>
                    ) : (
                      <div className={styles.alertOk}>
                        Draft passes all pre-publish validation checks.
                      </div>
                    )}

                    {preview.snapshot.categories.map((cat) => (
                      <div key={cat.id} className={styles.previewCat}>
                        <h3 className={styles.sectionTitle}>{cat.name}</h3>
                        {cat.description ? <p className={styles.muted}>{cat.description}</p> : null}
                        {cat.items.map((it) => (
                          <div key={it.id} className={styles.previewItem}>
                            <div>
                              <div className={styles.itemName}>{it.name}</div>
                              {it.short_description ? (
                                <p className={styles.muted}>{it.short_description}</p>
                              ) : null}
                              <div className={styles.menuCardMeta}>
                                {it.dietary_labels.map((lbl) => (
                                  <span key={lbl}>{formatLabel(lbl)}</span>
                                ))}
                                <span>
                                  Allergens:{" "}
                                  {it.allergen_status === "declared"
                                    ? it.allergen_codes.map(formatLabel).join(", ")
                                    : formatLabel(it.allergen_status)}
                                </span>
                              </div>
                            </div>
                            <div className={styles.price}>
                              {it.has_variants
                                ? it.variants
                                    .map((v) => `${v.name}: ${it.currency_code} ${v.price}`)
                                    .join(" / ")
                                : `${it.currency_code} ${it.base_price}`}
                            </div>
                          </div>
                        ))}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className={styles.muted}>Loading preview…</p>
                )}
              </Card>
            ) : null}

            {activeTab === "publish" ? (
              <div className={styles.grid2}>
                <Card>
                  <p className={styles.eyebrow}>Controlled Publishing</p>
                  <h2 className={styles.sectionTitle}>Publish new immutable version</h2>
                  <p className={styles.muted} style={{ marginBottom: "1rem" }}>
                    Draft changes never modify previously published versions. Publishing validates
                    the entire catalog and freezes an immutable snapshot.
                  </p>

                  {preview?.validation_issues.length ? (
                    <div className={styles.alertError} style={{ marginBottom: "1rem" }}>
                      <strong>Resolve before publishing:</strong>
                      <ul>
                        {preview.validation_issues.map((issue, idx) => (
                          <li key={idx}>{issue.message}</li>
                        ))}
                      </ul>
                    </div>
                  ) : null}

                  {!isArchived ? (
                    !confirmPublish ? (
                      <button
                        type="button"
                        className={styles.primaryBtn}
                        disabled={busy || Boolean(preview?.validation_issues.length)}
                        onClick={() => setConfirmPublish(true)}
                      >
                        Prepare publish
                      </button>
                    ) : (
                      <div className={styles.stack}>
                        <div className={styles.field}>
                          <label className={styles.label} htmlFor="publishNotes">
                            Release notes (optional)
                          </label>
                          <input
                            id="publishNotes"
                            className={styles.input}
                            value={publishNotes}
                            onChange={(e) => setPublishNotes(e.target.value)}
                            placeholder="e.g. Autumn launch menu"
                          />
                        </div>
                        <div className={styles.row}>
                          <button
                            type="button"
                            className={styles.primaryBtn}
                            disabled={busy}
                            onClick={handlePublish}
                          >
                            Confirm &amp; publish v
                            {(menu.current_published_version_number ?? 0) + 1}
                          </button>
                          <button
                            type="button"
                            className={styles.secondaryBtn}
                            onClick={() => setConfirmPublish(false)}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )
                  ) : (
                    <p className={styles.muted}>This menu is archived and cannot be published.</p>
                  )}
                </Card>

                <Card>
                  <p className={styles.eyebrow}>Immutable History</p>
                  <h2 className={styles.sectionTitle}>Published versions</h2>
                  {versions.length === 0 ? (
                    <p className={styles.muted}>No published versions yet.</p>
                  ) : (
                    <div className={styles.stack}>
                      {versions.map((v) => (
                        <div key={v.id} className={styles.tableRow}>
                          <div>
                            <div className={styles.catName}>
                              Version v{v.version_number}
                              {menu.current_published_version_id === v.id ? " (Current)" : ""}
                            </div>
                            <div className={styles.muted}>
                              {new Date(v.published_at).toLocaleString()}
                              {v.notes ? ` · ${v.notes}` : ""}
                            </div>
                          </div>
                          <button
                            type="button"
                            className={styles.secondaryBtn}
                            onClick={() => handleInspectVersion(v.id)}
                          >
                            View snapshot
                          </button>
                        </div>
                      ))}
                    </div>
                  )}

                  {selectedVersion ? (
                    <div style={{ marginTop: "1rem" }}>
                      <p className={styles.eyebrow}>
                        Snapshot v{selectedVersion.version_number}
                      </p>
                      <pre
                        style={{
                          padding: "0.75rem",
                          background: "var(--color-linen)",
                          border: "var(--border-subtle)",
                          borderRadius: "var(--radius-sm)",
                          fontSize: "0.75rem",
                          overflowX: "auto",
                          maxHeight: "20rem",
                        }}
                      >
                        {JSON.stringify(selectedVersion.snapshot, null, 2)}
                      </pre>
                    </div>
                  ) : null}
                </Card>
              </div>
            ) : null}
          </>
        )}
      </main>
    </div>
  );
}

export default function MenuEditorPage() {
  return (
    <Suspense
      fallback={
        <div className={styles.page}>
          <main className={styles.main}>
            <Card>
              <p className={styles.muted}>Loading menu workspace…</p>
            </Card>
          </main>
        </div>
      }
    >
      <MenuEditorInner />
    </Suspense>
  );
}
