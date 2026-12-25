import { $, escape, loginView, plannerView, planOutput, intakeAlerts, traceView, catalogView, profileView, recordsView, recordDayView, logForm, actualRecordForm, dishForm, recipeRow, usersView, roleForm, ROLES, quantityFactor, num } from "./views.js?v=20261225-restore2";

import { healthView, mountHealthChart, HEALTH_PERIODS } from "./health.js?v=20261225-restore2";

const main = $("#content");
const dialog = $("#dialog");
const navigation = {
  member: {planner: "饮食规划", catalog: "菜品库", records: "饮食记录", health: "饮食健康", profile: "个人画像"},
  dish_admin: {catalog: "菜品管理"},
  user_admin: {users: "用户管理"},
};
const state = {
  user: null, token: sessionStorage.getItem("shixu-token"),
  pages: { catalog: 1, records: 1, dayRecords: 1, plans: 1, users: 1 }, recordDay: "", userFilter: "",
  filter: { q: "", meal: "" },
  ingredients: [], catalog: [], recordItems: [], plan: null, intakeInsights: null, healthDays: 7, today: "",
  draft: { message: "", vegetarian: false, exclude: [] },
};
let revision = 0;
let insightsRevision = 0;
let toastTimer;
let planMutation = false;
let disposeHealthChart = () => {};

function notice(message) {
  $("#toast").textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("#toast").textContent = ""; }, 4500);
}

async function api(path, {method = "GET", data} = {}) {
  const headers = state.token ? {Authorization: "Bearer " + state.token} : {};
  if (data !== undefined && !(data instanceof File)) headers["Content-Type"] = "application/json";
  const response = await fetch("/api" + path, {
    method, headers,
    body: data === undefined || data instanceof File ? data : JSON.stringify(data),
    cache: "no-store",
  });
  if (response.status === 204) return;
  if (response.ok && response.headers.get("content-type")?.startsWith("image/")) return response.blob();
  const json = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && path !== "/auth/login") {
      clearSession();
      showLogin();
    }
    const detail = json.detail;
    const message = typeof detail === "string" ? detail :
      (Array.isArray(detail) ? "请检查表单项：" + detail.map(d => d.loc.slice(1).join(".")).join("、") : (response.status === 503 ? "服务暂时繁忙，请稍后重试。" : "操作失败，请重试。"));
    throw new Error(message);
  }
  return json;
}

function dateRoute() {
  return /^#records\/(\d{4}-\d{2}-\d{2})$/.exec(location.hash)?.[1] || "";
}

function route() {
  const page = state.user?.role === "member" && dateRoute() ? "records" : location.hash.slice(1);
  const allowed = Object.keys(navigation[state.user.role]);
  return allowed.includes(page) ? page : allowed[0];
}

function clearSession() {
  disposeHealthChart();
  disposeHealthChart = () => {};
  sessionStorage.removeItem("shixu-token");
  Object.assign(state, { user: null, token: null, profile: null, targets: null, ingredients: [], catalog: [], recordItems: [], plan: null, intakeInsights: null, healthDays: 7,
    pages: { catalog: 1, records: 1, dayRecords: 1, plans: 1, users: 1 }, recordDay: "", userFilter: "", filter: { q: "", meal: "" },
    draft: { message: "", vegetarian: false, exclude: [] },
  });
  if (dialog.open) dialog.close();
  dialog.replaceChildren();
}

function showLogin() {
  ++revision;
  document.body.dataset.role = "guest";
  $("#navigation").hidden = true;
  $("#account").textContent = "";
  main.innerHTML = loginView(location.hash === "#register");
}

