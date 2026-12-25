export const $ = (selector, node = document) => node.querySelector(selector);
export const MEALS = { breakfast: "早餐", lunch: "午餐", dinner: "晚餐" };
export const ROLES = { member: "普通用户", dish_admin: "菜品管理员", user_admin: "用户管理员" };
export const GOALS = { maintain: "维持体重", lose: "减脂", gain: "增重" };
export const ACTIVITY = { low: "久坐", light: "轻度活动", moderate: "中度活动", high: "高活动量" };
export const FLAVORS = { 清淡: "清淡", 家常: "家常", 微辣: "微辣" };
export const NUTRIENTS = { kcal: ["能量", "kcal"], protein: ["蛋白质", "g"], carbs: ["碳水", "g"], fat: ["脂肪", "g"] };
export const escape = (value = "") => String(value).replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const num = (n) => Number(n).toLocaleString("zh-CN", { maximumFractionDigits: 1 });
const imageUrl = (value) => /^\/images\/dish-[0-9]+\.jpg$/.test(value || "") ? escape(value) : "";
export const options = (object, current) => Object.entries(object).map(([value, name]) =>
  `<option value="${escape(value)}" ${String(current) === value ? "selected" : ""}>${escape(name)}</option>`).join("");
const empty = (title, subtitle) => `<div class="empty"><h3>${title}</h3><p>${subtitle}</p></div>`;
const head = (title, description, extra = "") => `<div class="pagehead"><div><h1>${title}</h1><p>${description}</p></div>${extra}</div>`;
const error = '<p class="error" role="alert"></p>';

export const hero = (signedIn = true) => `<section class="hero"><div class="hero-copy">
    <div class="eyebrow">${signedIn ? "MEAL PLANNING" : "SHIXU · MEAL PLANNER"}</div>
    <h1>${signedIn ? "安排适合你的一日三餐" : "给下一餐一个好计划"}</h1>
    <p>结合你的营养目标、忌口和近期餐桌记录，给出一份能看懂、能记录的饮食方案。</p>
  </div><img src="/plate.svg" alt=""></section>`;

export function loginView(register = false, username = "") {
  return `<section class="auth-shell">
    <div class="auth-art"><div class="auth-art-copy"><h1>好好吃饭，<br>从这一餐开始。</h1><p>规划每一餐，记录真实摄入。</p></div><img src="/plate.svg" alt=""></div>
    <div class="auth-panel"><div class="auth-panel-inner">
      <h2>${register ? "创建账号" : "登录工作台"}</h2>
      <p class="caption">${register ? "注册后即可填写个人画像，开始饮食规划。" : "欢迎回来，继续你的饮食记录。"}</p>
      <form id="${register ? "register" : "login"}" class="auth-form">
        <label class="field">账号<input name="username" placeholder="请输入账号" value="${escape(username)}" autocomplete="username" maxlength="40" required></label>
        ${register ? '<label class="field">称呼<input name="display_name" placeholder="请输入称呼" autocomplete="nickname" maxlength="48" required></label>' : ""}
        <label class="field">密码<input name="password" type="password" placeholder="${register ? "至少 8 位字符" : "请输入密码"}" autocomplete="${register ? "new-password" : "current-password"}" ${register ? 'minlength="8"' : ""} maxlength="128" required></label>
        ${register ? '<label class="field">确认密码<input name="confirm_password" type="password" autocomplete="new-password" placeholder="再次输入密码" minlength="8" maxlength="128" required></label>' : ""}
        ${error}<button class="button primary auth-submit" type="submit">${register ? "注册并登录" : "登录"}</button>
      </form>
      <p class="auth-switch">${register ? '已有账号？ <a href="#login">返回登录</a>' : '还没有账号？ <a href="#register">立即注册</a>'}</p>
    </div></div>
  </section>`;
}

const exclusions = (ingredients, selected = []) => `<details>
  <summary>从食材库选择忌口 <span class="caption" data-count>${selected.length ? `· ${selected.length} 项` : ""}</span></summary>
  <div class="options">${ingredients.map(({id, name}) => `<label class="choice">
    <input type="checkbox" name="exclude" value="${id}" ${selected.includes(id) ? "checked" : ""}>${escape(name)}</label>`).join("")}
  </div></details>`;

function ranges(targets) {
  return `<dl class="ranges">${Object.values(targets.ranges).map((target) => `<div><dt>${target.label}</dt>
    <dd>${num(target.min)}–${num(target.max)} ${target.unit}</dd></div>`).join("")}</dl>`;
}

function metrics(totals, bands = null) {
  return `<div class="metrics">${Object.entries(NUTRIENTS).map(([key, [label, unit]]) => {
    const range = bands?.[key];
    const outside = range && (totals[key] < range.min || totals[key] > range.max);
    return `<div class="metric"><span>${label}</span><strong>${num(totals[key])}<small>${unit}</small></strong>
      ${range ? `<em class="${outside ? "warn" : ""}">${num(range.min)}–${num(range.max)}${outside ? " · 偏离" : ""}</em>` : ""}</div>`;
  }).join("")}</div>`;
}

const glyph = {
  breakfast: '<path d="M7 20h22c0 5-4.7 9-11 9s-11-4-11-9Zm7 12h8M13 14c-3-4 4-4 2-9m5 9c-3-4 4-4 2-9m4 9c-2-3 3-4 2-7"/>',
  lunch: '<circle cx="18" cy="18" r="12"/><circle cx="18" cy="18" r="8"/><path d="M16 21c-1-4 1-7 7-8 0 5-2 8-7 8Zm0 0-3 3"/>',
  dinner: '<path d="M28 23c-7 2-15-4-15-11 0-2 .5-4 1.5-5.5a12 12 0 1 0 13.5 16.5Z M25 8v7m-3.5-3.5h7"/>',
};
function visual(dish) {
  const src = imageUrl(dish.image_url);
  return `<div class="meal-visual" data-meal="${dish.meal}">${src ? `<button type="button" class="image-open" data-action="view-photo" data-photo-title="${escape(dish.name || "菜品图片")}" aria-label="查看${escape(dish.name || "菜品")}的图片"><img src="${src}" alt="${escape(dish.name || "菜品图片")}" loading="lazy"></button>` :
    `<svg viewBox="0 0 36 36" fill="none" stroke="currentColor" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${glyph[dish.meal]}</svg>`}</div>`;
}

