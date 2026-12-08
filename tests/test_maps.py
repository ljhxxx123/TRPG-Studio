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
from server.maps import build_map_view, resolve_location_key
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
            "scene": {"location": "码头区 · 潮尺浮桥", "description": "铁匠在桥上等候。",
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
        row = dict(id="away", name="杜尔南", faction="ally", x=41, y=55, label="桥头", hp=100)
        merge_soft_state(self.state, {"map_positions": [row, {**row, "x": True}, {**row, "y": 91},
                         {**row, "name": "冒名"}, {**row, "id": "unknown"}, {**row, "faction": "other"}]}, [])
        key = resolve_location_key(self.state["scene"])
        saved = self.state["map"]["local_tokens"][key]
        self.assertEqual(saved, {"away": dict(x=41, y=55, label="桥头", faction="ally")})
        actor = next(t for t in self.view()["local"]["tokens"] if t["id"] == "away")
        self.assertEqual((actor["x"], actor["y"], actor["label"]), (41, 55, "桥头"))
        saved["away"].update(x=-15, y=200)
        actor = next(t for t in self.view()["local"]["tokens"] if t["id"] == "away")
        self.assertEqual((actor["x"], actor["y"]), (10, 90))
        merge_soft_state(self.state, {"map_positions": [{**row, "label": "已离场"}]}, [])
        self.assertNotIn("away", [t["id"] for t in self.view()["local"]["tokens"]])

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
        merge_soft_state(self.state, {"map_positions": [
            dict(id="luten", name="露弦", faction="self", label="旧桥头", x=10, y=90),
        ]}, [])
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

            merge_soft_state(self.state, {"map_positions": [
                dict(id="luten", name="露弦", faction="self", label="长艇旁"),
            ]}, [])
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
