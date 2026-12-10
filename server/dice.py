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
    return _roll(validate_formula(formula), label)


def _roll(formula: str, label: str | None, *, critical_damage: bool = False) -> dict:
    special = _SPECIAL.fullmatch(formula)
    if special:
        mode, adjustment = special.groups()
        rolls = [_RNG.randint(1, 20) for _ in range(2)]
        result = max(rolls) if mode == "adv" else min(rolls)
        natural = result
    else:
        count_text, sides_text, adjustment = _NORMAL.fullmatch(formula).groups()
        count, sides = int(count_text or 1), int(sides_text)
        if critical_damage:
            # A valid damage pool can exceed the input dice-count limit after doubling.
            count *= 2
            formula = f"{count}d{sides}{adjustment or ''}"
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


def _explicit_weapon_damage(item: dict) -> re.Match[str] | None:
    label = item["label"]
    if (item.get("damage_formula") or "伤害" not in label
            or any(word in label for word in ("额外", "附加", "附伤", "追加", "神圣斩击", "偷袭"))):
        return None
    dice = _NORMAL.fullmatch(validate_formula(item["formula"]))
    if dice and not (int(dice[1] or 1) == 1 and dice[2] == "20"):
        return dice
    return None


def roll_planned(plan: list[dict]) -> list[dict]:
    """Roll the plan and place saved weapon damage immediately after its attack."""
    results = []
    items = iter(enumerate(plan))
    for index, item in items:
        attack = roll(item["formula"], item["label"])
        results.append(attack)
        saved_damage = item.get("damage_formula")
        if not saved_damage:
            continue

        crit = attack["critical"] == "success"
        following = plan[index + 1] if index + 1 < len(plan) else None
        explicit = _explicit_weapon_damage(following) if following else None
        if explicit:
            next(items)
            # Legacy plans may already supply the doubled dice with the saved modifier.
            base = _NORMAL.fullmatch(saved_damage)
            doubled = (base and int(explicit[1] or 1) == 2 * int(base[1] or 1)
                       and explicit[2] == base[2] and int(explicit[3] or 0) == int(base[3] or 0))
            results.append(_roll(explicit[0], following["label"], critical_damage=crit and not doubled))
            continue

        damage_label = "重击伤害" if crit else "伤害"
        label = f"{item['label']} · {damage_label}（未命中则忽略）"
        results.append(_roll(saved_damage, label, critical_damage=crit))
    return results
