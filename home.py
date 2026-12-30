"""The home's devices — the smart-home things in the owner's place, and the
one way to read and change them.

Lights are the only kind today. Each device is a record

    {id, kind, label, ip, port, target, serial, product, capabilities}

kept in the data folder (store "home_devices"), so the address and what a
bulb can do are learned once by searching the network and then just used.
When a device stops answering at its address it is searched for again, once,
in case the router gave it a new one.

One driver per kind of device does the talking. LifxDriver uses the LIFX LAN
protocol in tools/ear/lifx_light.py (the same file the ear's status light
uses), over the local Wi-Fi, with no LIFX account or cloud. A second kind of
device later is one more driver class and one more entry in DRIVERS.

Two more things are kept beside the devices, each its own store:

  home_scenes      named light settings ("home colour", "aquarium"): which
                   light, and what to set it to. apply_scene() sets them.
  home_schedules   timers: a light (or a scene) on at a time of day for so
                   many hours, then off. run_schedules() is asked once a
                   minute (cron runs `scripts/house.py tick`) and acts only
                   at the edges — the switch-on and the switch-off — so a
                   light she changes by hand in between is left as she put it. A switch-on missed while this machine was off
                   happens late, as long as the on-hours aren't over.

Who uses this:
  routes/home.py     the light page's doors (/api/home/lights)
  scripts/house.py   the house fairy's only hands, from the command line,
                     and the minute tick that runs the timers

Nothing here knows any room or bulb name: those come from the network (the
labels set in the LIFX app) and the owner's own notes in the vault.

Prompt that produced this (technical part): "a home bot ... that loads all
of the context for the lights and other smart home tech in my apartment
(starting with the lights). ... there's 2 of them. ... Dupe the lifx
adjuster thingy as well for a page in the exocortex."
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import store
from tools.ear import lifx_light

STORE_NAME = "home_devices"
SCENES = "home_scenes"
SCHEDULES = "home_schedules"
# A switch-on missed while this machine was off still happens, however late,
# as long as it is still inside the on-hours (the aquarium's day matters more
# than the hour); a switch-off is always caught up too.
FADE_MS = 400            # a change eases in over this long unless asked otherwise

# Colour names the fairy (and anyone typing) can use, as hue degrees and
# saturation. "warm" and "cool" are whites, given as kelvin instead.
COLOUR_NAMES = {
    "red": (0, 1.0), "orange": (30, 1.0), "amber": (40, 0.9), "yellow": (55, 1.0),
    "green": (120, 1.0), "teal": (175, 0.8), "cyan": (185, 1.0), "blue": (230, 1.0),
    "purple": (275, 0.9), "violet": (280, 0.8), "magenta": (300, 1.0), "pink": (330, 0.6),
}
WHITE_NAMES = {"candle": 1500, "warm": 2700, "soft": 3000, "neutral": 4000, "daylight": 5500, "cool": 6500}


class DeviceError(Exception):
    """A device asked for doesn't exist, or can't be reached."""


class LifxDriver:
    """LIFX bulbs on the local network. `broadcast` is where discovery asks;
    the tests point it at a pretend bulb on this machine."""

    kind = "lifx"
    broadcast = ("255.255.255.255", lifx_light.PORT)

    def discover(self) -> list:
        """Every LIFX bulb that answers, as device records."""
        found = []
        for bulb in lifx_light.discover(timeout=1.0, address=self.broadcast):
            try:
                product = lifx_light.read_product(bulb)
            except OSError:
                product = None
            found.append({"id": bulb["serial"].replace(":", ""), "kind": self.kind,
                          "label": bulb["label"] or bulb["serial"], "ip": bulb["ip"], "port": bulb["port"],
                          "target": bulb["target"], "serial": bulb["serial"], "product": product,
                          "capabilities": lifx_light.capabilities(product)})
        return found

    def state(self, device: dict) -> dict:
        """{power, hue, saturation, brightness, kelvin} as the bulb has them now."""
        state = lifx_light.read_state(device)
        state.pop("label", None)
        return state

    def set(self, device: dict, power=None, hue=None, saturation=None, brightness=None, kelvin=None,
            duration_ms: int = FADE_MS) -> dict:
        """Change any part of a bulb's light; returns the state it is going
        to. Not read back: during the fade a bulb reports the halfway point
        (an "off" still shows as on for a moment), so the answer is what was
        sent, built on what the bulb said just before.

        Fill in what wasn't asked for from the bulb itself: LIFX sets the
        whole colour at once (hue, saturation, brightness, warmth), so a
        change to one part re-sends the others as they are. Two rules make
        it behave like the LIFX app: asking for a warmth alone means white
        light (saturation 0), and asking for a hue on a white bulb means
        full colour. Asking for brightness on a bulb that is off turns it
        on. A white-only bulb ignores hue and saturation."""
        caps = device.get("capabilities") or lifx_light.capabilities(device.get("product"))
        if not caps.get("colour"):
            hue = saturation = None
        wants_colour = any(value is not None for value in (hue, saturation, brightness, kelvin))
        current = self.state(device)
        after = dict(current)
        if wants_colour:
            if kelvin is not None and hue is None and saturation is None:
                saturation = 0.0
            if hue is not None and saturation is None and current["saturation"] == 0:
                saturation = 1.0
            if kelvin is not None:
                kelvin = max(caps["kelvin_min"], min(caps["kelvin_max"], int(kelvin)))
            after.update(hue=current["hue"] if hue is None else float(hue) % 360,
                         saturation=current["saturation"] if saturation is None else _unit(saturation),
                         brightness=current["brightness"] if brightness is None else _unit(brightness),
                         kelvin=current["kelvin"] if kelvin is None else kelvin)
            lifx_light.set_colour(device, after["hue"], after["saturation"], after["brightness"], after["kelvin"],
                                  duration_ms)
            if power is None and brightness is not None and brightness > 0 and not current["power"]:
                power = True
        if power is not None:
            lifx_light.set_power(device, bool(power), duration_ms)
            after["power"] = bool(power)
        return after


DRIVERS = {"lifx": LifxDriver()}


def _unit(value) -> float:
    return max(0.0, min(1.0, float(value)))


# ---------------------------------------------------------------------------
# The registry: which devices there are, found by searching once.
# ---------------------------------------------------------------------------

def discover() -> list:
    """Search the network for every kind of device and remember what
    answered. A device that didn't answer this time is kept as it was (it
    may just be switched off at the wall)."""
    found = [device for driver in DRIVERS.values() for device in driver.discover()]
    with store.mutate(STORE_NAME, {}) as registry:
        devices = registry.setdefault("devices", {})
        for device in found:
            devices[device["id"]] = {**devices.get(device["id"], {}), **device}
        return sorted(devices.values(), key=lambda d: d["label"].lower())


def devices() -> list:
    """Every known device, searching the network the first time."""
    known = (store.read(STORE_NAME, {}) or {}).get("devices") or {}
    if not known:
        return discover()
    return sorted(known.values(), key=lambda d: d["label"].lower())


def _words(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def find(name: str) -> list:
    """The devices a name means: "all" (or "both", "every") is all of them;
    otherwise an id, an exact label, or a label containing the words, in
    that order. Raises DeviceError naming what there is when nothing fits."""
    known = devices()
    wanted = _words(name)
    if wanted in ("all", "both", "every", "everything", "all lights", "lights"):
        return known
    for test in (lambda d: d["id"] == name, lambda d: _words(d["label"]) == wanted,
                 lambda d: wanted and wanted in _words(d["label"])):
        matches = [d for d in known if test(d)]
        if matches:
            return matches
    raise DeviceError(f"no light called {name!r}; there is " + ", ".join(d["label"] for d in known)
                      if known else "no lights found on the network")


def _with_rediscovery(device: dict, call):
    """Run `call(device)`; if the device doesn't answer, search the network
    once for its new address and try again."""
    try:
        return call(device)
    except OSError:
        fresh = {d["id"]: d for d in discover()}.get(device["id"])
        if not fresh or (fresh["ip"], fresh.get("port")) == (device["ip"], device.get("port")):
            raise DeviceError(f"{device['label']} isn't answering (is it switched off at the wall?)")
        try:
            return call(fresh)
        except OSError:
            raise DeviceError(f"{device['label']} isn't answering (is it switched off at the wall?)")


def describe(device: dict) -> dict:
    """One device for the page or the fairy: what it is, what it can do and,
    if it answers, what it is showing now."""
    out = {key: device[key] for key in ("id", "kind", "label", "capabilities")}
    try:
        out["state"] = _with_rediscovery(device, DRIVERS[device["kind"]].state)
        out["reachable"] = True
    except DeviceError as exc:
        out["state"], out["reachable"], out["error"] = None, False, str(exc)
    return out


def lights() -> list:
    return [describe(device) for device in devices()]


def change(name: str, **changes) -> list:
    """Change every device `name` means (see find); returns each one as
    describe() would show it after, with an `error` where one didn't answer."""
    results = []
    for device in find(name):
        out = {key: device[key] for key in ("id", "kind", "label", "capabilities")}
        try:
            out["state"] = _with_rediscovery(device, lambda d: DRIVERS[d["kind"]].set(d, **changes))
            out["reachable"] = True
        except DeviceError as exc:
            out["state"], out["reachable"], out["error"] = None, False, str(exc)
        results.append(out)
    return results


