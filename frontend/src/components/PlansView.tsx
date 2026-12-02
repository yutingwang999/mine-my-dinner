"use client";

import { useLocale, useTranslations } from "next-intl";
import { Fragment, useCallback, useEffect, useState } from "react";

import { Notice } from "@/components/Notice";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import type { Locale } from "@/lib/chat";
import { useErrorText } from "@/lib/errors";
import { deleteSavedPlan, listSavedPlans, type SavedPlan, savedPlanList } from "@/lib/history";
import {
  groupedItems,
  type ListView,
  lineAmount,
  lineDetail,
  lineName,
  saveDate,
  shoppingText,
  type Translate,
} from "@/lib/shopping";

/** How many lines the card's "to buy" preview names. */
const PREVIEW_LINES = 3;

type Props = {
  /** Opens a saved conversation (the chat page shows it). */
  onOpenConversation: (threadId: string) => void;
  /** Changing it reads the plans again (a conversation was deleted while the view is open). */
  reloadKey?: number;
  /** A run, an edit or a load holds the open conversation: going back to a conversation waits. */
  disabled?: boolean;
};

/** A saved list shown read only: grouped by category, each line with the dishes that use it. */
function ReadOnlyList({ list, tr }: { list: ListView; tr: Translate }) {
  const t = useTranslations("shopping");
  return (
    <section className="shopping-list" aria-label={t("title")}>
      {list.items.length === 0 && <p className="hint">{t("empty")}</p>}
      {groupedItems(list.items).map(({ id, items }) => (
        <section key={id} className="shopping-group">
          <h4>{t(`group.${id}`)}</h4>
          <ul>
            {items.map((item) => {
              const amount = lineAmount(tr, item);
              const detail = lineDetail(tr, item);
              return (
                <li key={item.key} className="shopping-line">
                  <div className="shopping-body">
                    <span className="shopping-main">
                      <span className="shopping-name">{lineName(tr, item)}</span>
                      {amount && <span className="shopping-amount">{amount}</span>}
                    </span>
                    {(item.added || detail) && (
                      <span className="shopping-detail">{item.added ? t("addedByYou") : detail}</span>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
      {list.servings_notes.length > 0 && (
        <ul className="shopping-notes hint">
          {list.servings_notes.map((note) => (
            <li key={note.recipe_id}>{tr("shopping.text.servings", { ...note })}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

function PlanCard({
  plan,
  heading,
  tr,
  onOpenConversation,
  onDelete,
  disabled,
}: {
  plan: SavedPlan;
  heading: string;
  tr: Translate;
  onOpenConversation: (threadId: string) => void;
  onDelete: (plan: SavedPlan) => void;
  disabled: boolean;
}) {
  const t = useTranslations("chat.plansView");
  const locale = useLocale() as Locale;
  const errorText = useErrorText();
  const [list, setList] = useState<ListView | null>(null);
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [fallback, setFallback] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const hasList = plan.list_state !== "none";
  // The list went away (its conversation was deleted): an expanded card closes.
  if (!hasList && open) setOpen(false);
  const confirmed = plan.list_state === "confirmed";
  const shown = groupedItems(plan.items)
    .flatMap((group) => group.items)
    .slice(0, PREVIEW_LINES)
    .map((item) => {
      const amount = lineAmount(tr, item);
      return amount ? `${lineName(tr, item)} ${amount}` : lineName(tr, item);
    });

  async function read(): Promise<ListView> {
    const fresh = await savedPlanList(plan.plan_id);
    setList(fresh);
    return fresh;
  }

  async function toggle() {
    if (open) {
      setOpen(false);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await read();
      setOpen(true);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    setBusy(true);
    setError(null);
    try {
      const text = shoppingText(await savedPlanList(plan.plan_id), tr, locale);
      try {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        setFallback(null);
      } catch {
        setCopied(false);
        setFallback(text);
      }
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="card plan-saved">
      <div className="plan-saved-head">
        <strong>{heading}</strong>
        <span className="plan-saved-status">
          {hasList && (confirmed ? t("confirmed") : t("unconfirmed"))}
          {!plan.conversation_exists && (
            <button
              type="button"
              className="btn-danger-text btn-small plan-remove"
              aria-label={t("deletePlan")}
              onClick={() => onDelete(plan)}
            >
              <span aria-hidden="true">🗑</span>
            </button>
          )}
        </span>
      </div>
      <p>
        {plan.dishes.map((dish, index) => (
          <Fragment key={index}>
            {index > 0 && t("dishJoin")}
            {dish.recipe_id === null ? (
              dish.title
            ) : (
              <Link href={`/library/${dish.recipe_id}`} target="_blank" rel="noopener noreferrer">
                {dish.title}
              </Link>
            )}
          </Fragment>
        ))}
      </p>
      {hasList ? (
        <p className="hint">
          {t("preview", {
            items: shown.join(t("itemJoin")) + (plan.item_count > shown.length ? t("more") : ""),
            count: plan.item_count,
          })}
        </p>
      ) : (
        !plan.conversation_exists && <p className="hint">{t("listLost")}</p>
      )}
      {hasList && (
        <div className="actions">
          <button type="button" className="btn-text btn-small" disabled={busy} onClick={() => void toggle()}>
            {open ? t("hideList") : t("showList")}
          </button>
          {confirmed && (
            <button type="button" className="btn-text btn-small" disabled={busy} onClick={() => void copy()}>
              {t("copyList")}
            </button>
          )}
          {plan.conversation_exists ? (
            <button
              type="button"
              className="btn-text btn-small"
              disabled={disabled}
              onClick={() => onOpenConversation(plan.thread_id)}
            >
              {confirmed ? t("back") : t("backConfirm")}
            </button>
          ) : (
            <span className="hint">{t("conversationDeleted")}</span>
          )}
        </div>
      )}
      {!hasList && plan.conversation_exists && (
        <div className="actions">
          <button
            type="button"
            className="btn-text btn-small"
            disabled={disabled}
            onClick={() => onOpenConversation(plan.thread_id)}
          >
            {t("back")}
          </button>
        </div>
      )}
      {copied && (
        <p className="hint" role="status">
          {t("copied")}
        </p>
      )}
      {error !== null && <Notice kind="error">{errorText(error)}</Notice>}
      {fallback !== null && (
        <>
          <p className="hint">{tr("shopping.copyFailed")}</p>
          <textarea
            readOnly
            aria-label={tr("shopping.textLabel")}
            value={fallback}
            rows={Math.min(fallback.split("\n").length, 12)}
            onFocus={(event) => event.currentTarget.select()}
          />
        </>
      )}
      {open && hasList && list && <ReadOnlyList list={list} tr={tr} />}
    </li>
  );
}

/** The saved plans, newest first, each with its list state and the way back to its conversation. */
export function PlansView({ onOpenConversation, reloadKey = 0, disabled = false }: Props) {
  const t = useTranslations("chat.plansView");
  const common = useTranslations("common");
  const tr = useTranslations() as unknown as Translate;
  const locale = useLocale() as Locale;
  const errorText = useErrorText();
  const [plans, setPlans] = useState<SavedPlan[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [deleting, setDeleting] = useState<SavedPlan | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    listSavedPlans()
      .then(setPlans)
      .catch((caught) => {
        setPlans((current) => current ?? []);
        setError(caught);
      });
  }, []);
  useEffect(load, [load, reloadKey]);

  const heading = (plan: SavedPlan) => {
    const date = saveDate(tr, plan.saved_at, locale);
    return plan.headcount === null ? date : t("dateLine", { date, people: t("people", { count: plan.headcount }) });
  };

  async function confirmDelete() {
    if (!deleting || busy) return;
    const target = deleting;
    setBusy(true);
    setError(null);
    try {
      await deleteSavedPlan(target.plan_id);
      setPlans((current) => (current ?? []).filter((plan) => plan.plan_id !== target.plan_id));
    } catch (caught) {
      // Already gone (deleted in another tab): reading the plans again is all there is to say.
      // Otherwise the plan may have changed on the server (its conversation exists after all,
      // `conversation_exists`): say why and read it again.
      if (!(caught instanceof ApiError && caught.status === 404)) setError(caught);
      load();
    } finally {
      setDeleting(null);
      setBusy(false);
    }
  }

  return (
    <div className="plans-view">
      <h1 className="sr-only">{tr("chat.history.plans")}</h1>
      {error !== null && <Notice kind="error">{errorText(error)}</Notice>}
      {plans === null && <p className="hint">{t("loading")}</p>}
      {plans?.length === 0 && <p className="hint">{t("empty")}</p>}
      {plans && plans.length > 0 && (
        <ul className="plans-list">
          {plans.map((plan) => (
            <PlanCard
              key={plan.plan_id}
              plan={plan}
              heading={heading(plan)}
              tr={tr}
              onOpenConversation={onOpenConversation}
              onDelete={setDeleting}
              disabled={disabled}
            />
          ))}
        </ul>
      )}
      {deleting && (
        <div className="modal-backdrop">
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="delete-plan-title">
            <h2 id="delete-plan-title">{t("deleteTitle")}</h2>
            <p>{t("deleteLine", { heading: heading(deleting), dishes: deleting.titles.join(t("dishJoin")) })}</p>
            <p>{t("deleteBody")}</p>
            <div className="modal-actions">
              <button type="button" disabled={busy} onClick={() => setDeleting(null)}>
                {common("cancel")}
              </button>
              <button type="button" className="btn-danger" disabled={busy} onClick={() => void confirmDelete()}>
                {common("delete")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
