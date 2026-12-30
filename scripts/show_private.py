#!/usr/bin/env python3
"""show_private.py — how an agent puts files on the owner's screen without seeing them.

Plain English: when she asks to see a file (a photo of a document, a PDF),
don't Read it, open it or describe it. Run this with the files. They're put
in memory for a few minutes (private_views.py) and an orange card appears on
her page; she opens it, looks, saves what she wants to her phone, and Done
deletes them. This prints only an id and how many files: nothing from inside
them ever comes back to you.

    ./venv/bin/python3 scripts/show_private.py --label "Driver's license?" a.jpg b.pdf
    ... | ./venv/bin/python3 scripts/show_private.py --label "..." --tar -
    ./venv/bin/python3 scripts/show_private.py --sweep      # cron: delete expired views

`--tar -` reads a tar stream on stdin: one folder per file, holding the file
and, if there is one, its preview as `thumb.jpg` (how a file arrives from
another computer, see the vault's scripts/macbook_fetch.py).

Touches: private_views.py.

Prompt that produced it: "tell Claude to like, pull up my drivers license
picture or like whatever document from my computer and send it to my phone
or otherwise display it."
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKELETON = os.path.dirname(HERE)
if SKELETON not in sys.path:
    sys.path.insert(0, SKELETON)

import private_views  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Show files on the owner's screen for a few minutes; you never see them.")
    parser.add_argument("files", nargs="*", help="files on this machine to show")
    parser.add_argument("--label", default="", help="one line on the card: what these are")
    parser.add_argument("--tar", metavar="-", help="read the files as a tar stream from stdin")
    parser.add_argument("--sweep", action="store_true", help="delete expired views and stop")
    args = parser.parse_args(argv)

    if args.sweep:
        private_views.sweep()
        return 0
    conv = os.environ.get("EXOCORTEX_CONV_ID", "")
    try:
        if args.tar == "-":
            view = private_views.stage_tar(sys.stdin.buffer, args.label, conv)
        elif args.files:
            view = private_views.stage_files(args.files, args.label, conv)
        else:
            parser.error("name some files, or pass --tar -")
    except private_views.Refused as refusal:
        print(str(refusal), file=sys.stderr)
        return 1
    minutes = round((view["expires"] - view["created"]) / 60)
    print(f"showing {len(view['items'])} file(s) as view {view['id']}: an orange card on the "
          f"owner's page, gone in {minutes} minutes or when she presses Done. "
          "Don't open, Read or describe the files.")
    return 0


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main())
