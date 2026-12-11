import json
from copy import deepcopy

import pytest

from server.character_identity import normalize_snapshot
from server.engine import merge_soft_state
from server.library import Library, character
from server.mechanics import apply_mechanics
from server.maps import campaign_pin, local_cast
from server.narration_context import _actor_aliases, cast_candidates
from server.store import Store


OLD = "疤面壮汉"
NAME = "莫特洛克·范瑟姆"
ROLE = NAME + "，萨拉姆拉·范瑟姆公爵幼子"


def campaign():
    return {"campaign_id": "greyport", "scene": {"location": "灰港"}, "quests": [],
            "party": [{"id": "hero", "name": "主角"}], "npcs": [{"id": "scar", "name": OLD}]}


def archive(state, group, quote, *, speaker="dm", text=None, library=None, **fields):
    bubble = {"speaker_id": speaker, "name": OLD if speaker == "scar" else "旁白",
              "text": quote if text is None else text}
    merge_soft_state(state, {group: [{"id": "scar", "name": NAME, "public_quote": quote, **fields}]},
                     [bubble], library=library)


@pytest.mark.parametrize(("code", "label"), [
    ("bard", "吟游诗人"), ("fighter", "战士"), ("wizard", "法师"), ("cleric", "牧师"),
    ("druid", "德鲁伊"), ("paladin", "圣武士"), ("barbarian", "野蛮人"), ("monk", "武僧"),
    ("ranger", "游侠"), ("rogue", "游荡者"), ("sorcerer", "术士"), ("warlock", "邪术师"),
    ("artificer", "奇械师"),
])
def test_character_class_display(code, label):
    for key in ("class", "class_id", "role"):
        row = character({"name": "测试角色", key: "  " + code.upper() + "  "})
        assert row["role"] == label
        if key != "role":
            assert row["class_id"] == code


def test_library_import_storage_index_and_legacy_read(tmp_path):
    library = Library(tmp_path)
    row = library.preview("characters", {"filename": "mage.md", "text": "# 林舟\nClass & Level: Wizard 3"})
    assert (row["role"], row["class_id"], row["level"]) == ("法师", "wizard", 3)
    library.create("characters", row)
    path = library.path("characters", row["id"])
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["role"] == "法师"
    saved["role"] = "wizard"
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert next(c for c in library.index()["characters"] if c["id"] == row["id"])["role"] == "法师"
    assert library.add_character(campaign(), library.get("characters", row["id"]))["role"] == "法师"
    title = "圣武士 · 上城贵族护院女骑士"
    assert library.create("characters", {"name": "护院", "class": "paladin", "role": title})["role"] == title
    assert character({"name": "学者", "role": "wizard of the coast"})["role"] == "wizard of the coast"


@pytest.mark.parametrize("group", ["npcs", "party_updates", "scene_only"])
def test_public_reveal_syncs_encounter_map_and_history_aliases(group):
    state = campaign()
    profile = state["npcs"][0]
    profile.update(accompanying=False, location="灰港", hp=6)
    if group == "party_updates":
        state["party"].append(state["npcs"].pop())
    elif group == "scene_only":
        state["npcs"].clear()
    for roster in ("initiative", "enemies", "prisoners"):
        state["scene"][roster] = [{"id": "scar", "name": OLD, "hp": 6}]
    pin = campaign_pin(state)
    state["map"] = {"roster_pin": pin["id"], "local_tokens": {pin["id"]: {"scar": {
        "name": OLD, "x": 40, "y": 42, "label": "门边", "faction": "neutral"}}}}
    archive(state, "npcs" if group == "scene_only" else group, OLD + "的真名是" + NAME + "。")
    profile = next(a for a in state["party"] + state["npcs"] if a["id"] == "scar")
    assert profile["name"] == NAME and profile["former_names"] == [OLD]
    if group == "party_updates":
        assert (profile["accompanying"], profile["location"], profile["hp"]) == (False, "灰港", 6)
    for roster in ("initiative", "enemies", "prisoners"):
        assert state["scene"][roster] == [{"id": "scar", "name": NAME, "hp": 6}]
    assert state["map"]["local_tokens"][pin["id"]]["scar"]["name"] == NAME
    assert _actor_aliases(cast_candidates(state))[OLD] == "scar"
    # A map patch generated against the pre-turn name can still position the renamed actor.
    merge_soft_state(state, {"map_positions": [{"id": "scar", "name": OLD, "label": "石台", "faction": "ally"}]}, [])
    token = next(t for t in local_cast(state, pin, schematic=True) if t["id"] == "scar")
    assert (token["name"], token["label"], token["x"], token["y"]) == (NAME, "石台", 40, 42)


