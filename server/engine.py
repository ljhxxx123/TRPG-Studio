"""Single-campaign rules, narration and commit pipeline."""
import asyncio
import logging
from contextlib import aclosing
from copy import deepcopy

from .dice import roll
from .game_clock import CLOCK, MAX_ELAPSED_SECONDS, MAX_TIME_REASON, advance_time
from .maps import build_map_view, merge_map_positions
from .mechanics import MechanicsOutputError, SPEAKER_ID, apply_mechanics, field_path, repair_candidate
from .narration_context import ruling_boundaries
from .progression import level_up_character, progression_info, update_prepared_spells
from .runners import narration_roll
from .script import ScriptParser, strip_dm_prefix
from .store import DIRECTOR_MODES

LOG = logging.getLogger(__name__)
TURN_FIELDS = ("id", "request_id", "mode", "text", "rolls", "bubbles")
PHASES = {
    "adjudicating": "决策模型正在判定规则与掷骰…",
    "narrating": "Antigravity 正在叙事…",
    "saving": "决策模型正在同步存档…",
    "idle": "等待行动",
}
MAX_AUTOMATIC_CORRECTIONS = 2
MAX_DIAGNOSTIC_HISTORY = 8
MAX_NARRATION_ROLL_ROUNDS = 2
MAX_NARRATION_ROLLS = 4


def public_bubbles(bubbles):
    return [{**bubble, "text": strip_dm_prefix(bubble["text"])} for bubble in bubbles]


def checkpointed_bubbles(job):
    return [
        {"bubble_id": f"b{index}", **bubble}
        for index, bubble in enumerate(job.get("completed_bubbles", job.get("narration_bubbles", [])), 1)
    ]


def public_turn(record):
    turn = {key: record[key] for key in TURN_FIELDS}
    turn["bubbles"] = public_bubbles(turn["bubbles"])
    timing = record.get("timing")
    if record["mode"] != "ic" or not timing:
        return turn
    elapsed = timing["elapsed_seconds"]
    if not 0 <= elapsed <= MAX_ELAPSED_SECONDS:
        return turn
    visible = {"elapsed_seconds": elapsed}
    end_time = timing.get("end_time")
    if isinstance(end_time, str) and CLOCK.fullmatch(end_time):
        visible["end_time"] = end_time
    reason = timing.get("reason")
    if isinstance(reason, str) and (reason := reason.strip()):
        visible["reason"] = reason[:MAX_TIME_REASON]
    turn["timing"] = visible
    return turn


def supported_updates(changes, kind, bubbles):
    for update in changes.get(kind, []):
        quote = update.get("public_quote") if isinstance(update, dict) else None
        if isinstance(quote, str) and quote.strip() and any(quote in b["text"] for b in bubbles):
            yield update


