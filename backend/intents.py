"""Read Chinese meal requests as preferences, restrictions and numeric targets."""
from math import ceil, floor
import re
import unicodedata
from typing import Literal

from pydantic import Field, model_validator

from .models import Flavor, Goal, Input, Meal, Name, PositiveId
from .storage import Invalid


Nutrient = Literal["kcal", "protein", "carbs", "fat"]
PREFERENCE_FLAGS = ("no_spicy", "light_oil", "high_protein", "low_carb", "low_fat", "soft_texture", "more_variety")
SELECTOR_FIELDS = ("exclude", "prefer", "avoid", "require", "exclude_dishes", "prefer_dishes", "avoid_dishes", "require_dishes")


class NutrientRequest(Input):
    min: float | None = Field(default=None, ge=0, le=100_000)
    max: float | None = Field(default=None, ge=0, le=100_000)

    @model_validator(mode="after")
    def check_interval(self):
        if self.min is None and self.max is None:
            raise ValueError("需要提供至少一个边界。")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("最低值不能高于最高值。")
        return self


class RequiredChoice(Input):
    foods: list[Name] = Field(default_factory=list, max_length=20)
    dishes: list[Name] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def require_options(self):
        if not self.foods and not self.dishes:
            raise ValueError("备选食材和菜品至少需要一项。")
        return self


class SemanticChoice(Input):
    """Ranked alternative recipes, inferred from an open-ended culinary preference."""
    label: Name
    dish_ids: list[PositiveId] = Field(min_length=1, max_length=42)


class MealIntent(Input):
    skip_meal: bool = False
    flavor: Flavor | None = None
    diet: Literal["vegetarian", "vegan"] | None = None
    exclude: list[Name] = Field(default_factory=list, max_length=100)
    prefer: list[Name] = Field(default_factory=list, max_length=30)
    avoid: list[Name] = Field(default_factory=list, max_length=30)
    require: list[Name] = Field(default_factory=list, max_length=30)
    exclude_dishes: list[Name] = Field(default_factory=list, max_length=30)
    prefer_dishes: list[Name] = Field(default_factory=list, max_length=30)
    avoid_dishes: list[Name] = Field(default_factory=list, max_length=30)
    require_dishes: list[Name] = Field(default_factory=list, max_length=30)
    require_any: list[RequiredChoice] = Field(default_factory=list, max_length=20)
    semantic_preferences: list[SemanticChoice] = Field(default_factory=list, max_length=8)
    nutrients: dict[Nutrient, NutrientRequest] = Field(default_factory=dict)
    nutrient_targets: dict[Nutrient, NutrientRequest] = Field(default_factory=dict)
    portion_size: Literal["smaller", "larger"] | None = None
    no_spicy: bool = False
    light_oil: bool = False
    high_protein: bool = False
    low_carb: bool = False
    low_fat: bool = False
    soft_texture: bool = False
    more_variety: bool = False


class UnresolvedCondition(Input):
    text: str = Field(min_length=1, max_length=140)
    reason: Literal["missing_data", "unsupported_scope", "ambiguous"]
    required: bool = True


class DietIntent(MealIntent):
    goal: Goal | None = None
    balanced_energy: bool = False
    meals: dict[Meal, MealIntent] = Field(default_factory=dict)
    unresolved: list[UnresolvedCondition] = Field(default_factory=list, max_length=20)
    clarify: list[str] = Field(default_factory=list, max_length=100)


HARD_NUTRIENT_WORDS = re.compile(r"至少|不少于|最低|不低于|大于|超过|高于|最多|最高|不多于|不高于|小于|少于|低于|恰好|正好|等于|以内|以下|以上|起步|之内|[<>=≤≥]")


