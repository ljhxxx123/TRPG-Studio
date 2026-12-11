"""Single-class character advancement under the 2014 fifth-edition rules."""
import hashlib
import re
from copy import deepcopy

from .character_bonuses import (
    ABILITY_CODES, fill_missing, recalculate_level_bonuses,
)
from .character_identity import normalize_role

XP = (0, 0, 300, 900, 2700, 6500, 14000, 23000, 34000, 48000, 64000, 85000,
      100000, 120000, 140000, 165000, 195000, 225000, 265000, 305000, 355000)
FULL_SLOTS = (
    (), (2,), (3,), (4, 2), (4, 3), (4, 3, 2), (4, 3, 3), (4, 3, 3, 1),
    (4, 3, 3, 2), (4, 3, 3, 3, 1), (4, 3, 3, 3, 2), (4, 3, 3, 3, 2, 1),
    (4, 3, 3, 3, 2, 1), (4, 3, 3, 3, 2, 1, 1), (4, 3, 3, 3, 2, 1, 1),
    (4, 3, 3, 3, 2, 1, 1, 1), (4, 3, 3, 3, 2, 1, 1, 1),
    (4, 3, 3, 3, 2, 1, 1, 1, 1), (4, 3, 3, 3, 3, 1, 1, 1, 1),
    (4, 3, 3, 3, 3, 2, 1, 1, 1), (4, 3, 3, 3, 3, 2, 2, 1, 1),
)
THIRD_SLOTS = (
    (), (), (), (2,), (3,), (3,), (3,), (4, 2), (4, 2), (4, 2), (4, 3), (4, 3),
    (4, 3), (4, 3, 2), (4, 3, 2), (4, 3, 2), (4, 3, 3), (4, 3, 3), (4, 3, 3),
    (4, 3, 3, 1), (4, 3, 3, 1),
)
BARD_SPELLS = (0, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 15, 15, 16, 18, 19, 19, 20, 22, 22, 22)
KNIGHT_SPELLS = (0, 0, 0, 3, 4, 4, 4, 5, 6, 6, 7, 8, 8, 9, 10, 10, 11, 11, 11, 12, 13)
CLASSES = {
    "bard": (8, "known", "CHA", ("DEX", "CHA")),
    "fighter": (10, "none", None, ("STR", "CON")),
    "wizard": (6, "spellbook", "INT", ("INT", "WIS")),
    "cleric": (8, "prepared", "WIS", ("WIS", "CHA")),
    "druid": (8, "prepared", "WIS", ("INT", "WIS")),
    "paladin": (10, "prepared", "CHA", ("WIS", "CHA")),
}
CASTING_ABILITY_NAMES = {"CHA": "魅力", "INT": "智力", "WIS": "感知"}
SUBCLASSES = {
    "bard": (3, ("逸闻学院", "勇气学院")),
    "fighter": (3, ("冠军勇士", "战斗大师", "奥法骑士")),
    "wizard": (2, ("防护学派", "咒法学派", "预言学派", "惑控学派", "塑能学派", "幻术学派", "死灵学派", "变化学派")),
    "cleric": (1, ("知识领域", "生命领域", "光明领域", "自然领域", "风暴领域", "诡术领域", "战争领域")),
    "druid": (2, ("大地结社", "月亮结社")),
    "paladin": (3, ("奉献之誓", "古贤之誓", "复仇之誓")),
}
FEATURES = {
    "bard": {3: ("吟游诗人学院", "专精"), 5: ("激励之源",), 6: ("反迷惑",),
             10: ("专精", "魔法奥秘"), 14: ("魔法奥秘",), 18: ("魔法奥秘",), 20: ("卓越激励",)},
    "fighter": {3: ("武术范型",), 5: ("额外攻击",), 9: ("不屈",), 11: ("额外攻击（2）",),
                13: ("不屈（2 次）",), 17: ("动作如潮（2 次）", "不屈（3 次）"), 20: ("额外攻击（3）",)},
    "wizard": {2: ("奥术传统",), 18: ("法术精通",), 20: ("标志法术",)},
    "cleric": {2: ("引导神力",), 5: ("摧毁不死生物（CR 1/2）",), 6: ("引导神力（2 次）",),
               8: ("摧毁不死生物（CR 1）",), 10: ("神圣干预",), 11: ("摧毁不死生物（CR 2）",),
               14: ("摧毁不死生物（CR 3）",), 17: ("摧毁不死生物（CR 4）",),
               18: ("引导神力（3 次）",), 20: ("神圣干预必定成功",)},
    "druid": {2: ("荒野形态", "德鲁伊结社"), 4: ("荒野形态（可游泳）",), 8: ("荒野形态（可飞行）",),
              18: ("不老身躯", "野兽施法"), 20: ("大德鲁伊",)},
    "paladin": {2: ("战斗风格", "施法", "至圣斩"), 3: ("神佑", "神圣誓言", "引导神力"),
                5: ("额外攻击",), 6: ("守护灵光",), 10: ("勇气灵光",), 11: ("精通至圣斩",),
                14: ("净化之触",), 18: ("灵光扩大至 30 尺",)},
}
SUBCLASS_MILESTONES = {
    "bard": (6, 14), "fighter": (7, 10, 15, 18), "wizard": (6, 10, 14),
    "cleric": (2, 6, 8, 17), "druid": (6, 10, 14), "paladin": (7, 15, 20),
}
SUBCLASS_FEATURES = {
    "逸闻学院": {3: ("额外熟练", "尖刻言辞"), 6: ("额外魔法奥秘",), 14: ("无双技艺",)},
    "勇气学院": {3: ("额外熟练", "战斗激励"), 6: ("额外攻击",), 14: ("战斗魔法",)},
    "冠军勇士": {3: ("精通重击",), 7: ("杰出运动员",), 10: ("额外战斗风格",),
                 15: ("卓越重击",), 18: ("生还者",)},
    "战斗大师": {3: ("战斗卓越", "战争学徒"), 7: ("知己知彼",), 10: ("强化战斗卓越",),
                 15: ("百折不挠",), 18: ("强化战斗卓越（d12）",)},
    "奥法骑士": {3: ("施法", "武器联结"), 7: ("战争魔法",), 10: ("奥法打击",),
                 15: ("奥法冲锋",), 18: ("强化战争魔法",)},
    "塑能学派": {2: ("塑能学者", "法术塑形"), 6: ("强效戏法",), 10: ("强化塑能",), 14: ("超限施法",)},
}
FEATURE_NOTES = {
    "吟游诗人学院": "选择一所学院，获得该学院的职业特性。",
    "专精": "所选熟练技能的检定使用双倍熟练加值。",
    "激励之源": "短休或长休后恢复所有已消耗的诗人激励。",
    "反迷惑": "用动作演奏。表演持续期间，30 尺内能听到你的友方对抗恐慌和魅惑的豁免具有优势。",
    "魔法奥秘": "学习来自任意职业列表的两个戏法或可施放的环阶法术。",
    "卓越激励": "掷先攻时，如果没有任何剩余的诗人激励使用次数，恢复一次。",
    "额外魔法奥秘": "学习来自任意职业列表的两个戏法或可施放的环阶法术，不计入通常的已知法术数量。",
    "尖刻言辞": "使用反应并消耗一次诗人激励，从可听见你的目标的攻击、属性检定或伤害掷骰中扣除激励骰结果。",
    "战斗激励": "受到激励的生物还可以把激励骰加在武器伤害上，或用反应加到对单次攻击的 AC 上。",
    "额外攻击": "在自己的回合执行攻击动作时，可以攻击两次。",
    "额外攻击（2）": "在自己的回合执行攻击动作时，可以攻击三次。",
    "额外攻击（3）": "在自己的回合执行攻击动作时，可以攻击四次。",
    "武术范型": "选择一种武术范型，获得该范型的职业特性。",
    "精通重击": "武器攻击的攻击骰掷出 19 或 20 时造成重击。",
    "卓越重击": "武器攻击的攻击骰掷出 18、19 或 20 时造成重击。",
    "杰出运动员": "未计入熟练的力量、敏捷或体质检定额外加上半数熟练加值（向上取整），助跑跳远距离另有加成。",
    "不屈": "可以重掷一次失败的豁免并使用新结果，长休恢复。",
    "不屈（2 次）": "每次长休之间可以使用两次不屈。",
    "不屈（3 次）": "每次长休之间可以使用三次不屈。",
    "动作如潮（2 次）": "每次短休或长休之间可使用两次动作如潮，同一回合仅可使用一次。",
    "战斗卓越": "学习战技。消耗卓越骰可在符合战技条件时施展，短休或长休后恢复卓越骰。",
    "武器联结": "与武器建立联结后，未失能时无法被解除武装，并可用附赠动作从同一位面召回武器。",
    "法术精通": "选择法术书中的一道 1 环和一道 2 环法术。准备后可按最低环阶施展而无需消耗法术位。",
    "标志法术": "选择法术书中的两道 3 环法术。它们始终准备且不计入限额，每道每次短休或长休之间可免费施展一次。",
    "强效戏法": "对抗你的伤害戏法并成功通过豁免的生物仍受到一半伤害，且免除其他效果。",
    "强化塑能": "可将智力调整值加到一道法师塑能法术的一次伤害掷骰上。",
    "超限施法": "能将造成伤害的 1 至 5 环法师法术的伤害最大化。同一长休内重复使用会受到黯蚀伤害。",
}


