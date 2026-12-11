"""Public display fields shared by imports, campaign snapshots and turn reconciliation."""
import re

CLASS_LABELS = {
    "bard": "吟游诗人", "fighter": "战士", "wizard": "法师", "cleric": "牧师",
    "druid": "德鲁伊", "paladin": "圣武士", "barbarian": "野蛮人", "monk": "武僧",
    "ranger": "游侠", "rogue": "游荡者", "sorcerer": "术士", "warlock": "邪术师",
    "artificer": "奇械师",
}
CLASS_NAMES = {label: code for code, label in CLASS_LABELS.items()} | {
    "游吟诗人": "bard", "诗人": "bard", "圣骑士": "paladin", "盗贼": "rogue",
}


def normalize_role(actor):
    role = actor.get("role")
    if role is not None and not isinstance(role, str):
        return
    source = (role or "").strip() or actor.get("class_id") or actor.get("class")
    if isinstance(source, str) and (label := CLASS_LABELS.get(source.strip().casefold())):
        actor["role"] = label


def update_profile(actor, fields):
    """Keep a custom title when an archive update only repeats a class code."""
    normalize_role(actor)
    fields = dict(fields)
    normalize_role(fields)
    if fields.get("role") in CLASS_NAMES and actor.get("role") and actor["role"] not in CLASS_NAMES:
        fields.pop("role")
    actor.update(fields)


def actor_ids(actor):
    return {key.lower() for key in (actor.get("id"), *actor.get("former_ids", ())) if key}


def name_variants(name):
    return {name, *(part.strip() for part in name.split("·") if len(part.strip()) > 1)}


def public_names(actor):
    return [name for name in (actor.get("name"), *actor.get("former_names", ())) if name]


def scene_cast(state):
    scene = state.get("scene", {})
    return [actor for key in ("prisoners", "enemies", "initiative") for actor in scene.get(key, [])
            if isinstance(actor, dict)]


def current_token_profiles(state):
    # Older maps may only carry a display name in the saved, ID-keyed roster.
    atlas = state.get("map", {})
    tokens = atlas.get("local_tokens", {}).get(atlas.get("roster_pin"), {})
    return [{"id": key, "name": token["name"]} for key, token in tokens.items()
            if isinstance(token, dict) and token.get("name")]


def other_names(state, actor):
    ids = actor_ids(actor)
    cast = [*state.get("party", []), *state.get("npcs", []), *scene_cast(state), *current_token_profiles(state)]
    return {variant for other in cast
            if other.get("id") and ids.isdisjoint(actor_ids(other))
            for name in public_names(other) for variant in name_variants(name)}


def supports_rename(state, actor, name, quote, bubbles):
    """Bind a public identification to its speaker or an unambiguous prior name."""
    occupied = other_names(state, actor)
    if not name or len(name) > 140 or name in occupied or name in actor.get("former_names", ()):
        return False
    ids = actor_ids(actor)
    aliases = {part for old in public_names(actor) for part in name_variants(old)} - occupied
    end = r"(?=$|[\s，,。.!！；;、：:—」”\"（(）)]|并(?:愿|决定|加入))"
    target = re.escape(name) + end
    separator = r"[\s：:，,「“\"—]*"
    introduction = (r"(?:我(?:的(?:真名|名字|本名)(?:是|叫)|叫|名叫|是)|在下(?:名叫)?|本人(?:名叫)?)"
                    + separator + target)
    own_line = re.compile(rf"(?:{introduction}|^\s*[「“]?{target}[」”]?[。！!]?\s*$)")
    named = None
    if aliases:
        old = "(?:" + "|".join(re.escape(alias) for alias in sorted(aliases, key=len, reverse=True)) + ")"
        identity = (r"(?:的)?(?:原来|其实|就)?(?:是|叫|名叫|名为|真名(?:为|是|叫)?|本名(?:为|是|叫)?)"
                    r"|(?:当众|终于|亲口)?(?:自报(?:家门|姓名|真名)?|报出(?:了)?(?:真名|姓名)|自称)(?:是|为)?"
                    r"|[（(]|[，,]\s*(?:真名|本名)(?:是|为)?")
        named = re.compile(rf"{old}(?:{identity}){separator}{target}"
                           rf"|{old}(?:说(?:道)?|坦言|承认|答道|自我介绍){separator}{introduction}"
                           rf"|{re.escape(name)}[」”]?(?:就是|正是|[（(])(?:那个|那位)?{old}")

    for bubble in bubbles:
        body = bubble["text"]
        if quote not in body or name not in quote:
            continue
        excerpts = [m.span() for m in re.finditer(re.escape(quote), body)]
        patterns = [named] if named else []
        if (bubble.get("speaker_id") or "").lower() in ids:
            patterns.append(own_line)
        for sentence in re.finditer(r"[^。！？!?\n]+[。！？!?]?", body):
            if name not in sentence[0] or _UNCONFIRMED.search(sentence[0]):
                continue
            for pattern in patterns:
                for match in pattern.finditer(sentence[0]):
                    # The link and the full new name must be inside the same literal excerpt.
                    start = sentence.start() + match.start()
                    stop = sentence.start() + match.end()
                    if any(left <= start and stop <= right for left, right in excerpts):
                        return True
    return False


