"use client";

import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";

import { DictionarySearch } from "@/components/DictionarySearch";
import { Notice } from "@/components/Notice";
import {
  type Allergen,
  ALLERGENS,
  api,
  entryName,
  type IngredientEntry,
  type Rule,
  RULE_TYPES,
  type RuleType,
  type RuleWrite,
} from "@/lib/api";
import { useErrorText } from "@/lib/errors";

type Target = "allergen" | "ingredient" | "text";

/** An allergy names a listed allergen or an entry, never free text, so code can check it. */
function targetsFor(ruleType: RuleType): Target[] {
  return ruleType === "allergy" ? ["allergen", "ingredient"] : ["allergen", "ingredient", "text"];
}

type AddRuleProps = {
  /** Saves the rule; a thrown error is shown under the form. `entry` is the chosen ingredient. */
  onAdd: (rule: RuleWrite, entry: IngredientEntry | null) => Promise<void>;
  /**
   * Tells a refused rule somewhere else instead of under the form (the People page's line
   * under the person); called with null when a new attempt starts.
   */
  onError?: (error: unknown) => void;
  /** False where the area already has its one primary button (the diner card's confirm). */
  primary?: boolean;
};

/** The form that adds one dietary rule (people page and diner card). */
export function AddRule({ onAdd, onError, primary = true }: AddRuleProps) {
  const t = useTranslations("people");
  const tRule = useTranslations("ruleType");
  const tAllergen = useTranslations("allergen");
  const errorText = useErrorText();
  const locale = useLocale();
  const [ruleType, setRuleType] = useState<RuleType>("allergy");
  const [target, setTarget] = useState<Target>("allergen");
  const [allergen, setAllergen] = useState<Allergen>(ALLERGENS[0]);
  const [ingredient, setIngredient] = useState<IngredientEntry | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<unknown>(null);

  const targets = targetsFor(ruleType);
  const current = targets.includes(target) ? target : targets[0];
  const targetLabels: Record<Target, string> = {
    allergen: t("targetAllergen"),
    ingredient: t("targetIngredient"),
    text: t("targetText"),
  };

  // The form's own notice, unless the caller tells refusals elsewhere.
  const report = onError ?? setError;
  // Whether a refusal from this form is showing, so a field change clears only that one
  // (the People page's line also tells the person's other refusals).
  const [refused, setRefused] = useState(false);

  /** A field changed: the refusal was about the rule as it was, so it goes. */
  function edited() {
    if (!refused) return;
    setRefused(false);
    report(null);
  }

  async function add() {
    setRefused(false);
    report(null);
    try {
      await onAdd(
        {
          rule_type: ruleType,
          allergen: current === "allergen" ? allergen : null,
          ingredient_id: current === "ingredient" ? (ingredient?.id ?? null) : null,
          text: current === "text" ? text : null,
        },
        current === "ingredient" ? ingredient : null,
      );
      setIngredient(null);
      setText("");
    } catch (caught) {
      setRefused(true);
      report(caught);
    }
  }

  return (
    <div className="rule-editor">
      <div className="line-fields">
        <label className="mini-field rule-type">
          {t("ruleType")}
          <select
            value={ruleType}
            onChange={(event) => {
              setRuleType(event.target.value as RuleType);
              edited();
            }}
          >
            {RULE_TYPES.map((value) => (
              <option key={value} value={value}>
                {tRule(value)}
              </option>
            ))}
          </select>
        </label>
        <label className="mini-field rule-target">
          {t("target")}
          <select
            value={current}
            onChange={(event) => {
              setTarget(event.target.value as Target);
              edited();
            }}
          >
            {targets.map((value) => (
              <option key={value} value={value}>
                {targetLabels[value]}
              </option>
            ))}
          </select>
        </label>
        {current === "allergen" && (
          <label className="mini-field rule-value">
            {t("allergen")}
            <select
              value={allergen}
              onChange={(event) => {
                setAllergen(event.target.value as Allergen);
                edited();
              }}
            >
              {ALLERGENS.map((value) => (
                <option key={value} value={value}>
                  {tAllergen(value)}
                </option>
              ))}
            </select>
          </label>
        )}
        {current === "ingredient" &&
          (ingredient ? (
            <div className="mini-field rule-value">
              {t("ingredientField")}
              <span className="rule-chosen">
                {entryName(ingredient, locale)}{" "}
                <button
                  type="button"
                  className="btn-remove btn-small"
                  onClick={() => {
                    setIngredient(null);
                    edited();
                  }}
                >
                  ×
                </button>
              </span>
            </div>
          ) : (
            // Labelled like the other fields so the row's controls line up; no cancel button,
            // since there is nothing chosen yet to cancel.
            <div className="mini-field rule-value rule-ingredient">
              {t("ingredientField")}
              <DictionarySearch
                search={api.searchIngredients}
                onChoose={(entry) => {
                  setIngredient(entry);
                  edited();
                }}
              />
            </div>
          ))}
        {current === "text" && (
          <label className="mini-field rule-value">
            {t("text")}
            <input
              value={text}
              onChange={(event) => {
                setText(event.target.value);
                edited();
              }}
            />
          </label>
        )}
        {/* At the end of the row, after fields of fixed widths (the third one the same width
            for every target kind), so it never moves when the target kind changes. */}
        <button type="button" className={primary ? "btn-primary" : undefined} onClick={add}>
          {t("addRule")}
        </button>
      </div>
      {error !== null && (
        // An inline warning line, as the People page tells the same refusal under the person.
        <Notice kind="warning" inline role="alert">
          {errorText(error)}
        </Notice>
      )}
    </div>
  );
}

/** What a rule shows: its target names, without the id. */
export type ShownRule = Pick<Rule, "rule_type" | "allergen" | "ingredient_id" | "text"> & {
  ingredient_name_zh: string | null;
  ingredient_name_en: string | null;
};

/** "Allergy: Peanut", in the current language. */
export function useRuleText(wide = false): (rule: ShownRule) => string {
  const tRule = useTranslations("ruleType");
  const tAllergen = useTranslations("allergen");
  const locale = useLocale();
  return (rule) => {
    const target = rule.allergen
      ? tAllergen(rule.allergen)
      : rule.ingredient_id
        ? entryName(
            {
              id: rule.ingredient_id,
              name_zh: rule.ingredient_name_zh,
              name_en: rule.ingredient_name_en,
              aliases_zh: [],
              aliases_en: [],
              source: "",
            },
            locale,
          )
        : rule.text;
    // Chinese rules use a full-width colon (the diner card and the People page pass `wide`).
    const colon = wide && locale.startsWith("zh") ? "：" : ": ";
    return `${tRule(rule.rule_type)}${colon}${target}`;
  };
}

export function RuleText({ rule, wide = false }: { rule: ShownRule; wide?: boolean }) {
  return <>{useRuleText(wide)(rule)}</>;
}
