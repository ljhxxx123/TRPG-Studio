"""Select player-visible campaign excerpts for a bounded narration brief."""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache


_ARCHIVE_HEADER = re.compile(r"^=== \[Turn (\d+) \| ([^|\n]+) \| [^\n]+] ===\s*$", re.M)
_ARCHIVE_VOLUME = re.compile(r"log_(\d+)_t\d+_\d+\.md$")
_TOKEN = re.compile(r"[\u3400-\u9fff]+|[a-zA-Z0-9]{3,}")
_SPOILER = re.compile(r"PRIVATE|_?SPOILER|DM\s*(?:Only|专用|私密|机密)|隐藏身份|剧透|玩家(?:尚|仍)?不(?:知道|知情)|隐藏情报|幕后真相", re.I)
# Some public sourcebooks mix setting detail with unannounced identities and planned encounters.
_LORE_SECRETS = re.compile(r"私下其实|蒙面领主|不轻易暴露真身|会雇佣|DM需|DM应|吧台下藏着|但其实")
_QUOTE = re.compile(r"“([^”]{6,190})”", re.S)
_OOC = re.compile(r"^\s*[（(【\[]?\s*(?:OOC\b|场外(?:提问|[:：])|规则问答[:：])", re.I)
_NON_PUBLIC_LINE = re.compile(r"^\s*(?:>|#|(?:[-*] +)?(?:`?🎲|裁决|状态栏))")
_STOP = {"我们", "你们", "他们", "那个", "知道", "这个", "一下", "时候", "以前",
         "是否", "如何", "告诉", "我想", "怎么", "打算", "现在", "还有", "地方", "什么",
         "曾经", "当时", "的话", "承诺", "提到", "说过", "the", "and", "that", "about"}


def _clip(value, limit):
    value = value.strip()
    if len(value) <= limit:
        return value
    return value[:limit - 1].rstrip() + "…" if limit > 0 else ""


def _public_text(value, *, worldbook=False):
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<!--.*?(?:-->|\Z)|<private\b[^>]*>.*?(?:</private>|\Z)", "", value, flags=re.I | re.S)
    # A private heading applies through the next heading of equal or higher rank.
    public = []
    hidden_level = None
    for paragraph in re.split(r"\n\s*\n|\n(?=#{1,6} )", value):
        heading = re.match(r"^(#{1,6})\s+([^\n]+)", paragraph.strip())
        if heading and (hidden_level is None or len(heading[1]) <= hidden_level):
            hidden_level = len(heading[1]) if _SPOILER.search(heading[2]) else None
        if hidden_level is not None or _SPOILER.search(paragraph):
            continue
        if worldbook:
            # Public books sometimes mix ordinary setting details and unrevealed identities in one list.
            if "绑架案真相" in paragraph:
                continue
            paragraph = "\n".join(line for line in paragraph.splitlines() if not _LORE_SECRETS.search(line))
        elif "私下其实" in paragraph:
            continue
        public.append(paragraph.strip())
    return "\n\n".join(filter(None, public))


def ruling_boundaries(resolution):
    summary = resolution.get("summary", "")
    legacy_observation = resolution.get("observation")
    return {
        "summary": summary,
        "mechanical_outcome": resolution.get("mechanical_outcome") or resolution.get("narrator_brief") or summary,
        "revealed_facts": resolution.get("revealed_facts", [legacy_observation] if legacy_observation else []),
        "hard_constraints": resolution.get("hard_constraints", []),
    }


def _tokens(text):
    tokens = set()
    for word in _TOKEN.findall(text.lower()):
        if word.isascii():
            tokens.add(word)
        else:
            for size in (2, 3):
                tokens.update(word[index:index + size] for index in range(len(word) - size + 1))
    return tokens - _STOP


def _ic_turns(context):
    return [turn for turn in context.get("history", [])
            if turn.get("mode") == "ic" and turn.get("active", True)]


def cast_candidates(state):
    scene = state.get("scene", {})
    characters = [*state.get("party", []), *state.get("npcs", []),
                  *scene.get("prisoners", []), *scene.get("enemies", []), *scene.get("initiative", [])]
    cast = {}
    profile_fields = ("attitude", "location", "description", "appearance", "notes", "voice", "status")
    for actor in characters:
        identifier, name = actor.get("id"), _public_text(actor.get("name"))
        if identifier and name and identifier not in {"dm", next((a.get("id") for a in state.get("party", [])), None)}:
            profile = {field: _clip(value, 500) for field in profile_fields
                       if (value := _public_text(actor.get(field)))}
            profile.update({key: actor[key] for key in ("hp", "max_hp") if type(actor.get(key)) is int})
            if aliases := [alias for old in actor.get("former_names", ()) if (alias := _public_text(old))]:
                profile["former_names"] = aliases
            cast.setdefault(identifier, {
                "id": identifier, "name": name,
                "role": _clip(_public_text(actor.get("role", "")), 110),
            }).update(profile)
    return cast


