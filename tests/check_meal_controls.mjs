import assert from "node:assert/strict";
import {planOutput, recordDayView, logForm, actualRecordForm, intakeAlerts} from "../frontend/views.js";
import {healthModel,healthView,drawEnergyChart} from "../frontend/health.js";
const date="2026-12-25";
const nutrients={kcal:600,protein:25,carbs:80,fat:20};
const mk=(meal,id)=>({meal,dish_id:id,name:"测试菜品"+id,flavor:"清淡",grams:400,portions:1,standard_grams:400,ingredients:[],nutrients});
const adjustment={direction:"high",days:2,reason:"近期连续 2 天的实际记录显示能量偏高。",summary:"为避免继续向同一方向偏离，本次暂不采用全天多吃一点的偏好。",requested_energy_center:2200,applied_energy_center:2000};
const plan={id:"fixture",status:"matched",meals:[mk("breakfast",1),mk("lunch",2),mk("dinner",3)],
    totals:{kcal:1800,protein:75,carbs:240,fat:60},targets:{ranges:{}},search:{eligible_dishes:5,combinations:4},
    explanation_detail:{global:[],meals:[],review:[],coverage:""},replacement:{meal:"lunch"},history_adjustment:adjustment};
const html=planOutput(plan);
assert.equal((html.match(/data-action="replace-meal"/g)||[]).length,3);
assert.ok(html.includes("已更换午餐，其他餐次及用量保持不变"));
assert.ok(html.includes("已结合近期饮食调整方案")&&html.includes("连续 2 天")&&html.includes("暂不采用")&&html.includes("原规划中心"));
assert.equal((planOutput({...plan,meals:[plan.meals[1],plan.meals[2]],skipped_meals:["breakfast"]}).match(/data-action="replace-meal"/g)||[]).length,2);
const recorded={entries:1,...nutrients,unknown:{}};
const skipped={...recorded,kcal:0,protein:0,carbs:0,fat:0,skipped:true};
const missing={entries:0,kcal:0,protein:0,carbs:0,fat:0,unknown:{}};
const day={date,total:plan.totals,meals:{breakfast:recorded,lunch:recorded,dinner:recorded},assessment:{status:"attention",complete:true,issues:[]}};
const stats={days:[{...day,date:"2026-12-24"},day],totals:plan.totals,records:6,unknown:{},insights:{alerts:[{code:"kcal_high",days:2,label:"能量偏高"}]}};
const records={items:[],page:1,size:12,total:0};
const detail=recordDayView(records,{...stats,days:[day]},date,date);
for(const view of [detail,logForm(plan.meals[0],date,plan.id),actualRecordForm([],date)]){
 assert.ok(!/confirm_complete|meal-completion|确认完成|取消完成|本餐所有食物已记录完整/.test(view));
}
assert.ok(intakeAlerts(stats.insights).includes("连续 2 天 · 能量偏高"));
const model=healthModel(stats);
assert.equal(model.fullEnergyDays,2);
assert.equal(model.fullMacroDays,2);
assert.ok(healthView(stats).includes("conic-gradient"));
const commands=[];const ctx=new Proxy({},{get(_o,k){return (...args)=>commands.push([k,...args]);},set(){return true;}});
const canvas={getBoundingClientRect:()=>({width:320,height:232}),getContext:()=>ctx};
drawEnergyChart(canvas,model,1);
assert.ok(commands.some(([k])=>k==="arc"));
const partial={...day,meals:{breakfast:recorded,lunch:missing,dinner:missing},assessment:{status:"incomplete",complete:false,issues:[]}};
const partialStats={...stats,days:[partial]};
const pm=healthModel(partialStats);
assert.equal(pm.fullEnergyDays,0);
assert.equal(pm.fullMacroDays,0);
assert.equal(pm.points[0].energy,600);
assert.ok(pm.partialComposition&&pm.knownMacroMeals===1);
assert.ok(healthView(partialStats).includes("conic-gradient")&&healthView(partialStats).includes("已知营养餐次"));
assert.equal(healthModel({...stats,days:[{...day,meals:{breakfast:recorded,lunch:recorded,dinner:skipped}}]}).fullEnergyDays,1);
console.log("Replacement, restored adjustment reminders, automatic health statistics, graph fallback and removed confirmation controls passed.");