# Each group maps spoken names to catalog categories and/or specific ingredients.
FOOD_GROUPS = [
    (("海鲜", "水产", "水产品", "鱼虾"), ("seafood",), ()),
    (("鱼", "鱼类", "鱼肉"), (), ("三文鱼", "鳕鱼")),
    (("虾", "虾类", "虾肉", "虾蟹", "甲壳类"), (), ("虾仁",)),
    (("奶制品", "乳制品", "奶类", "奶", "乳糖"), ("dairy",), ()),
    (("蛋类", "鸡蛋类", "蛋"), ("egg",), ()),
    (("蛋奶", "奶蛋", "蛋奶制品"), ("egg", "dairy"), ()),
    (("大豆", "黄豆", "豆制品", "大豆制品"), ("soy",), ()),
    (("豆类", "豆子"), ("soy", "legume"), ()),
    (("坚果", "坚果类"), ("tree_nut", "peanut"), ()),
    (("花生制品",), ("peanut",), ()),
    (("籽类", "种籽", "种子类"), ("seed",), ()),
    (("肉类", "肉"), ("meat",), ()),
    (("红肉",), (), ("牛肉", "瘦猪里脊")),
    (("鸡肉",), (), ("鸡胸肉", "去皮鸡腿肉")),
    (("小麦", "小麦制品", "面粉"), (), ("全麦面包", "荞麦面")),
    (("麸质", "面筋", "含麸质食材"), (), ("全麦面包", "荞麦面", "燕麦")),
    (("食用油", "油", "植物油"), ("oil",), ()),
    (("蔬菜", "菜蔬", "时蔬", "青菜"), ("vegetable",), ()),
    (("水果",), ("fruit",), ()),
    (("粮食", "谷物", "主食"), ("grain",), ()),
    (("米饭", "米类"), (), ("大米饭", "糙米饭", "紫米饭", "糯米饭")),
    (("玉米", "玉米类"), (), ("玉米粒", "玉米面", "玉米油")),
    (("葱", "大葱", "小葱", "香葱", "葱花", "葱段", "葱白", "葱丝", "葱末"), (),
     ("葱", "大葱", "小葱", "香葱", "葱花", "葱段", "葱白", "葱丝", "葱末")),
    (("姜", "生姜", "老姜", "鲜姜", "姜片", "姜丝", "姜末", "姜汁"), (),
     ("姜", "生姜", "老姜", "鲜姜", "姜片", "姜丝", "姜末", "姜汁")),
    (("蒜", "大蒜", "蒜头", "蒜瓣", "蒜末", "蒜泥", "蒜片"), (),
     ("蒜", "大蒜", "蒜头", "蒜瓣", "蒜末", "蒜泥", "蒜片")),
    (("香菜", "芫荽"), (), ("香菜", "芫荽")),
]
FOOD_ALIASES = {
    "牛奶": "低脂牛奶", "纯牛奶": "低脂牛奶", "鲜奶": "低脂牛奶",
    "酸奶": "无糖酸奶", "豆浆": "无糖豆浆", "面包": "全麦面包",
    "鸡腿": "去皮鸡腿肉", "猪肉": "瘦猪里脊", "里脊": "瘦猪里脊",
    "西红柿": "番茄", "马铃薯": "土豆", "地瓜": "红薯", "燕麦片": "燕麦",
}
MILK_TERMS = {"牛奶", "纯牛奶", "鲜奶", "低脂牛奶", "全脂牛奶", "奶粉"}


class FoodVocabulary:
    def __init__(self, ingredients):
        self.names = {item["id"]: item["name"] for item in ingredients}
        self.ids = {item["name"]: {item["id"]} for item in ingredients}
        for aliases, categories, names in FOOD_GROUPS:
            matches = {item["id"] for item in ingredients if item["category"] in categories or item["name"] in names}
            for alias in aliases:
                if matches:
                    self.ids[alias] = matches | self.ids.get(alias, set())
        for alias, name in FOOD_ALIASES.items():
            if self.ids.get(name):
                self.ids[alias] = self.ids.get(alias, set()) | self.ids[name]
        for group, parts in (("葱姜", ("葱", "姜")), ("葱姜蒜", ("葱", "姜", "蒜")),
                             ("葱蒜", ("葱", "蒜")), ("姜蒜", ("姜", "蒜"))):
            if all(self.ids.get(part) for part in parts):
                self.ids[group] = self.ids.get(group, set()) | set().union(*(self.ids[part] for part in parts))
        self.concatenated = re.compile("|".join(map(re.escape, sorted(self.ids, key=len, reverse=True))))

    def split(self, text):
        text = text.strip()
        if text in self.ids:
            return [text]
        parts = re.split(r"[,、/\s]+|以及|还有|或者|和|跟|及|与|或", text)
        if len(parts) > 1:
            return [name for part in parts if part.strip() for name in self.split(part)]
        text = re.sub(r"^(?:所有(?:的)?|任何(?:的)?|含有?|带有?|加了|放了)|(?:之类(?:的)?|这类食材|这一类|等(?:食材)?|类食材)$", "", text.strip())
        if text in self.ids:
            return [text]
        matches = self.concatenated.findall(text)
        return matches if matches and "".join(matches) == text else [text]