export function traceView(trace) {
  if (trace.status === "pending") return "<p>规划过程正在同步，请稍后重新查看。</p>";
  const steps = {interpret_request: "解析需求", search_dishes: "检索相近菜品", review_recent_intake: "核对近期记录", calculate_targets: "计算营养目标",
    reuse_saved_intent: "沿用原饮食要求", lock_other_meals: "固定其他餐次", plan_meals: "筛选组合", review_plan: "复核结果", explain_plan: "生成说明"};
  const search = trace.search || {};
  const checks = (trace.review || []).map(r =>
    `<li><strong>${escape(r.scope)} · ${escape(r.rule)}</strong><br>${escape(r.actual)}${r.status === "met" ? "（已满足）" : r.status === "unmet" ? "（未满足）" : ""}</li>`);
  return `<p>${escape(trace.message || "按画像规划")}</p>
    <h3>执行步骤</h3><p>${(trace.tool_calls || []).map(s => escape(steps[s] || s)).join(" → ") || "未记录"}</p>
    ${search.eligible_dishes != null && search.combinations != null ?
      `<p class="caption">候选菜品 ${num(search.eligible_dishes)} 道，参与比较的组合 ${num(search.combinations)} 个。</p>` : ""}
    <h3>逐项复核</h3>${checks.length ? `<ul class="explanation">${checks.join("")}</ul>` : "<p>本次没有单独的复核项。</p>"}`;
}

// The stored review remains an auditable backend result. Present it in everyday
// Chinese, including saved plans generated before this wording update.
function friendlyCoverage(line = "") {
  return String(line)
    .replace(/^已核对 (\d+) 项条件：满足 (\d+) 项、未满足 (\d+) 项、仅参与排序 (\d+) 项。/,
      (_, total, met, unmet, ranked) =>
        `共检查 ${total} 项饮食要求：${met} 项符合、${unmet} 项未符合或未完全符合、${ranked} 项作为搭配参考。`)
    .replace("未提出额外的可核对条件，按画像规划。", "本次没有可单独核对的额外要求，已按个人画像安排。")
    .replace("未能精确解析或无法验证的内容见上方全局说明，不计为已满足。",
      "另有暂时无法准确理解或核对的要求，原因已在上方说明，不计为符合。");
}

function friendlyReviewLine(line) {
  // Only interpret the backend's known row format. The original result remains
  // available unchanged for all other formats.
  const parsed = /^(全天|早餐|午餐|晚餐)：([\s\S]*?) — (已满足|未满足|仅参与排序)(?:（([\s\S]*)）)?。$/.exec(line);
  if (!parsed) return line;
  const [, scope, rule, status, actual = ""] = parsed;
  const met = status === "已满足";
  const verdict = met ? "符合要求" : "未符合或未完全符合要求";
  const prefix = scope + "：";

  if (rule.startsWith("语义候选 · ")) {
    const wish = rule.slice("语义候选 · ".length);
    const counts = /^(\d+)\/(\d+) 餐命中语义候选(?:：([\s\S]*))?$/.exec(actual);
    if (counts) {
      const [, matched, total, names] = counts;
      const result = met ? "已匹配全部适用餐次" : Number(matched) ? "部分匹配" : "本次未安排相近菜品";
      return prefix + `关于「${wish}」的饮食偏好，${result}（${total} 个适用餐次中有 ${matched} 餐安排了相近菜品${names ? "：" + names : ""}）。`;
    }
    return prefix + `关于「${wish}」的饮食偏好，${met ? "已匹配" : "未完全匹配"}。`;
  }

  if (status === "仅参与排序") {
    const labels = {"高蛋白偏好":"高蛋白", "少碳水偏好":"少碳水", "低脂偏好":"低脂",
      "少添加油偏好":"少用油", "尽量少重复近期菜品":"减少近期重复菜品"};
    return prefix + `搭配时已考虑${labels[rule] || rule}的偏好${actual ? "；" + actual.replace("配方添加油", "配方用油量").replace("入选菜品", "所选菜品") : ""}（仅作搭配参考，不单独判断达标）。`;
  }

  if (rule.startsWith("排除 ")) {
    return prefix + `${met ? "已按要求避开" : "未能完全避开"}${rule.slice(3)}（按菜库登记的配方核对）。`;
  }
  if (rule.startsWith("口味偏好 ")) {
    return prefix + `希望口味为${rule.slice(5)}${actual ? "，实际口味为" + actual : ""}，${met ? "符合偏好" : "未完全符合偏好"}。`;
  }

  const food = /^(必须包含|优先安排|尽量少选) (.+?)(（至少一餐）)?$/.exec(rule);
  if (food) {
    const [, requirement, name, atLeastOne] = food;
    const wish = requirement === "必须包含" ? "要求" : requirement === "优先安排" ? "希望" : "希望尽量少安排";
    const target = (requirement === "尽量少选" ? "" : atLeastOne ? "至少一餐安排" : "安排") + name;
    const matched = actual.startsWith("命中：") ? actual.slice(3) : "";
    const fact = matched ? `本次在${matched}安排了相关菜品` :
      actual === "本餐未安排" ? "本餐未安排菜品" :
      actual === "未命中任何适用餐次" ? "本次未安排相关菜品" : actual;
    return prefix + wish + target + (fact ? "；" + fact : "") + "，" + verdict + "。";
  }

  if (rule === "本餐不安排" && met) return prefix + "已按你的要求，本餐不安排菜品。";
  if (rule === "全素" || rule === "蛋奶素" || rule === "不吃辣") {
    return prefix + `本次搭配${met ? "符合" : "未完全符合"}「${rule}」要求。`;
  }
  if (rule === "优先软口感") return prefix + `希望食物口感偏软，本次搭配${met ? "符合" : "未完全符合"}该偏好（根据菜库标记判断）。`;

  return prefix + `${rule}${actual ? "；实际安排 " + actual : ""}，${verdict}。`;
}

