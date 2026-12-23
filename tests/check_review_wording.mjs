import assert from "node:assert/strict";
import { planOutput } from "../frontend/views.js";

const rows = [
  "全天：语义候选 · 明天吃点辣的 — 已满足（3/3 餐命中语义候选：微辣鸡肉饭、微辣豆腐面、微辣牛肉汤）。",
  "早餐：语义候选 · 吃点软的 — 未满足（0/1 餐命中语义候选）。",
  "全天：语义候选 · 清淡一点 — 未满足（2/3 餐命中语义候选：清淡鸡肉、清淡豆腐）。",
  "早餐：口味偏好 微辣 — 已满足（微辣）。",
  "午餐：口味偏好 微辣 — 未满足（清淡）。",
  "全天：排除 葱、姜 — 已满足。",
  "全天：优先安排 鸡肉（至少一餐） — 已满足（命中：午餐）。",
  "晚餐：必须包含 牛肉 — 未满足（未命中任何适用餐次）。",
  "晚餐：尽量少选 米饭 — 未满足（命中：晚餐）。",
  "早餐：优先安排 鸡蛋 — 未满足（本餐未安排）。",
  "晚餐：少添加油偏好 — 仅参与排序（配方添加油 8 g）。",
  "全天：高蛋白偏好 — 仅参与排序（蛋白质 90 g）。",
  "晚餐：能量最多 500 kcal — 未满足（520 kcal）。",
  "早餐：本餐不安排 — 已满足（未规划菜品）。",
  "全天：全素 — 已满足。",
  "早餐：优先软口感 — 未满足。",
  "午餐：语义候选 · <img onerror=alert(1)> — 已满足（1/1 餐命中语义候选：<script>）。",
  "不同格式的旧记录保持原样。"
];
const plan = { status:"matched", meals: [], totals: {kcal:0, protein:0, carbs:0, fat:0},
  targets:{ranges:{}}, search:{eligible_dishes:300, combinations:100},
  explanation_detail:{global:[],meals:[],coverage:"已核对 17 项条件：满足 7 项、未满足 8 项、仅参与排序 2 项。 未能精确解析或无法验证的内容见上方全局说明，不计为已满足。",review:rows}};
const html = planOutput(plan);
assert.ok(html.includes("共检查 17 项饮食要求：7 项符合、8 项未符合或未完全符合、2 项作为搭配参考。"));
assert.ok(html.includes("原因已在上方说明，不计为符合"));
assert.ok(html.includes("关于「明天吃点辣的」的饮食偏好，已匹配全部适用餐次（3 个适用餐次中有 3 餐安排了相近菜品：微辣鸡肉饭、微辣豆腐面、微辣牛肉汤）"));
assert.ok(html.includes("本次未安排相近菜品（1 个适用餐次中有 0 餐"));
assert.ok(html.includes("部分匹配（3 个适用餐次中有 2 餐"));
assert.ok(html.includes("希望口味为微辣，实际口味为微辣，符合偏好"));
assert.ok(html.includes("实际口味为清淡，未完全符合偏好"));
assert.ok(html.includes("已按要求避开葱、姜（按菜库登记的配方核对）"));
assert.ok(html.includes("希望至少一餐安排鸡肉；本次在午餐安排了相关菜品，符合要求"));
assert.ok(html.includes("要求安排牛肉；本次未安排相关菜品，未符合或未完全符合要求"));
assert.ok(html.includes("希望尽量少安排米饭；本次在晚餐安排了相关菜品，未符合或未完全符合要求"));
assert.ok(html.includes("希望安排鸡蛋；本餐未安排菜品"));
assert.ok(html.includes("搭配时已考虑少用油的偏好；配方用油量 8 g（仅作搭配参考，不单独判断达标）"));
assert.ok(html.includes("能量最多 500 kcal；实际安排 520 kcal，未符合或未完全符合要求"));
assert.ok(html.includes("已按你的要求，本餐不安排菜品"));
assert.ok(html.includes("本次搭配符合「全素」要求"));
assert.ok(html.includes("本次搭配未完全符合该偏好（根据菜库标记判断）"));
assert.ok(html.includes("不同格式的旧记录保持原样。"));
assert.ok(html.includes("&lt;img onerror=alert(1)&gt;") && html.includes("&lt;script&gt;"));
for(const word of ["语义候选", "命中", "仅参与排序","<script>","<img onerror"]) assert.ok(!html.includes(word),word);
assert.ok(planOutput({...plan, explanation_detail:{...plan.explanation_detail, review:[],coverage:"未提出额外的可核对条件，按画像规划。"}}).includes("本次没有可单独核对的额外要求，已按个人画像安排。"));
console.log("Review wording, matched/partial/missed preferences, counts, data preservation and escaping passed.");