MEAL_WORDS = {
    "早餐": "breakfast", "早饭": "breakfast", "早上": "breakfast", "早晨": "breakfast", "今早": "breakfast", "明早": "breakfast",
    "午餐": "lunch", "午饭": "lunch", "中午": "lunch",
    "晚餐": "dinner", "晚饭": "dinner", "晚上": "dinner", "今晚": "dinner", "明晚": "dinner",
}
MEAL_MARKERS = re.compile("(" + "|".join(MEAL_WORDS) + r")(?!\s*\d+\s*点)")
SKIP_COMMAND = re.compile(
    r"(?:先|暂时|这次|就|我|今天|明天|后天|一定|必须|也|都|可以|不用|无需)*"
    r"(?:(?:不(?:想|准备|打算|计划|要|再|用)?|没打算|别|不要)(?:吃(?:饭|东西|餐食|这(?:一)?[餐顿])?|安排(?:饭菜|餐食|这(?:一)?[餐顿])?|规划(?:这(?:一)?[餐顿])?)"
    r"|(?:不用|无需)(?:吃饭|吃东西|安排(?:饭菜|餐食)?|规划|准备(?:饭菜|餐食)?)?"
    r"|(?:跳过|省略|取消|略过)(?:这(?:一)?[餐顿])?|空着|不安排|不规划|不需要安排|不想进食|不进食)"
    r"(?:了|吧|就行|就好|即可|可以吗|吗|呢|一下)*"
)
def normalize_skip_order(text):
    # "不吃早餐" / "跳过午餐" -> "早餐不安排" / "午餐不安排".
    # The meal must end the clause: "不吃早餐的鸡蛋" is not a skip.
    meal_name = r"(?:早餐|早饭|午餐|午饭|晚餐|晚饭)"
    names = rf"({meal_name}(?:\s*[、和及与跟]\s*{meal_name}){{0,2}})"
    return re.sub(r"(?:不(?:想|打算|准备|要)?吃|别吃|不用安排|不安排|不规划|不要规划|不要安排|跳过|省略|取消|略过)" + names +
                  r"(?=\s*(?:了|吧|就行|就好|即可|吗)?\s*(?:[,，;；。!！?？\n]|$|但是|不过|另外|同时))",
                  lambda m: "，".join(x.group() + "不安排" for x in MEAL_MARKERS.finditer(m.group(1))), text)

DAY_SCOPE = re.compile(r"全天|全日|每天|每日|一天|整天|日总|三餐都|三顿都|每餐都?|所有餐次")
# Distributive scope is different from a daily total or an unspecified wish.
# Expand shared meal subjects into explicit, independent clauses before either
# the local parser or the LLM sees the numbered clauses.
ALL_MEAL_SUBJECT = r"(?:一日三餐|三餐|三顿(?:饭)?|每(?:一)?(?:餐|顿)(?:饭)?|所有餐次|早中晚(?:三餐|餐|饭)?|早午晚(?:三餐|餐|饭)?)"
NAMED_MEAL = r"(?:早餐|早饭|早上|早晨|今早|明早|午餐|午饭|中午|晚餐|晚饭|晚上|今晚|明晚)"
MEAL_LIST = rf"{NAMED_MEAL}(?:\s*(?:[、，,/和及与跟]|以及|还有)?\s*{NAMED_MEAL}){{1,2}}"
DISTRIBUTIVE_SCOPE = re.compile(
    rf"(?P<subject>{MEAL_LIST}|{ALL_MEAL_SUBJECT})\s*(?:我|我们)?\s*(?P<quant>都|均|全部|统统|各自|各|分别)?"
    r"(?=\s*(?:想|希望|打算|计划|要|必须|一定|务必|需要|吃|喝|有|含|包含|安排|搭配|优先|最好|尽量|不|别|少|多|清淡|微辣|家常|全素|蛋奶素|高蛋白|低脂|低碳|热量|能量|蛋白质|碳水|脂肪))"
)
SCOPE_END = re.compile(r"[,，;；。!！?？\n]+|但是|不过|另外|同时|而且|并且")
def expand_meal_scopes(message):
    """Distribute a shared predicate, while retaining aggregate daily conditions.
    
    E.g. 每餐想吃牛肉 -> 早餐想吃牛肉，午餐想吃牛肉，晚餐想吃牛肉.
    Bare 三餐热量 / 一日三餐总热量 are daily quantities, not three copies.
    """
    result = []
    pos = 0
    for match in DISTRIBUTIVE_SCOPE.finditer(message):
        if match.start() < pos:
            continue
        end_match = SCOPE_END.search(message, match.end())
        end = end_match.start() if end_match else len(message)
        body = message[match.end():end].strip()
        subject = match["subject"]
        if not body or (not match["quant"] and not subject.startswith("每")
                        and not re.search(NAMED_MEAL, subject)
                        and re.match(r"(?:总|热量|能量|蛋白质|碳水|脂肪)", body)):
            continue
        # Do not consume a second independently named meal.
        later = MEAL_MARKERS.search(body)
        if later:
            body = body[:later.start()].rstrip()
            end = match.end() + later.start()
        if not body:
            continue
        named = [MEAL_WORDS[m.group()] for m in MEAL_MARKERS.finditer(subject)]
        meals = list(dict.fromkeys(named)) if named else ["breakfast", "lunch", "dinner"]
        labels = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}
        result.append(message[pos:match.start()])
        result.append(",".join(labels[meal] + body for meal in meals))
        if end < len(message) and not SCOPE_END.match(message, end):
            result.append(",")
        pos = end
    result.append(message[pos:])
    return "".join(result)