def colour_from_name(word: str):
    """A colour word as changes: {"hue", "saturation"} for a colour,
    {"kelvin"} for a white, or a bare number taken as hue degrees. None if
    the word means nothing here."""
    word = _words(word)
    if word in COLOUR_NAMES:
        hue, saturation = COLOUR_NAMES[word]
        return {"hue": hue, "saturation": saturation}
    if word in WHITE_NAMES or word in ("white", "warm white", "cool white"):
        return {"kelvin": WHITE_NAMES.get(word.replace(" white", ""), 4000)}
    try:
        return {"hue": float(word) % 360, "saturation": 1.0}
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Scenes: named light settings.
# ---------------------------------------------------------------------------

_CHANGE_KEYS = ("power", "hue", "saturation", "brightness", "kelvin")


def _slug(name: str) -> str:
    return _words(name).replace(" ", "-")


def scenes() -> dict:
    return (store.read(SCENES, {}) or {}).get("scenes") or {}


def save_scene(name: str, light: str, **changes) -> dict:
    """Remember a named setting: `light` (a name, or "all") and what to set
    it to. The light must exist now, so a typo is caught when it's saved,
    not the morning it's used."""
    find(light)
    kept = {key: changes[key] for key in _CHANGE_KEYS if changes.get(key) is not None}
    if not kept:
        raise DeviceError("a scene needs something to set: on/off, brightness, warmth or a colour")
    scene = {"name": name.strip(), "light": light, "changes": kept}
    with store.mutate(SCENES, {}) as data:
        data.setdefault("scenes", {})[_slug(name)] = scene
    return scene


