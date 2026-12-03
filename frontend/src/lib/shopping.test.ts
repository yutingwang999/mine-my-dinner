import { describe, expect, it } from "vitest";

import { lineDetail, shoppingText } from "@/lib/shopping";
import { exampleList, item, part, translator } from "@/test/shoppingFixtures";

const tZh = translator("zh");
const tEn = translator("en");

describe("shoppingText", () => {
  it("builds the example text", () => {
    expect(shoppingText(exampleList(), tZh, "zh")).toBe(
      [
        "购物清单 · 11月29日（番茄炒蛋、葱爆羊肉）",
        "",
        "蔬菜",
        "- 番茄（番茄炒蛋：2 个）",
        "- 大葱（葱爆羊肉：1 根）",
        "肉",
        "- 羊肉片（葱爆羊肉：300 克）",
        "蛋奶",
        "- 鸡蛋 还差 1 个（番茄炒蛋：3 个，库存 2 个）",
      ].join("\n"),
    );
  });

  it("builds the English version", () => {
    expect(shoppingText(exampleList(), tEn, "en")).toBe(
      [
        "Shopping list · Nov 29 (番茄炒蛋, 葱爆羊肉)",
        "",
        "Vegetables",
        "- 番茄 (番茄炒蛋: 2 pieces)",
        "- 大葱 (葱爆羊肉: 1 stalk)",
        "Meat",
        "- 羊肉片 (葱爆羊肉: 300 g)",
        "Eggs and dairy",
        "- 鸡蛋 1 piece more (番茄炒蛋: 3 pieces, have 2 pieces)",
      ].join("\n"),
    );
  });

  it("reads an either line as A 或 B", () => {
    const list = exampleList({ items: [item({ names: ["葱", "洋葱"] })] });
    expect(shoppingText(list, tZh, "zh")).toContain("- 葱 或 洋葱");
    expect(shoppingText(list, tEn, "en")).toContain("- 葱 or 洋葱");
  });

  it("lets a note replace the computed amount and keeps the parts", () => {
    const list = exampleList({
      items: [
        item({
          group: "egg and dairy",
          names: ["鸡蛋"],
          parts: [part({ amount: 3, unit: "piece", in_sum: true })],
          shortfall: { amount: 1, unit: "piece", have: 2 },
          note: "一盒",
          edited: true,
        }),
      ],
    });
    expect(shoppingText(list, tZh, "zh")).toContain("- 鸡蛋 一盒（番茄炒蛋：3 个，库存 2 个）");
  });

  it("shows a household measure by its text, and a part with no amount by its dish", () => {
    const list = exampleList({
      items: [item({ group: "staple food", names: ["面粉"], parts: [part({ text: "1大碗" }), part({ title: "葱花蛋" })] })],
    });
    expect(shoppingText(list, tZh, "zh")).toContain("- 面粉（番茄炒蛋：1大碗，葱花蛋）");
  });

  it("shows only the dish title when a part's text just repeats the name", () => {
    const list = exampleList({
      items: [
        item({
          group: "seasoning",
          names: ["味素"],
          parts: [part({ title: "丸子汤", text: "味素" }), part({ title: "炒饭", text: " 味素 " })],
        }),
        item({ key: "i:2", group: "seasoning", names: ["Salt"], parts: [part({ title: "汤", text: "salt" })] }),
      ],
    });
    expect(lineDetail(tZh, list.items[0])).toBe("丸子汤，炒饭");
    expect(lineDetail(tZh, list.items[1])).toBe("汤");
    const text = shoppingText(list, tZh, "zh");
    expect(text).toContain("- 味素（丸子汤，炒饭）");
    expect(text).not.toContain("丸子汤：味素");
    expect(text).toContain("- Salt（汤）");
  });

  it("leaves out empty groups and adds servings notes last", () => {
    const list = exampleList({
      items: [item({ group: "unrecognized", names: ["神秘酱"], added: true })],
      servings_notes: [{ recipe_id: 1, title: "番茄炒蛋", servings: 2, headcount: 4 }],
    });
    const text = shoppingText(list, tZh, "zh");
    expect(text).toBe(
      [
        "购物清单 · 11月29日（番茄炒蛋、葱爆羊肉）",
        "",
        "未识别",
        "- 神秘酱",
        "",
        "番茄炒蛋的菜谱是 2 人份，这顿 4 人吃。",
      ].join("\n"),
    );
  });

  it("keeps parts outside the shortfall sum apart from it", () => {
    const list = exampleList({
      items: [
        item({
          group: "meat",
          names: ["五花肉"],
          parts: [
            part({ title: "红烧肉", amount: 200, unit: "g", in_sum: true }),
            part({ title: "肉包", amount: 2, unit: "piece" }),
          ],
          shortfall: { amount: 100, unit: "g", have: 100 },
        }),
      ],
    });
    expect(shoppingText(list, tZh, "zh")).toContain("- 五花肉 还差 100 克（红烧肉：200 克，库存 100 克；另外 肉包：2 个）");
    expect(shoppingText(list, tEn, "en")).toContain("- 五花肉 100 g more (红烧肉: 200 g, have 100 g; also 肉包: 2 pieces)");
  });
});

describe("English units", () => {
  const amounts = (parts: ReturnType<typeof part>[]) => lineDetail(tEn, item({ names: ["x"], parts }));

  it("follow the count; abbreviations stay as they are", () => {
    expect(amounts([part({ amount: 1, unit: "piece" })])).toBe("番茄炒蛋: 1 piece");
    expect(amounts([part({ amount: 2, unit: "piece" })])).toBe("番茄炒蛋: 2 pieces");
    expect(amounts([part({ amount: 2, unit: "stalk" })])).toBe("番茄炒蛋: 2 stalks");
    expect(amounts([part({ amount: 1, unit: "tablespoon" })])).toBe("番茄炒蛋: 1 tbsp");
    expect(amounts([part({ amount: 2, unit: "tablespoon" })])).toBe("番茄炒蛋: 2 tbsp");
    expect(amounts([part({ amount: 2, unit: "spoon" })])).toBe("番茄炒蛋: 2 spoons");
    expect(amounts([part({ amount: 1.5, unit: "piece" })])).toBe("番茄炒蛋: 1.5 pieces");
    expect(amounts([part({ amount: 200, unit: "g" })])).toBe("番茄炒蛋: 200 g");
  });

  it("leave Chinese unchanged", () => {
    expect(lineDetail(tZh, item({ names: ["x"], parts: [part({ amount: 2, unit: "piece" })] }))).toBe("番茄炒蛋：2 个");
  });
});