function planTargetSummary(targets, skipped) {
  if (targets.profile_energy_center == null) return "";
  const goalNames = {maintain: "维持体重", lose: "减脂", gain: "增肌／增重"};
  const source = targets.goal_source === "recent_intake" ? "结合近期饮食" : targets.goal_source === "request" ? "本次需求" : "个人画像";
  const explicitEnergy = targets.requested_ranges?.kcal || targets.preferred_ranges?.kcal;
  const portion = targets.portion_preference === "larger" && !explicitEnergy ? " · 份量偏充足" : "";
  return `<div class="plan-target-summary"><div><strong>本次规划目标</strong><span class="caption">${source} · ${goalNames[targets.goal] || ""}${portion}</span></div>
    <div class="plan-target-energy"><strong>${num(targets.energy_center)}</strong> kcal</div>
    ${targets.profile_energy_center !== targets.energy_center ? `<p class="caption">画像参考中心 ${num(targets.profile_energy_center)} kcal</p>` : ""}
    ${explicitEnergy ? '<p class="caption">已纳入本次明确填写的能量条件。</p>' : ""}
    ${targets.energy_goal_adjusted ? '<p class="caption">当前画像不适合降低能量目标，本次按维持目标安排。</p>' : ""}
    ${skipped.length ? '<p class="caption">本次只规划指定餐次，全日参考目标保持不变。</p>' : ""}</div>`;
}

// One shared presentation rule for the record list, day detail and health tab.
export function assessmentPresentation(assessment) {
  const issues = Array.isArray(assessment?.issues) ? assessment.issues : [];
  const codes = issues.map(i => i.code);
  if (assessment?.status === "attention") {
    if (codes.includes("kcal_high")) return {tone:"high", label:"能量偏高"};
    if (codes.includes("kcal_low")) return {tone:"low", label:"能量偏低"};
    const numeric = codes.filter(c => /^(protein|carbs|fat)_(high|low)$/.test(c || ""));
    if (numeric.length && numeric.every(c => c.endsWith("_high"))) return {tone:"high", label:"摄入偏高"};
    if (numeric.length && numeric.every(c => c.endsWith("_low"))) return {tone:"low", label:"摄入偏低"};
    return {tone:"attention", label:"需要关注"};
  }
  return assessment?.status === "balanced" ? {tone:"balanced",label:"参考范围内"} :
    {tone:"incomplete",label:"待完善"};
}

export function intakeAlerts(insights) {
  const alerts = insights?.alerts;
  if (!alerts?.length) return "";
  const a = alerts.find(item => item.code === "kcal_high" || item.code === "kcal_low") || alerts[0];
  const other = alerts.length - 1;
  const tone = a.code?.endsWith("_low") ? "low" : "high";
  return `<section class="intake-alert-panel intake-alert-panel--compact intake-tone--${tone}" role="status">
    <div class="intake-compact-copy"><strong>近期饮食提醒</strong>
      <p>连续 ${escape(a.days)} 天 · ${escape(a.label)}${other ? `，另有 ${other} 项提醒` : ""}。${a.code?.startsWith("kcal_") ? "生成方案时将核对是否需要调整全天目标。" : "可查看近期饮食情况。"}</p>
    </div><a href="#health" class="button plain">详情 ›</a></section>`;
}

function historyAdjustmentSummary(adjustment) {
  if (!adjustment) return "";
  const different = adjustment.requested_energy_center != null &&
    adjustment.requested_energy_center !== adjustment.applied_energy_center;
  return `<section class="history-adjustment intake-tone--${adjustment.direction === "low" ? "low" : "high"}" role="status">
    <strong>已结合近期饮食调整方案</strong><p>${escape(adjustment.reason)}${escape(adjustment.summary)}</p>
    ${different ? `<div class="history-adjustment-target"><span>原规划中心 <b>${num(adjustment.requested_energy_center)}</b> kcal</span><span aria-hidden="true">→</span><span>本次规划中心 <b>${num(adjustment.applied_energy_center)}</b> kcal</span></div>` : ""}
  </section>`;
}

function dayMarker(assessment) {
  if (!assessment) return "";
  const {tone,label} = assessmentPresentation(assessment);
  return `<span class="day-marker intake-tone--${tone}">${label}</span>`;
}

function dayAssessment(assessment) {
  if (!assessment) return "";
  const {issues=[], complete, unknown=[], estimated} = assessment;
  const {tone,label} = assessmentPresentation(assessment);
  return `<div class="day-assessment day-assessment-detail intake-tone--${tone}">
    <strong class="day-assessment-label"><span aria-hidden="true">${tone === "balanced" ? "✓" : tone === "incomplete" ? "·" : "!"}</span> ${label}</strong>
    ${issues.length ? `<ul>${issues.map(i => `<li><b class="day-issue--${i.code?.endsWith("_low") ? "low" : i.code?.endsWith("_high") ? "high" : "other"}">${escape(i.label)}</b>：${escape(i.detail)}<p>${escape(i.guidance)}</p></li>`).join("")}</ul>` : ""}
    ${!complete ? '<p>三餐记录尚未齐全，全天总量待核对。</p>' : unknown.length ? '<p>部分营养数值未知，尚不能完整核对。</p>' : ""}
    ${estimated ? '<p class="caption">含参考估算</p>' : ""}
  </div>`;
}

