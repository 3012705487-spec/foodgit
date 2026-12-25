// Integration check: SQLite-backed actual records -> plan/stats JSON -> production views/charts.
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {healthModel, healthView, drawEnergyChart} from "../frontend/health.js";
import {intakeAlerts, planOutput, recordDayView} from "../frontend/views.js";
const source = String.raw`
from datetime import date,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from fastapi.testclient import TestClient
from backend.api import create_app
from backend.config import Settings

with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp),settings=Settings(sql_backend="sqlite",chroma_enabled=False,deepseek_api_key=""))) as c:
    c.headers["Authorization"]="Bearer "+c.post("/api/auth/login",json={"username":"demo","password":"food-demo"}).json()["token"]
    def call(method,path,payload=None):
        r=c.request(method,path,**({"json":payload} if payload is not None else {}))
        r.raise_for_status()
        return r.json()
    dates=[(date.today()-timedelta(days=i)).isoformat() for i in (2,1)]
    energy=call("GET","/api/targets")["ranges"]["kcal"]["max"]+120
    for day in dates:
        for meal in ("breakfast","lunch","dinner"):
            call("POST","/api/records/actual",{"kind":"custom","name":"合成回归测试餐食","eaten_on":day,
                "meal":meal,"kcal":energy/3,"protein":energy*.18/4/3,"carbs":energy*.52/4/3,"fat":energy*.30/9/3})
    stats=call("GET","/api/stats?days=7")
    plan=call("POST","/api/plans",{"message":"今天想多吃点，晚餐不吃葱姜"})
    repl=call("POST","/api/plans/"+plan["id"]+"/replace/lunch")
    selected=dates[-1]
    detail=call("GET","/api/stats?days=1&end="+selected)
    records=call("GET","/api/records?eaten_on="+selected)
    print(json.dumps({"stats":stats,"plan":plan,"replacement":repl,"detail":detail,"records":records,"selected":selected,"today":date.today().isoformat()},ensure_ascii=False))
`;
const cwd=fileURLToPath(new URL("../",import.meta.url));
const result=spawnSync(process.env.FOOD_TEST_PYTHON || "python",["-c",source],{cwd,encoding:"utf8",maxBuffer:2*1024*1024,timeout:60000});
assert.equal(result.status,0,result.stderr||String(result.error));
const {stats,plan,replacement,detail,records,selected,today}=JSON.parse(result.stdout.trim());
assert.ok(stats.insights.alerts.some(a=>a.code==="kcal_high"&&a.days===2));
assert.ok(intakeAlerts(stats.insights).includes("连续 2 天"));
const model=healthModel(stats);
assert.equal(model.fullEnergyDays,2);
assert.equal(model.fullMacroDays,2);
assert.ok(model.macroEnergy>0);
assert.ok(healthView(stats).includes("conic-gradient"));
const ops=[];
const ctx=new Proxy({},{get(_o,k){return (...args)=>ops.push([k,...args]);},set(){return true;}});
const canvas={getBoundingClientRect:()=>({width:320,height:232}),getContext:()=>ctx};
const g=drawEnergyChart(canvas,model,model.points.length-2);
assert.ok(ops.some(([name,x,y])=>name==="lineTo"&&x===g.x(model.points.length-2)&&y===g.y(model.points.at(-2).energy)));
assert.ok(ops.some(([name])=>name==="arc"));
assert.ok(planOutput(plan).includes("已结合近期饮食调整方案")&&planOutput(plan).includes("暂不采用"));
assert.ok(planOutput(replacement).includes("已结合近期饮食调整方案"));
assert.deepEqual(replacement.meals[0],plan.meals[0]);
assert.deepEqual(replacement.meals[2],plan.meals[2]);
assert.notEqual(replacement.meals[1].dish_id,plan.meals[1].dish_id);
assert.ok(!/meal-completion|确认完成|本餐所有食物已记录完整/.test(recordDayView(records,detail,selected,today)));
console.log("Actual API -> trend, composition, alert, adjustment explanation and replacement UI passed without confirmation.");
