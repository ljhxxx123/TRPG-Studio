"""Random dice rolls for the authoritative game engine."""
import re
import secrets


_RNG = secrets.SystemRandom()
_NORMAL = re.compile(r"([1-9][0-9]{0,2})?d([1-9][0-9]{0,4})([+-][0-9]{1,4})?")
_SPECIAL = re.compile(r"(adv|dis)([+-][0-9]{1,4})?")


def validate_formula(formula: str) -> str:
    if not isinstance(formula, str) or len(formula) > 40:
        raise ValueError("骰子格式无效")
    normalized = "".join(formula.lower().split())
    if not (_NORMAL.fullmatch(normalized) or _SPECIAL.fullmatch(normalized)):
        raise ValueError("骰子格式无效，示例 1d20+5、adv+5、dis+1、5d8")
    return normalized


def roll(formula: str, label: str | None = None) -> dict:
    formula = validate_formula(formula)
    special = _SPECIAL.fullmatch(formula)
    if special:
        mode, adjustment = special.groups()
        rolls = [_RNG.randint(1, 20) for _ in range(2)]
        result = max(rolls) if mode == "adv" else min(rolls)
        natural = result
    else:
        count_text, sides_text, adjustment = _NORMAL.fullmatch(formula).groups()
        count, sides = int(count_text or 1), int(sides_text)
        rolls = [_RNG.randint(1, sides) for _ in range(count)]
        result = sum(rolls)
        natural = result if count == 1 and sides == 20 else None
    modifier = int(adjustment or 0)
    return {
        "label": label or formula,
        "formula": formula,
        "rolls": rolls,
        "modifier": modifier,
        "total": result + modifier,
        "natural": natural,
        "critical": {1: "fail", 20: "success"}.get(natural),
        "detail": f"{formula} ({', '.join(map(str, rolls))}) → {result + modifier}",
    }
