"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { Notice } from "@/components/Notice";
import { type CountsRow, getDefaultCounts, putDefaultCounts } from "@/lib/chat";
import { useErrorText } from "@/lib/errors";
import { useLoad } from "@/lib/useLoad";

const MAX_TOTAL = 12;

function valid(row: CountsRow): boolean {
  return (
    Number.isInteger(row.dishes) &&
    Number.isInteger(row.soups) &&
    row.dishes >= 1 &&
    row.soups >= 0 &&
    row.dishes + row.soups <= MAX_TOTAL
  );
}

/** The dishes and soups a meal gets by headcount when the user gives no counts. */
export function DefaultCountsEditor() {
  const t = useTranslations("people.defaultCounts");
  const errorText = useErrorText();
  const { data, error: loadError } = useLoad(getDefaultCounts, []);
  // The user's edits; until there are any, the saved rows are shown.
  const [draft, setRows] = useState<CountsRow[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const rows = draft ?? data?.rows ?? null;

  function change(index: number, field: keyof CountsRow, text: string) {
    setRows((current) =>
      (current ?? data?.rows ?? []).map((row, i) => (i === index ? { ...row, [field]: text === "" ? NaN : Number(text) } : row)),
    );
  }

  async function send(next: CountsRow[]) {
    setBusy(true);
    setError(null);
    try {
      setRows((await putDefaultCounts(next)).rows);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const allValid = rows !== null && rows.every(valid);

  return (
    <section className="card default-counts">
      <h2>{t("title")}</h2>
      <p className="hint">{t("hint")}</p>
      {loadError !== null && <Notice kind="error">{errorText(loadError)}</Notice>}
      {rows !== null && (
        <>
          <ul className="default-counts-rows">
            {rows.map((row, index) => {
              const last = index === rows.length - 1;
              const label = last ? t("rowOrMore", { count: index + 1 }) : t("row", { count: index + 1 });
              return (
                <li key={index} className="default-counts-row">
                  <strong>{label}</strong>
                  <label className="mini-field inline">
                    {t("dishes")}
                    <input
                      type="number"
                      min={1}
                      max={MAX_TOTAL}
                      aria-label={`${label} ${t("dishes")}`}
                      value={Number.isNaN(row.dishes) ? "" : row.dishes}
                      onChange={(event) => change(index, "dishes", event.target.value)}
                    />
                  </label>
                  <label className="mini-field inline">
                    {t("soups")}
                    <input
                      type="number"
                      min={0}
                      max={MAX_TOTAL - 1}
                      aria-label={`${label} ${t("soups")}`}
                      value={Number.isNaN(row.soups) ? "" : row.soups}
                      onChange={(event) => change(index, "soups", event.target.value)}
                    />
                  </label>
                </li>
              );
            })}
          </ul>
          {!allValid && (
            <Notice kind="warning" inline role="status">
              {t("invalid")}
            </Notice>
          )}
          <div className="line-fields">
            <button type="button" className="btn-primary" disabled={busy || !allValid} onClick={() => void send(rows)}>
              {t("save")}
            </button>
            <button
              type="button"
              className="btn-text"
              disabled={busy || data === null}
              onClick={() => data && void send(data.builtin)}
            >
              {t("restore")}
            </button>
          </div>
        </>
      )}
      {error !== null && <Notice kind="error">{errorText(error)}</Notice>}
    </section>
  );
}
