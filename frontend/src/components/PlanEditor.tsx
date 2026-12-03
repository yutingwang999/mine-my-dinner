"use client";

import { useLocale, useTranslations } from "next-intl";
import { type FormEvent, type Ref, useEffect, useId, useRef, useState } from "react";

import { ResolveUnknownName } from "@/components/AllergenResolvePanels";
import { Notice } from "@/components/Notice";
import { ApiError } from "@/lib/api";
import type { ChatPlan, Locale } from "@/lib/chat";
import { useErrorText } from "@/lib/errors";
import {
  addDish,
  type CardRef,
  type Conflict,
  keepDish,
  MEAL_KEY,
  removeDish,
  restorePlan,
  type SearchDislike,
  searchPlan,
  type SearchResult,
} from "@/lib/planEdits";

/** Who a conflict or dislike is about: the user as "you", a guest without a name as "a guest". */
type Person = { diner_name: string | null; is_self: boolean };

/** The sentences for conflicts (plan 3a spec 5.2), written from the conflict's fields. */
export function useConflictText() {
  const t = useTranslations("chat.edit");
  const tAllergen = useTranslations("allergen");
  const who = (person: Person) => (person.is_self ? t("self") : (person.diner_name ?? t("guest")));
  const rule = (person: Person, ruleType: string | null, target: string) =>
    t("rule", {
      type: ruleType === "allergy" ? "allergy" : ruleType === "dislike" ? "dislike" : "restriction",
      self: person.is_self ? "yes" : "no",
      target,
    });
  const target = (conflict: Conflict) =>
    conflict.kind === "allergen" && conflict.allergen
      ? tAllergen(conflict.allergen)
      : conflict.kind === "ingredient"
        ? (conflict.ingredient_name ?? "")
        : (conflict.text ?? "");
  const lines = (conflict: Conflict) => conflict.lines.join(t("lineSeparator"));
  // This meal's own wish ("今天不想吃肉", plan 3b-1b spec 5.4) is never shown as a person's rule.
  const mealWish = (conflict: Conflict) =>
    conflict.diner_key === MEAL_KEY ? t("mealWish", { name: target(conflict) }) : null;
  return {
    /** "小王：忌口 豆腐", "这顿不要肉", or "花椒油：过敏原未知" for unknown allergens. */
    line: (conflict: Conflict) =>
      conflict.kind === "unknown_allergens"
        ? t("unknownLine", { lines: lines(conflict) })
        : (mealWish(conflict) ??
          t("line", { who: who(conflict), rule: rule(conflict, conflict.rule_type, target(conflict)) })),
    dislike: (dislike: SearchDislike) =>
      t("line", { who: who(dislike), rule: rule(dislike, "dislike", dislike.line) }),
    /** A conflict the user confirmed: "已确认保留：小王 忌口 牛肉". */
    kept: (conflict: Conflict) => {
      if (conflict.kind === "unknown_allergens") return t("keptUnknown", { lines: lines(conflict) });
      if (conflict.diner_key === MEAL_KEY) return t("keptMealWish", { name: target(conflict) });
      return t("kept", { who: who(conflict), rule: rule(conflict, conflict.rule_type, target(conflict)) });
    },
    /** Why a dish already in the plan is marked red: what changed since planning. */
    reason: (conflict: Conflict) => {
      if (conflict.kind === "unknown_allergens") return t("reasonUnknown", { lines: lines(conflict) });
      const wish = mealWish(conflict);
      if (wish !== null) return t("reasonMealWish", { wish, lines: lines(conflict) || target(conflict) });
      return t("reason", {
        who: who(conflict),
        rule: rule(conflict, conflict.rule_type, target(conflict)),
        lines: lines(conflict) || target(conflict),
      });
    },
  };
}

/** An add or keep the backend refused until its conflicts are confirmed. */
export type Asking = { action: "add" | "keep"; recipeId: number; conflicts: Conflict[] };

/**
 * The card's edit calls. Each returns true when the edit applied (the new card is passed to
 * `onEdited`); a 409 `needs_confirmation` opens `asking` instead of an error, and a 409
 * `thread_busy` or `stale_card` also calls `onRefused`, so the page can disable editing. `onEditing` hears
 * when a request starts and ends, so the page blocks sending a message meanwhile.
 */
