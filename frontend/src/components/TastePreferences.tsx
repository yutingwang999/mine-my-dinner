"use client";

import { useTranslations } from "next-intl";
import { useRef, useState } from "react";

import { InlineConfirm } from "@/components/InlineConfirm";
import { Notice } from "@/components/Notice";
import { api, type TastePreference } from "@/lib/api";
import { useErrorText } from "@/lib/errors";
import { useLoad } from "@/lib/useLoad";

/** A preference noted this many days ago or more is asked about again. */
export const REMIND_AFTER_DAYS = 30;

/** Whole days between two local calendar dates (a day change counts, not 24 hours). */
export function daysSince(iso: string, now: Date = new Date()): number {
  const then = new Date(iso);
  const start = Date.UTC(then.getFullYear(), then.getMonth(), then.getDate());
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.max(0, Math.floor((today - start) / 86_400_000));
}

function PreferenceRow({ preference, onChanged }: { preference: TastePreference; onChanged: () => void }) {
  const t = useTranslations("tasteMemory");
  const tCommon = useTranslations("common");
  const errorText = useErrorText();
  const [mode, setMode] = useState<"view" | "edit" | "delete">("view");
  const [text, setText] = useState(preference.text);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);

  const days = daysSince(preference.confirmed_at);
  const stale = days >= REMIND_AFTER_DAYS;

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    await run(async () => {
      await api.updateTastePreference(preference.key, text.trim());
      setMode("view");
    });
  }

  function cancelEdit() {
    setText(preference.text);
    setMode("view");
    setError(null);
  }

  function askDelete() {
    setMode("delete");
  }

  return (
    <li className="taste-row">
      {mode === "edit" ? (
        <div className="taste-line">
          <input
            aria-label={t("preferenceText")}
            value={text}
            maxLength={200}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && text.trim() && !busy) void save();
              if (event.key === "Escape") cancelEdit();
            }}
          />
          <button type="button" className="btn-text btn-small" disabled={busy || !text.trim()} onClick={() => void save()}>
            {tCommon("save")}
          </button>
          <button type="button" className="btn-text btn-small" onClick={cancelEdit}>
            {tCommon("cancel")}
          </button>
        </div>
      ) : (
        <div className="taste-line">
          <span className="taste-text">{preference.text}</span>
          <span className="hint taste-age">{t("noted", { days })}</span>
          {mode === "view" && (
            <span className="taste-actions">
              <button type="button" className="btn-text btn-small" onClick={() => setMode("edit")}>
                {tCommon("edit")}
              </button>
              <button ref={deleteButton} type="button" className="btn-text btn-small" onClick={askDelete}>
                {tCommon("delete")}
              </button>
            </span>
          )}
        </div>
      )}
      {stale && mode !== "edit" && (
        <div className="taste-remind hint">
          <span>{t("stale", { days })}</span>
          <button
            type="button"
            className="btn-text btn-small"
            disabled={busy}
            onClick={() => void run(async () => void (await api.keepTastePreference(preference.key)))}
          >
            {t("stillTrue")}
          </button>
          {mode === "view" && (
            <button type="button" className="btn-text btn-small" disabled={busy} onClick={askDelete}>
              {tCommon("delete")}
            </button>
          )}
        </div>
      )}
      {mode === "delete" && (
        <InlineConfirm
          text={tCommon("confirmDelete", { name: preference.text })}
          confirmLabel={tCommon("yesDelete")}
          busy={busy}
          small
          onConfirm={() => void run(() => api.deleteTastePreference(preference.key))}
          onCancel={() => {
            setMode("view");
            setError(null);
            setTimeout(() => deleteButton.current?.focus(), 0);
          }}
        />
      )}
      {error !== null && (
        <Notice kind="error" inline>
          {errorText(error)}
        </Notice>
      )}
    </li>
  );
}

/**
 * The replaced preferences and tombstones in chain order: an entry is followed by what
 * replaced it when that is also in the list.
 */
export function historyOrder(history: TastePreference[]): TastePreference[] {
  const byKey = new Map(history.map((entry) => [entry.key, entry]));
  const pointed = new Set(history.map((entry) => entry.replaced_by));
  const placed = new Set<string>();
  const ordered: TastePreference[] = [];
  const place = (start: TastePreference) => {
    let current: TastePreference | undefined = start;
    while (current && !placed.has(current.key)) {
      placed.add(current.key);
      ordered.push(current);
      current = current.replaced_by ? byKey.get(current.replaced_by) : undefined;
    }
  };
  const newestFirst = [...history].sort((a, b) => b.created_at.localeCompare(a.created_at));
  newestFirst.filter((entry) => !pointed.has(entry.key)).forEach(place);
  newestFirst.forEach(place);
  return ordered;
}

