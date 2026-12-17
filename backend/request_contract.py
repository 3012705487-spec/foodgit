"""Number the user's clauses and validate DeepSeek's answer one clause at a time."""
import re
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from .intents import DietIntent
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
    clauses: list[object] = Field(max_length=180)


def has_conditions(intent):
    if intent is None:
        return False
    return bool(intent.model_dump(exclude_defaults=True, exclude={"clarify", "unresolved", "meals"})) or any(
        prefs.model_dump(exclude_defaults=True) for prefs in intent.meals.values()
    )


def request_clauses(text):
    # Keep commas inside standard thousands separators, and leave food list punctuation intact.
    text = re.sub(r"(?<![\d.])\d{1,3}(?:[,，]\d{3})+(?!\d)", lambda match: re.sub(r"[,，]", "", match[0]), text)
    return [part.strip() for part in re.split(r"[,，;；。!！?？\n]+", text) if part.strip()]


def read_coverage(content, count):
    answers = {}
    seen = set()
    for raw in ModelAnswer.model_validate_json(content).clauses:
        try:
            answer = ClauseAnswer.model_validate(raw)
        except ValidationError:
            continue
        if answer.id > count:
            continue
        if answer.id in seen:
            answers.pop(answer.id, None)
        else:
            answers[answer.id] = answer
        seen.add(answer.id)
    return answers