const navIcons = {
  planner: '<path d="M5 3v7m4-7v7M5 7h4M7 10v11m9-18c-3 2-4 6-4 10h4v8"/>',
  catalog: '<rect x="3" y="4" width="7" height="7" rx="2"/><rect x="14" y="4" width="7" height="7" rx="2"/><rect x="3" y="15" width="7" height="7" rx="2"/><rect x="14" y="15" width="7" height="7" rx="2"/>',
  records: '<rect x="4" y="4" width="16" height="18" rx="2"/><path d="M8 2v5m8-5v5M4 10h16m-12 5h3m2 0h3m-8 4h3"/>',
  health: '<path d="M3 3v18h18M6 16l4-5 4 3 6-8"/><circle cx="6" cy="16" r="0.8"/><circle cx="10" cy="11" r="0.8"/><circle cx="14" cy="14" r="0.8"/><circle cx="20" cy="6" r="0.8"/>',
  profile: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2 21v-2a7 7 0 0 1 14 0v2m1-17a3.5 3.5 0 0 1 0 7m2 3a5 5 0 0 1 3 5v2"/>',
};
function renderTop(page) {
  document.body.dataset.role = state.user.role;
  $("#navigation").hidden = false;
  const links = navigation[state.user.role];
  $(".brand").href = "#" + Object.keys(links)[0];
  $("#navigation").innerHTML = Object.entries(links).map(([id, label]) => `<a href="#${id}"><svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${navIcons[id]}</svg><span>${label}</span></a>`).join("");
  [...$("#navigation").querySelectorAll("a")].forEach((a) => {
    if (a.hash === "#" + page) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  const displayName = state.profile?.display_name || state.user.username;
  $("#account").innerHTML = `<span class="avatar" title="${escape(displayName)}">${escape(displayName[0])}</span>
    ${state.user.role === "member" ? "" : `<span class="badge">${ROLES[state.user.role]}</span>`}
    <button class="button plain" data-action="logout">退出</button>`;
}

async function loadProfile() {
  [state.profile, state.targets] = await Promise.all([api("/profile"), api("/targets")]);
}

async function initUser() {
  if (state.user.role === "user_admin") return;
  const [, ingredients, health] = await Promise.all([state.user.role === "member" ? loadProfile() : Promise.resolve(), api("/ingredients"), api("/health")]);
  state.ingredients = ingredients;
  state.today = health.date;
}

async function login(username, password) {
  const result = await api("/auth/login", {method: "POST", data: {username, password}});
  state.token = result.token;
  state.user = result.user;
  sessionStorage.setItem("shixu-token", state.token);
  try {
    await initUser();
  } catch (error) {
    clearSession();
    throw error;
  }
  await render();
}

async function render() {
  if (!state.user) { showLogin(); return; }
  disposeHealthChart();
  disposeHealthChart = () => {};
  const current = ++revision;
  const page = route();
  const day = page === "records" ? dateRoute() : "";
  const targetHash = day ? "#records/" + day : "#" + page;
  if (location.hash !== targetHash) history.replaceState(null, "", targetHash);
  if (state.recordDay !== day) state.pages.dayRecords = 1;
  state.recordDay = day;
  renderTop(page);
  main.innerHTML = '<p class="loading" role="status">正在读取数据…</p>';
  try {
    let html, healthStats;
    if (page === "planner") {
      state.intakeInsights = null;
      html = plannerView(state);
    }
    if (page === "profile") html = profileView(state);
    if (page === "health") {
      healthStats = await api("/stats?" + new URLSearchParams({days:state.healthDays}));
      if (current !== revision) return;
      if (healthStats.days?.length) state.today = healthStats.days.at(-1).date;
      html = healthView(healthStats, state.healthDays, state.targets);
    }
    if (page === "catalog") {
      const query = new URLSearchParams({ page: state.pages.catalog, size: 6, q: state.filter.q });
      if (state.filter.meal) query.set("meal", state.filter.meal);
      const data = await api("/dishes?" + query);
      if (current !== revision) return;
      state.catalog = data.items;
      html = catalogView(state, data);
    }
    if (page === "users") {
      const data = await api("/users?" + new URLSearchParams({page: state.pages.users, q: state.userFilter}));
      if (current !== revision) return;
      html = usersView(state, data);
    }
    if (page === "records" && day) {
      const query = new URLSearchParams({page: state.pages.dayRecords, eaten_on: day, size: 12});
      const [records, stats] = await Promise.all([api("/records?" + query), api("/stats?" + new URLSearchParams({days: 1, end: day}))]);
      if (current !== revision) return;
      if (records.page > 1 && !records.items.length) { state.pages.dayRecords--; return render(); }
      state.recordItems = records.items;
      html = recordDayView(records, stats, day, state.today);
    } else if (page === "records") {
      const [records, stats, plans] = await Promise.all([
        api("/records?page=" + state.pages.records), api("/stats"), api("/plans?page=" + state.pages.plans),
      ]);
      if (current !== revision) return;
      if (records.page > 1 && !records.items.length) { state.pages.records--; return render(); }
      if (plans.page > 1 && !plans.items.length) { state.pages.plans--; return render(); }
      state.today = stats.days.at(-1).date;
      state.recordItems = records.items;
      html = recordsView(records, stats, plans);
    }
    if (current === revision) {
      main.innerHTML = html;
      loadRecordPhotos(main);
      if (page === "planner") refreshPlannerInsights();
      if (page === "health") disposeHealthChart = mountHealthChart(main, healthStats, state.targets);
    }
  } catch (error) {
    if (current === revision) main.innerHTML = `<section class="card"><p class="error">${escape(error.message)}</p>
      <button class="button" data-action="reload">重试</button></section>`;
  }
}

function openDialog(title, html, photo = false) {
  dialog.classList.toggle("photo-dialog", photo);
  dialog.innerHTML = `<div class="sectionhead dialog-header"><h2 id="dialog-title">${escape(title)}</h2>
    <button class="button plain" data-action="close" aria-label="关闭">×</button></div>${html}`;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  loadRecordPhotos(dialog);
}

function asDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("照片读取失败，请重新选择。"));
    reader.readAsDataURL(file);
  });
}

