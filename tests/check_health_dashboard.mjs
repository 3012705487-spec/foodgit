import assert from "node:assert/strict";
import { healthModel, healthView, drawEnergyChart, mountHealthChart, trendGeometry } from "../frontend/health.js";

const missing = {entries:0,kcal:0,protein:0,carbs:0,fat:0,unknown:{}};
const meal = (kcal = 600) => ({entries:1,kcal,protein:30,carbs:70,fat:20,unknown:{},estimated:0});
const unknown = {...meal(0),unknown:{kcal:1,protein:1,carbs:1,fat:1}};
const skipped = {...meal(0),protein:0,carbs:0,fat:0,skipped:true};
const issue = {code:"kcal_high",label:"能量偏高",detail:"参考范围偏高",guidance:"核对实际记录。"};
const day=(n,b,l,d,status="incomplete",issues=[])=>({date:`2026-12-${String(n).padStart(2,"0")}`,
  meals:{breakfast:b,lunch:l,dinner:d},assessment:{status,estimated:0,issues}});
const data={days:[
  day(19,meal(500),meal(700),meal(600),"balanced"),
  day(20,meal(700),meal(900),meal(800),"attention",[issue]),
  day(21,missing,missing,missing),
  day(22,meal(350),unknown,missing),
  day(23,skipped,meal(900),meal(600),"attention"),
  day(24,unknown,unknown,unknown),
  day(25,meal(700),meal(900),meal(800),"attention",[issue])
],insights:{reference:{kcal:{min:1700,max:2100}},alerts:[{...issue,days:2,start:"2026-12-24",end:"2026-12-25"}]}};
const m=healthModel(data);
assert.equal(m.fullEnergyDays,4);
assert.equal(m.fullMacroDays,4);
assert.equal(m.recordedDays,6);
assert.equal(m.averageEnergy,(1800+2400+1500+2400)/4);
assert.equal(m.points[2].energy,null);
assert.equal(m.points[3].energy,350);
assert.equal(m.points[3].energyComplete,false);
assert.equal(m.points[4].meals[0].kcal,0);
assert.equal(m.points[4].energyComplete,true);
assert.equal(m.points[5].energy,null);
assert.equal(m.counts.attention,3);
assert.equal(m.counts.incomplete,3);
assert.equal(m.counts.balanced,1);
assert.ok(Math.abs(m.macros.reduce((s,x)=>s+x.fraction,0)-1)<1e-9);
const macroHours=m.macros.map(x=>x.grams*x.factor);
assert.ok(Math.abs(m.macros[0].fraction-macroHours[0]/m.macroEnergy)<1e-9);
assert.ok(Math.abs(m.meals.reduce((s,x)=>s+x.fraction,0)-1)<1e-9);
assert.equal(m.meals[0].average,(500+700+0+700)/4);
const html=healthView(data,7);
assert.ok(html.includes("饮食健康观察") && html.includes("营养供能构成") && html.includes("conic-gradient"));
assert.ok(html.includes("data-action=\"health-period\" data-value=\"14\"") && html.includes("data-value=\"30\""));
assert.ok(html.includes("2,025") && html.includes("参考区间") && html.includes("连续 2 天 · 能量偏高"));
assert.ok(html.includes('href="#records/2026-12-21"') && html.includes("health-pill--incomplete"));
assert.ok(healthView({days:[day(1,missing,missing,missing)],insights:{alerts:[]}}).includes("暂无完整的营养构成数据"));
assert.equal(healthModel({days:[day(1,missing,missing,missing)]}).averageEnergy,null);
const zero=healthModel({days:[day(1,skipped,skipped,skipped)]});
assert.equal(zero.averageEnergy,0);
assert.equal(zero.macroEnergy,0);
assert.ok(!healthView({days:[day(1,skipped,skipped,skipped)]}).includes("conic-gradient"));
const escaped=healthView({...data,insights:{...data.insights,alerts:[{...issue,label:"<script>"}]}});
assert.ok(escaped.includes("&lt;script&gt;")&&!escaped.includes("<script>"));

// Test the drawing routine and selection without requiring a browser or npm dependency.
const ops=[];
const ctx=new Proxy({},{
  get(_o,prop){return (...args)=>ops.push([prop,...args]);},
  set(o,k,v){o[k]=v;return true;}
});
const listeners={};
const rect={left:0,width:320,height:232};
const canvas={getBoundingClientRect:()=>rect,getContext:()=>ctx,addEventListener:(k,f)=>{listeners[k]=f;},
  removeEventListener:k=>delete listeners[k]};
const select={value:"6",addEventListener:(k,f)=>{listeners[k]=f;},removeEventListener:k=>delete listeners[k]};
const detail={innerHTML:""};
globalThis.window={addEventListener:(k,f)=>{listeners[k]=f;},removeEventListener:k=>delete listeners[k]};
const root={querySelector:s=>({"[data-health-chart]":canvas,"[data-health-date]":select,"[data-health-detail]":detail}[s])};
const g=drawEnergyChart(canvas,m,1);
assert.ok(g.x(0)>=g.left && g.x(6)<=rect.width && g.y(2400)>=g.top);
assert.ok(ops.some(x=>x[0]==="fillRect") && ops.some(x=>x[0]==="arc"));
const linePaths=ops.filter(x=>x[0]==="lineTo");
assert.ok(linePaths.length>0);
const dispose=mountHealthChart(root,data);
listeners.click({clientX:g.x(3)});
assert.equal(select.value,"3");
assert.ok(detail.innerHTML.includes("2026-12-22")&&detail.innerHTML.includes("350")&&detail.innerHTML.includes("未知"));
select.value="2";listeners.change();
assert.ok(detail.innerHTML.includes("暂无已知能量"));
dispose();
assert.equal(Object.keys(listeners).length,0);
const long=healthModel({days:Array.from({length:30},(_,i)=>day(i+1,meal(500),meal(600),meal(700)))});
assert.ok(trendGeometry(long,270,232).x(29)<270);
console.log("Health dashboard aggregation, missing/unknown/zero distinction, chart geometry and drawing, period controls, date selection, and rendering checks passed.");