export function usePlanEdit({
  threadId,
  card,
  onEdited,
  onRefused,
  onEditing,
}: {
  threadId: string;
  /** The card the edits are made on: the reply's id and the version shown. */
  card: CardRef;
  onEdited: (plan: ChatPlan) => void;
  onRefused?: (code: string) => void;
  onEditing?: (saving: boolean) => void;
}) {
  const locale = useLocale() as Locale;
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [asking, setAsking] = useState<Asking | null>(null);

  function fail(caught: unknown) {
    setError(caught);
    if (caught instanceof ApiError && (caught.code === "thread_busy" || caught.code === "stale_card")) {
      onRefused?.(caught.code);
    }
  }

  async function run(call: () => Promise<ChatPlan>, ask?: Omit<Asking, "conflicts">): Promise<boolean> {
    setSaving(true);
    onEditing?.(true);
    setError(null);
    try {
      const plan = await call();
      setAsking(null);
      onEdited(plan);
      return true;
    } catch (caught) {
      if (ask && caught instanceof ApiError && caught.code === "needs_confirmation") {
        const conflicts = Array.isArray(caught.body.conflicts) ? (caught.body.conflicts as Conflict[]) : [];
        setAsking({ ...ask, conflicts });
      } else {
        setAsking(null);
        fail(caught);
      }
      return false;
    } finally {
      setSaving(false);
      onEditing?.(false);
    }
  }

  const add = (recipeId: number, confirm: Conflict[] = []) =>
    run(() => addDish(threadId, card, recipeId, confirm, locale), { action: "add", recipeId });
  const keep = (recipeId: number, confirm: Conflict[]) =>
    run(() => keepDish(threadId, card, recipeId, confirm, locale), { action: "keep", recipeId });

  return {
    saving,
    error,
    asking,
    /**
     * A search refused as busy or as a stale card: told as the card's edit error (which outlives
     * the search row) and passed on to the page, which reads the thread again.
     */
    refused: (caught: ApiError) => fail(caught),
    /** Drops the edit error (a busy refusal on a card that no longer takes edits). */
    clearError: () => setError(null),
    remove: (recipeId: number) => run(() => removeDish(threadId, card, recipeId, locale)),
    add,
    keep,
    restore: () => run(() => restorePlan(threadId, card, locale)),
    /** Sends the asked action again with every conflict it named confirmed. */
    confirm: () =>
      asking === null
        ? Promise.resolve(false)
        : asking.action === "add"
          ? add(asking.recipeId, asking.conflicts)
          : keep(asking.recipeId, asking.conflicts),
    cancel: () => setAsking(null),
  };
}

export type PlanEdit = ReturnType<typeof usePlanEdit>;

/**
 * The question under a conflicting dish's lines (the search result's conflict lines, or the
 * dish's reasons), when adding or keeping it needs a confirmation. A conflict the backend named
 * that is not among the lines above gets its own warning line first, so the question never
 * points at something not shown. When an ingredient's allergens are unknown, it can be
 * confirmed on the spot, and the add or keep is asked again (`onRecheck`).
 */
