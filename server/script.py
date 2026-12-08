"""Parse the line-oriented script protocol without buffering ordinary dialogue."""
import re


_HEADER = re.compile(r"@([a-zA-Z0-9_-]+)(?:\|([^\r\n]+))?")
_DM_PREFIX = re.compile(r"\A@DM(?:[ \t]*[:：]\s*|\s+|\Z)", re.IGNORECASE)
_PLAYER_IDS = {"player", "pc"}
_PLAYER_NAMES = {"玩家"}
_PORTRAIT_IDS = {"地下城主": "dm"}


def strip_dm_prefix(text: str) -> str:
    return _DM_PREFIX.sub("", text, count=1)


class ScriptParser:
    def __init__(self, aliases: dict[str, str] | None = None, *, player=None, waterdeep=True):
        self._speaker = ("dm", "地下城主")
        self._aliases = (_PORTRAIT_IDS if waterdeep else {}) | (aliases or {})
        self._player_ids = set(_PLAYER_IDS if waterdeep else {"pc", "player"})
        self._player_names = set(_PLAYER_NAMES if waterdeep else {"玩家"})
        if player:
            self._player_ids.add(player["id"])
            self._player_names.add(player["name"])
        self._bubble = None
        self._index = 0
        self._line_start = True
        self._candidate = ""
        self._pending_newlines = ""
        self._leading = ""
        self._pending_cr = False
        self._finished = False

    def _end(self, events):
        if self._bubble:
            events.append({"type": "bubble_end", "bubble_id": self._bubble})
            self._bubble = None

    def _segment(self, content, events):
        if self._speaker is None:
            return
        if self._bubble is None:
            if not content.strip():
                self._leading += content
                return
            content = (self._leading + content).lstrip("\n")
            self._leading = ""
            self._index += 1
            self._bubble = f"b{self._index}"
            speaker_id, speaker_name = self._speaker
            events.append({"type": "bubble_start", "bubble_id": self._bubble,
                           "speaker_id": speaker_id, "speaker_name": speaker_name})
        events.append({"type": "bubble_delta", "bubble_id": self._bubble, "delta": content})

    def _emit(self, content, events):
        if self._pending_newlines:
            self._segment(self._pending_newlines + content, events)
            self._pending_newlines = ""
        else:
            self._segment(content, events)

    def _close_candidate(self, events):
        candidate, self._candidate = self._candidate, ""
        match = _HEADER.fullmatch(candidate.rstrip(" \t"))
        if not match:
            if self._bubble is not None or strip_dm_prefix(candidate):
                self._emit(candidate, events)
            return False
        speaker_id, speaker_name = match.groups()
        speaker_id = speaker_id.lower()
        speaker_name = speaker_name.strip() if speaker_name else speaker_id
        speaker_id = self._aliases.get(speaker_name, speaker_id)
        self._pending_newlines = ""
        self._leading = ""
        self._end(events)
        if speaker_id in self._player_ids or speaker_name in self._player_names:
            self._speaker = None
        else:
            self._speaker = (speaker_id, "地下城主" if speaker_id == "dm" else speaker_name)
        return True

    def feed(self, chunk: str) -> list[dict]:
        if self._finished:
            raise ValueError("剧本流已结束")
        events = []
        if self._pending_cr:
            chunk = "\r" + chunk
        self._pending_cr = chunk.endswith("\r")
        if self._pending_cr:
            chunk = chunk[:-1]
        lines = chunk.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        for index, fragment in enumerate(lines):
            newline = index < len(lines) - 1
            if self._candidate or (self._line_start and fragment.startswith("@")):
                self._candidate += fragment
                # An inline @DM prefix can appear inside a character's own speech block.
                text = strip_dm_prefix(self._candidate) if self._bubble is None else self._candidate
                if text and text != self._candidate:
                    self._candidate = ""
                    self._emit(text, events)
                    if newline:
                        self._pending_newlines += "\n"
                elif newline:
                    if not self._close_candidate(events):
                        self._pending_newlines += "\n"
                elif len(self._candidate) > 256:
                    self._emit(self._candidate, events)
                    self._candidate = ""
            else:
                if fragment:
                    self._emit(fragment, events)
                if newline:
                    self._pending_newlines += "\n"
            if fragment or newline:
                self._line_start = newline
        return events

    def finish(self) -> list[dict]:
        if self._finished:
            return []
        events = self.feed("\n") if self._pending_cr else []
        if self._candidate:
            self._close_candidate(events)
        self._end(events)
        self._finished = True
        return events
