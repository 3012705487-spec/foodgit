// Exercise the real app.js request/routing code with a minimal DOM and API fixture.
// This is a JS integration check, not a visual browser/WebView test.
import assert from "node:assert/strict";

const date = "2026-12-18";
const otherDate = "2026-12-17";
const today = "2026-12-23";
const nutrient = {kcal:0, protein:0, carbs:0, fat:0};
const meal = {entries:0, ...nutrient};
const calls = [];
const events = {};
const windowEvents = {};
const node = () => ({innerHTML:"", hidden:false, dataset:{}, querySelectorAll:()=>[], querySelector:()=>null});
const main = node(), nav = node(), account = node(), brand = node(), toast = node();
const dialog = {...node(), open:false, close(){this.open=false;}, replaceChildren(){}};
const nodes = {"#content":main, "#navigation":nav, "#account":account, ".brand":brand, "#toast":toast, "#dialog":dialog};
globalThis.document = {body:{dataset:{}}, querySelector:sel=>nodes[sel]||null, addEventListener:(name,fn)=>events[name]=fn};
globalThis.location = {hash:"#records/"+date};
globalThis.history = {replaceState:(_a,_b,hash)=>{location.hash=hash;}};
globalThis.window = {addEventListener:(name,fn)=>windowEvents[name]=fn, scrollTo(){}};
globalThis.sessionStorage = {getItem:()=> "test-token", setItem(){}, removeItem(){}};
globalThis.fetch = async (url) => {
  calls.push(url);
  const u = new URL(url,"http://fixture");
  const q = u.searchParams;
  let data;
  switch(u.pathname) {
    case "/api/me": data={role:"member",username:"demo",id:1}; break;
    case "/api/profile": data={display_name:"测试"}; break;
    case "/api/targets": data={}; break;
    case "/api/health": data={date:today}; break;
    case "/api/ingredients": data=[]; break;
    case "/api/stats": {
      const selected=q.get("end")||today;
      data={days:[{date:selected, meals:{breakfast:{...meal,entries:1},lunch:meal,dinner:meal},total:nutrient}],
            records:14,recorded_days:1,unknown:{},totals:nutrient,estimated_records:0};
      break;
    }
    case "/api/records": {
      const selected=q.get("eaten_on")||today;
      data={items:[{id:1,record_source:"manual",record_kind:"custom",dish_name:"测试餐食",
              eaten_on:selected,meal:"breakfast",grams:100,kcal:100}],total:14,page:+q.get("page")||1,size:+q.get("size")||8};
      break;
    }
    case "/api/plans": data={items:[],total:0,page:1,size:8}; break;
    default: throw Error("Unexpected route "+url);
  }
  return new Response(JSON.stringify(data), {headers:{"Content-Type":"application/json"}});
};
await import("../frontend/app.js");
assert.equal(document.body.dataset.role,"member");
assert.ok(nav.innerHTML.includes('class="nav-icon"'));
assert.ok(main.innerHTML.includes('当天饮食记录'));
assert.ok(main.innerHTML.includes(date));
assert.ok(calls.some(url=>url.includes("/api/records?") && url.includes("eaten_on="+date) && url.includes("page=1")));
assert.ok(calls.some(url=>url.includes("/api/stats?") && url.includes("days=1") && url.includes("end="+date)));
assert.ok(!calls.some(url=>url.startsWith("/api/plans")));
await events.click({target:{closest:()=>({disabled:false,dataset:{action:"page",scope:"dayRecords",page:"2"}})}});
assert.ok(calls.at(-2).includes("page=2") || calls.at(-1).includes("page=2"));
location.hash="#records/"+otherDate;
windowEvents.hashchange();
await new Promise(resolve=>setTimeout(resolve,20));
assert.ok(main.innerHTML.includes(otherDate));
assert.ok(calls.some(url=>url.includes("eaten_on="+otherDate) && url.includes("page=1")));
location.hash="#records";
windowEvents.hashchange();
await new Promise(resolve=>setTimeout(resolve,20));
assert.ok(main.innerHTML.includes("近 7 天摄入汇总"));
assert.ok(main.innerHTML.includes("规划历史"));
assert.ok(calls.some(url=>url === "/api/records?page=1"));
location.hash="#health";
windowEvents.hashchange();
await new Promise(resolve=>setTimeout(resolve,20));
assert.ok(nav.innerHTML.includes('href="#health"') && nav.innerHTML.includes("饮食健康"));
assert.ok(main.innerHTML.includes("饮食健康观察") && main.innerHTML.includes("每日能量趋势"));
assert.ok(calls.some(url=>url==="/api/stats?days=7"));
await events.click({target:{closest:()=>({disabled:false,dataset:{action:"health-period",value:"30"}})}});
assert.ok(calls.some(url=>url==="/api/stats?days=30"));
assert.ok(main.innerHTML.includes('data-value="30" aria-pressed="true"'));
location.hash="#records/"+date;
windowEvents.hashchange();
await new Promise(resolve=>setTimeout(resolve,20));
assert.ok(main.innerHTML.includes("当天饮食记录"));
location.hash="#health";
windowEvents.hashchange();
await new Promise(resolve=>setTimeout(resolve,20));
assert.ok(main.innerHTML.includes('data-value="30" aria-pressed="true"'));
console.log("Mobile hash routing, date filtering, scoped pagination, health period selection and back navigation passed (mocked DOM/API).");
