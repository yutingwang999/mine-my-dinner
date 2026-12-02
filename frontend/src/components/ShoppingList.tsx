"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { Notice } from "@/components/Notice";
import { ApiError } from "@/lib/api";
import type { Locale } from "@/lib/chat";
import { useErrorText } from "@/lib/errors";
import {
  confirmList,
  GROUP_ORDER,
  groupOf,
  groupedItems,
  type ListItem,
  type ListView,
  lineAmount,
  lineDetail,
  lineName,
  putList,
  readList,
  shoppingText,
  type Translate,
} from "@/lib/shopping";

type Props = {
  threadId: string;
  list: ListView;
  /** Gets the list a call returned. */
  onChange: (list: ListView) => void;
  /** Hears when a write of this list starts (true) and ends (false). */
  onWrite?: (planId: number, writing: boolean) => void;
};

let added = 0;

/** A key for a hand-added line: the server keeps a client key only when it starts with `u:`. */
function newKey(): string {
  added += 1;
  return `u:${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}${added}`;
}

/**
 * Plain text that turns into an input on click (or Enter/Space on the focused button).
 * Enter or leaving the field saves it, only if it changed; Escape drops the edit.
 * Leaving by keyboard puts focus back on the button.
 */
function CommitField({
  label,
  value,
  hint,
  allowEmpty,
  className,
  onCommit,
}: {
  label: string;
  /** What the server holds: shown in read mode, and what the input starts with. */
  value: string;
  /** Subtle text for an empty field, visible on hover or focus only. */
  hint?: string;
  /** An amount can be cleared; a name cannot. */
  allowEmpty: boolean;
  className: string;
  onCommit: (value: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const cancelled = useRef(false);
  const viaKeyboard = useRef(false);
  const button = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (!editing && viaKeyboard.current) {
      viaKeyboard.current = false;
      button.current?.focus();
    }
  }, [editing]);
  if (!editing) {
    return (
      <button
        ref={button}
        type="button"
        className={`btn-text btn-small shopping-field ${className}`}
        aria-label={label}
        onClick={() => {
          cancelled.current = false;
          setEditing(true);
        }}
      >
        {value || (hint ? <span className="shopping-add-hint">{hint}</span> : null)}
      </button>
    );
  }
  return (
    <input
      type="text"
      className={`shopping-field ${className}`}
      aria-label={label}
      defaultValue={value}
      // The click that opened the input moves focus into it.
      autoFocus
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          // Without this, the Enter's keypress lands on the button that takes focus and reopens the field.
          event.preventDefault();
          viaKeyboard.current = true;
          event.currentTarget.blur();
        } else if (event.key === "Escape") {
          viaKeyboard.current = true;
          cancelled.current = true;
          event.currentTarget.blur();
        }
      }}
      onBlur={(event) => {
        const next = event.currentTarget.value.trim();
        const dropped = cancelled.current;
        cancelled.current = false;
        setEditing(false);
        if (dropped || next === value) return;
        if (next === "" && !allowEmpty) return;
        onCommit(next);
      }}
    />
  );
}

/** "Change group" opens a select; the pick is saved when it loses focus or on Enter, Escape drops it. */
function GroupPicker({
  label,
  group,
  buttonText,
  optionText,
  onCommit,
}: {
  label: string;
  group: string;
  buttonText: string;
  optionText: (id: string) => string;
  onCommit: (group: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const pick = useRef(group);
  const cancelled = useRef(false);
  const viaKeyboard = useRef(false);
  const button = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (!open && viaKeyboard.current) {
      viaKeyboard.current = false;
      button.current?.focus();
    }
  }, [open]);
  if (!open) {
    return (
      <button
        ref={button}
        type="button"
        className="btn-text"
        onClick={() => {
          pick.current = group;
          cancelled.current = false;
          setOpen(true);
        }}
      >
        {buttonText}
      </button>
    );
  }
  return (
    <select
      aria-label={label}
      defaultValue={group}
      // The click that opened the select moves focus into it.
      autoFocus
      onChange={(event) => {
        pick.current = event.target.value;
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          // Without this, the Enter's keypress lands on the button that takes focus and reopens the field.
          event.preventDefault();
          viaKeyboard.current = true;
          event.currentTarget.blur();
        } else if (event.key === "Escape") {
          viaKeyboard.current = true;
          cancelled.current = true;
          event.currentTarget.blur();
        }
      }}
      onBlur={() => {
        const dropped = cancelled.current;
        cancelled.current = false;
        setOpen(false);
        if (!dropped && pick.current !== group) onCommit(pick.current);
      }}
    >
      {GROUP_ORDER.map((option) => (
        <option key={option} value={option}>
          {optionText(option)}
        </option>
      ))}
    </select>
  );
}

