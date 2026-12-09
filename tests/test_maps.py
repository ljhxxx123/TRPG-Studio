import asyncio
import io
import json
import math
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image

from server.engine import merge_soft_state
from server.maps import build_map_view, campaign_pin, local_cast, resolve_location_key
from server.mechanics import MechanicsOutputError, apply_mechanics, mechanics_contract
from server.media import MediaManager


class MapTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / "source"
        self.enterContext(patch("server.media.SOURCE_DIR", self.source))
        self.events = AsyncMock()
        self.media = MediaManager(self.events)
        self.media.root = root / "assets"
        self.media.enabled = True
        self.state = {
            "scene": {"location": "码头区 · 潮尺浮桥", "description": "铁匠在桥上等候。", "weather": "海面薄雾",
                      "prisoners": [{"id": "boss", "name": "俘虏", "hp": 0, "max_hp": 10}],
                      "enemies": [{"id": "foe", "name": "伏兵", "hp": 6}]},
            "party": [{"id": "luten", "name": "露弦"}, {"id": "tarka", "name": "塔珂"},
                      {"id": "fenwick", "name": "斐梧", "location": "潮汐档案馆"},
                      {"id": "ferrier", "name": "驳船手", "location": "潮尺浮桥"},
                      {"id": "dispatcher", "name": "调度员", "location": "蜗牛街货栈"},
                      {"id": "clerk", "name": "抄表员", "location": "潮汐档案馆"}],
            "npcs": [{"id": "smith", "name": "铁匠", "attitude": "合作"},
                     {"id": "boss", "name": "走私头目", "attitude": "敌对", "hp": 10},
                     {"id": "guard", "name": "警卫", "location": "潮尺浮桥", "attitude": "警惕"},
                     {"id": "away", "name": "杜尔南", "location": "呵欠门酒馆"}],
            "quests": [], "clues": [], "world": [],
        }

    def view(self):
        return build_map_view(self.state, self.media)

    def test_legacy_presence_factions_and_repeatable_spacing(self):
        original = deepcopy(self.state)
        local = self.view()["local"]
        by_id = {t["id"]: t for t in local["tokens"]}
        self.assertEqual({k: t["faction"] for k, t in by_id.items()},
                         dict(luten="self", tarka="self", smith="ally", ferrier="self", boss="neutral",
                              guard="neutral", foe="enemy"))
        self.assertTrue(by_id["boss"]["captive"])
        self.assertEqual((by_id["boss"]["hp"], by_id["boss"]["name"]), (0, "走私头目"))
        self.assertEqual(self.state, original)
        self.assertEqual(local, self.view()["local"])
        points = [(t["x"], t["y"]) for t in local["tokens"]]
        self.assertGreaterEqual(min(math.dist(p, q) for i, p in enumerate(points) for q in points[i+1:]), 16)
        self.state["scene"]["enemies"].append({"id": "boss", "name": "头目", "hp": 2})
        boss, = [t for t in self.view()["local"]["tokens"] if t["id"] == "boss"]
        self.assertEqual((boss["faction"], boss["captive"], boss["hp"]), ("enemy", False, 2))
        for location, expected, absent in (("潮汐档案馆", "clerk", "ferrier"), ("蜗牛街货栈", "dispatcher", "clerk")):
            self.state["scene"]["location"] = location
            ids = {t["id"] for t in self.view()["local"]["tokens"]}
            self.assertIn(expected, ids)
            self.assertNotIn(absent, ids)

    def test_companion_view_uses_current_assignment_and_preserves_profiles(self):
        member = self.state["party"][1]
        local = self.state["scene"]["location"]
        for campaign in (None, "imported"):
            self.state["campaign_id"] = campaign
            for fields in ({"status": "留守货栈"}, {"status": "已离队"}, {"status": "分头行动"},
                           {"status": "独自前往营地"}, {"status": "已离开"}, {"status": "在别处看押俘虏"},
                           {"status": "位于异地货栈", "accompanying": True},
                           {"location": "异地货栈", "accompanying": True}, {"accompanying": False},
                           {"accompanying": True, "location": local, "status": "驻守此地"}):
                with self.subTest(campaign=campaign, fields=fields):
                    state = deepcopy(self.state)
                    state["party"][1].update(fields)
                    original = deepcopy(state)
                    sheet = build_map_view(state, self.media)["local"]
                    self.assertNotIn(member["id"], sheet["accompanying_ids"])
                    self.assertEqual(state, original)
                    self.assertIn(member["name"], [actor["name"] for actor in state["party"]])
                    if fields.get("location") == local:
                        self.assertIn(member["id"], [actor["id"] for actor in sheet["tokens"]])

    def test_confirmed_reunion_overrides_previous_roster_and_departure_marker(self):
        member = self.state["party"][1]
        key = campaign_pin(self.state)["id"]
        self.state["map"] = {"roster_pin": key, "local_tokens": {key: {}}}
        self.assertNotIn(member["id"], self.view()["local"]["accompanying_ids"])
        member.update(accompanying=False, location="值守处", status="留守")
        quote = member["name"] + "已归队。"
        update = dict(id=member["id"], accompanying=True, location="", status="随队", public_quote=quote)
        merge_soft_state(self.state, {"party_updates": [update]}, [])
        self.assertFalse(member["accompanying"])
        merge_soft_state(self.state, {"party_updates": [update]}, [{"speaker_id": "dm", "text": quote}])
        for roster in ({}, {member["id"]: {"label": "已离场"}}):
            self.state["map"]["local_tokens"][key] = roster
            sheet = self.view()["local"]
            self.assertEqual(sheet["accompanying_ids"], [member["id"]])
            self.assertIn(member["id"], [actor["id"] for actor in sheet["tokens"]])

    def test_companion_mechanics_types_and_contract(self):
        contract = mechanics_contract(self.state)["path_forms"]["party[index].field"]
        self.assertIn("accompanying", contract["boolean_fields"])
        self.assertIn("location", contract["text_fields"])
        for field, valid, invalid in (("accompanying", [True, False], [0, 1, "false", None]),
                                      ("location", ["货栈", ""], [True, 1, [], None])):
            path = ["party", 1, field]
            for value in valid:
                state = apply_mechanics(self.state, {"changes": [{"path": path, "value": value}]})
                self.assertEqual(state["party"][1][field], value)
            for value in invalid:
                with self.subTest(field=field, value=value), self.assertRaises(MechanicsOutputError) as error:
                    apply_mechanics(self.state, {"changes": [{"path": path, "value": value}]})
                self.assertEqual(error.exception.diagnostics[0]["code"], "wrong_type")

    def test_unlocked_pins_use_only_public_fields(self):
        self.state.update(private={"summary": "白石铸钟坊内有金库"}, quests=["拜访书龙书店"],
                          world=[{"text": "黑杖塔", "hidden": True}, {"gm_notes": "偏斜龙酒馆"}])
        self.state["npcs"].append({"id": "secret", "name": "伏探", "public": False, "location": "绿鳞香料铺"})
        world = self.view()["world"]
        self.assertEqual(len(world["pins"]), 11)
        names = {p["name"] for p in world["pins"]}
        self.assertIn("书龙书店", names)
        self.assertFalse(names & {"白石铸钟坊", "黑杖塔", "偏斜龙酒馆", "绿鳞香料铺"})
        tavern = next(p for p in world["pins"] if p["name"] == "呵欠门酒馆")
        self.assertEqual(tavern["npc_names"], ["杜尔南"])
        self.state["clues"] = [{"title": "白石铸钟坊", "text": "已获准拜访。"}]
        self.assertIn("白石铸钟坊", [p["name"] for p in self.view()["world"]["pins"]])

    def test_aliases_and_dynamic_city_location(self):
        for alias, key in (("贡德神殿", "sea_ward_house_of_inspired_hands"), ("奇迹之屋", "sea_ward_house_of_inspired_hands"),
                           ("盐船泊位", "dock_ward_pier_four"), ("客渡泊位", "dock_ward_pier_four"),
                           ("白石铸钟坊", "sea_ward_bell_foundry")):
            self.assertEqual(resolve_location_key({"location": alias}), key)
        self.assertEqual(resolve_location_key({"visual_key": "dock_ward_tide_gauge_dawn"}), "dock_ward_tide_gauge")
        self.state["scene"]["location"] = "海滨区 · 蓝贝壳画廊"
        self.state["scene"]["visual_key"] = "dock_ward_tide_gauge_dawn"
        self.state["npcs"].append(dict(id="painter", name="画师", location="蓝贝壳画廊"))
        view = self.view()
        world, local = view["world"], view["local"]
        current, = [p for p in world["pins"] if p["current"]]
        self.assertRegex(local["map_key"], r"^[a-z0-9_-]{1,100}$")
        self.assertEqual((world["party_pin_id"], world["party_x"], world["party_y"]),
                         (local["map_key"], current["x"], current["y"]))
        self.assertEqual(local["ward"], "海滨区")
        self.assertLess(current["x"], 40)
        self.assertIn("painter", [t["id"] for t in local["tokens"]])

    def test_merge_valid_positions_only_and_departures(self):
        row = dict(id="smith", name="铁匠", faction="ally", x=41, y=55, label="桥头", hp=100)
        merge_soft_state(self.state, {"map_positions": [row, {**row, "x": True}, {**row, "y": 91},
                         {**row, "name": "冒名"}, {**row, "id": "unknown"}, {**row, "faction": "other"}]}, [])
        key = campaign_pin(self.state)["id"]
        saved = self.state["map"]["local_tokens"][key]
        self.assertEqual(saved, {"smith": dict(x=41, y=55, label="桥头", faction="ally")})
        actor = next(t for t in self.view()["local"]["tokens"] if t["id"] == "smith")
        self.assertEqual((actor["x"], actor["y"], actor["label"]), (41, 55, "桥头"))
        saved["smith"].update(x=-15, y=200)
        actor = next(t for t in self.view()["local"]["tokens"] if t["id"] == "smith")
        self.assertEqual((actor["x"], actor["y"]), (10, 90))
        merge_soft_state(self.state, {"map_positions": [{**row, "label": "已离场"}]}, [])
        self.assertNotIn("smith", [t["id"] for t in self.view()["local"]["tokens"]])

    def test_location_and_party_assignment_override_old_markers(self):
        member = self.state["party"][1]
        pin = campaign_pin(self.state)
        old = dict(x=25, y=35, label="桥头", faction="ally")
        self.state["map"] = {"local_tokens": {pin["id"]: {"smith": old, member["id"]: old}}}
        self.assertTrue({"smith", member["id"]} <= {t["id"] for t in local_cast(self.state, pin)})
        self.state["npcs"][0]["location"] = "呵欠门酒馆"
        for fields in ({"status": "留守营地"}, {"status": "离队"}, {"location": "呵欠门酒馆"}):
            with self.subTest(fields=fields):
                member.update(fields)
                ids = {t["id"] for t in self.view()["local"]["tokens"]}
                self.assertTrue({"smith", member["id"]}.isdisjoint(ids))
                member.pop(next(iter(fields)))

        # Imported campaigns use their own pin names and the same absence checks.
        self.state["campaign_id"] = "test-campaign"
        member["status"] = "离队"
        pin = campaign_pin(self.state)
        self.state["map"]["local_tokens"][pin["id"]] = {member["id"]: old}
        self.assertNotIn(member["id"], {t["id"] for t in local_cast(self.state, pin)})

    def test_reconcile_confirms_a_returning_npc_without_location_or_prose(self):
        smith = self.state["npcs"][0]
        self.state["scene"]["description"] = ""
        pin = campaign_pin(self.state)
        self.state["map"] = {"local_tokens": {pin["id"]: {"smith": {"label": "已离场"}}}}
        row = dict(id=smith["id"], name=smith["name"], faction="ally", label="")
        merge_soft_state(self.state, {"map_positions": [row]}, [])
        token, = local_cast(self.state, pin)
        self.assertEqual((token["id"], token["label"]), ("smith", ""))
        merge_soft_state(self.state, {"map_positions": []}, [])
        self.assertEqual(local_cast(self.state, pin), [])

    def test_removed_encounter_actors_do_not_survive_as_saved_npcs(self):
        self.state["npcs"].append({"id": "foe", "name": "伏兵"})
        pin = campaign_pin(self.state)
        roster = local_cast(self.state, pin)
        merge_soft_state(self.state, {"map_positions": roster}, [])
        self.assertTrue({"boss", "foe"} <= {t["id"] for t in self.view()["local"]["tokens"]})
        self.state["scene"].update(prisoners=[], enemies=[])
        self.assertTrue({"boss", "foe"}.isdisjoint(t["id"] for t in self.view()["local"]["tokens"]))
        self.state["npcs"][-1]["location"] = pin["name"]
        self.assertIn("foe", {t["id"] for t in local_cast(self.state, pin)})

    def test_complete_roster_prunes_only_this_pin_and_preserves_markers(self):
        pin = campaign_pin(self.state)
        roster = local_cast(self.state, pin)
        for row in roster:
            row.update(x=41, y=55, label="桥头")
        merge_soft_state(self.state, {"map_positions": roster}, [])
        pins = self.state["map"]["local_tokens"]
        pins["other"] = {"visitor": {"x": 10, "y": 10}}
        self.state["npcs"][2]["location"] = "呵欠门酒馆"
        self.state["scene"].update(prisoners=[], enemies=[])
        # The smith is omitted despite still being mentioned in old scene prose.
        keep = self.state["party"][1]
        rows = [dict(id=keep["id"], name=keep["name"], label="", faction="self"),
                dict(id="guard", name="警卫", label="桥头", faction="neutral")]
        merge_soft_state(self.state, {"map_positions": rows}, [])
        self.assertEqual(pins[pin["id"]], {keep["id"]: dict(x=41, y=55, label="桥头", faction="self")})
        token, = self.view()["local"]["tokens"]
        self.assertEqual((token["id"], token["x"], token["y"]), (keep["id"], 41, 55))
        merge_soft_state(self.state, {}, [])
        self.assertIn(keep["id"], pins[pin["id"]])
        merge_soft_state(self.state, {"map_positions": []}, [])
        self.assertEqual(pins, {pin["id"]: {}, "other": {"visitor": {"x": 10, "y": 10}}})
        self.assertEqual(self.view()["local"]["tokens"], [])

    async def test_bundled_cache_force_override_and_event(self):
        source = self.source / "maps" / "world_waterdeep.svg"
        source.parent.mkdir(parents=True)
        source.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        local = resolve_location_key(self.state["scene"])
        cache = self.media.root / "maps" / "generated"
        cache.mkdir(parents=True)
        (cache / "world_waterdeep.jpg").write_bytes(b"cached")
        url, provenance = self.media.map_asset("world_waterdeep")
        self.assertEqual(provenance, "bundled")
        self.assertIn("/bundled/world_waterdeep.svg?", url)
        self.assertEqual(self.media.map_asset("../secrets"), (None, "placeholder"))
        png = io.BytesIO()
        Image.new("RGB", (36, 24)).save(png, "PNG")
        with patch.object(self.media, "_generate_codex", new=AsyncMock(return_value=png.getvalue())) as cli:
            await asyncio.gather(*(self.media.ensure(self.state, []) for _ in range(3)))
            self.assertEqual(cli.await_count, 1)
            self.assertEqual(self.events.await_count, 1)
            event = self.events.await_args.args[0]
            self.assertEqual(event, dict(type="map_ready", map_kind="local", map_key=local,
                                         url=self.media.map_asset(local)[0], source="generated"))
            self.assertTrue((cache / f"{local}.png").is_file())
            await self.media.ensure(self.state, [])
            self.assertEqual(cli.await_count, 1)
            await self.media.ensure(self.state, [], force_map_kind="world", custom_hint="铜版蚀刻")
            self.assertIn("铜版蚀刻", cli.await_args.args[1])
            self.assertEqual(self.media.map_asset("world_waterdeep")[1], "generated")
            self.assertEqual(self.events.await_args.args[0]["map_kind"], "world")
            await self.media.ensure(self.state, [])
            self.assertEqual(cli.await_count, 2)
        self.assertEqual(source.read_bytes(), (self.media.root / "maps" / "bundled" / source.name).read_bytes())

    async def test_failed_manual_codex_map_keeps_bundled(self):
        self.media.provider = "codex"
        bundled = self.media.root / "maps" / "bundled" / "world_waterdeep.webp"
        bundled.parent.mkdir(parents=True)
        bundled.write_bytes(b"original")
        with patch.object(self.media, "_generate_codex", new=AsyncMock(side_effect=RuntimeError("test"))) as codex:
            await self.media.ensure(self.state, [], force_map_kind="world")
            self.assertIs(codex.await_args.args[0], False)
        self.assertEqual(self.media.map_asset("world_waterdeep")[1], "bundled")
        self.assertEqual(self.events.await_args.args[0]["status"], "failed")

    async def test_local_bundle_wins_over_import_and_generated_jpg(self):
        key = "world_waterdeep"
        for folder, extension in ((self.source / "maps", "png"), (self.media.root / "maps/bundled", "webp"),
                                  (self.media.root / "maps/generated", "jpg")):
            folder.mkdir(parents=True)
            (folder / f"{key}.{extension}").write_bytes(b"fixture")
        url, source = self.media.map_asset(key)
        self.assertEqual(source, "bundled")
        self.assertIn(f"{key}.webp?", url)
        self.assertFalse((self.media.root / "maps/bundled" / f"{key}.png").exists())
        generated_only = self.media.root / "maps/generated/dock_ward_tide_gauge.jpg"
        generated_only.write_bytes(b"fixture")
        with patch.object(self.media, "_generate", new=AsyncMock()) as generate:
            await self.media.ensure(self.state, [])
            generate.assert_not_awaited()
        self.assertEqual(self.view()["local"]["source"], "generated")

    async def test_manual_prompt_queued_during_automatic_generation(self):
        started, release = asyncio.Event(), asyncio.Event()
        prompts = []
        image = io.BytesIO()
        Image.new("RGB", (36, 24)).save(image, "PNG")
        async def generate(avatar, prompt):
            prompts.append(prompt)
            started.set()
            await release.wait()
            return image.getvalue()

        local = self.media.root / "maps/bundled/dock_ward_tide_gauge.webp"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"fixture")
        with patch.object(self.media, "_generate_codex", side_effect=generate):
            automatic = asyncio.create_task(self.media.ensure(self.state, []))
            await asyncio.wait_for(started.wait(), 2)
            manual = asyncio.create_task(self.media.ensure(self.state, [], force_map_kind="world", custom_hint="晨雾"))
            await asyncio.sleep(0)
            release.set()
            await asyncio.wait_for(asyncio.gather(automatic, manual), 3)
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("晨雾", prompts[0])
        self.assertIn("晨雾", prompts[1])
        self.assertTrue((self.media.root / "maps/generated/world_waterdeep.override").is_file())

    async def test_align_cached_images_and_preserve_other_markers_when_an_actor_moves(self):
        local_key = resolve_location_key(self.state["scene"])
        images = self.media.root / "maps" / "generated"
        images.mkdir(parents=True)
        for key in ("world_waterdeep", local_key):
            Image.new("RGB", (36, 24)).save(images / f"{key}.png")
        roster = local_cast(self.state, campaign_pin(self.state))
        next(row for row in roster if row["id"] == self.state["party"][0]["id"]).update(x=10, y=90, label="旧桥头")
        merge_soft_state(self.state, {"map_positions": roster}, [])
        self.assertIsNone(self.view()["world"]["party_x"])
        self.assertTrue(all(t["x"] is None for t in self.view()["local"]["tokens"]))

        async def read_map(prompt, schema, *, image):
            self.assertEqual(image.parent, images)
            request = json.loads(prompt.splitlines()[-1])
            return {"positions": [
                {"id": target["id"], "x": 27 if target.get("position_hint") == "长艇旁" else 42, "y": 35}
                for target in request["targets"]
            ]}

        with patch("server.media.CodexRunner.ask", new=AsyncMock(side_effect=read_map)) as ask:
            await asyncio.gather(*(self.media.align_maps(self.state) for _ in range(2)))
            self.assertEqual(ask.await_count, 2)
            world = self.view()["world"]
            current = next(pin for pin in world["pins"] if pin["current"])
            self.assertEqual((world["party_x"], world["party_y"]), (current["x"], current["y"]))
            self.assertEqual(self.view()["local"]["tokens"][0]["x"], 42)

            roster = local_cast(self.state, campaign_pin(self.state))
            next(row for row in roster if row["id"] == self.state["party"][0]["id"]).update(label="长艇旁")
            merge_soft_state(self.state, {"map_positions": roster}, [])
            tokens = {t["id"]: t for t in self.view()["local"]["tokens"]}
            self.assertIsNone(tokens["luten"]["x"])
            self.assertEqual(tokens["tarka"]["x"], 42)
            await self.media.align_maps(self.state, "local")
            self.assertEqual(ask.await_count, 3)
            request = json.loads(ask.await_args.args[0].splitlines()[-1])
            self.assertEqual([target["id"] for target in request["targets"]], ["luten"])
            self.assertEqual(request["fixed_positions"]["tarka"], [42, 35])
            placed = next(t for t in self.view()["local"]["tokens"] if t["id"] == "luten")
            self.assertEqual((placed["x"], placed["y"]), (27, 35))

            # A redraw retains the map key but gives the visible image a different version.
            old_url = self.view()["local"]["image_url"]
            with patch.object(self.media, "_generate_codex", new=AsyncMock(return_value=(
                    images / f"{local_key}.png").read_bytes())):
                await self.media.ensure(self.state, [], force_map_kind="local")
            self.assertNotEqual(self.view()["local"]["image_url"], old_url)
            self.assertTrue(all(t["x"] is None for t in self.view()["local"]["tokens"]))
            await self.media.align_maps(self.state, "local")
            self.assertFalse(self.view()["local"]["alignment_pending"])
            self.assertEqual(ask.await_count, 4)