def _actor_aliases(cast):
    aliases = {}
    for actor in cast.values():
        names = [actor["name"], *actor.get("former_names", ())]
        parts = [part for name in names for part in re.split(r"\s*[&、/]\s*", name)]
        variants = {*names, *parts, *(part.split("·", 1)[0] for part in parts),
                    *(part.split("（", 1)[0] for part in parts)}
        for alias in sorted(variants, key=lambda item: (-len(item), item)):
            if len(alias) >= 2:
                if alias in aliases and aliases[alias] != actor["id"]:
                    aliases[alias] = None
                else:
                    aliases[alias] = actor["id"]
    return {alias: actor for alias, actor in aliases.items() if actor is not None}


def _named_voices(text, aliases):
    for match in _QUOTE.finditer(text):
        before = re.split(r"[。！？\n”]", text[max(0, match.start() - 36):match.start()])[-1]
        after = re.split(r"[。！？\n“]", text[match.end():match.end() + 18])[0]
        for fragment in (before, after):
            matches = [alias for alias in aliases if alias in fragment]
            longest = [alias for alias in matches if not any(alias != other and alias in other for other in matches)]
            if len(longest) == 1:
                alias = longest[0]
                yield aliases[alias], alias, _clip(match[1].replace("\n", " "), 130)
                break


def _transcript(body):
    # A legacy transcript may end in a Markdown separator and a stale status sheet.
    return _public_text(re.split(r"(?m)^\s*---\s*$", body, maxsplit=1)[0])


def _passages(body):
    for paragraph in _transcript(body).split("\n\n"):
        lines = [line.strip() for line in paragraph.splitlines()
                 if line.strip() and not _NON_PUBLIC_LINE.match(line)]
        if not lines:
            continue
        text = _public_text(" ".join(lines))
        if not text:
            continue
        # Split long paragraphs without cutting Chinese sentences in half before retrieval.
        pieces = re.split(r"(?<=[。！？；])(?=[^”’])", text)
        current = ""
        for piece in pieces:
            if current and len(current) + len(piece) > 440:
                yield _clip(current, 440)
                current = ""
            while len(piece) > 440:
                yield _clip(piece[:440], 440)
                piece = piece[440:]
            current += piece
        if current:
            yield current


@lru_cache(maxsize=3)
def _archive_passages(logs):
    passages = []
    for filename, text in logs:
        volume = _ARCHIVE_VOLUME.fullmatch(filename)
        if not volume:
            continue
        headers = list(_ARCHIVE_HEADER.finditer(text))
        ooc_exchange = False
        for index, header in enumerate(headers):
            role = header[2].strip().upper()
            if role != "DM" and not role.startswith("USER"):
                continue
            end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
            passage = text[header.end():end]
            if role.startswith("USER"):
                ooc_exchange = bool(_OOC.match(passage))
            if ooc_exchange:
                continue
            speaker = None if role == "DM" else "player"
            for number, content in enumerate(_passages(passage), 1):
                passages.append((f"log-{volume[1]}:{header[1]}:{number}", volume[1], content, speaker))
    return tuple(passages)


def _history_passages(context):
    for turn in _ic_turns(context):
        turn_id = turn.get("id", turn.get("turn_id"))
        if type(turn_id) is not int:
            continue
        for index, text in enumerate(_passages(turn.get("text", "")), 1):
            yield (f"turn:{turn_id}:player:{index}", None, text, "player")
        for index, bubble in enumerate(turn.get("bubbles", []), 1):
            speaker = bubble.get("speaker_id", "dm")
            if speaker.lower() in {"player", "pc"}:
                continue
            for paragraph_index, text in enumerate(_passages(bubble.get("text", "")), 1):
                yield (f"turn:{turn_id}:{index}:{paragraph_index}", None, text, speaker)


