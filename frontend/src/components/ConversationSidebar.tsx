"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { KeepingNote } from "@/components/KeepingNote";
import { Notice } from "@/components/Notice";
import { ApiError } from "@/lib/api";
import { useErrorText } from "@/lib/errors";
import {
  type Conversation,
  deleteConversation,
  groupConversations,
  renameConversation,
} from "@/lib/history";

type Props = {
  conversations: Conversation[];
  /** The open conversation's thread id; null for a new one that has no row yet. */
  openId: string | null;
  plansOpen: boolean;
  /** Opening, creating and deleting wait while a run, an edit or a load is in progress. */
  disabled: boolean;
  onOpen: (threadId: string) => void;
  onNew: () => void;
  onPlans: () => void;
  /** The list changed on the server (a rename): read it again. */
  onChanged: () => void;
  /** A conversation was deleted on the server. */
  onDeleted: (threadId: string) => void;
};

/** The conversation list: new conversation, plans and lists, rows grouped by day, and the keeping note. */
export function ConversationSidebar({
  conversations,
  openId,
  plansOpen,
  disabled,
  onOpen,
  onNew,
  onPlans,
  onChanged,
  onDeleted,
}: Props) {
  const t = useTranslations("chat.history");
  const common = useTranslations("common");
  const errorText = useErrorText();
  // Whether the sidebar is open over the page at phone width.
  const [open, setOpen] = useState(false);
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; value: string } | null>(null);
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const [note, setNote] = useState(false);
  const [notice, setNotice] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const groups = groupConversations(conversations, new Date());

  function choose(action: () => void) {
    setOpen(false);
    setMenuFor(null);
    action();
  }

  async function saveName() {
    if (!renaming || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await renameConversation(renaming.id, renaming.value);
      setRenaming(null);
      onChanged();
    } catch (caught) {
      setNotice(caught);
    } finally {
      setBusy(false);
    }
  }

  async function confirmDelete() {
    if (!deleting || busy) return;
    const target = deleting;
    setBusy(true);
    setNotice(null);
    try {
      await deleteConversation(target.thread_id);
      setDeleting(null);
      onDeleted(target.thread_id);
    } catch (caught) {
      setDeleting(null);
      if (caught instanceof ApiError && caught.status === 404 && caught.code === "not_found") {
        // Already gone on the server: the row goes too.
        onDeleted(target.thread_id);
      } else {
        // A refusal (a run holds the conversation) deletes nothing; the row stays.
        setNotice(caught);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button
        type="button"
        className="sidebar-toggle"
        aria-label={open ? t("closeMenu") : t("openMenu")}
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <span aria-hidden="true">☰</span>
      </button>
      <aside className={open ? "sidebar sidebar-open" : "sidebar"} aria-label={t("navLabel")}>
        <button type="button" className="sidebar-entry" disabled={disabled} onClick={() => choose(onNew)}>
          <span aria-hidden="true">✏️ </span>
          {t("newConversation")}
        </button>
        <button
          type="button"
          className="sidebar-entry"
          aria-current={plansOpen ? "page" : undefined}
          onClick={() => choose(onPlans)}
        >
          <span aria-hidden="true">🧾 </span>
          {t("plans")}
        </button>
        <div className="sidebar-list">
          {groups.length === 0 && <p className="hint">{t("empty")}</p>}
          {groups.map((group) => (
            <section key={group.key}>
              <h2 className="sidebar-group">{t(`groups.${group.key}`)}</h2>
              <ul>
                {group.items.map((item) => (
                  <li key={item.thread_id} className="sidebar-row">
                    {renaming?.id === item.thread_id ? (
                      <input
                        type="text"
                        autoFocus
                        aria-label={t("renameLabel")}
                        value={renaming.value}
                        disabled={busy}
                        onChange={(event) => setRenaming({ id: item.thread_id, value: event.target.value })}
                        onKeyDown={(event) => {
                          if (event.key === "Enter") void saveName();
                          if (event.key === "Escape") {
                            setRenaming(null);
                            setNotice(null);
                          }
                        }}
                      />
                    ) : (
                      <>
                        <button
                          type="button"
                          className="sidebar-title"
                          disabled={disabled}
                          aria-current={!plansOpen && item.thread_id === openId ? "true" : undefined}
                          onClick={() => choose(() => onOpen(item.thread_id))}
                        >
                          {item.title}
                        </button>
                        <button
                          type="button"
                          className="btn-text btn-small sidebar-more"
                          aria-label={t("actions", { title: item.title })}
                          aria-haspopup="menu"
                          aria-expanded={menuFor === item.thread_id}
                          onClick={() => setMenuFor(menuFor === item.thread_id ? null : item.thread_id)}
                        >
                          <span aria-hidden="true">⋯</span>
                        </button>
                        {menuFor === item.thread_id && (
                          <div role="menu" className="sidebar-menu">
                            <button
                              type="button"
                              role="menuitem"
                              className="btn-text"
                              onClick={() => {
                                setMenuFor(null);
                                setNotice(null);
                                setRenaming({ id: item.thread_id, value: item.title });
                              }}
                            >
                              {t("rename")}
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              className="btn-danger-text"
                              onClick={() => {
                                setMenuFor(null);
                                setNotice(null);
                                setDeleting(item);
                              }}
                            >
                              {t("delete")}
                            </button>
                          </div>
                        )}
                      </>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
        {notice !== null && <Notice kind="error">{errorText(notice)}</Notice>}
        <button type="button" className="btn-text btn-small sidebar-keeping" onClick={() => setNote(true)}>
          <span aria-hidden="true">ⓘ </span>
          {t("keeping")}
        </button>
      </aside>
      {open && <div className="sidebar-scrim" aria-hidden="true" onClick={() => setOpen(false)} />}
      {deleting && (
        <div className="modal-backdrop">
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="delete-conversation-title">
            <h2 id="delete-conversation-title">{t("deleteTitle", { title: deleting.title })}</h2>
            <p>{t("deleteBody")}</p>
            <button type="button" className="btn-text" onClick={() => setNote(true)}>
              <span aria-hidden="true">ⓘ </span>
              {t("keeping")}
            </button>
            <div className="modal-actions">
              <button type="button" disabled={busy} onClick={() => setDeleting(null)}>
                {common("cancel")}
              </button>
              <button type="button" className="btn-danger" disabled={busy} onClick={confirmDelete}>
                {t("delete")}
              </button>
            </div>
          </div>
        </div>
      )}
      {note && <KeepingNote onClose={() => setNote(false)} />}
    </>
  );
}