def merge_soft_state(state, changes, bubbles):
    description = changes.get("scene_description")
    if isinstance(description, str) and description.strip() and len(description) <= 1200:
        state["scene"]["description"] = description.strip()

    quests = state["quests"]
    replacements = {}
    additions = []
    for update in supported_updates(changes, "quest_updates", bubbles):
        previous = update["previous"]
        replacement = update["replacement"].strip()
        if previous == "" and replacement:
            additions.append(replacement)
        elif previous in quests and previous != replacement:
            replacements.setdefault(previous, replacement)
    if replacements:
        state["quests"] = list(dict.fromkeys(
            current for quest in quests if (current := replacements.get(quest, quest))
        ))
    # Older runners used literal quest strings. Accept only text actually displayed.
    additions.extend(clue for clue in changes.get("clues", [])
                     if isinstance(clue, str) and any(clue in b["text"] for b in bubbles))
    for clue in additions:
        clue = clue.strip()
        if clue and clue not in replacements and clue not in state["quests"]:
            state["quests"].append(clue)

    clue_replacements = {}
    new_clues = []
    for update in supported_updates(changes, "clue_updates", bubbles):
        title, text = update["title"].strip(), update["text"].strip()
        if bool(title) != bool(text):
            continue
        previous = (update["previous_title"], update["previous_text"])
        if previous == ("", "") and title:
            new_clues.append({"title": title, "text": text})
            continue
        clue_replacements.setdefault(previous, {"title": title, "text": text} if title else None)
    if clue_replacements and "clues" in state:
        remaining = []
        for clue in state["clues"]:
            replacement = clue_replacements.get((clue["title"], clue["text"]), clue)
            if replacement is not None:
                remaining.append({**clue, **replacement})
        state["clues"] = remaining

    for clue in new_clues:
        if not any(existing["title"] == clue["title"] for existing in state.get("clues", [])):
            state.setdefault("clues", []).append(clue)

    merge_npc_profiles(state, supported_updates(changes, "npcs", bubbles), bubbles)
    for kind, key, required, fields in (
        ("world", "title", "text", ("text",)),
        ("factions", "name", "description", ("attitude", "description")),
    ):
        for update in supported_updates(changes, f"{kind}_updates", bubbles):
            label = update.get(key, "").strip()
            if not label:
                continue
            rows = state.get(kind, [])
            matches = [row for row in rows if row[key].strip().casefold() == label.casefold()]
            values = archive_fields(update, fields)
            if len(matches) == 1:
                matches[0].update(values)
            elif not matches and values.get(required):
                state.setdefault(kind, []).append({key: label, **values})

    members = {member["id"]: member for member in state.get("party", [])[1:]}
    for update in supported_updates(changes, "party_updates", bubbles):
        member = members.get(update.get("id"))
        accompanying = update.get("accompanying")
        status, location = update.get("status"), update.get("location")
        if (member is None or type(accompanying) is not bool
                or not all(isinstance(text, str) and len(text) <= 4000 for text in (status, location))
                or not status.strip()):
            continue
        quote = update["public_quote"]
        if any(quote in bubble["text"] and (bubble.get("speaker_id") == member["id"] or member["name"] in quote)
               for bubble in bubbles):
            member.update(accompanying=accompanying, status=status.strip(), location=location.strip())

    merge_map_positions(state, changes.get("map_positions"))


def archive_fields(update, fields):
    return {key: value.strip() for key in fields
            if isinstance(value := update.get(key), str) and value.strip()}


def npc_names(name):
    return {name, *(part.strip() for part in name.split("·") if len(part.strip()) > 1)}


def merge_npc_profiles(state, updates, bubbles):
    npcs = state["npcs"]
    party = state["party"]
    scene = state.get("scene", {})
    present = [*scene.get("prisoners", []), *scene.get("enemies", [])]
    protected = {character["id"].lower() for character in party} | {"dm", "player", "pc"}
    for update in updates:
        npc_id = update.get("id", "").strip().lower()
        if not SPEAKER_ID.fullmatch(npc_id) or npc_id in protected:
            continue
        name = update.get("name", "").strip()
        matches = [npc for npc in npcs if npc["id"].lower() == npc_id]
        if len(matches) > 1:
            continue
        if matches and matches[0]["name"] != name:
            continue
        if not name:
            continue

        fields = archive_fields(update, ("role", "location", "attitude", "description", "appearance", "notes"))
        public_quote = update["public_quote"].strip()
        speakers = [bubble for bubble in bubbles if bubble["speaker_id"] == npc_id]
        others = [actor["name"] for actor in party + npcs + present
                  if actor.get("id", "").lower() != npc_id and actor.get("name")]
        aliases = npc_names(name).difference(alias for other in others for alias in npc_names(other))
        if matches:
            identified = any(
                public_quote in bubble["text"] and (
                    bubble["speaker_id"] == npc_id or any(alias in public_quote for alias in aliases)
                )
                for bubble in bubbles
            )
            if identified:
                matches[0].update(fields)
            continue

        existing_name = any(name.casefold() in {alias.casefold() for alias in npc_names(other)}
                            for other in others)
        if existing_name:
            continue
        if any(bubble["speaker_id"] != npc_id and bubble["name"] == name for bubble in bubbles):
            continue
        known = {actor["name"] for actor in present if actor.get("id", "").lower() == npc_id and actor.get("name")}
        if known and known != {name}:
            continue
        if speakers:
            identified = all(bubble["name"] == name for bubble in speakers)
        else:
            evidence_names = aliases if known else {name}
            identified = any(alias in public_quote for alias in evidence_names)
        if identified and fields:
            npcs.append({"id": npc_id, "name": name, **fields})


