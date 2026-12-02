"use client";

import { useTranslations } from "next-intl";
import { useEffect } from "react";

/** The short note on how conversations are stored, sent and deleted; a dialog over the page. */
export function KeepingNote({ onClose }: { onClose: () => void }) {
  const t = useTranslations("chat.history");

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="modal-backdrop">
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="keeping-note-title">
        <h2 id="keeping-note-title">{t("noteTitle")}</h2>
        <ul>
          <li>{t("noteLocal")}</li>
          <li>{t("noteProvider")}</li>
          <li>{t("noteDelete")}</li>
          <li>{t("noteFriends")}</li>
        </ul>
        <div className="modal-actions">
          <button type="button" onClick={onClose}>
            {t("close")}
          </button>
        </div>
      </div>
    </div>
  );
}