def remove_scene(name: str) -> bool:
    with store.mutate(SCENES, {}) as data:
        return data.setdefault("scenes", {}).pop(_slug(name), None) is not None


def apply_scene(name: str, duration_ms: int = FADE_MS) -> list:
    scene = scenes().get(_slug(name))
    if scene is None:
        known = ", ".join(s["name"] for s in scenes().values())
        raise DeviceError(f"no scene called {name!r}" + (f"; there is {known}" if known else "; none saved yet"))
    changes = dict(scene["changes"])
    changes.setdefault("power", True)
    return change(scene["light"], duration_ms=duration_ms, **changes)


# ---------------------------------------------------------------------------
# Schedules: on at a time of day for so many hours, then off.
# ---------------------------------------------------------------------------

def _clock_time(text: str):
    """"10", "10:00", "10am", "9:30 pm" -> (hour, minute)."""
    match = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?\s*", str(text).lower())
    if not match:
        raise DeviceError(f"don't understand the time {text!r}; try 10:00 or 10am")
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    if match.group(3):
        hour = hour % 12 + (12 if match.group(3).startswith("p") else 0)
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise DeviceError(f"{text!r} isn't a time of day")
    return hour, minute


def schedules() -> dict:
    return (store.read(SCHEDULES, {}) or {}).get("schedules") or {}


