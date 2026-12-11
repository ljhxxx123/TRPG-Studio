"""Local rules, reusable player sheets, and isolated campaign seeds."""
import hashlib
import json
import os
import re
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile

import yaml

from .campaign import PROJECT_DIR, SOURCE_DIR
from .character_bonuses import ABILITY_CODES, CAMPAIGN_ID, SKILL_ABILITIES, recalculate_level_bonuses
from .character_identity import CLASS_NAMES, normalize_role, rename_actor, update_profile
from .feats_dnd5e_2014 import FEATS
from .mechanics import RESOURCES, SPEAKER_ID
from .progression import (
    CLASSES, add_progression_defaults, canonical_spell, class_resources, has_class_template,
    preparation_info, spell_entry, spell_keys, spell_slots, spellbook_rituals,
)
from .spells_dnd5e_2014 import SPELLS

DEFAULT_RULESET = "dnd5e_2014"
KINDS = ("rulesets", "characters", "campaigns")
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
WINDOWS_DEVICES = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])\Z")
MAX_IMPORT_BYTES = 2_000_000
BUILTIN_RULESET = {
    "id": DEFAULT_RULESET, "name": "D&D 5e（2014）", "system": "D&D 5e 2014",
    "description": "使用 2014 年版 D&D 第五版规则。",
    "rules_contract": "使用 2014 年版 D&D 5e 规则进行检定、战斗、施法与休息。",
    "narration_guidance": "以已裁决的结果为准，保留玩家对其角色行动与台词的控制。",
    "progression_mode": "milestone", "reference_text": "", "spells": SPELLS, "feats": FEATS,
}
BUILTIN_CHARACTERS = ("luten", "fenwick", "tarka")
BUILTIN_CAMPAIGN = {
    "id": CAMPAIGN_ID, "name": "深水城：失声的潮钟", "description": "开市前，码头的潮钟多敲了一下。",
    "ruleset_id": DEFAULT_RULESET, "progression_mode": "milestone",
}
ABILITY_NAMES = {
    "力量": "STR", "strength": "STR", "敏捷": "DEX", "dexterity": "DEX",
    "体质": "CON", "constitution": "CON", "智力": "INT", "intelligence": "INT",
    "感知": "WIS", "智慧": "WIS", "wisdom": "WIS", "魅力": "CHA", "charisma": "CHA",
    **{code.lower(): code for code in ABILITY_CODES},
}
SKILL_NAMES = dict(zip(
    ("athletics", "acrobatics", "sleight of hand", "stealth", "arcana", "history", "investigation",
     "nature", "religion", "animal handling", "insight", "medicine", "perception", "survival",
     "deception", "intimidation", "performance", "persuasion"), SKILL_ABILITIES, strict=True,
))


def slug(value, field="ID"):
    if not isinstance(value, str) or not SLUG.fullmatch(value) or WINDOWS_DEVICES.fullmatch(value):
        raise ValueError(f"{field} 须以小写字母或数字开头，最多 64 位，仅可使用小写字母、数字、短横线和下划线。")
    return value


def generated_id(name):
    candidate = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64].rstrip("-")
    if candidate and not WINDOWS_DEVICES.fullmatch(candidate):
        return candidate
    return "entry-" + hashlib.sha256(name.encode()).hexdigest()[:12]


def string(value, field, limit=10000, *, required=False):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError(f"{field} 须为最多 {limit} 字的文本。")
    value = value.strip()
    if required and not value:
        raise ValueError(f"请填写 {field}。")
    return value


def integer(value, field, low=0, high=1_000_000):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{field} 须为 {low} 至 {high} 的整数。")
    return value


def boolean(value, field):
    if type(value) is not bool:
        raise ValueError(f"{field} 须为布尔值。")
    return value


def object_value(value, field):
    if not isinstance(value, dict) or len(value) > 300 or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{field} 须为对象，且最多 300 项。")
    return value


def sequence(value, field, item, limit=200):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"{field} 须为最多 {limit} 项的列表。")
    return [item(entry, f"{field}[{index}]") for index, entry in enumerate(value)]


def mapping(value, field, item):
    return {string(key, field, 160, required=True): item(entry, f"{field}.{key}")
            for key, entry in object_value(value, field).items()}


def text_list(value, field):
    return sequence(value, field, lambda entry, label: string(entry, label, 4000, required=True))


def mode(value, field="progression_mode"):
    if value not in ("xp", "milestone"):
        raise ValueError(f"{field} 须为 xp 或 milestone。")
    return value


def identity(data):
    name = string(data.get("name", ""), "名称", 140, required=True)
    identifier = data.get("id", "")
    return {
        "id": slug(generated_id(name) if identifier == "" else identifier), "name": name,
        "description": string(data.get("description", ""), "简介", 12000),
    }


def ability(value, field):
    code = ABILITY_NAMES.get(string(value, field, 30).casefold())
    if code is None:
        raise ValueError(f"{field} 须为六项属性之一。")
    return code


def skill(value, field):
    name = string(value, field, 100, required=True)
    return SKILL_NAMES.get(name.casefold(), name)


def ability_values(value, field, low, high):
    return {ability(key, f"{field}.{key}"): integer(score, f"{field}.{key}", low, high)
            for key, score in object_value(value, field).items()}


def spell_info(value, field, *, named):
    data = object_value(value, field)
    result = {}
    if named:
        result["name"] = string(data.get("name", ""), f"{field}.name", 160, required=True)
    if "level" in data:
        result["level"] = integer(data["level"], f"{field}.level", 0, 9)
    if "ritual" in data:
        result["ritual"] = boolean(data["ritual"], f"{field}.ritual")
    for key in ("summary", "casting_time", "range"):
        if key in data:
            result[key] = string(data[key], f"{field}.{key}", 4000)
    return result


def spell(value, field):
    return string(value, field, 160, required=True) if isinstance(value, str) else spell_info(value, field, named=True)


def weapon(value, field):
    data = object_value(value, field)
    result = {
        "attack_bonus": integer(data.get("attack_bonus", 0), f"{field}.attack_bonus", -100, 100),
        "damage": string(data.get("damage", ""), f"{field}.damage", 100),
        "damage_type": string(data.get("damage_type", ""), f"{field}.damage_type", 60),
    }
    for key in ("notes", "damage_dice"):
        if key in data:
            result[key] = string(data[key], f"{field}.{key}", 400)
    if "ability" in data:
        result["ability"] = ability(data["ability"], f"{field}.ability")
    if "proficient" in data:
        result["proficient"] = boolean(data["proficient"], f"{field}.proficient")
    return result