class Engine:
    def __init__(self, store, private, runner, media_factory, mode):
        self.store = store
        self.private = private
        self.runner = runner
        self.mode = mode
        self.phase_messages = PHASES.copy()
        self.clients = set()
        self.worker = None
        self.media_tasks = set()
        self.media = media_factory(self.on_media)
        pending = store.pending()
        self.live_bubbles = checkpointed_bubbles(pending) if pending else []
        if pending and pending["phase"] != "failed":
            pending.update(phase="failed", error="进程已重启，可以从最近的存档点重试。")
            store.checkpoint(pending)

    def snapshot(self):
        state = self.store.state()
        turns = self.store.records(include_timing=True)
        pending = self.store.pending()
        visible = None
        if pending:
            visible = {
                key: pending[key]
                for key in ("id", "request_id", "mode", "text", "phase", "error", "regenerate")
            }
            visible["rolls"] = pending.get("rolls", [])
            visible["bubbles"] = public_bubbles(self.live_bubbles)
        opening = self.private.get("opening") or self.store.setting("initial_state")["scene"].get("description")
        if isinstance(opening, str) and opening.strip():
            turns.insert(0, {
                "id": 0, "request_id": "opening", "mode": "ic", "text": "",
                "rolls": [], "bubbles": [{"speaker_id": "dm", "name": "地下城主", "text": opening}],
            })
        presentation = self.presentation_state(state, pending)
        assets = self.media.view(presentation)
        if self.mode == "mock":
            assets["status"] = "offline"
        progression = {
            actor["id"]: info
            for actor in state["party"]
            if (info := progression_info(state, actor, self.private.get("ruleset"))) is not None
        }
        return {
            "campaign": {**self.private.get("campaign", {}), "ruleset_id": self.private.get("ruleset", {}).get("id")},
            "state": state, "turns": [public_turn(turn) for turn in turns],
            "progression": progression,
            "pending": visible, "queued": self.store.queued(), "presets": list(self.private["presets"]),
            "preset": self.store.setting("preset"), "mode": self.mode,
            "director_modes": list(DIRECTOR_MODES), "director_mode": self.store.setting("director_mode"),
            "assets": assets, "auto_images": self.store.setting("auto_images"),
            "map": build_map_view(presentation, self.media),
        }

    def emit(self, event_type, *, to=None, **data):
        event = {"type": event_type, **data}
        for client in (self.clients if to is None else (to,)):
            client.put_nowait(event)

    def refresh(self, *, to=None):
        self.emit("init_state", to=to, **self.snapshot())

    def attach(self):
        queue = asyncio.Queue()
        self.clients.add(queue)
        self.refresh(to=queue)
        state = self.presentation_state(self.store.state(), self.store.pending())
        self.schedule_media(state, align_only=True)
        if self.store.setting("auto_images"):
            speakers = {"dm"}
            for record in self.store.records():
                speakers.update(bubble["speaker_id"] for bubble in record["bubbles"])
            self.schedule_media(state, speakers)
        return queue

    def presentation_state(self, state, pending):
        if pending and pending["mode"] == "ic" and pending["phase"] in {"narrating", "saving"}:
            return apply_mechanics(pending["pre_state"], pending["resolution"], replay_saved=True)
        return state

    async def on_media(self, event):
        if event.get("type") in {"map_ready", "map_aligned"}:
            state = self.presentation_state(self.store.state(), self.store.pending())
            view = build_map_view(state, self.media)
            kind = event["map_kind"]
            sheet = view[kind]
            if sheet["map_key"] == event["map_key"] and sheet["image_url"] == event["url"]:
                self.emit("state_patch", map=view)
                if event["type"] == "map_ready":
                    self.emit("map_ready", **{key: value for key, value in event.items() if key != "type"})
                    self.schedule_media(state, align_only=True, kind=kind)
            return
        if event.get("type") == "background_ready":
            state = self.presentation_state(self.store.state(), self.store.pending())
            if self.media.view(state).get("background") != event.get("url"):
                return
        self.emit(event["type"], **{key: value for key, value in event.items() if key != "type"})

    def schedule_media(self, state, speakers=(), *, align_only=False, **options):
        if self.mode == "mock":
            return

        async def ensure_media():
            try:
                if align_only:
                    await self.media.align_maps(state, **options)
                else:
                    await self.media.ensure(state, speakers, **options)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOG.exception("Media update failed")
                self.emit("error", message="图片生成失败，可稍后重试。")

        task = asyncio.create_task(ensure_media())
        self.media_tasks.add(task)
        task.add_done_callback(self.media_tasks.discard)

    async def close(self, *, close_store=True):
        tasks = [*self.media_tasks]
        if self.worker:
            tasks.append(self.worker)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if shutdown_media := getattr(self.media, "close", None):
            await shutdown_media()
        if close_store:
            self.store.close()

    def busy(self):
        return self.worker is not None and not self.worker.done()

    def dispatch(self, message, client):
        kind = None
        try:
            if not isinstance(message, dict):
                raise ValueError("消息格式无效。")
            kind = message.get("type")
            if kind == "player_action":
                self.new_turn(message, client)
            elif kind == "retry_turn":
                self.retry(message)
            elif kind == "regenerate_narrative":
                self.regenerate(positive_id(message.get("turn_id")))
            elif kind == "rewind_turn":
                self.require_idle()
                self.store.rewind(positive_id(message.get("target_turn_id"), allow_zero=True))
                self.live_bubbles = []
                self.refresh()
                state = self.store.state()
                self.schedule_media(state, align_only=True)
                if self.store.setting("auto_images"):
                    self.schedule_media(state)
            elif kind in ("level_up_character", "update_prepared_spells"):
                self.update_character(kind, message, client)
            elif kind == "manual_roll":
                label = message.get("label") or "自由掷骰"
                formula = message.get("formula")
                if not isinstance(formula, str) or not isinstance(label, str) or len(label) > 100:
                    raise ValueError("骰子表达式或标签格式无效。")
                self.emit("manual_roll_result", to=client, rolls=[roll(formula, label)])
            elif kind == "switch_preset":
                preset = message.get("preset")
                if not isinstance(preset, str) or preset not in self.private["presets"]:
                    raise ValueError("未知文风预设。")
                self.store.set_setting("preset", preset)
                self.refresh()
            elif kind == "switch_director_mode":
                director_mode = message.get("director_mode")
                if director_mode not in DIRECTOR_MODES:
                    raise ValueError("未知推进模式。")
                self.store.set_setting("director_mode", director_mode)
                self.refresh()
            elif kind == "set_auto_images":
                enabled = message.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("自动生图开关格式无效。")
                self.store.set_setting("auto_images", enabled)
                self.refresh()
                if enabled:
                    self.schedule_media(self.store.state(), {"dm"})
            elif kind == "regenerate_background":
                self.request_media(client, message, force_background=True)
            elif kind in {"regenerate_map", "align_map"}:
                map_kind = message.get("map_kind")
                if map_kind not in ("world", "local"):
                    raise ValueError("地图类型必须是 world 或 local。")
                if kind == "align_map":
                    state = self.presentation_state(self.store.state(), self.store.pending())
                    self.schedule_media(state, align_only=True, kind=map_kind, retry=True)
                else:
                    self.request_media(client, message, force_map_kind=map_kind)
            elif kind == "regenerate_avatar":
                speaker = message.get("speaker_id")
                if not isinstance(speaker, str) or not SPEAKER_ID.fullmatch(speaker):
                    raise ValueError("角色 ID 无效。")
                self.request_media(client, message, {speaker}, force_avatar=speaker)
            else:
                raise ValueError("未知操作。")
        except ValueError as exc:
            details = {}
            if kind in ("level_up_character", "update_prepared_spells"):
                request_id = message.get("request_id")
                if isinstance(request_id, str) and len(request_id) <= 128:
                    details["request_id"] = request_id
            self.emit("error", to=client, message=str(exc), recoverable=True, **details)

    def update_character(self, kind, message, client):
        self.require_idle()
        request_id = message.get("request_id")
        if request_id is not None and (not isinstance(request_id, str) or not request_id.strip()
                                       or len(request_id) > 128):
            raise ValueError("角色更新需要有效的 request_id。")
        update = level_up_character if kind == "level_up_character" else update_prepared_spells
        self.store.update_current_state(lambda state: update(state, message, self.private.get("ruleset")))
        self.refresh()
        self.emit("character_updated", to=client, request_id=request_id, character_id=message["character_id"])

    def request_media(self, client, message, speakers=(), **options):
        hint = message.get("custom_hint", "")
        if not isinstance(hint, str) or len(hint) > 600:
            raise ValueError("图片描述必须是 600 字以内的文字。")
        if self.mode == "mock":
            self.emit("media_status", to=client, status="offline", message="离线模式仅使用本地图片。")
            return
        self.schedule_media(self.presentation_state(self.store.state(), self.store.pending()), speakers,
                            custom_hint=hint, **options)

    def require_idle(self):
        if self.busy():
            raise ValueError("当前回合仍在处理中。")

    def new_turn(self, message, client):
        request = message.get("request_id")
        action = message.get("text")
        mode = message.get("mode", "ic")
        if (not isinstance(request, str) or not request.strip() or len(request) > 128
                or request == "opening"):
            raise ValueError("行动需要有效的 request_id。")
        if self.store.seen(request):
            self.refresh(to=client)
            return
        if not isinstance(action, str) or not action.strip() or len(action) > 12000:
            raise ValueError("请输入 1 至 12000 字的行动。")
        if mode not in ("ic", "ooc"):
            raise ValueError("行动模式无效。")
        pending = self.store.pending()
        next_action = {"request_id": request, "mode": mode, "text": action.strip()}
        if pending and pending["phase"] == "saving":
            if self.store.queued():
                raise ValueError("已有一个行动正在排队。")
            self.store.queue(next_action)
            self.refresh()
            return
        self.require_idle()
        if pending:
            raise ValueError("请先重试或回档以处理未完成的回合。")
        self.begin_action(next_action)

    def begin_action(self, action, *, from_queue=False):
        job = {
            "director_mode": self.store.setting("director_mode"),
            **action, "regenerate": False, "pre_state": self.store.state(),
            "preset": self.store.setting("preset"), "phase": "adjudicating", "error": None,
        }
        self.store.begin(job, from_queue=from_queue)
        self.start(job)

    def start_queued(self):
        action = self.store.queued()
        if action and not self.store.pending():
            self.begin_action(action, from_queue=True)

    def regenerate(self, target):
        self.require_idle()
        if self.store.pending():
            raise ValueError("请先处理未完成的回合。")
        latest = self.store.latest()
        if not latest or latest["id"] != target or latest["mode"] != "ic":
            raise ValueError("只能重生成当前最新的剧情回合。")
        job = {
            key: latest[key]
            for key in ("id", "request_id", "mode", "text", "pre_state", "resolution")
        }
        job["rolls"] = [result for result in latest["rolls"] if result.get("source") != "narration"]
        job.update(regenerate=True, preset=self.store.setting("preset"), phase="narrating", error=None,
                   director_mode=self.store.setting("director_mode"),
                   worldbook_requested=latest.get("worldbook_requested", []),
                   narration_queries=latest.get("narration_queries", []),
                   mechanics_diagnostics=latest.get("mechanics_diagnostics", []))
        self.store.begin(job)
        self.start(job)

    def retry(self, message):
        self.require_idle()
        job = self.store.pending()
        if not job or job["phase"] != "failed":
            raise ValueError("没有可重试的回合。")
        request = message.get("request_id")
        if request is not None and request != job["request_id"]:
            raise ValueError("要重试的行动已变化。")
        phase = "adjudicating"
        if "completed_bubbles" in job:
            phase = "saving"
        elif "resolution" in job:
            phase = "narrating"
        job.update(phase=phase, error=None)
        if job.get("mechanics_failures", 0) > MAX_AUTOMATIC_CORRECTIONS:
            job["mechanics_failures"] = 0
        self.store.checkpoint(job)
        self.start(job)

    def start(self, job):
        self.live_bubbles = checkpointed_bubbles(job)
        self.worker = asyncio.create_task(self.run(job))
        self.refresh()

    def phase(self, job, phase, *, message=None):
        job["phase"] = phase
        self.store.checkpoint(job)
        self.emit("phase_status", phase=phase, message=message or self.phase_messages[phase], turn_id=job["id"])

    def show_model_names(self, settings):
        names = {agent["id"]: agent["name"] for agent in settings["agents"]}
        bindings = settings["model_roles"]
        decision = names[bindings["decision"]["agent"]]
        narrator = names[bindings["narration"]["agent"]]
        self.phase_messages.update(adjudicating=f"{decision} 正在判定规则与掷骰…",
                                   narrating=f"{narrator} 正在叙事…", saving=f"{decision} 正在同步存档…")

    async def resolve_mechanics(self, job, context, action):
        """Only validation failures launch automatic correction of an existing roll."""
        while True:
            last_failure = job.get("mechanics_feedback")
            attempt = job.get("mechanics_attempt", 0) + 1
            resolve_context = deepcopy(context)
            if last_failure:
                resolve_context["mechanics_repair"] = {
                    **deepcopy(last_failure),
                    "attempt": attempt,
                }
                count = min(job.get("mechanics_failures", 0), MAX_AUTOMATIC_CORRECTIONS)
                label = f"（{count}/{MAX_AUTOMATIC_CORRECTIONS}）" if count else ""
                self.emit("phase_status", phase="adjudicating", turn_id=job["id"],
                          message=f"决策模型正在修正无效的裁决字段{label}，沿用已保存的骰点…")
            try:
                resolution = await self.runner.resolve(
                    deepcopy(job["pre_state"]), resolve_context, dict(action), deepcopy(job["rolls"])
                )
                apply_mechanics(job["pre_state"], resolution, fresh=True)
            except MechanicsOutputError as exc:
                self.record_mechanics_failure(job, attempt, exc)
                if job["mechanics_failures"] > MAX_AUTOMATIC_CORRECTIONS:
                    raise
            else:
                job.pop("mechanics_feedback", None)
                return resolution

    def record_mechanics_failure(self, job, attempt, error):
        entry = {"attempt": attempt, "diagnostics": error.diagnostics}
        history = [*job.get("mechanics_diagnostics", []), entry][-MAX_DIAGNOSTIC_HISTORY:]
        candidate = repair_candidate(error.candidate, error.diagnostics)
        job.update(
            mechanics_attempt=attempt,
            mechanics_failures=job.get("mechanics_failures", 0) + 1,
            mechanics_diagnostics=history,
            mechanics_feedback={
                "diagnostics": error.diagnostics,
                "previous_candidate": candidate,
                "previous_presentation": {
                    key: candidate[key] for key in ("summary", "mechanical_outcome", "revealed_facts", "hard_constraints")
                    if key in candidate
                },
            },
        )
        self.store.checkpoint(job)
        for item in error.diagnostics:
            LOG.warning(
                "Turn %s adjudication attempt %s change_index=%s path=%s code=%s reason=%s expected=%s",
                job["id"], attempt, item["change_index"], field_path(item["path"]),
                item["code"], item["reason"], item["expected"],
            )

    async def run(self, job):
        action = {key: job[key] for key in ("text", "mode")}
        is_ic = job["mode"] == "ic"
        context = {
            "private": self.private, "preset": job["preset"],
            "director_mode": job.get("director_mode", "smooth"),
            "history": [public_turn(record) for record in self.store.records(before=job["id"])],
            "memory": self.store.memory(before=job["id"]),
            "worldbook_requested": job.get("worldbook_requested", []),
            "narration_queries": job.get("narration_queries", []),
        }
        try:
            if "resolution" not in job:
                self.phase(job, "adjudicating")
                if "rolls" not in job:
                    plan = await self.runner.plan(job["pre_state"], context, action) if is_ic else []
                    job["rolls"] = [roll(item["formula"], item["label"]) for item in plan]
                    job["worldbook_requested"] = context.get("worldbook_requested", [])
                    job["narration_queries"] = context.get("narration_queries", [])
                    self.store.checkpoint(job)
                if job["rolls"]:
                    self.emit("dice_results", turn_id=job["id"], rolls=job["rolls"])
                if is_ic:
                    resolution = await self.resolve_mechanics(job, context, action)
                else:
                    resolution = await self.runner.resolve(job["pre_state"], context, action, job["rolls"])
                job["resolution"] = resolution
                self.store.checkpoint(job)
            elif job["rolls"]:
                self.emit("dice_results", turn_id=job["id"], rolls=job["rolls"])

            ruled = job["pre_state"]
            if is_ic:
                ruled = apply_mechanics(ruled, job["resolution"], replay_saved=True)
            if "completed_bubbles" in job:
                bubbles = job["completed_bubbles"]
            else:
                self.phase(job, "narrating", message=None if is_ic else "决策模型正在回答场外问题…")
                if is_ic and self.store.setting("auto_images"):
                    self.schedule_media(ruled)
                if is_ic:
                    self.emit("state_patch", map=build_map_view(ruled, self.media))
                    self.schedule_media(ruled, align_only=True)
                    background = self.media.view(ruled).get("background")
                    if background:
                        self.emit("background_ready", url=background)
                bubbles = await self.narrate(job, ruled, context, action)
                if not bubbles:
                    raise ValueError("本轮没有可保存的叙事内容。")
                job["completed_bubbles"] = bubbles
            self.phase(job, "saving")
            post_state = deepcopy(ruled)
            if job["regenerate"]:
                # Retain subsequent character upgrades while replaying this turn's assignments.
                members = self.store.latest()["post_state"]["party"]
                by_id = {actor["id"]: actor for actor in ruled["party"]}
                for member in members:
                    if member["id"] in by_id:
                        for field in ("accompanying", "status", "location"):
                            if field in by_id[member["id"]]:
                                member[field] = by_id[member["id"]][field]
                            else:
                                member.pop(field, None)
                post_state["party"] = members
            timing = None
            memory_note = None
            if is_ic:
                context["resolution"] = job["resolution"]
                context["rolls"] = job["rolls"]
                changes = await self.runner.reconcile(ruled, context, action, bubbles)
                merge_soft_state(post_state, changes, bubbles)
                elapsed, reason = changes.get("elapsed_seconds"), changes.get("time_reason")
                if (not ruled["scene"].get("in_combat") and type(elapsed) is int
                        and 0 <= elapsed <= MAX_ELAPSED_SECONDS and isinstance(reason, str)
                        and reason.strip() and len(reason) <= MAX_TIME_REASON):
                    end_time = advance_time(job["pre_state"]["scene"].get("time"), elapsed)
                    post_state["scene"]["time"] = end_time
                    timing = {"elapsed_seconds": elapsed, "reason": reason.strip(), "end_time": end_time}
                note = changes.get("memory_note") or job["resolution"].get("summary", "")
                note = note.strip()
                memory_note = note[:2500]
            record = {
                **{key: job[key] for key in (
                    "id", "request_id", "mode", "text", "rolls", "pre_state", "resolution", "preset"
                )},
                "director_mode": context["director_mode"],
                "bubbles": bubbles, "post_state": post_state, "memory_note": memory_note,
                "worldbook_requested": job.get("worldbook_requested", []),
                "narration_queries": job.get("narration_queries", []),
                "mechanics_diagnostics": job.get("mechanics_diagnostics", []),
            }
            if timing is not None:
                record["timing"] = timing
            self.store.finish(record)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if isinstance(exc, MechanicsOutputError):
                LOG.error("Turn %s stopped during %s after mechanical validation failed", job["id"], job["phase"])
            else:
                LOG.exception("Turn %s stopped during %s", job["id"], job["phase"])
            message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else "本轮处理失败，可重试。"
            job.update(phase="failed", error=message[:600])
            self.store.checkpoint(job)
            self.live_bubbles = checkpointed_bubbles(job)
            self.refresh()
            extra = {"diagnostics": exc.diagnostics} if isinstance(exc, MechanicsOutputError) else {}
            self.emit("error", message=job["error"], phase="failed", recoverable=True, **extra)
            return

        self.live_bubbles = []
        snapshot = self.snapshot()
        self.emit("state_patch", state=post_state, map=snapshot["map"])
        self.emit("turn_saved", turn_id=job["id"], turn=snapshot["turns"][-1], **snapshot)
        self.emit("phase_status", phase="idle", message=PHASES["idle"])
        if is_ic:
            self.schedule_media(post_state, align_only=True)
            if self.store.setting("auto_images"):
                self.schedule_media(post_state, {bubble["speaker_id"] for bubble in bubbles})
        self.start_queued()

    async def narrate(self, job, state, context, action):
        if job["mode"] == "ooc":
            answer = strip_dm_prefix(job["resolution"].get("summary", "").strip())
            if answer:
                for event in (
                    {"type": "bubble_start", "bubble_id": "b1", "speaker_id": "dm", "speaker_name": "地下城主"},
                    {"type": "bubble_delta", "bubble_id": "b1", "delta": answer},
                    {"type": "bubble_end", "bubble_id": "b1"},
                ):
                    self.deliver_bubble(job, state, event)
            return self.live_bubbles

        while await self.narrate_segment(job, state, context, action):
            pass
        return self.live_bubbles

    async def narrate_segment(self, job, state, context, action):
        aliases = {item["name"]: item["id"] for item in state["party"] + state["npcs"]}
        parser = ScriptParser(
            aliases, player=next(iter(state["party"]), None), start_index=len(self.live_bubbles),
            waterdeep=self.private.get("campaign_id", "waterdeep-tidebell") == "waterdeep-tidebell",
        )
        rounds = job.get("narration_roll_rounds", 0)
        remaining = 0
        if rounds < MAX_NARRATION_ROLL_ROUNDS:
            remaining = MAX_NARRATION_ROLLS - sum(result.get("source") == "narration" for result in job["rolls"])
        segment_context = {**context, "narration_continuation": {
            "prior_narration": public_bubbles(self.live_bubbles),
            "new_rolls": job.get("narration_new_rolls", []),
            "remaining_rolls": remaining,
            "can_request_rolls": remaining > 0,
        }}
        resolution = {**job["resolution"], **ruling_boundaries(job["resolution"]), "rolls": job["rolls"]}
        new_rolls = []

        def consume(events):
            for event in events:
                if event["type"] == "roll_request":
                    if len(new_rolls) >= remaining:
                        LOG.warning("Turn %s ignored narration dice request above the limit", job["id"])
                        continue
                    try:
                        result = narration_roll(state, event["raw"])
                    except ValueError as exc:
                        LOG.warning("Turn %s ignored invalid narration dice request: %s", job["id"], exc)
                        continue
                    new_rolls.append(result)
                    # Keep each accepted result durable while waiting for adjacent requests.
                    job.update(
                        rolls=[*job["rolls"], result], narration_roll_rounds=rounds + 1,
                        narration_bubbles=deepcopy(self.live_bubbles), narration_new_rolls=new_rolls.copy(),
                    )
                    self.store.checkpoint(job)
                    self.emit("dice_results", turn_id=job["id"], rolls=job["rolls"])
                elif new_rolls:
                    return False
                else:
                    self.deliver_bubble(job, state, event)
            return True

        async with aclosing(self.runner.narrate(state, segment_context, action, resolution)) as stream:
            async for chunk in stream:
                if not consume(parser.feed(chunk)):
                    break
            else:
                consume(parser.finish())
        return bool(new_rolls)

    def deliver_bubble(self, job, state, event):
        event = dict(event)
        kind = event.pop("type")
        if kind == "bubble_start":
            speaker = event["speaker_id"].lower()
            character = next((item for item in state["party"] + state["npcs"] if item["id"] == speaker), None)
            name = character["name"] if character else event["speaker_name"]
            event.update(speaker_id=speaker, name=name, speaker_name=name)
            self.live_bubbles.append({"bubble_id": event["bubble_id"], "speaker_id": speaker, "name": name, "text": ""})
            if job["mode"] == "ic" and self.store.setting("auto_images"):
                self.schedule_media(state, {speaker})
        elif kind == "bubble_delta":
            self.live_bubbles[-1]["text"] += event["delta"]
        self.emit(kind, turn_id=job["id"], **event)


def positive_id(value, *, allow_zero=False):
    if type(value) is not int or not int(not allow_zero) <= value <= 2**63 - 1:
        raise ValueError("回合编号无效。")
    return value