def add_schedule(light: str, on_at: str, hours: float, scene: str | None = None, **changes) -> dict:
    """A light on every day at `on_at` for `hours`, then off. What it is set
    to when it comes on is a scene (by name) or the changes given here; with
    neither, it just comes on as it last was. Returns the schedule."""
    if scene is not None and _slug(scene) not in scenes():
        raise DeviceError(f"no scene called {scene!r}")
    find(light)
    hour, minute = _clock_time(on_at)
    if not 0 < float(hours) <= 24:
        raise DeviceError("hours must be more than 0 and at most 24")
    kept = {key: changes[key] for key in _CHANGE_KEYS if changes.get(key) is not None}
    with store.mutate(SCHEDULES, {}) as data:
        table = data.setdefault("schedules", {})
        number = 1 + max([int(key) for key in table] or [0])
        schedule = {"id": str(number), "light": light, "on_at": f"{hour:02d}:{minute:02d}", "hours": float(hours),
                    "scene": scene, "changes": kept}
        table[schedule["id"]] = schedule
    return schedule


def remove_schedule(schedule_id: str) -> bool:
    with store.mutate(SCHEDULES, {}) as data:
        data.setdefault("fired", {}).pop(str(schedule_id), None)
        return data.setdefault("schedules", {}).pop(str(schedule_id), None) is not None


def describe_schedule(schedule: dict) -> str:
    """"#1 Lamp: on at 10:00 for 7 hours (scene aquarium)"."""
    hours = schedule["hours"]
    hours_text = f"{int(hours)}" if float(hours).is_integer() else f"{hours:g}"
    what = f" (scene {schedule['scene']})" if schedule.get("scene") else ""
    return f"#{schedule['id']} {schedule['light']}: on at {schedule['on_at']} for {hours_text} hours{what}"


def _windows(schedule: dict, now: datetime):
    """The on-off windows that could matter now: the one that began today
    and yesterday's (which may run past midnight)."""
    hour, minute = _clock_time(schedule["on_at"])
    for days_back in (1, 0):
        start = (now - timedelta(days=days_back)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        yield start, start + timedelta(hours=float(schedule["hours"]))


def run_schedules(now: datetime | None = None) -> list:
    """Do whatever a schedule says is due, once: switch a light on at the
    start of its window and off at the end. Remembers what it has done (in
    the same store, under "fired"), so asking every minute does each thing
    once, and a light she changed by hand in between is left alone. Returns
    one line per thing done."""
    now = now or datetime.now()
    done = []
    data = store.read(SCHEDULES, {}) or {}
    before = data.get("fired") or {}
    fired = {key: dict(value) for key, value in before.items()}     # a copy, so a change shows against `before`
    for schedule in (data.get("schedules") or {}).values():
        marks = fired.get(schedule["id"]) or {}
        for start, end in _windows(schedule, now):
            key = start.date().isoformat()
            if start <= now < end and not marks.get(f"on:{key}"):
                marks[f"on:{key}"] = now.isoformat(timespec="seconds")
                done.append(_switch_on(schedule))
            elif now >= end and marks.get(f"on:{key}") and not marks.get(f"off:{key}"):
                marks[f"off:{key}"] = now.isoformat(timespec="seconds")
                done.append(_switch_off(schedule))
        # Only the last few days' marks are worth keeping.
        cutoff = (now - timedelta(days=3)).date().isoformat()
        fired[schedule["id"]] = {k: v for k, v in marks.items() if k.split(":", 1)[1] >= cutoff}
    if fired != before:
        with store.mutate(SCHEDULES, {}) as stored:
            stored["fired"] = {key: value for key, value in fired.items() if key in (stored.get("schedules") or {})}
    return done


def _switch_on(schedule: dict) -> str:
    try:
        if schedule.get("scene"):
            results = apply_scene(schedule["scene"], duration_ms=2000)
        else:
            results = change(schedule["light"], power=True, duration_ms=2000, **(schedule.get("changes") or {}))
    except DeviceError as exc:
        return f"{describe_schedule(schedule)}: couldn't switch on ({exc})"
    missing = [light["label"] for light in results if not light.get("reachable")]
    return f"{describe_schedule(schedule)}: switched on" + (f" (not answering: {', '.join(missing)})" if missing else "")


def _switch_off(schedule: dict) -> str:
    light = schedule["light"]
    if schedule.get("scene"):
        light = (scenes().get(_slug(schedule["scene"])) or {}).get("light", light)
    try:
        results = change(light, power=False, duration_ms=2000)
    except DeviceError as exc:
        return f"{describe_schedule(schedule)}: couldn't switch off ({exc})"
    missing = [item["label"] for item in results if not item.get("reachable")]
    return f"{describe_schedule(schedule)}: switched off" + (f" (not answering: {', '.join(missing)})" if missing else "")
