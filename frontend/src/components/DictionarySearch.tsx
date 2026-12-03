"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

import { type DictionaryEntry, entryName } from "@/lib/api";

/** The same rule as dictionary matching: a name or alias equal to the text,
 * ignoring case and outer spaces. */
export function namesEntry(entry: DictionaryEntry, text: string): boolean {
  const term = text.trim().toLowerCase();
  return [entry.name_zh, entry.name_en, ...entry.aliases_zh, ...entry.aliases_en].some(
    (name) => !!term && name?.trim().toLowerCase() === term,
  );
}

type Props<T extends DictionaryEntry> = {
  search: (q: string) => Promise<T[]>;
  /** Also gets the typed text, so a caller can keep the user's own wording. */
  onChoose: (entry: T, typed: string) => void;
  /** When given, the search shows its own cancel button; a panel with its own cancel omits it. */
  onCancel?: () => void;
  /** When given, the typed text can be added as a new entry, under this label. */
  onAddUnlisted?: (name: string) => void;
  unlistedLabel?: (name: string) => string;
  /**
   * The entry the caller has chosen, shown as the pressed chip among the results. Choosing
   * closes the dropdown, so the pressed chip shows once the user searches again.
   */
  selectedId?: number | null;
  /** A visible label above the box; it then names the input instead of the default text. */
  label?: string;
  /** Focus the box when it appears. */
  autoFocus?: boolean;
};

export function DictionarySearch<T extends DictionaryEntry>({
  search,
  onChoose,
  onCancel,
  onAddUnlisted,
  unlistedLabel,
  selectedId,
  label,
  autoFocus,
}: Props<T>) {
  const t = useTranslations("line");
  const locale = useLocale();
  const [query, setQuery] = useState("");
  // Results remember their query, so a slow older response never shows for newer text.
  const [found, setFound] = useState<{ query: string; entries: T[] } | null>(null);
  const latest = useRef("");
  const box = useRef<HTMLInputElement>(null);
  const inputId = useId();
  useEffect(() => {
    if (autoFocus) box.current?.focus();
  }, [autoFocus]);
  // The dropdown covers the content below, so it closes on choosing, on Escape and when the
  // focus leaves the field; the typed text stays, and focusing or typing opens it again.
  const [closed, setClosed] = useState(false);

  async function update(value: string) {
    setQuery(value);
    setClosed(false);
    latest.current = value;
    if (!value.trim()) {
      setFound(null);
      return;
    }
    let entries: T[];
    try {
      entries = await search(value);
    } catch {
      entries = [];
    }
    if (latest.current === value) {
      setFound({ query: value, entries });
    }
  }

  const results = found?.query === query ? found.entries : null;
  const term = query.trim();
  const hasExactMatch = (results ?? []).some((entry) => namesEntry(entry, query));
  const showUnlisted = Boolean(onAddUnlisted && unlistedLabel && results !== null && term && !hasExactMatch);
  // The dropdown's content: the results for the current query, until an entry is chosen.
  const shown = closed ? null : results;

  return (
    <div className="dictionary-search">
      {label && (
        <label className="control-label" htmlFor={inputId}>
          {label}
        </label>
      )}
      <div className="search-bar">
        {/* The results float under the box, over the content below, so typing never moves it. */}
        <span
          className="search-field"
          onKeyDown={(event) => {
            // Escape that cancels an IME composition leaves the dropdown open.
            if (event.key !== "Escape" || event.nativeEvent.isComposing || closed || results === null) return;
            event.preventDefault();
            // Focus first: focusing the box from a result would otherwise reopen it.
            box.current?.focus();
            setClosed(true);
          }}
          onBlur={(event) => {
            // Focus moving to a result stays inside the field; anywhere else closes it.
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setClosed(true);
          }}
        >
          <input
            ref={box}
            id={inputId}
            type="search"
            onFocus={() => setClosed(false)}
            onClick={() => setClosed(false)}
            aria-label={label ? undefined : t("search")}
            placeholder={t("search")}
            value={query}
            onChange={(event) => update(event.target.value)}
          />
          {shown !== null && (
            <div
              className="search-dropdown"
              // A click on a result keeps the focus in the field, so the click is not lost
              // to a close on blur in browsers that do not focus a clicked button.
              onMouseDown={(event) => event.preventDefault()}
            >
              {shown.length === 0 && <p>{t("noResults")}</p>}
              {showUnlisted && (
                <button type="button" className="btn-text btn-small" onClick={() => onAddUnlisted?.(term)}>
                  {unlistedLabel?.(term)}
                </button>
              )}
              {shown.length > 0 && (
                <ul className="search-results">
                  {shown.map((entry) => {
                    const name = entryName(entry, locale);
                    return (
                      <li key={entry.id}>
                        <button
                          type="button"
                          className="chip btn-small"
                          aria-label={`${t("choose")} ${name}`}
                          aria-pressed={selectedId === undefined ? undefined : selectedId === entry.id}
                          onClick={() => {
                            setClosed(true);
                            onChoose(entry, query);
                          }}
                        >
                          {name}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          )}
        </span>
        {onCancel && (
          <button type="button" onClick={onCancel}>
            {t("cancel")}
          </button>
        )}
      </div>
    </div>
  );
}