export function ShoppingList({ threadId, list, onChange, onWrite }: Props) {
  const t = useTranslations("shopping");
  const tr = useTranslations() as unknown as Translate;
  const locale = useLocale() as Locale;
  const errorText = useErrorText();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [amount, setAmount] = useState("");
  const [group, setGroup] = useState("");
  // The text was copied by the last confirm; the box shows it when copying was refused.
  const [copied, setCopied] = useState(false);
  const [fallback, setFallback] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  // The newest list this component holds (a write's result lands here before the parent re-renders),
  // and the write in flight: a confirm waits for it, so one click saves what was typed and confirms.
  const latest = useRef(list);
  const inflight = useRef<Promise<boolean>>(Promise.resolve(true));
  const pending = useRef(0);
  // Rises on each `stale_list` refusal: a write queued before it was built on the old list and is dropped.
  const generation = useRef(0);
  const boxRef = useRef<HTMLTextAreaElement | null>(null);
  useEffect(() => {
    latest.current = list;
  }, [list]);
  // The refused-copy text box takes focus with its text selected, so Ctrl+C works at once.
  useEffect(() => {
    if (fallback !== null) {
      boxRef.current?.focus();
      boxRef.current?.select();
    }
  }, [fallback]);

  /**
   * Runs a write after the ones before it, so each builds on the list the last one returned and
   * sends its revision. A write refused as `stale_list` (the list changed in another tab) reads
   * the list again and says so; what that write would have changed is dropped, and so is every
   * write queued behind it, a confirm included: the user redoes it on the list read again.
   */
  function run(call: () => Promise<boolean | void>): Promise<boolean> {
    const before = inflight.current;
    const queuedAt = generation.current;
    pending.current += 1;
    setBusy(true);
    const task = (async () => {
      await before;
      if (generation.current !== queuedAt) {
        pending.current -= 1;
        if (pending.current === 0) setBusy(false);
        return false;
      }
      setError(null);
      onWrite?.(list.plan_id, true);
      try {
        return (await call()) !== false;
      } catch (caught) {
        if (caught instanceof ApiError && caught.code === "stale_list") {
          generation.current += 1;
          try {
            accept(await readList(threadId, list.plan_id));
          } catch {
            // The notice still shows; the next write is refused again until a read succeeds.
          }
        }
        setError(caught);
        return false;
      } finally {
        onWrite?.(list.plan_id, false);
        pending.current -= 1;
        if (pending.current === 0) setBusy(false);
      }
    })();
    inflight.current = task;
    // Only a write still pending is waited for: a settled one (failed or not) is forgotten.
    void task.then(() => {
      if (inflight.current === task) inflight.current = Promise.resolve(true);
    });
    return task;
  }

  function accept(next: ListView) {
    latest.current = next;
    onChange(next);
  }

  /** Saves the whole draft, built from the newest list when the write starts; the copied text is then stale. */
  function commit(update: (items: ListItem[]) => ListItem[], removedKeys: string[] = []) {
    return run(async () => {
      accept(
        await putList(threadId, list.plan_id, {
          items: update(latest.current.items),
          removed_keys: removedKeys,
          rev: latest.current.rev,
        }),
      );
      setCopied(false);
      setFallback(null);
    });
  }

  const change = (key: string, fields: Partial<ListItem>) =>
    commit((items) => items.map((item) => (item.key === key ? { ...item, ...fields, edited: true } : item)));

  function remove(item: ListItem) {
    // A generated line is removed by naming its key; a hand-added line by leaving it out.
    void commit((items) => items.filter((other) => other.key !== item.key), item.added ? [] : [item.key]);
  }

  async function addLine() {
    const text = name.trim();
    if (text === "") return;
    const done = await run(async () => {
      const chosen = group || (await groupOf(threadId, text));
      const line: ListItem = {
        key: newKey(),
        group: chosen,
        names: [text],
        parts: [],
        shortfall: null,
        note: amount.trim() || null,
        added: true,
        edited: false,
      };
      accept(
        await putList(threadId, list.plan_id, {
          items: [...latest.current.items, line],
          removed_keys: [],
          rev: latest.current.rev,
        }),
      );
      setCopied(false);
      setFallback(null);
    });
    if (done) {
      setAdding(false);
      setName("");
      setAmount("");
      setGroup("");
    }
  }

  async function confirm() {
    setConfirming(true);
    try {
      // A field blurred by this click is still being saved: wait for it; if it fails, its error shows.
      if (!(await inflight.current)) return;
      await confirmNow();
    } finally {
      setConfirming(false);
    }
  }

  function confirmNow() {
    return run(async () => {
      const saved = await confirmList(threadId, list.plan_id, {
        items: latest.current.items,
        removed_keys: [],
        rev: latest.current.rev,
      });
      accept(saved);
      const text = shoppingText(saved, tr, locale);
      try {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        setFallback(null);
      } catch {
        setCopied(false);
        setFallback(text);
      }
    });
  }

  const groups = groupedItems(list.items);
  // From the list the server holds, so it reads the same after a reload.
  let status: string;
  if (list.confirmed) status = t("statusConfirmed");
  else status = list.ever_confirmed ? t("statusChanged") : t("statusDraft");

  return (
    <section className="card shopping-list" aria-label={t("title")}>
      <div className="shopping-head">
        <h3>{t("title")}</h3>
        <span
          className={`shopping-status ${list.confirmed ? "shopping-status-confirmed" : "shopping-status-pending"}`}
          role="status"
        >
          {status}
        </span>
      </div>
      {list.items.length === 0 && <p className="hint">{t("empty")}</p>}
      {groups.map(({ id, items }) => (
        <section key={id} className="shopping-group">
          <h4>{t(`group.${id}`)}</h4>
          <ul>
            {items.map((item) => {
              const label = lineName(tr, item);
              const detail = lineDetail(tr, item);
              return (
                <li key={item.key} className="shopping-line">
                  <div className="shopping-body">
                    <span className="shopping-main">
                      {item.names.length > 1 ? (
                        <span className="shopping-name">{label}</span>
                      ) : (
                        <CommitField
                          label={t("nameOf", { name: label })}
                          value={item.names[0]}
                          className="shopping-name"
                          allowEmpty={false}
                          onCommit={(value) => void change(item.key, { names: [value] })}
                        />
                      )}
                      <CommitField
                        label={t("amountOf", { name: label })}
                        value={lineAmount(tr, item)}
                        hint={t("addAmount")}
                        className="shopping-amount"
                        allowEmpty
                        // An emptied amount returns the line to its generated amount: not an edit (the server agrees).
                        onCommit={(value) =>
                          void (value
                            ? change(item.key, { note: value })
                            : commit((items) =>
                                items.map((other) =>
                                  other.key === item.key ? { ...other, note: null, edited: false } : other,
                                ),
                              ))
                        }
                      />
                    </span>
                    {(item.added || detail) && (
                      <span className="shopping-detail">
                        {item.added ? `${t("addedByYou")} ·` : detail}
                        {item.added && (
                          <GroupPicker
                            label={t("groupOf", { name: label })}
                            group={item.group}
                            buttonText={t("changeGroup")}
                            optionText={(id) => t(`group.${id}`)}
                            onCommit={(next) =>
                              void commit((items) =>
                                items.map((other) => (other.key === item.key ? { ...other, group: next } : other)),
                              )
                            }
                          />
                        )}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    className="btn-remove btn-small plan-remove"
                    aria-label={t("removeLine", { name: label })}
                    onClick={() => remove(item)}
                  >
                    <span aria-hidden="true">×</span>
                  </button>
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
      {adding ? (
        <form
          className="shopping-add"
          onSubmit={(event) => {
            event.preventDefault();
            void addLine();
          }}
        >
          <input
            type="text"
            aria-label={t("newName")}
            value={name}
            disabled={busy}
            onChange={(event) => setName(event.target.value)}
          />
          <input
            type="text"
            aria-label={t("newAmount")}
            placeholder={t("amountPlaceholder")}
            value={amount}
            disabled={busy}
            onChange={(event) => setAmount(event.target.value)}
          />
          <select
            aria-label={t("newGroup")}
            value={group}
            disabled={busy}
            onChange={(event) => setGroup(event.target.value)}
          >
            <option value="">{t("groupAuto")}</option>
            {GROUP_ORDER.map((option) => (
              <option key={option} value={option}>
                {t(`group.${option}`)}
              </option>
            ))}
          </select>
          <button type="submit" className="btn-small" disabled={busy || name.trim() === ""}>
            {t("add")}
          </button>
          <button type="button" className="btn-text btn-small" disabled={busy} onClick={() => setAdding(false)}>
            {t("cancel")}
          </button>
        </form>
      ) : null}
      {!list.confirmed && (
        <Notice kind="info" inline className="shopping-confirm-hint">
          {t("confirmHint")}
        </Notice>
      )}
      <div className="actions shopping-actions">
        {!adding && (
          <button type="button" className="btn-text" onClick={() => setAdding(true)}>
            {t("addLine")}
          </button>
        )}
        <button type="button" className="btn-primary" disabled={confirming} onClick={() => void confirm()}>
          {t("confirm")}
        </button>
      </div>
      {list.confirmed && copied && (
        <Notice kind="success" inline role="status">
          {t("copied")}
        </Notice>
      )}
      {error !== null && <Notice kind="error">{errorText(error)}</Notice>}
      {fallback !== null && (
        <>
          <p className="hint">{t("copyFailed")}</p>
          <textarea
            ref={boxRef}
            readOnly
            aria-label={t("textLabel")}
            value={fallback}
            rows={Math.min(fallback.split("\n").length, 12)}
            onFocus={(event) => event.currentTarget.select()}
          />
        </>
      )}
    </section>
  );
}
