from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from .intake_estimate import QUANTITIES

Meal = Literal["breakfast", "lunch", "dinner"]
Flavor = Literal["清淡", "家常", "微辣"]
Goal = Literal["maintain", "lose", "gain"]
PositiveId = Annotated[int, Field(gt=0, le=2_147_483_647)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Login(Input):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=128)


class Profile(Input):
    display_name: Name
    age: int = Field(ge=19, le=78)
    sex: Literal["female", "male"]
    height_cm: float = Field(ge=130, le=220)
    weight_kg: float = Field(ge=40, le=200)
    activity: Literal["low", "light", "moderate", "high"]
    goal: Goal
    preferred_flavor: Flavor
    excluded_ingredients: list[PositiveId] = Field(max_length=100)


class PlanRequest(Input):
    message: str = Field(default="", max_length=300)
    exclude: list[PositiveId] = Field(default_factory=list, max_length=100)
    vegetarian: bool = False


class PhotoInput(Input):
    # Omitted on edit keeps the original. An explicit null removes it.
    photo_base64: str | None = Field(default=None, max_length=6_990_508, repr=False)


class Record(PhotoInput):
    dish_id: PositiveId
    meal: Meal
    eaten_on: date
    portions: float | None = Field(default=None, gt=0, le=5)
    quantity: str | None = Field(default=None, max_length=24)
    plan_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    plan_meal: Meal | None = None

    @model_validator(mode="after")
    def plan_fields(self):
        if (self.portions is None) == (self.quantity is None) or (self.quantity is not None and self.quantity not in QUANTITIES):
            raise ValueError("请选择常用用量或填写克数换算值。")
        if (self.plan_id is None) != (self.plan_meal is None):
            raise ValueError("方案编号与原餐次必须同时填写。")
        return self


class ActualRecord(PhotoInput):
    """A correction or new actual meal, independent of the historical plan."""
    kind: Literal["catalog", "custom", "skipped"]
    meal: Meal
    eaten_on: date
    dish_id: PositiveId | None = None
    grams: float | None = Field(default=None, gt=0, le=10000)
    quantity: str | None = Field(default=None, max_length=24)
    estimate_missing: bool = False
    name: str | None = Field(default=None, min_length=1, max_length=240)
    amount_note: str | None = Field(default=None, max_length=160)
    kcal: float | None = Field(default=None, ge=0, le=100000)
    protein: float | None = Field(default=None, ge=0, le=10000)
    carbs: float | None = Field(default=None, ge=0, le=10000)
    fat: float | None = Field(default=None, ge=0, le=10000)

    @model_validator(mode="after")
    def validate_kind(self):
        manual_values = (self.name, self.amount_note, self.kcal, self.protein, self.carbs, self.fat)
        if self.kind == "catalog":
            if (self.dish_id is None or (self.grams is None) == (self.quantity is None)
                    or (self.quantity is not None and self.quantity not in QUANTITIES)
                    or self.estimate_missing or any(v is not None for v in manual_values)):
                raise ValueError("请选择真实菜品和常用用量，或填写实际克数。")
        elif self.kind == "custom":
            if not self.name or self.dish_id is not None or self.quantity is not None:
                raise ValueError("请填写自定义餐食名称，不需要选择菜库菜品。")
        elif self.dish_id is not None or self.grams is not None or self.quantity is not None or self.estimate_missing or any(v is not None for v in manual_values):
            raise ValueError("未进食记录不能包含菜品或摄入量。")
        if self.kind == "skipped" and self.photo_base64 is not None:
            raise ValueError("未进食记录不能附带餐食照片。")
        return self


class NewUser(Input):
    username: str = Field(min_length=1, max_length=40)
    display_name: Name
    password: str = Field(min_length=8, max_length=128)


class UserEnabled(Input):
    enabled: bool


class UserRole(Input):
    role: Literal["member", "dish_admin", "user_admin"]


class ResetPassword(Input):
    password: str = Field(min_length=8, max_length=128)


class RecipeIngredient(Input):
    id: PositiveId
    grams: int = Field(gt=0, le=1000)


class DishInput(Input):
    name: Name
    meal: Meal
    flavor: Flavor
    description: str = Field(max_length=160)
    ingredients: list[RecipeIngredient] = Field(min_length=1, max_length=25)
