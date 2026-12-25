// Actual-intake dashboard. No CDN, chart library, or new server dependency.
import { escape, num, MEALS, assessmentPresentation } from "./views.js?v=20261225-restore2";

export const HEALTH_PERIODS = [7, 14, 30];
const MACROS = [
  {key:"protein", label:"蛋白质", factor:4, color:"#537d62"},
  {key:"carbs", label:"碳水化合物", factor:4, color:"#d1a45a"},
  {key:"fat", label:"脂肪", factor:9, color:"#8295bb"}
];
const MEAL_COLORS = ["#d1a45a","#537d62","#8295bb"];
const STATUS = {attention:"需要关注", balanced:"参考范围内", incomplete:"记录待完善"};
const value = n => n != null && Number.isFinite(Number(n)) && Number(n) >= 0 ? Number(n) : null;
const sum = nums => nums.reduce((a,b)=>a+b,0);
const avg = nums => nums.length ? sum(nums)/nums.length : null;
const count = (meal, key) => value(meal.unknown?.[key]) || 0;
const dateText = date => date.slice(5);
const fmt = n => n == null ? "—" : num(n);
const pct = n => (Math.round(n*1000)/10).toLocaleString("zh-CN",{maximumFractionDigits:1})+"%";
const mealKeys = Object.keys(MEALS);

function summarizeDay(day) {
  const meals = mealKeys.map(key => {
    const m = day.meals?.[key] || {};
    const entries = value(m.entries) || 0;
    const known = entries > count(m,"kcal") && value(m.kcal) !== null;
    return {key, label:MEALS[key], entries, kcal:known ? value(m.kcal) : null,
      unknownEnergy: count(m,"kcal") > 0 || (entries > 0 && value(m.kcal) === null),
      skipped:Boolean(m.skipped), raw:m};
  });
  const completeMeals = meals.every(m=>m.entries>0);
  const anyKnownEnergy = meals.some(m=>m.kcal!==null);
  const energy = anyKnownEnergy ? sum(meals.map(m=>m.kcal ?? 0)) : null;
  const energyComplete = completeMeals && meals.every(m=>m.kcal!==null && !m.unknownEnergy);
  const macroComplete = completeMeals && MACROS.every(({key})=>
    meals.every(m=>count(m.raw,key)===0 && value(m.raw[key])!==null));
  const macroGrams = macroComplete
    ? Object.fromEntries(MACROS.map(({key})=>[key,sum(meals.map(m=>value(m.raw[key])))])) : null;
  const status = Object.prototype.hasOwnProperty.call(STATUS, day.assessment?.status) ? day.assessment.status : "incomplete";
  const presentation = assessmentPresentation(day.assessment);
  return {date:day.date, meals, energy, energyComplete, macroGrams, status, tone:presentation.tone, statusText:presentation.label,
    recorded:meals.some(m=>m.entries>0), estimated:value(day.assessment?.estimated) ??
      sum(meals.map(m=>value(m.raw.estimated)||0)),
    issues:Array.isArray(day.assessment?.issues) ? day.assessment.issues : []};
}

// All-day comparisons use complete, known records, not zeros for missing meals.
export function healthModel(stats, fallbackTargets = {}) {
  const points = (stats?.days || []).filter(d=>/^\d{4}-\d{2}-\d{2}$/.test(d.date)).map(summarizeDay);
  const fullEnergy = points.filter(d=>d.energyComplete);
  const fullMacros = points.filter(d=>d.macroGrams!==null);
  const range = stats?.insights?.reference?.kcal || fallbackTargets.ranges?.kcal;
  const min = value(range?.min), max = value(range?.max);
  const reference = min!==null && max!==null && max>=min && max>0 ? {min,max} : null;
  const knownMacroMeals = points.flatMap(d=>d.meals.filter(m=>m.entries>0 && !m.skipped &&
    MACROS.every(({key})=>count(m.raw,key)===0 && value(m.raw[key])!==null)));
  const completeGrams = Object.fromEntries(MACROS.map(({key})=>[key,sum(fullMacros.map(d=>d.macroGrams[key]))]));
  const completeMacroEnergy = sum(MACROS.map(({key,factor})=>completeGrams[key]*factor));
  const partialComposition = completeMacroEnergy===0 && knownMacroMeals.some(m=>MACROS.some(({key})=>value(m.raw[key])>0));
  const grams = partialComposition
    ? Object.fromEntries(MACROS.map(({key})=>[key,sum(knownMacroMeals.map(m=>value(m.raw[key])))]))
    : completeGrams;
  const macroEnergy = sum(MACROS.map(({key,factor})=>grams[key]*factor));
  const macros = MACROS.map(m=>({...m,grams:grams[m.key],fraction:macroEnergy>0 ? grams[m.key]*m.factor/macroEnergy : 0}));
  const totalMealEnergy = sum(fullEnergy.map(d=>d.energy));
  const meals = mealKeys.map((key,i)=>{
    const values=fullEnergy.map(d=>d.meals[i].kcal);
    return {key,label:MEALS[key],color:MEAL_COLORS[i],average:avg(values),fraction:totalMealEnergy>0 ? sum(values)/totalMealEnergy : 0};
  });
  const counts=Object.fromEntries(Object.keys(STATUS).map(s=>[s,points.filter(d=>d.status===s).length]));
  return {points,reference,fullEnergyDays:fullEnergy.length,fullMacroDays:fullMacros.length,
    averageEnergy:avg(fullEnergy.map(d=>d.energy)),macroEnergy,macros,partialComposition,knownMacroMeals:knownMacroMeals.length,meals,totalMealEnergy,counts,
    recordedDays:points.filter(d=>d.recorded).length,
    estimatedRecords:points.reduce((n,d)=>n+d.estimated,0),
    alerts:Array.isArray(stats?.insights?.alerts)?stats.insights.alerts:[]};
}

