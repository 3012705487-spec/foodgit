"""Conservative routing of ordinary preferences vs restrictions.

These signals are a safety/fallback guard, not an exhaustive language model.
No claim of medical benefits is made by the culinary defaults.
"""
import re

ACTION_CUE = re.compile(r"吃|喝|餐|饭|口味|营养|热量|偏好|想|希望|食谱|搭配|安排|推荐|来点|来份|来碗")
REQUEST_CUE = re.compile(ACTION_CUE.pattern + r"|疲惫|很累|没精神|胃口|肠胃|运动后|训练后|天气|加班|熬夜|很忙|赶时间|赶项目")
HARD_CUE = re.compile(
    r"过敏|不耐受|忌口|禁忌|禁食|严禁|禁止|不辣|无辣|不能(?:吃|喝|碰|有|放|加|含|出现|接触)|不可以(?:吃|喝|碰|放|加|含|出现|接触)|不可(?:食用|出现|含有)|不允许|不能接受|"
    r"不(?:想)?(?:吃|喝|碰|放|加|含)|不要(?:吃|放|加|有|含|出现|包含|(?!(?:太|过于|那么|特别)))|别(?:吃|放|加|碰)|避开|排除|"
    r"禁止|不许|必须|一定要|务必|不得|绝对|严格|至少|最多|不超过|不低于|不高于|以内|以下|以上|(?:千卡|大卡|kcal|克)内|"
    r"全素|蛋奶素|只吃|就定|就要|受不了|碰不了|吃不了|得有|得吃|"
    r"\ballerg\w*\b|\bmust\b|\bdo not (?:eat|include)\b", re.IGNORECASE,
)
SOFT_CUE = re.compile(r"尽量|最好|优先|如果可以|左右|大概|差不多")
ABSOLUTE_CUE = re.compile(
    r"过敏|不耐受|不能(?:吃|喝|碰|放|加|含|出现|接触)|不可以(?:吃|喝|碰|放|加|含|出现|接触)|忌口|禁食|严禁|"
    r"必须|务必|不得|一定要|绝对|严格|受不了|碰不了|吃不了"
)
# Ordinary descriptions of taste/texture are not medical requests. Explicit clinical
# requests or conditions that need individualized assessment must not become casual menus.
CLINICAL_CUE = re.compile(
    r"治疗|治愈|药膳治|处方|遵医嘱|医生(?:要求|说|嘱咐)|确诊|病人|患者|术后|手术后|"
    r"糖尿病|肾病|肾衰|肾功能不全|肝硬化|胰腺炎|胃溃疡|胃出血|严重腹痛|便血|呕血|"
    r"吞咽困难|进食障碍|厌食症|暴食症|孕期|怀孕|哺乳期|胃病|胃炎|食物中毒|荨麻疹|起红疹|呼吸困难"
)
OUTSIDE_SCOPE = re.compile(r"(?:(?:接下来|未来|连续)?(?:[2-9]|十|两|二|三|四|五|六|七|八|九)天|一周|一星期).{0,12}(?:食谱|菜单|饮食|规划)")

DESCRIPTIVE_NEGATION = re.compile(r"(?:不吃|不想吃|不要吃|别吃)(?:太|过于|那么|特别)?(?:油腻|重口|刺激|干硬|太咸|太甜)|不要(?:重复(?:吃)?|总吃一样的)")

def literal_hard_request(text):
    # A complaint about a sensory attribute is a ranking preference, not a
    # blanket food exclusion. Never erase separate explicit allergy/bans.
    evidence = DESCRIPTIVE_NEGATION.sub("", text)
    if ABSOLUTE_CUE.search(evidence):
        return True
    return bool(HARD_CUE.search(evidence) and not SOFT_CUE.search(evidence))

def ordinary_preference(text):
    return bool(REQUEST_CUE.search(text) and not literal_hard_request(text)
                and not CLINICAL_CUE.search(text) and not OUTSIDE_SCOPE.search(text))


# This small offline fallback operates on broad culinary attributes rather than a
# sentence->menu lookup. It is used only when no usable semantic reply is available.
TEXTURE = re.compile(r"软烂|软糯|软和|柔软|好嚼|容易嚼|不费牙|不费劲.{0,3}嚼|入口即化|勺子.{0,8}(?:压|碾)")
MILD = re.compile(r"清淡|温和|温柔|柔和|不刺激|少刺激|口味淡|口味.{0,4}轻|别太重口|爽口|清爽")
COMFORT = re.compile(r"(?:胃|肠胃|肚子).{0,9}(?:舒服|轻松|温和|温柔|不刺激|没负担|少负担)|(?:温和|温柔|不刺激).{0,9}(?:胃|肠胃|肚子)|容易消化|好消化|易消化|胃口不太好|没胃口")
OIL = re.compile(r"不油腻|少油|别太油|不那么油|清爽|清淡")
ENERGY = re.compile(r"有精神|没精神|有活力|恢复体力|补充.{0,3}(?:能量|体力)|打起精神|精力|吃得均衡|营养均衡")
VARIETY = re.compile(r"换换|换个口味|新鲜感|吃腻|吃烦|换着吃|不同口味|不重复|不要重复|不要总吃一样的")

def culinary_attributes(text):
    """Only ordinary taste/texture/variety proxies; never infer disease or calorie limits."""
    if not ordinary_preference(text):
        return {}, False
    prefs = {}
    comfort = bool(COMFORT.search(text))
    sensory_negatives = " ".join(match.group() for match in DESCRIPTIVE_NEGATION.finditer(text))
    if comfort or TEXTURE.search(text) or "干硬" in sensory_negatives:
        prefs["soft_texture"] = True
    if comfort or MILD.search(text) or re.search(r"重口|刺激", sensory_negatives):
        prefs["flavor"] = "清淡"
    if comfort or OIL.search(text) or "油腻" in sensory_negatives:
        prefs["light_oil"] = True
    if VARIETY.search(text):
        prefs["more_variety"] = True
    return prefs, bool(ENERGY.search(text))
