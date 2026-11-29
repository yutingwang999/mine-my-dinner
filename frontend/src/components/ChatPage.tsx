"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";

import { ChatWelcome } from "@/components/ChatWelcome";
import { Composer } from "@/components/Composer";
import type { DinerDraft } from "@/components/DinerCard";
import { MessageList } from "@/components/MessageList";
import { RequestStyleSwitch } from "@/components/RequestStyleSwitch";
import { ApiError } from "@/lib/api";
import {
  type ChatEvent,
  type ChatPlan,
  type DinerAnswer,
  dinerSummary,
  getRequestStyle,
  loadThread,
  type Locale,
  type NextAction,
  type Pending,
  putRequestStyle,
  readEvents,
  type RequestStyle,
  resume,
  sendMessage,
  startThread,
  storedThreadId,
  storeThreadId,
  type ThreadItem,
} from "@/lib/chat";

/** The actions that are buttons sending a fixed message; the others are links. */
type FixedAction = Exclude<NextAction, "update_inventory" | "register_cookware" | "import_recipes">;

/** Closer than this to the bottom counts as "at the bottom" for following new items. */
const NEAR_BOTTOM_PX = 80;

type Seen = {
  plan: boolean;
  pending: boolean;
  failed: boolean;
  /** The stream was turned away as `thread_busy`: the thread is unchanged. */
  busy: boolean;
  /** The assistant item this run appended last; a `plan` event attaches to it. */
  assistant: ThreadItem | null;
};

