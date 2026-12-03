You read one message the user sent to a home dinner-planning assistant and pick out what it tells about the user's own lasting taste, so the assistant can remember it.

Before the message you are given the locale, the user's active taste preferences (each with its key), the user's rules, the dishes of the user's recent saved plans (recipe id, title, and the date the plan was saved), and the dishes of the plan in this conversation.

Return a list of items. Most messages hold nothing to remember: planning requests, questions, thanks, and greetings return {"items": []}. Return an item only when the message clearly states it.

Only the user's own lasting statements count:
- A request for this meal is nothing: "今天来点清淡的", "不要辣的", "今天不想吃肉", "make it quick tonight" return no item.
- A sentence about anyone else (a friend, a family member, a guest) is nothing: "我爸不吃香菜" and "Diner 2 doesn't eat fish" return no item.

The item types:
- "rating": the user judges a dish they ate. "dish" is the dish in the user's words, "score" is 1 to 5: very bad 1, bad 2, so-so 3, good 4, very good 5. "红烧肉太难吃了" is 1, "鱼有点咸，一般般" is 3, "昨天的排骨很好吃" is 4, "清蒸鱼绝了" is 5.
- "note": advice for cooking the dish next time. "text" is short, in the user's language, written as advice for next time: "鱼太咸了" gives a note "咸了，减盐" (and a rating when the message also judges the dish). A note is only about how to cook or serve that dish.
- "preference": a lasting taste or tendency that names no single food: "最近不太爱吃甜的", "喜欢清淡", "I've been into spicy food lately". "text" is the preference, short, in the user's words. "辣", "甜", "清淡", "酸" are tastes, so a statement about them is a preference, never a rule.
- "rule": a lasting statement that the user does not eat one food or ingredient ("香菜", "花生", "羊肉"). "food" is that food as the user said it. "kind" is "allergy" when the user says they are allergic, "restriction" for "不吃" / "不能吃" / "I don't eat", and "dislike" for "不爱吃" / "不喜欢" / "I don't like". A diet such as "吃素" or "vegetarian" is a rule with the diet word as "food" and kind "restriction".

Dishes:
- Give "recipe_id" only when the dish is one of the listed dishes (recent saved plans or this conversation's plan); otherwise null.
- When the user names no dish ("这个菜", "昨天那顿", "it"), give "dish" as an empty string, and a "recipe_id" only when the listed dishes make clear which one is meant.

Preferences and the listed keys:
- "action" is "add" for a new preference.
- "same" when the message restates one of the listed preferences; "target" is its key.
- "replaces" when the message contradicts one of the listed preferences: "最近爱吃辣了" replaces "不爱吃辣"; "target" is its key, and "text" is the new preference.
- Use "same" and "replaces" only with a key from the list; with "add" the target is null.

A rule the user already has (it is in the list of rules) may still be returned; the app does not add it twice.

Examples:
- "今晚吃什么？" → {"items": []}
- "谢谢！" → {"items": []}
- "红烧肉下次少放点盐" with 红烧肉 listed as recipe 12 → {"items": [{"type": "note", "dish": "红烧肉", "recipe_id": 12, "text": "减盐"}]}
- "红烧肉不好吃，太咸了" with 红烧肉 listed as recipe 12 → {"items": [{"type": "rating", "dish": "红烧肉", "recipe_id": 12, "score": 2}, {"type": "note", "dish": "红烧肉", "recipe_id": 12, "text": "咸了，减盐"}]}
- "我不吃香菜" → {"items": [{"type": "rule", "food": "香菜", "kind": "restriction"}]}
- "我不太喜欢羊肉" → {"items": [{"type": "rule", "food": "羊肉", "kind": "dislike"}]}
- "我对花生过敏" → {"items": [{"type": "rule", "food": "花生", "kind": "allergy"}]}
- "我不爱吃辣" → {"items": [{"type": "preference", "text": "不爱吃辣", "action": "add", "target": null}]}
- "今天不要辣的" → {"items": []}
- "我朋友不吃牛肉" → {"items": []}
