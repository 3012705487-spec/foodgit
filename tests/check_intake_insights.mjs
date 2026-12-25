import assert from "node:assert/strict";
import { intakeAlerts, recordsView, recordDayView, planOutput, assessmentPresentation } from "../frontend/views.js";

const issue = {code:"kcal_high",label:"能量偏高",detail:"已记录能量高于参考上限。",guidance:"保持规律进餐。"};
const low = {code:"kcal_low",label:"能量偏低",detail:"已记录能量低于参考下限。",guidance:"核对漏记。"};
const fatty = {code:"fat_high",label:"脂肪偏高",detail:"脂肪详细数值",guidance:"完整指导文字"};
const alerts = intakeAlerts({alerts:[{...fatty,days:3,start:"2026-12-22",end:"2026-12-24"},{...issue,days:2,start:"2026-12-23",end:"2026-12-24"}]});
assert.ok(alerts.includes("近期饮食提醒")&&alerts.includes("连续 2 天 · 能量偏高")&&alerts.includes("另有 1 项提醒"));
assert.ok(!alerts.includes(issue.guidance)&&!alerts.includes(fatty.detail)&&!alerts.includes(fatty.label));
assert.equal((alerts.match(/<p>/g)||[]).length,1);
assert.ok(intakeAlerts({alerts:[{...low,days:2}]}).includes("intake-tone--low"));
assert.equal(intakeAlerts({alerts:[]}),"");
assert.ok(intakeAlerts({alerts:[{...issue,label:"<script>",days:2,start:"",end:""}]}).includes("&lt;script&gt;"));
const meal = {entries:1,kcal:600,protein:20,carbs:70,fat:20,unknown:{},skipped:false};
const total = {kcal:1800,protein:60,carbs:210,fat:60};
const assessments = [
  {status:"attention",complete:true,unknown:[],issues:[issue,fatty],estimated:0},
  {status:"attention",complete:true,unknown:[],issues:[low],estimated:0},
  {status:"balanced",complete:true,unknown:[],issues:[],estimated:0},
  {status:"incomplete",complete:false,unknown:[],issues:[],estimated:0}
];
const days = assessments.map((assessment,i)=>({date:"2026-12-"+(22+i),assessment,meals:{breakfast:meal,lunch:meal,dinner:meal},total}));
const blank = {items:[],total:0,page:1,size:12};
const stats={days,records:6,recorded_days:2,totals:total,unknown:{}};
const list=recordsView(blank,stats,blank);
for(const tone of ["high","low","balanced","incomplete"]) assert.ok(list.includes("day-marker intake-tone--"+tone));
assert.ok(list.includes("能量偏高")&&list.includes("能量偏低")&&list.includes("参考范围内"));
assert.ok(!list.includes("day-assessment-detail")&&!list.includes("week-status")&&!list.includes(issue.detail)&&!list.includes(fatty.label)&&!list.includes("三餐记录尚未齐全"));
const detail=recordDayView(blank,{...stats,days:[days[0]]},days[0].date,days[3].date);
assert.ok(detail.includes("day-assessment-detail intake-tone--high")&&detail.includes(issue.guidance)&&detail.includes(fatty.detail));
const lowDetail=recordDayView(blank,{...stats,days:[days[1]]},days[1].date,days[3].date);
assert.ok(lowDetail.includes("day-assessment-detail intake-tone--low")&&lowDetail.includes(low.detail));
assert.deepEqual(assessmentPresentation({status:"attention",issues:[{code:"carbs_low"}]}),{tone:"low",label:"摄入偏低"});
assert.deepEqual(assessmentPresentation({status:"attention",issues:[{code:"kcal_high"},{code:"carbs_low"}]}),{tone:"high",label:"能量偏高"});
const plan = {status:"matched", totals:total, meals:[], targets:{ranges:{},energy_center:1800,profile_energy_center:1800,goal:"maintain",goal_source:"recent_intake"}, search:{eligible_dishes:300,combinations:1},
  history_adjustment:{direction:"high",reason:"近期连续两天记录能量偏高。",summary:"暂不采用额外提高能量的偏好。",requested_energy_center:1900,applied_energy_center:1800}};
const output=planOutput(plan);
assert.ok(output.includes("已结合近期饮食调整方案")&&output.includes(plan.history_adjustment.reason)&&output.includes(plan.history_adjustment.summary));
assert.ok(output.includes("原规划中心")&&output.includes("本次规划中心")&&output.includes("结合近期饮食"));
assert.ok(!planOutput({...plan,history_adjustment:null}).includes("已结合近期饮食调整方案"));
console.log("Compact alert, compact high/low markers, day-only evidence, and persisted plan adjustment explanations passed.");