def reference_candidates(state, context, action):
    """Rank passages across the imported vols and the complete active IC branch."""
    archive = _archive_passages(tuple(sorted(context.get("private", {}).get("logs", {}).items())))
    history = list(_history_passages(context))
    query = " ".join([action["text"], *context.get("narration_queries", [])[:4]])
    direct = _tokens(query)
    if not direct:
        return {}
    entries = [*archive, *history]
    tokenized = [(entry, _tokens(entry[2]) & direct) for entry in entries]
    frequency = Counter(token for _, matching in tokenized for token in matching)
    ranked = [(sum((18 if len(token) > 2 else 8) / (frequency[token] ** 0.55)
                   for token in matching), index, entry)
              for index, (entry, matching) in enumerate(tokenized) if matching]
    ranked.sort(reverse=True)
    # A strong lexical match in any imported volume is discoverable, even when
    # common terms cause another volume to dominate the global results.
    selected = []
    covered_volumes = set()
    for score, _, entry in ranked:
        if entry[1] is not None and score >= 1.5 and entry[1] not in covered_volumes:
            selected.append(entry)
            covered_volumes.add(entry[1])
    selected_ids = {entry[0] for entry in selected}
    selected.extend(entry for score, _, entry in ranked[:24] if score >= 1.5 and entry[0] not in selected_ids)

    aliases = _actor_aliases(cast_candidates(state))
    result = {}
    for identifier, _, text, speaker in selected[:20]:
        if speaker == "player":
            voices = []
        elif speaker and speaker != "dm":
            voices = [{"actor_id": speaker, "line": _clip(text, 130)}]
        else:
            voices = [{"actor_id": actor, "speaker_name": name, "line": line}
                      for actor, name, line in list(_named_voices(text, aliases))[:2]]
        result[identifier] = {"text": text, "attribution": speaker or "dm", "voice_quotes": voices}
    return result


def fact_candidates(state):
    scene = state.get("scene", {})
    values = [("evidence", scene.get("evidence", [])), ("quest", state.get("quests", []))]
    return {f"{category}:{index}": _clip(text, 260)
            for category, entries in values for index, entry in enumerate(entries)
            if (text := _public_text(entry))}


def _requested_ids(value, options, limit):
    result = []
    for key in value if isinstance(value, list) else []:
        if isinstance(key, str) and key in options and key not in result:
            result.append(key)
            if len(result) == limit:
                break
    return result


def selection_snapshot(selection, cast, references, facts):
    """Freeze only source-verified selections. Stale or unknown IDs are ignored."""
    selection = selection if isinstance(selection, dict) else {}
    actors = _requested_ids(selection.get("participant_ids"), cast, len(cast))
    episodes = [
        {"source": key, "text": references[key]["text"],
         "attribution": references[key]["attribution"]}
        for key in _requested_ids(selection.get("episode_ids"), references, 4)
    ]
    voices = []
    for key in _requested_ids(selection.get("voice_ids"), references, 5):
        for quote in references[key]["voice_quotes"]:
            identity = (quote["actor_id"], quote.get("speaker_name"))
            if quote["actor_id"] in actors and not any(
                (entry["actor_id"], entry.get("speaker_name")) == identity for entry in voices
            ):
                voices.append({"source": key, **quote})
    return {
        "participant_ids": actors,
        "public_facts": [{"source": key, "text": facts[key]}
                         for key in _requested_ids(selection.get("fact_ids"), facts, 5)],
        "past_episodes": episodes,
        "voice_examples": voices,
    }


