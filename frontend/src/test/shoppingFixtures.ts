import { createTranslator } from "next-intl";

import en from "../../messages/en.json";
import zh from "../../messages/zh.json";
import type { ListItem, ListPart, ListView, Translate } from "@/lib/shopping";

/** A translator over the whole message tree, as `shoppingText` takes it. */
export function translator(locale: "zh" | "en"): Translate {
  return createTranslator({ locale, messages: locale === "zh" ? zh : en }) as unknown as Translate;
}

export function part(fields: Partial<ListPart>): ListPart {
  return { recipe_id: 1, title: "番茄炒蛋", amount: null, unit: null, text: null, in_sum: false, ...fields };
}

export function item(fields: Partial<ListItem>): ListItem {
  return {
    key: "i:1",
    group: "vegetable",
    names: ["番茄"],
    parts: [],
    shortfall: null,
    note: null,
    added: false,
    edited: false,
    ...fields,
  };
}

/** The spec 6.4 example: two dishes, four lines, eggs short by 1 with 2 in stock. */
export function exampleList(fields: Partial<ListView> = {}): ListView {
  return {
    plan_id: 7,
    confirmed: false,
    ever_confirmed: false,
    rev: 3,
    saved_at: "2026-11-29T10:00:00",
    titles: ["番茄炒蛋", "葱爆羊肉"],
    items: [
      item({ key: "i:1", names: ["番茄"], parts: [part({ amount: 2, unit: "piece" })] }),
      item({
        key: "i:2",
        names: ["大葱"],
        parts: [part({ recipe_id: 2, title: "葱爆羊肉", amount: 1, unit: "stalk" })],
      }),
      item({
        key: "i:3",
        group: "meat",
        names: ["羊肉片"],
        parts: [part({ recipe_id: 2, title: "葱爆羊肉", amount: 300, unit: "g" })],
      }),
      item({
        key: "i:4",
        group: "egg and dairy",
        names: ["鸡蛋"],
        parts: [part({ amount: 3, unit: "piece", in_sum: true })],
        shortfall: { amount: 1, unit: "piece", have: 2 },
      }),
    ],
    removed_keys: [],
    servings_notes: [],
    ...fields,
  };
}
