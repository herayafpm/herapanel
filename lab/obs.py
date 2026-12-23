"""Structured JSON-lines events for the pilot agent and its workers.

Events go to stderr (systemd journal). Never pass request payloads, tokens,
passwords or file contents in fields.
"""
import json
import os
import sys
import time


def event(level, name, **fields):
    record = {'ts': int(time.time()), 'level': level, 'event': name, 'pid': os.getpid()}
    record.update(fields)
    try:
        print(json.dumps(record, ensure_ascii=False, default=str), file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass
