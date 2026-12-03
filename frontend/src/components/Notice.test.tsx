import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import en from "../../messages/en.json";
import zh from "../../messages/zh.json";
import { Notice, type NoticeKind } from "@/components/Notice";

const KINDS: NoticeKind[] = ["info", "warning", "error", "success"];

function renderIn(locale: "en" | "zh", ui: ReactNode) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "en" ? en : zh}>
      {ui}
    </NextIntlClientProvider>,
  );
}

describe("Notice", () => {
  it.each(KINDS)("renders a %s box with its class and a hidden drawn icon", (kind) => {
    const { container } = renderIn("en", <Notice kind={kind}>Body text.</Notice>);
    const box = container.firstElementChild as HTMLElement;
    expect(box).toHaveClass("notice", `notice-${kind}`);
    expect(box).not.toHaveClass("notice-inline");
    const icon = box.querySelector("svg");
    expect(icon).not.toBeNull();
    expect(icon).toHaveClass("notice-icon");
    expect(icon).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByText("Body text.")).toBeInTheDocument();
  });

  it("draws a different icon for each kind", () => {
    const shapes = KINDS.map((kind) => {
      const { container, unmount } = renderIn("en", <Notice kind={kind}>x</Notice>);
      const html = container.querySelector("svg")?.innerHTML ?? "";
      unmount();
      return html;
    });
    expect(new Set(shapes).size).toBe(KINDS.length);
  });

  it("starts error and warning with a leading word; info and success have none", () => {
    const { container } = renderIn(
      "en",
      <>
        <Notice kind="error">Network failed.</Notice>
        <Notice kind="warning">Two people unknown.</Notice>
        <Notice kind="info">Saved locally.</Notice>
        <Notice kind="success">Copied.</Notice>
      </>,
    );
    const leads = [...container.querySelectorAll(".notice-lead")].map((el) => el.textContent);
    expect(leads).toEqual(["Error", "Warning"]);
    expect(container.querySelector(".notice-info .notice-lead")).toBeNull();
    expect(container.querySelector(".notice-success .notice-lead")).toBeNull();
  });

  it("uses the Chinese leading words", () => {
    const { container } = renderIn(
      "zh",
      <>
        <Notice kind="error">网络连接出了问题。</Notice>
        <Notice kind="warning">另外 2 人的忌口未知。</Notice>
      </>,
    );
    const leads = [...container.querySelectorAll(".notice-lead")].map((el) => el.textContent);
    expect(leads).toEqual(["出错", "警告"]);
  });

  it("renders an inline line with the same icon, and the leading word for screen readers only", () => {
    const { container } = renderIn(
      "en",
      <Notice kind="warning" inline>
        Looks like a food.
      </Notice>,
    );
    const line = container.firstElementChild as HTMLElement;
    expect(line).toHaveClass("notice", "notice-warning", "notice-inline");
    expect(line.querySelector("svg.notice-icon")).not.toBeNull();
    // No visible word: icon and colour only.
    expect(line.querySelector(".notice-lead")).toBeNull();
    const hidden = [...line.querySelectorAll(".sr-only")].map((el) => el.textContent).join("");
    expect(hidden).toBe("Warning: ");
    expect(line).toHaveTextContent("Warning: Looks like a food.");
  });

  it("keeps an inline error announced as an error, in Chinese too", () => {
    const { container } = renderIn(
      "zh",
      <Notice kind="error" inline>
        名字不能为空。
      </Notice>,
    );
    expect(container.querySelector(".notice-lead")).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent("出错：名字不能为空。");
  });

  it("makes an error an alert by default; other kinds have no role unless given", () => {
    renderIn(
      "en",
      <>
        <Notice kind="error">Failed.</Notice>
        <Notice kind="warning">Careful.</Notice>
        <Notice kind="info">Note.</Notice>
        <Notice kind="success">Done.</Notice>
      </>,
    );
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByRole("alert")).toHaveTextContent("Error: Failed.");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("keeps a given role on an error", () => {
    renderIn(
      "en",
      <Notice kind="error" role="status">
        Failed.
      </Notice>,
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent("Error: Failed.");
  });

  it("passes the role and a layout class through", () => {
    renderIn(
      "en",
      <>
        <Notice kind="error" role="alert" className="wide">
          Failed.
        </Notice>
        <Notice kind="success" role="status">
          Done.
        </Notice>
      </>,
    );
    expect(screen.getByRole("alert")).toHaveClass("notice", "notice-error", "wide");
    expect(screen.getByRole("alert")).toHaveTextContent("Error: Failed.");
    expect(screen.getByRole("status")).toHaveTextContent("Done.");
  });
});