GENERAL_ALLERGY = re.compile(r"过敏|不耐受")
GOALS = {
    "maintain": r"维持(?:体重|现状)?|保持(?:体重|身材)",
    "lose": r"(?:目前|现在|近期|正在|在|处于)?(?:减脂|减重|减肥|掉秤|控制体重|瘦身|瘦下来|降低体脂(?:率)?)(?:期|阶段|期间|中)?",
    "gain": r"(?:目前|现在|近期|正在|在|处于)?(?:增重|增肌|长肌肉|练肌肉|增加(?:体重|肌肉))(?:期|阶段|期间|中)?",
}
FLAVORS = {
    "清淡": r"清淡|口味淡|少调味|口味别太重",
    "家常": r"家常|家常菜|家常口味",
    "微辣": r"微辣(?:的)?|一点辣|有点辣|吃(?:点|一点|些)?辣(?:的)?|稍微辣|有一点辣|辣(?:一点|点|的)?",
}
OPTIONS = {
    "no_spicy": (r"不辣|不(?:想)?吃辣(?:的|椒|菜)?|不(?:要|放|加|含)辣(?:味|椒)?"
                 r"|别(?:放|加|吃)辣(?:椒)?|无辣(?:椒)?|辣的吃不了|不能吃辣|一点(?:儿)?都不能辣"),
    "light_oil": (r"少(?:放|加|用|吃)?(?:一点儿?|一些|点|些)?油|别(?:太|那么)油(?:腻)?"
                  r"|不(?:想吃|要|太)油腻(?:的)?|不(?:要|用)太油(?:腻)?"),
    "high_protein": r"高蛋白(?:质)?|蛋白质?(?:多|高)|多(?:吃|点|摄入)?(?:一些)?蛋白质?|补充蛋白质?",
    "low_carb": r"低碳(?:水)?|(?:少(?:吃|来)?(?:点|些|一些)?|控制)(?:碳水(?:化合物)?|主食)|(?:碳水(?:化合物)?|主食)少(?:来|吃)?",
    "low_fat": r"低脂(?:肪)?|少(?:吃|摄入)?脂肪|脂肪少",
    "more_variety": r"换(?:换|个)?口味|换着吃|多样(?:化)?|避免重复|不要重复(?:吃)?|不要总吃一样的|别重复(?:吃)?|别(?:再|总|老)吃一样的|不想重复(?:吃)?",
}
PORTION_WORDS = {
    "smaller": r"(?:吃|来|要)?(?:个|一份)?(?:小份|少(?:吃|要)?(?:一点|一些|点|些))|(?:份量|分量)小(?:一点|点|些)?",
    "larger": r"(?:吃|来|要)?(?:个|一份)?(?:大份|多(?:吃|要)?(?:一点|一些|点|些))|(?:份量|分量)大(?:一点|点|些)?",
}
DIGESTION_PREFERENCE = re.compile(
    r"(?:吃|来|安排|选|要|推荐|有没有)?(?:点|些|一点|一些|一份|一顿)?"
    r"(?:(?:清淡|软烂|软糯)(?:又|且|和)?)?"
    r"(?:比较|更)?(?:容易|好|易于|易|便于|有助于)消化(?:一点儿?|一些|点)?"
    r"(?:的(?:饭菜|餐食|食物|东西|菜|饭)?)?"
)
SOFT_TEXTURE = re.compile(
    r"(?:吃|来|安排|选|要|推荐|有没有)?(?:点|些|一点|一些|一份)?"
    r"(?:口感(?:要|偏)?|煮得|做得)?(?:软烂|软糯|软和|柔软|软(?:一点儿?|一些|点|些)?)"
    r"(?:一点儿?|一些|点|些)?(?:的(?:饭菜|餐食|食物|东西|菜|饭)?)?"
)
BALANCED_ENERGY = re.compile(
    r"(?:吃|喝|安排|来|推荐)?(?:点|些|一点|一些|一份|一顿)?"
    r"(?:(?:能(?:够)?|可以)?(?:让我|帮我|给我|为我))?"
    r"(?:补充(?:点|一点|一些)?(?:能量|体力)|补(?:点|补)?能量|恢复(?:点|一点)?体力"
    r"|营养均衡|吃得均衡|均衡(?:饮食|一点)?)"
    r"(?:[又和且]?(?:让我)?(?:更有精神|精神一点|有活力|活力满满|恢复体力|能量满满))?"
    r"(?:的(?:饭菜|东西|食物|一餐|餐食|菜)?)?"
)
MEAL_CONTEXT = re.compile(
    r"(?:这两天|这几天|最近)?(?:(?:肚子|胃|肠胃)(?:感觉|有点|有些)?(?:不舒服|不太舒服|不适)"
    r"|(?:感觉|有点|有些)?(?:没(?:什么)?精神|没劲|很累|累|精神不太好))"
)
UNAVAILABLE_DATA = re.compile(
    r"预算|餐费|花费|价格|省钱|便宜|\d+(?:\.\d+)?\s*(?:元|块钱)"
    r"|制作时间|烹饪时间|备餐时间|做饭时间|\d+\s*分钟(?:以内|内)?(?:做完|做好|搞定)"
    r"|少盐|低盐|无盐|盐分|含盐量|含糖量|低糖|无糖饮食|钠(?:摄入|含量|不|控制)|膳食纤维|胆固醇(?:摄入|含量)"
)
HARD_WORDS = re.compile(r"一定|必须|务必|最多|至少|不能超过|不超过|以内|以下|以上|不高于|不低于|不多于|不得|严格|控制在|预算\s*\d")
OTHER_CONSTRAINTS = re.compile(r"不吃|不要吃|不能吃|别放|过敏|(?:必须|一定要|务必|得)(?:吃|有|安排)|大卡|千卡|kcal|蛋白质|碳水|脂肪")
NO_ALLERGY = re.compile(
    r"(?:没有|无)(?:任何)?(?:食物|食材)?过敏(?:史)?|(?:对)?[^,，。；;但]{1,30}不过敏"
    r"|(?:没有|不)对[^,，。；;但]{1,30}过敏"
)
VEGETARIAN = r"素食|纯?吃素|蛋奶素|奶蛋素|素食为主|不吃荤(?:菜)?|不吃肉和海鲜|(?:想?吃)?一?点?素(?:的?|菜)"
VEGAN = r"纯素(?:食)?|全素|严格素食|植物性饮食|不吃(?:任何)?动物(?:性)?(?:食品|制品)"
EMPTY_COMMAND = (
    r"(?:看看|做|做成|给|来|安排|生成|推荐|制定|设计|规划|搭配)?"
    r"(?:一份|一套|一下)?\s*(?:一日|三顿|一天的?|一整天的?|今天的?|明天的?)?\s*"
    r"(?:一?日?三餐|三顿饭|食谱|饮食(?:计划|规划|方案)?|餐单|菜单|吃什么)"
)
LEAD_IN = re.compile(
    r"^(?:(?:因为)?我(?:最近|这段时间)?(?:刚刚?|正在|在)?(?:健完身|运动完|训练完|健身|运动|锻炼|训练)"
    r"|(?:今天)?(?:上午|下午)?(?:健身|运动|训练|锻炼)(?:之后|结束后|后)"
    r"|麻烦你|请|帮我|给我|那就|能不能|可不可以|能否|可以|今天的?|明天的?|后天的?|最近|我这几天"
    r"|我最近|我现在|我平时|我的?|全天|全日|每天|每日|一天|整天|三餐都|三顿都|每餐都?|所有餐次|这一天|这次|都是|都|既|也|还"
    r"|(?:一日)?三餐(?=总|热量|能量|蛋白质|碳水|脂肪)|口味(?:上|偏)?|尽量|稍微"
    r"|想(?:要|让|把)?|希望(?:能|可以)?|打算|计划|采用|来份|给份|做成|安排个)\s*"
)
TRAILING = re.compile(r"(?:一点儿?|一些|为主|点儿?|些|点|吗|吧|啦|呢|谢谢|就行|就好|可以吗|行不行|的话)$")
FOOD_TRAILING = re.compile(r"(?:的(?:菜品|饭菜|餐食|菜|食物|东西)|即可|可以吗|就行|就好|最好|吧|吗)$")
NEGATION = re.compile(
    r"^(?:不要(?:再)?(?:吃|喝|放|添加|加入?|用|有|出现|包含|含有?)?"
    r"|不(?:太)?(?:能|想|爱|喜欢|可以|允许|许)?(?:食用|吃|喝|放|添加|加入?|碰|含有?|用|出现|接触|有|带)"
    r"|不可(?:食用|吃|出现|含有?|放|添加|加入?|接触)|不得(?:食用|吃|出现|含有?|放|添加|加入?|接触)"
    r"|不会吃|别(?:食用|吃|喝|放|添加|加入?|碰|用|安排|有|出现|含有?|接触)"
    r"|(?:严禁|禁止)(?:食用|吃|喝|放|添加|加入?|接触|含有?|出现)?|禁食|避免(?:吃|摄入)?|避开|忌口|忌食|忌|无|去掉|排除)[:\s]*"
)
NEGATION_SUFFIX = re.compile(r"(?:我)?(?:一概|都|也)?(?:吃不了|不能吃|不想吃|不吃|不可以吃|不要(?:加|放)?|别(?:加|放)|不能碰|不能出现)$")
REQUIRED = re.compile(r"^(?:必需|必须|一定(?:得|要)|至少(?:有)?一餐(?:要|得)?|需要有|要有)(?:安排|吃到?|喝|加|有)?(?:一点|一种)?")
PREFERRED = re.compile(
    r"^(?:想要|更想|想|喜欢|优先|最好(?:能|是)?|多(?:吃|安排|加|来)|能吃到|可以(?:安排|加|吃)?"
    r"|安排|推荐|选择|选|加|搭配|配|吃|喝|用|有|要|来)(?:吃|喝|用)?(?:一点儿?|一些|点|些|一?个|一?份)?"
)