def _recent(context):
    result = []
    remaining = 22000
    turns = _ic_turns(context)[-8:]
    for index, turn in enumerate(reversed(turns)):
        bubbles = turn.get("bubbles", [])
        visible = bubbles if len(bubbles) <= 10 else bubbles[:3] + bubbles[-7:]
        # Keep all eight turns represented even when the newest conversation is long.
        budget = remaining - 800 * (len(turns) - index - 1)
        action = _clip(_transcript(turn.get("text", "")), min(1200, budget // 2))
        budget -= len(action)
        projected = []
        for offset, bubble in enumerate(visible):
            limit = min(1200, budget // (len(visible) - offset))
            if text := _clip(_transcript(bubble.get("text", "")), limit):
                projected.append({"speaker_id": bubble.get("speaker_id", "dm"),
                                  "name": _clip(_public_text(bubble.get("name")), 100), "text": text})
                budget -= len(text)
        remaining -= len(action) + sum(len(b["text"]) for b in projected)
        result.append({"id": turn.get("id", turn.get("turn_id")), "action": action, "bubbles": projected})
    return list(reversed(result))


def _archive_rows(rows, fields):
    result = []
    for row in rows:
        public = {key: _clip(text, 600) for key in fields if (text := _public_text(row.get(key)))}
        if fields[0] in public:
            result.append(public)
    return result


def _world_lore(state, context, action):
    books = context.get("private", {}).get("worldbook", {})
    index = books.get("INDEX.md", "").splitlines()
    query = _tokens(" ".join((action["text"], state.get("scene", {}).get("location", ""),
                              state.get("scene", {}).get("description", ""))))
    requested = context.get("worldbook_requested", [])
    candidates = []
    for name, body in books.items():
        if name == "INDEX.md" or _SPOILER.search(name) or re.search(r"DM\s*机密档案", body, re.I):
            continue
        if any(name in line and _SPOILER.search(line) for line in index):
            continue
        public = _public_text(body, worldbook=True)
        score = len(query & _tokens(name + " " + public))
        if public and (name in requested or score):
            priority = requested.index(name) if name in requested else len(requested)
            candidates.append((priority, -score, name, public))
    requested_books = [entry for entry in candidates if entry[2] in requested]
    selected = sorted(requested_books or candidates)[:3]
    documents = {}
    remaining = 6000
    for i, (_, _, name, public) in enumerate(selected):
        limit = remaining // (len(selected) - i)
        paragraphs = public.split("\n\n")
        ranked = sorted(range(len(paragraphs)), key=lambda j: -len(query & _tokens(paragraphs[j])))
        excerpts = {}
        for j in ranked:
            if limit <= 2:
                break
            excerpt = _clip(paragraphs[j], limit)
            excerpts[j] = excerpt
            limit -= len(excerpt) + 2
        documents[name] = "\n\n".join(excerpts[j] for j in sorted(excerpts))
        remaining -= len(documents[name])
    return {"documents": documents, "world": _archive_rows(state.get("world", []), ("title", "text")),
            "factions": _archive_rows(state.get("factions", []), ("name", "attitude", "description"))}


def _voice_traits(private, participants, cast):
    """Project only explicitly marked characterization/address details for this cast."""
    lines = _public_text(private.get("documents", {}).get("companions", "")).splitlines()
    relevant = {key: [] for key in participants}
    aliases = {name: actor for name, actor in _actor_aliases(cast).items() if actor in relevant}
    current = None
    for line in lines:
        names = {actor for name, actor in aliases.items() if name in line}
        if line.startswith("### "):
            current = next(iter(names)) if len(names) == 1 else None
        if current and "**外貌与性格**：" in line and _public_text(line):
            traits = line.split("**外貌与性格**：", 1)[1].replace("**", "")
            relevant[current].append(_clip(traits, 160))
        elif len(names) == 1 and _public_text(line):
            address = re.search(r"(?:常|日常)?称呼?主角为(?:\*\*)?[“「]([^”」]{1,40})", line)
            if address:
                relevant[next(iter(names))].append("称呼主角为" + address[1])
    return {actor: "；".join(traits[:2]) for actor, traits in relevant.items() if traits}


def narration_bundle(state, context, action, resolution):
    private = context.get("private", {})
    roleplay = re.search(r"^## 二、[^\n]*\n(.*?)(?=^## 三、|\Z)", private.get("roleplay", ""), re.M | re.S)
    cast = cast_candidates(state)
    recent = _recent(context)
    selection = resolution.get("narration_context") or {}
    current = state.get("scene", {})
    participants = list(selection.get("participant_ids", []))
    scene_text = " ".join((action["text"], current.get("description", "")))
    participants.extend(actor for name, actor in _actor_aliases(cast).items() if name in scene_text)
    participants.extend(actor for actor, profile in cast.items()
                        if profile.get("location") and profile["location"] == current.get("location"))
    participants.extend(member["id"] for group in ("prisoners", "enemies") for member in current.get(group, [])
                        if "id" in member)
    if not selection.get("participant_ids"):
        participants.extend(b["speaker_id"] for turn in reversed(recent) for b in turn["bubbles"])
    participants = list(dict.fromkeys(actor for actor in participants if actor in cast))
    traits = _voice_traits(private, participants, cast)
    scene = {key: _clip(_public_text(current.get(key)), 1200 if key == "description" else 130)
             for key in ("location", "time", "weather", "description") if key in current}
    if type(current.get("in_combat")) is bool:
        scene["in_combat"] = current["in_combat"]
    return {
        "director_mode": context.get("director_mode", "smooth"),
        "active_quests": [_clip(text, 600) for item in state.get("quests", []) if (text := _public_text(item))],
        "active_clues": _archive_rows(state.get("clues", [])[:12], ("title", "text")),
        "campaign_memory": [_clip(text, 416) for note in context.get("memory", [])[-12:]
                            if (text := _public_text(note))],
        "campaign_summary": _clip(_public_text(private.get("summary")), 5000),
        "world_lore": _world_lore(state, context, action),
        "scene": scene,
        "action": action["text"],
        "ruling": ruling_boundaries(resolution),
        "dice": [{"label": _clip(item.get("label", ""), 120), "total": item.get("total")}
                 for item in resolution.get("rolls", [])],
        "recent_ic_turns": recent,
        "participant_profiles": [dict(cast[key], **({"voice": traits[key]} if key in traits else {}))
                                 for key in participants],
        "public_facts": selection.get("public_facts", [])[:5],
        "past_episodes": selection.get("past_episodes", [])[:4],
        "voice_examples": selection.get("voice_examples", [])[:5],
        "roleplay": _clip(_public_text(roleplay[1]), 2200) if roleplay else "",
        "style": _clip(_public_text(private.get("presets", {}).get(context.get("preset"))), 1600),
    }