def proficiency_bonus(level):
    return 2 + (level - 1) // 4


def modifier(actor, ability):
    return (actor.get("attributes", {}).get(ability, 10) - 10) // 2


def casting_mode(actor, subclass):
    cls = actor["class_id"]
    if cls == "fighter":
        return "known" if subclass == "奥法骑士" else "none"
    return CLASSES[cls][1]


def spell_slots(actor, level, subclass):
    cls = actor["class_id"]
    if cls == "fighter":
        slots = THIRD_SLOTS[level] if subclass == "奥法骑士" else ()
    elif cls == "paladin":
        slots = FULL_SLOTS[(level + 1) // 2] if level >= 2 else ()
    else:
        slots = FULL_SLOTS[level]
    return list(slots) + [0] * (9 - len(slots))


def cantrip_count(cls, level, subclass):
    if cls == "fighter":
        return (2 + (level >= 10)) if subclass == "奥法骑士" and level >= 3 else 0
    if cls == "paladin":
        return 0
    return (3 if cls in ("wizard", "cleric") else 2) + (level >= 4) + (level >= 10)


def class_resources(actor, level, subclass):
    cls = actor["class_id"]
    if cls == "bard":
        return {"max_inspiration": max(1, modifier(actor, "CHA")),
                "inspiration_die": f"1d{6 + 2 * sum(level >= n for n in (5, 10, 15))}",
                "inspiration_recharge": "short_rest" if level >= 5 else "long_rest",
                "song_of_rest_die": f"1d{6 + 2 * sum(level >= n for n in (9, 13, 17))}"}
    if cls == "fighter":
        resources = {"max_second_wind": 1, "second_wind_bonus": level,
                     "max_action_surge": int(level >= 2) + int(level >= 17)}
        if level >= 9:
            resources["max_indomitable"] = sum(level >= n for n in (9, 13, 17))
        if subclass == "战斗大师":
            resources["max_superiority_dice"] = 4 + (level >= 7) + (level >= 15)
            resources["superiority_die"] = f"1d{8 + 2 * sum(level >= n for n in (10, 18))}"
            resources["maneuver_dc"] = 8 + proficiency_bonus(level) + max(modifier(actor, "STR"), modifier(actor, "DEX"))
        return resources
    if cls == "wizard":
        return {"max_arcane_recovery": 1, "arcane_recovery_levels": (level + 1) // 2}
    if cls == "cleric":
        return {"max_channel_divinity": sum(level >= n for n in (2, 6, 18))}
    if cls == "druid":
        return {"max_wild_shape": 2, "wild_shape_unlimited": int(level >= 20)}
    return {"max_lay_on_hands": 5 * level, "max_channel_divinity": int(level >= 3),
            "max_cleansing_touch": max(1, modifier(actor, "CHA")) if level >= 14 else 0}


def add_progression_defaults(state):
    """Backfill progression data without refreshing spent resources or resetting a build."""
    if not isinstance(state, dict):
        return False
    changed = False
    for actor in state.get("party", []):
        if not isinstance(actor, dict) or type(actor.get("level")) is not int or not 1 <= actor["level"] <= 20:
            continue
        previous_role = actor.get("role")
        normalize_role(actor)
        changed |= actor.get("role") != previous_role
        if not has_class_template(actor):
            continue
        cls = actor["class_id"]
        level = actor["level"]
        hit_die, _, ability, saves = CLASSES[cls]
        mode = casting_mode(actor, actor.get("subclass"))
        defaults = {
            "hit_die_type": f"d{hit_die}", "hit_dice": actor.get("max_hit_dice", level), "max_hit_dice": level,
            "proficiency_bonus": proficiency_bonus(level),
            "saving_proficiencies": list(saves), "skill_proficiencies": [], "expertise": [], "feats": [],
            "xp": None, "next_level_xp": XP[level + 1] if level < 20 else None, "pending_level_ups": 0,
        }
        if ability or mode == "known":
            defaults["casting_ability"] = ability or "INT"
        if mode != "none":
            defaults["spellcasting_type"] = persisted_casting_type(mode)
        if mode == "spellbook":
            defaults.update(prepared_spells=actor.get("spells", []), spellbook=actor.get("available_spells", []))
        elif mode == "prepared":
            defaults.update(prepared_spells=actor.get("spells", []),
                            available_spells=actor.get("spell_list", actor.get("spellbook", [])))
        changed |= fill_missing(actor, defaults)
    if any(isinstance(actor, dict) and has_class_template(actor) for actor in state.get("party", [])):
        changed |= fill_missing(state, {"progression_mode": "milestone"})
    return changed


def canonical_spell(name):
    return name.removesuffix("（仪式）").strip()


def persisted_casting_type(mode):
    return "prepared" if mode == "spellbook" else mode


def spell_entry(actor, spell):
    """Read both spell-name references and older inline spell records."""
    name = spell.get("name") if isinstance(spell, dict) else spell
    if not isinstance(name, str) or not canonical_spell(name):
        return None
    canonical = canonical_spell(name)
    details = actor.get("spell_details", {}).get(canonical)
    entry = dict(details) if isinstance(details, dict) else {}
    if isinstance(spell, dict):
        entry.update(spell)
    level = entry.get("level", 1)
    if type(level) is not int or not 0 <= level <= 9:
        return None
    ritual = entry.get("ritual") is True or name.strip().endswith("（仪式）") or any(
        (value.get("name") if isinstance(value, dict) else value) == canonical for value in actor.get("rituals", [])
    )
    result = {"name": canonical, "level": level, "ritual": ritual}
    if isinstance(details, str):
        result["summary"] = details
    result.update({field: entry[field] for field in ("summary", "casting_time", "range")
                   if isinstance(entry.get(field), str)})
    return result


def cantrip_names(actor):
    return spell_names(actor, actor.get("cantrips", []))


def bound_ruleset(state, ruleset):
    # Library also uses the progression helpers when importing character sheets.
    from .library import BUILTIN_RULESET, DEFAULT_RULESET

    if ruleset is not None:
        if ruleset.get("id") == DEFAULT_RULESET:
            return {**BUILTIN_RULESET, **ruleset}
        return ruleset
    identifier = state.get("ruleset_id") or DEFAULT_RULESET
    return BUILTIN_RULESET if identifier == DEFAULT_RULESET else {"id": identifier}


def spell_keys(spell):
    return {canonical_spell(name).casefold() for name in (spell["name"], *spell.get("aliases", []))}


def feat_keys(feat):
    names = (feat,) if isinstance(feat, str) else (feat["name"], *feat.get("aliases", []))
    return {name.strip().casefold() for name in names}


def owned_feat_keys(actor):
    return {key for feat in actor.get("feats", []) for key in feat_keys(feat)}


def spell_names(actor, values):
    return {entry["name"].casefold() for value in values if (entry := spell_entry(actor, value))}


def learned_spell_names(actor, mode):
    fields = ("cantrips", "spells", "spellbook", "rituals", "prepared_spells")
    names = spell_names(actor, (spell for field in fields for spell in actor.get(field, [])))
    if mode == "spellbook" and "spellbook" not in actor:
        names.update(spell_names(actor, preparation_pool(actor, mode)))
    return names


def catalog_options(catalog, cls, minimum, maximum, existing=()):
    reserved = set(existing)
    eligible = [spell for spell in catalog if minimum <= spell["level"] <= maximum
                and (cls is None or cls in spell["classes"])]
    options = []
    for spell in sorted(eligible, key=lambda item: (item["level"], item["name"].casefold(), item["name"])):
        keys = spell_keys(spell)
        if not reserved.intersection(keys):
            options.append(spell)
            reserved.update(keys)
    return options


def preparation_pool(actor, mode):
    if mode == "spellbook":
        return actor.get("spellbook", actor.get("available_spells", []))
    return actor.get("available_spells", actor.get("spellbook", []))


def spellbook_rituals(actor):
    cantrips = cantrip_names(actor)
    return list(dict.fromkeys(
        entry["name"] for value in preparation_pool(actor, "spellbook") if (entry := spell_entry(actor, value))
        and entry["ritual"] and entry["level"] > 0 and entry["name"].casefold() not in cantrips
    ))


def preparation_info(actor, slots, mode, ruleset=None):
    if mode not in ("spellbook", "prepared") or not any(slots):
        return None, [], ""
    cls = actor["class_id"]
    ability = actor.get("casting_ability", CLASSES[cls][2])
    level = actor["level"]
    level_term = level // 2 if cls == "paladin" else level
    ability_modifier = modifier(actor, ability)
    total = level_term + ability_modifier
    limit = max(1, total)
    catalog = (ruleset or {}).get("spells", [])
    cantrips = cantrip_names(actor)
    catalog_pool = mode == "prepared" and not actor.get("available_spells")
    pool = (catalog_options(catalog, cls, 1, max_spell_level(slots), cantrips)
            if catalog_pool else preparation_pool(actor, mode))
    details_actor = {} if catalog_pool else actor
    options = {entry["name"]: entry for spell in pool if (entry := spell_entry(details_actor, spell))
               and 1 <= entry["level"] <= 9 and slots[entry["level"] - 1]
               and entry["name"].casefold() not in cantrips}
    level_explanation = f"等级 {level}"
    if cls == "paladin":
        level_explanation = f"等级 {level} ÷ 2（向下取整为 {level_term}）"
    formula = f"{level_explanation} + {CASTING_ABILITY_NAMES.get(ability, ability)}调整值 {ability_modifier:+d} = {total}"
    if total < limit:
        formula += f"，最低 {limit}"
    return limit, list(options.values()), formula


def max_spell_level(slots):
    return max((index for index, count in enumerate(slots, 1) if count), default=0)


def magical_secrets_count(cls, level, subclass):
    return 2 if cls == "bard" and (level in (10, 14, 18) or level == 6 and subclass == "逸闻学院") else 0


def spell_choice_info(actor, next_level, subclass, catalog, maximum):
    cls = actor["class_id"]
    mode = casting_mode(actor, subclass)
    spell_class = "wizard" if cls == "fighter" else cls
    secrets = magical_secrets_count(cls, next_level, subclass) if actor["level"] < 20 else 0
    has_options = mode != "none" and actor["level"] < 20
    catalog_class = None if secrets else spell_class
    options = catalog_options(catalog, catalog_class, 0, maximum, learned_spell_names(actor, mode)) if has_options else []
    return {
        "cantrip_options": [spell for spell in options if spell["level"] == 0],
        "spell_options": [spell for spell in options if spell["level"] > 0],
        "magical_secrets_count": secrets,
    }


def subclass_preview(actor, next_level, subclass, catalog):
    slots = spell_slots(actor, next_level, subclass)
    cls = actor["class_id"]
    spells = new_spell_count(cls, actor["level"], next_level, subclass)
    if subclass == "奥法骑士" and actor.get("subclass") != subclass:
        spells = KNIGHT_SPELLS[next_level]
    maximum = max_spell_level(slots)
    return {
        "features": list(SUBCLASS_FEATURES.get(subclass, {}).get(next_level, ())),
        "new_cantrip_count": cantrip_count(cls, next_level, subclass)
        - cantrip_count(cls, actor["level"], actor.get("subclass")),
        "new_spell_count": spells,
        "max_spell_level": maximum,
        **spell_choice_info(actor, next_level, subclass, catalog, maximum),
        "next_spell_slots": slots,
        "next_resources": class_resources(actor, next_level, subclass),
    }


def new_spell_count(cls, level, next_level, subclass):
    if level == 20:
        return 0
    if cls == "wizard":
        return 2
    if cls == "bard":
        return BARD_SPELLS[next_level] - BARD_SPELLS[level] + (2 if subclass == "逸闻学院" and next_level == 6 else 0)
    if subclass == "奥法骑士":
        return KNIGHT_SPELLS[next_level] - KNIGHT_SPELLS[level]
    return 0


def experience_info(state, actor, level):
    next_level = level + 1 if level < 20 else None
    xp_mode = actor.get("progression_mode", state.get("progression_mode", "milestone"))
    xp_mode = "xp" if xp_mode == "xp" else "milestone"
    xp = actor.get("xp", state.get("xp"))
    if type(xp) is not int or xp < 0:
        xp = 0 if xp_mode == "xp" else None
    threshold = actor.get("next_level_xp") if next_level else None
    if next_level and (type(threshold) is not int or not 0 <= threshold <= XP[-1]):
        threshold = XP[next_level]
    pending = actor.get("pending_level_ups", 0)
    if type(pending) is not int or not 0 <= pending <= 20 - level:
        pending = 0
    reason = ""
    if level == 20:
        reason = "已达到 20 级。"
    elif xp_mode == "xp" and xp < threshold:
        reason = "经验值尚未达到下一级所需门槛。"
    elif xp_mode == "milestone" and not pending:
        reason = "尚未达成剧情里程碑，待剧情推进后由地下城主授予升级。"
    milestone_reason = actor.get("milestone_reason")
    if pending and (not isinstance(milestone_reason, str) or not milestone_reason.strip()):
        milestone_reason = "地下城主已授予里程碑升级。"
    return {
        "xp": xp, "xp_mode": xp_mode, "current_level_xp": XP[level], "next_level_xp": threshold,
        "next_level": next_level, "can_level_up": not reason,
        "pending_level_ups": pending, "milestone_reason": milestone_reason if pending else "",
    }, reason


def has_class_template(actor):
    return isinstance(actor.get("class_id"), str) and actor["class_id"] in CLASSES


def progression_info(state, actor, ruleset=None):
    level = actor.get("level")
    if type(level) is not int or not 1 <= level <= 20:
        return None
    experience, reason = experience_info(state, actor, level)
    if not has_class_template(actor):
        return {**experience, "xp_only": True, "can_level_up": False}
    next_level = experience["next_level"] or level
    cls = actor["class_id"]
    subclass = actor.get("subclass")
    die = CLASSES[cls][0]
    mode = casting_mode(actor, subclass)
    slots = spell_slots(actor, next_level, subclass)
    ruleset = bound_ruleset(state, ruleset)
    catalog = ruleset.get("spells", [])
    source = {"id": ruleset.get("id"), "name": ruleset.get("name") or ruleset.get("id"), "total_spells": len(catalog)}
    feats = ruleset.get("feats", [])
    owned = owned_feat_keys(actor)
    maximum = max_spell_level(slots)
    limit, options, formula = preparation_info(actor, spell_slots(actor, level, subclass), mode, ruleset)
    subclass_level, subclass_names = SUBCLASSES[cls]
    subclass_options = list(subclass_names) if next_level >= subclass_level and not subclass and level < 20 else []
    features = list(FEATURES[cls].get(next_level, ())) if level < 20 else []
    features.extend(SUBCLASS_FEATURES.get(subclass, {}).get(next_level, ()) if level < 20 else ())
    if level < 20 and subclass and subclass not in SUBCLASS_FEATURES and next_level in SUBCLASS_MILESTONES[cls]:
        features.append(f"{subclass}特性")
    roll_seed = f"{state.get('campaign_id', '')}:{actor.get('id', '')}:{next_level}:{die}"
    rolled = 1 + int.from_bytes(hashlib.sha256(roll_seed.encode()).digest(), "big") % die
    expertise_options = [skill for skill in actor.get("skill_proficiencies", []) if skill not in actor.get("expertise", [])]
    return {
        **experience, "reason": reason,
        "fixed_hp": die // 2 + 1, "rolled_hp": rolled, "hit_die": die, "con_modifier": modifier(actor, "CON"),
        "following_level_xp": XP[next_level + 1] if next_level < 20 else None,
        "next_proficiency_bonus": proficiency_bonus(next_level),
        "asi": level < 20 and (next_level in (4, 8, 12, 16, 19) or cls == "fighter" and next_level in (6, 14)),
        "subclass_options": subclass_options, "features": features,
        "subclass_previews": {name: subclass_preview(actor, next_level, name, catalog) for name in subclass_options},
        "expertise_count": 2 if cls == "bard" and next_level in (3, 10) else 0,
        "expertise_options": expertise_options, "new_spell_count": new_spell_count(cls, level, next_level, subclass),
        "new_cantrip_count": cantrip_count(cls, next_level, subclass) - cantrip_count(cls, level, subclass),
        "can_replace_spell": level < 20 and mode == "known" and bool(actor.get("spells")),
        "max_spell_level": maximum, "spell_list_source": source,
        "feat_list_source": {"id": source["id"], "name": source["name"], "total_feats": len(feats)},
        "feat_options": [{**entry, "owned": not owned.isdisjoint(feat_keys(entry))} for entry in feats],
        **spell_choice_info(actor, next_level, subclass, catalog, maximum),
        "next_spell_slots": slots, "next_resources": class_resources(actor, next_level, subclass),
        "spellcasting_mode": mode, "preparation_limit": limit, "preparation_options": options,
        "preparation_formula": formula,
    }


def selected_actor(state, message):
    actor_id = message.get("character_id")
    actor = next(
        (record for record in state.get("party", []) if isinstance(record, dict) and record.get("id") == actor_id),
        None,
    )
    if not isinstance(actor_id, str) or actor is None or not has_class_template(actor):
        raise ValueError("找不到可管理升级的角色。")
    expected = message.get("expected_level")
    if type(expected) is not int or not 1 <= expected <= 20 or type(actor.get("level")) is not int or expected != actor["level"]:
        raise ValueError("角色等级已变更，请刷新后再试。")
    return actor


def bounded_text(value, label, limit, *, required=True):
    if not isinstance(value, str) or len(value.strip()) > limit or required and not value.strip():
        raise ValueError(f"{label}必须为{'非空且' if required else ''}至多 {limit} 字的文本。")
    return value.strip()


def named_feature(value, label):
    if isinstance(value, str) and label != "专长":
        value = {"name": value}
    if not isinstance(value, dict):
        raise ValueError(f"{label}格式无效。")
    return {
        "name": bounded_text(value.get("name"), f"{label}名称", 80),
        "summary": bounded_text(value.get("summary", ""), f"{label}说明", 500, required=label == "专长"),
    }


def read_spell(value, minimum_level, maximum_level):
    if not isinstance(value, dict):
        raise ValueError("法术需要名称与环阶。")
    level = value.get("level")
    ritual = value.get("ritual", False)
    if type(level) is not int or not minimum_level <= level <= maximum_level:
        raise ValueError("法术环阶超过当前允许的范围。")
    if type(ritual) is not bool or ritual and level == 0:
        raise ValueError("仪式标记无效，戏法不能标为仪式。")
    name = canonical_spell(bounded_text(value.get("name"), "法术名称", 80))
    if not name:
        raise ValueError("法术名称不能为空。")
    spell = {"name": name, "level": level, "ritual": ritual}
    for field, label, limit in (("casting_time", "施法时间", 80), ("range", "射程", 80), ("summary", "法术简述", 500)):
        if field in value:
            spell[field] = bounded_text(value[field], label, limit, required=False)
    return spell


def read_choices(message, field, capacity):
    choices = message.get(field, [])
    if not isinstance(choices, list) or len(choices) > capacity:
        raise ValueError(f"{field} 超过本次升级可选数量或格式错误。")
    return choices


def learn_feat(actor, value, info):
    if not isinstance(value, dict) or type(value.get("from_catalog", False)) is not bool:
        raise ValueError("专长格式无效。")
    name = bounded_text(value.get("name"), "专长名称", 80)
    key = name.casefold()
    entry = next((item for item in info["feat_options"] if key in feat_keys(item)), None)
    if key in owned_feat_keys(actor) or entry and entry["owned"]:
        raise ValueError("角色已经拥有该专长。")
    if value.get("from_catalog"):
        if entry is None or ("ruleset_id" in value and value["ruleset_id"] != info["feat_list_source"]["id"]):
            raise ValueError("所选专长须来自当前规则集。")
        feat = named_feature(entry, "专长")
        options = entry.get("ability_options", [])
    else:
        feat = named_feature(value, "专长")
        options = []
    if options:
        selected = value.get("ability")
        if selected not in options:
            raise ValueError("请选择该专长允许提升的一项属性。")
        score = actor["attributes"].get(selected, 10)
        if score >= 20:
            raise ValueError("专长的属性提升不能超过 20。")
        actor["attributes"][selected] = score + 1
        feat["ability"] = selected
    elif "ability" in value:
        raise ValueError("该专长没有可选择的属性提升。")
    if entry and value.get("from_catalog") and entry.get("aliases"):
        feat["aliases"] = list(entry["aliases"])
    actor["feats"].append(feat)
    actor.setdefault("feature_notes", {})[feat["name"]] = feat["summary"]


def apply_asi(actor, message, info):
    increases = message.get("ability_increases", {})
    feat = message.get("feat")
    if not isinstance(increases, dict):
        raise ValueError("属性提升格式无效。")
    if not info["asi"]:
        if increases or feat is not None:
            raise ValueError("本等级不提供属性提升或专长。")
        return
    if feat is not None:
        if increases:
            raise ValueError("属性提升和专长只能二选一。")
        learn_feat(actor, feat, info)
        return
    if (any(key not in ABILITY_CODES or type(value) is not int or value not in (1, 2)
            for key, value in increases.items()) or sum(increases.values()) != 2):
        raise ValueError("请选择一项属性 +2、两项属性各 +1，或一项专长。")
    for key, value in increases.items():
        score = actor["attributes"][key] + value
        if score > 20:
            raise ValueError("属性提升不能超过 20。")
        actor["attributes"][key] = score


def read_learning_spell(value, minimum, maximum, catalog_by_name):
    if not isinstance(value, dict) or value.get("from_catalog") is not True:
        return read_spell(value, minimum, maximum), None
    spell = read_spell({"name": value.get("name"), "level": value.get("level")}, minimum, maximum)
    entry = catalog_by_name.get(spell["name"].casefold())
    if not entry or entry["level"] != spell["level"]:
        raise ValueError("所选法术及环阶须与当前规则集中的条目一致。")
    return read_spell(entry, minimum, maximum), entry


def apply_spell_choices(actor, previous, message, ruleset):
    cls = actor["class_id"]
    subclass = actor.get("subclass")
    level = actor["level"]
    mode = casting_mode(actor, subclass)
    if mode != "none":
        actor["spellcasting_type"] = persisted_casting_type(mode)
        actor.setdefault("casting_ability", CLASSES[cls][2] or "INT")
    if mode == "spellbook":
        actor.setdefault("spellbook", deepcopy(preparation_pool(actor, mode)))
        actor.setdefault("prepared_spells", deepcopy(actor.get("spells", [])))
    elif mode == "prepared":
        actor.setdefault("prepared_spells", deepcopy(actor.get("spells", [])))
    slots = spell_slots(actor, level, subclass)
    max_ring = max_spell_level(slots)
    secrets = magical_secrets_count(cls, level, subclass)
    spell_class = "wizard" if cls == "fighter" else cls
    catalog_by_name = {key: entry for entry in ruleset.get("spells", []) for key in spell_keys(entry)}
    cantrip_grants = cantrip_count(cls, level, subclass) - cantrip_count(cls, previous["level"], previous.get("subclass"))
    spell_grants = new_spell_count(cls, previous["level"], level, subclass)
    if subclass == "奥法骑士" and previous.get("subclass") != subclass:
        spell_grants = KNIGHT_SPELLS[level]
    cantrips = []
    for value in read_choices(message, "new_cantrips", cantrip_grants):
        spell, entry = read_learning_spell(value, 0, 0, catalog_by_name)
        if entry and spell_class not in entry["classes"]:
            raise ValueError("新增戏法须来自该职业的法术列表。")
        cantrips.append(spell)
    spells = []
    secrets_used = 0
    for value in read_choices(message, "new_spells", spell_grants):
        spell, entry = read_learning_spell(value, 0 if secrets else 1, max_ring, catalog_by_name)
        if spell["level"] == 0 or entry and spell_class not in entry["classes"]:
            secrets_used += 1
        (spells if spell["level"] else cantrips).append(spell)
    if secrets_used > secrets:
        raise ValueError("跨职业法术与魔法奥秘戏法超过本次可选的魔法奥秘数量。")
    replacement = message.get("replace_spell")
    previous_cantrips = actor.get("cantrips", [])
    collection_key = "spellbook" if mode == "spellbook" else "spells"
    collection = actor.get(collection_key, [])
    existing = {entry["name"]: value for value in collection if (entry := spell_entry(actor, value))}
    names = learned_spell_names(actor, mode)
    for name in tuple(names):
        if name in catalog_by_name:
            names.update(spell_keys(catalog_by_name[name]))
    if replacement is not None:
        if mode != "known" or not isinstance(replacement, dict) or not isinstance(replacement.get("old"), str):
            raise ValueError("只能替换一项该职业已经掌握的环阶法术。")
        old_name = canonical_spell(replacement["old"])
        if old_name not in existing or spell_entry(actor, existing[old_name])["level"] == 0:
            raise ValueError("待替换法术不在已知法术列表中。")
        new_spell, entry = read_learning_spell(replacement.get("new"), 1, max_ring, catalog_by_name)
        if entry and spell_class not in entry["classes"]:
            raise ValueError("替换法术须来自该职业的法术列表。")
        spells.append(new_spell)
        # Keep the old name reserved to avoid counting an unchanged entry as a replacement.
        collection = [entry for entry in collection if entry != existing[old_name]]
        actor.setdefault("spell_details", {}).pop(old_name, None)
    for entry in cantrips + spells:
        name = entry["name"].casefold()
        if name in names:
            raise ValueError(f"法术「{entry['name']}」已存在或重复选择。")
        if name in catalog_by_name:
            names.update(spell_keys(catalog_by_name[name]))
        else:
            names.add(name)
        actor.setdefault("spell_details", {})[entry["name"]] = {
            key: value for key, value in entry.items() if key != "name"
        }
    if cantrips:
        actor["cantrips"] = previous_cantrips + [entry["name"] for entry in cantrips]
    if spells:
        actor[collection_key] = collection + [
            entry["name"] + ("（仪式）" if entry["ritual"] and cls == "bard" else "") for entry in spells
        ]
    if mode == "known":
        actor.setdefault("spells", [])
    elif mode == "spellbook":
        actor["rituals"] = spellbook_rituals(actor)
    return slots


def resize_resource(actor, field, maximum, previous_maximum=0):
    old_maximum = actor.get(f"max_{field}", previous_maximum)
    current = actor.get(field, old_maximum)
    actor[f"max_{field}"] = maximum
    actor[field] = max(0, min(maximum, current + maximum - old_maximum))


def level_up_character(state, message, ruleset=None):
    """Validate one level and replace the original actor only after all choices succeed."""
    previous = selected_actor(state, message)
    ruleset = bound_ruleset(state, ruleset)
    info = progression_info(state, previous, ruleset)
    if not info["can_level_up"]:
        raise ValueError(info["reason"])
    hp_mode = message.get("hp_mode")
    if hp_mode not in ("fixed", "roll"):
        raise ValueError("请选择固定生命值或掷生命骰。")
    actor = deepcopy(previous)
    fill_missing(actor, {"attributes": dict.fromkeys(ABILITY_CODES, 10)})
    fill_missing(actor, {"feats": [], "expertise": [], "saving_proficiencies": list(CLASSES[actor["class_id"]][3])})
    actor["level"] = info["next_level"]
    hp_die = info["fixed_hp"] if hp_mode == "fixed" else info["rolled_hp"]
    apply_asi(actor, message, info)
    cls = actor["class_id"]
    if subclass := message.get("subclass"):
        if not info["subclass_options"]:
            raise ValueError("本次升级不能选择或替换子职。")
        actor["subclass"] = bounded_text(subclass, "子职名称", 80)
    elif "subclass" in message and message["subclass"] not in (None, ""):
        raise ValueError("子职名称无效。")
    expertise = read_choices(message, "expertise", info["expertise_count"])
    if (any(not isinstance(skill, str) or skill not in info["expertise_options"] for skill in expertise)
            or len(set(expertise)) != len(expertise)):
        raise ValueError("专精必须选自尚未拥有专精的熟练技能，且不得重复。")
    actor["expertise"].extend(expertise)
    slots = apply_spell_choices(actor, previous, message, ruleset)
    level = actor["level"]
    actor["proficiency_bonus"] = proficiency_bonus(level)
    if cls == "bard" and level >= 2:
        actor["jack_of_all_trades"] = True
    recalculate_level_bonuses(actor, previous)
    new_con = modifier(actor, "CON")
    previous_max_hp = previous.get("max_hp", CLASSES[cls][0] + info["con_modifier"])
    hp_increase = max(1, hp_die + new_con) + previous["level"] * (new_con - info["con_modifier"])
    actor["max_hp"] = previous_max_hp + hp_increase
    current_hp = previous.get("hp", previous_max_hp)
    actor["hp"] = min(actor["max_hp"], current_hp + hp_increase)
    resize_resource(actor, "hit_dice", previous.get("max_hit_dice", previous["level"]) + 1, previous["level"])
    if any(slots):
        previous_slots = spell_slots(previous, previous["level"], previous.get("subclass"))
        for ring, maximum in enumerate(slots, 1):
            resize_resource(actor, f"spell_slots_lv{ring}", maximum, previous_slots[ring - 1])
    resources = class_resources(actor, level, actor.get("subclass"))
    for key, value in resources.items():
        if key.startswith("max_"):
            resize_resource(actor, key[4:], value)
        else:
            actor[key] = value
    unlocked = info["features"]
    if actor.get("subclass") != previous.get("subclass"):
        unlocked = unlocked + list(SUBCLASS_FEATURES.get(actor["subclass"], {}).get(level, ()))
    for name in unlocked:
        actor.setdefault("feature_notes", {}).setdefault(name, FEATURE_NOTES.get(name, f"{level} 级职业特性。"))
    if cls == "bard":
        notes = actor.setdefault("feature_notes", {})
        recharge = "短休或长休" if level >= 5 else "长休"
        notes["诗人激励"] = f"用附赠动作给予 60 尺内能听见你的队友一枚 {resources['inspiration_die']} 激励骰。10 分钟内可加到一次检定、攻击或豁免，{recharge}恢复次数。"
        notes["休憩曲"] = f"短休时演奏，听众在该次休息中消耗生命骰恢复生命值时额外恢复 {resources['song_of_rest_die']} 点。"
    for feature in read_choices(message, "custom_features", 12):
        entry = named_feature(feature, "特性")
        actor.setdefault("feature_notes", {})[entry["name"]] = entry["summary"]
    if isinstance(actor.get("role"), str):
        actor["role"] = re.sub(r"(?<!\d)\d+\s*级", f"{level} 级", actor["role"], count=1)
    actor["next_level_xp"] = XP[level + 1] if level < 20 else None
    pending = info["pending_level_ups"]
    actor["pending_level_ups"] = pending - 1 if info["xp_mode"] == "milestone" else min(pending, 20 - level)
    previous.update(actor)
    if not previous.get("pending_level_ups"):
        previous.pop("milestone_reason", None)
    return previous


def update_prepared_spells(state, message, ruleset=None):
    actor = selected_actor(state, message)
    info = progression_info(state, actor, ruleset)
    limit = info["preparation_limit"]
    if limit is None:
        raise ValueError("该角色无需准备法术。")
    if "prepared_spells" not in message:
        raise ValueError("请提供要准备的法术列表。")
    selected = read_choices(message, "prepared_spells", limit)
    eligible = {entry["name"] for entry in info["preparation_options"]}
    if (any(not isinstance(name, str) or name not in eligible for name in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("只能准备合法列表中可施放的法术，且不得重复。")
    actor["prepared_spells"] = selected.copy()
    actor["spells"] = selected.copy()
    if info["spellcasting_mode"] == "prepared" and not actor.get("available_spells"):
        for entry in info["preparation_options"]:
            if entry["name"] in selected:
                actor.setdefault("spell_details", {})[entry["name"]] = {
                    key: value for key, value in entry.items() if key != "name"
                }
    if info["spellcasting_mode"] == "spellbook":
        actor["rituals"] = spellbook_rituals(actor)
    elif actor["class_id"] != "paladin":
        actor["rituals"] = [entry["name"] for entry in info["preparation_options"] if entry["ritual"] and entry["name"] in selected]
    return actor
