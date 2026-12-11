"""Loopback FastAPI and WebSocket entry point for TRPG Studio."""
import asyncio
import json
import os
import signal
from contextlib import ExitStack, asynccontextmanager, contextmanager
from ipaddress import ip_address
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import current_thread, main_thread
from urllib.parse import quote, urlsplit
from uuid import uuid4

from anyio import CancelScope
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from uvicorn import Server

from .campaign import MEDIA_DIR, load_campaign
from .agent_config import load_settings, save_settings
from .library import Library
from .engine import Engine
from .media import MediaManager
from .runners import Runner, discover_cli_models
from .store import Store

ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN = "waterdeep-tidebell"


class CampaignRuntime:
    def __init__(self, root, mode):
        self.root = root
        self.mode = mode
        self.library = Library(root)
        self.config_path = root / "config.yaml"
        self.settings = load_settings(self.config_path)
        self.override = os.getenv("TRPG_DB_PATH")
        self.selection = root / "library" / f"active-{mode}.json"
        self.switch_lock = asyncio.Lock()

    def open(self, campaign_id):
        campaign = self.library.get("campaigns", campaign_id)
        location = self.library.campaign_directory(campaign_id)
        legacy = campaign_id == CAMPAIGN and self.root == ROOT
        filename = "studio.mock.sqlite3" if self.mode == "mock" else "studio.sqlite3"
        database = Path(self.override) if self.override and campaign_id == CAMPAIGN else location / filename
        loader = load_campaign if legacy else lambda: self.library.load_campaign(campaign_id)
        with ExitStack() as resources:
            resources.enter_context(exclusive_server(database))
            store = Store(database, campaign_loader=loader)
            resources.callback(store.close)
            private = store.setting("private_context")
            ruleset_id = store.setting("ruleset_id", campaign.get("ruleset_id", "dnd5e_2014"))
            private["ruleset"] = self.library.get("rulesets", ruleset_id)
            private["campaign"] = {"id": campaign_id, "name": campaign["name"]}
            private["campaign_id"] = campaign_id
            media_args = {} if legacy else {
                "media_dir": location / "assets", "asset_prefix": f"/campaign-assets/{campaign_id}",
                "source_dir": location,
            }
            engine = Engine(store, private, Runner(self.mode, settings=self.settings),
                            lambda emit: MediaManager(emit, offline=self.mode == "mock",
                                                      settings=self.settings, campaign_id=campaign_id, campaign_name=campaign["name"],
                                                      **media_args), self.mode, library=self.library)
            engine.show_model_names(self.settings)
            # Validate the view before admitting clients or giving up the previous lock.
            engine.snapshot()
            return engine, resources.pop_all()

    def initial_campaign(self):
        if self.override or not self.selection.exists():
            return CAMPAIGN
        return json.loads(self.selection.read_text(encoding="utf-8"))

    def remember(self, campaign_id):
        if self.override:
            return
        self.selection.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", encoding="utf-8", dir=self.selection.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(campaign_id, stream)
        try:
            temporary.replace(self.selection)
        finally:
            temporary.unlink(missing_ok=True)

    async def switch(self, target, expected):
        async with self.switch_lock:
            old = active_engine(expected)
            if old.private["campaign"]["id"] == target:
                return old.snapshot()
            require_idle(old)
            try:
                new, resources = self.open(target)
            except RuntimeError as exc:
                raise HTTPException(409, str(exc)) from exc
            try:
                self.remember(target)
            except BaseException:
                resources.close()
                raise
            previous = self.resources
            app.state.engine = new
            self.resources = resources
            # The old socket sees the replacement snapshot and then reconnects by ID.
            old.emit("init_state", **new.snapshot())
            old.emit("campaign_switched")
            try:
                await old.close(close_store=False)
            finally:
                previous.close()
            new.start_queued()
            return new.snapshot()