export function planOutput(plan) {
  if (!plan) return `<section class="card"><div class="sectionhead"><h2>本次饮食方案</h2><span class="badge">一日三餐</span></div>
    ${empty("你的三餐计划将在这里出现", "输入你今天想怎么吃，或选择一个示例开始。")}</section>`;
  const closest = plan.status === "closest";
  const skipped = plan.skipped_meals || [];
  const displayMeals = skipped.length ? Object.keys(MEALS).map(meal =>
    skipped.includes(meal) ? {meal, skipped: true} : plan.meals.find(d => d.meal === meal)) : plan.meals;
  const detail = plan.explanation_detail;
  return `<section class="card"><div class="sectionhead"><h2>一日三餐方案</h2>
    <span class="badge ${closest || skipped.length ? "warning" : ""}">${skipped.length ? "部分餐次方案" : closest ? "近似方案" : "营养区间达标"}</span></div>
    ${historyAdjustmentSummary(plan.history_adjustment)}
    ${planTargetSummary(plan.targets, skipped)}
    ${metrics(plan.totals, plan.targets.ranges)}
    <p class="caption meal-replacement-note">${plan.replacement ? `已更换${MEALS[plan.replacement.meal]}，其他餐次及用量保持不变。` : "可单独更换某一餐，其他餐次及用量保持不变。"}</p>
    ${displayMeals.map((dish) => dish.skipped ? `<article class="meal">${visual(dish)}<div>
      <p class="caption">${MEALS[dish.meal]}</p><h3>本餐未规划</h3><p class="caption">按你的要求不安排菜品</p>
    </div><button class="button" data-action="log-skipped" data-meal="${dish.meal}">记一餐</button></article>` : `<article class="meal">${visual(dish)}<div>
      <p class="caption">${MEALS[dish.meal]} · ${dish.flavor}${dish.soft_texture ? " · 软口感" : ""}${dish.catalog_meal && dish.catalog_meal !== dish.meal ? " · 跨餐次搭配" : ""}</p><h3>${escape(dish.name)}</h3>
      <p class="caption meal-ingredients">${dish.ingredients.map((i) => escape(i.name) + " " + num(i.grams) + "g").join(" · ")}</p>
      <p class="caption meal-amount">食材合计约 ${num(dish.grams)} g · ${num(dish.nutrients.kcal)} kcal</p>
    </div><div class="plan-meal-actions"><button type="button" class="button" data-action="replace-meal" data-meal="${dish.meal}" aria-label="更换${MEALS[dish.meal]}">更换餐品</button><button class="button" data-action="log-plan" data-meal="${dish.meal}">记一餐</button></div></article>`).join("")}
    </section><section class="card"><h2 class="card-title">为什么这么搭配</h2>
    <p class="caption">筛选后有 ${plan.search.eligible_dishes} 道候选菜，比较了 ${num(plan.search.combinations)} 种组合。</p>
    ${detail ? `<ul class="explanation">${detail.global.map(line => `<li>${escape(line)}</li>`).join("")}</ul>
      ${detail.meals.map(part => `<h3>${MEALS[part.meal]}</h3><ul class="explanation">${part.lines.map(line => `<li>${escape(line)}</li>`).join("")}</ul>`).join("")}
      <h3>需求落实情况</h3><p>${escape(friendlyCoverage(detail.coverage))}</p>
      <ul class="explanation">${detail.review.map(line => `<li>${escape(friendlyReviewLine(line))}</li>`).join("")}</ul>` :
      `<p class="caption">历史方案由旧版生成，重新规划可获得逐餐核对与新版说明。</p><ul class="explanation">${(plan.explanation || []).map(line => `<li>${escape(line.replace(/\d+(?:\.\d+)?\s*份(?=[），。])/g,"相应用量"))}</li>`).join("")}</ul>`}</section>`;

}

export function plannerView(state) {
  const { profile, targets, ingredients, plan } = state;
  return `${hero()}<div id="planner-insights" aria-live="polite">${intakeAlerts(state.intakeInsights)}</div><div class="layout planner-layout">
    <div class="stack planner-input-stack"><section class="card planner-form-card"><h2 class="card-title">今天想怎么吃？</h2>
      <p class="caption">可以指定想吃的菜、忌口，以及全天或单餐的营养目标。留空时按个人画像规划。</p>
      <form id="plan" style="margin-top:14px">
        <label class="field">饮食需求<textarea name="message" maxlength="300" rows="3"
          placeholder="例如：我想减脂，早餐想吃燕麦，晚餐少油，全天别放花生">${escape(state.draft.message)}</textarea></label>
        <div class="chips" aria-label="示例需求">${["我在减脂，口味清淡", "我正在增肌", "今天想多吃点", "早餐想喝粥，晚餐不超过500大卡", "对虾和花生过敏，晚餐少油", "午餐鸡肉或牛肉任选一种，全天蛋白质至少90克"].map((p) =>
          `<button type="button" class="chip" data-action="prompt" data-value="${p}">${p}</button>`).join("")}</div>
        <label class="choice"><input type="checkbox" name="vegetarian" ${state.draft.vegetarian ? "checked" : ""}>蛋奶素（可含蛋、奶）</label>
        ${exclusions(ingredients, state.draft.exclude)}
        ${error}
        <button class="button primary wide" type="submit">生成三餐方案 <span aria-hidden="true">↗</span></button>
      </form></section>
      <section class="card planner-target-card">
        <div class="sectionhead"><h2>画像目标</h2><a href="#profile" class="caption">修改画像 ↗</a></div>
        <p class="caption">${GOALS[profile.goal]} · ${ACTIVITY[profile.activity]} · ${profile.preferred_flavor}</p>
        ${ranges(targets)}</section></div>
    <div id="plan-output" class="stack" aria-live="polite">${planOutput(plan)}</div>
  </div>`;
}

function pages(data, scope) {
  const max = Math.max(1, Math.ceil(data.total / data.size));
  return `<div class="pagination">
    <button class="button" data-action="page" data-scope="${scope}" data-page="${data.page - 1}" ${data.page <= 1 ? "disabled" : ""}>上一页</button>
    <span class="caption">第 ${data.page} / ${max} 页 · 共 ${data.total} 条</span>
    <button class="button" data-action="page" data-scope="${scope}" data-page="${data.page + 1}" ${data.page >= max ? "disabled" : ""}>下一页</button>
  </div>`;
}

