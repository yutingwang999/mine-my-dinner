"use client";

import { useFormatter, useTranslations } from "next-intl";
import { useId, useRef, useState } from "react";

import { Notice } from "@/components/Notice";
import { api, type MemoryCandidate, type MemoryItem, type MemoryLine } from "@/lib/api";
import type { ThreadItem } from "@/lib/chat";
import { useErrorText } from "@/lib/errors";

type Props = {
  item: Extract<ThreadItem, { type: "memory" }>;
  /** Gets the updated item a line's undo, choice or answer returned. */
  onChange: (item: MemoryItem) => void;
};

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
  const format = useFormatter();
  const questionId = useId();

  /** An ISO date as month and day in the locale ("12月1日" / "Dec 1"), read as a local date so no zone shifts it. */
  const dayText = (iso: string): string => {
    const [year, month, day] = iso.slice(0, 10).split("-").map(Number);
    return format.dateTime(new Date(year, month - 1, day), { month: "short", day: "numeric" });
  };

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
        if (line.state === "known") return t("noteKnown", { title: line.title ?? "", text: line.text ?? "" });
        if (line.action === "replaces") return t("noteUpdated", { title: line.title ?? "", text: line.text ?? "" }) + said;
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
    // Card dishes and undated candidates (fuzzy matches, items stored before dates) come first as
    // one list in the given order; recent dishes follow, grouped under their plan's date.
    const candidates = line.candidates ?? [];
    const dated = (candidate: MemoryCandidate) => !candidate.on_card && Boolean(candidate.saved_on);
    const flat = candidates.filter((candidate) => !dated(candidate)).sort((a, b) => Number(!!b.on_card) - Number(!!a.on_card));
    const groups = new Map<string, MemoryCandidate[]>();
    for (const candidate of candidates.filter(dated)) {
      const day = candidate.saved_on as string;
      groups.set(day, [...(groups.get(day) ?? []), candidate]);
    }
    const choice = (candidate: MemoryCandidate) => (
      <button
        key={candidate.recipe_id}
        type="button"
        className="btn-small"
        disabled={busy}
        onClick={() => onChoose(candidate.recipe_id)}
      >
        {candidate.title}
      </button>
    );
    return (
      <>
        <span id={questionId}>{t("choose")}</span>
        <span className="memory-actions" role="group" aria-labelledby={questionId}>
          {flat.map(choice)}
          {[...groups].map(([day, dishes]) => (
            <span key={day} className="memory-group">
              <span className="memory-group-label">{t("chooseGroup", { date: dayText(day) })}</span>
              {dishes.map(choice)}
            </span>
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
