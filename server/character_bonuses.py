"""Character sheet calculations for fifth-edition checks and advancement."""
from copy import deepcopy

CAMPAIGN_ID = "waterdeep-tidebell"
ABILITY_CODES = ("STR", "DEX", "CON", "INT", "WIS", "CHA")
SKILL_ABILITIES = {
    "运动": "STR",
    "杂技": "DEX", "巧手": "DEX", "隐匿": "DEX",
    "奥秘": "INT", "历史": "INT", "调查": "INT", "自然": "INT", "宗教": "INT",
    "驯兽": "WIS", "洞悉": "WIS", "医药": "WIS", "察觉": "WIS", "生存": "WIS",
    "欺瞒": "CHA", "威吓": "CHA", "表演": "CHA", "游说": "CHA",
}

def fill_missing(target, defaults):
    changed = False
    for key, value in defaults.items():
        if key not in target:
            target[key] = deepcopy(value)
            changed = True
        elif isinstance(target[key], dict) and isinstance(value, dict):
            changed |= fill_missing(target[key], value)
    return changed


def recalculate_level_bonuses(actor, previous):
    """Refresh ability- and proficiency-based fields after a level change."""
    modifiers = {
        ability: (score - 10) // 2 for ability, score in actor["attributes"].items()
        if ability in ABILITY_CODES and type(score) is int
    }
    proficiency = actor["proficiency_bonus"]
    old_modifiers = previous.get("ability_modifiers", {})
    old_proficiency = previous.get("proficiency_bonus", 2 + (previous["level"] - 1) // 4)
    untrained = proficiency // 2 if actor.get("jack_of_all_trades") else 0
    check_bonus = dict.fromkeys(modifiers, untrained)
    if actor.get("subclass") == "冠军勇士" and actor["level"] >= 7:
        for ability in ("STR", "DEX", "CON"):
            check_bonus[ability] = (proficiency + 1) // 2
    checks = {ability: modifier + check_bonus[ability] for ability, modifier in modifiers.items()}
    trained = actor.get("skill_proficiencies", [])
    expertise = actor.get("expertise", [])
    skills = {
        skill: modifiers[ability] + (
            2 * proficiency if skill in expertise else proficiency if skill in trained else check_bonus[ability]
        )
        for skill, ability in SKILL_ABILITIES.items() if ability in modifiers
    }
    saves = actor.get("saving_proficiencies", [])
    actor.update(
        ability_modifiers=modifiers, ability_check_bonuses=checks, initiative_bonus=checks.get("DEX", 0),
        saving_throw_bonuses={
            ability: modifier + (proficiency if ability in saves else 0)
            for ability, modifier in modifiers.items()
        },
        skill_bonuses=skills,
        passive_scores={
            skill: 10 + skills[skill]
            for skill in dict.fromkeys((*actor.get("passive_scores", {}), "察觉", "洞悉"))
            if skill in skills
        },
    )
    if (casting_ability := actor.get("casting_ability")) in modifiers:
        actor["spell_attack"] = modifiers[casting_ability] + proficiency
        actor["spell_dc"] = 8 + actor["spell_attack"]
    if actor.get("artificers_lore"):
        actor.setdefault("conditional_bonuses", {})["工匠学识"] = modifiers["INT"] + 2 * proficiency
    if actor.get("ac_uses_dex") and type(actor.get("ac")) is int:
        actor["ac"] += modifiers["DEX"] - old_modifiers.get("DEX", modifiers["DEX"])
    for name, weapon in actor.get("weapon_attacks", {}).items():
        ability = weapon.get("ability")
        if ability not in modifiers:
            continue
        delta = modifiers[ability] - old_modifiers.get(ability, modifiers[ability])
        if type(weapon.get("attack_bonus")) is int:
            weapon["attack_bonus"] += delta
            if weapon.get("proficient", True):
                weapon["attack_bonus"] += proficiency - old_proficiency
        dice = weapon.get("damage_dice")
        damage = weapon.get("damage", "")
        if dice and damage.startswith(dice):
            suffix = damage[len(dice):]
            if not suffix or suffix[0] in "+-" and suffix[1:].isdecimal():
                damage_bonus = (int(suffix) if suffix else 0) + delta
                weapon["damage"] = f"{dice}{damage_bonus:+d}" if damage_bonus else dice