function statusLabel(d) {
  return !d.recorded ? "未记录" : d.statusText;
}
function dayDetail(d) {
  if (!d) return '<p class="caption">暂无日期数据。</p>';
  const dayTitle=d.energyComplete?"全天已记能量":"已知能量合计";
  return `<div class="health-day-heading"><div><div class="health-day-date">${escape(d.date)} <span class="health-pill health-pill--${d.tone}">${statusLabel(d)}</span></div>
      <div class="health-day-energy"><strong>${fmt(d.energy)}</strong>${d.energy!==null?' <small>kcal</small>':""}</div>
      <span class="caption">${d.energy===null?"暂无已知能量":dayTitle}${d.estimated?" · 含参考估算":""}</span></div>
      <a class="button" href="#records/${escape(d.date)}">查看明细 ›</a></div>
    <div class="health-day-meals">${d.meals.map(m=>`<div><span>${m.label}</span><strong>${!m.entries?"未记录":m.skipped?"未就餐":m.kcal===null?"未知":fmt(m.kcal)+(m.unknownEnergy?"＋未知":"")}</strong>${m.entries&&!m.skipped&&m.kcal!==null?'<small> kcal</small>':""}</div>`).join("")}</div>
    ${!d.energyComplete&&d.recorded?'<p class="caption">当天三餐能量记录尚未完整，已知合计不代表全天总量。</p>':""}
    ${d.issues.length?`<div class="health-day-issues">${d.issues.map(i=>`<span class="health-pill health-pill--${i.code?.endsWith("_low")?"low":"high"}">${escape(i.label)}</span>`).join("")}</div>`:""}`;
}
function initialIndex(model){
  for(let i=model.points.length-1;i>=0;i--) if(model.points[i].recorded) return i;
  return Math.max(0,model.points.length-1);
}

function composition(model) {
  if (!model.macroEnergy) return `<div class="health-chart-empty"><strong>暂无完整的营养构成数据</strong><p>记录含蛋白质、碳水和脂肪数据的餐食后即可查看。</p></div>`;
  let end=0;
  const segments=model.macros.map(m=>{
    const start=end;
    end+=m.fraction*100;
    return `${m.color} ${start.toFixed(4)}% ${end.toFixed(4)}%`;
  });
  const aria=model.macros.map(m=>`${m.label} ${pct(m.fraction)}`).join("，");
  return `<div class="health-composition">
    <div class="health-donut" role="img" aria-label="${escape(aria)}" style="--nutrition-donut:conic-gradient(${segments.join(",")})">
      <div><strong>${model.partialComposition ? model.knownMacroMeals+" 餐" : model.fullMacroDays+" 天"}</strong><span>${model.partialComposition?"已知营养记录":"完整营养记录"}</span></div>
    </div>
    <ul class="health-nutrient-list">${model.macros.map(m=>`<li><span class="health-swatch" style="background:${m.color}"></span><div><strong>${m.label}</strong><small>${model.partialComposition ? "已记合计 "+fmt(m.grams) : "日均 "+fmt(m.grams/model.fullMacroDays)} g</small></div><b>${pct(m.fraction)}</b></li>`).join("")}</ul>
  </div>`;
}
function mealDistribution(model){
  if(!model.fullEnergyDays) return '<div class="health-chart-empty"><strong>暂无全天完整能量记录</strong><p>三餐均有明确记录且能量已知后，可比较各餐的能量分布。</p></div>';
  return `<div class="health-meal-bars">${model.meals.map(m=>`<div class="health-meal-bar"><div class="health-meal-bar-title"><span>${m.label}</span><span><strong>${fmt(m.average)}</strong> kcal ${model.totalMealEnergy>0?`<small> · ${pct(m.fraction)}</small>`:""}</span></div><div class="health-bar-track"><div style="width:${Math.max(0,Math.min(100,m.fraction*100))}%;background:${m.color}"></div></div></div>`).join("")}</div>`;
}