export function ChatPage() {
  const t = useTranslations("chat");
  const locale = useLocale() as Locale;
  const threadRef = useRef<string | null>(null);
  // Starts false so the first client render matches the server; the effect below sets it.
  const [loading, setLoading] = useState(false);
  // False until the stored-thread check has run, so the welcome does not flash before a load starts.
  const [ready, setReady] = useState(false);
  const [style, setStyle] = useState<RequestStyle | null>(null);
  const [items, setItems] = useState<ThreadItem[]>([]);
  const [pending, setPending] = useState<Pending | null>(null);
  const [step, setStep] = useState<string | null>(null);
  const [streaming, setStreaming] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // Whether the newest card takes manual edits: from the thread read, then from how each run ended.
  const [editable, setEditable] = useState(false);
  // An edit request is in flight: sending, a new conversation, and next actions wait for it.
  const [editing, setEditing] = useState(false);
  // Counts runs, so an edit response that arrives after a newer run started is dropped.
  const runCount = useRef(0);
  const editStartedAt = useRef(0);
  // The thread id for rendering (the edit calls); threadRef holds it for the async run code.
  const [threadId, setThreadId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  // The diner card's edits for the pending value they belong to, so a failed confirm, which
  // brings the same pending value back, shows them again.
  const [dinerDraft, setDinerDraft] = useState<{ pending: Pending; draft: DinerDraft } | null>(null);
  const keepDinerDraft = useCallback(
    (next: DinerDraft) => {
      if (pending) setDinerDraft({ pending, draft: next });
    },
    [pending],
  );
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  // Follow the newest item, unless the user scrolled up to read.
  const followRef = useRef(true);

  useEffect(() => {
    const box = scrollRef.current;
    if (box && followRef.current) box.scrollTop = box.scrollHeight;
  }, [items, pending, step, streaming, error, loading]);

  function onScroll() {
    const box = scrollRef.current;
    if (box) followRef.current = box.scrollHeight - box.scrollTop - box.clientHeight <= NEAR_BOTTOM_PX;
  }

  useEffect(() => {
    const id = storedThreadId();
    let active = true;
    if (id === null) {
      // Deferred so the effect body itself sets no state.
      Promise.resolve().then(() => active && setReady(true));
      return () => {
        active = false;
      };
    }
    Promise.resolve()
      .then(() => {
        if (active) {
          setLoading(true);
          setReady(true);
        }
        return loadThread(id);
      })
      .then((state) => {
        if (!active) return;
        threadRef.current = id;
        setThreadId(id);
        setItems(state.items);
        setPending(state.pending);
        setEditable(state.editable);
      })
      .catch((caught) => {
        if (!active) return;
        if (caught instanceof ApiError && caught.code === "thread_not_found") {
          storeThreadId(null);
        } else {
          setError(caught);
        }
      })
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    getRequestStyle()
      .then((current) => active && setStyle(current))
      .catch((caught) => active && setError(caught));
    return () => {
      active = false;
    };
  }, []);

  async function changeStyle(next: RequestStyle) {
    try {
      setStyle(await putRequestStyle(next));
    } catch (caught) {
      setError(caught);
    }
  }

  function handle(event: ChatEvent, seen: Seen) {
    switch (event.event) {
      case "progress":
        setStep(event.data.step);
        break;
      case "token":
        setStreaming((current) => current + event.data.text);
        break;
      case "message":
        setStreaming("");
        {
          const item: ThreadItem = { type: "assistant", id: null, text: event.data.text, plan: null };
          seen.assistant = item;
          setItems((current) => [...current, item]);
        }
        break;
      case "plan": {
        seen.plan = true;
        const { reply_id: replyId, ...plan } = event.data;
        const old = seen.assistant;
        const next: ThreadItem =
          old?.type === "assistant"
            ? { ...old, id: replyId, plan }
            : { type: "assistant", id: replyId, text: "", plan };
        seen.assistant = next;
        setItems((current) =>
          old && current.includes(old) ? current.map((item) => (item === old ? next : item)) : [...current, next],
        );
        break;
      }
      case "interrupt":
        seen.pending = true;
        setPending(event.data);
        break;
      case "error":
        seen.failed = true;
        if (event.data.code === "thread_busy") seen.busy = true;
        setError(new ApiError(0, event.data.code));
        break;
    }
  }

  /** `answered` is the question this run answers: it joins the conversation, and leaves again if the run fails. */
  async function run(
    start: (threadId: string) => Promise<Response>,
    answered: ThreadItem | null = null,
  ): Promise<boolean> {
    const seen: Seen = { plan: false, pending: false, failed: false, busy: false, assistant: null };
    const previous = { pending };
    runCount.current += 1;
    setBusy(true);
    setError(null);
    setPending(null);
    setStep(null);
    setStreaming("");
    try {
      if (threadRef.current === null) {
        threadRef.current = await startThread();
        setThreadId(threadRef.current);
        storeThreadId(threadRef.current);
      }
      const response = await start(threadRef.current);
      for await (const event of readEvents(response)) handle(event, seen);
    } catch (caught) {
      seen.failed = true;
      setError(caught);
    } finally {
      // A failed run keeps what was on screen, so the next answer still resumes.
      if (seen.failed) {
        if (!seen.pending) {
          setPending(previous.pending);
          if (answered) setItems((current) => current.filter((item) => item !== answered));
        }
      }
      // A failed run leaves the thread mid-way, so the backend refuses edits until the next message.
      // A message turned away as busy changed nothing: the thread is read again instead.
      setEditable(!seen.failed);
      if (seen.busy) reloadThread();
      setBusy(false);
      setStep(null);
      setStreaming("");
    }
    return !seen.failed;
  }

  function submit(text: string) {
    const answering = pending?.kind === "question";
    const answered: ThreadItem | null = answering && pending ? { type: "question", value: pending } : null;
    setItems((current) => [...current, ...(answered ? [answered] : []), { type: "user", text }]);
    return run((id) => (answering ? resume(id, text, locale) : sendMessage(id, text, locale)), answered);
  }

  function send() {
    const text = draft.trim();
    if (!text || busy || loading || editing) return;
    setDraft("");
    followRef.current = true;
    void submit(text);
  }

  function chooseStyle(value: RequestStyle | null) {
    // Skipping saves "plan then adjust" on the server (design 6.2), so the setting shows it.
    const previousStyle = style;
    setStyle(value ?? "plan_then_adjust");
    const answered: ThreadItem | null =
      pending?.kind === "request_style" ? { type: "question", value: pending } : null;
    if (answered) setItems((current) => [...current, answered]);
    void run((id) => resume(id, value, locale), answered).then((ok) => {
      if (!ok) setStyle(previousStyle);
    });
  }

  function confirmDiners(answer: DinerAnswer) {
    if (pending?.kind !== "diners") return;
    // The history keeps only who was confirmed, as the thread read returns it.
    const answered: ThreadItem = {
      type: "question",
      value: { kind: "diners", summary: dinerSummary(pending, answer) },
    };
    setItems((current) => [...current, answered]);
    followRef.current = true;
    void run((id) => resume(id, answer, locale), answered);
  }

  function newConversation() {
    threadRef.current = null;
    setThreadId(null);
    followRef.current = true;
    storeThreadId(null);
    setItems([]);
    setPending(null);
    setDinerDraft(null);
    setError(null);
    setEditable(false);
    setDraft("");
  }

  /** A manual edit returned the newest plan card: it replaces that reply's plan in place. */
  function edited(plan: ChatPlan) {
    // A run started since the edit was sent: its card is newer than this response.
    if (runCount.current !== editStartedAt.current) return;
    setItems((current) => {
      const index = current.findLastIndex((item) => item.type === "assistant" && item.plan !== null);
      if (index === -1) return current;
      return current.map((item, i) => (i === index && item.type === "assistant" ? { ...item, plan } : item));
    });
  }

  /**
   * An edit was refused as busy or as a stale card: read the whole thread again, so the card
   * shows whether it takes edits and a newer card replaces the one that was edited.
   */
  function editRefused(code: string) {
    // The card the error showed on is gone or no longer takes edits: say so on the page.
    reloadThread(code === "stale_card" ? new ApiError(409, "stale_card") : null);
  }

  /** Reads the thread again: its items, pending question and whether the newest card takes edits. */
  function reloadThread(notice: ApiError | null = null) {
    const id = threadRef.current;
    if (id === null) return;
    loadThread(id)
      .then((state) => {
        setItems(state.items);
        setPending(state.pending);
        setEditable(state.editable);
        if (notice !== null) setError(notice);
      })
      .catch(() => setEditable(false));
  }

  function editingChanged(saving: boolean) {
    if (saving) editStartedAt.current = runCount.current;
    setEditing(saving);
  }

  const welcome = ready && items.length === 0 && pending === null && !loading;

  return (
    <div className="chat">
      <div className="chat-scroll" ref={scrollRef} onScroll={onScroll}>
        {!welcome && <h1 className="sr-only">{t("title")}</h1>}
        {loading && <p className="hint">{t("loading")}</p>}
        {welcome && (
          <ChatWelcome
            onPick={(text) => {
              setDraft(text);
              inputRef.current?.focus();
            }}
          />
        )}
        <MessageList
          items={items}
          pending={pending}
          streaming={streaming}
          step={step}
          error={error}
          busy={busy || editing}
          onAction={(action: NextAction) => submit(t(`actionMessage.${action as FixedAction}`))}
          onReplan={() => {
            followRef.current = true;
            void submit(t("replanMessage"));
          }}
          onChooseStyle={chooseStyle}
          onConfirmDiners={confirmDiners}
          dinerDraft={dinerDraft && dinerDraft.pending === pending ? dinerDraft.draft : undefined}
          onDinerDraft={keepDinerDraft}
          editable={editable && !loading}
          threadId={threadId}
          onEdited={edited}
          onEditRefused={editRefused}
          onEditing={editingChanged}
        />
      </div>
      <div className="chat-bottom">
        <Composer busy={busy || loading || editing} onSend={send} value={draft} onChange={setDraft} textareaRef={inputRef} />
        <div className="chat-tools">
          <RequestStyleSwitch value={style} onChange={changeStyle} />
          <button type="button" className="composer-action" disabled={busy || loading || editing} onClick={newConversation}>
            {t("newConversation")}
          </button>
        </div>
        <p className="hint">{t("providerNotice")}</p>
      </div>
    </div>
  );
}