async function refreshPlannerInsights() {
  const token = state.token, current = revision, request = ++insightsRevision;
  try {
    const stats = await api("/stats?days=7");
    if (state.token !== token || revision !== current || request !== insightsRevision || !$("#planner-insights")) return;
    state.intakeInsights = stats.insights || null;
    $("#planner-insights").innerHTML = intakeAlerts(state.intakeInsights);
  } catch {
    // The reminder must not block plan generation. No stale health assessment.
    if (state.token === token && revision === current && request === insightsRevision && $("#planner-insights")) {
      state.intakeInsights = null;
      $("#planner-insights").innerHTML = '<p class="caption">近期饮食提醒暂未读取成功，可在饮食记录中查看。</p>';
    }
  }
}

function loadRecordPhotos(container) {
  for (const img of container.querySelectorAll("img[data-record-photo]")) {
    const {id, source} = img.dataset;
    api(`/records/${id}/photo?source=${encodeURIComponent(source)}`).then(asDataUrl).then(url => {
      if (img.isConnected && img.hasAttribute("data-record-photo")) img.src = url;
    }).catch(() => { if (img.isConnected) { img.alt = "照片暂不可用"; img.closest(".meal-thumb")?.classList.add("photo-unavailable"); } });
  }
}

async function photoPayload(form) {
  const file = form.elements.meal_photo.files[0];
  if (!file) return form.dataset.removePhoto ? {photo_base64: null} : {};
  if (file.size > 5 * 1024 * 1024) throw new Error("照片不能超过 5 MB。");
  const url = await asDataUrl(file);
  return {photo_base64: url.slice(url.indexOf(",") + 1)};
}

function recordMeal(dish, planId = "") {
  if (dish) {
    openDialog("记下一餐", logForm(dish, state.today, planId));
    syncQuantity($("#record", dialog));
  }
}