function healthAlerts(model, period) {
  if (!model.alerts.length) return `<div class="health-no-alert"><strong>暂无连续两日的同类提醒</strong><p>${model.recordedDays?"可在日期状态中查看单日记录情况。":"添加实际就餐记录后即可查看趋势提醒。"}</p></div>`;
  return `<div class="health-alert-list">${model.alerts.map(a=>`<article class="intake-tone--${a.code?.endsWith("_low")?"low":"high"}"><div class="health-alert-title"><span>!</span><strong>连续 ${escape(a.days)} 天 · ${escape(a.label)}</strong></div><p class="caption">${escape(a.start)} 至 ${escape(a.end)}（所选 ${period} 天内）</p><p>${escape(a.detail)}</p><p>${escape(a.guidance)}</p></article>`).join("")}</div>`;
}

export function healthView(stats, period=7, targets={}) {
  const m=healthModel(stats,targets);
  const latest=m.points[initialIndex(m)];
  const dates=m.points.length?`${m.points[0].date} — ${m.points.at(-1).date}`:"";
  return `<div class="health-page">
    <div class="pagehead health-pagehead"><div><h1>饮食健康观察</h1><p>查看实际饮食趋势与营养构成</p></div><a class="button" href="#records">饮食记录 ›</a></div>
    <section class="health-overview">
      <div class="health-period-row"><div><span class="caption">统计日期</span><strong>${escape(dates)}</strong></div><div class="health-period" role="group" aria-label="统计周期">${HEALTH_PERIODS.map(n=>`<button type="button" data-action="health-period" data-value="${n}" aria-pressed="${n===period}">${n}天</button>`).join("")}</div></div>
      <div class="health-overview-grid">
        <div class="health-kpi"><span>日均记录能量</span><strong>${fmt(m.averageEnergy)} ${m.averageEnergy!==null?"<small>kcal</small>":""}</strong><span>按能量记录完整日计算</span></div>
        <div class="health-kpi"><span>完整能量记录</span><strong>${m.fullEnergyDays}<small> / ${m.points.length} 天</small></strong><span>${m.recordedDays} 天有就餐记录</span></div>
        <div class="health-kpi"><span>需关注日期</span><strong>${m.counts.attention}<small> 天</small></strong><span>参考范围偏离或饮食提醒</span></div>
      </div>
    </section>
    <section class="card health-trend"><div class="sectionhead"><div><h2>每日能量趋势</h2><p class="caption">实际记录与当前画像参考区间</p></div>${m.reference?`<div class="health-reference"><span>参考区间</span><strong>${fmt(m.reference.min)}–${fmt(m.reference.max)}</strong><span>kcal</span></div>`:""}</div>
      <canvas class="health-energy-chart" data-health-chart role="img" aria-label="每日实际记录能量折线图，横轴为日期，纵轴为 kcal，点击图表或使用日期选择框查看明细。">当前浏览器不支持图表，可通过下方日期选择查看记录值。</canvas>
      <div class="health-chart-legend"><span><i class="health-line-key"></i>完整全天记录</span><span><i class="health-point-key"></i>部分已知记录（虚线）</span>${m.reference?'<span><i class="health-band-key"></i>参考区间</span>':""}</div>
      <p class="caption health-trend-note">未记录或能量完全未知的日期不绘制点；部分记录以虚线表示已知合计，不与完整日期连线。</p>
      <div class="health-day-picker"><label for="health-selected-day">查看日期</label><select id="health-selected-day" data-health-date ${m.points.length?"":"disabled"}>${m.points.map((d,i)=>`<option value="${i}" ${i===initialIndex(m)?"selected":""}>${escape(d.date)} · ${statusLabel(d)}</option>`).join("")}</select></div>
      <div data-health-detail aria-live="polite" class="health-day-detail">${dayDetail(latest)}</div>
    </section>
    <div class="health-dashboard-grid">
      <section class="card health-composition-card"><div class="sectionhead"><div><h2>营养供能构成</h2><p class="caption">${m.partialComposition?"已知营养餐次的三大营养素":"完整营养记录日的三大营养素"}</p></div></div>
        ${composition(m)}<p class="caption health-chart-note">${m.partialComposition?"仅统计三大营养素均已知的餐次，不作为全天完整摄入。": "按蛋白质、碳水、脂肪各自的供能计算占比，不按克数直接计算。"}${m.estimatedRecords?"所选周期含参考估算记录。":""}</p></section>
      <section class="card health-meal-card"><div class="sectionhead"><div><h2>三餐能量分布</h2><p class="caption">完整能量记录日的各餐日均值</p></div></div>
        ${mealDistribution(m)}<p class="caption health-chart-note">${m.fullEnergyDays?("根据 "+m.fullEnergyDays+" 天完整记录统计早餐、午餐、晚餐的能量占比。"):"不将未记录餐次当作零摄入。"}</p></section>
    </div>
    <section class="card health-status-card"><div class="sectionhead"><div><h2>每日饮食状态</h2><p class="caption">点击日期查看实际就餐记录</p></div></div>
      <div class="health-status-legend">${Object.entries(STATUS).map(([s,label])=>`<span class="health-pill health-pill--${s}">${label} · ${m.counts[s]} 天</span>`).join("")}</div>
      <div class="health-calendar">${m.points.map(d=>`<a href="#records/${escape(d.date)}" class="health-calendar-day health-pill--${d.tone}" aria-label="${escape(d.date)} ${statusLabel(d)}" title="${escape(d.date)}：${escape(d.issues.map(i=>i.label).join("、")||statusLabel(d))}"><strong>${escape(dateText(d.date))}</strong><span>${d.recorded?(d.tone==="high"?"偏高":d.tone==="low"?"偏低":d.status==="attention"?"关注":d.status==="balanced"?"参考内":"待完善"):"未记录"}</span></a>`).join("")}</div>
      <p class="caption health-chart-note">红色为偏高或需关注，橙色为偏低；绿色表示已记录指标在参考范围内。</p>
    </section>
    <section class="card health-reminder-card"><div class="sectionhead"><h2>饮食趋势提醒</h2></div>${healthAlerts(m,period)}</section>
  </div>`;
}