QUANTITY = re.compile(
    r"(?:(?:控制|限制)?(?:总)?(?P<key>卡路里|能量|热量|蛋白质?|碳水(?:化合物)?|脂肪)\s*)?"
    r"(?:(?:摄入(?:量)?|每天|全天|大约|大概|差不多|在|控制(?:在|到|为)?|限制(?:在|到)?|保持(?:在)?|"
    r"设定(?:在|为)?|维持(?:在)?|目标(?:是|为)?|要|给到|能有|有|为|是|的)\s*){0,6}"
    r"(?P<operator>至少|不少于|最低|不低于|大于等于|大于|超过|高于|>=|>|"
    r"不超过|别超过|最多|不多于|最高|不高于|小于等于|小于|少于|低于|<=|<|恰好|正好|等于|=)?"
    r"\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>kcal|千卡|大卡|卡|克|g)?\s*"
    r"(?:(?:-|~|至|到|–|—)\s*(?P<end>\d+(?:\.\d+)?)\s*(?P<end_unit>kcal|千卡|大卡|卡|克|g)?)?"
    r"\s*(?P<suffix>以上|起步|以内|以下|左右|上下|出头|之间|之内)?"
    r"(?P<ending>的?蛋白质?|的?碳水(?:化合物)?|的?脂肪|的?热量)?"
)