@pytest.mark.parametrize(("speaker", "quote", "text"), [
    ("scar", "我加入队伍。", None),
    ("scar", "我叫" + NAME, "我只说过我愿意同行。"),
    ("other", "我叫" + NAME, None),
    ("scar", "去找" + NAME + "。", None),
    ("scar", "我是" + NAME + "的侍卫。", None),
    ("dm", OLD + "见到了" + NAME + "。", None),
    ("dm", OLD + "就是" + NAME, "传闻" + OLD + "就是" + NAME + "。"),
])
def test_no_rename_from_unattributed_private_or_uncertain_name(speaker, quote, text):
    for group in ("npcs", "party_updates", "party_joins"):
        state = campaign()
        if group == "party_updates":
            state["party"].append(state["npcs"].pop())
        before = deepcopy(state)
        archive(state, group, quote, text=text, speaker=speaker, role=ROLE, description=ROLE,
                accompanying=True, status="同行")
        assert state == before


def test_reveal_preserves_distinct_people_and_former_speaker_id():
    state = campaign()
    state["npcs"].append({"id": "other", "name": NAME})
    archive(state, "npcs", "我叫" + NAME + "。", speaker="scar")
    assert state["npcs"][0]["name"] == OLD
    state["npcs"][1]["name"] = OLD
    archive(state, "npcs", OLD + "的真名是" + NAME + "。")
    assert state["npcs"][0]["name"] == OLD
    actor = state["npcs"].pop(0)
    actor.update(id="companion", former_ids=["scar"])
    state["party"].append(actor)
    archive(state, "party_updates", "我叫" + NAME + "。", speaker="scar")
    assert actor["name"] == NAME
    assert state["npcs"][0]["name"] == OLD
    assert OLD not in _actor_aliases(cast_candidates(state))


@pytest.mark.parametrize("source", ["none", "library", "template"])
def test_join_and_reveal_in_one_turn(tmp_path, source):
    state = campaign()
    state["npcs"][0]["role"] = "wizard"
    state["scene"]["initiative"] = [{"id": "scar", "name": OLD, "initiative": 15}]
    library = Library(tmp_path) if source != "none" else None
    if source == "template":
        library.create("characters", {"id": "mortlock", "name": NAME, "class": "wizard"})
    archive(state, "party_joins", "我叫" + NAME + "，我愿意加入你们。", speaker="scar", library=library)
    actor = state["party"][1]
    assert state["npcs"] == [] and len(state["party"]) == 2
    assert (actor["name"], actor["role"], actor["former_names"]) == (NAME, "法师", [OLD])
    assert state["scene"]["initiative"] == [{"id": actor["id"], "name": NAME, "initiative": 15}]
    if source == "template":
        assert actor["former_ids"] == ["scar"]


@pytest.mark.parametrize("group", ["npcs", "party_joins"])
def test_map_only_actor_requires_public_identification(group):
    state = campaign()
    state["npcs"].clear()
    key = campaign_pin(state)["id"]
    state["map"] = {"roster_pin": key, "local_tokens": {key: {"scar": {"name": OLD, "x": 40, "y": 50}}}}
    archive(state, group, "我和你们同行。", speaker="scar")
    assert state["npcs"] == [] and len(state["party"]) == 1
    archive(state, group, OLD + "的真名是" + NAME + "，他随队同行。")
    actor = (state["npcs"] or state["party"])[-1]
    assert (actor["id"], actor["name"], actor["former_names"]) == ("scar", NAME, [OLD])
    assert state["map"]["local_tokens"][key]["scar"] == {"name": NAME, "x": 40, "y": 50}


