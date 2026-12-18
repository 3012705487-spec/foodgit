"""Resolve recipe names and preparation terms against the current catalog."""
import re

from .seed_expansion import SOFT_DISH_NAMES as EXPANSION_SOFT_NAMES
from .seed_catalog import SOFT_DISH_NAMES as CATALOG_SOFT_NAMES

SOFT_DISH_NAMES = EXPANSION_SOFT_NAMES | CATALOG_SOFT_NAMES


TAG_PATTERNS = {
    "粥类": r"粥",
    "汤羹类": r"汤|羹",
    "面食": r"荞麦面|拌面|面条|拉面|挂面|乌冬|吐司|面包|三明治|馒头|窝头|面饼|饼",
    "面条类": r"荞麦面|拌面|汤面|面条|拉面|挂面|乌冬|米线",
    "饭类": r"米饭|软饭|烩饭|焖饭|拌饭|炒饭|蒸饭|饭团|杂粮饭|小米饭|藜麦饭",
    "蒸制": r"蒸",
    "炖煮": r"煮|炖|煨|焖|煲|烩|粥",
    "烤制": r"烤|焗",
    "煎制": r"煎",
    "炒制": r"炒",
    "油炸": r"油炸|炸制|炸锅|炸鸡|炸鱼|炸虾|炸薯条",
}
TAG_ALIASES = {
    "粥": "粥类", "喝粥": "粥类", "汤": "汤羹类", "汤羹": "汤羹类", "羹": "汤羹类",
    "面": "面条类", "面条": "面条类", "米饭类": "饭类", "蒸菜": "蒸制", "水煮": "炖煮",
    "炖菜": "炖煮", "煮炖": "炖煮", "烤": "烤制", "煎": "煎制", "炒": "炒制",
    "炸": "油炸", "软烂": "软口感",
}


class RecipeVocabulary:
    def __init__(self, catalog=()):
        self.tags = {tag: set() for tag in (*TAG_PATTERNS, "软口感")}
        self.names = {}
        self.by_id = {}
        self.by_meal = {}
        for dish in catalog:
            name = dish["name"]
            self.by_id[dish["id"]] = dish
            self.names.setdefault(name, set()).add(dish["id"])
            self.by_meal.setdefault(dish["meal"], []).append(name)
            text = f"{name} {dish['description']}"
            for tag, pattern in TAG_PATTERNS.items():
                if re.search(pattern, text):
                    self.tags[tag].add(dish["id"])
            if name in SOFT_DISH_NAMES:
                self.tags["软口感"].add(dish["id"])
        self.ids = {**self.tags, **self.names}
        for alias, tag in TAG_ALIASES.items():
            self.ids.setdefault(alias, self.tags[tag])
