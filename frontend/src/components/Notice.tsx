import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

export type NoticeKind = "info" | "warning" | "error" | "success";

type Props = {
  kind: NoticeKind;
  /** A line tied to one field, person or row: icon and colour, no box, no visible word. */
  inline?: boolean;
  /** An error is an alert unless another role is given; other kinds have a role only when given. */
  role?: "alert" | "status" | "note";
  /** For layout only (position, width), never for look. */
  className?: string;
  children: ReactNode;
};

const STROKE = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 2,
  strokeLinecap: "round",
  strokeLinejoin: "round",
} as const;

/** One drawn icon per kind, all on a 24 grid with the same stroke. */
function NoticeIcon({ kind }: { kind: NoticeKind }) {
  return (
    <svg className="notice-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {kind === "warning" ? (
        <>
          <path d="M12 3.5 21.5 20h-19z" {...STROKE} />
          <path d="M12 10v4.5" {...STROKE} />
          <circle cx="12" cy="17.3" r="1.2" fill="currentColor" />
        </>
      ) : (
        <circle cx="12" cy="12" r="9.5" {...STROKE} />
      )}
      {kind === "info" && (
        <>
          <path d="M12 11v6" {...STROKE} />
          <circle cx="12" cy="7.5" r="1.3" fill="currentColor" />
        </>
      )}
      {kind === "error" && <path d="m8.5 8.5 7 7m0-7-7 7" {...STROKE} />}
      {kind === "success" && <path d="m7.5 12.3 3 3 6-6.3" {...STROKE} />}
    </svg>
  );
}

/**
 * A notice of one of four kinds. A boxed error or warning starts with a coloured word, so the
 * kind never depends on colour alone; info and success show only the icon and the text. An
 * inline line (tied to one field, person or row) shows the icon and colour only, and keeps
 * the word for screen readers.
 */
export function Notice({ kind, inline = false, role, className, children }: Props) {
  const t = useTranslations("notice");
  const lead = kind === "error" || kind === "warning" ? t(kind) : null;
  const classes = ["notice", `notice-${kind}`, inline ? "notice-inline" : null, className ?? null]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={classes} role={role ?? (kind === "error" ? "alert" : undefined)}>
      <NoticeIcon kind={kind} />
      <div className="notice-body">
        {/* An inline line shows only the icon and colour; its word is for screen readers. */}
        {lead !== null && inline && <span className="sr-only">{`${lead}${t("leadSeparator")}`}</span>}
        {lead !== null && !inline && (
          <>
            <strong className="notice-lead">{lead}</strong>
            <span className="sr-only">{t("leadSeparator")}</span>
          </>
        )}
        {children}
      </div>
    </div>
  );
}
