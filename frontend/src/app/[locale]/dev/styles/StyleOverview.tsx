import { useTranslations } from "next-intl";

import { Notice, type NoticeKind } from "@/components/Notice";

const FONT_SIZES = ["--fs-xs", "--fs-sm", "--fs-md", "--fs-lg", "--fs-xl"];
const SPACING = ["--sp-1", "--sp-2", "--sp-3", "--sp-4", "--sp-5"];
const RADII = ["--radius-control", "--radius-notice", "--radius-card"];
const HEIGHTS = ["--control-height", "--control-height-small"];
const SHADOWS = ["--shadow-popover"];
const COLOURS = [
  "--background",
  "--foreground",
  "--card",
  "--border",
  "--control-border",
  "--muted",
  "--accent",
  "--accent-text",
  "--control",
  "--info",
  "--warning",
  "--danger",
  "--success",
  "--danger-text",
  "--warning-text",
  "--danger-legacy",
  "--bubble-user",
  "--backdrop",
  "--switch-knob",
];
const BUTTONS = [
  { label: "secondary", className: "btn" },
  { label: "primary", className: "btn btn-primary" },
  { label: "text", className: "btn btn-text" },
  { label: "danger", className: "btn btn-danger" },
  { label: "dangerText", className: "btn btn-danger-text" },
  { label: "remove", className: "btn btn-remove" },
] as const;
const KINDS: NoticeKind[] = ["info", "warning", "error", "success"];
const NOTICE_TEXT = {
  info: "noticeInfo",
  warning: "noticeWarning",
  error: "noticeError",
  success: "noticeSuccess",
} as const;

/** The style overview page's content, drawn with the app's own CSS. */
export function StyleOverview() {
  const t = useTranslations("devStyles");

  const notices = KINDS.map((kind) => (
    <Notice key={kind} kind={kind}>
      {t(NOTICE_TEXT[kind])}
    </Notice>
  ));

  return (
    <div className="style-overview">
      <header>
        <h1>{t("title")}</h1>
        <p className="hint">{t("intro")}</p>
      </header>

      <section className="style-section">
        <h2>{t("typeScale")}</h2>
        {FONT_SIZES.map((name) => (
          <div key={name} className="style-row">
            <code>{name}</code>
            <span style={{ fontSize: `var(${name})` }}>{t("sample")}</span>
          </div>
        ))}
      </section>

      <section className="style-section">
        <h2>{t("spacing")}</h2>
        {SPACING.map((name) => (
          <div key={name} className="style-row">
            <code>{name}</code>
            <span className="style-bar" style={{ width: `var(${name})` }} />
          </div>
        ))}
      </section>

      <section className="style-section">
        <h2>{t("radius")}</h2>
        <div className="style-row">
          {RADII.map((name) => (
            <div key={name} className="style-tile">
              <span className="style-box" style={{ borderRadius: `var(${name})` }} />
              <code>{name}</code>
            </div>
          ))}
          {HEIGHTS.map((name) => (
            <div key={name} className="style-tile">
              <span className="style-box" style={{ height: `var(${name})` }} />
              <code>{name}</code>
            </div>
          ))}
          {SHADOWS.map((name) => (
            <div key={name} className="style-tile">
              <span className="style-box" style={{ boxShadow: `var(${name})` }} />
              <code>{name}</code>
            </div>
          ))}
        </div>
      </section>

      <section className="style-section">
        <h2>{t("colours")}</h2>
        <div className="style-row">
          {COLOURS.map((name) => (
            <div key={name} className="style-tile">
              <span className="style-swatch" style={{ background: `var(${name})` }} />
              <code>{name}</code>
            </div>
          ))}
        </div>
      </section>

      <section className="style-section">
        <h2>{t("buttons")}</h2>
        {[false, true].map((small) => (
          <div key={String(small)} className="style-group">
            <h3>{small ? t("small") : t("normal")}</h3>
            {[false, true].map((disabled) => (
              <div key={String(disabled)} className="style-row">
                {BUTTONS.map(({ label, className }) => (
                  <button
                    key={label}
                    type="button"
                    className={small ? `${className} btn-small` : className}
                    disabled={disabled}
                  >
                    {disabled ? `${t(label)} · ${t("disabled")}` : t(label)}
                  </button>
                ))}
              </div>
            ))}
          </div>
        ))}
      </section>

      <section className="style-section">
        <h2>{t("inputs")}</h2>
        <div className="style-fields">
          <label className="ui-field">
            {t("inputLabel")}
            <input className="ui-input" placeholder={t("inputPlaceholder")} />
            <span className="ui-field-hint">{t("inputHint")}</span>
          </label>
          <label className="ui-field">
            {t("selectLabel")}
            <select className="ui-input" defaultValue="vegetables">
              <option value="vegetables">{t("optionVegetables")}</option>
              <option value="meat">{t("optionMeat")}</option>
            </select>
          </label>
          <label className="ui-field">
            {t("disabledLabel")}
            <input className="ui-input" disabled placeholder={t("inputPlaceholder")} />
          </label>
          <label className="ui-field">
            {t("textareaLabel")}
            <textarea className="ui-input" rows={3} />
          </label>
        </div>
      </section>

      <section className="style-section">
        <h2>{t("notices")}</h2>
        <h3>{t("onPage")}</h3>
        <div className="style-stack">{notices}</div>
        <h3>{t("inCard")}</h3>
        <div className="ui-card">
          <h3>{t("cardTitle")}</h3>
          {notices}
        </div>
        <h3>{t("inline")}</h3>
        <div className="style-stack">
          <Notice kind="error" inline role="alert">
            {t("fieldError")}
          </Notice>
          <Notice kind="warning" inline role="status">
            {t("personWarning")}
          </Notice>
        </div>
      </section>

      <section className="style-section">
        <h2>{t("card")}</h2>
        <div className="ui-card">
          <h3>{t("cardTitle")}</h3>
          <p>{t("cardText")}</p>
          <div className="style-row">
            <button type="button" className="btn btn-primary">
              {t("primary")}
            </button>
            <button type="button" className="btn">
              {t("secondary")}
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
