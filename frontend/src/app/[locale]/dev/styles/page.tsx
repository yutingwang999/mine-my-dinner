import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { StyleOverview } from "./StyleOverview";

type Props = {
  params: Promise<{ locale: string }>;
};

/** Every shared style in the current theme; development only, a 404 in production. */
export default async function StylesPage({ params }: Props) {
  if (process.env.NODE_ENV === "production") {
    notFound();
  }
  const { locale } = await params;
  setRequestLocale(locale);
  return <StyleOverview />;
}