function syncQuantity(form) {
  const actual = form.id === "actual-record";
  if (actual && form.elements.kind.value !== "catalog") return;
  const option = actual ? form.elements.dish_id.selectedOptions[0] : null;
  const oldDish = actual && String(form.elements.dish_id.value) === form.dataset.oldDish;
  const baseGrams = Number(actual ? (oldDish ? form.dataset.oldBaseGrams : option?.dataset.grams) : form.dataset.standardGrams);
  const baseKcal = Number(actual ? (oldDish ? form.dataset.oldBaseKcal : option?.dataset.kcal) : form.dataset.standardKcal);
  const input = form.elements[actual ? "catalog_grams" : "grams"];
  const qty = form.elements.quantity.value;
  const factor = quantityFactor(qty);
  const usingGrams = qty === "grams";
  const wrapper = $("[data-grams-field]", form);
  wrapper.hidden = !usingGrams;
  input.disabled = !usingGrams;
  const grams = usingGrams ? Number(input.value) : baseGrams * factor;
  const preview = $("[data-quantity-preview]", form);
  preview.textContent = baseGrams > 0 && grams > 0 ? `本菜品标准一份约 ${num(baseGrams)} g；本次约 ${num(grams)} g · ${num(baseKcal * grams / baseGrams)} kcal` : "请选择菜品及用量。";
}
function updateActualFields(form) {
  const kind = form.elements.kind.value;
  $("[data-photo-field]", form).hidden = kind === "skipped";
  form.elements.meal_photo.disabled = kind === "skipped";
  for (const group of form.querySelectorAll("[data-record-kind]")) {
    const active = group.dataset.recordKind === kind;
    group.hidden = !active;
    for (const field of group.querySelectorAll("input,select,textarea")) field.disabled = !active;
  }
  if (kind === "catalog") syncQuantity(form);
}
async function openActualRecord(record = null, meal = "breakfast", kind = "custom") {
  const current = revision, token = state.token;
  const catalog = [];
  let page = 1, result;
  do {
    result = await api("/dishes?size=100&page=" + page++);
    catalog.push(...result.items);
  } while (catalog.length < result.total && result.items.length);
  if (revision !== current || state.token !== token) return;
  openDialog(record ? "修改就餐记录" : "自定义记餐", actualRecordForm(catalog, state.today, record, meal, kind, state.recordDay || state.today));
  updateActualFields($("#actual-record", dialog));
}

document.addEventListener("change", async (e) => {
  const form = e.target.form;
  if (form && ["dish_photo", "photo"].includes(e.target.name)) {
    const input = e.target, file = input.files[0];
    const preview = $("[data-upload-preview]", form);
    if (!preview) return;
    if (!file) { preview.hidden = true; $("img", preview).removeAttribute("src"); return; }
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error("图片不能超过 5 MB。");
      if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) throw new Error("请选择 JPG、PNG 或 WebP 图片。");
      const url = await asDataUrl(file);
      if (input.files[0] !== file || !preview.isConnected) return;
      $("img", preview).src = url;
      preview.hidden = false;
      $(".error", form).textContent = "";
    } catch (error) {
      input.value = "";
      preview.hidden = true;
      $("img", preview).removeAttribute("src");
      $(".error", form).textContent = error.message;
    }
    return;
  }
  if (e.target.name === "meal_photo") {
    const input = e.target, file = input.files[0];
    const preview = $("[data-photo-preview]", form);
    const img = $("img", preview);
    if (!file) return;
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error("照片不能超过 5 MB。");
      if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
        throw new Error("请选择 JPG、PNG 或 WebP 照片。");
      }
      const url = await asDataUrl(file);
      if (input.files[0] !== file || !preview.isConnected) return;
      img.removeAttribute("data-record-photo");
      img.src = url;
      preview.hidden = false;
      delete form.dataset.removePhoto;
    } catch (error) {
      input.value = "";
      $(".error", form).textContent = error.message;
      if (!img.hasAttribute("data-record-photo")) preview.hidden = true;
    }
    return;
  }
  if (form?.id === "record") {
    if (e.target.name === "quantity") {
      if (e.target.value === "grams" && !form.elements.grams.value) form.elements.grams.value = form.dataset.plannedGrams;
      syncQuantity(form);
    }
    return;
  }
  if (form?.id !== "actual-record") return;
  if (e.target.name === "kind") updateActualFields(form);
  if (e.target.name === "dish_id") {
    const option = e.target.selectedOptions[0];
    form.elements.catalog_grams.value = option?.dataset.grams || "";
  }
  if (e.target.name === "quantity" && !form.elements.catalog_grams.value) {
    form.elements.catalog_grams.value = form.elements.dish_id.selectedOptions[0]?.dataset.grams || "";
  }
  if (["dish_id", "quantity"].includes(e.target.name)) syncQuantity(form);
});

