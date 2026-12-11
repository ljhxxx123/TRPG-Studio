"""Apply mechanical edits to a private copy and report precise patch diagnostics."""
import json
import re
from copy import deepcopy

from .character_identity import actor_ids, scene_cast
from .game_clock import MAX_ELAPSED_SECONDS, MAX_TIME_REASON, advance_time
from .progression import has_class_template


SPEAKER_ID = re.compile(r"[a-zA-Z0-9_-]{1,80}\Z")
VISUAL_KEY = re.compile(r"[a-z0-9_-]{1,120}\Z")
SPELL_SLOTS = tuple(f"spell_slots_lv{level}" for level in range(1, 10))
MAX_PARTY_XP = 355000
MAX_PENDING_LEVEL_UPS = 19
MAX_MILESTONE_REASON = 200
PARTY_NUMBER_MAXIMA = {"xp": MAX_PARTY_XP, "pending_level_ups": MAX_PENDING_LEVEL_UPS}
RESOURCES = (
    "hp", *SPELL_SLOTS, "inspiration", "hit_dice", "action_surge", "second_wind", "arcane_recovery",
    "indomitable", "superiority_dice", "channel_divinity", "wild_shape", "lay_on_hands", "cleansing_touch",
)
PARTY_NUMBERS = {
    "ac", "gold", "silver", "level", "speed", "spell_dc", "xp", "initiative_bonus", "spell_attack",
    "temp_hp", "pending_level_ups", *RESOURCES, *("max_" + field for field in RESOURCES),
}
PARTY_TEXT = {"status", "location", "inspiration_die", "milestone_reason"}
PARTY_SIGNED = {"initiative_bonus", "spell_attack"}
SCENE_TEXT = {"location", "time", "weather", "description", "background_prompt", "next_actor"}
SCENE_ROSTERS = ("prisoners", "initiative", "enemies")
SCENE_FIELDS = SCENE_TEXT | {"in_combat", "round", "evidence", *SCENE_ROSTERS}
ROSTER_NUMBERS = {"hp", "max_hp", "ac", "initiative"}
ROSTER_TEXT = {"id", "name", "status"}
MAX_DIAGNOSTICS = 16
FIELD = re.compile(r"[^\W\d][\w-]{0,49}\Z")
WEATHER_PLACEHOLDER = re.compile(
    r"未记录|未知|未说明|未提及|未明确|暂无|无记录|待定|无天气|不详|"
    r"\b(?:unknown|unrecorded|not recorded|unspecified|n/a|none|tbd)\b", re.I | re.ASCII,
)


def is_missing_weather(value):
    return not isinstance(value, str) or not value.strip() or bool(WEATHER_PLACEHOLDER.search(value))


def safe_path(path):
    return [
        segment if type(segment) is int and abs(segment) <= 2**31 - 1
        or isinstance(segment, str) and FIELD.fullmatch(segment)
        else "?"
        for segment in (path[:10] if isinstance(path, (list, tuple)) else [])
    ]


def diagnostic(change_index, path, code, reason, expected):
    return {
        "change_index": change_index, "path": safe_path(path),
        "code": code, "reason": reason, "expected": expected,
    }


def field_path(path):
    result = ""
    for segment in path:
        if isinstance(segment, int):
            result += f"[{segment}]"
        else:
            result += ("." if result else "") + segment
    return result or "resolution"


class MechanicsOutputError(ValueError):
    def __init__(self, diagnostics, candidate):
        self.diagnostics = diagnostics[:MAX_DIAGNOSTICS]
        self.candidate = candidate
        first = self.diagnostics[0]
        prefix = f"changes[{first['change_index']}] " if first["change_index"] is not None else ""
        count = len(self.diagnostics) - 1
        suffix = f"（另有 {count} 项字段错误）" if count else ""
        super().__init__(
            f"{prefix}{field_path(first['path'])}：{first['reason']}，要求{first['expected']}。{suffix}"
        )