export function catalogView(state, data) {
  const admin = state.user.role === "dish_admin";
  return `${head(admin ? "菜品管理" : "菜品库", "浏览不同餐次的菜品、食材配比与单份营养。", admin ?
    '<button class="button primary" data-action="create-dish">添加菜品</button>' : "")}
    <div class="stack"><section class="card"><form id="filter" class="filters">
      <label class="field">${admin ? "搜索菜名" : "菜名或饮食偏好"}<input name="q" maxlength="48" value="${escape(state.filter.q)}" placeholder="${admin ? "糙米饭" : "糙米饭、想喝点热乎乎的汤"}"></label>
      <label class="field">餐次<select name="meal">${options({ "": "全部餐次", ...MEALS }, state.filter.meal)}</select></label>
      <button class="button primary" type="submit">搜索</button>
    </form>
    ${data.search_mode === "semantic" ? '<p class="caption" role="status">按口味、口感、做法和食材匹配相近菜品。请展开食材与用量核对忌口。</p>' : ""}
    ${data.search_mode === "literal_only" ? '<p class="caption">当前按菜名查找。过敏、忌口等限制请在饮食规划中设置。</p>' : ""}
    ${data.search_mode === "unavailable" ? '<p class="caption">语义检索暂时不可用，仍可按菜名搜索。</p>' : ""}
    </section>
    ${data.items.length ? `<div class="catalog-grid">${data.items.map((dish) => `<article class="card catalog-dish">
      ${visual(dish)}<div class="dish-copy"><span class="badge">${MEALS[dish.meal]} · ${dish.flavor}</span>
      <h3>${escape(dish.name)}</h3><p class="caption">${escape(dish.description)}</p>
      <p>${num(dish.kcal)} kcal / 份 · ${num(dish.grams)} g</p>
      <details><summary>食材与用量</summary><p class="caption meal-ingredients">${dish.ingredients.map((i) =>
        `${escape(i.name)} ${num(i.grams)}g`).join(" · ")}</p>
        <p class="caption">蛋白质 ${num(dish.protein)}g · 碳水 ${num(dish.carbs)}g · 脂肪 ${num(dish.fat)}g</p></details>
      <div class="actions">${admin ? `<button class="button primary" data-action="edit-dish" data-id="${dish.id}">编辑菜品</button><button class="button" data-action="image" data-id="${dish.id}">上传图片</button>` : `<button class="button" data-action="log-dish" data-id="${dish.id}">记录这道菜</button>`}</div>
      </div></article>`).join("")}</div>` : empty("没有找到菜品", "试试其他菜名或餐次。")}
    </div>${pages(data, "catalog")}`;
}

export function profileView({profile, ingredients, targets}) {
  return `${head("个人画像", "营养目标根据当前画像计算；选择的忌口会应用到每次规划。")}
    <div class="layout profile-layout"><section class="card profile-targets"><h2 class="card-title">每日参考范围</h2>
      <p class="caption">静息能量估算：${num(targets.resting_energy)} kcal · 活动系数 ${targets.activity_factor}</p>
      ${ranges(targets)}</section>
    <section class="card profile-editor"><form id="profile">
      <div class="form-grid">
        <label class="field">称呼<input name="display_name" maxlength="48" value="${escape(profile.display_name)}" required></label>
        <label class="field">年龄<input name="age" type="number" min="19" max="78" value="${profile.age}" required></label>
        <label class="field">计算用性别<select name="sex">${options({female:"女性", male:"男性"}, profile.sex)}</select></label>
        <label class="field">活动量<select name="activity">${options(ACTIVITY, profile.activity)}</select></label>
        <label class="field">身高 (cm)<input name="height_cm" type="number" min="130" max="220" step=".1" value="${profile.height_cm}" required></label>
        <label class="field">体重 (kg)<input name="weight_kg" type="number" min="40" max="200" step=".1" value="${profile.weight_kg}" required></label>
        <label class="field">目标<select name="goal">${options(GOALS, profile.goal)}</select></label>
        <label class="field">口味偏好<select name="preferred_flavor">${options(FLAVORS, profile.preferred_flavor)}</select></label>
      </div>
      ${exclusions(ingredients, profile.excluded_ingredients)}${error}
      <button class="button primary" type="submit">保存画像</button>
    </form></section></div>`;
}

const mealEnergy = meal => meal.skipped ? "未进食" : !meal.entries ? "—" :
  meal.unknown?.kcal ? (meal.kcal ? num(meal.kcal) + "＋未知" : "未知") : num(meal.kcal);

function recordAmount(r) {
  if (r.record_kind === "skipped") return "—";
  return r.grams == null ? escape(r.amount_note || "未填写") :
    (r.amount_note ? escape(r.amount_note) + " · " : "") + (r.quantity || r.estimate?.fields?.includes("grams") ? "约 " : "") + num(r.grams) + " g";
}

function recordEnergy(r) {
  return r.kcal == null ? "未知" : (r.quantity || r.estimate?.fields?.includes("kcal") ? "约 " : "") + num(r.kcal) + " kcal";
}