function draft(form) {
  const data = new FormData(form);
  state.draft = { message: data.get("message"), vegetarian: data.has("vegetarian"), exclude: data.getAll("exclude").map(Number) };
}

document.addEventListener("input", (e) => {
  const form = e.target.form;
  if (form?.id === "plan") draft(form);
  if (form?.id === "record" && e.target.name === "grams") syncQuantity(form);
  if (form?.id === "actual-record") {
    if (e.target.name === "catalog_grams") syncQuantity(form);
    else if (["name","amount_note","custom_grams","kcal","protein","carbs","fat"].includes(e.target.name)) {
      const edited = e.target.name === "custom_grams" ? "grams" : e.target.name;
      let estimated = (form.dataset.estimated || "").split(",").filter(Boolean).filter(k => k !== edited);
      if (["name","amount_note","custom_grams"].includes(e.target.name)) {
        for (const key of estimated) form.elements[key === "grams" ? "custom_grams" : key].value = "";
        estimated = [];
      }
      form.dataset.estimated = estimated.join(",");
    }
  }
  if (e.target.name === "exclude") {
    const box = e.target.closest("details");
    const count = box.querySelectorAll("input:checked").length;
    $("[data-count]", box).textContent = count ? `· ${count} 项` : "";
  }
});

document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const errorLine = $(".error", form);
  const submit = $("[type=submit]", form);
  if (submit?.disabled) return;
  const original = submit?.innerHTML;
  if (errorLine) errorLine.textContent = "";
  if (submit) { submit.disabled = true; submit.textContent = "处理中…"; }
  const formData = new FormData(form);
  const data = Object.fromEntries(formData);
  try {
    switch (form.id) {
      case "login":
        await login(data.username, data.password);
        break;
      case "register":
        if (data.password !== data.confirm_password) throw new Error("两次输入的密码不一致。");
        await api("/auth/register", {method: "POST", data: {username: data.username, display_name: data.display_name, password: data.password}});
        history.replaceState(null, "", "#profile");
        await login(data.username, data.password);
        notice("注册成功，请完善个人画像。");
        break;
      case "plan": {
        if (planMutation) throw new Error("方案正在处理中，请稍后。");
        planMutation = true;
        try {
          draft(form);
          const token = state.token;
          const result = await api("/plans", {method: "POST", data: state.draft});
          if (state.token !== token) break;
          state.plan = result;
          if ($("#plan-output")) {
            $("#plan-output").innerHTML = planOutput(result);
            if (matchMedia("(max-width: 760px)").matches) $("#plan-output").scrollIntoView({block: "start", behavior: "smooth"});
          }
          notice("方案已生成，并保存到规划历史");
        } finally { planMutation = false; }
        break;
      }
      case "record-date":
        if (data.eaten_on === state.recordDay) await render();
        else location.hash = "records/" + data.eaten_on;
        break;
      case "profile":
        for (const key of ["age", "height_cm", "weight_kg"]) data[key] = Number(data[key]);
        delete data.exclude;
        data.excluded_ingredients = formData.getAll("exclude").map(Number);
        await api("/profile", {method: "PUT", data});
        await loadProfile();
        state.plan = null;
        await render();
        notice("个人画像已保存");
        break;
      case "filter":
        state.pages.catalog = 1;
        state.filter = {q: data.q, meal: data.meal};
        await render();
        break;
      case "record": {
        const grams = Number(data.grams);
        const portions = grams === Number(form.dataset.plannedGrams)
          ? Number(form.dataset.plannedPortions) : grams / Number(form.dataset.standardGrams);
        await api("/records", {method: "POST", data: {
          ...await photoPayload(form),
          eaten_on: data.eaten_on, meal: data.meal, dish_id: Number(form.dataset.id),
          ...(data.quantity === "grams" ? {portions} : {quantity: data.quantity}),
          ...(form.dataset.planId ? {plan_id: form.dataset.planId, plan_meal: form.dataset.planMeal} : {}),
        }});
        dialog.close();
        if ($("#planner-insights")) refreshPlannerInsights();
        notice("就餐记录已保存");
        break;
      }
      case "actual-record": {
        const numberOrNull = value => value === "" || value == null ? null : Number(value);
        const payload = {kind: data.kind, eaten_on: data.eaten_on, meal: data.meal};
        if (payload.kind !== "skipped") Object.assign(payload, await photoPayload(form));
        if (payload.kind === "catalog") {
          payload.dish_id = Number(data.dish_id);
          if (data.quantity === "grams") payload.grams = Number(data.catalog_grams);
          else payload.quantity = data.quantity;
        } else if (payload.kind === "custom") {
          payload.name = data.name;
          payload.estimate_missing = formData.has("estimate_missing");
          payload.amount_note = data.amount_note || null;
          payload.grams = numberOrNull(data.custom_grams);
          for (const key of ["kcal", "protein", "carbs", "fat"]) payload[key] = numberOrNull(data[key]);
        }
        const editing = Boolean(form.dataset.id);
        const saved = await api(editing ? "/records/" + form.dataset.id + "?source=" + encodeURIComponent(form.dataset.source) : "/records/actual",
          {method: editing ? "PUT" : "POST", data: payload});
        dialog.close();
        if (route() === "records") {
          if (!editing) {
            state.pages.records = 1;
            state.pages.dayRecords = 1;
          }
          await render();
        }
        if ($("#planner-insights")) refreshPlannerInsights();
        notice((editing ? "就餐记录已修改" : "就餐记录已保存") + (saved.estimate ? " · 含参考估算" : ""));
        break;
      }
      case "add-dish":
      case "edit-dish": {
        const ingredients = formData.getAll("ingredient").map((id, i) =>
          ({id: Number(id), grams: Number(formData.getAll("grams")[i])}));
        const editing = form.id === "edit-dish";
        const file = form.elements.dish_photo.files[0];
        if (file && file.size > 5 * 1024 * 1024) throw new Error("图片不能超过 5 MB。");
        const savedDish = await api(editing ? "/dishes/" + form.dataset.id : "/dishes", {method: editing ? "PUT" : "POST", data: {
          name: data.name, flavor: data.flavor, meal: data.meal, description: data.description, ingredients,
        }});
        let message = editing ? "菜品已更新" : "菜品已加入菜库";
        if (file) {
          try {
            await api("/dishes/" + savedDish.id + "/image", {method: "PUT", data: file});
          } catch (error) {
            message = "菜品已保存，图片上传失败。" + error.message + "请使用“上传图片”重试。";
          }
        }
        dialog.close();
        state.filter = {q: data.name, meal: ""};
        state.pages.catalog = 1;
        await render();
        notice(message);
        break;
      }
      case "upload": {
        const file = formData.get("photo");
        if (file.size > 5 * 1024 * 1024) throw new Error("图片不能超过 5 MB。");
        await api("/dishes/" + form.dataset.id + "/image", {method: "PUT", data: file});
        dialog.close();
        await render();
        notice("菜品图片已更新");
        break;
      }
      case "user-filter":
        state.userFilter = data.q; state.pages.users = 1;
        await render();
        break;
      case "create-user":
        await api("/users", {method: "POST", data});
        dialog.close(); state.userFilter = data.username; state.pages.users = 1;
        await render(); notice("用户已创建"); break;
      case "set-role":
        await api("/users/" + form.dataset.id + "/role", {method: "PUT", data});
        dialog.close();
        await render();
        notice(`角色已改为${ROLES[data.role]}，该用户需要重新登录`);
        break;
      case "reset-password":
        await api("/users/" + form.dataset.id + "/password", {method: "PUT", data});
        dialog.close();
        if (Number(form.dataset.id) === state.user.id) {
          clearSession();
          showLogin();
          notice("密码已重置，请使用新密码登录");
        } else {
          await render();
          notice("密码已重置，原登录会话已失效");
        }
        break;
      case "set-enabled":
        await api("/users/" + form.dataset.id + "/enabled", {method: "PUT", data: {enabled: form.dataset.enabled === "true"}});
        dialog.close(); await render(); notice("用户状态已更新"); break;
      case "delete-plan":
        await api("/plans/" + form.dataset.id, {method: "DELETE"});
        if (state.plan?.id === form.dataset.id) state.plan = null;
        dialog.close(); await render(); notice("规划已删除"); break;
      case "delete":
        await api("/records/" + form.dataset.id + "?source=" + encodeURIComponent(form.dataset.source || "catalog"), {method: "DELETE"});
        dialog.close();
        await render();
        notice("就餐记录已删除");
        break;
    }
  } catch (error) {
    if (errorLine?.isConnected) errorLine.textContent = error.message;
    else notice(error.message);
  } finally {
    if (submit) { submit.disabled = false; submit.innerHTML = original; }
  }
});

