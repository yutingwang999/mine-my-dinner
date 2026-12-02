"use client";

import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { InlineConfirm } from "@/components/InlineConfirm";
import { Link, usePathname, useRouter } from "@/i18n/navigation";
import { routing } from "@/i18n/routing";
import { useDrafts } from "@/lib/drafts";

type Target = (typeof routing.locales)[number];

/**
 * Switching the locale remounts the locale layout, which holds the draft queue,
 * so unsaved drafts are lost without passing through beforeunload. While drafts
 * are queued, the switch asks inline first.
 */
export function LanguageSwitcher() {
  // useSearchParams needs a Suspense boundary on prerendered pages; until it resolves,
  // the same links show without the query, so the switcher is never blank.
  return (
    <Suspense fallback={<Switcher search="" />}>
      <SwitcherWithQuery />
    </Suspense>
  );
}

function SwitcherWithQuery() {
  return <Switcher search={useSearchParams().toString()} />;
}

function Switcher({ search }: { search: string }) {
  const t = useTranslations("language");
  const locale = useLocale();
  const pathname = usePathname();
  const router = useRouter();
  // Keep the query (tab, search, page) across the switch.
  const hrefWithQuery = search ? `${pathname}?${search}` : pathname;
  const { drafts } = useDrafts();
  const [confirming, setConfirming] = useState<Target | null>(null);
  const links = useRef<Partial<Record<Target, HTMLAnchorElement | null>>>({});
  // The link whose switch was cancelled gets the focus back once the question closes.
  const refocus = useRef<Target | null>(null);

  useEffect(() => {
    if (confirming === null && refocus.current !== null) {
      links.current[refocus.current]?.focus();
      refocus.current = null;
    }
  }, [confirming]);

  function cancel() {
    refocus.current = confirming;
    setConfirming(null);
  }

  return (
    <nav aria-label={t("label")}>
      {routing.locales.map((target) => (
        <Link
          key={target}
          ref={(element: HTMLAnchorElement | null) => {
            links.current[target] = element;
          }}
          href={hrefWithQuery}
          locale={target}
          aria-current={target === locale ? "true" : undefined}
          onClick={(event) => {
            if (target !== locale && drafts.length > 0) {
              event.preventDefault();
              setConfirming(target);
            }
          }}
        >
          {t(target)}
        </Link>
      ))}
      {confirming !== null && (
        <InlineConfirm
          className="language-confirm"
          text={t("switchWarning", { count: drafts.length })}
          confirmLabel={t("switchAnyway")}
          onConfirm={() => router.push(hrefWithQuery, { locale: confirming })}
          onCancel={cancel}
        />
      )}
    </nav>
  );
}