function recordTable(items) {
  return `<div class="table-wrap responsive-wrap"><table class="responsive-table records-table"><thead>
    <tr><th>日期</th><th>餐次</th><th>菜品</th><th>食用量</th><th>能量</th><th>操作</th></tr></thead><tbody>
    ${items.map(r => `<tr class="record-row">
      <td class="record-date"><a href="#records/${escape(r.eaten_on)}" class="record-date-link">${escape(r.eaten_on)}</a></td>
      <td class="record-meal"><span class="badge">${MEALS[r.meal]}</span></td>
      <td class="record-dish"><div class="record-dish-copy"><h3>${escape(r.dish_name)}</h3>${r.record_kind === "custom" ? '<p class="caption">自定义</p>' : ""}</div>
      ${r.has_photo ? `<button type="button" class="meal-thumb" data-action="view-photo" data-photo-title="餐食照片" aria-label="查看${escape(r.dish_name)}的照片">
        <img data-record-photo data-id="${r.id}" data-source="${escape(r.record_source || "catalog")}" alt="餐食照片" loading="lazy"><span class="photo-hint" aria-hidden="true">查看照片</span></button>` : ""}</td>
      <td class="record-amount" data-label="食用量">${recordAmount(r)}</td>
      <td class="record-energy" data-label="能量">${recordEnergy(r)}${r.estimate ? `<p class="caption" title="${escape(r.estimate.basis)}">${escape(r.estimate.source)}估算</p>` : ""}</td>
      <td class="record-actions"><div class="actions"><button class="button" data-action="edit-record" data-id="${r.id}" data-source="${r.record_source || "catalog"}">修改</button>
        <button class="button plain danger" data-action="delete-record" data-id="${r.id}" data-source="${r.record_source || "catalog"}" data-value="${escape(r.dish_name)}">删除</button></div></td></tr>`).join("")}
    </tbody></table></div>`;
}
function statsNotes(stats) {
  return `${Object.values(stats.unknown || {}).some(n => n > 0) ? '<p class="caption stats-note">自定义记录中有未知营养数据，上方仅汇总已知数值（含参考估算），不代表完整实际摄入。</p>' : ""}
    ${stats.estimated_records ? '<p class="caption stats-note">汇总含参考估算值，可在就餐明细中修正。</p>' : ""}`;
}
function datePicker(today, chosen = today) {
  return `<form id="record-date" class="date-picker"><label class="field">查看指定日期<input type="date" name="eaten_on" value="${escape(chosen)}" max="${escape(today)}" required></label>
    <button class="button" type="submit">查看</button><p class="error" role="alert"></p></form>`;
}
export function recordsView(records, stats, plans) {
  const max = Math.max(1, ...stats.days.flatMap(day => Object.values(day.meals).map(r => r.kcal)));
  const today = stats.days.at(-1)?.date || "";
  return `${head("饮食记录", "记录实际吃过的菜，了解近一周的摄入结构。", '<div class="actions record-entry-actions"><a href="#catalog" class="button primary">从菜品库记一餐</a><button type="button" class="button" data-action="custom-record">自定义记餐</button></div>')}
  <div class="stack"><section class="card"><div class="sectionhead"><h2>近 7 天摄入汇总</h2>
    <span class="badge">${stats.recorded_days} 天有记录 · ${stats.records} 条记录</span></div>${metrics(stats.totals)}
    ${statsNotes(stats)}
    <div class="sectionhead week-heading"><h3>日期 × 餐次</h3><span class="caption">点击日期查看当天明细 · kcal</span></div>
    <div class="table-wrap responsive-wrap"><table class="week-table"><thead><tr><th scope="col">日期</th>${Object.values(MEALS).map(m => `<th scope="col">${m}</th>`).join("")}
    <th scope="col">全天</th></tr></thead><tbody>
    ${[...stats.days].reverse().map(day => `<tr><th scope="row" class="week-date"><a class="day-link" href="#records/${escape(day.date)}">${escape(day.date.slice(5))}${day.date === today ? '<span class="caption"> 今天</span>' : ""}${dayMarker(day.assessment)}<span aria-hidden="true"> ›</span></a></th>
      ${Object.entries(day.meals).map(([mealKey, meal]) => `<td class="heat" data-label="${MEALS[mealKey]}"><span class="level-${meal.entries ? Math.max(1, Math.ceil(4 * meal.kcal / max)) : 0}">${mealEnergy(meal)}</span></td>`).join("")}<td class="week-total" data-label="全天">${Object.values(day.meals).some(m => m.entries && m.entries > (m.unknown?.kcal || 0)) ? num(day.total.kcal) : "—"}${Object.values(day.meals).some(m => m.unknown?.kcal) ? "＋未知" : ""}</td></tr>`).join("")}
    </tbody></table></div><p class="caption intake-reference-note">红色：偏高或需关注 · 橙色：偏低 · 绿色：参考范围内 · 灰色：待完善。点击日期查看详细分析。</p>${datePicker(today)}</section>
  <section class="card"><div class="sectionhead"><h2>就餐明细</h2><span class="caption">最近记录</span></div>${records.total ? recordTable(records.items) + pages(records, "records") : empty("还没有就餐记录", "从已生成的饮食方案或菜品库记下实际吃过的一餐。")}</section>
  <section class="card"><h2 class="card-title">规划历史</h2>${plans.total ? `<div class="table-wrap responsive-wrap"><table class="responsive-table history-table"><thead>
    <tr><th>生成时间</th><th>需求</th><th>估算能量</th><th>操作</th></tr></thead><tbody>
    ${plans.items.map(p => `<tr><td class="history-date">${escape(new Date(p.created_at).toLocaleString("zh-CN", {hour12:false}))}</td>
      <td class="history-request">${escape(p.request || "按画像规划")}</td><td class="history-energy" data-label="估算能量">${num(p.totals.kcal)} kcal</td>
      <td class="history-actions"><div class="actions"><button class="button" data-action="open-plan" data-id="${p.id}">查看方案</button><button class="button plain" data-action="plan-trace" data-id="${p.id}">规划过程</button><button class="button plain danger" data-action="delete-plan" data-id="${p.id}" data-value="${escape(p.request || "按画像规划")}">删除</button></div></td></tr>`).join("")}
    </tbody></table></div>${pages(plans, "plans")}` : empty("还没有生成的方案", "生成的饮食规划会自动保存。")}</section></div>`;
}

export function recordDayView(records, stats, date, today) {
  const day = stats.days[0];
  return `<div class="day-header"><a class="button plain" href="#records">‹ 返回饮食记录</a>
  ${head(escape(date), "当天饮食记录", '<button class="button primary" data-action="custom-record">记一餐</button>')}</div>
  <div class="stack"><section class="card"><div class="sectionhead"><h2>全天摄入汇总</h2><span class="caption">${stats.records} 条记录</span></div>
    ${metrics(stats.totals)}${statsNotes(stats)}
    ${dayAssessment(day?.assessment)}
    ${datePicker(today, date)}</section>
  ${Object.entries(MEALS).map(([meal, label]) => {
    const items = records.items.filter(r => r.meal === meal);
    const info = day?.meals[meal];
    return `<section class="card day-meal"><div class="sectionhead"><div><h2>${label}</h2><p class="caption">${info && info.entries ? mealEnergy(info) + (info.skipped ? "" : " kcal") + " · " + info.entries + " 条记录" : "暂无记录"}</p></div>
      <button class="button" data-action="custom-record" data-meal="${meal}">＋ 记餐</button></div>
      ${items.length ? recordTable(items) : info?.entries ? '<p class="caption">该餐明细在当天的其他分页中。</p>' : empty("还没有记录", "可按实际就餐情况添加记录。")}</section>`;
  }).join("")}${records.total > records.size ? pages(records, "dayRecords") : ""}</div>`;
}

