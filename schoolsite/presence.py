"""Who is online and who is typing. In-memory only: presence is per server process,
so a single-process host (how run.py serves the site) is the supported setup."""
import time

ONLINE_TTL = 90.0
TYPING_TTL = 8.0

_online = {}
_typing = {}


def now():
    return time.monotonic()


def _prune(moment):
    for key, seen in list(_online.items()):
        if moment - seen > ONLINE_TTL:
            del _online[key]
    for key, (seen, _name) in list(_typing.items()):
        if moment - seen > TYPING_TTL:
            del _typing[key]


def touch(key):
    moment = now()
    _prune(moment)
    _online[key] = moment


def is_online(key):
    _prune(now())
    return key in _online


def online_keys():
    _prune(now())
    return set(_online)


def typing(thread_id, key, name):
    moment = now()
    _prune(moment)
    _typing[(thread_id, key)] = (moment, name)


def typing_names(thread_id, allowed):
    _prune(now())
    return [name for (tid, key), (_seen, name) in _typing.items()
            if tid == thread_id and key in allowed]


def forget(key):
    _online.pop(key, None)
    for pair in [pair for pair in _typing if pair[1] == key]:
        _typing.pop(pair, None)


def reset():
    _online.clear()
    _typing.clear()