def character(data):
    data = object_value(data, "角色")
    result = identity(data)
    if result["id"] == "dm":
        raise ValueError("dm 是预留的叙事者 ID。")
    result["level"] = integer(data.get("level", 1), "等级", 1, 20)
    pending = integer(data.get("pending_level_ups", 0), "pending_level_ups", 0, 19)
    if result["level"] + pending > 20:
        raise ValueError("等级与待升等级之和不得超过 20。")
    if "pending_level_ups" in data:
        result["pending_level_ups"] = pending
    if "milestone_reason" in data:
        reason = string(data["milestone_reason"], "milestone_reason", 200)
        if pending and reason:
            result["milestone_reason"] = reason
    if "progression_mode" in data:
        result["progression_mode"] = mode(data["progression_mode"])
    raw_class = data.get("class_id") or data.get("class", "")
    if raw_class != "":
        name = string(raw_class, "职业", 80, required=True)
        result["class_id"] = CLASS_NAMES.get(name, name.casefold())
        result["role"] = name
    for key in ("role", "status", "attitude", "location", "appearance", "notes", "voice",
                "race", "subclass", "hit_die_type", "inspiration_die", "superiority_die",
                "inspiration_recharge", "song_of_rest_die"):
        if key in data:
            result[key] = string(data[key], key, 4000)
    if "spellcasting_type" in data:
        value = data["spellcasting_type"]
        if value not in ("known", "prepared", "spellbook", "none"):
            raise ValueError("spellcasting_type 无效。")
        result["spellcasting_type"] = value
    for key in ("senses", "languages", "background", "belongings", "assets", "personal_goal", "hooks"):
        if key in data:
            value = data[key]
            result[key] = text_list(value, key) if isinstance(value, list) else string(value, key, 4000)
    for key in (*RESOURCES, *("max_" + field for field in RESOURCES), "speed", "ac", "gold", "silver",
                "temp_hp", "spell_dc", "next_level_xp", "xp", "second_wind_bonus", "maneuver_dc",
                "arcane_recovery_levels", "wild_shape_unlimited"):
        if key in data:
            if data[key] is None and key in ("xp", "next_level_xp"):
                result[key] = None
            else:
                result[key] = integer(data[key], key)
    for key in ("ability_modifiers", "ability_check_bonuses", "saving_throw_bonuses"):
        if key in data:
            result[key] = ability_values(data[key], key, -100, 100)
    for key in ("skill_bonuses", "conditional_bonuses", "passive_scores"):
        if key in data:
            result[key] = mapping(data[key], key, lambda value, name: integer(value, name, -100, 100))
    for key in ("initiative_bonus", "spell_attack", "proficiency_bonus"):
        if key in data:
            result[key] = integer(data[key], key, -100, 100)
    for key in ("jack_of_all_trades", "artificers_lore", "ac_uses_dex"):
        if key in data:
            result[key] = boolean(data[key], key)
    if "casting_ability" in data:
        result["casting_ability"] = ability(data["casting_ability"], "施法属性")
    result["attributes"] = {**dict.fromkeys(ABILITY_CODES, 10), **ability_values(
        data.get("attributes", data.get("ability_scores", {})), "属性", 1, 30,
    )}
    if "saving_proficiencies" in data:
        result["saving_proficiencies"] = sequence(data["saving_proficiencies"], "豁免熟练", ability, 6)
    for key in ("skill_proficiencies", "expertise"):
        if key in data:
            result[key] = list(dict.fromkeys(sequence(data[key], key, skill, 30)))
    if result.get("expertise") and not set(result["expertise"]) <= set(result.get("skill_proficiencies", [])):
        raise ValueError("专家技能必须先具备熟练。")
    for key in ("cantrips", "spells", "rituals", "spellbook", "available_spells", "spell_list"):
        if key in data:
            result[key] = sequence(data[key], key, spell)
    if "prepared_spells" in data:
        result["prepared_spells"] = sequence(data["prepared_spells"], "prepared_spells", spell)
    if "spell_details" in data:
        result["spell_details"] = mapping(data["spell_details"], "spell_details", lambda value, key: (
            string(value, key, 4000) if isinstance(value, str) else spell_info(value, key, named=False)
        ))
    for key in ("check_conditions", "tool_proficiencies", "feature_notes"):
        if key in data:
            result[key] = mapping(data[key], key, string)
    if "weapon_attacks" in data:
        result["weapon_attacks"] = mapping(data["weapon_attacks"], "weapon_attacks", weapon)
    if "feats" in data:
        result["feats"] = sequence(data["feats"], "feats", learned_feat)
    normalize_role(result)
    validate_resources(result)
    return result


def validate_resources(actor):
    for field in RESOURCES:
        maximum = f"max_{field}"
        if field in actor and maximum in actor and actor[field] > actor[maximum]:
            raise ValueError(f"{field} 不能大于 {maximum}。")