export const COUNTS = {half:[0.5,"半"], one:[1,"一"], two:[2,"两"], three:[3,"三"], four:[4,"四"], five:[5,"五"]};
const QUANTITY_UNITS = ["份","碗","盘","个","杯","块"];
export const quantityFactor = value => COUNTS[value.split(":")[0]]?.[0] ?? null;
function quantitySelect(current = "grams") {
  return `<label class="field">实际用量<select name="quantity">
    <option value="grams" ${current === "grams" ? "selected" : ""}>按克数填写</option>
    ${QUANTITY_UNITS.map(unit => `<optgroup label="${unit}">${Object.entries(COUNTS).map(([key, [,text]]) =>
      `<option value="${key}:${unit}" ${current === key + ":" + unit ? "selected" : ""}>${text}${unit}</option>`).join("")}</optgroup>`).join("")}
  </select></label>`;
}

function photoField(record) {
  return `<div class="photo-field" data-photo-field>
    <label class="field">餐食照片（选填）<input name="meal_photo" type="file" accept="image/jpeg,image/png,image/webp"></label>
    <p class="caption">仅自己可见，可上传一张 5 MB 以内的 JPG、PNG 或 WebP 图片。</p>
    <div class="photo-preview" data-photo-preview ${record?.has_photo ? "" : "hidden"}>
      <img alt="餐食照片预览" ${record?.has_photo ? `data-record-photo data-id="${record.id}" data-source="${record.record_source}"` : ""}>
      <button type="button" class="button plain danger" data-action="remove-photo">移除照片</button>
    </div>
  </div>`;
}

export function logForm(dish, today, planId = "") {
  const plannedPortions = dish.portions ?? 1;
  const standardGrams = dish.standard_grams ?? dish.grams / plannedPortions;
  const standardKcal = (dish.nutrients?.kcal ?? dish.kcal ?? 0) / plannedPortions;
  return `<form id="record" data-plan-id="${escape(planId)}" data-plan-meal="${dish.meal}" data-id="${dish.dish_id ?? dish.id}" data-standard-grams="${standardGrams}" data-standard-kcal="${standardKcal}" data-planned-grams="${dish.grams}" data-planned-portions="${plannedPortions}"><p>${escape(dish.name)}</p>
    <div class="form-grid"><label class="field">就餐日期<input name="eaten_on" type="date" value="${today}" max="${today}" required></label>
    <label class="field">餐次<select name="meal">${options(MEALS, dish.meal)}</select></label></div>
    ${quantitySelect(planId ? "grams" : "one:份")}
    <label class="field" data-grams-field>实际食材用量（g）<input name="grams" type="number" min="0.1" max="${standardGrams * 5}" step="any" value="${dish.grams}" required></label>
    <p class="caption" data-quantity-preview></p>
    <p class="caption">常用单位按这道菜的标准配方换算；一碗、一盘或一份均以本菜品的一份为参考，可按实际克数修正。</p>
    ${photoField()}
    ${error}<button class="button primary" type="submit">保存记录</button></form>`;
}

export function actualRecordForm(catalog, today, record = null, preferredMeal = "breakfast", defaultKind = "custom", preferredDate = today) {
  const kind = record?.record_kind ?? defaultKind;
  const existingCatalog = kind === "catalog" && record;
  const selectedId = existingCatalog ? record.dish_id : "";
  const manual = kind === "custom" && record;
  return `<form id="actual-record" data-id="${record?.id ?? ""}" data-source="${record?.record_source ?? "catalog"}" data-old-dish="${existingCatalog ? record.dish_id : ""}" data-old-base-grams="${existingCatalog ? record.grams / (record.portions || 1) : ""}" data-old-base-kcal="${existingCatalog ? record.kcal / (record.portions || 1) : ""}" data-estimated="${escape((manual ? record.estimate?.fields || [] : []).join(","))}">
    <div class="form-grid"><label class="field">就餐日期<input name="eaten_on" type="date" value="${escape(record?.eaten_on ?? preferredDate)}" max="${today}" required></label>
    <label class="field">餐次<select name="meal">${options(MEALS, record?.meal ?? preferredMeal)}</select></label></div>
    <label class="field">实际就餐情况<select name="kind">${options({catalog:"选择菜品库菜品",custom:"自定义餐食",skipped:"整餐未进食"},kind)}</select></label>
    <div class="stack" data-record-kind="catalog" ${kind !== "catalog" ? "hidden" : ""}>
      <label class="field">实际吃的菜品<select name="dish_id" required>
        <option value="">请选择菜品</option>
        ${catalog.map(d => `<option value="${d.id}" data-grams="${d.grams}" data-kcal="${d.kcal ?? 0}" ${String(selectedId) === String(d.id) ? "selected" : ""}>${escape(MEALS[d.meal] + " · " + d.name)}</option>`).join("")}
      </select></label>
      ${quantitySelect(existingCatalog ? record.quantity || "grams" : "one:份")}
      <label class="field" data-grams-field>实际用量（g）<input type="number" name="catalog_grams" min="0.1" max="10000" step="any" value="${existingCatalog ? record.grams : ""}" required></label>
      <p class="caption" data-quantity-preview></p>
      <p class="caption">一碗、一盘或一份均按这道菜的标准配方换算；也可按克数填写。</p>
    </div>
    <div class="stack" data-record-kind="custom" ${kind !== "custom" ? "hidden" : ""}>
      <label class="field">实际吃了什么<textarea name="name" rows="2" maxlength="240" placeholder="例如：一碗米饭、番茄炒蛋、半碗汤" required>${manual ? escape(record.dish_name) : ""}</textarea></label>
      <label class="field">用量备注（选填）<input name="amount_note" maxlength="160" placeholder="例如：半碗、2 个、1 份" value="${manual ? escape(record.amount_note ?? "") : ""}"></label>
      <label class="field">总重量（g，选填）<input type="number" name="custom_grams" min="0.1" max="10000" step="any" value="${manual ? record.grams ?? "" : ""}"></label>
      <label class="choice"><input name="estimate_missing" type="checkbox" checked>保存时估算未填写的重量和营养</label>
      <p class="caption">优先使用本地参考，无法识别时使用已配置的在线模型；数值均可后续修正。</p>
      ${manual && record.estimate ? `<p class="caption">原记录包含估算：${escape(record.estimate.basis)}</p>` : ""}
      <details><summary>填写已知的营养数据（选填）</summary><div class="form-grid">
        ${Object.entries(NUTRIENTS).map(([key,[label,unit]]) => `<label class="field">${label}（${unit}）<input type="number" name="${key}" min="0" max="${key === "kcal" ? 100000 : 10000}" step="any" value="${manual ? record[key] ?? "" : ""}"></label>`).join("")}
        </div><p class="caption">明确填写的数值优先；无法合理估计的项目仍保留未知。</p></details>
    </div>
    <div data-record-kind="skipped" ${kind !== "skipped" ? "hidden" : ""}><p class="caption">记录所选日期和餐次实际没有进食，不会记录任何菜品或摄入量。</p></div>
    ${photoField(record)}
    ${error}<button class="button primary" type="submit">${record ? "保存修改" : "保存记录"}</button></form>`;
}

