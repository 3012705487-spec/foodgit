"""Number the user's clauses and validate DeepSeek's answer one clause at a time."""
import re
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from .intents import DietIntent, expand_meal_scopes, normalize_skip_order
from .models import Input


class ClauseAnswer(Input):
    id: int = Field(ge=1)
    status: Literal["applied", "context", "unresolved"]
    intent: DietIntent | None = None
    reason: Literal["missing_data", "unsupported_scope", "ambiguous"] = "ambiguous"
    required: bool = True
    unresolved_text: str | None = Field(default=None, min_length=1, max_length=140)

    @model_validator(mode="after")
    def validate_status(self):
        if self.status == "applied" and not has_conditions(self.intent):
            raise ValueError("An applied clause must contain a planning condition.")
        if self.status == "context" and self.intent is not None:
            raise ValueError("Context does not carry planning conditions.")
        return self


class ModelAnswer(Input):
    """Advertised contract: each element has the actual planner-facing schema."""
    clauses: list[ClauseAnswer] = Field(max_length=180)


class ModelEnvelope(Input):
    """Read the envelope first so a single malformed clause cannot discard the others."""
    clauses: list[object] = Field(max_length=180)


def has_conditions(intent):
    if intent is None:
        return False
    return bool(intent.model_dump(exclude_defaults=True, exclude={"clarify", "unresolved", "meals"})) or any(
        prefs.model_dump(exclude_defaults=True) for prefs in intent.meals.values()
    )


def request_clauses(text):
    text = expand_meal_scopes(normalize_skip_order(text))
    # Keep commas inside standard thousands separators, and leave food list punctuation intact.
    text = re.sub(r"(?<![\d.])\d{1,3}(?:[,，]\d{3})+(?!\d)", lambda match: re.sub(r"[,，]", "", match[0]), text)
    return [part.strip() for part in re.split(r"[,，;；。!！?？\n]+|但是|不过|另外|同时|而且|并且|但(?=必须|不|别|要|只|全天|早餐|早饭|午饭|午餐|晚饭|晚餐)", text) if part.strip()]


def read_coverage(content, count):
    answers = {}
    seen = set()
    for raw in ModelEnvelope.model_validate_json(content, strict=True).clauses:
        # A duplicate invalid object must also invalidate the repeated ID.
        # Otherwise, the accepted result depends on which invalid fields were present.
        index = raw.get("id") if isinstance(raw, dict) else None
        if type(index) is not int or not 1 <= index <= count:
            continue
        if index in seen:
            answers.pop(index, None)
            continue
        seen.add(index)
        try:
            answers[index] = ClauseAnswer.model_validate(raw, strict=True)
        except ValidationError:
            continue
    return answers
