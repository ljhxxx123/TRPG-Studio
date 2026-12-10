import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import yaml
from fastapi.testclient import TestClient

from server import runners
from server.agent_config import BUILTINS, load_settings, save_settings, validate_settings
from server.main import app
from server.media import MAP_LAYOUT_SCHEMA, MediaManager
from server.runners import AgyRunner, CodexRunner, DshRunner, Runner, RunnerError, TemplateRunner, _object, role_runner


class SettingsTests(unittest.TestCase):
    def test_empty_config_has_five_default_bindings(self):
        expected = {
            "prep": ("dsh", "deepseek-flash"),
            "narration": ("agy", "gemini-4-carbon-medium"),
            "state": ("codex", "gpt-6.2-sol"),
            "map": ("codex", "gpt-6.1-terra"),
            "image": ("codex", "gpt-6.2-sol"),
        }
        with (TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True),
              patch("server.runners._executable", return_value=sys.executable)):
            settings = load_settings(Path(folder) / "config.yaml")
        self.assertEqual(list(settings["model_roles"]), list(expected))
        for role, (agent_id, model) in expected.items():
            with self.subTest(role=role):
                self.assertEqual(settings["model_roles"][role], {"agent": agent_id, "model": model})
                agent = next(agent for agent in settings["agents"] if agent["id"] == agent_id)
                self.assertIn(model, agent["models"])
        self.assertTrue(all(agent["roles"] == list(expected) for agent in settings["agents"]))

    def test_partial_and_unknown_binding_roles_are_rejected(self):
        with TemporaryDirectory() as folder, patch("server.runners._executable", return_value=sys.executable):
            settings = load_settings(Path(folder) / "config.yaml")
        del settings["model_roles"]["map"]
        with self.assertRaisesRegex(ValueError, "需要为情报填表、主持与叙事"):
            validate_settings(settings)
        settings["model_roles"]["unknown"] = settings["model_roles"]["state"]
        with self.assertRaisesRegex(ValueError, "需要为情报填表、主持与叙事"):
            validate_settings(settings)

    def test_historical_bindings_and_custom_models_migrate_idempotently(self):
        for optional in ([], ["state"], ["combat", "state", "map"]):
            with self.subTest(roles=optional):
                roles = ["decision", "narration", "image", *optional]
                agents = deepcopy(BUILTINS)
                for agent in agents:
                    agent["roles"] = roles.copy()
                bindings = {role: {"agent": "agy", "model": "chosen-" + role} for role in roles}
                migrated = validate_settings({"agents": agents, "model_roles": bindings})
                result = migrated["model_roles"]
                self.assertEqual(set(result), {"prep", "narration", "state", "map", "image"})
                self.assertEqual(result["narration"], bindings["narration"])
                self.assertEqual(result["image"], bindings["image"])
                self.assertEqual(result["state"], bindings.get("state", {"agent": "codex", "model": "gpt-6.2-sol"}))
                self.assertEqual(result["map"], bindings.get("map", result["state"]))
                self.assertEqual(result["prep"], {"agent": "dsh", "model": "deepseek-flash"})
                self.assertEqual(validate_settings(migrated), migrated)

    def test_migration_fallbacks_honor_registered_capabilities(self):
        codex, agy, dsh = deepcopy(BUILTINS)
        bindings = {r: {"agent": "agy", "model": r} for r in ("decision", "narration", "image")}
        agy["roles"] = list(bindings)
        for agents, prep, state in (
            ([agy], bindings["decision"], bindings["decision"]),
            ([codex, agy], {"agent": "codex", "model": codex["default_model"]},
             {"agent": "codex", "model": codex["default_model"]}),
            ([agy, {**dsh, "default_model": "local", "models": ["local"]}], {"agent": "dsh", "model": "local"},
             bindings["decision"]),
        ):
            settings = validate_settings(dict(agents=agents, model_roles=bindings))
            self.assertEqual(settings["model_roles"]["prep"], prep)
            self.assertEqual(settings["model_roles"]["state"], state)
            self.assertEqual(settings["model_roles"]["map"], state)
            self.assertEqual(validate_settings(settings), settings)

    def test_large_discovered_catalog_round_trips_without_running_model_commands(self):
        with (TemporaryDirectory() as folder, patch("server.runners._executable", return_value=sys.executable),
              patch("server.runners._capture_cli") as capture):
            config = Path(folder) / "config.yaml"
            settings = load_settings(config)
            models = [f"provider/model-{i}" for i in range(125)]
            settings["agents"][2]["models"] = models
            save_settings(config, settings)
            self.assertEqual(load_settings(config)["agents"][2]["models"], models)
            capture.assert_not_called()

    def test_legacy_migration_and_atomic_role_updates(self):
        with TemporaryDirectory() as folder, patch("server.runners._executable", return_value="local-cli"):
            config = Path(folder) / "config.yaml"
            original = {"runners": {"codex": {"model": "installed-model", "args": ["--quiet"]}},
                        "images": {"enabled": False}, "other": {"keep": True}}
            config.write_text(yaml.safe_dump(original), encoding="utf-8")
            settings = load_settings(config)
            self.assertEqual(validate_settings(original)["model_roles"], settings["model_roles"])
            self.assertEqual(settings["model_roles"]["prep"], {"agent": "dsh", "model": "deepseek-flash"})
            for role in ("state", "map", "image"):
                self.assertEqual(settings["model_roles"][role], {"agent": "codex", "model": "installed-model"})
            with patch.dict(os.environ, {"TRPG_CODEX_MODEL": "env-model"}):
                overridden = load_settings(config)
            for role in ("state", "map", "image"):
                self.assertEqual(overridden["model_roles"][role], {"agent": "codex", "model": "env-model"})
            self.assertTrue(all(probe["available"] for probe in settings["probes"].values()))
            custom = {"id": "custom", "name": "Custom", "protocol": "generic_cli",
                      "executable": "my-cli", "timeout": 10, "default_model": "custom-model",
                      "roles": ["prep"], "models": [], "args": [], "args_template": []}
            settings["agents"].append(custom)
            settings["model_roles"]["prep"] = {"agent": "custom", "model": ""}
            saved = save_settings(config, settings)
            self.assertEqual(saved, load_settings(config))
            self.assertEqual(yaml.safe_load(config.read_text(encoding="utf-8"))["other"], {"keep": True})
            runner = Runner("real", settings=saved)
            self.assertIsInstance(runner.prep_runner, TemplateRunner)
            self.assertEqual(runner.prep_runner.config["model"], "custom-model")
            before = config.read_bytes()
            for remove in ("custom", "codex"):
                invalid = deepcopy(saved)
                invalid["agents"] = [agent for agent in invalid["agents"] if agent["id"] != remove]
                with self.subTest(agent=remove), self.assertRaises(ValueError):
                    save_settings(config, invalid)
                self.assertEqual(config.read_bytes(), before)


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        runners.clear_discovery_cache()
        self.addCleanup(runners.clear_discovery_cache)
        self.exe = self.enterContext(patch("server.runners._executable", return_value=sys.executable))

    async def test_codex_live_catalog_order_visibility_labels_and_cache_copy(self):
        catalog = {"models": [
            {"slug": "hidden", "visibility": "hide", "priority": 0},
            {"slug": "secondary", "priority": False}, {"slug": "bad model"},
            {"slug": "preferred", "priority": 1, "display_name": " Primary "},
            {"slug": "tie", "priority": 1}, {"slug": "preferred", "priority": 2},
        ]}
        capture = self.enterContext(patch("server.runners._capture_cli", return_value=(
            0, "warning\n" + json.dumps(catalog, indent=2), "")))
        result = await runners.discover_cli_models("codex")
        self.assertEqual(result["models"], ["preferred", "tie", "secondary"])
        self.assertEqual(result["default_model"], "preferred")
        self.assertEqual(result["model_options"][0], {"id": "preferred", "label": "Primary"})
        result["model_options"][0]["id"] = "edited"
        self.assertEqual((await runners.discover_cli_models("codex"))["model_options"][0]["id"], "preferred")
        capture.assert_awaited_once_with([sys.executable, "debug", "models"], timeout=12)
        await runners.discover_cli_models("codex", refresh=True)
        self.exe.cache_clear.assert_called_once()
        self.assertEqual(capture.await_count, 2)
        key = ("codex", sys.executable)
        stamp, stored = runners._DISCOVERY_CACHE[key]
        runners._DISCOVERY_CACHE[key] = (stamp - 61, stored)
        await runners.discover_cli_models("codex")
        self.assertEqual(capture.await_count, 3)

    async def test_slow_probe_finishing_after_refresh_preserves_fresh_cache(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def capture(*args, **kwargs):
            if not started.is_set():
                started.set()
                await release.wait()
                return 0, "previous", ""
            return 0, "fresh", ""

        with patch("server.runners._capture_cli", side_effect=capture) as probe:
            first = asyncio.create_task(runners.discover_cli_models("agy"))
            await asyncio.wait_for(started.wait(), 3)
            try:
                fresh = await runners.discover_cli_models("agy", refresh=True)
            finally:
                release.set()
                await first
            self.assertEqual(fresh["models"], ["fresh"])
            self.assertEqual(await runners.discover_cli_models("agy"), fresh)
            self.assertEqual(probe.await_count, 2)

    async def test_codex_bundled_fallback_and_all_hidden(self):
        for response in [(1, "", "failed"), (0, "not JSON", "")]:
            with self.subTest(response=response), patch("server.runners._capture_cli", side_effect=[
                response, (0, '{"models":[{"slug":"offline","visibility":"hide"}]}', ""),
            ]) as capture:
                result = await runners.discover_cli_models("codex", refresh=True)
                self.assertEqual(result["models"], ["offline"])
                self.assertEqual(capture.await_args.args[0], [sys.executable, "debug", "models", "--bundled"])

    async def test_agy_labels_defaults_and_retry_after_errors(self):
        catalog = "Fetching available models...\nother\tOther name\nbad id\n!bad\nother\tDuplicate\n"
        catalog += "gemini-4-carbon-medium\t推荐\nsolo\n"
        capture = self.enterContext(patch("server.runners._capture_cli", side_effect=[
            (1, "", "private diagnostic"), (0, "No models available.", ""), (0, catalog, ""),
        ]))
        for _ in range(2):
            failure = await runners.discover_cli_models("agy")
            self.assertTrue(failure["available"])
            self.assertTrue(failure["error"])
            self.assertNotIn("private diagnostic", failure["error"])
        result = await runners.discover_cli_models("agy")
        self.assertEqual(result["models"], ["other", "gemini-4-carbon-medium", "solo"])
        self.assertEqual(result["default_model"], "gemini-4-carbon-medium")
        self.assertEqual(result["model_options"][1], {"id": "gemini-4-carbon-medium", "label": "推荐"})
        self.assertEqual(capture.await_count, 3)

    async def test_generic_only_resolves_executable_and_missing_is_retryable(self):
        capture = self.enterContext(patch("server.runners._capture_cli"))
        self.exe.side_effect = [RunnerError("没有可执行文件"), sys.executable]
        self.assertFalse((await runners.discover_cli_models("generic_cli", " foo "))["available"])
        self.assertEqual(await runners.discover_cli_models("generic_cli", " foo "), {
            "protocol": "generic_cli", "available": True, "path": sys.executable, "supported": False,
            "models": [], "model_options": [], "default_model": "", "error": None})
        self.exe.assert_called_with("generic_cli", "foo")
        capture.assert_not_awaited()

    async def test_dsh_runtime_and_runner_share_desktop_providers(self):
        node = runners._node_executable()
        if not node:
            self.skipTest("DSH JavaScript 入口需要 Node.js")
        home = Path(self.enterContext(TemporaryDirectory()))
        for profile, content in {
            "web": "- id: llm-pi-ai\n  config: {setting: !tag desktop}\n"
                   "- id: llm-deepseek\n- id: llm-deepseek-account\n- id: unrelated\n"
                   "- id: agent-default-model\n  config: {provider: remote, model: family/m}\n",
            "headless": "- id: llm-deepseek\n",
        }.items():
            folder = home / "profiles" / profile
            folder.mkdir(parents=True)
            (folder / "cordis.patch.yml").write_text(content, encoding="utf-8")
        package = home / "packages"
        profile = package / "dsh/lib/profile-boot.js"
        boot = package / "dsh-app-boot/lib/index.js"
        for module in (profile, boot):
            module.parent.mkdir(parents=True)
        (package / "package.json").write_text('{"type":"module"}', encoding="utf-8")
        boot.write_text("export function loadLayeredEnv() { return process.env; }", encoding="utf-8")
        profile.write_text("""
            import fs from 'node:fs';
            export async function runProfile({profile, patchFiles, environment}) {
              if (profile !== 'headless' || !environment.DSH_HOME || environment.TRPG_IMAGE_API_KEY)
                throw Error('unexpected environment');
              const patch = fs.readFileSync(patchFiles[0], 'utf8');
              for (const id of ['llm-pi-ai', 'headless-startup', 'headless-runner'])
                if (!patch.includes(id)) throw Error('missing patch');
              const services = {
                loader: { await: async () => {} },
                llm: {
                  listProviders: () => [{id:'broken'}, {id:'deepseek-official'}, {id:'remote', name:'Desktop'}],
                  listModels: async id => {
                    if (id === 'broken') throw Error('provider unavailable');
                    if (id === 'remote') return [{id:'family/m', name:'Model M'}, {id:'plain', name:'plain'}];
                    return [{id:'deepseek-flash', name:'Flash'}, {id:'nested/official'}];
                  }
                }
              };
              return { ctx: {get: id => services[id]}, shutdown: {shutdown: async () => {}} };
            }
        """, encoding="utf-8")
        entry = profile.with_name("bin.js")
        entry.touch()
        self.exe.return_value = str(entry)
        self.enterContext(patch.dict(os.environ, {"DSH_HOME": str(home), "TRPG_IMAGE_API_KEY": "test"}))
        result = await runners.discover_cli_models("dsh")
        self.assertIsNone(result["error"])
        self.assertEqual(result["models"], ["deepseek-flash", "deepseek-official/nested/official",
                                           "remote/family/m", "remote/plain"])
        self.assertEqual(result["default_model"], "remote/family/m")
        self.assertEqual([opt["label"] for opt in result["model_options"]],
                         ["Flash", "deepseek-official", "Model M · Desktop", "Desktop"])
        runner = DshRunner({"model": result["default_model"]})
        args, _ = runner._command(home)
        patches = yaml.safe_load(Path(args[args.index("--patch") + 1]).read_text(encoding="utf-8"))
        self.assertEqual(patches[:2], [{"id": "llm-pi-ai", "config": {"setting": "desktop"}},
                                       {"id": "llm-deepseek-account"}])
        self.assertNotIn("llm-deepseek", [item["id"] for item in patches])
        self.assertEqual(patches[-1]["config"], {"provider": "remote", "model": "family/m"})

    async def test_dsh_dump_config_with_custom_yaml_tags(self):
        config = """
- id: group
  config:
    - name: '@deepseek-ai/dsh-llm-deepseek-api-key'
      config: {expr: !!js 'some expression'}
    - id: agent-default-model
      config: {provider: remote, model: custom}
"""
        with (patch("server.runners._capture_cli", return_value=(0, config, "")) as capture,
              patch("server.runners._dsh_home", return_value="desktop")):
            result = await runners.discover_cli_models("dsh")
            capture.assert_awaited_once_with([sys.executable, "--profile", "headless", "--dump-config"],
                                             timeout=12, extra_env={"DSH_HOME": "desktop"})
        self.assertEqual(result["models"], ["deepseek-flash", "deepseek-v4-pro", "remote/custom"])
        self.assertEqual(result["default_model"], "remote/custom")
        self.assertEqual(runners._safe_yaml_load("x: !!js 'foo'"), {"x": "foo"})

    async def test_capture_reaps_timed_out_and_cancelled_processes(self):
        spawn = asyncio.create_subprocess_exec
        started = asyncio.Event()
        processes = []

        async def record(*args, **kwargs):
            process = await spawn(*args, **kwargs)
            processes.append(process)
            started.set()
            return process

        self.enterContext(patch("server.runners.asyncio.create_subprocess_exec", side_effect=record))
        args = [sys.executable, "-c", "import time; time.sleep(60)"]
        with self.assertRaisesRegex(RunnerError, "超时"):
            await runners._capture_cli(args, timeout=0.05)
        started.clear()
        task = asyncio.create_task(runners._capture_cli(args))
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
        self.assertTrue(all(process.returncode is not None for process in processes))


class DiscoveryApiTests(unittest.TestCase):
    def test_agent_lookup_explicit_overrides_and_invalid_payloads(self):
        from types import SimpleNamespace

        runtime = SimpleNamespace(settings={"agents": [
            {"id": "local", "protocol": "agy", "executable": "registered"},
        ]})
        client = TestClient(app, base_url="http://127.0.0.1")
        self.addCleanup(client.close)
        self.addCleanup(runners.clear_discovery_cache)
        with (patch.object(app.state, "runtime", runtime, create=True),
              patch("server.runners._executable", return_value=sys.executable) as exe,
              patch("server.runners._capture_cli", return_value=(0, "available\tReadable\n", ""))):
            route = "/api/settings/models/discover"
            for payload, configured in [({"agent_id": "local"}, "registered"),
                                        ({"agent_id": "local", "executable": "  "}, None),
                                        ({"protocol": "agy", "executable": "custom"}, "custom")]:
                result = client.post(route, json={**payload, "refresh": True})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["models"], ["available"])
                exe.assert_called_with("agy", configured)
            for payload in [{}, {"agent_id": "unknown"}, {"protocol": None, "agent_id": "local"},
                            {"protocol": []}, {"protocol": "unknown"}, {"protocol": "agy", "refresh": 1},
                            {"protocol": "codex", "executable": 5}, {"protocol": "agy", "executable": "\0"},
                            {"protocol": "dsh", "executable": "a" * 4097}]:
                with self.subTest(payload=payload):
                    self.assertEqual(client.post(route, json=payload).status_code, 422)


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

        runner = role_runner(self.settings, "state")
        self.assertIsInstance(runner, CodexRunner)
        with patch("server.runners._executable", return_value=sys.executable), patch("server.runners._events", events):
            self.assertEqual([part async for part in runner.stream("narrate")], ["@DM\n", "夜幕降临。"])

    async def test_agy_map_decision_passes_a_single_read_only_attachment(self):
        image = Path(self.folder.name) / "map.png"
        image.write_bytes(b"test image")
        self.settings["model_roles"]["map"] = {"agent": "agy", "model": "test-model"}
        self.assertEqual(self.settings["model_roles"]["state"]["agent"], "codex")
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

    async def test_agy_live_session_reuses_child_and_reaps_on_error_and_cancel(self):
        fixture = Path(self.folder.name) / "agy_cli.py"
        fixture.write_text(
            "import json, os, sys\n"
            "p = json.loads(sys.argv[sys.argv.index('--settings') + 1])['permissions']\n"
            "assert p == {'allow': [], 'deny': ['*']}\n"
            "for i, line in enumerate(sys.stdin):\n"
            "    msg = json.loads(line)['message']['content']\n"
            "    text = f'{os.getpid()}-{i}-' + msg\n"
            "    print(json.dumps({'event':'step_update','step_update':{'step_type':'agent_response',"
            "'text_delta':text}}), flush=True)\n"
            "    if msg == 'wait': sys.stdin.readline()\n"
            "    print(json.dumps({'event':'result','result':{'status':'ERROR' if msg=='bad' else 'SUCCESS',"
            "'response':text}}), flush=True)\n", encoding="utf-8")
        runner = AgyRunner({"executable": sys.executable, "model": "fixture", "args": [str(fixture)], "timeout": 3})
        children = []
        spawn = asyncio.create_subprocess_exec

        async def track(*args, **kwargs):
            child = await spawn(*args, **kwargs)
            children.append(child)
            return child

        with patch("server.runners._executable", return_value=sys.executable), patch("asyncio.create_subprocess_exec", track):
            async with runner.open_session() as send:
                first = [s async for s in send("one")]
                second = [s async for s in send("two")]
                self.assertEqual(len(children), 1)
                worker_pid = first[0].split("-", 1)[0]
                self.assertTrue(worker_pid.isdigit())
                self.assertEqual((first, second), ([f"{worker_pid}-0-one"], [f"{worker_pid}-1-two"]))
            with self.assertRaises(RunnerError):
                async with runner.open_session() as send:
                    [_ async for _ in send("bad")]
            started = asyncio.Event()

            async def stall():
                async with runner.open_session() as send:
                    async for _ in send("wait"):
                        started.set()

            task = asyncio.create_task(stall())
            await asyncio.wait_for(started.wait(), 3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(len(children), 3)
        self.assertTrue(all(child.returncode is not None for child in children))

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
        self.settings["model_roles"]["prep"] = {"agent": "dsh", "model": "deepseek-flash"}
        runner = role_runner(self.settings, "prep")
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