def mechanics_contract(state):
    return {
        "path_forms": {
            "party[index].field": {
                "integer_fields": sorted(PARTY_NUMBERS), "signed": sorted(PARTY_SIGNED),
                "boolean_fields": ["accompanying"], "text_fields": sorted(PARTY_TEXT),
                "existing_indices": len(state["party"]),
            },
            "scene.field": {
                "text_fields": sorted(SCENE_TEXT - {"time"}), "in_combat": "boolean", "round": "integer",
                "evidence": "text list", "rosters": list(SCENE_ROSTERS),
            },
            "scene.roster[index].field": {
                "integer_fields": sorted(ROSTER_NUMBERS), "signed": ["initiative"],
                "text_fields": ["status"],
            },
            "inventory": "text list; inventory[index] can replace an existing entry",
        },
        "integer_bounds": [0, 10000],
        "party_integer_bounds": {field: [0, maximum] for field, maximum in PARTY_NUMBER_MAXIMA.items()},
        "party_text_max_lengths": {"milestone_reason": MAX_MILESTONE_REASON},
        "party_level_managed_indices": [index for index, actor in enumerate(state["party"])
                                        if isinstance(actor, dict) and has_class_template(actor)],
        "party_progression_constraint": "level + pending_level_ups <= 20",
        "signed_integer_bounds": [-30, 10000],
        "text_max_length": 4000,
        "text_list_max_entries": 500,
        "roster_max_entries": 150,
        "roster_entry_fields": sorted(ROSTER_NUMBERS | ROSTER_TEXT),
        "roster_entry_required": ["id", "name"],
        "roster_ids_unique": True,
        "roster_id_pattern": "[a-zA-Z0-9_-]{1,80}",
        "resource_caps": {name: "max_" + name for name in RESOURCES},
        "visual_key_pattern": "[a-z0-9_-]{1,120} or null",
    }


def value_kind(value):
    return {
        type(None): "null", bool: "布尔值", int: "整数", float: "小数",
        str: "字符串", list: "数组", dict: "对象",
    }.get(type(value), "未知类型")


def expected_fields(fields):
    return "可编辑字段之一：" + "、".join(sorted(fields))


def check_text(value, path, report, maximum=4000):
    if not isinstance(value, str):
        report(path, "wrong_type", f"收到{value_kind(value)}", f"长度不超过 {maximum} 字符的字符串")
    elif len(value) > maximum:
        report(path, "too_long", "字符串过长", f"长度不超过 {maximum} 字符")


def check_number(value, path, report, minimum=0, maximum=10000):
    expected = f"{minimum} 至 {maximum} 的整数"
    if type(value) is not int:
        report(path, "wrong_type", f"收到{value_kind(value)}", expected)
    elif not minimum <= value <= maximum:
        report(path, "out_of_bounds", "数值超出范围", expected)


def check_list(value, path, report, limit, item_kind):
    expected = f"最多 {limit} 项的{item_kind}数组"
    if not isinstance(value, list):
        report(path, "wrong_type", f"收到{value_kind(value)}", expected)
        return False
    if len(value) > limit:
        report(path, "too_many_items", "数组项目过多", expected)
        return False
    return True


def check_text_list(value, path, report):
    if check_list(value, path, report, 500, "字符串"):
        for index, item in enumerate(value):
            check_text(item, [*path, index], report)


def check_roster(value, path, report):
    if not check_list(value, path, report, 150, "角色对象"):
        return
    seen = set()
    for index, actor in enumerate(value):
        entry = [*path, index]
        if not isinstance(actor, dict):
            report(entry, "wrong_type", f"收到{value_kind(actor)}", "包含 id 和 name 的角色对象")
            continue
        for field in ("id", "name"):
            if field not in actor:
                report([*entry, field], "missing_field", "缺少必填字段", "有效的 " + field)
        for field, current in actor.items():
            target = [*entry, field]
            if field == "id":
                if not isinstance(current, str) or not SPEAKER_ID.fullmatch(current):
                    report(target, "invalid_id", "角色 ID 格式无效", "1 至 80 位英文字母、数字、横线或下划线")
                elif current in seen:
                    report(target, "duplicate_id", "角色 ID 在同一数组中重复", "该数组内唯一的角色 ID")
                else:
                    seen.add(current)
            elif field in ROSTER_NUMBERS:
                check_number(current, target, report, -30 if field == "initiative" else 0)
            elif field in ROSTER_TEXT:
                check_text(current, target, report)
            else:
                report(target, "forbidden_field", "角色对象不支持此字段",
                       expected_fields(ROSTER_NUMBERS | ROSTER_TEXT))
        hp, maximum = actor.get("hp", 0), actor.get("max_hp", 10000)
        if type(hp) is int and type(maximum) is int and 0 <= maximum < hp <= 10000:
            report([*entry, "hp"], "resource_cap", "资源超过 max_hp",
                   f"不超过同一角色的 max_hp（{maximum}）")


