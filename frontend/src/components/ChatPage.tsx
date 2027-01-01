"use client";

import { useLocale, useTranslations } from "next-intl";
import { type MouseEvent, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { ChatWelcome } from "@/components/ChatWelcome";
import { Composer } from "@/components/Composer";
import { ConversationSidebar } from "@/components/ConversationSidebar";
import type { DinerDraft } from "@/components/DinerCard";
import { MessageList } from "@/components/MessageList";
import { PlansView } from "@/components/PlansView";
import { RequestStyleSwitch } from "@/components/RequestStyleSwitch";
import { api, ApiError, type MemoryItem } from "@/lib/api";
import {
  type ChatEvent,
  type ChatPlan,
  type ConfirmAnswer,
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
  type SavedMark,
  resume,
  sendMessage,
  startThread,
  storedThreadId,
  storeThreadId,
  type ThreadItem,
  threadItem,
} from "@/lib/chat";
import { type Conversation, listConversations } from "@/lib/history";
import type { ListView, SaveResult } from "@/lib/shopping";

/** The actions that are buttons sending a fixed message; the others are links. */
type FixedAction = Exclude<NextAction, "update_inventory" | "register_cookware" | "import_recipes">;

/**
 * Whether two cards are for the same people, as api `same_people` checks: a people turn can keep the
 * dishes (the same version token) for another company, and that card is not the saved plan.
 */
function samePeople(a: ChatPlan, b: ChatPlan): boolean {
  return a.headcount === b.headcount && JSON.stringify(a.diners) === JSON.stringify(b.diners);
}

/** The recipe ids on a conversation's plan cards, each once, in the order they appear. */
function cardRecipeIds(items: ThreadItem[]): number[] {
  return [
    ...new Set(
      items.flatMap((item) => (item.type === "assistant" && item.plan ? item.plan.recipes.map((r) => r.id) : [])),
    ),
  ];
}

/** The recipes whose notes a memory item's lines changed or may have changed. */
function touchedRecipeIds(item: MemoryItem): number[] {
  return [
    ...new Set(
      item.lines.flatMap((line) => (line.kind === "note" && line.recipe_id !== undefined ? [line.recipe_id] : [])),
    ),
  ];
}

/** Closer than this to the bottom counts as "at the bottom" for following new items. */
const NEAR_BOTTOM_PX = 80;

/** Scrolls the box to its bottom and records where that left it, for `onScroll` to compare with. */
function scrollToBottom(box: HTMLDivElement, lastTop: { current: number }) {
  box.scrollTop = box.scrollHeight;
  lastTop.current = box.scrollTop;
}

type Seen = {
  plan: boolean;
  /** A typed save saved the newest card: its saved mark and list are read again after the run. */
  saved: boolean;
  pending: boolean;
  failed: boolean;
  /** The stream was turned away as `thread_busy`: the thread is unchanged. */
  busy: boolean;
  /** The stream's closing `done` event arrived (it also follows an error event). */
  done: boolean;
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
  // The saved plan of the current meal, and every saved plan's shopping list by plan id (plan 3c).
  const [savedPlanId, setSavedPlanId] = useState<number | null>(null);
  const [lists, setLists] = useState<Record<string, ListView>>({});
  // Per plan: a revision bumped when a list write starts and ends, and the writes in flight. A thread
  // read that began before a write finished must not overwrite that write's list.
  const listRevs = useRef<Record<string, number>>({});
  const listWrites = useRef<Record<string, number>>({});
  const touchList = (planId: number) => {
    listRevs.current[planId] = (listRevs.current[planId] ?? 0) + 1;
  };
  // An edit request is in flight: sending, a new conversation, and next actions wait for it.
  const [editing, setEditing] = useState(false);
  // Counts runs, so an edit response that arrives after a newer run started is dropped.
  const runCount = useRef(0);
  const editStartedAt = useRef(0);
  // The thread id for rendering (the edit calls); threadRef holds it for the async run code.
  const [threadId, setThreadId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  // The sidebar: the saved conversations, and whether the main area shows the plans-and-lists view.
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [view, setView] = useState<"chat" | "plans">("chat");
  // Bumped when a conversation is deleted, so the plans view reads its cards again.
  const [plansReload, setPlansReload] = useState(0);
  // Counts opens, so a thread read that finishes after a newer open or new conversation is dropped.
  const openCount = useRef(0);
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
  // Where the box was at its last scroll, by the page or by the user.
  const lastTopRef = useRef(0);
  // No items and no question (the welcome screen): late growth has nothing to follow.
  const emptyRef = useRef(true);

  // The one note-count map of the open conversation, by recipe id; the plan cards only read it.
  const [noteCounts, setNoteCounts] = useState<Record<string, number>>({});
  // Recipe ids a counts request was made for in this conversation, and the request that last asked
  // for each, so a slower older answer never overwrites a newer one.
  const countsAsked = useRef(new Set<number>());
  const countsSeq = useRef<Record<number, number>>({});
  const countsRuns = useRef(0);

  /** Reads the counts of these recipes in one request and merges them in; a missing id counts 0. */
  const loadCounts = useCallback((ids: number[]) => {
    const unique = [...new Set(ids)];
    if (unique.length === 0) return;
    const thread = threadRef.current;
    const mine = ++countsRuns.current;
    for (const id of unique) {
      countsAsked.current.add(id);
      countsSeq.current[id] = mine;
    }
    api
      .noteCounts(unique)
      .then((counts) => {
        if (threadRef.current !== thread) return;
        setNoteCounts((current) => {
          const next = { ...current };
          for (const id of unique) if (countsSeq.current[id] === mine) next[id] = counts[id] ?? 0;
          return next;
        });
      })
      .catch(() => {
        // A failed request just shows no marker; the dish may be asked for again.
        for (const id of unique) if (countsSeq.current[id] === mine) countsAsked.current.delete(id);
      });
  }, []);

  /** Reads the counts of the recipes no request was made for yet in this conversation. */
  const ensureCounts = useCallback(
    (ids: number[]) => loadCounts(ids.filter((id) => !countsAsked.current.has(id))),
    [loadCounts],
  );

  /** A conversation was opened or cleared: its counts start over. */
  const resetCounts = useCallback(() => {
    countsAsked.current.clear();
    countsSeq.current = {};
    setNoteCounts({});
  }, []);

  useEffect(() => {
    const box = scrollRef.current;
    if (box && followRef.current) scrollToBottom(box, lastTopRef);
  }, [items, pending, step, streaming, error, loading]);

  useLayoutEffect(() => {
    emptyRef.current = items.length === 0 && pending === null;
  }, [items, pending]);

  // Content can also grow after that effect ran (a card's note markers, late layout): follow it too.
  useEffect(() => {
    const box = scrollRef.current;
    // The message list is the box's last child, always rendered, and what grows.
    const content = box?.lastElementChild;
    if (!box || !content || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (followRef.current && !emptyRef.current) scrollToBottom(box, lastTopRef);
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, []);

  function onScroll() {
    const box = scrollRef.current;
    if (!box) return;
    // Away from the bottom, only a move up stops following: a scroll event can arrive after the
    // content has already grown under the page's own scroll.
    if (box.scrollHeight - box.scrollTop - box.clientHeight <= NEAR_BOTTOM_PX) followRef.current = true;
    else if (box.scrollTop < lastTopRef.current - 1) followRef.current = false;
    lastTopRef.current = box.scrollTop;
  }

  /** What the user expands stays in view: a toggle click stops following until the next scroll or send. */
  function onToggleClick(event: MouseEvent) {
    if ((event.target as Element).closest("button[aria-expanded]")) followRef.current = false;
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
        setSavedPlanId(state.savedPlanId);
        setLists(state.lists);
        loadCounts(cardRecipeIds(state.items));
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
  }, [loadCounts]);

  const refreshConversations = useCallback(() => {
    listConversations()
      .then(setConversations)
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    refreshConversations();
  }, [refreshConversations]);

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

  function handle(event: ChatEvent, seen: Seen, runThread: string) {
    // The run's conversation is no longer the open one: its events belong to a thread that is not shown.
    if (threadRef.current !== runThread) return;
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
        // One request for this card's dishes no earlier card brought.
        ensureCounts(plan.recipes.map((recipe) => recipe.id));
        break;
      }
      case "card_updated": {
        const { reply_id: replyId, ...plan } = event.data;
        ensureCounts(plan.recipes.map((recipe) => recipe.id));
        setItems((current) =>
          current.map((item) => (item.type === "assistant" && item.id === replyId ? { ...item, plan } : item)),
        );
        break;
      }
      case "memory": {
        // Under the message it came from: the last user item, before the assistant's reply.
        const item = threadItem(event.data);
        loadCounts(touchedRecipeIds(event.data));
        setItems((current) => {
          const same = current.findIndex((other) => other.type === "memory" && other.writeId === event.data.write_id);
          if (same !== -1) return current.map((other, i) => (i === same ? item : other));
          const at = current.findLastIndex((other) => other.type === "user");
          return at === -1 ? [...current, item] : [...current.slice(0, at + 1), item, ...current.slice(at + 1)];
        });
        break;
      }
      case "saved":
        seen.saved = true;
        setSavedPlanId(event.data.plan_id);
        break;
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
    const seen: Seen = {
      plan: false,
      saved: false,
      pending: false,
      failed: false,
      busy: false,
      done: false,
      assistant: null,
    };
    // True once the response arrived and its events are being read.
    let reading = false;
    // The stream broke off before its `done` event.
    let interrupted = false;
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
      const runThread = threadRef.current;
      const response = await start(runThread);
      // The conversation row exists once its first message is posted.
      refreshConversations();
      reading = true;
      for await (const event of readEvents(response)) {
        if (event.event === "done") seen.done = true;
        handle(event, seen, runThread);
      }
      // The backend always ends a stream with `done`, also after an error event. A stream that
      // stops without it was cut on the way (the proxy may close it after the 200, adding its
      // "Internal Server Error" text): the run failed, told once, on the conversation it ran in.
      if (!seen.done && !seen.failed) {
        seen.failed = true;
        interrupted = true;
        if (threadRef.current === runThread) setError(new ApiError(0, "stream_interrupted"));
      }
    } catch (caught) {
      seen.failed = true;
      // A body that breaks off while it is read is the same interruption.
      interrupted = reading && !(caught instanceof ApiError);
      setError(interrupted ? new ApiError(0, "stream_interrupted") : caught);
    } finally {
      // A failed run keeps what was on screen, so the next answer still resumes.
      if (seen.failed) {
        if (!seen.pending) {
          setPending(previous.pending);
          if (answered) setItems((current) => current.filter((item) => item !== answered));
        }
      }
      // A failed run leaves the thread mid-way, so the backend refuses edits until the next message.
      // A message turned away as busy changed nothing, and a cut stream left the screen short of
      // what the backend kept: the thread is read again instead.
      setEditable(!seen.failed);
      if (seen.busy || interrupted) reloadThread();
      // A new plan may have started a new meal, which clears the saved plan of the meal; a typed
      // save saved the newest card, whose list then shows under it.
      else if (seen.plan || seen.saved) refreshSaved();
      setBusy(false);
      setStep(null);
      setStreaming("");
      refreshConversations();
    }
    return !seen.failed;
  }

  function submit(text: string) {
    followRef.current = true;
    const answering = pending?.kind === "question";
    const answered: ThreadItem | null = answering && pending ? { type: "question", value: pending } : null;
    setItems((current) => [...current, ...(answered ? [answered] : []), { type: "user", text }]);
    return run((id) => (answering ? resume(id, text, locale) : sendMessage(id, text, locale)), answered);
  }

  function send() {
    const text = draft.trim();
    if (!text || busy || loading || editing) return;
    setDraft("");
    void submit(text);
  }

  function chooseStyle(value: RequestStyle | null) {
    followRef.current = true;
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

  function answerConflicts(answer: ConfirmAnswer | null) {
    if (pending?.kind !== "confirm_conflicts") return;
    followRef.current = true;
    void run((id) => resume(id, answer, locale));
  }

  function newConversation() {
    openCount.current += 1;
    setView("chat");
    threadRef.current = null;
    setThreadId(null);
    followRef.current = true;
    storeThreadId(null);
    setItems([]);
    resetCounts();
    setPending(null);
    setDinerDraft(null);
    setError(null);
    setEditable(false);
    setSavedPlanId(null);
    setLists({});
    setDraft("");
  }

  /**
   * Opens a saved conversation by thread id and remembers it. The plans-and-lists view calls this
   * to go back to a plan's conversation.
   */
  function openConversation(id: string) {
    // A run, an edit or a load holds the open conversation: its events must not land in another one.
    if (busy || loading || editing) return;
    setView("chat");
    if (id === threadRef.current) return;
    const mine = ++openCount.current;
    setLoading(true);
    setError(null);
    loadThread(id)
      .then((state) => {
        if (mine !== openCount.current) return;
        threadRef.current = id;
        setThreadId(id);
        storeThreadId(id);
        followRef.current = true;
        setItems(state.items);
        resetCounts();
        loadCounts(cardRecipeIds(state.items));
        setPending(state.pending);
        setDinerDraft(null);
        setEditable(state.editable);
        setSavedPlanId(state.savedPlanId);
        setLists(state.lists);
        setDraft("");
      })
      .catch((caught) => {
        if (mine !== openCount.current) return;
        setError(caught);
        refreshConversations();
      })
      .finally(() => {
        if (mine === openCount.current) setLoading(false);
      });
  }

  /** A conversation was deleted: if it was the open one, the page opens a fresh one. */
  function conversationDeleted(id: string) {
    if (id === threadRef.current) newConversation();
    refreshConversations();
    // The plans view's cards for that conversation lose their link, draft lists and gain a delete button.
    setPlansReload((count) => count + 1);
  }

  /** A memory line was undone, chosen or answered: the returned item replaces the old one. */
  function memoryChanged(updated: MemoryItem) {
    const item = threadItem(updated);
    loadCounts(touchedRecipeIds(updated));
    setItems((current) =>
      current.map((other) => (other.type === "memory" && other.writeId === updated.write_id ? item : other)),
    );
  }

  /** A manual edit returned the newest plan card: it replaces that reply's plan in place. */
  function edited(plan: ChatPlan) {
    // A run started since the edit was sent: its card is newer than this response.
    if (runCount.current !== editStartedAt.current) return;
    ensureCounts(plan.recipes.map((recipe) => recipe.id));
    setItems((current) => {
      const index = current.findLastIndex((item) => item.type === "assistant" && item.plan !== null);
      if (index === -1) return current;
      // The saved plan is now an earlier version of this card.
      return current.map((item, i) =>
        i === index && item.type === "assistant"
          ? { ...item, plan, saved: item.saved ? { ...item.saved, current: false } : item.saved }
          : item,
      );
    });
  }

  /** The newest card was saved: it is marked, and its list shows under it (the list moves with a re-save). */
  function saved(replyId: string, result: SaveResult) {
    if (runCount.current !== editStartedAt.current) return;
    setSavedPlanId(result.plan_id);
    touchList(result.plan_id);
    setLists((current) => ({ ...current, [String(result.plan_id)]: result.list }));
    setItems((current) => {
      const reply = current.find((item) => item.type === "assistant" && item.id === replyId);
      const savedPlan = result.plan ?? (reply?.type === "assistant" ? reply.plan : null);
      return current.map((item) => {
        if (item.type !== "assistant") return item;
        if (item.id === replyId) {
          return { ...item, plan: savedPlan, saved: { plan_id: result.plan_id, current: true, list: true } };
        }
        // As the server marks it (api/chat.py `_saved_replies`): the reply that saved another plan
        // keeps its mark; another reply whose card is the saved one (the same version token, a
        // hash of the fingerprint, for the same people) is current without the list; other marks
        // of this plan, and the fingerprint marks of the plan saved before, go.
        if (item.saved?.list && item.saved.plan_id !== result.plan_id) return item;
        if (item.plan !== null && savedPlan !== null && item.plan.version === savedPlan.version && samePeople(item.plan, savedPlan)) {
          return { ...item, saved: { plan_id: result.plan_id, current: true, list: false } };
        }
        return item.saved ? { ...item, saved: null } : item;
      });
    });
  }

  function listWriting(planId: number, writing: boolean) {
    listWrites.current[planId] = (listWrites.current[planId] ?? 0) + (writing ? 1 : -1);
    touchList(planId);
  }

  /** Takes the lists of a thread read begun at `started`; a plan written since keeps its own list. */
  function takeLists(fresh: Record<string, ListView>, started: Record<string, number>) {
    const skip = (id: string) =>
      (listWrites.current[id] ?? 0) > 0 || (listRevs.current[id] ?? 0) !== (started[id] ?? 0);
    setLists((current) => {
      const next: Record<string, ListView> = {};
      for (const [id, list] of Object.entries(fresh)) next[id] = skip(id) && current[id] ? current[id] : list;
      for (const id of Object.keys(current)) if (!(id in fresh) && skip(id)) next[id] = current[id];
      return next;
    });
  }

  function listChanged(list: ListView) {
    touchList(list.plan_id);
    setLists((current) => ({ ...current, [String(list.plan_id)]: list }));
  }

  /** Reads which plan the current meal saved and each card's saved mark, leaving the rest of the page as it is. */
  function refreshSaved() {
    const id = threadRef.current;
    if (id === null) return;
    const started = { ...listRevs.current };
    loadThread(id)
      .then((state) => {
        // Another conversation was opened since this read began.
        if (threadRef.current !== id) return;
        setSavedPlanId(state.savedPlanId);
        takeLists(state.lists, started);
        const marks = new Map<string, SavedMark | null>();
        for (const item of state.items) {
          if (item.type === "assistant" && item.id !== null) marks.set(item.id, item.saved ?? null);
        }
        setItems((current) =>
          current.map((item) =>
            item.type === "assistant" && item.id !== null && marks.has(item.id)
              ? { ...item, saved: marks.get(item.id) }
              : item,
          ),
        );
      })
      .catch(() => undefined);
  }

  /**
   * An edit or a save was refused as busy or as a stale card: read the whole thread again, so
   * the card shows whether it takes edits and a newer card replaces the one that was edited.
   * The refusal itself is told once, in the card it belongs to, not on the page.
   */
  function editRefused() {
    reloadThread();
  }

  /** Reads the thread again: its items, pending question and whether the newest card takes edits. */
  function reloadThread() {
    const id = threadRef.current;
    if (id === null) return;
    const started = { ...listRevs.current };
    loadThread(id)
      .then((state) => {
        if (threadRef.current !== id) return;
        setItems(state.items);
        ensureCounts(cardRecipeIds(state.items));
        setPending(state.pending);
        setEditable(state.editable);
        setSavedPlanId(state.savedPlanId);
        takeLists(state.lists, started);
      })
      .catch(() => {
        if (threadRef.current === id) setEditable(false);
      });
  }

  function editingChanged(saving: boolean) {
    if (saving) editStartedAt.current = runCount.current;
    setEditing(saving);
  }

  const welcome = ready && items.length === 0 && pending === null && !loading;

  return (
    <div className="chat-layout">
      <ConversationSidebar
        conversations={conversations}
        openId={threadId}
        plansOpen={view === "plans"}
        disabled={busy || loading || editing}
        onOpen={openConversation}
        onNew={newConversation}
        onPlans={() => setView("plans")}
        onChanged={refreshConversations}
        onDeleted={conversationDeleted}
      />
      {view === "plans" && (
        <div className="chat-plans" data-testid="plans-view">
          <PlansView
            onOpenConversation={openConversation}
            reloadKey={plansReload}
            disabled={busy || loading || editing}
          />
        </div>
      )}
      <div className="chat" hidden={view === "plans"}>
      <div className="chat-scroll" ref={scrollRef} onScroll={onScroll} onClickCapture={onToggleClick}>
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
          onReplan={() => void submit(t("replanMessage"))}
          onChooseStyle={chooseStyle}
          onConfirmDiners={confirmDiners}
          onAnswerConflicts={answerConflicts}
          dinerDraft={dinerDraft && dinerDraft.pending === pending ? dinerDraft.draft : undefined}
          onDinerDraft={keepDinerDraft}
          editable={editable && !loading}
          threadId={threadId}
          onEdited={edited}
          onMemoryChange={memoryChanged}
          onEditRefused={editRefused}
          onEditing={editingChanged}
          savedPlanId={savedPlanId}
          lists={lists}
          onSaved={saved}
          onListChange={listChanged}
          onListWrite={listWriting}
          noteCounts={noteCounts}
        />
      </div>
      <div className="chat-bottom">
        <Composer busy={busy || loading || editing} onSend={send} value={draft} onChange={setDraft} textareaRef={inputRef} />
        <div className="chat-tools">
          <RequestStyleSwitch value={style} onChange={changeStyle} />
        </div>
        <p className="hint">{t("providerNotice")}</p>
      </div>
      </div>
    </div>
  );
}
