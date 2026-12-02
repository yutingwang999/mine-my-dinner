"use client";

import { useTranslations } from "next-intl";
import { type FormEvent, useState } from "react";

import { Notice } from "@/components/Notice";
import { Link, useRouter } from "@/i18n/navigation";
import { api, ApiError, type BatchItem, type RecipeDraft } from "@/lib/api";
import { useDrafts } from "@/lib/drafts";
import { useErrorText } from "@/lib/errors";
import { copyImages } from "@/lib/images";

type Source = "text" | "url" | "screenshots" | "batch";

const LINK = /https?:\/\/\S+/g;

// Mirrors MAX_IMAGES and MAX_IMAGE_BYTES in backend/minemydinner/api/imports.py.
const MAX_IMAGES = 5;
const MAX_IMAGE_BYTES = 10 * 1024 * 1024;

function linkCount(text: string): number {
  return text.match(LINK)?.length ?? 0;
}

/** Parts between lines of only "---", as the batch file import splits them. */
function recipeParts(text: string): number {
  const parts: string[] = [""];
  for (const line of text.split(/\r?\n/)) {
    if (line.trim() === "---") {
      parts.push("");
    } else {
      parts[parts.length - 1] += line;
    }
  }
  return parts.filter((part) => part.trim()).length;
}

/** Stops input that would import the wrong thing, before any paid call. */
function checkPaste(text: string): void {
  // A stray separator before or after one recipe is fine; two recipes are not.
  if (recipeParts(text) > 1) {
    throw new ApiError(0, "several_recipes");
  }
  if (linkCount(text) > 1 && text.replace(LINK, "").trim() === "") {
    throw new ApiError(0, "several_links");
  }
}

function checkLink(url: string): void {
  if (linkCount(url) > 1) {
    throw new ApiError(0, "several_links");
  }
}

function checkImages(files: File[]): void {
  if (files.length > MAX_IMAGES) {
    throw new ApiError(0, "image_count");
  }
  if (files.some((file) => file.size > MAX_IMAGE_BYTES)) {
    throw new ApiError(0, "image_too_large");
  }
}

/** Every input keeps its value after a failure, so nothing has to be retyped. */
export function ImportForm() {
  const t = useTranslations("import");
  const errorText = useErrorText();
  const router = useRouter();
  const { addDrafts } = useDrafts();
  const [text, setText] = useState("");
  const [url, setUrl] = useState("");
  const [images, setImages] = useState<File[]>([]);
  const [batchFile, setBatchFile] = useState<File | null>(null);
  const [busy, setBusy] = useState<Source | null>(null);
  const [error, setError] = useState<{ source: Source; error: unknown } | null>(null);
  const [batchItems, setBatchItems] = useState<BatchItem[] | null>(null);

  async function run(source: Source, action: () => Promise<void>) {
    setBusy(source);
    setError(null);
    try {
      await action();
    } catch (caught) {
      setError({ source, error: caught });
    } finally {
      setBusy(null);
    }
  }

  function open(draft: RecipeDraft) {
    addDrafts([draft]);
    router.push("/review");
  }

  function submit(source: Source, action: () => Promise<void>) {
    return (event: FormEvent) => {
      event.preventDefault();
      void run(source, action);
    };
  }

  function errorFor(source: Source) {
    if (error?.source !== source) return null;
    const suggestPaste = error.error instanceof ApiError && error.error.suggestPaste;
    return (
      <Notice kind="error">
        <p>{errorText(error.error)}</p>
        {suggestPaste && <p>{t("pasteSuggestion")}</p>}
      </Notice>
    );
  }

  const working = busy !== null;
  const queued = batchItems?.filter((item) => item.draft !== null).length ?? 0;

  return (
    <div className="import-grid">
      <Notice kind="info" className="wide">
        <p>{t("rightsNotice")}</p>
        <p>{t("storageNotice")}</p>
        <p>{t("modelNotice")}</p>
      </Notice>

      <form
        className="card wide"
        onSubmit={submit("text", async () => {
          checkPaste(text);
          open(await api.importText(text));
        })}
      >
        <label className="stack-field">
          {t("textLabel")}
          <textarea rows={8} value={text} onChange={(event) => setText(event.target.value)} />
        </label>
        <p className="hint">{t("textHint")}</p>
        <div className="actions">
          <button type="submit" className="btn-primary" disabled={working}>
            {busy === "text" ? t("working") : t("textSubmit")}
          </button>
        </div>
        {errorFor("text")}
      </form>

      <form
        className="card"
        onSubmit={submit("url", async () => {
          checkLink(url);
          open(await api.importUrl(url));
        })}
      >
        <label className="stack-field">
          {t("urlLabel")}
          <input
            type="text"
            inputMode="url"
            placeholder="https://"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
          />
        </label>
        <p className="hint">{t("urlHint")}</p>
        <div className="actions">
          <button type="submit" className="btn-primary" disabled={working}>
            {busy === "url" ? t("working") : t("urlSubmit")}
          </button>
        </div>
        {errorFor("url")}
      </form>

      <form
        className="card"
        onSubmit={submit("screenshots", async () => {
          checkImages(images);
          // The draft keeps in-memory copies until the recipe is saved, so the
          // picked files can be moved or deleted on disk meanwhile.
          const copies = await copyImages(images);
          open({ ...(await api.importScreenshots(copies)), images: copies });
        })}
      >
        <label className="stack-field">
          {t("screenshotsLabel")}
          <input
            type="file"
            multiple
            accept="image/png,image/jpeg,image/webp"
            onChange={(event) => setImages(Array.from(event.target.files ?? []))}
          />
        </label>
        <p className="hint">{t("screenshotsHint")}</p>
        <div className="actions">
          <button type="submit" className="btn-primary" disabled={working || images.length === 0}>
            {busy === "screenshots" ? t("working") : t("screenshotsSubmit")}
          </button>
        </div>
        {errorFor("screenshots")}
      </form>

      <form
        className="card"
        onSubmit={submit("batch", async () => {
          if (batchFile === null) return;
          setBatchItems(null);
          const { items } = await api.importBatch(batchFile);
          addDrafts(items.flatMap((item) => (item.draft ? [item.draft] : [])));
          setBatchItems(items);
        })}
      >
        <label className="stack-field">
          {t("batchLabel")}
          <input
            type="file"
            accept=".txt,text/plain"
            onChange={(event) => setBatchFile(event.target.files?.[0] ?? null)}
          />
        </label>
        <p className="hint">{t("batchHint")}</p>
        <div className="actions">
          <button type="submit" className="btn-primary" disabled={working || batchFile === null}>
            {busy === "batch" ? t("working") : t("batchSubmit")}
          </button>
        </div>
        {errorFor("batch")}
        {batchItems !== null && (
          <div className="batch-result">
            <ul>
              {batchItems
                .filter((item) => item.error !== null)
                .map((item) => (
                  <li key={item.index}>
                    {t("batchItemFailed", {
                      number: item.index + 1,
                      error: errorText(new ApiError(0, item.error ?? "unknown")),
                    })}
                  </li>
                ))}
            </ul>
            <p>{t("batchQueued", { count: queued })}</p>
            {queued > 0 && <Link href="/review">{t("reviewDrafts")}</Link>}
          </div>
        )}
      </form>
    </div>
  );
}