// Render with device-pixel-ratio-aware Canvas; chart has a separate date selector
// and textual day breakdown for keyboard / screen-reader access.
const niceStep = n => {
  const power=10**Math.floor(Math.log10(Math.max(n,1)));
  return ([1,2,2.5,5,10].find(s=>s*power>=n)||10)*power;
};
export function trendGeometry(model,w,h) {
  const left=w<360?41:47, right=23, top=15, bottom=34;
  const upper=Math.max(100,model.reference?.max||0,...model.points.map(d=>d.energy??0));
  const step=niceStep(upper/4);
  const max=Math.ceil(upper/step)*step;
  const plotW=Math.max(1,w-left-right),plotH=Math.max(1,h-top-bottom);
  const x=i=>model.points.length<=1?left+plotW/2:left+i*plotW/(model.points.length-1);
  const y=n=>top+plotH-(n/max)*plotH;
  return {left,right,top,bottom,step,max,plotW,plotH,x,y};
}
export function drawEnergyChart(canvas,model,selected) {
  const rect=canvas.getBoundingClientRect();
  const w=Math.round(rect.width),h=Math.round(rect.height);
  if(w<50||h<50) return null;
  const dpr=Math.min(3,Math.max(1,globalThis.devicePixelRatio||1));
  canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);
  const ctx=canvas.getContext("2d");
  if(!ctx) return null;
  ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,w,h);
  const g=trendGeometry(model,w,h);
  const {left,top,step,max,plotW,plotH,x,y}=g;
  if(model.reference){
    ctx.fillStyle="#e7f0df";
    ctx.fillRect(left,y(model.reference.max),plotW,y(model.reference.min)-y(model.reference.max));
  }
  ctx.font="11px system-ui, sans-serif";ctx.textAlign="right";ctx.textBaseline="middle";
  for(let tick=0;tick<=max+step/1000;tick+=step){
    const yy=y(tick);
    ctx.strokeStyle="#dce3d8";ctx.lineWidth=1;ctx.setLineDash([3,3]);
    ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(left+plotW,yy);ctx.stroke();
    ctx.setLineDash([]);ctx.fillStyle="#647367";ctx.fillText(String(Math.round(tick)),left-7,yy);
  }
  if(model.points.length){
    const interval=Math.max(1,Math.ceil((model.points.length-1)/Math.max(1,Math.floor(plotW/46))));
    ctx.textAlign="center";ctx.textBaseline="top";ctx.fillStyle="#647367";
    const ticks=[];
    for(let i=0;i<model.points.length;i+=interval) ticks.push(i);
    const last=model.points.length-1;
    if(ticks.at(-1)!==last){
      if(ticks.length>1&&x(last)-x(ticks.at(-1))<35)ticks.pop();
      ticks.push(last);
    }
    ticks.forEach(i=>ctx.fillText(dateText(model.points[i].date),x(i),top+plotH+11));
  }
  if(model.points[selected]){
    ctx.strokeStyle="#a4ad9f";ctx.lineWidth=1;ctx.setLineDash([4,4]);ctx.beginPath();
    ctx.moveTo(x(selected),top);ctx.lineTo(x(selected),top+plotH);ctx.stroke();ctx.setLineDash([]);
  }
  ctx.lineWidth=2.3;ctx.strokeStyle="#537d62";ctx.lineJoin="round";ctx.lineCap="round";ctx.beginPath();
  let previous=null;
  model.points.forEach((d,i)=>{
    if(!d.energyComplete){previous=null;return;}
    if(previous!==null)ctx.lineTo(x(i),y(d.energy));
    else ctx.moveTo(x(i),y(d.energy));
    previous=i;
  });ctx.stroke();
  ctx.strokeStyle="#b8873f";ctx.lineWidth=1.7;ctx.setLineDash([5,4]);ctx.beginPath();
  previous=null;
  model.points.forEach((d,i)=>{
    if(d.energyComplete||d.energy===null){previous=null;return;}
    if(previous!==null)ctx.lineTo(x(i),y(d.energy));
    else ctx.moveTo(x(i),y(d.energy));
    previous=i;
  });ctx.stroke();ctx.setLineDash([]);
  model.points.forEach((d,i)=>{
    if(d.energy===null)return;
    const over=model.reference&&(d.energy<model.reference.min||d.energy>model.reference.max);
    const color=d.energyComplete?(over?(d.energy<model.reference.min?"#b8873f":"#a44a3f"):"#537d62"):"#b8873f";
    const xx=x(i),yy=y(d.energy);
    if(i===selected){
      ctx.beginPath();ctx.arc(xx,yy,8,0,Math.PI*2);ctx.fillStyle="#fdfcf6";ctx.fill();ctx.strokeStyle=color;ctx.lineWidth=1.6;ctx.stroke();
    }
    ctx.beginPath();ctx.arc(xx,yy,4,0,Math.PI*2);ctx.fillStyle=d.energyComplete?color:"#fffefa";ctx.fill();ctx.strokeStyle=color;ctx.lineWidth=1.8;ctx.stroke();
  });
  if(!model.points.some(d=>d.energy!==null)){
    ctx.fillStyle="#657469";ctx.textAlign="center";ctx.textBaseline="middle";ctx.font="13px system-ui, sans-serif";
    ctx.fillText("暂无已知能量记录",left+plotW/2,top+plotH/2);
  }
  return g;
}
export function mountHealthChart(root,stats,targets={}) {
  const canvas=root.querySelector("[data-health-chart]");
  const select=root.querySelector("[data-health-date]");
  const detail=root.querySelector("[data-health-detail]");
  if(!canvas||!select||!detail)return ()=>{};
  const model=healthModel(stats,targets);
  let index=initialIndex(model), geometry=null;
  const draw=()=>{geometry=drawEnergyChart(canvas,model,index);};
  const update=i=>{
    if(!Number.isInteger(i)||i<0||i>=model.points.length)return;
    index=i;select.value=String(index);detail.innerHTML=dayDetail(model.points[index]);draw();
  };
  const change=()=>update(Number(select.value));
  const click=e=>{
    if(!geometry||!model.points.length)return;
    const offset=e.clientX-canvas.getBoundingClientRect().left;
    const nearest=model.points.length===1?0:Math.round((offset-geometry.left)/geometry.plotW*(model.points.length-1));
    update(Math.max(0,Math.min(model.points.length-1,nearest)));
  };
  select.addEventListener("change",change);
  canvas.addEventListener("click",click);
  const observer=typeof ResizeObserver==="function"?new ResizeObserver(draw):null;
  observer?.observe(canvas);
  if(!observer)window.addEventListener("resize",draw);
  draw();
  return ()=>{observer?.disconnect();if(!observer)window.removeEventListener("resize",draw);
    select.removeEventListener("change",change);canvas.removeEventListener("click",click);};
}
