import assert from "node:assert/strict";
import { planOutput, traceView, recordsView, actualRecordForm, loginView, logForm, quantityFactor,
  catalogView, usersView, roleForm } from "../frontend/views.js";

const nutrients = { kcal: 600, protein: 25, carbs: 70, fat: 20 };
const meals = ["breakfast", "lunch", "dinner"].map(meal => ({
  meal, dish_id: 1, name: "测试菜品", flavor: "清淡", ingredients: [], grams: 100, nutrients,
}));
const common = { status: "matched", meals, totals: nutrients, targets: { ranges: {} },
  search: { eligible_dishes: 300, combinations: 10 },
  explanation_detail: { global: ["测试说明"], meals: [], coverage: "测试复核", review: [] },
  explanation_diagnostics: { state: "ok" },
  intent: { interpreter: "deepseek", semantic_diagnostics: { state: "ok" } },
};
const normal = planOutput(common);
const trace = traceView({message:"<img>", tool_calls:["plan_meals","review_plan"], search:common.search,
  review:[{scope:"晚餐",rule:"省略",actual:"<script>",status:"met"}]});
assert.ok(trace.includes("筛选组合 → 复核结果") && trace.includes("已满足") && trace.includes("300 道"));
assert.ok(trace.includes("&lt;img&gt;") && !trace.includes("<script>"));
assert.ok(traceView({status:"pending"}).includes("正在同步"));
assert.ok(normal.includes("营养区间达标"));
assert.equal((normal.match(/data-action="log-plan"/g) || []).length, 3);
const partial = planOutput({...common, status: "partial", skipped_meals: ["breakfast"], meals: meals.slice(1)});
assert.ok(partial.includes("部分餐次方案"));
assert.ok(partial.includes("本餐未规划"));
assert.ok(partial.includes('data-action="log-skipped" data-meal="breakfast"'));
assert.equal((partial.match(/data-action="log-plan"/g) || []).length, 2);
for (const marker of ["需求解析", "DeepSeek 返回响应", "查看原话如何处理", "DeepSeek 根据实际三餐"])
  assert.ok(!partial.includes(marker) && !normal.includes(marker));

const record = { id: 1, record_source: "manual", record_kind: "custom", dish_name: "自定义餐食<script>",
  eaten_on:"2026-12-18", meal:"lunch", grams:null, amount_note:"半碗", kcal:null, protein:null, carbs:null, fat:null };
const skipped = {...record, id:2, record_kind:"skipped", dish_name:"未进食", meal:"breakfast", kcal:0, grams:0};
const zero = {entries:0, kcal:0, protein:0, carbs:0, fat:0};
const stats = {recorded_days:1, records:2, totals:{kcal:0,protein:0,carbs:0,fat:0}, unknown:{kcal:1},
  days:[{date:record.eaten_on, meals:{breakfast:{...zero,entries:1,skipped:true},
    lunch:{...zero,entries:1,unknown:{kcal:1}},dinner:zero},total:zero}]};
const rows = recordsView({items:[record,skipped],total:2,page:1,size:8},stats,{items:[],total:0,page:1,size:8});
assert.ok(rows.includes("<th>食用量</th>"), "就餐明细应显示食用量");
for (const marker of ["从菜品库记一餐", "自定义记餐", "修改", "未进食", "未知", "上方仅汇总已知数值", "半碗",
                       'data-source="manual"', "&lt;script&gt;"])
  assert.ok(rows.includes(marker),marker);
assert.ok(!rows.includes("<script>"));
const form = actualRecordForm([{id:1,meal:"lunch",name:"菜品甲",grams:300}],record.eaten_on,record);
for (const marker of ["选择菜品库菜品","自定义餐食","整餐未进食","实际吃了什么","营养数据","保存修改","半碗","&lt;script&gt;"])
  assert.ok(form.includes(marker),marker);
assert.ok(actualRecordForm([],record.eaten_on,null,"breakfast","skipped").includes('value="skipped" selected'));
assert.ok(loginView().includes("登录工作台"));
assert.ok(loginView().includes('href="#register"'));
const signup = loginView(true);
assert.ok(signup.includes('id="register"') && signup.includes("确认密码") && signup.includes('href="#login"'));
assert.ok(!signup.includes('name="role"'));
const dish = {id:1,meal:"lunch",name:"测试菜品",grams:300,kcal:400};
const catalog = logForm(dish,record.eaten_on);
for (const html of [catalog, form]) {
  assert.ok(html.includes('name="meal_photo"') && html.includes("仅自己可见"));
}
const withPhoto = {...record, has_photo:true};
const photoRows = recordsView({items:[withPhoto],total:1,page:1,size:8},stats,{items:[],total:0,page:1,size:8});
assert.ok(photoRows.includes('data-action="view-photo"') && !rows.includes('data-action="view-photo"'));
assert.ok(actualRecordForm([],record.eaten_on,withPhoto).includes("data-record-photo"));
for (const marker of ["半碗","两碗","按克数填写","data-quantity-preview","data-standard-kcal"])
  assert.ok(catalog.includes(marker), marker);
