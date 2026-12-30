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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read and change the home's lights.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("lights", help="every light and what it is showing")
    commands.add_parser("discover", help="search the network for lights again")
    setter = commands.add_parser("set", help="change one light, or all")
    setter.add_argument("light", help='a light\'s name, or "all"')
    power = setter.add_mutually_exclusive_group()
    power.add_argument("--on", dest="power", action="store_const", const=True)
    power.add_argument("--off", dest="power", action="store_const", const=False)
    setter.add_argument("--brightness", type=float, help="0-100")
    setter.add_argument("--kelvin", type=int, help="white warmth, e.g. 2700 warm to 6500 cool")
    setter.add_argument("--colour", "--color", help="a colour word, a white, or a hue in degrees")
    setter.add_argument("--saturation", type=float, help="0-100")
    setter.add_argument("--fade", type=int, default=home.FADE_MS, help="milliseconds to ease into it")
    args = parser.parse_args(argv)

    try:
        if args.command == "discover":
            found = home.discover()
            print("found: " + (", ".join(d["label"] for d in found) or "nothing"))
            return 0
        if args.command == "lights":
            print("; ".join(describe_light(light) for light in home.lights()) or "no lights found")
            return 0
        changes = {"power": args.power, "kelvin": args.kelvin, "duration_ms": args.fade}
        if args.brightness is not None:
            changes["brightness"] = max(0.0, min(100.0, args.brightness)) / 100
        if args.saturation is not None:
            changes["saturation"] = max(0.0, min(100.0, args.saturation)) / 100
        if args.colour:
            named = home.colour_from_name(args.colour)
            if named is None:
                print(f"don't know the colour {args.colour!r}; try a word like warm, amber, blue, or a hue number",
                      file=sys.stderr)
                return 2
            changes.update({key: value for key, value in named.items() if changes.get(key) is None})
        if all(value is None for key, value in changes.items() if key != "duration_ms"):
            print("nothing to change: give --on, --off, --brightness, --kelvin or --colour", file=sys.stderr)
            return 2
        results = home.change(args.light, **changes)
    except home.DeviceError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("now " + "; ".join(describe_light(light) for light in results))
    return 0 if all(light.get("reachable") for light in results) else 1


if __name__ == "__main__":
    sys.exit(main())
