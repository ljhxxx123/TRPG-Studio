import asyncio
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import yaml

from server.agent_config import load_settings, save_settings
from server.media import MAP_LAYOUT_SCHEMA, MediaManager
from server.runners import AgyRunner, CodexRunner, DshRunner, Runner, RunnerError, TemplateRunner, _object, role_runner


class SettingsTests(unittest.TestCase):
    def test_legacy_migration_and_atomic_role_updates(self):
        with TemporaryDirectory() as folder, patch("server.runners._executable", return_value="local-cli"):
            config = Path(folder) / "config.yaml"
            original = {"runners": {"codex": {"model": "installed-model", "args": ["--quiet"]}},
                        "images": {"enabled": False}, "other": {"keep": True}}
            config.write_text(yaml.safe_dump(original), encoding="utf-8")
            settings = load_settings(config)
            self.assertEqual(settings["model_roles"]["decision"]["model"], "installed-model")
            self.assertTrue(all(probe["available"] for probe in settings["probes"].values()))
            custom = {"id": "custom", "name": "Custom", "protocol": "generic_cli",
                      "executable": "my-cli", "timeout": 10, "default_model": "custom-model",
                      "roles": ["decision"], "models": [], "args": [], "args_template": []}
            settings["agents"].append(custom)
            settings["model_roles"]["decision"] = {"agent": "custom", "model": ""}
            saved = save_settings(config, settings)
            self.assertEqual(saved, load_settings(config))
            self.assertEqual(yaml.safe_load(config.read_text(encoding="utf-8"))["other"], {"keep": True})
            runner = Runner("real", settings=saved)
            self.assertIsInstance(runner.codex, TemplateRunner)
            self.assertEqual(runner.codex.config["model"], "custom-model")
            before = config.read_bytes()
            for remove in ("custom", "codex"):
                invalid = deepcopy(saved)
                invalid["agents"] = [agent for agent in invalid["agents"] if agent["id"] != remove]
                with self.subTest(agent=remove), self.assertRaises(ValueError):
                    save_settings(config, invalid)
                self.assertEqual(config.read_bytes(), before)


class CliTransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config_path = Path(self.folder.name) / "config.yaml"
        with patch("server.runners._executable", return_value=sys.executable):
            self.settings = load_settings(self.config_path)

    async def test_codex_stream_consumes_native_items_as_plain_text(self):
        async def events(args, _cwd, text, _timeout):
            self.assertIn("--json", args)
            self.assertIn("read-only", args)
            self.assertNotIn("--output-schema", args)
            self.assertEqual(text, "narrate")
            yield {"type": "item.updated", "item": {"type": "agent_message", "id": "1", "text": "@DM\n"}}
            yield {"type": "item.completed",
                   "item": {"type": "agent_message", "id": "1", "text": "@DM\n夜幕降临。"}}
            yield {"type": "turn.completed"}

        runner = role_runner(self.settings, "decision")
        self.assertIsInstance(runner, CodexRunner)
        with patch("server.runners._executable", return_value=sys.executable), patch("server.runners._events", events):
            self.assertEqual([part async for part in runner.stream("narrate")], ["@DM\n", "夜幕降临。"])

    async def test_agy_map_decision_passes_a_single_read_only_attachment(self):
        image = Path(self.folder.name) / "map.png"
        image.write_bytes(b"test image")
        self.settings["model_roles"]["decision"] = {"agent": "agy", "model": "test-model"}
        value = {"positions": [{"id": "target", "x": 12.5, "y": 40}]}

        async def events(args, cwd, payload, _timeout):
            self.assertIn("--sandbox", args)
            self.assertIn("test-model", args)
            permissions = json.loads(args[args.index("--settings") + 1])["permissions"]
            attachment = Path(cwd) / "map.png"
            self.assertEqual(attachment.read_bytes(), image.read_bytes())
            self.assertEqual(permissions["allow"], [f"read_file({attachment})"])
            self.assertIn("write_file(*)", permissions["deny"])
            message = json.loads(payload)["message"]["content"]
            self.assertIn(str(attachment), message)
            self.assertIn("JSON Schema", message)
            yield {"event": "step_update", "step_update": {"step_type": "tool", "tool_name": "view_file"}}
            yield {"event": "result", "result": {"status": "SUCCESS", "response": json.dumps(value)}}

        manager = MediaManager(AsyncMock(), settings=self.settings)
        self.assertIsInstance(manager.map_decision, AgyRunner)
        with patch("server.runners._executable", return_value=sys.executable), patch("server.runners._events", events):
            result = await manager.map_decision.ask("Locate a pin.", MAP_LAYOUT_SCHEMA, image=image)
        self.assertEqual(result, value)

    async def test_codex_image_uses_binding_model_and_agent_timeout_and_args(self):
        self.settings["model_roles"]["image"] = {"agent": "codex", "model": "image-proxy"}
        agent = next(agent for agent in self.settings["agents"] if agent["id"] == "codex")
        agent.update(timeout=91, args=["--color", "never"])
        manager = MediaManager(AsyncMock(), settings=self.settings)
        thread = "a06a9e28-1de2-4df4-ab32-deedfb4ff98b"
        output = Path(self.folder.name) / "generated_images" / thread
        output.mkdir(parents=True)
        (output / "exec-1.png").write_bytes(b"fixture PNG")

        async def events(args, _cwd, prompt, timeout):
            self.assertEqual(args[1:4], ["exec", "--color", "never"])
            self.assertEqual(args[args.index("-m") + 1], "image-proxy")
            self.assertEqual(args[args.index("--enable") + 1], "image_generation")
            self.assertEqual(timeout, 91)
            self.assertIn("square 1:1", prompt)
            yield {"type": "thread.started", "thread_id": thread}
            yield {"type": "turn.completed"}

        with (patch("server.media.os.getenv", return_value=self.folder.name),
              patch("server.media._executable", return_value=sys.executable),
              patch("server.media._events", events)):
            self.assertEqual(await manager._generate_codex(True, "A portrait"), b"fixture PNG")

    async def test_template_roles_execute_without_shell_and_validate_stdout(self):
        folder = Path(self.folder.name)
        script = folder / "fixture.py"
        script.write_text(
            "import json, os, pathlib, sys, time\n"
            "mode = sys.argv[1]\n"
            "prompt = sys.stdin.buffer.read().decode('utf-8')\n"
            "assert 'TRPG_IMAGE_API_KEY' not in os.environ\n"
            "if mode == 'decision':\n"
            "    model, schema, prompt_file, image = sys.argv[2:]\n"
            "    assert model == 'fixture' and pathlib.Path(image).name == 'input.png'\n"
            "    assert 'summary' in json.loads(pathlib.Path(schema).read_text(encoding='utf-8'))['properties']\n"
            "    assert prompt == pathlib.Path(prompt_file).read_text(encoding='utf-8')\n"
            "    print(json.dumps({'summary': 'ok' if 'valid' in prompt else False}))\n"
            "elif mode == 'story':\n"
            "    print(prompt, end='', flush=True)\n"
            "elif mode == 'image':\n"
            "    pathlib.Path(sys.argv[2]).write_bytes(b'fixture bytes')\n"
            "elif mode == 'wait':\n"
            "    time.sleep(30)\n", encoding="utf-8")
        image = folder / "input.png"
        image.touch()
        config = {"model": "fixture", "executable": sys.executable, "timeout": 2, "args": ["-X", "utf8", str(script)]}
        schema = _object(summary={"type": "string"})
        for protocol in ("dsh", "generic_cli"):
            with self.subTest(protocol=protocol), patch.dict("os.environ", {"TRPG_IMAGE_API_KEY": "hidden"}):
                runner = TemplateRunner(config | {"protocol": protocol, "args_template":
                    ["decision", "{model}", "{schema_path}", "{prompt_file}", "{image_path}"]})
                self.assertEqual(await runner.ask("valid", schema, image=image), {"summary": "ok"})
                with self.assertRaisesRegex(RunnerError, "JSON Schema"):
                    await runner.ask("wrong", schema, image=image)
                runner.config["args_template"] = ["story"]
                self.assertEqual("".join([part async for part in runner.stream("中文剧情。")]), "中文剧情。")
                runner.config["args_template"] = ["image", "{output_path}"]
                self.assertEqual(await runner.image(False, "A map."), b"fixture bytes")
        runner.config.update(timeout=0.1, args_template=["wait"])
        with self.assertRaisesRegex(RunnerError, "超时"):
            await asyncio.wait_for(runner.ask("timeout", schema), timeout=4)

    async def test_dsh_runner_streams_headless_json_with_model_patch_and_dsh_home(self):
        self.settings["model_roles"]["narration"] = {"agent": "dsh", "model": "deepseek-v4-pro"}
        runner = role_runner(self.settings, "narration")
        self.assertIsInstance(runner, DshRunner)
        seen = {}

        async def events(args, cwd, prompt, timeout, *, extra_env=None):
            seen["args"] = args
            seen["extra_env"] = extra_env
            patch_path = Path(args[args.index("--patch") + 1])
            seen["patch"] = yaml.safe_load(patch_path.read_text(encoding="utf-8"))
            self.assertIn("--profile", args)
            self.assertIn("headless", args)
            self.assertIn("--json", args)
            self.assertLess(args.index("--patch"), args.index("--json"))
            self.assertEqual(args[-1], "-")
            self.assertEqual(prompt, "narrate")
            yield {"type": "session", "sessionId": "session-1"}
            yield {"type": "text", "text": "@DM\n"}
            yield {"type": "text", "text": "浓雾弥漫。"}
            yield {"type": "status", "phase": "turn_end", "reason": {"kind": "completed"}}
            yield {"type": "final", "text": "@DM\n浓雾弥漫。"}

        with (patch("server.runners._executable", return_value="C:\\dsh\\bin.js"),
              patch("server.runners._node_executable", return_value="C:\\node\\node.exe"),
              patch("server.runners._dsh_home", return_value="C:\\dsh-home"),
              patch("server.runners._events", events)):
            chunks = [part async for part in runner.stream("narrate")]
        self.assertEqual(chunks, ["@DM\n", "浓雾弥漫。"])
        self.assertEqual(seen["args"][:2], ["C:\\node\\node.exe", "C:\\dsh\\bin.js"])
        self.assertEqual(seen["extra_env"], {"DSH_HOME": "C:\\dsh-home"})
        model_entry = next(item for item in seen["patch"] if item["id"] == "agent-default-model")
        self.assertEqual(model_entry["config"], {"provider": "deepseek-official", "model": "deepseek-v4-pro"})
        self.assertIn({"id": "tool-pwsh", "disabled": True}, seen["patch"])
        self.assertIn({"id": "tool-fs", "disabled": True}, seen["patch"])

    async def test_dsh_runner_surfaces_turn_end_error_message(self):
        self.settings["model_roles"]["decision"] = {"agent": "dsh", "model": "deepseek-flash"}
        runner = role_runner(self.settings, "decision")
        self.assertIsInstance(runner, DshRunner)

        async def events(args, cwd, prompt, timeout, *, extra_env=None):
            yield {"type": "status", "phase": "turn_end", "reason": {
                "kind": "error", "error": {"message": "no API key", "code": "MISSING_CREDENTIAL"},
            }}
            raise RunnerError("CLI 执行失败，请检查登录、模型与配置")

        with (patch("server.runners._executable", return_value=sys.executable),
              patch("server.runners._dsh_home", return_value=None),
              patch("server.runners._events", events)):
            with self.assertRaisesRegex(RunnerError, "DSH 执行失败：no API key"):
                await runner.ask("hello", _object(summary={"type": "string"}))
