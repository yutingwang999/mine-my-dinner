"use client";

import { useTranslations } from "next-intl";
import { useId, useRef, useState } from "react";

import { Notice } from "@/components/Notice";
import { api, type MemoryItem, type MemoryLine } from "@/lib/api";
import type { ThreadItem } from "@/lib/chat";
import { useErrorText } from "@/lib/errors";

type Props = {
  item: Extract<ThreadItem, { type: "memory" }>;
  /** Gets the updated item a line's undo, choice or answer returned. */
  onChange: (item: MemoryItem) => void;
};

/** The chooser lists at most this many dishes (the backend caps fuzzy candidates at the same). */
const MAX_CANDIDATES = 5;
/** Lines whose effect the user can take back. */
const UNDOABLE = new Set(["applied", "confirmed"]);

/** What the chat remembered from a user message, one line each, under that message. */
export function MemoryNote({ item, onChange }: Props) {
  const [busy, setBusy] = useState<number | null>(null);
  const [errors, setErrors] = useState<Record<number, unknown>>({});
  const errorText = useErrorText();
  // A second click before the first request returns is ignored, even before a re-render.
  const running = useRef(false);

  async function run(line: MemoryLine, action: () => Promise<MemoryItem>) {
    if (running.current) return;
    running.current = true;
    setBusy(line.index);
    setErrors((current) => Object.fromEntries(Object.entries(current).filter(([key]) => Number(key) !== line.index)));
    try {
      onChange(await action());
    } catch (caught) {
      setErrors((current) => ({ ...current, [line.index]: caught }));
    } finally {
      running.current = false;
      setBusy(null);
    }
  }

  return (
    <ul className="memory-note hint">
      {item.lines.map((line) => (
        <li key={line.index} className="memory-line">
          <MemoryLineView
            line={line}
            busy={busy !== null}
            onUndo={() => run(line, () => api.undoMemory(item.writeId, line.index))}
            onChoose={(recipeId) => run(line, () => api.chooseMemoryDish(item.writeId, line.index, recipeId))}
            onConfirm={(accept) => run(line, () => api.confirmMemoryAllergy(item.writeId, line.index, accept))}
          />
          {line.index in errors && (
            <Notice kind="error" inline>
              {errorText(errors[line.index])}
            </Notice>
          )}
        </li>
      ))}
    </ul>
  );
}

type LineProps = {
  line: MemoryLine;
  busy: boolean;
  onUndo: () => void;
  onChoose: (recipeId: number | null) => void;
  onConfirm: (accept: boolean) => void;
};

function MemoryLineView({ line, busy, onUndo, onChoose, onConfirm }: LineProps) {
  const t = useTranslations("chat.memory");
  const tAllergen = useTranslations("allergen");
  const tErrors = useTranslations("errors");
  const questionId = useId();

  /** The allergy's name: the allergen, the dictionary entry, or the food as said. */
  const allergyName = (): string => {
    if (line.target === "allergen" && line.allergen) return tAllergen(line.allergen);
    if (line.target === "ingredient" && line.ingredient_name) return line.ingredient_name;
    return line.food ?? "";
  };

  /** A saved rule's wording, by its type (a text allergy answer is a restriction). */
  const ruleText = (shown: string): string =>
    line.rule_type === "dislike" ? t("ruleDislike", { shown }) : t("ruleRestriction", { shown });

  const said = line.said ? t("said", { said: line.said }) : "";

  /** The line's sentence; a line that asks something (choose, offered) is handled before it. */
  const sentence = (): string => {
    switch (line.kind) {
      case "rating":
        if (line.state === "dismissed") return t("dismissed");
        if (line.state === "not_found") return t("notFound", { dish: line.dish ?? "" });
        return t("rating", { title: line.title ?? "", score: line.score ?? 0 }) + said;
      case "note":
        if (line.state === "dismissed") return t("dismissed");
        if (line.state === "not_found") return t("notFound", { dish: line.dish ?? "" });
        return t("note", { title: line.title ?? "", text: line.text ?? "" }) + said;
      case "preference": {
        const text = line.text ?? "";
        if (line.action === "same") return t("preferenceSame", { text });
        if (line.action === "replaces") return t("preferenceReplaces", { text, old: line.replaced_text ?? "" });
        return t("preferenceAdd", { text });
      }
      case "rule":
        return line.state === "known" ? t("ruleKnown", { shown: line.shown ?? "" }) : ruleText(line.shown ?? "");
      case "allergy":
        if (line.state === "declined") return t("allergyDeclined");
        if (line.state === "known") return t("ruleKnown", { shown: allergyName() });
        return line.rule_type === "allergy"
          ? t("allergyConfirmed", { name: allergyName() })
          : ruleText(line.food ?? "");
      case "diet_word":
        return tErrors("diet_word");
      default:
        return "";
    }
  };

  if (line.kind === "allergy" && line.state === "offered") {
    const asText = line.target === "text";
    return (
      <>
        <span>{asText ? t("textOffer", { food: line.food ?? "" }) : t("allergyOffer", { name: allergyName() })}</span>
        <span className="memory-actions">
          <button type="button" className="btn-primary btn-small" disabled={busy} onClick={() => onConfirm(true)}>
            {asText ? t("textAccept") : t("allergyAccept")}
          </button>
          <button type="button" className="btn-small" disabled={busy} onClick={() => onConfirm(false)}>
            {t("allergyDecline")}
          </button>
        </span>
      </>
    );
  }

  if (line.state === "choose") {
    return (
      <>
        <span id={questionId}>{t("choose")}</span>
        <span className="memory-actions" role="group" aria-labelledby={questionId}>
          {(line.candidates ?? []).slice(0, MAX_CANDIDATES).map((candidate) => (
            <button
              key={candidate.recipe_id}
              type="button"
              className="btn-small"
              disabled={busy}
              onClick={() => onChoose(candidate.recipe_id)}
            >
              {candidate.title}
            </button>
          ))}
          <button type="button" className="btn-text btn-small" disabled={busy} onClick={() => onChoose(null)}>
            {t("chooseNone")}
          </button>
        </span>
      </>
    );
  }

  const undone = line.state === "undone";
  return (
    <>
      <span className={undone ? "memory-undone" : undefined}>{sentence()}</span>
      {undone && <span>{t("undone")}</span>}
      {UNDOABLE.has(line.state) && (
        <button type="button" className="btn-text btn-small" disabled={busy} onClick={onUndo}>
          {t("undo")}
        </button>
      )}
    </>
  );
}