@contextmanager
def exclusive_server(db_path):
    """Prevent another local server from recovering this server's live turn."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = db_path.with_suffix(db_path.suffix + ".lock")
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("此存档已由另一个 TRPG Studio 进程打开。") from exc
        yield


@asynccontextmanager
async def lifespan(app):
    load_dotenv(ROOT / ".env")
    mode = os.getenv("TRPG_MODE", "real").strip().lower()
    if mode not in {"real", "mock"}:
        raise ValueError("TRPG_MODE must be real or mock.")
    root = Path(os.getenv("TRPG_DATA_ROOT", str(ROOT))).resolve()
    app.state.generation = uuid4().hex
    app.state.exit_action = None
    runtime = app.state.runtime = CampaignRuntime(root, mode)
    app.state.engine, runtime.resources = runtime.open(runtime.initial_campaign())
    try:
        app.state.engine.start_queued()
        yield
    finally:
        try:
            await app.state.engine.close(close_store=False)
        finally:
            runtime.resources.close()

app = FastAPI(title="TRPG Studio", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/assets", StaticFiles(directory=MEDIA_DIR, check_dir=False), name="assets")
app.mount("/ui", StaticFiles(directory=ROOT / "web" / "dist" / "ui", check_dir=False), name="ui")


@app.middleware("http")
async def local_writes(request: Request, call_next):
    if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "仅允许从本机应用提交更改。"}, status_code=403)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return JSONResponse({"detail": "请提交 JSON 数据。"}, status_code=415)
    return await call_next(request)


def uvicorn_cli_exit():
    # Uvicorn's CLI installs this bound handler around its ASGI lifespan.
    if current_thread() is not main_thread():
        return None
    handler = signal.getsignal(signal.SIGINT)
    server = getattr(handler, "__self__", None)
    if (isinstance(server, Server) and handler == server.handle_exit
            and not server.config.reload and server.config.workers == 1):
        return lambda _: setattr(server, "should_exit", True)
    return None


@app.get("/api/app/status")
async def app_status(request: Request):
    state = request.app.state
    return JSONResponse({
        "generation": state.generation,
        "action": state.exit_action,
        "restart_supported": getattr(state, "managed_exit", None) is not None,
    }, headers={"Cache-Control": "no-store"})


@app.post("/api/app/{action}", status_code=202)
async def app_exit(action: str, request: Request, payload: dict):
    if action not in {"restart", "shutdown"}:
        raise HTTPException(404)
    try:
        local_peer = request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        local_peer = False
    origin = request.headers.get("origin")
    if not local_peer or origin != f"{request.url.scheme}://{request.headers.get('host')}":
        raise HTTPException(403, "请从应用页面执行此操作。")
    state = request.app.state
    managed_exit = getattr(state, "managed_exit", None)
    if action == "restart" and managed_exit is None:
        raise HTTPException(409, "请通过 TRPG Studio 启动器启动服务后重试。")
    stop = managed_exit or uvicorn_cli_exit()
    if stop is None:
        raise HTTPException(409, "当前服务宿主不支持从应用退出。")
    if state.exit_action is not None and state.exit_action != action:
        raise HTTPException(409, "服务正在退出或重启。")
    background = None
    if state.exit_action is None:
        state.exit_action = action

        async def after_response():
            stop(action)

        background = BackgroundTask(after_response)
    return JSONResponse({"action": action, "generation": state.generation},
                        status_code=202, background=background)


@app.exception_handler(ValueError)
async def validation_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(FileExistsError)
async def duplicate(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(FileNotFoundError)
async def missing(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=404)


def active_engine(expected=None):
    engine = app.state.engine
    if expected is not None and expected != engine.private["campaign"]["id"]:
        raise HTTPException(409, "当前战役已变更，请刷新后重试。")
    return engine


def require_idle(engine):
    if engine.busy() or engine.store.pending() or engine.store.queued():
        raise HTTPException(409, "请先完成当前行动，或处理未完成的回合。")


@app.get("/campaign-assets/{campaign_id}/{asset:path}")
async def campaign_asset(request: Request, campaign_id: str, asset: str):
    directory = app.state.runtime.library.campaign_directory(campaign_id) / "assets"
    if not directory.is_dir():
        raise HTTPException(404, "找不到战役素材。")
    return await StaticFiles(directory=directory).get_response(asset, request.scope)


@app.get("/api/library")
async def library_index():
    return {**app.state.runtime.library.index(), "active": active_engine().snapshot()["campaign"]}


@app.post("/api/library/{kind}/preview")
async def preview_import(kind: str, payload: dict):
    return app.state.runtime.library.preview(kind, payload)


@app.post("/api/library/{kind}", status_code=201)
async def create_item(kind: str, payload: dict):
    return app.state.runtime.library.create(kind, payload)


@app.get("/api/library/{kind}/{identifier}")
async def read_item(kind: str, identifier: str):
    return app.state.runtime.library.get(kind, identifier)


@app.post("/api/campaigns/switch")
async def switch_campaign(payload: dict):
    return await app.state.runtime.switch(payload.get("id"), payload.get("campaign_id"))


@app.post("/api/campaigns/ruleset")
async def bind_ruleset(payload: dict):
    engine = active_engine(payload.get("campaign_id"))
    require_idle(engine)
    rule = app.state.runtime.library.get("rulesets", payload.get("id"))
    engine.store.set_setting("ruleset_id", rule["id"])
    engine.private["ruleset"] = rule
    engine.refresh()
    return engine.snapshot()["campaign"]


@app.post("/api/campaigns/party", status_code=201)
async def join_party(payload: dict):
    engine = active_engine(payload.get("campaign_id"))
    require_idle(engine)
    library = app.state.runtime.library
    if "npc_id" in payload:
        npc_id = payload.get("npc_id")
        if not isinstance(npc_id, str) or not npc_id.strip():
            raise ValueError("角色 ID 无效。")
        actor = engine.store.update_current_state(
            lambda state: library.promote_companion(state, npc_id=npc_id)
        )
    else:
        character = (library.get("characters", payload["id"]) if "id" in payload else
                     library.preview("characters", {"data": payload.get("character")}))
        actor = engine.store.update_current_state(
            lambda state: library.add_character(state, character, promote_npc=True, sync_milestone=True)
        )
    engine.refresh()
    return {"id": actor["id"], "name": actor["name"]}


@app.get("/api/settings/models")
async def model_settings():
    return public_settings(await asyncio.to_thread(load_settings, app.state.runtime.config_path))


def public_settings(settings):
    return {key: settings[key] for key in ("model_roles", "agents", "probes")}


@app.post("/api/settings/models/discover")
async def discover_models(payload: dict):
    protocol = payload.get("protocol")
    executable = payload.get("executable")
    if "agent_id" in payload and not isinstance(payload["agent_id"], str):
        raise ValueError("Agent ID 必须是字符串。")
    if "protocol" not in payload and "agent_id" in payload:
        agent = next((a for a in app.state.runtime.settings["agents"]
                      if a["id"] == payload["agent_id"]), None)
        if agent is None:
            raise ValueError("未找到指定的 CLI Agent。")
        protocol = agent["protocol"]
        executable = payload.get("executable", agent["executable"])
    refresh = payload.get("refresh", False)
    if type(refresh) is not bool:
        raise ValueError("refresh 必须是布尔值。")
    return await discover_cli_models(protocol, executable, refresh=refresh)


@app.put("/api/settings/models")
async def change_models(payload: dict):
    runtime = app.state.runtime
    settings = save_settings(runtime.config_path, payload)
    runtime.settings = settings
    engine = active_engine()
    engine.runner.update_settings(settings)
    engine.media.update_settings(settings)
    engine.show_model_names(settings)
    return public_settings(settings)


@app.get("/")
async def index():
    index_file = ROOT / "web" / "dist" / "index.html"
    if not index_file.is_file():
        return PlainTextResponse("请运行 launch.ps1 构建网页。", status_code=503)
    return FileResponse(index_file)


@app.get("/api/state")
async def current_state():
    return app.state.engine.snapshot()


def character_export_lines(character, progression):
    summary = [character["name"]]
    if character.get("hp") is not None:
        health = f"HP {character['hp']}"
        if character.get("max_hp") is not None:
            health += f"/{character['max_hp']}"
        summary.append(health)
    if character.get("ac") is not None:
        summary.append(f"AC {character['ac']}")
    if level := character.get("level"):
        summary.append(f"{level} 级")
    if subclass := character.get("subclass"):
        summary.append(subclass)
    if progression:
        if progression.get("xp_mode") == "milestone":
            summary.append("里程碑")
        if progression.get("xp_mode") == "xp" or type(character.get("xp")) is int:
            summary.append(f"XP {progression['xp']}")
    lines = ["- " + " · ".join(summary)]
    for label, field in (
        ("职业特性", "feature_notes"), ("专长", "feats"), ("戏法", "cantrips"),
        ("已知法术", "spells"), ("法术书", "spellbook"), ("已准备法术", "prepared_spells"),
        ("可准备法术", "available_spells"), ("仪式法术", "rituals"),
    ):
        if field == "spells" and character.get("spellcasting_type") in ("prepared", "spellbook"):
            continue
        entries = character.get(field) or []
        names = [entry.get("name", "") if isinstance(entry, dict) else entry for entry in entries]
        if names := [name for name in names if isinstance(name, str) and name]:
            lines.append(f"  - {label} · " + "、".join(names))
    slots = [
        f"{level} 环 {character.get(f'spell_slots_lv{level}', 0)}/{maximum}"
        for level in range(1, 10)
        if (maximum := character.get(f"max_spell_slots_lv{level}"))
    ]
    if slots:
        lines.append("  - 法术位 · " + " · ".join(slots))
    return lines


@app.get("/api/export", response_class=PlainTextResponse)
async def export_campaign():
    snapshot = app.state.engine.snapshot()
    state = snapshot["state"]
    scene = state["scene"]
    lines = [
        "# " + snapshot["campaign"]["name"], "", "## 当前状态", "",
        " · ".join(str(scene.get(key, "")) for key in ("location", "time", "weather")), "",
        scene.get("description", ""), "",
    ]
    for character in state["party"]:
        lines.extend(character_export_lines(character, snapshot["progression"].get(character["id"])))
    for heading, key in (("线索", "quests"), ("背包", "inventory")):
        lines.extend(["", f"### {heading}", "", *(f"- {item}" for item in state[key])])
    lines.extend(["", "## 回合记录"])
    for turn in snapshot["turns"]:
        if turn["id"] == 0:
            title = "开场"
        else:
            label = "规则问答" if turn["mode"] == "ooc" else "剧情"
            title = f"第 {turn['id']} 回合 · {label}"
        lines.extend(["", f"### {title}", ""])
        if turn["text"]:
            lines.extend([f"**玩家**  {turn['text']}", ""])
        for die in turn["rolls"]:
            detail = die.get("detail", "")
            lines.append(f"- {die.get('label', '掷骰')} · `{die['formula']}` · {die['total']} {detail}")
        for bubble in turn["bubbles"]:
            lines.extend(["", f"**{bubble['name']}**  {bubble['text']}"])
    return PlainTextResponse(
        "\n".join(lines) + "\n",
        media_type="text/markdown",
        headers={"Content-Disposition": (f'attachment; filename="{snapshot["campaign"]["id"]}.md"; '
                                         f"filename*=UTF-8''{quote(snapshot['campaign']['name'], safe='')}.md")},
    )


@app.websocket("/ws/{campaign_id}")
async def play(websocket: WebSocket, campaign_id: str):
    origin = websocket.headers.get("origin")
    host = websocket.headers.get("host", "")
    if campaign_id != active_engine().private["campaign"]["id"] or (
        origin and (urlsplit(origin).scheme not in {"http", "https"} or urlsplit(origin).netloc != host)
    ):
        await websocket.close(code=1008)
        return
    engine = app.state.engine
    await websocket.accept()
    if engine is not app.state.engine:
        await websocket.close(code=1012)
        return
    queue = engine.attach()

    async def send():
        while True:
            event = await queue.get()
            if event["type"] == "campaign_switched":
                await websocket.close(code=1012)
                return
            await websocket.send_json(event)

    async def receive():
        while True:
            try:
                message = await websocket.receive_json()
            except ValueError:
                engine.emit("error", to=queue, message="消息不是有效的 JSON。")
            else:
                if engine is app.state.engine:
                    engine.dispatch(message, queue)

    tasks = (asyncio.create_task(send()), asyncio.create_task(receive()))
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except (WebSocketDisconnect, OSError, asyncio.CancelledError):
        pass
    finally:
        engine.clients.discard(queue)
        for task in tasks:
            task.cancel()
        with CancelScope(shield=True):
            await asyncio.gather(*tasks, return_exceptions=True)
