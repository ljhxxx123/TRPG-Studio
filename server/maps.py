"""Player-visible Waterdeep geography and local token placement."""
import hashlib
import math
import re

from .character_identity import public_names


def landmark(key, name, ward, x, y, summary, *aliases, public=True):
    return dict(id=key, name=name, ward=ward, x=x, y=y, summary=summary,
                aliases=(name, key, *aliases), public=public)


WATERDEEP_WORLD_MAP = {
    "map_key": "world_waterdeep", "title": "深水城",
    "pins": (
        landmark("castle_ward_yawning_portal", "呵欠门酒馆", "城堡区", 32, 54, "城堡区的老酒馆，冒险者在这里交换消息。", "打呵欠之门", "yawning_portal"),
        landmark("north_ward_tide_archive", "潮汐档案馆", "北区", 58, 24, "存放潮位账册的市政档案馆。", "tide_archive"),
        landmark("sea_ward_house_of_inspired_hands", "奇迹之屋", "海滨区", 24, 22, "供奉贡德的神殿，以精巧的发明闻名。", "贡德神殿", "house_of_inspired_hands"),
        landmark("dock_ward_tide_gauge", "潮尺浮桥", "码头区", 53, 76, "鱼市与渡船之间的报潮站。", "tide_gauge", "浮桥"),
        landmark("dock_ward_pier_four", "四号码头", "码头区", 66, 82, "运盐驳船与载客渡船各靠一侧。", "四号栈桥", "盐船泊位", "客渡泊位", "pier_four"),
        landmark("dock_ward_snail_street", "蜗牛街", "码头区", 59, 64, "码头区连接货栈与海港的街道。", "snail_street"),
        landmark("castle_ward_market", "市集广场", "城堡区", 38, 41, "街道交汇处的露天市集。", "市场广场"),
        landmark("trades_ward_center", "贸易区", "贸易区", 71, 52, "商铺与作坊密集的城区。"),
        landmark("south_ward_center", "南区", "南区", 80, 91, "往来商队穿行的南部城区。"),
        landmark("city_of_the_dead", "亡者之城", "亡者之城", 84, 32, "高墙环绕的墓园，园内遍布小径。"),
        landmark("sea_ward_bell_foundry", "白石铸钟坊", "海滨区", 36, 13, "为港口铸钟的老作坊。", "bell_foundry", public=False),
        landmark("north_ward_book_wyrms_treasure", "书龙书店", "北区", 66, 13, "北区街巷中的书店。", "book_wyrms_treasure", public=False),
        landmark("trades_ward_steam_and_steel", "蒸气与钢铁", "贸易区", 80, 61, "贸易区的手工作坊。", "蒸汽与钢铁", "steam_and_steel", public=False),
        landmark("trades_ward_green_scale_spice", "绿鳞香料铺", "贸易区", 88, 47, "贸易区的香料店铺。", "green_scale_spice", public=False),
        landmark("castle_ward_blackstaff_tower", "黑杖塔", "城堡区", 23, 39, "城堡区的一座法师塔。", "blackstaff_tower", public=False),
        landmark("dock_ward_skewered_dragon", "偏斜龙酒馆", "码头区", 79, 72, "码头区街巷深处的酒馆。", "skewered_dragon", public=False),
    ),
}
WARD_CENTERS = {"北区": (62, 21), "海滨区": (27, 26), "城堡区": (35, 47), "贸易区": (72, 54),
                "码头区": (56, 73), "南区": (78, 87), "亡者之城": (82, 31)}
FACTIONS = ("self", "ally", "enemy", "neutral")
HOSTILE = re.compile("敌对|敌人|仇视|攻击|埋伏|通缉")
FRIENDLY = re.compile("友善|友好|盟友|信任|挚友|合作|感激|亲近")
PUBLIC_FIELDS = {"npcs": ("name", "role", "attitude", "location", "description", "notes"),
                 "clues": ("title", "text"), "world": ("title", "text"), "quests": ("title", "text")}


def number_hash(text):
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def match_pin(text):
    for pin in WATERDEEP_WORLD_MAP["pins"]:
        for alias in pin["aliases"]:
            if alias in WARD_CENTERS and text != alias:
                continue
            if alias in text:
                return pin


def ward_in(text):
    if "滨海区" in text:
        return "海滨区"
    return next((ward for ward in WARD_CENTERS if ward in text), None)


