"use client";

import { useTranslations } from "next-intl";
import { type ReactNode, useEffect, useId, useRef } from "react";

type Props = {
  /** The question (and any notice), shown as grey text; it also names the group. */
  text: ReactNode;
  confirmLabel: string;
  onConfirm: () => void;
  onCancel: () => void;
  /** Disables the confirm button and Escape while the action runs. */
  busy?: boolean;
  /** The small button size, for a row of small actions. */
  small?: boolean;
  /** For layout only (position, width), never for look. */
  className?: string;
  /** Shown after the buttons, such as an error line. */
  children?: ReactNode;
};

/**
 * An in-place confirmation for an action that loses data, without a box: the question as
 * grey text, then a solid danger confirm and a text cancel. The confirm button gets the
 * focus when it opens, and Escape cancels. The caller returns the focus to its trigger.
 */
export function InlineConfirm({ text, confirmLabel, onConfirm, onCancel, busy = false, small = false, className, children }: Props) {
  const t = useTranslations("common");
  const textId = useId();
  const confirmButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    confirmButton.current?.focus();
  }, []);

  return (
    <span
      role="group"
      aria-labelledby={textId}
      className={["inline-confirm", className].filter(Boolean).join(" ")}
      onKeyDown={(event) => {
        if (event.key === "Escape" && !busy) {
          event.preventDefault();
          onCancel();
        }
      }}
    >
      <span id={textId} className="inline-confirm-text">
        {text}
      </span>
      <span className="inline-confirm-actions">
        <button ref={confirmButton} type="button" className={small ? "btn-danger btn-small" : "btn-danger"} disabled={busy} onClick={onConfirm}>
          {confirmLabel}
        </button>
        <button type="button" className={small ? "btn-text btn-small" : "btn-text"} onClick={onCancel}>
          {t("cancel")}
        </button>
      </span>
      {children}
    </span>
  );
}
