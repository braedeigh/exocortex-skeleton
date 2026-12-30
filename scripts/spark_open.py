#!/usr/bin/env python3
"""spark_open.py — make sure Spark's session exists, and print its id.

Plain English: Spark is the one persistent chat the owner talks to about the
build, which passes her words on to the sessions that do the work
(spark_session.py). It is made the first time anything asks for it; this
script is the way to ask by hand, once, after installing — and to find its id
afterwards. Running it again changes nothing and prints the same id.

    ./venv/bin/python3 scripts/spark_open.py

Touches: spark_session.py (ensure_helper), the session index it writes to.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import spark_session   # noqa: E402


def main():
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # scripts.
    import runtime_sensor
    runtime_sensor.attach()
    existed = spark_session.find_helper()
    conv_id = spark_session.ensure_helper()
    print(f"{conv_id}  ({'already there' if existed else 'made now'})"
          f" — open it at /observatory/{conv_id}")


if __name__ == "__main__":
    main()
