"""Arithmetic for precise campaign timestamps."""

import re


CLOCK = re.compile(
    r"(?P<season>[^·\r\n]*?)第\s*(?P<day>[1-9][0-9]{0,17})\s*日\s*·\s*"
    r"(?P<hour>[01][0-9]|2[0-3]):(?P<minute>[0-5][0-9])(?::(?P<second>[0-5][0-9]))?"
)
SECONDS_PER_DAY = 86400
MAX_ELAPSED_SECONDS = 2**53 - 1
MAX_TIME_REASON = 300


def advance_time(timestamp, elapsed):
    match = CLOCK.fullmatch(timestamp) if isinstance(timestamp, str) else None
    if not match or not elapsed:
        return timestamp
    day = int(match["day"])
    second = int(match["hour"]) * 3600 + int(match["minute"]) * 60 + int(match["second"] or 0)
    days, second = divmod(second + elapsed, SECONDS_PER_DAY)
    hour, second = divmod(second, 3600)
    minute, second = divmod(second, 60)
    result = f"{match['season'].strip()}第 {day + days} 日 · {hour:02}:{minute:02}"
    return f"{result}:{second:02}" if second else result