def initialize_character(data, state):
    actor = deepcopy(data)
    actor["library_character"] = True
    add_progression_defaults({**state, "party": [actor]})
    cls = actor.get("class_id")
    level = actor["level"]
    if cls in CLASSES:
        if cls == "bard" and level >= 2:
            actor.setdefault("jack_of_all_trades", True)
        resources = class_resources(actor, level, actor.get("subclass"))
        slots = spell_slots(actor, level, actor.get("subclass"))
        resources.update({f"max_spell_slots_lv{ring}": count
                          for ring, count in enumerate(slots, 1) if count or f"spell_slots_lv{ring}" in actor})
        for key, value in resources.items():
            actor.setdefault(key, value)
        die = CLASSES[cls][0]
        con = (actor["attributes"]["CON"] - 10) // 2
        actor.setdefault("max_hp", max(1, die + con) + (level - 1) * max(1, die // 2 + 1 + con))
    actor.setdefault("proficiency_bonus", 2 + (level - 1) // 4)
    actor.setdefault("max_hp", max(1, actor.get("hp", 1)))
    actor.setdefault("ac", 10 + (actor["attributes"]["DEX"] - 10) // 2)
    actor.setdefault("speed", 30)
    for key in RESOURCES:
        if f"max_{key}" in actor:
            actor.setdefault(key, actor[f"max_{key}"])
    validate_resources(actor)
    supplied = deepcopy(actor)
    recalculate_level_bonuses(actor, supplied)
    for key in ("ability_modifiers", "ability_check_bonuses", "saving_throw_bonuses", "skill_bonuses",
                "passive_scores", "initiative_bonus", "spell_attack", "spell_dc"):
        if key in supplied:
            actor[key] = {**actor.get(key, {}), **supplied[key]} if isinstance(supplied[key], dict) else supplied[key]
    casting = CLASSES.get(cls, (None, "none"))[1]
    if casting in ("spellbook", "prepared"):
        originals = actor.get("prepared_spells", [])
        pool_field = "spellbook" if casting == "spellbook" else "available_spells"
        if casting == "spellbook" and not actor[pool_field]:
            actor[pool_field] = deepcopy(originals or actor.get("spells", []))
        for field in (pool_field, "prepared_spells", "spells"):
            for value in actor.get(field, []):
                if isinstance(value, dict) and (entry := spell_entry(actor, value)):
                    actor.setdefault("spell_details", {}).setdefault(entry.pop("name"), entry)
        names = [entry["name"] for value in originals if (entry := spell_entry(actor, value))]
        validation_actor = actor
        if casting == "prepared" and not actor[pool_field]:
            validation_actor = {**actor, pool_field: originals}
        limit, choices, _ = preparation_info(validation_actor, slots, casting)
        if len(names) != len(set(names)) or names and (
            limit is None or len(names) > limit or not set(names) <= {entry["name"] for entry in choices}
        ):
            raise ValueError("已准备法术须在可施放的准备列表内，且不得重复或超过准备上限。")
        actor["prepared_spells"] = names
        actor["spells"] = names.copy()
        if casting == "spellbook":
            actor["rituals"] = spellbook_rituals(actor)
        elif cls != "paladin":
            actor["rituals"] = [entry["name"] for entry in choices if entry["ritual"] and entry["name"] in names]
    return actor


def catalog_class(value, field):
    name = string(value, field, 64, required=True)
    return slug(CLASS_NAMES.get(name, name.casefold()), field)


def catalog_spell(value, field):
    data = object_value(value, field)
    name = canonical_spell(string(data.get("name", ""), f"{field}.name", 80, required=True))
    if not name:
        raise ValueError(f"请填写 {field}.name。")
    level = integer(data.get("level"), f"{field}.level", 0, 9)
    ritual = boolean(data.get("ritual", False), f"{field}.ritual")
    if level == 0 and ritual:
        raise ValueError(f"{field} 的戏法不能标为仪式。")
    classes = sequence(data.get("classes"), f"{field}.classes", catalog_class, limit=64)
    if not classes:
        raise ValueError(f"{field}.classes 至少须填写一个职业。")
    result = {"name": name, "level": level, "ritual": ritual, "classes": list(dict.fromkeys(classes))}
    if "aliases" in data:
        aliases = sequence(data["aliases"], f"{field}.aliases",
                           lambda val, label: string(val, label, 80, required=True), limit=50)
        result["aliases"] = list(dict.fromkeys(aliases))
    for key, limit in (("school", 80), ("casting_time", 80), ("range", 80), ("summary", 500)):
        if key in data:
            result[key] = string(data[key], f"{field}.{key}", limit)
    return result


def feat_aliases(value, field):
    return sequence(value, field, lambda val, label: string(val, label, 80, required=True), limit=50)


def learned_feat(value, field):
    if isinstance(value, str):
        return string(value, field, 140, required=True)
    data = object_value(value, field)
    result = {"name": string(data.get("name", ""), field, 140, required=True),
              "summary": string(data.get("summary", ""), field, 4000)}
    if "aliases" in data:
        result["aliases"] = feat_aliases(data["aliases"], f"{field}.aliases")
    if "ability" in data:
        result["ability"] = ability(data["ability"], f"{field}.ability")
    return result


def catalog_feat(value, field):
    data = object_value(value, field)
    result = {"name": string(data.get("name"), f"{field}.name", 80, required=True),
              "summary": string(data.get("summary"), f"{field}.summary", 500, required=True)}
    if "aliases" in data:
        result["aliases"] = feat_aliases(data["aliases"], f"{field}.aliases")
    if "prerequisite" in data:
        result["prerequisite"] = string(data["prerequisite"], f"{field}.prerequisite", 500)
    if "ability_options" in data:
        options = sequence(data["ability_options"], f"{field}.ability_options", ability, limit=6)
        if not options or len(options) != len(set(options)):
            raise ValueError(f"{field}.ability_options 需要至少一项属性，且不得重复。")
        result["ability_options"] = options
    return result


def ruleset(data):
    data = object_value(data, "规则")
    spells = sequence(data.get("spells", []), "spells", catalog_spell, limit=2000)
    names = set()
    for entry in spells:
        keys = spell_keys(entry)
        if "" in keys or names.intersection(keys):
            raise ValueError("规则集中的法术名称与别名不得为空或重复。")
        names.update(keys)
    feats = sequence(data.get("feats", FEATS if data.get("id") == DEFAULT_RULESET else []),
                     "feats", catalog_feat, limit=2000)
    feat_names = set()
    for entry in feats:
        for name in (entry["name"], *entry.get("aliases", [])):
            key = name.casefold()
            if key in feat_names:
                raise ValueError(f"规则集中的专长名称与别名不得重复：{name}。")
            feat_names.add(key)
    return {
        **identity(data),
        "system": string(data.get("system", "自定义"), "规则系统", 120, required=True),
        "rules_contract": string(data.get("rules_contract", data.get("rules", "")), "规则约定", 100000),
        "narration_guidance": string(data.get("narration_guidance", ""), "叙事指引", 20000),
        "reference_text": string(data.get("reference_text", ""), "规则参考", 100000),
        "progression_mode": mode(data.get("progression_mode", "milestone")),
        "spells": spells, "feats": feats,
    }


def rows(value, field, required, optional=()):
    def row(item, label):
        item = object_value(item, label)
        return {
            **{key: string(item.get(key, ""), f"{label}.{key}", 10000, required=True) for key in required},
            **{key: string(item[key], f"{label}.{key}", 10000) for key in optional if key in item},
        }
    return sequence(value, field, row)


def roster(value, field, *, initiative=False):
    def entry(item, label):
        item = object_value(item, label)
        who = {"id": slug(item.get("id"), f"{label}.id")} if "id" in item else {}
        if "name" in item:
            who["name"] = string(item["name"], f"{label}.name", 140, required=True)
        if not initiative:
            who = identity(item)
        if not who or who.get("id") == "dm":
            raise ValueError(f"{label} 需要有效的角色身份。")
        for key in ("ac", "hp", "max_hp", "initiative", "score"):
            if key in item:
                who[key] = integer(item[key], f"{label}.{key}", -100 if key in ("initiative", "score") else 0)
        for key in ("role", "location", "appearance", "attitude", "status", "voice", "notes"):
            if key in item:
                who[key] = string(item[key], f"{label}.{key}", 4000)
        if raw_class := item.get("class_id") or item.get("class"):
            name = string(raw_class, f"{label}.class", 80, required=True)
            who["class_id"] = CLASS_NAMES.get(name, name.casefold())
        normalize_role(who)
        validate_resources(who)
        return who
    result = sequence(value, field, entry)
    ids = [row["id"] for row in result if "id" in row]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{field} 含有重复 ID。")
    return result


def scene_data(value, opening):
    data = object_value(value, "scene")
    scene = {
        "location": string(data.get("location", "起始地点"), "地点", 160, required=True),
        "time": string(data.get("time", "第 1 日 · 08:00"), "时间", 160, required=True),
        "weather": string(data.get("weather", ""), "天气", 160),
        "description": string(data.get("description", opening), "场景描述", 20000),
        "in_combat": boolean(data.get("in_combat", False), "in_combat"),
        "round": integer(data.get("round", 0), "round"),
        "evidence": text_list(data.get("evidence", []), "evidence"),
    }
    for key in ("enemies", "prisoners", "initiative"):
        scene[key] = roster(data.get(key, []), key, initiative=key == "initiative")
    for key in ("background_prompt", "current_actor", "combat_next_actor", "next_actor"):
        if key in data:
            scene[key] = string(data[key], key, 4000)
    if "visual_key" in data:
        scene["visual_key"] = slug(data["visual_key"], "场景图 ID")
    else:
        scene["visual_key"] = generated_id(scene["location"])
    return scene


def campaign(data, rule):
    data = object_value(data, "战役")
    nested = object_value(data.get("state", data.get("seed", {})), "state")
    private = object_value(data.get("private", {}), "private")
    source = {**nested, **data}
    hidden = {**private, **data}
    opening = string(hidden.get("opening", ""), "开场", 20000)
    scene = scene_data(source.get("scene", {}), opening)
    presets = mapping(hidden.get("presets", {}), "presets", string)
    if not presets:
        presets = {"default": "以玩家角色为中心推进场景，保留行动选择。"}
    for key in presets:
        slug(key, "叙事预设 ID")
    default_preset = slug(hidden.get("default_preset") or next(iter(presets)), "默认叙事预设")
    if default_preset not in presets:
        raise ValueError("默认叙事预设须出现在 presets 中。")
    world = source.get("world", [])
    if isinstance(world, dict):
        world = [{"title": key, "text": value} for key, value in world.items()]
    return {
        **identity(data), "ruleset_id": rule["id"],
        "progression_mode": mode(source.get("progression_mode", rule["progression_mode"])),
        "opening": opening or scene["description"], "scene": scene,
        "party": sequence(source.get("party", []), "party", lambda value, _: character(value), 50),
        "character_ids": sequence(source.get("character_ids", []), "character_ids", slug, 50),
        "npcs": roster(source.get("npcs", []), "npcs"),
        "quests": text_list(source.get("quests", []), "quests"),
        "inventory": text_list(source.get("inventory", []), "inventory"),
        "clues": rows(source.get("clues", []), "clues", ("title", "text")),
        "world": rows(world, "world", ("title", "text")),
        "factions": rows(source.get("factions", []), "factions", ("name", "description"), ("attitude",)),
        "worldbook": mapping(hidden.get("worldbook", {}), "worldbook", string),
        "documents": mapping(hidden.get("documents", {}), "documents", string),
        "presets": presets, "default_preset": default_preset,
        "roleplay": string(hidden.get("roleplay", ""), "roleplay", 24000),
        "summary": string(hidden.get("summary", ""), "summary", 24000),
        "logs": mapping(hidden.get("logs", {}), "logs", string),
    }


MARKDOWN_FIELDS = {
    "name": ("name", "角色名", "姓名", "名称"),
    "class": ("class", "class / level", "class & level", "class and level", "职业", "职业 / 等级", "职业/等级"),
    "level": ("level", "等级"),
    "role": ("role", "定位"),
    "race": ("race", "species", "种族", "种族 / 血统"),
    "subclass": ("subclass", "子职", "子职业"),
    "hp": ("hp", "hit points", "current hp", "生命值", "生命值（hp）", "当前生命值"),
    "max_hp": ("max hp", "hit point maximum", "生命值上限", "最大生命值"),
    "ac": ("ac", "armor class", "护甲等级", "护甲等级（ac）"),
    "speed": ("speed", "移动速度", "速度"),
    "background": ("background", "背景"),
    "description": ("description", "简介", "描述"),
    "appearance": ("appearance", "外貌", "外貌与性格"),
    "languages": ("languages", "语言"),
    "belongings": ("equipment", "gear", "inventory", "装备", "随身关键物品", "随身物品"),
    "xp": ("xp", "experience", "经验值"),
    "saving_proficiencies": ("saving throw proficiencies", "saving throw proficiency", "豁免熟练"),
    "saving_throw_bonuses": ("saving throws", "saves", "豁免", "豁免加值", "豁免检定"),
    "skill_proficiencies": ("skill proficiencies", "proficient skills", "熟练技能", "技能熟练"),
    "skill_bonuses": ("skills", "skill bonuses", "技能", "技能加值", "技能检定"),
    "expertise": ("expertise", "专精", "专家技能"),
    "feats": ("feats", "专长", "已学专长"),
    "feature_notes": ("features", "traits", "features & traits", "features and traits", "class features",
                      "特性", "特性与专长", "职业特性", "种族特性", "种族、背景与职业特性"),
    "cantrips": ("cantrips", "戏法"),
    "spells": ("known spells", "spells", "已知法术"),
    "spellbook": ("spellbook", "法术书"),
    "available_spells": ("available spells", "可准备法术"),
    "prepared_spells": ("prepared spells", "已准备法术", "准备法术"),
    "rituals": ("rituals", "ritual spells", "仪式法术"),
    "casting_ability": ("spellcasting ability", "施法属性"),
}
SECTION_FIELDS = {"cantrips", "spells", "spellbook", "prepared_spells", "available_spells", "rituals",
                  "skill_proficiencies", "saving_proficiencies", "skill_bonuses", "saving_throw_bonuses",
                  "expertise", "belongings", "feature_notes", "feats"}
PROSE_FIELDS = {"background", "description", "appearance"}
FIELD_LOOKUP = {alias: field for field, aliases in MARKDOWN_FIELDS.items() for alias in aliases}
INLINE_STATS = re.compile(
    r"(?<![\w])(?P<label>hp|hit points|生命值(?:[（(]HP[）)])?|armor class|ac|护甲等级(?:[（(]AC[）)])?"
    r"|speed|移动速度|速度)(?:\s*[：:=]\s*|\s+)(?P<value>[+-]?\d+(?:\s*/\s*\d+)?)",
    re.I,
)


def markdown_field(label):
    label = label.strip().casefold()
    field = FIELD_LOOKUP.get(label)
    if field:
        return field
    simplified = re.split(r"[（(]", label, maxsplit=1)[0].strip()
    if simplified.startswith("熟练技能"):
        return "skill_proficiencies"
    if "已知法术" in simplified or re.match(r"(?:level\s+\d+|\d+(?:st|nd|rd|th)[ -]level) spells", simplified):
        return "spells"
    if "法术书" in simplified:
        return "spellbook"
    return FIELD_LOOKUP.get(simplified)


def find_ability(label):
    return next((code for token, code in ABILITY_NAMES.items()
                 if re.search(rf"(?<![a-z]){token}(?![a-z])", label, re.I)), None)


def class_and_level(value):
    class_name = next((name for name, code in CLASS_NAMES.items() if name in value), None)
    if class_name is None:
        class_match = re.search(r"\b(" + "|".join(set(CLASSES) | set(CLASS_NAMES.values())) + r")\b", value, re.I)
        class_name = class_match[0] if class_match else value
    level = re.search(r"(?:lv\.?|level)\s*(\d+)|(\d+)\s*级|(?<!\d)(\d{1,2})\s*$", value, re.I)
    return class_name, next((int(part) for part in level.groups() if part is not None), None) if level else None


def spell_name(value, ring):
    match = re.search(r"《([^》]+)》", value)
    name = match[1] if match else re.split(r"[（(]", value, maxsplit=1)[0].strip()
    if not name:
        return None
    ritual = bool(re.search(r"仪式|\britual\b", value, re.I))
    return {"name": name, **({"level": ring} if ring is not None else {}), **({"ritual": True} if ritual else {})}


def markdown_character(text, fallback):
    data = {}
    attributes = {}
    columns = None
    section = None
    section_indent = -1
    ring = None
    for raw in text.splitlines():
        indent = len(raw) - len(raw.lstrip())
        line = raw.replace("**", "").replace("__", "").replace("`", "").strip()
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            row_abilities = [find_ability(cell) for cell in cells]
            if len(cells) >= 3 and all(row_abilities):
                columns = row_abilities
            elif columns and len(cells) == len(columns) and all(re.match(r"\d+", cell) for cell in cells):
                attributes.update({code: int(re.match(r"\d+", cell)[0]) for code, cell in zip(columns, cells, strict=True)})
                columns = None
            elif len(cells) >= 2 and section in ("skill_bonuses", "saving_throw_bonuses") and re.fullmatch(r"[+−-]?\d+", cells[1]):
                number = int(cells[1].replace("−", "-"))
                markdown_section(data, section, f"{cells[0]} {number:+d}", ring)
            elif len(cells) >= 2 and row_abilities[0] and (score := re.match(r"\d+", cells[1])):
                attributes[row_abilities[0]] = int(score[0])
            elif len(cells) >= 2 and (field := markdown_field(cells[0])):
                if field in SECTION_FIELDS:
                    markdown_section(data, field, cells[1], spell_ring(cells[0]))
                else:
                    data[field] = cells[1]
            continue
        heading = re.fullmatch(r"(#{1,6})\s+(.+)", line)
        if heading:
            title = heading[2]
            if len(heading[1]) == 1 and "name" not in data:
                data["name"] = re.split(r"\s*[—–]\s*|\s+-\s+", title, maxsplit=1)[0]
                data["name"] = re.sub(r"^(?:character sheet|角色卡)\s*[：:]\s*", "", data["name"], flags=re.I)
                if data["name"].casefold() in ("character sheet", "角色卡", "玩家角色卡"):
                    del data["name"]
            section = markdown_field(title)
            section_indent = -1
            ring = spell_ring(title)
            continue
        line = re.sub(r"^[-*+]\s+", "", line)
        match = re.fullmatch(r"([^：:]{1,70})\s*[：:]\s*(.*)", line)
        field = markdown_field(match[1]) if match else None
        stats = list(INLINE_STATS.finditer(line.strip(" |｜·")))
        if stats and stats[0].start() == 0 and section != "feature_notes" and section not in PROSE_FIELDS:
            for stat in stats:
                data[markdown_field(stat["label"])] = stat["value"]
            section = None
        elif section in PROSE_FIELDS and field is None:
            if line or data.get(section):
                data[section] = (data[section] + "\n" if section in data else "") + line
        elif field in SECTION_FIELDS:
            section, ring = field, spell_ring(match[1])
            section_indent = indent
            if match[2]:
                markdown_section(data, section, match[2], ring)
        elif field:
            data[field] = match[2]
            section = None
        elif line and section in SECTION_FIELDS and indent > section_indent and (
            section in ("feature_notes", "feats", "saving_throw_bonuses", "skill_bonuses") or re.match(r"\s*[-*+]\s+", raw)
        ):
            markdown_section(data, section, line, ring, continuation=not re.match(r"\s*[-*+]\s+", raw))
        elif match and (code := find_ability(match[1])) and re.match(r"\d+", match[2]):
            attributes[code] = int(re.match(r"\d+", match[2])[0])
            section = None
        elif line:
            section = None
        if match and "法术位" in match[1]:
            for slot in re.finditer(r"(\d)\s*环\s*(\d+)\s*/\s*(\d+)", match[2]):
                data[f"spell_slots_lv{slot[1]}"], data[f"max_spell_slots_lv{slot[1]}"] = int(slot[2]), int(slot[3])
        if match and markdown_field(match[1]) == "hp":
            hit_dice = re.search(r"(?:生命骰|hit dice)\s*[：:]\s*(\d+)(d\d+)(?:[^\d\r\n]+(\d+)\s*/\s*(\d+))?", match[2], re.I)
            if hit_dice:
                data["hit_die_type"] = hit_dice[2].lower()
                data["hit_dice"] = int(hit_dice[3] or hit_dice[1])
                data["max_hit_dice"] = int(hit_dice[4] or hit_dice[1])
    if raw_class := data.pop("class", ""):
        data["class_id"], class_level = class_and_level(raw_class)
        # A pure class/level field already has separate structured values.
        class_only = re.sub(r"(?:lv\.?|level)\s*\d+|\d+\s*级|\d+\s*$", "", raw_class, flags=re.I).strip()
        if class_only.casefold() != data["class_id"].casefold():
            data.setdefault("role", raw_class)
        if class_level:
            data.setdefault("level", class_level)
    for field in ("level", "hp", "max_hp", "ac", "speed", "xp"):
        raw = data.get(field)
        if isinstance(raw, str):
            match = re.search(r"[+-]?\d+(?:,\d{3})*", raw)
            if match:
                data[field] = int(match[0].replace(",", ""))
                if field == "hp" and (maximum := re.match(r"\s*/\s*(\d+)", raw[match.end():])):
                    data.setdefault("max_hp", int(maximum[1]))
            else:
                raise ValueError(f"无法读取 {field} 的数值。")
    if "casting_ability" in data:
        data["casting_ability"] = find_ability(data["casting_ability"]) or data["casting_ability"]
    data["attributes"] = attributes
    data.setdefault("name", fallback)
    return data


def spell_ring(label):
    if "戏法" in label or "cantrip" in label.casefold():
        return 0
    match = re.search(r"(\d)\s*(?:环|(?:st|nd|rd|th)[ -]level)|level\s+(\d)", label, re.I)
    return int(match[1] or match[2]) if match else None


def markdown_section(data, section, line, ring, *, continuation=False):
    if section == "feats":
        parts = re.split(r"[：:]\s*", line, maxsplit=1)
        feats = data.setdefault(section, [])
        if len(parts) == 2:
            feats.append({"name": parts[0], "summary": parts[1]})
        else:
            feats.extend(name.strip() for name in re.split(r"[、,，]", line) if name.strip())
        return
    if section == "belongings":
        data.setdefault(section, []).append(line.strip())
        return
    if section == "feature_notes":
        feature = re.split(r"[：:]\s*|\.\s+|\s+[—–]\s+", line, maxsplit=1)
        notes = data.setdefault(section, {})
        if len(feature) == 2 and all(part.strip() for part in feature):
            notes[feature[0].strip()] = feature[1].strip()
        elif notes and continuation:
            last = next(reversed(notes))
            notes[last] = (notes[last] + "\n" + line).strip()
        elif line:
            notes[line] = ""
        return
    entries = re.split(r"[、,，｜|]", line) if "《" not in line else re.findall(r"《[^》]+》[^《]*", line)
    result = data.setdefault(section, []) if section not in ("saving_throw_bonuses", "skill_bonuses") else None
    for entry in entries:
        value = entry.strip()
        if not value:
            continue
        bonus = re.search(r"[+−-]\s*\d+", value)
        if section in ("saving_proficiencies", "saving_throw_bonuses"):
            if (code := find_ability(value)) and bonus:
                data.setdefault("saving_throw_bonuses", {})[code] = int(bonus[0].replace("−", "-").replace(" ", ""))
            if code and result is not None:
                result.append(code)
        elif section in ("skill_proficiencies", "skill_bonuses", "expertise"):
            name = skill(re.split(r"\s*[+−-]\s*\d|[（(]", value, maxsplit=1)[0].strip(" :："), section)
            if bonus:
                data.setdefault("skill_bonuses", {})[name] = int(bonus[0].replace("−", "-").replace(" ", ""))
            if result is not None:
                result.append(name)
        elif parsed := spell_name(value, ring):
            result.append(parsed)


def parse_upload(kind, filename, text):
    suffix = Path(filename).suffix.lower()
    fallback = Path(filename).stem or ""
    if suffix == ".json" or not suffix and text.lstrip().startswith("{"):
        try:
            return json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise ValueError("无法读取 JSON 文件。") from exc
    if suffix in (".yaml", ".yml"):
        try:
            return yaml.safe_load(text)
        except (yaml.YAMLError, ValueError, RecursionError) as exc:
            raise ValueError("无法读取 YAML 文件。") from exc
    if suffix not in ("", ".md", ".markdown", ".txt"):
        raise ValueError("请上传 JSON、YAML、Markdown 或纯文本文件。")
    front = re.match(r"\A\s*---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", text, re.S)
    meta = object_value(parse_upload(kind, "metadata.yaml", front[1]), "文件头") if front else {}
    body = text[front.end():] if front else text
    if kind == "characters":
        return {**markdown_character(body, fallback), **meta}
    heading = re.match(r"\s*#\s+([^\r\n]+)", body)
    name = heading[1].strip() if heading else fallback
    body = body[heading.end():].strip() if heading else body.strip()
    if kind == "rulesets":
        return {"name": name or "自定义规则", "reference_text": body, **meta}
    return {"name": name, "opening": body, **meta}


class Library:
    """Manage immutable catalog entries and build fresh state for each campaign."""

    def __init__(self, root):
        self.root = Path(root).resolve()

    def checked(self, *parts):
        path = self.root.joinpath(*parts)
        if path.resolve() != path:
            raise ValueError("资料库路径不能经过符号链接或目录重定向。")
        return path

    def campaign_directory(self, identifier):
        return self.checked("campaigns", slug(identifier))

    def path(self, kind, identifier):
        if kind not in KINDS:
            raise ValueError("资料类型无效。")
        identifier = slug(identifier)
        if kind == "campaigns":
            return self.checked("campaigns", identifier, "seed.json")
        return self.checked("library", kind, f"{identifier}.json")

    def get(self, kind, identifier):
        path = self.path(kind, identifier)
        if kind == "rulesets" and identifier == DEFAULT_RULESET:
            return deepcopy(BUILTIN_RULESET)
        if kind == "campaigns" and identifier == CAMPAIGN_ID:
            path = SOURCE_DIR / "seed.json"
        elif kind == "characters" and identifier in BUILTIN_CHARACTERS:
            path = PROJECT_DIR / "library" / "characters" / f"{identifier}.json"
        item = json.loads(path.read_text(encoding="utf-8"))
        if kind == "characters":
            normalize_role(item)
        if kind == "rulesets":
            item.setdefault("spells", [])
            item.setdefault("feats", [])
        return item

    def index(self):
        fields = ("id", "name", "description", "system", "ruleset_id", "progression_mode", "class_id", "level", "role")
        builtin = {key: BUILTIN_RULESET[key] for key in fields if key in BUILTIN_RULESET}
        builtin["spell_count"] = len(BUILTIN_RULESET["spells"])
        builtin["feat_count"] = len(BUILTIN_RULESET["feats"])
        results = {"rulesets": [builtin], "characters": [], "campaigns": [deepcopy(BUILTIN_CAMPAIGN)]}
        for identifier in BUILTIN_CHARACTERS:
            item = self.get("characters", identifier)
            results["characters"].append({key: item[key] for key in fields if key in item})
        for kind in KINDS:
            if kind == "campaigns":
                entries = self.checked("campaigns").glob("*/seed.json")
            else:
                entries = self.checked("library", kind).glob("*.json")
            for entry in sorted(entries):
                identifier = entry.parent.name if kind == "campaigns" else entry.stem
                if identifier in {item["id"] for item in results[kind]}:
                    continue
                item = self.get(kind, identifier)
                row = {key: item[key] for key in fields if key in item}
                if kind == "rulesets":
                    row["spell_count"] = len(item["spells"])
                    row["feat_count"] = len(item["feats"])
                results[kind].append(row)
        return results

    def normalized(self, kind, data):
        if kind == "rulesets":
            return ruleset(data)
        if kind == "characters":
            item = character(data)
            initialize_character(item, {"campaign_id": ""})
            return item
        if kind == "campaigns":
            data = object_value(data, "战役")
            identifier = data.get("ruleset_id", "")
            rule = self.get("rulesets", DEFAULT_RULESET if identifier == "" else identifier)
            item = campaign(data, rule)
            self.build_campaign(item, rule)
            return item
        raise ValueError("资料类型无效。")

    def preview(self, kind, payload):
        payload = object_value(payload, "导入内容")
        if "data" in payload and payload["data"] is not None:
            data = payload["data"]
        else:
            text = string(payload.get("text", ""), "文件内容", MAX_IMPORT_BYTES, required=True).lstrip("\ufeff")
            filename = string(payload.get("filename", ""), "文件名", 256)
            data = parse_upload(kind, filename, text)
        return self.normalized(kind, data)

    def create(self, kind, data):
        item = self.normalized(kind, data)
        identifier = item["id"]
        path = self.path(kind, identifier)
        is_campaign = kind == "campaigns"
        if (kind == "rulesets" and identifier == DEFAULT_RULESET) or (is_campaign and identifier == CAMPAIGN_ID) or (kind == "characters" and identifier in BUILTIN_CHARACTERS):
            raise FileExistsError(f"已有 ID {identifier}。")
        parent = path.parent
        contents = json.dumps(item, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        if len(contents.encode()) > MAX_IMPORT_BYTES:
            raise ValueError("资料内容过大。")
        if is_campaign:
            parent.parent.mkdir(parents=True, exist_ok=True)
            parent.mkdir()
        else:
            parent.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            if is_campaign:
                (parent / "assets").mkdir()
            with NamedTemporaryFile(dir=parent, prefix=".import-", delete=False, mode="w", encoding="utf-8") as file:
                temp = Path(file.name)
                file.write(contents)
            try:
                os.link(temp, path)
            except FileExistsError as exc:
                raise FileExistsError(f"已有 ID {identifier}。") from exc
        except BaseException:
            if temp is not None:
                temp.unlink(missing_ok=True)
            if is_campaign:
                if (parent / "assets").is_dir():
                    (parent / "assets").rmdir()
                parent.rmdir()
            raise
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return item

    def _slug_key(self, value):
        return re.sub(r"[-_]+", "_", (value or "").strip().lower())

    def find_character_template(self, identifier="", name=""):
        target_key = self._slug_key(identifier)
        target_name = (name or "").strip()
        seen = set()
        candidates = []
        folder = self.checked("library", "characters")
        if folder.is_dir():
            for entry in sorted(folder.glob("*.json")):
                seen.add(entry.stem)
                candidates.append(self.get("characters", entry.stem))
        for builtin_id in BUILTIN_CHARACTERS:
            if builtin_id not in seen:
                candidates.append(self.get("characters", builtin_id))
        name_matches = []
        for item in candidates:
            if target_key and self._slug_key(item.get("id")) == target_key:
                return item
            if target_name and item.get("name", "").strip() == target_name:
                name_matches.append(item)
        return name_matches[0] if len(name_matches) == 1 else None

    def _absorb_matching_npcs(self, state, actor, *, extra_ids=()):
        npcs = state.get("npcs")
        if not isinstance(npcs, list):
            return []
        actor_key = self._slug_key(actor["id"])
        extra_keys = {self._slug_key(item) for item in extra_ids if item}
        actor_name = actor.get("name", "").strip()
        kept = []
        matched = []
        for npc in npcs:
            if not isinstance(npc, dict):
                kept.append(npc)
                continue
            npc_id = npc.get("id", "")
            npc_key = self._slug_key(npc_id)
            same_id = bool(npc_key and (npc_key == actor_key or npc_key in extra_keys))
            same_name = bool(actor_name and npc.get("name", "").strip() == actor_name)
            if same_id or same_name:
                matched.append(npc)
            else:
                kept.append(npc)
        if not matched and not extra_ids:
            return []
        state["npcs"] = kept
        former_ids = list(actor.get("former_ids", []))
        for old_id in [*extra_ids, *(npc.get("id") for npc in matched)]:
            if old_id and old_id != actor["id"] and old_id not in former_ids:
                former_ids.append(old_id)
        for npc in matched:
            for alias in [*npc.get("former_names", ()), npc.get("name")]:
                if alias and alias != actor["name"] and alias not in actor.get("former_names", ()):
                    actor.setdefault("former_names", []).append(alias)
            note = (npc.get("notes") or "").strip()
            if note and note not in (actor.get("notes") or ""):
                existing = (actor.get("notes") or "").strip()
                actor["notes"] = f"{existing}\n{note}" if existing else note
            if npc.get("role") and (not actor.get("role") or actor["role"] in CLASS_NAMES):
                update_profile(actor, {"role": npc["role"]})
            if npc.get("attitude") and not actor.get("attitude"):
                actor["attitude"] = npc["attitude"]
            if npc.get("status") and not actor.get("status"):
                actor["status"] = npc["status"]
        if former_ids:
            actor["former_ids"] = former_ids
            old_set = set(former_ids)
            for tokens in state.get("map", {}).get("local_tokens", {}).values():
                if not isinstance(tokens, dict):
                    continue
                for old_id in former_ids:
                    if old_id in tokens:
                        moved = tokens.pop(old_id)
                        if isinstance(moved, dict):
                            moved["faction"] = "self"
                        tokens.setdefault(actor["id"], moved)
            for row in state.get("scene", {}).get("initiative", []):
                if isinstance(row, dict) and row.get("id") in old_set:
                    row["id"] = actor["id"]
        rename_actor(state, actor, actor["name"])
        return matched

    def _sync_party_progression(self, state, actor):
        party = state.get("party", [])
        if not party or not has_class_template(actor):
            return
        leader = party[0]
        mode_name = actor.get("progression_mode") or state.get("progression_mode", "milestone")
        if mode_name == "milestone":
            leader_level = leader.get("level", 1) if type(leader.get("level")) is int else 1
            leader_pending = leader.get("pending_level_ups", 0) if type(leader.get("pending_level_ups")) is int else 0
            target = min(20, leader_level + leader_pending)
            current = actor["level"] + (actor.get("pending_level_ups", 0) if type(actor.get("pending_level_ups")) is int else 0)
            if target > current:
                actor["pending_level_ups"] = min(20 - actor["level"], target - actor["level"])
                actor.setdefault("milestone_reason", "与队伍当前里程碑进度同步。")
        elif mode_name == "xp" and type(leader.get("xp")) is int:
            if not (type(actor.get("xp")) is int and actor["xp"] >= leader["xp"]):
                actor["xp"] = leader["xp"]

    def add_character(self, state, data, *, promote_npc=False, sync_milestone=False, extra_npc_ids=()):
        actor = initialize_character(character(data), state)
        scene = state.get("scene", {})
        rosters = (state["party"], scene.get("enemies", []), scene.get("prisoners", []))
        if not promote_npc:
            rosters = (*rosters, state.get("npcs", []))
        occupied = {row.get("id", "").lower() for roster_rows in rosters
                    for row in roster_rows if isinstance(row, dict) and row.get("id")}
        if actor["id"].lower() in occupied:
            raise FileExistsError(f"战役中已存在角色 ID {actor['id']}。")
        if promote_npc:
            self._absorb_matching_npcs(state, actor, extra_ids=extra_npc_ids)
            actor.setdefault("accompanying", True)
            if actor.get("accompanying") is not False:
                actor.setdefault("location", "")
                actor.setdefault("status", "随队同行")
        if sync_milestone:
            self._sync_party_progression(state, actor)
        state["party"].append(actor)
        return actor

    def promote_companion(self, state, *, npc_id="", name="", fields=None):
        raw_id = (npc_id or "").strip().lower()
        raw_name = (name or "").strip()
        scene = state.get("scene", {})
        for row in (*scene.get("enemies", []), *scene.get("prisoners", [])):
            if isinstance(row, dict) and raw_id and row.get("id", "").lower() == raw_id:
                raise FileExistsError(f"战役中已存在敌对或受押角色 ID {raw_id}。")
        for member in state.get("party", []):
            member_ids = {member.get("id", "").lower(), *(fid.lower() for fid in member.get("former_ids", ()))}
            if (raw_id and raw_id in member_ids) or (raw_name and member.get("name", "").strip() == raw_name):
                raise FileExistsError(f"角色已在队伍中：{member['name']}。")
        npc = next(
            (row for row in state.get("npcs", [])
             if (raw_id and row.get("id", "").lower() == raw_id)
             or (raw_name and row.get("name", "").strip() == raw_name)),
            None,
        )
        resolved_name = raw_name or (npc or {}).get("name", "").strip()
        resolved_id = raw_id or (npc or {}).get("id", "").strip().lower()
        template = self.find_character_template(resolved_id, resolved_name)
        extra = {k: v.strip() for k, v in (fields or {}).items()
                 if k in ("role", "status", "attitude", "description", "appearance", "notes")
                 and isinstance(v, str) and v.strip()}
        if template is not None:
            actor = self.add_character(
                state, {**template, "name": resolved_name or template["name"]}, promote_npc=True, sync_milestone=True,
                extra_npc_ids=(resolved_id,) if resolved_id else (),
            )
            if "role" in extra and (not actor.get("role") or actor["role"] in CLASS_NAMES):
                update_profile(actor, {"role": extra["role"]})
            if "status" in extra:
                actor["status"] = extra["status"]
            if "attitude" in extra:
                actor["attitude"] = extra["attitude"]
            if "notes" in extra and extra["notes"] not in (actor.get("notes") or ""):
                existing = (actor.get("notes") or "").strip()
                actor["notes"] = f"{existing}\n{extra['notes']}" if existing else extra["notes"]
            return actor
        if npc is None:
            if not (resolved_id and SPEAKER_ID.fullmatch(resolved_id) and resolved_name):
                raise FileNotFoundError("未找到可加入同行的角色。")
            base = {"id": resolved_id, "name": resolved_name}
        else:
            base = deepcopy(npc)
            state["npcs"] = [row for row in state.get("npcs", []) if row is not npc]
        update_profile(base, extra)
        if resolved_name != base["name"]:
            rename_actor(state, base, resolved_name)
        base["accompanying"] = True
        base["location"] = ""
        base["status"] = extra.get("status") or base.get("status") or "随队同行"
        state["party"].append(base)
        return base

    def build_campaign(self, item, rule):
        public_fields = ("scene", "npcs", "quests", "inventory", "clues", "factions", "world")
        private_fields = ("opening", "default_preset", "documents", "worldbook", "presets", "roleplay", "summary", "logs")
        state = {field: deepcopy(item[field]) for field in public_fields}
        state.update(
            campaign_id=item["id"], campaign_name=item["name"], ruleset_id=rule["id"],
            progression_mode=item["progression_mode"], party=[],
        )
        for actor in item["party"]:
            self.add_character(state, actor)
        for identifier in item["character_ids"]:
            self.add_character(state, self.get("characters", identifier))
        private = {field: deepcopy(item[field]) for field in private_fields}
        private["ruleset"] = deepcopy(rule)
        return state, private

    def load_campaign(self, identifier):
        item = self.get("campaigns", identifier)
        rule = self.get("rulesets", item["ruleset_id"])
        if identifier == CAMPAIGN_ID:
            item = campaign(item, rule)
        return self.build_campaign(item, rule)
