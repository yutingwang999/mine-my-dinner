"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { InlineConfirm } from "@/components/InlineConfirm";
import { Notice } from "@/components/Notice";
import { api, type RecipeNote } from "@/lib/api";
import { useErrorText } from "@/lib/errors";

const STARS = [1, 2, 3, 4, 5] as const;

/** Newest first. */
function newestFirst(notes: RecipeNote[]): RecipeNote[] {
  return [...notes].sort((a, b) => b.created_at.localeCompare(a.created_at));
}

function useDate() {
  const locale = useLocale();
  return (iso: string) => new Date(iso).toLocaleDateString(locale);
}

/** The 1-5 star rating of one recipe; clicking the current star clears it. */
function Rating({ recipeId, initial }: { recipeId: number; initial: number | null }) {
  const t = useTranslations("recipeMemory");
  const errorText = useErrorText();
  const [score, setScore] = useState<number | null>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function choose(next: number | null) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.setRating(recipeId, next);
      setScore(next);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="memory-rating">
      <span className="memory-stars" role="group" aria-label={t("rating")}>
        {STARS.map((n) => {
          const on = score === n;
          return (
            <button
              key={n}
              type="button"
              className="btn-text memory-star"
              aria-label={t("stars", { n })}
              aria-pressed={on}
              data-filled={score !== null && n <= score}
              aria-disabled={busy}
              onClick={() => void choose(on ? null : n)}
            >
              <span aria-hidden="true">{score !== null && n <= score ? "★" : "☆"}</span>
            </button>
          );
        })}
      </span>
      {score !== null && (
        <button type="button" className="btn-text btn-small" disabled={busy} onClick={() => void choose(null)}>
          {t("clearRating")}
        </button>
      )}
      {error !== null && (
        <Notice kind="error" inline>
          {errorText(error)}
        </Notice>
      )}
    </div>
  );
}

function NoteRow({
  note,
  onChanged,
  onDeleted,
}: {
  note: RecipeNote;
  onChanged: (note: RecipeNote) => void;
  onDeleted: () => void;
}) {
  const t = useTranslations("recipeMemory");
  const tCommon = useTranslations("common");
  const errorText = useErrorText();
  const date = useDate();
  const [mode, setMode] = useState<"view" | "edit" | "delete">("view");
  const [text, setText] = useState(note.text);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    await run(async () => {
      onChanged(await api.updateNote(note.recipe_id, note.key, text.trim()));
      setMode("view");
    });
  }

  function cancelEdit() {
    setText(note.text);
    leave();
  }

  function leave() {
    setMode("view");
    setError(null);
  }

  return (
    <li className="memory-note">
      {mode === "edit" ? (
        <div className="memory-note-line">
          <input
            aria-label={t("noteText")}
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
        <div className="memory-note-line">
          <span className="memory-note-text">{note.text}</span>
          <span className="hint memory-note-date">{date(note.created_at)}</span>
          {mode === "view" && (
            <span className="memory-note-actions">
              <button type="button" className="btn-text btn-small" onClick={() => setMode("edit")}>
                {tCommon("edit")}
              </button>
              <button
                ref={deleteButton}
                type="button"
                className="btn-text btn-small"
                onClick={() => setMode("delete")}
              >
                {tCommon("delete")}
              </button>
            </span>
          )}
        </div>
      )}
      {mode === "delete" && (
        <InlineConfirm
          text={tCommon("confirmDelete", { name: note.text })}
          confirmLabel={tCommon("yesDelete")}
          busy={busy}
          onConfirm={() => void run(async () => {
            await api.deleteNote(note.recipe_id, note.key);
            onDeleted();
          })}
          onCancel={() => {
            leave();
            // The trigger is still mounted, so the focus goes back to it.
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

/** The rating and the notes of one recipe, on its page. */
export function RecipeMemory({ recipeId, rating }: { recipeId: number; rating: number | null }) {
  const t = useTranslations("recipeMemory");
  const tCommon = useTranslations("common");
  const errorText = useErrorText();
  const [notes, setNotes] = useState<RecipeNote[] | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    let active = true;
    api
      .listNotes(recipeId)
      .then((loaded) => {
        if (active) setNotes(newestFirst(loaded));
      })
      .catch((caught) => active && setLoadError(caught));
    return () => {
      active = false;
    };
  }, [recipeId]);

  async function add() {
    setBusy(true);
    setError(null);
    try {
      const note = await api.addNote(recipeId, text.trim());
      setNotes((current) => newestFirst([...(current ?? []), note]));
      setText("");
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="recipe-detail recipe-memory">
      <h3>{t("title")}</h3>
      <Rating recipeId={recipeId} initial={rating} />
      {loadError !== null && (
        <Notice kind="error" inline>
          {errorText(loadError)}
        </Notice>
      )}
      {notes === null && loadError === null && <p className="hint">{tCommon("loading")}</p>}
      {notes !== null && notes.length === 0 && <p className="hint">{t("noNotes")}</p>}
      {notes !== null && notes.length > 0 && (
        <ul className="memory-notes">
          {notes.map((note) => (
            <NoteRow
              key={note.key}
              note={note}
              onChanged={(changed) =>
                setNotes((current) => newestFirst((current ?? []).map((old) => (old.key === changed.key ? changed : old))))
              }
              onDeleted={() => setNotes((current) => (current ?? []).filter((old) => old.key !== note.key))}
            />
          ))}
        </ul>
      )}
      <div className="memory-add">
        <input
          aria-label={t("noteText")}
          value={text}
          maxLength={200}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && text.trim() && !busy) void add();
          }}
        />
        <button type="button" className="btn-primary" disabled={busy || !text.trim()} onClick={() => void add()}>
          {t("addNote")}
        </button>
      </div>
      {error !== null && (
        <Notice kind="error" inline>
          {errorText(error)}
        </Notice>
      )}
    </section>
  );
}

/** A dish's notes, read-only (the plan card's marker opens it). */
export function DishNotes({ recipeId }: { recipeId: number }) {
  const t = useTranslations("recipeMemory");
  const tCommon = useTranslations("common");
  const date = useDate();
  const errorText = useErrorText();
  const [notes, setNotes] = useState<RecipeNote[] | null>(null);
  const [failed, setFailed] = useState<unknown>(null);

  useEffect(() => {
    let active = true;
    api
      .listNotes(recipeId)
      .then((loaded) => active && setNotes(newestFirst(loaded)))
      .catch((caught) => active && setFailed(caught ?? new Error("failed")));
    return () => {
      active = false;
    };
  }, [recipeId]);

  if (failed !== null) {
    return (
      <Notice kind="error" inline>
        {errorText(failed)}
      </Notice>
    );
  }
  if (notes === null) return <p className="hint">{tCommon("loading")}</p>;
  if (notes.length === 0) return <p className="hint">{t("noNotes")}</p>;
  return (
    <ul className="memory-notes" aria-label={t("title")}>
      {notes.map((note) => (
        <li key={note.key} className="memory-note">
          <div className="memory-note-line">
            <span className="memory-note-text">{note.text}</span>
            <span className="hint memory-note-date">{date(note.created_at)}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}
