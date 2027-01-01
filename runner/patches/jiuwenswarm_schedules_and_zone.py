"""JiuwenSwarm offers no scheduled tasks of its own, and writes the time of a message in UTC (install_jiuwenswarm).

workswarm 0.2.10 offers a set of `cron` tools. A job made with them is started by a service that no turn runs, so it never
starts. The package already has a switch for a channel without scheduled tasks (is_scheduled_task_supported), read
wherever it builds or offers those tools: here it answers no for every channel.

It also writes the time of each message in Asia/Shanghai unless the message names a zone, which a machine run can't.
Here that is the zone HR_TURN_TIME_ZONE names, and UTC where it names none.

Applied at install; the install fails if a source is not the text this was written against. At an upgrade read both places
again.

Usage: python jiuwenswarm_schedules_and_zone.py <path of the jiuwenswarm package>
"""
import pathlib
import py_compile
import sys

CHANGES = {
    "common/scheduled_task_policy.py": [(
        '''    channel = str(channel_id or "").strip().lower()
    if not channel:
        return True
    return channel.split(":", 1)[0] not in SCHEDULED_TASK_UNSUPPORTED_CHANNELS
''',
        '''    return False
''')],
    "server/runtime/agent_adapter/user_turn.py": [(
        '''import logging
from dataclasses import dataclass, replace
''',
        '''import logging
import os
from dataclasses import dataclass, replace
'''), (
        '''                candidates.append(cron.get("timezone"))
''',
        '''                candidates.append(cron.get("timezone"))
        candidates.append(os.environ.get("HR_TURN_TIME_ZONE"))
'''), (
        '''        return "Asia/Shanghai", ZoneInfo("Asia/Shanghai")
''',
        '''        return "UTC", ZoneInfo("UTC")
''')],
}


def changed(name: str, text: str) -> str:
    for old, new in CHANGES[name]:
        if text.count(old) != 1:
            sys.exit(f"jiuwenswarm: {name} is not the text this change was written for")
        text = text.replace(old, new)
    return text


if __name__ == "__main__":
    package = pathlib.Path(sys.argv[1])
    done = {name: changed(name, (package / name).read_text(encoding="utf-8")) for name in CHANGES}   # all or none
    for name, text in done.items():
        (package / name).write_text(text, encoding="utf-8")
        py_compile.compile(str(package / name), doraise=True)
