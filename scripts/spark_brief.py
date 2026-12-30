#!/usr/bin/env python3
"""spark_brief.py — this minute's picture of the build, for Spark.

Plain English: Spark (spark_session.py) is handed a summary of the build when
its chat starts over, and a small tracker now and then after that. Anything
it is handed stays in its chat until the next reset, so the long lists are
not sent again and again. When Spark needs how things stand right now, it
runs this instead:

    ./venv/bin/python3 scripts/spark_brief.py            # all three
    ./venv/bin/python3 scripts/spark_brief.py flight     # sessions per project, who is waiting
    ./venv/bin/python3 scripts/spark_brief.py waiting    # each waiting session's questions and options
    ./venv/bin/python3 scripts/spark_brief.py handed     # what Spark passed on, and where each stands

It only reads. "What Spark passed on" is Spark's own record whoever runs this.

Touches: spark_session.py (`brief`).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import spark_session   # noqa: E402


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    which = argv[0] if argv else "all"
    # A bad word is refused with its reason and exit 2, like the other doors.
    try:
        print(spark_session.brief(spark_session.find_helper() or "", which))
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main())
