import { useTranslations } from "next-intl";

import { Notice } from "@/components/Notice";

/** Fixed text, never model output. It has no close control on purpose. */
export function AllergenNotice() {
  const t = useTranslations("chat");
  return (
    <Notice kind="warning" inline role="note" className="allergen-notice">
      {t("allergenNotice")}
    </Notice>
  );
}