def rename_actor(state, actor, name):
    old = actor["name"]
    if old != name:
        actor["former_names"] = list(dict.fromkeys([*actor.get("former_names", ()), old]))
        actor["name"] = name
    ids = actor_ids(actor)
    by_name = set(actor.get("former_names", ())) - other_names(state, actor)
    for row in scene_cast(state):
        if row.get("id", "").lower() in ids or (not row.get("id") and row.get("name") in by_name):
            row["name"] = name
    for tokens in state.get("map", {}).get("local_tokens", {}).values():
        for key, token in tokens.items():
            if key.lower() in ids and isinstance(token, dict) and "name" in token:
                token["name"] = name


# Recover only an explicit public identity field or a full name in apposition.
# Free-form mentions (employers, relatives, suspects, etc.) are not identities.
_FULL_NAME = r"[\u3400-\u9fff]{1,12}(?:[·・][\u3400-\u9fff]{1,12}){1,3}"
_IDENTITY_FIELD = re.compile(r"(?:真名|本名|姓名)\s*(?:[：:]|为|是|叫)\s*"
                             r"([\u3400-\u9fff·・]{2,30})(?=[，,。；;\n]|$)")
_APPOSITION = re.compile(rf"({_FULL_NAME})[，,]\s*[^，,。；;\n]{{1,40}}(?:之[子女]|[长次幼][子女])(?:$|[。；，,])")
_REFERENCE_PREFIX = re.compile(r"^(?:受雇于|效忠于?|追随|侍奉|隶属|来自|认识|名为|寻找|负责|保护|看守|护送)")
_UNCONFIRMED = re.compile(r"据说|传闻|听说|据称|也许|如果|并非|不是|难道|怀疑|疑似|可能|冒充|假名|未(?:公开|确认|知|揭晓)|不详|不明|尚不知|保密|隐藏|秘密|机密|剧透|[?？]|<|PRIVATE|SPOILER", re.I)


def normalize_snapshot(state, *, legacy=True):
    if not isinstance(state, dict):
        return state
    for actor in [*state.get("party", []), *state.get("npcs", []), *scene_cast(state)]:
        normalize_role(actor)
        if not actor.get("id") or not actor.get("name") or actor.get("hidden") or actor.get("public") is False:
            continue
        if actor.get("former_names"):
            rename_actor(state, actor, actor["name"])
        if not legacy:
            continue
        candidates = set()
        for field in ("role", "description"):
            value = actor.get(field) or ""
            if not isinstance(value, str) or _UNCONFIRMED.search(value):
                continue
            value = value.strip()
            self_reference = value.removeprefix(actor["name"]).removeprefix("的")
            match = _IDENTITY_FIELD.match(self_reference)
            if not match and "·" not in actor["name"] and not _REFERENCE_PREFIX.match(value):
                match = _APPOSITION.match(value)
            if match:
                candidates.add(match[1])
        if len(candidates) == 1:
            name = candidates.pop()
            if name not in public_names(actor) and name not in other_names(state, actor):
                rename_actor(state, actor, name)
    return state