document.addEventListener("click", async (e) => {
  const button = e.target.closest("[data-action]");
  if (!button || button.disabled) return;
  const {action, id, value, page, scope, meal} = button.dataset;
  try {
    switch (action) {
      case "logout":
        await api("/auth/logout", {method: "POST"});
        clearSession();
        showLogin();
        break;
      case "prompt": {
        const input = $("#plan textarea");
        input.value = value;
        draft(input.form);
        input.focus();
        break;
      }
      case "page":
        state.pages[scope] = Number(page);
        await render();
        break;
      case "health-period": {
        const period = Number(value);
        if (route() === "health" && HEALTH_PERIODS.includes(period) && state.healthDays !== period) {
          state.healthDays = period;
          await render();
        }
        break;
      }
      case "reload":
        await render();
        break;
      case "close":
        dialog.close();
        break;
      case "replace-meal": {
        if (planMutation || !state.plan?.id) return;
        const planId = state.plan.id, token = state.token;
        const originalText = button.textContent;
        planMutation = true;
        button.disabled = true;
        button.textContent = "更换中…";
        const controls = [...main.querySelectorAll('[data-action="replace-meal"], #plan button[type="submit"]')];
        controls.forEach(b => { b.disabled = true; });
        try {
          const result = await api("/plans/" + encodeURIComponent(planId) + "/replace/" + encodeURIComponent(meal), {method:"POST"});
          if (state.token !== token || state.plan?.id !== planId) break;
          state.plan = result;
          if ($("#plan-output")) $("#plan-output").innerHTML = planOutput(result);
          notice("餐品已更换，其他餐次保持不变；新方案已保存");
        } finally {
          planMutation = false;
          button.textContent = originalText;
          controls.forEach(b => { b.disabled = false; });
          button.disabled = false;
        }
        break;
      }
      case "log-plan":
        recordMeal(state.plan.meals.find(d => d.meal === meal), state.plan.id);
        break;
      case "log-dish":
        recordMeal(state.catalog.find(d => d.id === Number(id)));
        break;
      case "view-photo": {
        const image = $("img", button);
        if (!image?.getAttribute("src") || !image.complete || !image.naturalWidth) throw new Error("照片暂不可用，请稍后再试。");
        openDialog(button.dataset.photoTitle || "餐食照片", '<img class="meal-full" alt="图片预览">', true);
        $(".meal-full", dialog).src = image.src;
        break;
      }
      case "remove-photo": {
        const form = button.form;
        form.elements.meal_photo.value = "";
        form.dataset.removePhoto = "1";
        const preview = $("[data-photo-preview]", form);
        preview.hidden = true;
        $("img", preview).removeAttribute("data-record-photo");
        $("img", preview).removeAttribute("src");
        break;
      }
      case "custom-record":
        await openActualRecord(null, meal || "breakfast");
        break;
      case "log-skipped":
        await openActualRecord(null, meal, "skipped");
        break;
      case "edit-record": {
        const record = state.recordItems.find(r => String(r.id) === id &&
          (r.record_source || "catalog") === (button.dataset.source || "catalog"));
        if (!record) throw new Error("记录已更新，请刷新后重试。");
        await openActualRecord(record);
        break;
      }
      case "delete-record":
        openDialog("删除就餐记录", `<form id="delete" data-id="${id}" data-source="${escape(button.dataset.source || "catalog")}"><p>删除「${escape(value)}」的这条记录？</p>
          <p class="error" role="alert"></p><button class="button danger" type="submit">删除记录</button></form>`);
        break;
      case "delete-plan":
        openDialog("删除规划", `<form id="delete-plan" data-id="${id}"><p>删除「${escape(value)}」这份规划？已保存的实际就餐记录不会删除。</p><p class="error" role="alert"></p><button class="button danger" type="submit">确认删除</button></form>`);
        break;
      case "create-user":
        openDialog("新增普通用户", `<form id="create-user"><label class="field">账号<input name="username" maxlength="40" required></label><label class="field">称呼<input name="display_name" maxlength="48" required></label><label class="field">初始密码<input name="password" type="password" minlength="8" maxlength="128" autocomplete="new-password" required></label><p class="error" role="alert"></p><button type="submit" class="button primary">创建用户</button></form>`);
        break;
      case "set-role":
        openDialog("修改角色", roleForm({id, username: value, role: button.dataset.role}));
        break;
      case "reset-password":
        openDialog("重置密码", `<form id="reset-password" data-id="${id}"><p>用户：${escape(value)}。重置后原登录会话将失效。</p><label class="field">新密码<input name="password" type="password" minlength="8" maxlength="128" autocomplete="new-password" required></label><p class="error" role="alert"></p><button type="submit" class="button primary">重置密码</button></form>`);
        break;
      case "set-enabled":
        openDialog("修改账号状态", `<form id="set-enabled" data-id="${id}" data-enabled="${button.dataset.enabled}"><p>确认${button.dataset.enabled === "true" ? "启用" : "停用"}账号「${escape(value)}」？停用不会删除历史记录。</p><p class="error" role="alert"></p><button type="submit" class="button primary">确认</button></form>`);
        break;
      case "plan-trace": {
        const current = revision;
        button.disabled = true;
        try {
          const trace = await api("/plans/" + id + "/trace");
          if (current === revision && button.isConnected) openDialog("规划过程", traceView(trace));
        } finally {
          button.disabled = false;
        }
        break;
      }
      case "open-plan":
        state.plan = await api("/plans/" + id);
        if (route() === "planner") await render(); else location.hash = "planner";
        break;
      case "create-dish":
        openDialog("添加菜品", dishForm(state.ingredients));
        break;
      case "edit-dish": {
        const dish = state.catalog.find(d => d.id === Number(id));
        if (dish) openDialog("编辑菜品", dishForm(state.ingredients, dish));
        break;
      }
      case "add-ingredient":
        if ($("#recipe-rows").children.length < 25) $("#recipe-rows").insertAdjacentHTML("beforeend", recipeRow(state.ingredients));
        break;
      case "remove-ingredient":
        if ($("#recipe-rows").children.length > 1) button.closest(".ingredient-row").remove();
        break;
      case "image":
        openDialog("上传菜品图片", `<form id="upload" data-id="${id}">
          <label class="field">图片（最多 5 MB）<input type="file" name="photo" accept="image/jpeg,image/png,image/webp" required></label>
          <div class="photo-preview upload-preview" data-upload-preview hidden><img alt="菜品图片预览"></div>
          <p class="caption">JPG、PNG 或 WebP，会自动裁正方向并按比例缩小。</p>
          <p class="error" role="alert"></p><button class="button primary" type="submit">上传</button></form>`);
        break;
    }
  } catch (error) {
    notice(error.message);
  }
});

window.addEventListener("hashchange", () => {
  if (dialog.open) dialog.close();
  window.scrollTo(0, 0);
  render();
});
if (state.token) {
  try {
    state.user = await api("/me");
    await initUser();
    await render();
  } catch (error) {
    clearSession();
    showLogin();
    notice(error.message);
  }
} else showLogin();