def strip_lead_in(text):
    while match := LEAD_IN.match(text):
        text = text[match.end():].lstrip()
    return text.strip(" :")


def strip_tail(text, pattern):
    while match := pattern.search(text):
        text = text[:match.start()].rstrip()
    return text


def recognize_quantity(text):
    match = QUANTITY.fullmatch(text)
    if not match:
        return None
    unit = match["unit"] or match["end_unit"]
    label = (match["key"] or match["ending"] or "").lstrip("的")
    if not label and unit not in {"kcal", "千卡", "大卡", "卡"}:
        return None
    key = {"蛋白": "protein", "蛋白质": "protein", "碳水": "carbs",
           "碳水化合物": "carbs", "脂肪": "fat"}.get(label, "kcal")
    expected = {"克", "g"} if key != "kcal" else {"kcal", "千卡", "大卡", "卡"}
    if any(item and item not in expected for item in (match["unit"], match["end_unit"])):
        return None
    value = float(match["num"])
    operator = match["operator"]
    suffix = match["suffix"]
    minimum = {"至少", "不少于", "最低", "不低于", "大于等于", ">=", "大于", "超过", "高于", ">"}
    maximum = {"不超过", "别超过", "最多", "不多于", "最高", "不高于", "小于等于", "<=", "小于", "少于", "低于", "<"}
    if (operator in minimum and suffix in {"以内", "以下", "之内"}) or (
            operator in maximum and suffix in {"以上", "起步"}):
        raise Invalid(f"「{text}」同时给出了两个不同方向的限制，请确认数值。")
    if match["end"]:
        return key, value, float(match["end"])
    if operator in {"至少", "不少于", "最低", "不低于", "大于等于", ">="} or suffix in {"以上", "起步"}:
        return key, value, None
    if operator in {"大于", "超过", "高于", ">"}:
        return key, (floor(value * 10 + 1e-8) + 1) / 10, None
    if operator in {"不超过", "别超过", "最多", "不多于", "最高", "不高于", "小于等于", "<="} or suffix in {"以内", "以下", "之内"}:
        return key, None, value
    if operator in {"小于", "少于", "低于", "<"}:
        return key, None, (ceil(value * 10 - 1e-8) - 1) / 10
    if operator in {"恰好", "正好", "等于", "="}:
        return key, value, value
    return key, round(value * 0.95, 1), round(value * 1.05, 1)


def food_terms(text, vocabulary, known_only=False):
    names = [name for name in vocabulary.split(strip_tail(text, FOOD_TRAILING)) if name]
    if known_only and any(name not in vocabulary.ids for name in names):
        return []
    return names