def check_value(path, value, report, *, replay_saved=False):
    root, *rest = path
    field = path[-1]
    if root == "inventory":
        if not rest:
            check_text_list(value, path, report)
        elif len(rest) == 1:
            check_text(value, path, report)
        else:
            report(path, "invalid_path", "背包路径层级无效", "inventory 或 inventory[index]")
    elif root == "party":
        if len(rest) != 2:
            report(path, "invalid_path", "队伍路径层级无效", "party[index].field")
        elif field in PARTY_NUMBERS:
            check_number(value, path, report, -30 if field in PARTY_SIGNED else 0,
                         PARTY_NUMBER_MAXIMA.get(field, 10000))
        elif field == "accompanying":
            if type(value) is not bool:
                report(path, "wrong_type", f"收到{value_kind(value)}", "布尔值 true 或 false")
        elif field in PARTY_TEXT:
            check_text(value, path, report, MAX_MILESTONE_REASON if field == "milestone_reason" else 4000)
        else:
            report(path, "forbidden_field", "该队伍字段不可编辑", expected_fields(PARTY_NUMBERS | PARTY_TEXT | {"accompanying"}))
    elif root != "scene":
        report(path, "forbidden_root", "该状态分区不可编辑", "party、scene 或 inventory")
    elif len(rest) == 1 and field in SCENE_FIELDS:
        if field == "weather" and not replay_saved and is_missing_weather(value):
            report(path, "invalid_weather", "天气不得留空或填写「未记录」「未知」等占位词",
                   "填写符合当前时间、地点与氛围的具体天气")
        elif field in SCENE_TEXT:
            check_text(value, path, report)
        elif field == "in_combat":
            if type(value) is not bool:
                report(path, "wrong_type", f"收到{value_kind(value)}", "布尔值 true 或 false")
        elif field == "round":
            check_number(value, path, report)
        elif field == "evidence":
            check_text_list(value, path, report)
        else:
            check_roster(value, path, report)
    elif rest and rest[0] == "evidence":
        report(path, "invalid_path", "证物列表不能按索引编辑", "使用 scene.evidence 提交完整字符串数组")
    elif len(rest) == 3 and rest[0] in SCENE_ROSTERS:
        if field in ROSTER_NUMBERS:
            check_number(value, path, report, -30 if field == "initiative" else 0)
        elif field == "status":
            check_text(value, path, report)
        else:
            report(path, "forbidden_field", "该角色字段不可单独编辑", expected_fields(ROSTER_NUMBERS | {"status"}))
    else:
        report(path, "invalid_path", "场景字段或路径层级无效",
               expected_fields(SCENE_FIELDS) + "，或 scene.<角色列表>[index].field")


def find_container(state, path, report):
    node = state
    for depth, segment in enumerate(path):
        target = path[:depth + 1]
        last = depth + 1 == len(path)
        if isinstance(node, list):
            if type(segment) is not int or not 0 <= segment < len(node):
                expected = f"0 至 {len(node) - 1} 的既有索引" if node else "非空数组中的既有索引"
                report(path, "invalid_index", f"{field_path(safe_path(target))} 的数组索引无效", expected)
                return None
        elif isinstance(node, dict):
            if not isinstance(segment, str):
                report(path, "wrong_path_type", "对象属性使用整数索引", "字符串字段名")
                return None
            if not last and segment not in node:
                report(path, "missing_container", f"状态中没有父字段 {field_path(safe_path(target))}", "已存在的对象或数组")
                return None
        else:
            report(path, "wrong_container_type", f"父字段是{value_kind(node)}", "对象或数组")
            return None
        if not last:
            node = node[segment]
    return node


def check_caps(state, changed, report):
    groups = [
        (["party"], state["party"]),
        *[(["scene", field], state["scene"].get(field, [])) for field in SCENE_ROSTERS],
    ]
    for group, entries in groups:
        if not isinstance(entries, list):
            continue
        for index, actor in enumerate(entries):
            if not isinstance(actor, dict):
                continue
            entry = [*group, index]
            for field in RESOURCES:
                cap_field = "max_" + field
                maximum = actor.get(cap_field, 10000 if group[0] == "scene" else None)
                actual = actor.get(field, 0)
                if type(maximum) is int and type(actual) is int and actual > maximum:
                    value_path, cap_path = [*entry, field], [*entry, cap_field]
                    change_indices = [changed[key] for key in (tuple(value_path), tuple(cap_path), tuple(group))
                                      if key in changed]
                    report(max(change_indices, default=None), value_path, "resource_cap",
                           f"资源超过 {cap_field}", f"不超过 {field_path(cap_path)}（{maximum}）")


