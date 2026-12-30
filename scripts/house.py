#!/usr/bin/env python3
"""The house fairy's hands: read and change the lights from the command line.

The house fairy (claude-commands/house.md) can run only this script, so
everything it can do to the home is here, and each run prints one plain
line saying what happened. A person can run it the same way.

    house.py lights                         every light: on/off, brightness, colour
    house.py set all --off                  turn every light off
    house.py set lamp --brightness 30       dim one light (finds it by name)
    house.py set "living room" --colour warm --fade 2000
    house.py set all --on --kelvin 2700 --brightness 60
    house.py discover                       search the network again

    house.py scene save "home colour" "living room" --colour amber --brightness 50
    house.py scene apply "home colour"      set the lights the way the scene says
    house.py scenes                         every scene saved
    house.py scene remove "home colour"

    house.py schedule add lamp --on-at 10:00 --hours 7 --kelvin 6500 --brightness 100
    house.py schedule add lamp --on-at 10am --hours 7 --scene aquarium
    house.py schedules                      every timer
    house.py schedule remove 1
    house.py tick                           do what the timers say is due (cron, every minute)

`--colour` takes a colour word (red, amber, blue, pink…), a white (warm,
soft, neutral, daylight, cool, candle) or a hue in degrees. The lights
themselves are found and driven by home.py.

Prompt that produced this (technical part): a home fairy that acts on what
she asks ("dim the bedroom", "make it warm", "lights off"), with one tool
call per request where possible.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import home  # noqa: E402


def describe_light(light: dict) -> str:
    """One light in a few words: "Lamp: on, 40%, warm white 2700K"."""
    if not light.get("reachable"):
        return f"{light['label']}: not answering"
    state = light["state"]
    if not state["power"]:
        return f"{light['label']}: off"
    if state["saturation"] < 0.05:
        colour = f"white {state['kelvin']}K"
    else:
        colour = f"hue {round(state['hue'])}, saturation {round(state['saturation'] * 100)}%"
    return f"{light['label']}: on, {round(state['brightness'] * 100)}%, {colour}"


def add_light_options(parser, power: bool = True):
    """The options that say what a light should look like, shared by set,
    scene save and schedule add."""
    if power:
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--on", dest="power", action="store_const", const=True)
        group.add_argument("--off", dest="power", action="store_const", const=False)
    parser.add_argument("--brightness", type=float, help="0-100")
    parser.add_argument("--kelvin", type=int, help="white warmth, e.g. 2700 warm to 6500 cool")
    parser.add_argument("--colour", "--color", help="a colour word, a white, or a hue in degrees")
    parser.add_argument("--saturation", type=float, help="0-100")


def light_changes(args) -> dict:
    """The light options as home.change() takes them (0..1 for the
    percentages, a colour word turned into hue or warmth). Raises
    home.DeviceError for a colour word it doesn't know."""
    changes = {"power": getattr(args, "power", None), "kelvin": args.kelvin}
    if args.brightness is not None:
        changes["brightness"] = max(0.0, min(100.0, args.brightness)) / 100
    if args.saturation is not None:
        changes["saturation"] = max(0.0, min(100.0, args.saturation)) / 100
    if args.colour:
        named = home.colour_from_name(args.colour)
        if named is None:
            raise home.DeviceError(f"don't know the colour {args.colour!r}; try a word like warm, amber, blue, "
                                   "or a hue number")
        changes.update({key: value for key, value in named.items() if changes.get(key) is None})
    return {key: value for key, value in changes.items() if value is not None}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read and change the home's lights.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("lights", help="every light and what it is showing")
    commands.add_parser("discover", help="search the network for lights again")
    setter = commands.add_parser("set", help="change one light, or all")
    setter.add_argument("light", help='a light\'s name, or "all"')
    add_light_options(setter)
    setter.add_argument("--fade", type=int, default=home.FADE_MS, help="milliseconds to ease into it")

    commands.add_parser("scenes", help="every scene saved")
    scene = commands.add_parser("scene", help="save, apply or remove a named light setting")
    scene_commands = scene.add_subparsers(dest="scene_command", required=True)
    save = scene_commands.add_parser("save")
    save.add_argument("name")
    save.add_argument("light", help='a light\'s name, or "all"')
    add_light_options(save)
    apply = scene_commands.add_parser("apply")
    apply.add_argument("name")
    apply.add_argument("--fade", type=int, default=1000)
    scene_commands.add_parser("remove").add_argument("name")

    commands.add_parser("schedules", help="every timer")
    schedule = commands.add_parser("schedule", help="add or remove a daily timer")
    schedule_commands = schedule.add_subparsers(dest="schedule_command", required=True)
    add = schedule_commands.add_parser("add")
    add.add_argument("light", help='a light\'s name, or "all"')
    add.add_argument("--on-at", required=True, help="time of day it comes on, e.g. 10:00 or 10am")
    add.add_argument("--hours", type=float, required=True, help="how long it stays on")
    add.add_argument("--scene", help="a saved scene to switch on to")
    add_light_options(add, power=False)
    schedule_commands.add_parser("remove").add_argument("id")
    commands.add_parser("tick", help="do whatever the timers say is due now (cron runs this every minute)")
    args = parser.parse_args(argv)

    try:
        if args.command == "discover":
            found = home.discover()
            print("found: " + (", ".join(d["label"] for d in found) or "nothing"))
            return 0
        if args.command == "lights":
            print("; ".join(describe_light(light) for light in home.lights()) or "no lights found")
            return 0
        if args.command == "scenes":
            saved = home.scenes().values()
            print("; ".join(f"{s['name']}: {s['light']} {s['changes']}" for s in saved) or "no scenes saved")
            return 0
        if args.command == "scene" and args.scene_command == "save":
            saved = home.save_scene(args.name, args.light, **light_changes(args))
            print(f"saved scene {saved['name']!r} for {saved['light']}")
            return 0
        if args.command == "scene" and args.scene_command == "remove":
            print("removed" if home.remove_scene(args.name) else f"no scene called {args.name!r}")
            return 0
        if args.command == "scene":
            results = home.apply_scene(args.name, duration_ms=args.fade)
        elif args.command == "schedules":
            print("; ".join(home.describe_schedule(s) for s in home.schedules().values()) or "no timers")
            return 0
        elif args.command == "schedule" and args.schedule_command == "add":
            made = home.add_schedule(args.light, args.on_at, args.hours, scene=args.scene, **light_changes(args))
            print(f"timer set: {home.describe_schedule(made)}, every day")
            return 0
        elif args.command == "schedule":
            print("removed" if home.remove_schedule(args.id) else f"no timer #{args.id}")
            return 0
        elif args.command == "tick":
            for line in home.run_schedules():
                print(line, flush=True)
            return 0
        else:
            changes = light_changes(args)
            if not changes:
                print("nothing to change: give --on, --off, --brightness, --kelvin or --colour", file=sys.stderr)
                return 2
            results = home.change(args.light, duration_ms=args.fade, **changes)
    except home.DeviceError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("now " + "; ".join(describe_light(light) for light in results))
    return 0 if all(light.get("reachable") for light in results) else 1


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main())