def apply_food_or_recipe(prefs, field, text, vocabulary, recipes, *, allow_unknown=False):
    text = strip_tail(text, FOOD_TRAILING).strip()
    if text in recipes.ids and text not in vocabulary.ids:
        getattr(prefs, field + "_dishes").append(text)
        return True
    terms = re.split(r"[,、/\s]+|以及|还有|或者|和|跟|及|与|或", text)
    if not terms or not all(term.strip() for term in terms):
        return False
    foods, dishes = [], []
    for term in terms:
        term = term.strip()
        if term in recipes.ids and term not in vocabulary.ids:
            dishes.append(term)
        else:
            foods.extend(food_terms(term, vocabulary))
    if not (foods or dishes) or (not allow_unknown and any(name not in vocabulary.ids for name in foods)):
        return False
    if field == "require" and re.search(r"或者|或", text):
        if re.search(r"及|且|和|与|并", text):
            return False
        prefs.require_any.append(RequiredChoice(foods=foods, dishes=dishes))
    else:
        getattr(prefs, field).extend(foods)
        getattr(prefs, field + "_dishes").extend(dishes)
    return True


def parse_clause(text, prefs, intent, vocabulary, recipes, continuing_exclusion):
    original = text.strip()
    command = strip_lead_in(original)
    if prefs is not intent and SKIP_COMMAND.fullmatch(command):
        prefs.skip_meal = True
        return False
    for size, aliases in PORTION_WORDS.items():
        if re.fullmatch(aliases, command):
            prefs.portion_size = size
            return False
    text = strip_tail(command, TRAILING)
    if (not text or re.fullmatch(EMPTY_COMMAND, text) or NO_ALLERGY.fullmatch(text)
            or text in {"没有忌口", "没忌口", "不挑食", "都可以", "可以", "随便", "谢谢"}):
        return False
    text = re.sub(r"的?(?:一日三餐|三餐|三顿饭|一天食谱|饮食(?:计划|方案))$", "", text).strip()
    if not text:
        return False
    descriptor = re.sub(r"^(?:(?:安排|做|规划|推荐)(?:一[份个套]|一下)?(?:偏|适合)?|吃|选|走|来一?份)\s*", "", text)
    if DIGESTION_PREFERENCE.fullmatch(text):
        prefs.soft_texture = True
        prefs.light_oil = True
        return False
    if SOFT_TEXTURE.fullmatch(text):
        prefs.soft_texture = True
        return False
    if BALANCED_ENERGY.fullmatch(text):
        intent.balanced_energy = True
        return False
    if UNAVAILABLE_DATA.search(text) and not OTHER_CONSTRAINTS.search(text):
        optional = re.search(r"尽量|最好|优先|如果可以", original)
        required = bool(HARD_WORDS.search(original) and (not optional or re.search(r"必须|一定|务必|不得", original)))
        intent.unresolved.append(UnresolvedCondition(
            text=original[:140], reason="missing_data", required=required,
        ))
        return False

    if quantity := recognize_quantity(text):
        key, low, high = quantity
        hard = bool(HARD_NUTRIENT_WORDS.search(text)) or (
            low is not None and high is not None and bool(re.search(r"\d[\d.]*\s*(?:kcal|大卡|千卡|克|g)?\s*(?:-|~|至|到|–|—)\s*\d", text))
        )
        if re.search(r"尽量|最好", original) and not re.search(r"必须|一定|绝对|务必", original):
            hard = False
        ranges = prefs.nutrients if hard else prefs.nutrient_targets
        previous = ranges.get(key)
        if previous:
            low = max((value for value in (previous.min, low) if value is not None), default=None)
            high = min((value for value in (previous.max, high) if value is not None), default=None)
        if (any(value is not None and not 0 <= value <= 100_000 for value in (low, high))
                or (low is not None and high is not None and high < low)):
            raise Invalid(f"「{original}」的营养区间与其他数值条件无法同时成立，请核对全天目标。")
        ranges[key] = NutrientRequest(min=low, max=high)
        return False

    for value, aliases in OPTIONS.items():
        if re.fullmatch(aliases, text) or re.fullmatch(aliases, descriptor):
            setattr(prefs, value, True)
            return False
    for value, aliases in FLAVORS.items():
        if re.fullmatch(aliases, text) or re.fullmatch(aliases, descriptor):
            prefs.flavor = value
            return False
    for value, aliases in GOALS.items():
        if re.fullmatch(aliases, descriptor) and prefs is intent:
            intent.goal = value
            return False
    if re.fullmatch(VEGAN, descriptor):
        prefs.diet = "vegan"
        return False
    if re.fullmatch(VEGETARIAN, descriptor):
        prefs.diet = prefs.diet or "vegetarian"
        return False

    allergy = re.fullmatch(r"(?:对)?(.+?)(?:我)?(?:都|也)?(?:有点|会|有|是)?过敏", text)
    intolerance = re.fullmatch(r"(乳糖|奶)(?:会|有点)?不耐受?", text)
    if allergy or intolerance:
        names = food_terms((allergy or intolerance).group(1), vocabulary)
        prefs.exclude.extend("乳制品" if name in MILK_TERMS else name for name in names)
        return True
    if negative := NEGATION.match(text):
        soft = bool(re.search(r"尽量|最好|不太(?:爱|喜欢)|不(?:爱|喜欢)", original)
                    and not re.search(r"必须|一定|过敏|不耐受|不能|不得", original))
        if not apply_food_or_recipe(prefs, "avoid" if soft else "exclude", text[negative.end():],
                                    vocabulary, recipes, allow_unknown=True):
            intent.clarify.append(original)
        return not soft
    if negative := NEGATION_SUFFIX.search(text):
        if not apply_food_or_recipe(prefs, "exclude", text[:negative.start()], vocabulary, recipes, allow_unknown=True):
            intent.clarify.append(original)
        return True
    if required := REQUIRED.match(text):
        if not apply_food_or_recipe(prefs, "require", text[required.end():], vocabulary, recipes, allow_unknown=True):
            intent.clarify.append(original)
        return False
    if alternatives := re.fullmatch(r"(.+或.+?)(?:中)?(?:任选(?:一种|一样|其一)|选一种|二选一|之一)", text):
        if not apply_food_or_recipe(prefs, "require", alternatives.group(1), vocabulary, recipes, allow_unknown=True):
            intent.clarify.append(original)
        return False
    if preferred := PREFERRED.match(text):
        if apply_food_or_recipe(prefs, "prefer", text[preferred.end():], vocabulary, recipes):
            return False
    if apply_food_or_recipe(prefs, "exclude" if continuing_exclusion else "prefer", text, vocabulary, recipes):
        return continuing_exclusion

    intent.clarify.append(original)
    return False