def location_pin(scene):
    location = (scene.get("location") or "").strip()
    visual = (scene.get("visual_key") or "").lower()
    named = match_pin(location)
    ward = ward_in(location)
    visual_pin = match_pin(visual)
    # A new street address can arrive before its background key changes.
    if visual_pin and (not ward or location in (ward, "深水城")) and (not ward or visual_pin["ward"] == ward):
        if not named or named["name"] == ward:
            return visual_pin
    if named:
        return named
    title = location or visual or "当前位置"
    ward = ward_in(title) or "深水城"
    x, y = WARD_CENTERS.get(ward, (51, 47))
    digest = number_hash(title)
    slug = re.sub("[^a-z0-9_-]+", "-", title.lower()).strip("-")[:60]
    return dict(id=f"local_{slug + '_' if slug else ''}{digest:016x}", name=title, ward=ward,
                x=x + digest % 9 - 4, y=y + digest // 9 % 9 - 4, summary="主角团当前所在地点。")


def resolve_location_key(scene):
    return location_pin(scene)["id"]


def imported_campaign(state):
    return bool(state.get("campaign_id") and state["campaign_id"] != "waterdeep-tidebell")


def campaign_pin(state, location=None):
    scene = state["scene"] if location is None else {"location": location}
    if not imported_campaign(state):
        return location_pin(scene)
    name = scene.get("location") or "当前位置"
    digest = number_hash(name)
    return dict(id=f"local_{digest:016x}", name=name, ward=state.get("campaign_name", ""),
                x=15 + digest % 70, y=15 + digest // 70 % 70, public=True,
                summary=scene.get("description", "已知地点。"))


def public_mentions(state):
    parts = [state.get("scene", {}).get("location", "")]
    for group, fields in PUBLIC_FIELDS.items():
        for row in state.get(group, []):
            if isinstance(row, str):
                parts.append(row)
            elif isinstance(row, dict) and not (row.get("hidden") or row.get("public") is False):
                parts.extend(row.get(field) for field in fields)
    return "\n".join(value for value in parts if isinstance(value, str))


def mentioned_in_scene(actor, description):
    return any(name.split("·")[0] in description for name in public_names(actor))


def saved_tokens(state, key):
    return state.get("map", {}).get("local_tokens", {}).get(key, {})


def public_npcs(state):
    return [npc for npc in state.get("npcs", []) if not (npc.get("hidden") or npc.get("public") is False)]


def valid_coord(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def merge_map_positions(state, updates):
    if not isinstance(updates, list):
        return
    scene = state["scene"]
    known = {a["id"]: a for group in (scene.get("enemies", []), scene.get("prisoners", []),
             public_npcs(state), state.get("party", [])) for a in group if a.get("id") and a.get("name")}
    former_to_party = {fid: a["id"] for a in state.get("party", []) for fid in a.get("former_ids", ())}
    pin = campaign_pin(state)
    key = pin["id"]
    saved = saved_tokens(state, key)
    positions = {}
    for row in updates:
        if not isinstance(row, dict):
            continue
        actor = former_to_party.get(row.get("id"), row.get("id"))
        if not isinstance(actor, str) or actor not in known or row.get("name") not in public_names(known[actor]):
            continue
        label, faction = row.get("label"), row.get("faction")
        if not isinstance(label, str) or len(label) > 48 or faction not in FACTIONS:
            continue
        previous = saved.get(actor, {})
        if previous.get("label") == "已离场":
            previous = {}
        position = {**previous, "label": label or previous.get("label", ""), "faction": faction}
        # A fresh confirmation can place a former captive here as an ordinary NPC.
        position.pop("encounter", None)
        # Older saves and callers may still supply schematic coordinates.
        if "x" in row or "y" in row:
            if not all(valid_coord(row.get(axis)) and 10 <= row[axis] <= 90 for axis in ("x", "y")):
                continue
            position.update(x=row["x"], y=row["y"])
        positions[actor] = position
    if updates and not positions:
        return  # An invalid response is not an empty roster.

    entries, prisoners, enemies = local_actors(state, pin, positions)
    for actor in list(positions):
        if actor not in entries or positions[actor]["label"] == "已离场":
            del positions[actor]
        elif actor in prisoners or actor in enemies:
            positions[actor]["encounter"] = True
    atlas = state.setdefault("map", {})
    atlas.setdefault("local_tokens", {})[key] = positions
    atlas["roster_pin"] = key


SEPARATE_ASSIGNMENT = re.compile("留守|驻守|留在|离队|分头|独自前往|已离开|不再同行|不随队|(?:他处|别处|异地)看押|看押(?:他处|别处)")
STATUS_LOCATION = re.compile(r"(?:位于|身处|目前在|所在地[：:])\s*([^，。；\n]+)[。]?")


def travel_status(actor):
    """An explicit flag or separate assignment takes precedence over legacy map evidence."""
    if SEPARATE_ASSIGNMENT.search(actor.get("status") or ""):
        return False
    return actor.get("accompanying")


def party_present(actor, pin, description, *, custom=False):
    location = (actor.get("location") or "").strip()
    if location and not located_at(location, pin):
        return False
    status = (actor.get("status") or "").strip()
    if address := STATUS_LOCATION.fullmatch(status):
        return located_at(address[1], pin)
    if not custom:
        assigned = match_pin(status)
        if assigned:
            return assigned["id"] == pin["id"]
    if location or pin["name"] in status:
        return True  # A stationary party member can still be at this location.
    travelling = travel_status(actor)
    if travelling is not None:
        return travelling
    return True


def located_at(location, pin):
    if location.strip() == pin["name"] or resolve_location_key({"location": location}) == pin["id"]:
        return True
    # A profile may omit the ward prefix in a newly discovered address.
    return (pin["id"].startswith("local_") and location.strip() not in WARD_CENTERS
            and location.strip() in re.split(r"\s*[·・/]\s*", pin["name"]))


def local_actors(state, pin, roster):
    """Use the full roster when available, and scene evidence alone for legacy saves."""
    scene = state.get("scene", {})
    description = scene.get("description", "")
    npcs = public_npcs(state)
    party = state.get("party", [])
    custom = imported_campaign(state)
    entries = {}
    away = set()
    for actor in npcs:
        actor_id = actor["id"]
        location = actor.get("location")
        if location and not located_at(location, pin):
            away.add(actor_id)
            continue
        if roster is None:
            present = location or mentioned_in_scene(actor, description)
        else:
            present = actor_id in roster and (location or not roster[actor_id].get("encounter"))
        if present:
            entries[actor_id] = actor
    for actor in party:
        actor_id = actor["id"]
        if party_present(actor, pin, description, custom=custom):
            away.discard(actor_id)
            if roster is None or actor_id in roster or travel_status(actor) is True:
                entries[actor_id] = actor
        else:
            entries.pop(actor_id, None)
            away.add(actor_id)
    prisoners, enemies = set(), set()
    profiles = {a["id"]: a for a in (*npcs, *party)}
    for group, ids in (("prisoners", prisoners), ("enemies", enemies)):
        for actor in scene.get(group, []):
            actor_id = actor["id"]
            if actor_id in away or (roster is not None and actor_id not in roster):
                continue
            ids.add(actor_id)
            profile = profiles.get(actor_id, {})
            entries[actor_id] = {**profile, **entries.get(actor_id, {}), **actor,
                                 "name": profile.get("name") or actor.get("name") or actor_id}
    return entries, prisoners, enemies


def local_cast(state, pin, *, schematic=False):
    saved = saved_tokens(state, pin["id"])
    # Legacy positions are incremental and cannot establish who is present.
    roster = saved if state.get("map", {}).get("roster_pin") == pin["id"] else None
    entries, prisoners, enemies = local_actors(state, pin, roster)
    leader = next((a["id"] for a in state.get("party", [])), None)
    members = {a["id"] for a in state.get("party", [])}
    tokens = []
    for actor_id, actor in entries.items():
        pos = saved.get(actor_id, {})
        if (pos.get("label") == "已离场" and actor_id != leader
                and actor_id not in enemies | prisoners and travel_status(actor) is not True):
            continue
        captive = actor_id in prisoners and actor_id not in enemies
        attitude = actor.get("attitude", "")
        if actor_id in enemies:
            faction = "enemy"
        elif captive:
            faction = "neutral"
        elif actor_id in members:
            faction = "self"
        elif HOSTILE.search(attitude):
            faction = "enemy"
        elif FRIENDLY.search(attitude):
            faction = "ally"
        else:
            faction = "neutral"
        label = pos.get("label") if pos.get("label") != "已离场" else ""
        if not label and schematic:
            label = {"self": "入口侧", "ally": "小队侧翼", "enemy": "对峙侧", "neutral": "场地侧方"}[faction]
        token = dict(id=actor_id, name=actor["name"], faction=faction, captive=captive,
                     label=label or "")
        token.update({k: actor[k] for k in ("hp", "max_hp", "status") if k in actor})
        if schematic and all(valid_coord(pos.get(axis)) for axis in ("x", "y")):
            token.update({axis: min(90, max(10, pos[axis])) for axis in ("x", "y")})
        tokens.append(token)
    if schematic:
        place_tokens(tokens)
    return tokens


def place_tokens(tokens):
    occupied = [(t["x"], t["y"]) for t in tokens if "x" in t]
    # Increase grid density for large encounters. Saved positions reserve their cells first.
    columns = max(5, math.ceil(math.sqrt(len(tokens) * 1.5)))
    rows = max(4, math.ceil(len(tokens) / columns) + 1)
    cells = [(round(10 + 80 * col / (columns - 1), 2), round(10 + 80 * row / (rows - 1), 2))
             for row in range(rows) for col in range(columns)]
    for token in sorted((t for t in tokens if "x" not in t), key=lambda t: (FACTIONS.index(t["faction"]), t["id"])):
        faction = token["faction"]
        seed = number_hash(token["id"])
        target_x = (17 if seed % 2 else 82) if faction == "neutral" else 34 + seed % 34
        target_y = {"self": 85, "ally": 65, "enemy": 15, "neutral": 42}[faction]

        def score(cell):
            x, y = cell
            clearance = min((math.hypot((x - px) * 1.4, y - py) for px, py in occupied), default=100)
            return (min(clearance, 80 / (rows - 1)), -math.hypot(x - target_x, y - target_y))

        x, y = max(cells, key=score)
        occupied.append((x, y))
        token.update(x=x, y=y)


def map_sheets(state, assets_maps):
    scene = state.get("scene", {})
    current = campaign_pin(state)
    local_url, local_source = assets_maps.map_asset(current["id"])
    tokens = local_cast(state, current, schematic=not local_url)
    public = public_mentions(state)
    custom = imported_campaign(state)
    sites = [] if custom else list(WATERDEEP_WORLD_MAP["pins"])
    if current not in sites:
        sites.append(current)
    residents = {}
    for npc in public_npcs(state):
        if npc.get("location"):
            site = campaign_pin(state, npc["location"])
            residents.setdefault(site["id"], []).append(npc)
            if custom and all(pin["id"] != site["id"] for pin in sites):
                sites.append(site)
    pins = []
    party_ids = {a["id"] for a in state.get("party", [])}
    present_ids = {t["id"] for t in tokens}
    accompanying_ids = [actor["id"] for actor in state.get("party", [])[1:]
                        if actor["id"] in present_ids and travel_status(actor) is not False]
    for site in sites:
        here = site["id"] == current["id"]
        if not (here or site.get("public") or any(alias in public for alias in site["aliases"])):
            continue
        names = ([t["name"] for t in tokens if t["id"] not in party_ids] if here else
                 [npc["name"] for npc in residents.get(site["id"], []) if npc["id"] not in present_ids])
        pins.append({**{k: site[k] for k in ("id", "name", "ward", "x", "y", "summary")},
                     "current": here, "npc_count": len(names), "npc_names": names})
    world_key = "world_" + state["campaign_id"] if custom else WATERDEEP_WORLD_MAP["map_key"]
    world_url, world_source = assets_maps.map_asset(world_key)
    title = state.get("campaign_name", "战役地图") if custom else WATERDEEP_WORLD_MAP["title"]
    return {"world": dict(map_key=world_key, title=title, pins=pins,
                          image_url=world_url, source=world_source, party_pin_id=current["id"],
                          party_x=current["x"], party_y=current["y"]),
            "local": dict(map_key=current["id"], title=current["name"], ward=current["ward"],
                          image_url=local_url, source=local_source, tokens=tokens, accompanying_ids=accompanying_ids)}


def map_targets(kind, sheet):
    if kind == "world":
        return [{key: pin[key] for key in ("id", "name", "ward", "summary")} for pin in sheet["pins"]]
    return [
        {**{key: token[key] for key in ("id", "name", "faction", "captive")},
         "status": token.get("status", ""), "position_hint": token["label"]}
        for token in sheet["tokens"]
    ]


def build_map_view(state, assets_maps):
    view = map_sheets(state, assets_maps)
    for kind, sheet in view.items():
        if not sheet["image_url"]:
            continue
        targets = map_targets(kind, sheet)
        positions = assets_maps.map_positions(sheet, targets)
        items = sheet["pins"] if kind == "world" else sheet["tokens"]
        for item in items:
            item["x"], item["y"] = positions.get(item["id"]) or (None, None)
        sheet["alignment_pending"] = len(positions) < len(targets)
        if kind == "world":
            sheet["party_x"], sheet["party_y"] = positions.get(sheet["party_pin_id"]) or (None, None)
    return view