export function ConflictQuestion({
  asking,
  shown,
  questionId,
  onRecheck,
}: {
  asking: Asking;
  /** The conflicts listed right above the question. */
  shown: Conflict[];
  /** Names the confirmation buttons' group. */
  questionId: string;
  onRecheck?: () => void;
}) {
  const t = useTranslations("chat.edit");
  const text = useConflictText();
  const above = new Set(shown.map((conflict) => text.line(conflict)));
  const missing = asking.conflicts.filter((conflict) => !above.has(text.line(conflict)));
  const unknownLines = [
    ...new Set(asking.conflicts.filter((c) => c.kind === "unknown_allergens").flatMap((c) => c.lines)),
  ];
  const count = asking.conflicts.length;
  return (
    <>
      {missing.map((conflict, index) => (
        <Notice key={index} kind="warning" inline>
          {text.line(conflict)}
        </Notice>
      ))}
      <p id={questionId} className="plan-confirm-question">
        {t(asking.action === "add" ? "askAdd" : "askKeep", { count })}
      </p>
      {onRecheck && unknownLines.length > 0 && (
        <div className="plan-confirm-unknown">
          <p className="hint">{t("confirmUnknownHint")}</p>
          <ul className="left-out-list">
            {unknownLines.map((name) => (
              <li key={name}>
                <span>{name}</span>
                <ResolveUnknownName name={name} onResolved={onRecheck} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

/**
 * The two small buttons that take the place of "Add" or "Keep it" while the question is
 * asked: cancel, and add or keep anyway. A group named by the question, which takes focus
 * when it appears, so a screen reader reads the question.
 */
export function ConfirmButtons({
  asking,
  questionId,
  disabled,
  onConfirm,
  onCancel,
  className,
}: {
  asking: Asking;
  questionId: string;
  disabled: boolean;
  onConfirm: () => void;
  onCancel: () => void;
  /** For layout only. */
  className?: string;
}) {
  const t = useTranslations("chat.edit");
  const group = useRef<HTMLDivElement | null>(null);
  // An inline confirmation, not a modal: focus moves to it when it opens.
  useEffect(() => group.current?.focus(), []);
  return (
    <div
      ref={group}
      role="group"
      tabIndex={-1}
      aria-labelledby={questionId}
      className={className ? `plan-confirm-actions ${className}` : "plan-confirm-actions"}
    >
      <button type="button" className="btn-small" disabled={disabled} onClick={onCancel}>
        {t("cancel")}
      </button>
      <button type="button" className="btn-primary btn-small" disabled={disabled} onClick={onConfirm}>
        {asking.action === "add" ? t("confirmAdd") : t("confirmKeep")}
      </button>
    </div>
  );
}

/** How many search results show before "Show more". */
const FIRST_RESULTS = 5;

/** "+ Add a dish": a search of the library inside the card, each result with its markers. */
export function AddDish({
  threadId,
  replyId,
  edit,
  disabled,
  planIds,
  buttonRef,
}: {
  threadId: string;
  replyId: string;
  edit: PlanEdit;
  disabled: boolean;
  /** The dishes now in the plan: a result's "already in the plan" mark follows them. */
  planIds: number[];
  /** The "+ Add a dish" button, which gets focus after a dish is removed. */
  buttonRef?: Ref<HTMLButtonElement>;
}) {
  const t = useTranslations("chat.edit");
  const tPlan = useTranslations("chat.plan");
  const tDish = useTranslations("dishType");
  const locale = useLocale() as Locale;
  const errorText = useErrorText();
  const text = useConflictText();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  // The result with the text it was searched for, which the empty message names.
  const [result, setResult] = useState<(SearchResult & { query: string }) | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // The first results only, so the card stays short; "Show more" reveals the rest.
  const [showAll, setShowAll] = useState(false);
  const input = useRef<HTMLInputElement | null>(null);
  const row = useRef<HTMLDivElement | null>(null);
  // The question of the result being confirmed (one at a time), which names its buttons.
  const questionId = useId();
  // Closing puts focus back on "+ Add a dish", which takes the search's place again.
  const refocus = useRef(false);
  // Typing goes to the search box, not the chat composer, as soon as the search opens.
  useEffect(() => {
    if (open) input.current?.focus();
    else if (refocus.current) {
      refocus.current = false;
      row.current?.querySelector<HTMLButtonElement>(".plan-add-open")?.focus();
    }
  }, [open]);
  const busy = disabled || edit.saving;
  // Only an add is asked here; a keep is asked on its dish in the card.
  const asking = edit.asking?.action === "add" ? edit.asking : null;

  function close() {
    refocus.current = true;
    setOpen(false);
    setResult(null);
    setQuery("");
    setError(null);
    edit.cancel();
  }

  async function search(event: FormEvent) {
    event.preventDefault();
    const q = query.trim();
    if (!q) return;
    setSearching(true);
    setError(null);
    try {
      setResult({ ...(await searchPlan(threadId, replyId, q, locale)), query: q });
      setShowAll(false);
    } catch (caught) {
      if (caught instanceof ApiError && (caught.code === "thread_busy" || caught.code === "stale_card")) {
        // Told once, by the card, which keeps it after the thread is read again.
        edit.refused(caught);
      } else {
        setError(caught);
      }
    } finally {
      setSearching(false);
    }
  }

  // An applied add closes the search: its "already in the plan" marks are out of date.
  const done = (applied: boolean) => {
    if (applied) close();
  };

  return (
    // The last row of the dish list: "+ Add a dish", which turns into the search in place.
    <div className="plan-add" ref={row}>
      {!open && (
        <button type="button" ref={buttonRef} className="btn-text plan-add-open" disabled={busy} onClick={() => setOpen(true)}>
          {t("addDish")}
        </button>
      )}
      {open && (
        <div
          className="plan-search"
          onKeyDown={(event) => {
            if (event.key === "Escape" && !event.nativeEvent.isComposing) close();
          }}
        >
          <form role="search" className="plan-search-form" onSubmit={search}>
            <input
              ref={input}
              type="search"
              aria-label={t("searchLabel")}
              placeholder={t("searchLabel")}
              value={query}
              maxLength={200}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button type="submit" disabled={busy || searching}>
              {t("search")}
            </button>
            <button type="button" className="btn-text plan-search-close" aria-label={t("closeSearch")} onClick={close}>
              <span aria-hidden="true">×</span>
            </button>
          </form>
          {searching && <p className="hint">{t("searching")}</p>}
          {error !== null && <Notice kind="error">{errorText(error)}</Notice>}
          {result !== null && result.hits.length === 0 && <p className="hint">{t("noResults", { query: result.query })}</p>}
          {result !== null && result.hits.length > 0 && (
            <ul aria-label={t("results")} className="plan-search-results">
              {(showAll ? result.hits : result.hits.slice(0, FIRST_RESULTS)).map((hit) => (
                <li key={hit.id} className="plan-search-hit">
                  <div className="plan-search-main">
                    <strong>{hit.title}</strong>
                    <span className="hint">
                      {tDish(hit.dish_type)} ·{" "}
                      {hit.time_min === null ? tPlan("timeUnknown") : t("time", { minutes: hit.time_min })}
                    </span>
                    {hit.missing.length > 0 && (
                      <span className="hint">{t("missing", { list: hit.missing.join(t("lineSeparator")) })}</span>
                    )}
                    {hit.missing_cookware.length > 0 && (
                      <span className="hint">
                        {t("missingCookware", { list: hit.missing_cookware.join(t("lineSeparator")) })}
                      </span>
                    )}
                    {hit.conflicts.map((conflict, index) => (
                      <Notice key={`c${index}`} kind="warning" inline>
                        {text.line(conflict)}
                      </Notice>
                    ))}
                    {hit.dislikes.map((dislike, index) => (
                      <span key={`d${index}`} className="hint">
                        {text.dislike(dislike)}
                      </span>
                    ))}
                    {asking !== null && asking.recipeId === hit.id && (
                      <ConflictQuestion
                        asking={asking}
                        shown={hit.conflicts}
                        questionId={questionId}
                        onRecheck={() => void edit.add(hit.id).then(done)}
                      />
                    )}
                  </div>
                  {planIds.includes(hit.id) ? (
                    <span className="hint plan-search-in">{t("inPlan")}</span>
                  ) : asking !== null && asking.recipeId === hit.id ? (
                    <ConfirmButtons
                      asking={asking}
                      questionId={questionId}
                      disabled={busy}
                      onConfirm={() => void edit.confirm().then(done)}
                      onCancel={edit.cancel}
                      className="plan-search-add"
                    />
                  ) : (
                    <button
                      type="button"
                      className="plan-search-add"
                      disabled={busy || edit.asking !== null}
                      onClick={() => void edit.add(hit.id).then(done)}
                    >
                      {t("add")}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {result !== null && !showAll && result.hits.length > FIRST_RESULTS && (
            <button type="button" className="btn-text btn-small plan-search-more" onClick={() => setShowAll(true)}>
              {t("showMore")}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