def inherited_scope(text, previous):
    """Carry an explicitly named meal into adjacent clauses unless the text switches scope."""
    if not previous or DAY_SCOPE.search(text) or GENERAL_ALLERGY.search(text):
        return None
    if any(re.fullmatch(aliases, strip_tail(strip_lead_in(text.strip()), TRAILING))
           for aliases in GOALS.values()):
        return None
    # An unqualified standing exclusion is conservative: treat it as whole-day.
    # Preparation phrasing such as "别放" may naturally continue a named meal.
    if re.search(r"忌口|不能(?:吃|碰)|不(?:想)?吃|排除|避开", text) and not re.search(r"这[餐顿]|这碗|这一餐", text):
        return None
    return previous


def clause_context(text, previous):
    """Return inherited scope for a clause and the scope carried to the next clause."""
    markers = list(MEAL_MARKERS.finditer(text))
    if markers:
        return None, MEAL_WORDS[markers[-1].group()]
    scope = inherited_scope(text, previous)
    return scope, scope


def interpret_locally(message, vocabulary, recipes):
    text = expand_meal_scopes(normalize_skip_order(unicodedata.normalize("NFKC", message).lower().strip()))
    text = re.sub(r"(?<![\d.])\d{1,3}(?:,\d{3})+(?!\d)", lambda match: match[0].replace(",", ""), text)
    intent = DietIntent()
    context = []
    continuing_exclusion = False
    exclusion_scope = None
    active_meal = None
    for clause in re.split(r"[,;。!?\n]+|但是|但|不过|另外|同时|而且|并且|[也又、](?=不|别|忌|想|希望|少盐|低盐|少油|预算)"
                           r"|(?<=减脂)(?=不吃|别放|不要)|(?<=一点)(?=不吃|别放|不要)|(?<=高蛋白)(?=低脂|低碳)"
                           r"|(?<=不舒服)(?=想|希望|能不能|可以|有没有)|(?<=没精神)(?=想|希望|能不能|可以|有没有)", text):
        if MEAL_CONTEXT.fullmatch(strip_lead_in(clause.strip())):
            context.append(clause.strip())
            continuing_exclusion = False
            continue
        sections = MEAL_MARKERS.split(clause)
        if sections[0].strip():
            continued = continuing_exclusion and food_terms(sections[0], vocabulary, known_only=True)
            scope = exclusion_scope if continued else inherited_scope(sections[0], active_meal)
            prefs = intent.meals.setdefault(scope, MealIntent()) if scope else intent
            active_meal = scope
            continuing_exclusion = parse_clause(sections[0], prefs, intent, vocabulary, recipes, continuing_exclusion)
            exclusion_scope = scope
        for marker, content in zip(sections[1::2], sections[2::2]):
            meal = MEAL_WORDS[marker]
            prefs = intent.meals.setdefault(meal, MealIntent())
            continuing_exclusion = parse_clause(content, prefs, intent, vocabulary, recipes, False)
            exclusion_scope = meal
            active_meal = meal
        if not clause.strip():
            continuing_exclusion = False
    if context and not intent.model_dump(exclude_defaults=True):
        intent.clarify.extend(context)
    return intent