assert.ok(!catalog.includes("0.8碗"));
assert.equal(quantityFactor("half:碗"),0.5);
assert.equal(quantityFactor("two:碗"),2);
const estimate = {...record,grams:150,kcal:250,estimate:{fields:["grams","kcal"],source:"本地参考",basis:"典型份量"}};
const estimatedRows = recordsView({items:[estimate],total:1,page:1,size:8},{...stats,estimated_records:1},{items:[],total:0,page:1,size:8});
assert.ok(estimatedRows.includes("约 150 g") && estimatedRows.includes("约 250 kcal"));
assert.ok(estimatedRows.includes("本地参考估算") && estimatedRows.includes("汇总含参考估算值"));
assert.ok(actualRecordForm([dish],record.eaten_on,estimate).includes('name="estimate_missing"'));
const dishes = { items: [{...dish, ingredients: []}], total: 1, page: 1, size: 6 };
const management = catalogView({user: {role: "dish_admin"}, filter: {}}, dishes);
const browsing = catalogView({user: {role: "member"}, filter: {}}, dishes);
const matches = catalogView({user: {role: "member"}, filter: {}}, {...dishes, search_mode:"semantic"});
assert.ok(matches.includes("匹配相近菜品") && !management.includes("匹配相近菜品"));
for (const action of ["create-dish", "edit-dish", "image"]) {
  assert.ok(management.includes(`data-action="${action}"`));
  assert.ok(!browsing.includes(`data-action="${action}"`));
}
assert.ok(!management.includes("记录这道菜") && browsing.includes("记录这道菜"));
const roles = {member: "普通用户", dish_admin: "菜品管理员", user_admin: "用户管理员"};
const current = {id: 1, role: "user_admin", username: "manager", enabled: true};
const list = user => usersView({user: current}, {items: [user], total: 1, page: 1, size: 20});
assert.ok(!list(current).includes('data-action="set-role"'));
assert.ok(!list(current).includes('data-action="set-enabled"'));
for (const [role, label] of Object.entries(roles)) {
  const user = {id: 2, username: "<other>", role, enabled: true};
  const html = list(user);
  assert.ok(html.includes(label) && html.includes("&lt;other&gt;"));
  for (const action of ["set-role", "reset-password", "set-enabled"])
    assert.ok(html.includes(`data-action="${action}"`));
  const editor = roleForm(user);
  assert.ok(editor.includes("&lt;other&gt;") && !editor.includes("<other>"));
  for (const candidate of Object.keys(roles))
    assert.equal(editor.includes(`value="${candidate}"`), candidate !== role);
}
console.log("Frontend rendering checks passed.");
const { recordDayView } = await import("../frontend/views.js");
const day = recordDayView({items:[withPhoto,skipped],total:2,page:1,size:12},
  {...stats, records:2}, record.eaten_on, record.eaten_on);
for (const marker of ['href="#records"', 'class="card day-meal"', 'id="record-date"', 'data-meal="lunch"',
  'data-action="view-photo"', 'data-action="edit-record"', 'data-action="delete-record"', 'meal-thumb', '半碗', '未进食'])
  assert.ok(day.includes(marker), marker);
assert.ok(!day.includes("<script>"));
assert.ok(rows.includes('href="#records/'+record.eaten_on+'"'));
assert.ok(photoRows.includes("responsive-table records-table"));
const dated = actualRecordForm([], "2026-12-23", null, "lunch", "custom", "2026-12-18");
assert.ok(dated.includes('name="eaten_on" type="date" value="2026-12-18" max="2026-12-23"'));
assert.ok(dated.includes('value="lunch" selected'));
const imgDish = {...dish, ingredients:[], image_url:"/images/dish-1.jpg"};
assert.ok(catalogView({user:{role:"member"},filter:{}},{...dishes,items:[imgDish]}).includes('class="image-open" data-action="view-photo"'));
console.log("Mobile date, record card and image markup checks passed.");
