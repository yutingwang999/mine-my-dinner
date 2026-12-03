"use client";

import { useLocale, useTranslations } from "next-intl";
import { type ReactNode, type RefObject, useEffect, useId, useRef, useState } from "react";

import { DictionarySearch } from "@/components/DictionarySearch";
import { Notice } from "@/components/Notice";
import { useListSearch } from "@/components/ListSearch";
import { PagedList } from "@/components/PagedList";
import { TabPanel, Tabs } from "@/components/Tabs";
import {
  api,
  type DictionaryEntry,
  entryName,
  type EntryRef,
  type IngredientEntry,
  type InventoryRow,
  STOCK_LEVELS,
  type StockLevel,
} from "@/lib/api";
import { useErrorText } from "@/lib/errors";
import { useLoad } from "@/lib/useLoad";
import { useUrlTab } from "@/lib/useUrlTab";

function asEntry(ref: EntryRef | InventoryRow) {
  const id = "ingredient_id" in ref ? ref.ingredient_id : ref.id;
  const entry: DictionaryEntry = {
    id,
    name_zh: ref.name_zh,
    name_en: ref.name_en,
    aliases_zh: [],
    aliases_en: [],
    source: "",
  };
  return entry;
}

/** The state of an add area: closed by default; closing gives the focus back to its button. */
function useAddArea(active = true) {
  const [adding, setAdding] = useState(false);
  // Leaving the tab closes the area without taking the focus back to the (hidden) button.
  if (!active && adding) setAdding(false);
  const button = useRef<HTMLButtonElement>(null);
  const refocus = useRef(false);
  useEffect(() => {
    if (!adding && refocus.current) {
      refocus.current = false;
      button.current?.focus();
    }
  }, [adding]);
  const area = {
    adding,
    open: () => setAdding(true),
    close: () => {
      refocus.current = true;
      setAdding(false);
    },
  };
  return [area, button] as const;
}

/** The header button that opens an add area; the "+" is drawn, so the name is the heading. */
function AddButton({
  label,
  area,
  buttonRef,
}: {
  label: string;
  area: ReturnType<typeof useAddArea>[0];
  buttonRef: RefObject<HTMLButtonElement | null>;
}) {
  if (area.adding) return null;
  return (
    <button ref={buttonRef} type="button" className="btn-primary btn-small" onClick={area.open}>
      <span aria-hidden="true">+ </span>
      {label}
    </button>
  );
}

/** The block under the card hint where an entry is chosen and added. */
function AddArea({ heading, children }: { heading: string; children: ReactNode }) {
  const id = useId();
  return (
    <div className="add-area" role="group" aria-labelledby={id}>
      <h3 id={id}>{heading}</h3>
      {children}
    </div>
  );
}

