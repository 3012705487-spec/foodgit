"""Regression tests for the 300-recipe upgrade, strict exclusions and gram display."""
from collections import Counter
from datetime import date
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

from backend.agent import generate_plan
from backend.intent_client import planner_context
from backend.recipe_tags import RecipeVocabulary
from backend.storage import Invalid, MEALS, Store
from backend.intents import FoodVocabulary


class CatalogV4(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.store = Store(Path(folder) / "food.sqlite3")
        self.store.initialize()
        self.catalog, self.count = self.store.dishes()
        self.ingredients = self.store.ingredients()

    def plan(self, message="", excluded=(), vegetarian=False):
        return generate_plan(self.store, 1, {
            "message": message, "exclude": list(excluded), "vegetarian": vegetarian,
        })

    def test_exact_catalog_count_unique_recipes_and_energy_bands(self):
        self.assertEqual(self.count, 300)
        self.assertEqual(len({dish["name"] for dish in self.catalog}), 300)
        self.assertEqual(Counter(dish["meal"] for dish in self.catalog),
                         {"breakfast": 101, "lunch": 100, "dinner": 99})
        for meal in MEALS:
            dishes = [dish for dish in self.catalog if dish["meal"] == meal]
            self.assertTrue(any(dish["kcal"] < 400 for dish in dishes))
            self.assertTrue(any(400 <= dish["kcal"] < 600 for dish in dishes))
            self.assertTrue(any(600 <= dish["kcal"] < 800 for dish in dishes))
            self.assertTrue(any(dish["kcal"] >= 800 for dish in dishes))
            self.assertTrue(any(dish["flavor"] == "微辣" for dish in dishes))
            self.assertTrue(any(not ({"meat", "seafood", "egg", "dairy"} &
                                     {item["category"] for item in dish["ingredients"]})
                                for dish in dishes))
            for dish in dishes:
                self.assertEqual(sum(item["grams"] for item in dish["ingredients"]), dish["grams"])
                self.assertGreater(dish["kcal"], 0)
        self.store.initialize()
        self.assertEqual(self.store.dishes()[1], 300)

    def test_all_builtin_recipes_are_visible_to_deepseek(self):
        recipes = RecipeVocabulary(self.catalog)
        context = planner_context("想要多样搭配", FoodVocabulary(self.ingredients), recipes, ["想要多样搭配"])
        self.assertEqual({card["id"] for card in context["catalog_candidates"]},
                         {dish["id"] for dish in self.catalog})

    def test_multiselect_exclusions_and_vegan_random_matrix(self):
        ids = [item["id"] for item in self.ingredients]
        random = Random(20261218)
        for count in (0, 5, 10, 20, 30):
            for _ in range(5):
                excluded = set(random.sample(ids, count))
                with self.subTest(count=count, excluded=excluded):
                    plan = self.plan("全素，不吃辣", excluded)
                    self.assertEqual([meal["meal"] for meal in plan["meals"]], list(MEALS))
                    used = {item["id"] for meal in plan["meals"] for item in meal["ingredients"]}
                    self.assertFalse(excluded & used)
                    self.assertFalse(used & {item["id"] for item in self.ingredients
                                             if item["category"] in {"meat", "seafood", "egg", "dairy"}})
                    self.assertTrue(all(meal["flavor"] != "微辣" for meal in plan["meals"]))
                    self.assertTrue(all(row["status"] == "met" for row in plan["review"] if row["required"]))

    def test_cross_meal_fallback_and_impossible_all_excluded(self):
        # Keep only the ingredients in an actual lunch recipe and exclude every
        # other ingredient. The planner may reuse a valid recipe in another meal,
        # but must never relax an exclusion.
        dish = next(dish for dish in self.catalog if dish["name"] == "冬瓜鳕鱼清蒸米饭盘")
        allowed = {item["id"] for item in dish["ingredients"]}
        exclusions = {item["id"] for item in self.ingredients} - allowed
        plan = self.plan("", exclusions)
        self.assertTrue(plan["search"]["alternate_meals"])
        self.assertTrue(any(meal["catalog_meal"] != meal["meal"] for meal in plan["meals"]))
        self.assertTrue(all(item["id"] in allowed for meal in plan["meals"] for item in meal["ingredients"]))
        self.assertTrue(any("其他餐次" in line for line in plan["explanation"]))
        with self.assertRaises(Invalid):
            self.plan("", [item["id"] for item in self.ingredients])

    def test_one_recipe_per_meal_gram_display_and_accurate_record(self):
        plan = self.plan("早餐喝粥，晚餐少吃点")
        self.assertEqual(len(plan["meals"]), 3)
        self.assertTrue(all(meal["standard_grams"] > 0 for meal in plan["meals"]))
        self.assertTrue(any(meal["portions"] == 1 for meal in plan["meals"]))
        for meal in plan["meals"]:
            self.assertAlmostEqual(meal["grams"], sum(i["grams"] for i in meal["ingredients"]), delta=0.3)
            self.assertAlmostEqual(meal["grams"], meal["standard_grams"] * meal["portions"], delta=0.1)
        self.assertNotRegex("\n".join(plan["explanation"]), r"\d+(?:\.\d+)?\s*份")
        meal = plan["meals"][0]
        self.store.log_meal(1, {"dish_id": meal["dish_id"], "meal": meal["meal"],
                               "portions": meal["portions"], "eaten_on": date.today()})
        record = self.store.records(1, 1, 10)[0][0]
        self.assertAlmostEqual(record["grams"], meal["grams"], delta=0.1)
        self.assertAlmostEqual(record["kcal"], meal["nutrients"]["kcal"], delta=0.1)


if __name__ == "__main__":
    unittest.main()
