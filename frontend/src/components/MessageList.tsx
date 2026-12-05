"use client";

import { useFormatter, useTranslations } from "next-intl";

import { DinerCard, type DinerDraft } from "@/components/DinerCard";
import { MemoryNote } from "@/components/MemoryNote";
import { Notice } from "@/components/Notice";
import { PlanCard } from "@/components/PlanCard";
import { ConfirmButtons, ConflictQuestion } from "@/components/PlanEditor";
import { RequestStylePrompt } from "@/components/RequestStylePrompt";
import { ShoppingList } from "@/components/ShoppingList";
import type { MemoryItem } from "@/lib/api";
import type {
  AskedQuestion,
  ChatPlan,
  ConfirmAnswer,
  DinerAnswer,
  NextAction,
  Pending,
  RequestStyle,
  ThreadItem,
} from "@/lib/chat";
import { useErrorText } from "@/lib/errors";
import type { ListView, SaveResult } from "@/lib/shopping";

type Props = {
  items: ThreadItem[];
  pending: Pending | null;
  streaming: string;
  step: string | null;
  error: unknown;
  busy: boolean;
  onAction: (action: NextAction) => void;
  /** Sends the fixed "plan again" message after a left-out ingredient is confirmed. */
  onReplan: () => void;
  onChooseStyle: (value: RequestStyle | null) => void;
  onConfirmDiners: (answer: DinerAnswer) => void;
  /** Answers the agent's conflict confirmation: the shown conflicts to confirm, or null to cancel. */
  onAnswerConflicts: (answer: ConfirmAnswer | null) => void;
  /** The pending card's edits, kept across a failed confirm. */
  dinerDraft?: DinerDraft;
  onDinerDraft?: (draft: DinerDraft) => void;
  /** The thread takes manual edits of its newest card now (the thread read's `editable`). */
  editable?: boolean;
  threadId?: string | null;
  /** Gets the memory item a line's undo, choice or answer returned. */
  onMemoryChange?: (item: MemoryItem) => void;
  /** Gets the card a manual edit of the newest plan returned. */
  onEdited?: (plan: ChatPlan) => void;
  /** A manual edit was refused because the thread is busy. */
  onEditRefused?: (code: string) => void;
  /** Hears when a manual edit request starts (true) and ends (false). */
  onEditing?: (saving: boolean) => void;
  /** The saved plan of the thread's current meal. */
  savedPlanId?: number | null;
  /** Every saved plan's shopping list by plan id: each shows under the card that was saved. */
  lists?: Record<string, ListView>;
  onSaved?: (replyId: string, result: SaveResult) => void;
  onListChange?: (list: ListView) => void;
  onListWrite?: (planId: number, writing: boolean) => void;
  /** Notes per recipe id for the open conversation's cards (the chat page's one map). */
  noteCounts?: Record<string, number>;
};

/** The assistant's words for a question: the hint that used to sit above the input. A value
 * without fields (a question saved in another shape) has no words, never an error. */
function useQuestionText() {
  const t = useTranslations("chat");
  const format = useFormatter();
  return (value: Extract<Pending, { kind: "question" }>): string => {
    if (value.problem && t.has(`problem.${value.problem}`)) return t(`problem.${value.problem}`);
    const fields: unknown = (value as { fields?: unknown }).fields;
    if (!Array.isArray(fields) || fields.length === 0) return "";
    return t("question.hint", {
      fields: format.list(
        fields.map((field) => {
          const name = String(field);
          return t.has(`question.${name}`) ? t(`question.${name}`) : name;
        }),
        { type: "disjunction" },
      ),
    });
  };
}

/** The history line of an answered diner card: who was confirmed (the user as "me"). */
function useDinersText() {
  const t = useTranslations("chat.diners");
  const format = useFormatter();
  return (value: Extract<AskedQuestion, { kind: "diners" }>): string => {
    const summary = value.summary;
    if (!summary) return t("asked");
    const parts = [...(summary.self ? [t("summarySelf")] : []), ...summary.names];
    if (summary.others > 0) parts.push(t("more", { count: summary.others }));
    return parts.length ? t("answeredNames", { names: format.list(parts, { type: "conjunction" }) }) : t("answered");
  };
}

