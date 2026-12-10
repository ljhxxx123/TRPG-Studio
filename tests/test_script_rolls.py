import unittest

from server.script import ScriptParser


def parse(chunks, **options):
    parser = ScriptParser(**options)
    events = []
    for chunk in chunks:
        events.extend(parser.feed(chunk))
    events.extend(parser.finish())
    return parser, events


def bubble_content(events, bubble_id):
    return "".join(event["delta"] for event in events
                   if event["type"] == "bubble_delta" and event["bubble_id"] == bubble_id)


class ScriptRollTests(unittest.TestCase):
    def test_directives_close_active_bubble_without_exposing_control_lines(self):
        raw_first = '{"type":"check"}'
        raw_second = '{"type":"save"}'
        script = f"@guide|Guide\r\nBefore\r\n@rOlL {raw_first}\r@ROLL\t{raw_second}\nAfter"
        chunkings = ([script], list(script))
        for chunks in chunkings:
            with self.subTest(chunk_count=len(chunks)):
                parser, events = parse(chunks, start_index=4)
                self.assertEqual([event for event in events if event["type"] != "bubble_delta"], [
                    {"type": "bubble_start", "bubble_id": "b5", "speaker_id": "guide", "speaker_name": "Guide"},
                    {"type": "bubble_end", "bubble_id": "b5"},
                    {"type": "roll_request", "raw": raw_first},
                    {"type": "roll_request", "raw": raw_second},
                    {"type": "bubble_start", "bubble_id": "b6", "speaker_id": "guide", "speaker_name": "Guide"},
                    {"type": "bubble_end", "bubble_id": "b6"},
                ])
                self.assertEqual(bubble_content(events, "b5"), "Before")
                self.assertEqual(bubble_content(events, "b6"), "After")
                _, continued = parse(["Continued"], start_index=parser.bubble_index)
                self.assertEqual(continued[0]["bubble_id"], "b7")

    def test_unterminated_and_oversized_directives_never_become_dialogue(self):
        for terminator in ("", "\r", "\r\n"):
            with self.subTest(terminator=terminator):
                _, events = parse(["@RO", "LL {", "x" * 4096, "PRIVATE", terminator])
                self.assertEqual(events, [{"type": "roll_request", "raw": ""}])
        _, events = parse(["@ROLL " + "x" * 4096 + "\n@ROLL {}\nAfter"])
        self.assertEqual(events[:2], [
            {"type": "roll_request", "raw": ""},
            {"type": "roll_request", "raw": "{}"},
        ])
        self.assertEqual(bubble_content(events, "b1"), "After")

    def test_bare_and_invalid_directives_are_reported_to_the_caller(self):
        _, events = parse(["@ROLL\n@roll not JSON"])
        self.assertEqual(events, [
            {"type": "roll_request", "raw": ""},
            {"type": "roll_request", "raw": "not JSON"},
        ])

    def test_long_chunked_and_overflowed_directives_never_leak(self):
        raw = '{"summary":"' + '敌方先攻' * 300 + '"}'
        for body, expected in ((raw, raw), ("X" * 16385, "")):
            for ending in ("", "\r\n"):
                _, events = parse(["正文\n@DI", "RECTIVES " + body[:255], body[255:], ending])
                self.assertEqual(bubble_content(events, "b1"), "正文")
                self.assertEqual(events[-2:], [{"type": "bubble_end", "bubble_id": "b1"},
                                              {"type": "directives", "raw": expected}])
                self.assertEqual(sum(e["type"] == "bubble_start" for e in events), 1)

    def test_inline_roll_and_similar_speaker_marker_keep_existing_behavior(self):
        _, events = parse(["Say @ROLL {}\n@ROLL", "ER|Roller\nReply"])
        self.assertEqual(bubble_content(events, "b1"), "Say @ROLL {}")
        self.assertEqual(bubble_content(events, "b2"), "Reply")
        self.assertIn({"type": "bubble_start", "bubble_id": "b2",
                       "speaker_id": "roller", "speaker_name": "Roller"}, events)
        self.assertFalse(any(event["type"] == "roll_request" for event in events))