def test_template_cannot_reveal_private_name_by_matching_id(tmp_path):
    state = campaign()
    library = Library(tmp_path)
    library.create("characters", {"id": "scar", "name": NAME, "class": "paladin"})
    archive(state, "party_joins", "我和你们同行。", name=OLD, speaker="scar", library=library)
    assert (state["party"][1]["name"], state["party"][1]["role"]) == (OLD, "圣武士")
    assert NAME not in state["party"][1].get("former_names", [])


def test_legacy_snapshots_read_compatibility_without_rewriting_history(tmp_path):
    before = campaign()
    after = deepcopy(before)
    actor = after["npcs"].pop()
    actor["role"] = ROLE
    after["party"].extend([actor, {"id": "mage", "name": "学者", "role": "wizard"}])
    after["scene"]["initiative"] = [{"id": "scar", "name": OLD}]
    payload = json.dumps({"id": 1, "pre_state": before, "post_state": after})
    with_store = Store(tmp_path / "campaign.sqlite3", before)
    try:
        with with_store.db:
            with_store.db.execute("INSERT INTO turns(id,request_id,active,record) VALUES (1,'legacy',1,?)", (payload,))
            with_store.db.execute("INSERT INTO pending VALUES (1,?)", (json.dumps({"pre_state": after}),))
        for state in (with_store.state(), with_store.latest()["post_state"], with_store.pending()["pre_state"]):
            assert [a["name"] for a in state["party"][1:]] == [NAME, "学者"]
            assert state["party"][2]["role"] == "法师"
            assert state["scene"]["initiative"][0]["name"] == NAME
        assert with_store.db.execute("SELECT record FROM turns").fetchone()[0] == payload
        assert with_store.latest()["pre_state"]["npcs"][0]["name"] == OLD
        with_store.rewind(0)
        assert with_store.state() == before
    finally:
        with_store.close()


def test_mechanical_roster_cannot_rename_a_known_actor_before_public_reconciliation():
    state = campaign()
    state["scene"]["enemies"] = [{"id": "scar", "name": OLD, "hp": 12}]
    ruled = apply_mechanics(state, {"changes": [
        {"path": ["scene", "enemies"], "value": [{"id": "scar", "name": NAME, "hp": 6}]}
    ]}, replay_saved=True)
    assert ruled["scene"]["enemies"] == [{"id": "scar", "name": OLD, "hp": 6}]
    archive(ruled, "npcs", "我叫" + NAME + "。", speaker="scar")
    assert ruled["scene"]["enemies"] == [{"id": "scar", "name": NAME, "hp": 6}]


def test_current_records_do_not_infer_rename_from_unverified_profile_text(tmp_path):
    state = campaign()
    store = Store(tmp_path / "campaign.sqlite3", state)
    try:
        job = {"request_id": "first", "regenerate": False, "pre_state": state}
        store.begin(job)
        after = deepcopy(state)
        after["npcs"][0]["role"] = ROLE
        store.finish({"id": job["id"], "pre_state": state, "post_state": after})
        assert store.state()["npcs"][0]["name"] == OLD
        assert store.latest()["post_state"]["npcs"][0]["name"] == OLD
    finally:
        store.close()


def test_legacy_mentions_and_private_profiles_do_not_reveal_names():
    for fields in ({"role": "效忠于" + NAME}, {"role": "圣武士·护院"}, {"description": "他的兄长名叫" + NAME + "。"},
                   {"role": ROLE, "hidden": True}, {"role": ROLE, "public": False},
                   {"description": "真名可能是" + NAME}, {"role": "真名：未知"}):
        state = campaign()
        state["npcs"][0].update(fields)
        assert normalize_snapshot(state)["npcs"][0]["name"] == OLD
    state = campaign()
    state["npcs"][0]["description"] = OLD + "的本名是" + NAME + "。"
    assert normalize_snapshot(state)["npcs"][0]["name"] == NAME
    assert normalize_snapshot(state)["npcs"][0]["former_names"] == [OLD]