function HistoryRow({ entry, onChanged }: { entry: TastePreference; onChanged: () => void }) {
  const t = useTranslations("tasteMemory");
  const tCommon = useTranslations("common");
  const errorText = useErrorText();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const button = useRef<HTMLButtonElement>(null);

  if (entry.status === "deleted") {
    return (
      <li className="taste-history-row">
        <div className="taste-line">
          <span className="hint">{t("deletedMemory")}</span>
        </div>
      </li>
    );
  }

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await api.deleteTastePreference(entry.key);
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="taste-history-row">
      <div className="taste-line">
        <span className="taste-text">{entry.text}</span>
        <span className="hint taste-history-by">
          {entry.replaced_deleted || !entry.replaced_text
            ? t("replacedByDeleted")
            : t("replacedBy", { replacement: entry.replaced_text })}
        </span>
        {!asking && (
          <span className="taste-actions">
            <button ref={button} type="button" className="btn-text btn-small" onClick={() => setAsking(true)}>
              {tCommon("delete")}
            </button>
          </span>
        )}
      </div>
      {asking && (
        <InlineConfirm
          text={tCommon("confirmDelete", { name: entry.text })}
          confirmLabel={tCommon("yesDelete")}
          busy={busy}
          small
          onConfirm={() => void remove()}
          onCancel={() => {
            setAsking(false);
            setTimeout(() => button.current?.focus(), 0);
          }}
        />
      )}
      {error !== null && (
        <Notice kind="error" inline>
          {errorText(error)}
        </Notice>
      )}
    </li>
  );
}

/** The user's taste preferences, on the people page's own row. */
export function TastePreferences() {
  const t = useTranslations("tasteMemory");
  const tCommon = useTranslations("common");
  const errorText = useErrorText();
  const { data, error: loadError, reload } = useLoad(() => api.listTastePreferences(true), []);
  const [adding, setAdding] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [clearing, setClearing] = useState(false);
  const clearButton = useRef<HTMLButtonElement>(null);

  const active = (data ?? []).filter((preference) => preference.status === "active");
  const history = historyOrder((data ?? []).filter((preference) => preference.status !== "active"));
  const replacedCount = history.filter((entry) => entry.status === "replaced").length;

  async function add() {
    setBusy(true);
    setError(null);
    try {
      await api.addTastePreference(text.trim());
      setText("");
      setAdding(false);
      reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function clearAll() {
    setBusy(true);
    setError(null);
    try {
      await api.clearReplacedTastePreferences();
      setClearing(false);
      reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="taste">
      <span className="taste-title">{t("title")}</span>
      {loadError !== null && (
        <Notice kind="error" inline>
          {errorText(loadError)}
        </Notice>
      )}
      {data !== null && active.length === 0 && <p className="hint">{t("none")}</p>}
      {active.length > 0 && (
        <ul className="taste-list">
          {active.map((preference) => (
            <PreferenceRow key={preference.key} preference={preference} onChanged={reload} />
          ))}
        </ul>
      )}
      {adding ? (
        <div className="memory-add">
          <input
            aria-label={t("preferenceText")}
            value={text}
            maxLength={200}
            autoFocus
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && text.trim() && !busy) void add();
              if (event.key === "Escape") {
                setAdding(false);
                setText("");
                setError(null);
              }
            }}
          />
          <button
            type="button"
            className="btn-primary btn-small"
            disabled={busy || !text.trim()}
            onClick={() => void add()}
          >
            {t("addPreference")}
          </button>
          <button
            type="button"
            className="btn-text btn-small"
            onClick={() => {
              setAdding(false);
              setText("");
              setError(null);
            }}
          >
            {tCommon("cancel")}
          </button>
        </div>
      ) : (
        <button type="button" className="btn-text btn-small taste-open" onClick={() => setAdding(true)}>
          <span aria-hidden="true">+ </span>
          {t("addOpen")}
        </button>
      )}
      {error !== null && (
        <Notice kind="error" inline>
          {errorText(error)}
        </Notice>
      )}
      {history.length > 0 && (
        <details className="taste-replaced">
          <summary>{t("replaced", { n: replacedCount })}</summary>
          <ul className="taste-history">
            {history.map((entry) => (
              <HistoryRow key={entry.key} entry={entry} onChanged={reload} />
            ))}
          </ul>
          {clearing ? (
            <InlineConfirm
              text={t("clearHistoryConfirm")}
              confirmLabel={tCommon("yesDelete")}
              busy={busy}
              small
              onConfirm={() => void clearAll()}
              onCancel={() => {
                setClearing(false);
                setTimeout(() => clearButton.current?.focus(), 0);
              }}
            />
          ) : (
            <button
              ref={clearButton}
              type="button"
              className="btn-danger-text btn-small taste-clear"
              onClick={() => setClearing(true)}
            >
              {t("clearHistory")}
            </button>
          )}
        </details>
      )}
    </div>
  );
}