def check_progression_caps(state, changed, report):
    for index, actor in enumerate(state["party"]):
        if not isinstance(actor, dict):
            continue
        pending_path = ("party", index, "pending_level_ups")
        level_path = ("party", index, "level")
        pending = actor.get("pending_level_ups", 0)
        if pending_path not in changed and (level_path not in changed or not pending):
            continue
        level = actor.get("level")
        if type(level) is int and type(pending) is int and level + pending > 20:
            change_index = max(changed[path] for path in (pending_path, level_path) if path in changed)
            report(change_index, pending_path, "progression_cap", "当前等级加待用升级资格超过 20",
                   "level 与 pending_level_ups 相加不超过 20")


def apply_mechanics(state, resolution, *, fresh=False, allow_legacy_level_edits=False, replay_saved=False):
    """Validate a ruling, preserving legacy weather and level writes when replaying a saved ruling."""
    errors = []

    def report(index, path, code, reason, expected):
        if len(errors) < MAX_DIAGNOSTICS:
            errors.append(diagnostic(index, path, code, reason, expected))

    if not isinstance(resolution, dict):
        report(None, [], "wrong_type", f"收到{value_kind(resolution)}", "包含 changes 的裁决对象")
        raise MechanicsOutputError(errors, resolution)
    edited = deepcopy(state)
    timed = "elapsed_seconds" in resolution or "time_reason" in resolution
    if fresh or timed:
        elapsed = resolution.get("elapsed_seconds")
        reason = resolution.get("time_reason")
        if type(elapsed) is not int or not 0 <= elapsed <= MAX_ELAPSED_SECONDS:
            report(None, ["elapsed_seconds"], "invalid_elapsed_seconds", "经过秒数无效",
                   f"0 至 {MAX_ELAPSED_SECONDS} 的整数")
        elif "time" in state["scene"]:
            edited["scene"]["time"] = advance_time(state["scene"]["time"], elapsed)
        if not isinstance(reason, str) or not reason.strip() or len(reason) > MAX_TIME_REASON:
            report(None, ["time_reason"], "invalid_time_reason", "用时说明无效",
                   f"1 至 {MAX_TIME_REASON} 字的简短说明")
    changed = {}
    changes = resolution.get("changes", [])
    if not isinstance(changes, list):
        report(None, ["changes"], "wrong_type", f"收到{value_kind(changes)}", "机械改动数组")
        changes = []
    for index, change in enumerate(changes):
        if len(errors) >= MAX_DIAGNOSTICS:
            break
        prior_errors = len(errors)

        def invalid(path, code, reason, expected):
            report(index, path, code, reason, expected)

        if not isinstance(change, dict):
            invalid([], "wrong_type", f"收到{value_kind(change)}", "包含 path 和 value 的改动对象")
            continue
        path = change.get("path")
        if not isinstance(path, list) or not path or any(type(segment) not in (str, int) for segment in path):
            invalid(path, "invalid_path", "路径缺失或包含无效路径段", "非空路径数组，由字段名和整数索引组成")
            continue
        if path == ["scene", "time"] and (fresh or timed):
            if fresh:
                invalid(path, "clock_managed", "游戏时钟由后端推进", "使用 elapsed_seconds 说明经过时间")
            continue
        if "value" not in change:
            invalid(path, "missing_value", "缺少 value", "该字段的新绝对值")
            continue
        value = change["value"]
        check_value(path, value, invalid, replay_saved=replay_saved)
        if len(errors) != prior_errors:
            continue
        container = find_container(edited, path, invalid)
        if container is not None:
            if (not (allow_legacy_level_edits or replay_saved) and path[0] == "party" and path[-1] == "level"
                    and has_class_template(container)):
                invalid(path, "level_managed", "职业模板角色的等级由玩家升级流程管理",
                        "授予 pending_level_ups 或经验值 xp")
                continue
            container[path[-1]] = deepcopy(value)
            changed[tuple(path)] = index

    scene = state.get("scene")
    if (not replay_saved and isinstance(scene, dict) and scene.keys() & {"weather", "location", "time", "description"}
            and is_missing_weather(scene.get("weather")) and is_missing_weather(edited["scene"].get("weather"))):
        report(None, ["scene", "weather"], "missing_weather", "当前场景天气缺失或仍为占位词",
               "结合时间、地点、场景描述和近期剧情，在 changes 中自主补充具体天气")

    key = resolution.get("visual_key")
    if key is not None:
        if isinstance(key, str) and VISUAL_KEY.fullmatch(key):
            edited["scene"]["visual_key"] = key
        else:
            report(None, ["scene", "visual_key"], "invalid_visual_key", "场景图标识格式无效",
                   "null 或 1 至 120 位小写英文字母、数字、横线或下划线")
    check_caps(edited, changed, report)
    check_progression_caps(edited, changed, report)
    if errors:
        raise MechanicsOutputError(errors, resolution)
    # Roster replacements can change initiative and HP. Existing identities are
    # renamed separately after the archive verifies the public narration.
    known = {key: actor["name"] for actor in [*scene_cast(state), *state.get("npcs", []), *state["party"]]
             if actor.get("name") and not actor.get("hidden") and actor.get("public") is not False
             for key in actor_ids(actor)}
    for row in scene_cast(edited):
        if (key := row.get("id", "").lower()) in known:
            row["name"] = known[key]
    return edited


