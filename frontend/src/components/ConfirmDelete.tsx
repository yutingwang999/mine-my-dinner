"use client";

import { useTranslations } from "next-intl";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { InlineConfirm } from "@/components/InlineConfirm";
import { Notice } from "@/components/Notice";
import { useErrorText } from "@/lib/errors";

type Props = {
  name: string;
  /** What else the delete changes, shown before the user confirms. */
  notice?: ReactNode;
  onDelete: () => Promise<unknown>;
  /** Wording for actions other than deleting, such as discarding a draft. */
  label?: string;
  question?: string;
  confirmLabel?: string;
  /** Classes of the first button; the danger text button by default. */
  className?: string;
};

/**
 * A delete button that asks in place first, without a browser dialog or a box: the question
 * as grey text, then a solid danger confirm and a text cancel. Escape cancels, and the focus
 * moves to the confirm button on opening and back to the trigger on cancelling.
 */
export function ConfirmDelete({
  name,
  notice,
  onDelete,
  label,
  question,
  confirmLabel,
  className = "btn-danger-text",
}: Props) {
  const t = useTranslations("common");
  const errorText = useErrorText();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  // Set by a cancel, so the trigger gets the focus back once it shows again.
  const refocus = useRef(false);

  useEffect(() => {
    if (!asking && refocus.current) {
      refocus.current = false;
      trigger.current?.focus();
    }
  }, [asking]);

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await onDelete();
      setAsking(false);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  function cancel() {
    refocus.current = true;
    setError(null);
    setAsking(false);
  }

  if (!asking) {
    return (
      <button ref={trigger} type="button" className={className} onClick={() => setAsking(true)}>
        {label ?? t("delete")}
      </button>
    );
  }
  return (
    <InlineConfirm
      text={
        <>
          <span>{question ?? t("confirmDelete", { name })}</span>
          {notice && (
            <>
              {" "}
              <span>{notice}</span>
            </>
          )}
        </>
      }
      confirmLabel={confirmLabel ?? t("yesDelete")}
      onConfirm={() => void confirm()}
      onCancel={cancel}
      busy={busy}
    >
      {error !== null && (
        <Notice kind="error" inline className="inline-confirm-error">
          {errorText(error)}
        </Notice>
      )}
    </InlineConfirm>
  );
}
