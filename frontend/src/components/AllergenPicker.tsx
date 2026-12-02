"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { type Allergen, ALLERGENS, api, type EntrySuggestion } from "@/lib/api";

type Status = "loading" | "suggested" | "none" | "unavailable";

type Suggestion = EntrySuggestion;

// Requests still waiting, so the same name asked twice at once costs one model call.
// Development mode runs every effect twice, which would otherwise double each request.
const pending = new Map<string, Promise<Suggestion>>();

function suggestOnce(name: string): Promise<Suggestion> {
  let request = pending.get(name);
  if (request === undefined) {
    request = api.suggestEntry(name).finally(() => pending.delete(name));
    pending.set(name, request);
  }
  return request;
}

type Confirmed = "list" | "none" | null;

type Props = {
  name: string;
  /** Null until the user confirms, which means the allergens stay unknown. */
  onChange?: (allergens: Allergen[] | null) => void;
  /** Called once when the model answers, so a form can prefill what else it suggests. */
  onSuggestion?: (suggestion: EntrySuggestion) => void;
  /**
   * "confirm" (the default): the two buttons confirm a value, which a form saves later.
   * "save": the two buttons save at once through `onSave` (the plan card's resolve panel).
   */
  mode?: "confirm" | "save";
  /** In "save" mode: saves the ticked allergens, or an empty list for "contains none". */
  onSave?: (allergens: Allergen[]) => void;
  /** In "save" mode: disables both buttons while a save runs. */
  busy?: boolean;
};

/**
 * In confirm mode (the default): checkboxes only. Ticked allergens are the confirmed list,
 * the "contains none" box confirms none, and nothing ticked keeps them unknown; onChange
 * gets each change. A model's suggestion is pre-ticked and counts as the list (the user
 * decided so), with a line asking the user to check it, unless the user already touched
 * the boxes. An empty suggestion is never treated as "contains none".
 * In save mode (the plan card): the suggestion is preselected and two buttons save at once.
 */
export function AllergenPicker({ name, onChange, onSuggestion, mode = "confirm", onSave, busy = false }: Props) {
  const t = useTranslations("allergens");
  const tAllergen = useTranslations("allergen");
  const locale = useLocale();
  const [status, setStatus] = useState<Status>("loading");
  const [selected, setSelected] = useState<Allergen[]>([]);
  const [confirmed, setConfirmed] = useState<Confirmed>(null);
  // True while the ticks are the model's suggestion, untouched by the user.
  const [fromSuggestion, setFromSuggestion] = useState(false);
  // The user changed a box: a suggestion arriving later never overwrites that.
  const touched = useRef(false);
  // The ticks came from a suggestion and nobody touched them since.
  const suggestionTicked = useRef(false);
  const preselect = mode === "save";
  const suggestionHandler = useRef(onSuggestion);
  const changeHandler = useRef(onChange);
  useEffect(() => {
    suggestionHandler.current = onSuggestion;
    changeHandler.current = onChange;
  });

  useEffect(() => {
    let active = true;
    // A new name: untouched ticks from the old name's suggestion would otherwise be saved
    // for the new name, so they go; a choice the user made stays.
    if (suggestionTicked.current && !touched.current) {
      suggestionTicked.current = false;
      setSelected([]);
      setConfirmed(null);
      setFromSuggestion(false);
      changeHandler.current?.(null);
    }
    suggestOnce(name)
      .then((suggestion) => {
        const { suggested } = suggestion;
        if (!active) return;
        // A reply without these parts counts as no suggestion for them.
        suggestionHandler.current?.({
          ...suggestion,
          category: suggestion.category ?? null,
          stock_mode: suggestion.stock_mode ?? null,
        });
        if (suggested === null) {
          setStatus("unavailable");
        } else {
          if (preselect) {
            setSelected(suggested);
          } else if (suggested.length > 0 && !touched.current) {
            const list = ALLERGENS.filter((item) => suggested.includes(item));
            setSelected(list);
            setConfirmed("list");
            setFromSuggestion(true);
            suggestionTicked.current = true;
            changeHandler.current?.(list);
          }
          setStatus(suggested.length > 0 ? "suggested" : "none");
        }
      })
      .catch(() => active && setStatus("unavailable"));
    return () => {
      active = false;
    };
  }, [name, preselect]);

  const join = (items: string[]) => items.join(locale === "zh" ? "、" : ", ");

  function confirm(value: Confirmed, allergens: Allergen[]) {
    touched.current = true;
    suggestionTicked.current = false;
    setFromSuggestion(false);
    setConfirmed(value);
    onChange?.(value === "list" ? allergens : value === "none" ? [] : null);
  }

  function toggle(allergen: Allergen) {
    const next = selected.includes(allergen)
      ? selected.filter((item) => item !== allergen)
      : ALLERGENS.filter((item) => item === allergen || selected.includes(item));
    setSelected(next);
    // In confirm mode the ticks are the value; an allergen clears "contains none".
    if (!preselect) confirm(next.length > 0 ? "list" : null, next);
  }

  function toggleNone() {
    if (confirmed === "none") {
      confirm(null, []);
    } else {
      setSelected([]);
      confirm("none", []);
    }
  }

  return (
    <fieldset className="allergen-picker allergen-picker-bare">
      <legend>{t("title")}</legend>
      {/* In confirm mode a suggestion is described by the status line under the boxes. */}
      {(preselect || status !== "suggested") && (
        <p>
          {status === "loading" && t("loading")}
          {status === "suggested" && t("suggested")}
          {status === "none" && t("noneSuggested")}
          {status === "unavailable" && t("unavailable")}
        </p>
      )}
      {ALLERGENS.map((allergen) => (
        <label key={allergen} className="allergen-option">
          <input
            type="checkbox"
            checked={selected.includes(allergen)}
            onChange={() => toggle(allergen)}
          />
          {tAllergen(allergen)}
        </label>
      ))}
      {mode === "save" ? (
        <div className="actions">
          <button
            type="button"
            className="btn-primary"
            disabled={selected.length === 0 || busy}
            onClick={() => onSave?.(selected)}
          >
            {t("saveSelected")}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setSelected([]);
              onSave?.([]);
            }}
          >
            {t("saveNone")}
          </button>
        </div>
      ) : (
        <>
          <div>
            <label className="allergen-option">
              <input type="checkbox" checked={confirmed === "none"} onChange={toggleNone} />
              {t("noneBox")}
            </label>
          </div>
          <p role="status" className="allergen-status">
            {fromSuggestion && t("fromSuggestion", { list: join(selected.map((item) => tAllergen(item))) })}
            {!fromSuggestion && confirmed === "list" &&
              t("confirmedList", { list: join(selected.map((item) => tAllergen(item))) })}
            {confirmed === "none" && t("confirmedNone")}
            {confirmed === null && t("unconfirmed")}
          </p>
        </>
      )}
    </fieldset>
  );
}