export function recipeRow(ingredients, item = {}) {
  return `<div class="ingredient-row"><label class="field">食材<select name="ingredient" required>
    <option value="">选择食材</option>${options(Object.fromEntries(ingredients.map(i => [i.id, i.name])), item.id)}</select></label>
    <label class="field">克数<input name="grams" type="number" min="1" max="1000" value="${item.grams ?? ""}" required></label>
    <button class="button" type="button" data-action="remove-ingredient" aria-label="移除该食材">×</button></div>`;
}

export function dishForm(ingredients, dish = null) {
  return `<form id="${dish ? "edit-dish" : "add-dish"}" data-id="${dish?.id ?? ""}"><label class="field">菜名<input name="name" maxlength="48" value="${escape(dish?.name ?? "")}" required></label>
    <div class="form-grid"><label class="field">适用餐次<select name="meal">${options(MEALS, dish?.meal)}</select></label>
    <label class="field">口味<select name="flavor">${options(FLAVORS, dish?.flavor)}</select></label></div>
    <label class="field">菜品描述<input name="description" maxlength="160" value="${escape(dish?.description ?? "")}"></label>
    <div id="recipe-rows" class="stack">${dish ? dish.ingredients.map(i => recipeRow(ingredients, i)).join("") : recipeRow(ingredients)}</div>
    <button class="button" type="button" data-action="add-ingredient">＋ 添加食材</button>
    <label class="field">菜品图片（选填）<input type="file" name="dish_photo" accept="image/jpeg,image/png,image/webp"></label>
    <div class="photo-preview upload-preview" data-upload-preview hidden><img alt="菜品图片预览"></div>
    <p class="caption">菜品图片会在公共菜品库展示，支持 5 MB 以内的 JPG、PNG 或 WebP。${dish?.image_url ? "未选择新图时保留原图。" : ""}</p>
    ${error}<button class="button primary" type="submit">保存菜品</button></form>`;
}

export function roleForm({id, username, role}) {
  const choices = Object.fromEntries(Object.entries(ROLES).filter(([key]) => key !== role));
  return `<form id="set-role" data-id="${id}">
    <p>账号「${escape(username)}」当前为${ROLES[role]}。</p>
    <label class="field">新角色<select name="role" required>
      <option value="" disabled selected>请选择新角色</option>${options(choices)}
    </select></label>
    <p class="caption">修改后，该用户需要重新登录。已有的饮食记录和规划会保留。</p>
    ${error}<button type="submit" class="button primary">确认修改</button></form>`;
}

function userRow(user, currentId) {
  const {id, username, display_name, role, enabled} = user;
  const self = id === currentId;
  const target = `data-id="${id}" data-value="${escape(username)}"`;
  return `<tr><td class="user-name">${escape(username)} ${self ? '<span class="badge">当前账号</span>' : ""}</td>
    <td class="user-display" data-label="称呼">${escape(display_name ?? "")}</td><td class="user-role" data-label="角色">${ROLES[role]}</td><td class="user-state" data-label="状态">${enabled ? "正常" : "已停用"}</td>
    <td class="user-actions"><div class="actions">
      ${self ? "" : `<button class="button" data-action="set-role" ${target} data-role="${role}">修改角色</button>`}
      <button class="button" data-action="reset-password" ${target}>重置密码</button>
      ${self ? "" : `<button class="button ${enabled ? "danger" : ""}" data-action="set-enabled" ${target} data-enabled="${!enabled}">${enabled ? "停用" : "启用"}</button>`}
    </div></td></tr>`;
}

export function usersView(state, data) {
  return `${head("用户管理", "创建普通用户、修改角色、重置密码或启停账号。", '<button class="button primary" data-action="create-user">新增用户</button>')}
    <section class="card"><form id="user-filter" class="filters"><label class="field">搜索用户<input name="q" maxlength="48" value="${escape(state.userFilter)}" placeholder="账号或称呼"></label><button class="button primary" type="submit">搜索</button></form>
    ${data.items.length ? `<div class="table-wrap responsive-wrap"><table class="responsive-table users-table"><thead><tr><th>账号</th><th>称呼</th><th>角色</th><th>状态</th><th>操作</th></tr></thead><tbody>
    ${data.items.map(u => userRow(u, state.user.id)).join("")}
    </tbody></table></div>${pages(data, "users")}` : empty("未找到用户", "试试其他账号或称呼。")}</section>`;
}