/** The add form shows only the fields the entry's stock_mode allows. */
function AddInventory({
  heading,
  onAdded,
  onClose,
}: {
  heading: string;
  onAdded: () => void;
  onClose: () => void;
}) {
  const t = useTranslations("inventory");
  const tCommon = useTranslations("common");
  const tLevel = useTranslations("level");
  const errorText = useErrorText();
  const locale = useLocale();
  const [entry, setEntry] = useState<IngredientEntry | null>(null);
  const [count, setCount] = useState("");
  const [level, setLevel] = useState<StockLevel>("plenty");
  const [grams, setGrams] = useState("");
  const [expiresOn, setExpiresOn] = useState("");
  const [error, setError] = useState<unknown>(null);
  const chipLabelId = useId();

  async function add() {
    if (entry === null) return;
    setError(null);
    try {
      await api.putInventory({
        ingredient_id: entry.id,
        count: entry.stock_mode === "count" && count !== "" ? Number(count) : null,
        level: entry.stock_mode === "level" ? level : null,
        grams: entry.stock_mode === "level" && grams !== "" ? Number(grams) : null,
        expires_on: expiresOn || null,
      });
      onAdded();
      onClose();
    } catch (caught) {
      setError(caught);
    }
  }

  return (
    <AddArea heading={heading}>
      <div className="add-row">
        {entry === null ? (
          <div className="add-search">
            <DictionarySearch
              search={api.searchIngredients}
              onChoose={setEntry}
              label={t("ingredientLabel")}
              autoFocus
            />
          </div>
        ) : (
          <>
            <div className="labelled-control" role="group" aria-labelledby={chipLabelId}>
              <span className="control-label" id={chipLabelId}>
                {t("ingredientLabel")}
              </span>
              <span className="chosen-chip">
                {entryName(entry, locale)}
                <button
                  type="button"
                  className="btn-remove btn-small"
                  aria-label={t("chooseAnother")}
                  onClick={() => {
                    setEntry(null);
                    setError(null);
                  }}
                >
                  &times;
                </button>
              </span>
            </div>
            {entry.stock_mode === "count" && (
              <label className="mini-field">
                {t("count")}
                <input type="number" min="0" value={count} onChange={(event) => setCount(event.target.value)} />
              </label>
            )}
            {entry.stock_mode === "level" && (
              <>
                <label className="mini-field">
                  {t("level")}
                  <select value={level} onChange={(event) => setLevel(event.target.value as StockLevel)}>
                    {STOCK_LEVELS.map((value) => (
                      <option key={value} value={value}>
                        {tLevel(value)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="mini-field">
                  {t("grams")}
                  <input type="number" min="0" value={grams} onChange={(event) => setGrams(event.target.value)} />
                </label>
              </>
            )}
            {entry.stock_mode === "availability" && <p className="hint">{t("availabilityHint")}</p>}
            <label className="mini-field">
              {t("expiresOn")}
              <input type="date" value={expiresOn} onChange={(event) => setExpiresOn(event.target.value)} />
            </label>
            <button type="button" className="btn-primary" onClick={add}>
              {t("add")}
            </button>
          </>
        )}
        <button type="button" className="btn-text" onClick={onClose}>
          {tCommon("cancel")}
        </button>
      </div>
      {error !== null && <Notice kind="error" inline>{errorText(error)}</Notice>}
    </AddArea>
  );
}

function RefList({
  title,
  hint,
  addLabel,
  searchLabel,
  filterLabel,
  testId,
  list,
  anchor,
  items,
  reload,
  search,
  add,
  remove,
}: {
  title: string;
  hint?: string;
  /** The add button's text (after the "+") and the add area's heading. */
  addLabel: string;
  /** The visible label of the dictionary search in the add area. */
  searchLabel: string;
  /** The visible label of the list's filter box. */
  filterLabel: string;
  testId: string;
  /** The page-size key: the choice is kept under `pageSize:<list>`. */
  list: string;
  anchor?: string;
  items: EntryRef[] | null;
  reload: () => void;
  search: (q: string) => Promise<DictionaryEntry[]>;
  add: (id: number) => Promise<unknown>;
  remove: (id: number) => Promise<unknown>;
}) {
  const tCommon = useTranslations("common");
  const errorText = useErrorText();
  const locale = useLocale();
  const [area, areaButton] = useAddArea();
  const [error, setError] = useState<unknown>(null);
  const [addError, setAddError] = useState<unknown>(null);
  const data = items;
  const listSearch = useListSearch(data ?? [], (item) => [item.name_zh, item.name_en], filterLabel);

  /** Runs the action and reloads; false when it failed (the error is shown). */
  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setError(null);
    try {
      await action();
      reload();
      return true;
    } catch (caught) {
      setError(caught);
      return false;
    }
  }

  return (
    <section className="card" id={anchor}>
      <div className="inventory-head">
        <h2>{title}</h2>
        <AddButton label={addLabel} area={area} buttonRef={areaButton} />
      </div>
      {hint && <p className="hint">{hint}</p>}
      {area.adding && (
        <AddArea heading={addLabel}>
          <div className="add-row">
            <div className="add-search">
              <DictionarySearch
                search={search}
                onChoose={async (entry) => {
                  setAddError(null);
                  try {
                    await add(entry.id);
                    reload();
                    area.close();
                  } catch (caught) {
                    setAddError(caught);
                  }
                }}
                label={searchLabel}
                autoFocus
              />
            </div>
            <button
              type="button"
              className="btn-text"
              onClick={() => {
                setAddError(null);
                area.close();
              }}
            >
              {tCommon("cancel")}
            </button>
          </div>
          {addError !== null && <Notice kind="error" inline>{errorText(addError)}</Notice>}
        </AddArea>
      )}
      {data?.length === 0 && <p className="hint">{tCommon("none")}</p>}
      {listSearch.box}
      {listSearch.empty}
      <PagedList key={listSearch.resetKey} items={listSearch.filtered} list={list}>
        {(visible) =>
          visible.map((item) => (
            <li key={item.id} data-testid={`${testId}-${item.id}`}>
              <span>{entryName(asEntry(item), locale)}</span>
              <button type="button" className="btn-remove btn-small" onClick={() => run(() => remove(item.id))}>
                {tCommon("remove")}
              </button>
            </li>
          ))
        }
      </PagedList>
      {error !== null && <Notice kind="error">{errorText(error)}</Notice>}
    </section>
  );
}

const TABS = ["stock", "always", "cookware"] as const;
type Tab = (typeof TABS)[number];

export function InventoryManager() {
  const t = useTranslations("inventory");
  const tCommon = useTranslations("common");
  const tLevel = useTranslations("level");
  const errorText = useErrorText();
  const locale = useLocale();
  const [sort, setSort] = useState<"name" | "expiry">("name");
  const [error, setError] = useState<unknown>(null);
  const { data, reload } = useLoad(() => api.listInventory(sort), [sort]);
  const stockSearch = useListSearch(data ?? [], (row) => [row.name_zh, row.name_en], t("filterStock"));
  const always = useLoad(api.listAlwaysInStock, []);
  const owned = useLoad(api.listOwnedCookware, []);
  // The plan card used to link to #cookware, so that fragment still opens the cookware tab.
  const { chosen, choose } = useUrlTab(TABS, "/inventory", { cookware: "cookware" });
  const tab: Tab = chosen ?? "stock";
  const [stockArea, stockButton] = useAddArea(tab === "stock");
  const tabLabels: Record<Tab, string> = {
    stock: t("tabStock", { count: data?.length ?? 0 }),
    always: t("tabAlways", { count: always.data?.length ?? 0 }),
    cookware: t("tabCookware", { count: owned.data?.length ?? 0 }),
  };

  function amount(row: InventoryRow): string {
    if (row.stock_mode === "count") return String(row.count ?? "");
    if (row.stock_mode === "level" && row.level) {
      return row.grams !== null ? `${tLevel(row.level)} (${row.grams} g)` : tLevel(row.level);
    }
    return "";
  }

  return (
    <div>
      <Tabs
        tabs={TABS.map((value) => ({ value, label: tabLabels[value] }))}
        active={tab}
        onChange={choose}
        label={t("tabsLabel")}
        idPrefix="inventory"
      />
      <TabPanel idPrefix="inventory" active={tab}>
        {tab === "stock" && (
        <section className="card">
          <div className="inventory-head">
            <h2>{t("stockTitle")}</h2>
            <AddButton label={t("addIngredient")} area={stockArea} buttonRef={stockButton} />
            <span className="segmented-field">
              <span id="inventory-sort-label">{t("sortLabel")}</span>
              <span className="segmented" role="group" aria-labelledby="inventory-sort-label">
                {(["name", "expiry"] as const).map((value) => (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={sort === value}
                    onClick={() => setSort(value)}
                  >
                    {t(value === "name" ? "sortName" : "sortExpiry")}
                  </button>
                ))}
              </span>
            </span>
          </div>
          <p className="hint">{t("stockHint")}</p>
          {stockArea.adding && (
            <AddInventory heading={t("addIngredient")} onAdded={reload} onClose={stockArea.close} />
          )}
          {data?.length === 0 && <p className="hint">{tCommon("none")}</p>}
          {stockSearch.box}
          {stockSearch.empty}
          <PagedList key={stockSearch.resetKey} items={stockSearch.filtered} list="inventory">
            {(visible) =>
              visible.map((row) => (
                <li key={row.ingredient_id} data-testid={`inventory-${row.ingredient_id}`}>
                  <span className="row-main">
                    <strong>{entryName(asEntry(row), locale)}</strong>
                    <span className="hint">
                      {amount(row)}
                      {row.expires_on && ` · ${t("expires", { date: row.expires_on })}`}
                    </span>
                  </span>
                  <button
                    type="button"
                    className="btn-remove btn-small"
                    onClick={async () => {
                      try {
                        await api.deleteInventory(row.ingredient_id);
                        reload();
                      } catch (caught) {
                        setError(caught);
                      }
                    }}
                  >
                    {tCommon("remove")}
                  </button>
                </li>
              ))
            }
          </PagedList>
          {error !== null && <Notice kind="error">{errorText(error)}</Notice>}
        </section>
        )}
        {tab === "always" && (
        <RefList
          title={t("alwaysInStock")}
          hint={t("alwaysInStockHint")}
          addLabel={t("addAlwaysInStock")}
          searchLabel={t("ingredientLabel")}
          filterLabel={t("filterAlways")}
          testId="always"
          list="always-in-stock"
          items={always.data}
          reload={always.reload}
          search={api.searchIngredients}
          add={api.addAlwaysInStock}
          remove={api.removeAlwaysInStock}
        />
        )}
        {tab === "cookware" && (
        <RefList
          title={t("cookwareOwned")}
          hint={t("cookwareOwnedHint")}
          addLabel={t("addCookware")}
          searchLabel={t("cookwareLabel")}
          filterLabel={t("filterCookware")}
          testId="owned"
          list="owned-cookware"
          anchor="cookware"
          items={owned.data}
          reload={owned.reload}
          search={api.searchCookware}
          add={api.addOwnedCookware}
          remove={api.removeOwnedCookware}
        />
        )}
      </TabPanel>
    </div>
  );
}