export function MessageList({
  items,
  pending,
  streaming,
  step,
  error,
  busy,
  onAction,
  onReplan,
  onChooseStyle,
  onConfirmDiners,
  onAnswerConflicts,
  dinerDraft,
  onDinerDraft,
  editable = false,
  threadId = null,
  onEdited,
  onMemoryChange,
  onEditRefused,
  onEditing,
  savedPlanId = null,
  lists = {},
  onSaved,
  onListChange,
  onListWrite,
  noteCounts,
}: Props) {
  const t = useTranslations("chat");
  const tEdit = useTranslations("chat.edit");
  const tStyle = useTranslations("chat.requestStyle");
  const errorText = useErrorText();
  const questionText = useQuestionText();
  const dinersText = useDinersText();

  /** A recorded question's history line; "" for a kind this client does not know. */
  const askedText = (value: AskedQuestion): string => {
    switch (value.kind) {
      case "request_style":
        return tStyle("title");
      case "diners":
        return dinersText(value);
      case "question":
        return questionText(value);
      default:
        return "";
    }
  };

  // The newest plan stays actionable until a newer one replaces it (design 5.1).
  let newestPlan = -1;
  items.forEach((item, index) => {
    if (item.type === "assistant" && item.plan) newestPlan = index;
  });

  // Keys that survive a memory item streaming in above later items: a memory item is keyed by its
  // write, the others by their place among the non-memory items.
  let others = 0;
  const keys = items.map((item) => (item.type === "memory" ? `memory-${item.writeId}` : `item-${others++}`));

  return (
    <div className="chat-thread">
      <ul className="chat-log" aria-live="polite">
        {items.map((item, index) => {
          if (item.type === "user") {
            return (
              <li key={keys[index]} className="chat-message chat-user">
                <strong className="sr-only">{t("you")}</strong>
                <p>{item.text}</p>
              </li>
            );
          }
          if (item.type === "memory") {
            return (
              <li key={keys[index]} className="chat-memory">
                <MemoryNote item={item} onChange={onMemoryChange ?? (() => {})} />
              </li>
            );
          }
          if (item.type === "question") {
            const text = askedText(item.value);
            if (!text) return null;
            return (
              <li key={keys[index]} className="chat-message chat-assistant">
                <strong className="sr-only">{t("assistant")}</strong>
                <p>{text}</p>
              </li>
            );
          }
          return (
            <li key={keys[index]} className="chat-message chat-assistant">
              <strong className="sr-only">{t("assistant")}</strong>
              {item.text && <p>{item.text}</p>}
              {/* The model's note was written for the plan it made, not the edited one. */}
              {item.text && item.plan?.edited && <p className="hint">{tEdit("noteForOriginal")}</p>}
              {item.plan && (
                <PlanCard
                  plan={item.plan}
                  busy={busy || pending !== null}
                  actionable={index === newestPlan}
                  onAction={onAction}
                  onReplan={onReplan}
                  editable={editable && index === newestPlan}
                  threadId={threadId}
                  replyId={item.id}
                  onEdited={onEdited}
                  onEditRefused={onEditRefused}
                  onEditing={onEditing}
                  saved={item.saved ?? null}
                  savedPlanId={savedPlanId}
                  savedTitles={item.saved ? lists[String(item.saved.plan_id)]?.titles : undefined}
                  onSaved={onSaved}
                  noteCounts={noteCounts}
                />
              )}
              {item.saved?.list && threadId !== null && lists[String(item.saved.plan_id)] && onListChange && (
                <ShoppingList
                  threadId={threadId}
                  list={lists[String(item.saved.plan_id)]}
                  onChange={onListChange}
                  onWrite={onListWrite}
                />
              )}
            </li>
          );
        })}
        {pending?.kind === "question" && (
          <li className="chat-message chat-assistant">
            <strong className="sr-only">{t("assistant")}</strong>
            <p>{questionText(pending)}</p>
          </li>
        )}
        {pending?.kind === "diners" && (
          <li className="chat-message chat-assistant chat-wide">
            <strong className="sr-only">{t("assistant")}</strong>
            <DinerCard
              pending={pending}
              busy={busy}
              onConfirm={onConfirmDiners}
              draft={dinerDraft}
              onDraft={onDinerDraft}
            />
          </li>
        )}
        {pending?.kind === "confirm_conflicts" && pending.conflicts.length > 0 && (
          <li className="chat-message chat-assistant">
            <strong className="sr-only">{t("assistant")}</strong>
            <ConflictQuestion
              asking={{ action: "add", recipeId: pending.conflicts[0].recipe_id, conflicts: pending.conflicts }}
              shown={[]}
              questionId="confirm-conflicts-question"
            />
            <ConfirmButtons
              asking={{ action: "add", recipeId: pending.conflicts[0].recipe_id, conflicts: pending.conflicts }}
              questionId="confirm-conflicts-question"
              disabled={busy}
              onConfirm={() => onAnswerConflicts({ confirm: pending.conflicts })}
              onCancel={() => onAnswerConflicts(null)}
            />
          </li>
        )}
        {pending?.kind === "request_style" && (
          <li className="chat-message chat-assistant">
            <strong className="sr-only">{t("assistant")}</strong>
            <RequestStylePrompt busy={busy} onChoose={onChooseStyle} />
          </li>
        )}
      </ul>
      {/* Outside the live log: partial text must not be announced; the final message is. */}
      {streaming && (
        <div className="chat-message chat-assistant" aria-live="off">
          <strong className="sr-only">{t("assistant")}</strong>
          <p>{streaming}</p>
        </div>
      )}
      {step && t.has(`progress.${step}`) && (
        <p role="status" className="chat-message chat-assistant hint">
          {t(`progress.${step}`)}
        </p>
      )}
      {error !== null && (
        <Notice kind="error" className="chat-assistant">
          {errorText(error)}
        </Notice>
      )}
    </div>
  );
}
