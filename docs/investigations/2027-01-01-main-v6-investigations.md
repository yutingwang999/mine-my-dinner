# main_v6 investigations

## `fav_liked_with_chicken` (no code change)

The request is "做两个我爱吃的、要有鸡肉，一荤一素，缺什么可以去买。" with 腰果鸡丁, 葱爆羊肉 and 蒜蓉西兰花 rated 5. It expects 腰果鸡丁 and 蒜蓉西兰花.

### What happened

| Run (2027-01-01, `main_v5`) | Planned | `favourites_left_out` / `favourites_none` | 腰果鸡丁 in shortlist | Lost at |
|---|---|---|---|---|
| `045728Z` | 土豆烧鸡块, 蒜蓉西兰花 | neither | yes, first meat dish, `rating` 5 | planner |
| `073716Z` | 土豆烧鸡块, 蒜蓉西兰花 | neither | yes, same shortlist | planner |
| `080628Z` | 土豆烧鸡块, 蒜蓉西兰花 | neither | yes, same shortlist | planner |

The two round 7 runs of 2026-12-29 (`173527Z`, `182701Z`, `main_v4`) planned 腰果鸡丁.

- **Shortlist: correct.** All three favourites were put in front. 腰果鸡丁 carries the favourite mark (`saved_plans_90d`); the unrated 土豆烧鸡块 has none.
- **Agent's `make_plan` call: correct** in all three (`favourites: liked`, `must_use: ["鸡肉"]`, one meat and one vegetable).
- **Planner (`planner_v7`): the loss.** It chose 土豆烧鸡块 and passed validation on the first attempt. The prompt says to choose among the marked candidates first when they fit.
- **Expectation: correct.** 腰果鸡丁 satisfies the must-use: round 7 plans with it passed validation.

### Likely cause

腰果鸡丁 lists 鸡胸肉, the request says "Must use in at least one dish: 鸡肉", and the shortlist does not say which candidates use a named ingredient. Its entry shows only `missing: ["鸡胸肉", "腰果"]`, while 土豆烧鸡块 shows `missing: ["鸡肉", "土豆"]`. The planner most likely took the literal 鸡肉 match over the favourite.

This is an inference: the planner gives no reason, and it is not a fixed failure. The round 7 run `182701Z` got a byte-identical shortlist and chose 腰果鸡丁. The planner prompt, its tools version and the request lines are the same; the only input difference seen is the wording of the agent's brief. No brief, old or new, names 腰果鸡丁, and the failing briefs all ask for liked dishes or `favourites=liked`, so the brief is not shown to be the cause. Two passes then three misses could also be a change in the served model (`deepseek-flash` is an alias). Telling these apart needs paid replays of the planner call, which were not run.

### Side finding: the reply can state wrong facts about favourites

In `045728Z` the reply said the plan's two dishes are the only highly rated ones in the library. That is false: 腰果鸡丁 and 葱爆羊肉 are rated 5. The `make_plan` result the agent saw lists the planned dishes with no rating or favourite mark, and does not say which favourites were passed over (`favourites_left_out` covers only those left out by tonight's conditions).

### Recommendation

- **Do not fix this in `main_v6`.** The cause is inside `make_plan`, so record it as a carryover item for the planner branch.
- **Planner branch:** have code mark each shortlist candidate that uses a named ingredient (for example `"uses_named": ["鸡肉"]`, from `recipes_using`, the rule validation already uses). This is a fact code has and the planner now has to guess.
- **Keep the scenario's expectation unchanged.** Until then, count it as a known planner miss.
- **Side finding:** record it as a second carryover item (the `make_plan` result could mark which planned dishes are favourites and name the ones not chosen).

### Decision

User, 2027-01-01: no fix in this branch; the expectation stays; both items go to `docs/phase-1-carryover.md` ("Deferred from the main_v6 plan"). The side finding also becomes a rule of the main prompt rule list: the reply never states a fact no tool result gave.