def repair_candidate(candidate, diagnostics):
    """Bound the private pending candidate. The permanent record holds diagnostics only."""
    def text(value, limit):
        return value[:limit].encode("utf-8", "replace").decode()

    def project(value, depth=0):
        if value is None or type(value) is bool:
            return value
        if type(value) is int:
            return value if abs(value) <= 10**12 else {"type": "integer", "omitted": True}
        if isinstance(value, str):
            return text(value, 4000)
        if depth < 2 and isinstance(value, list):
            return [project(item, depth + 1) for item in value[:500]]
        if depth < 2 and isinstance(value, dict):
            return {text(key, 50): project(item, depth + 1) for key, item in list(value.items())[:16]
                    if isinstance(key, str)}
        return {"type": value_kind(value), "omitted": True}

    if not isinstance(candidate, dict):
        return {"type": value_kind(candidate)}
    result = {
        key: text(candidate[key], 4000) for key in ("summary", "mechanical_outcome")
        if isinstance(candidate.get(key), str)
    }
    result["visual_key"] = project(candidate.get("visual_key"), 2)
    if "elapsed_seconds" in candidate:
        elapsed = candidate["elapsed_seconds"]
        if type(elapsed) is int and 0 <= elapsed <= MAX_ELAPSED_SECONDS:
            result["elapsed_seconds"] = elapsed
        else:
            result["elapsed_seconds"] = project(elapsed)
    if "time_reason" in candidate:
        reason = candidate["time_reason"]
        result["time_reason"] = text(reason, MAX_TIME_REASON) if isinstance(reason, str) else project(reason)
    result.setdefault("mechanical_outcome", result.get("summary", ""))
    for field in ("revealed_facts", "hard_constraints"):
        result[field] = project(candidate.get(field, []))
    changes = candidate.get("changes")
    if not isinstance(changes, list):
        result["changes"] = project(changes, 2)
        return result
    required = {item["change_index"] for item in diagnostics if type(item["change_index"]) is int}
    selection = sorted(required | set(range(min(len(changes), 32))))
    preview = {}
    length_remaining = 24000
    for index in sorted(selection, key=lambda i: (i not in required, i)):
        if not 0 <= index < len(changes):
            continue
        change = changes[index]
        if isinstance(change, dict):
            entry = {"change_index": index, "path": safe_path(change.get("path"))}
            if "value" in change:
                entry["value"] = project(change["value"])
            if isinstance(change.get("value_json"), str):
                entry["value_json"] = text(change["value_json"], 1000)
        else:
            entry = {"change_index": index, "type": value_kind(change)}
        size = len(json.dumps(entry, ensure_ascii=False))
        if size > length_remaining and "value" in entry:
            entry["value"] = {"type": value_kind(change["value"]), "omitted": True}
            size = len(json.dumps(entry, ensure_ascii=False))
        if size <= length_remaining:
            preview[index] = entry
            length_remaining -= size
    result.update(changes=[preview[index] for index in sorted(preview)], change_count=len(changes))
    return result
