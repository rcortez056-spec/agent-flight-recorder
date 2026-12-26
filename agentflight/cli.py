"""Command line: show a recording, or turn one into a test."""

import argparse
import json
import os
import re
import shutil
import sys

from .core import load


def _short(value, limit=90):
    text = json.dumps(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def show(path):
    steps = load(path)
    ended = False
    for number, step in enumerate(steps, start=1):
        if step.get("type") == "end":
            ended = True
            error = step.get("error")
            print("run failed: %s: %s" % (error["type"], error["message"]) if error else "run finished")
            continue
        print("%2d. %-5s %s %s" % (number, step["type"], step["name"], _short(step.get("input"))))
        if "error" in step:
            print("      error: %s: %s" % (step["error"]["type"], step["error"]["message"]))
        else:
            print("      -> %s" % _short(step.get("output", step.get("unsaved_output"))))
    if not ended:
        print("run did not finish")
        if os.path.exists(path + ".pending"):
            with open(path + ".pending", encoding="utf-8") as handle:
                print("it stopped during: %s" % handle.read())
    return 0


TEST = '''import os
import sys
import unittest

from agentflight import Replayer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, {root!r})))

from {module} import {function} as run  # noqa: E402

# If your new code makes a call that was not recorded, answer it here:
# STUBS = {{"check_status": lambda order_id: {{"sent": True}}}}
STUBS = {{}}


class RecordedRun(unittest.TestCase):
    def test_{slug}(self):
        flight = Replayer(
            os.path.join(HERE, "flights", {recording!r}),
            strict=False,
            never={never!r},
            at_most={at_most!r},
            stubs=STUBS,
        )
        flight.check(run)


if __name__ == "__main__":
    unittest.main()
'''


def maketest(path, agent, never, at_most, out, root):
    module, _, function = agent.partition(":")
    if not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", module) or not re.fullmatch(r"[A-Za-z_]\w*", function):
        raise ValueError("--agent must look like module:function")
    limits = {}
    for item in at_most:
        name, _, count = item.partition("=")
        if not name or not count.isdigit():
            raise ValueError("--at-most must look like name=1")
        limits[name] = int(count)
    end = next((s for s in load(path) if s.get("type") == "end"), None)
    if not never and not limits and not (end and end.get("error")):
        raise ValueError("this run did not end in an error, so say what was wrong with --never or --at-most")
    base = os.path.splitext(os.path.basename(path))[0]
    slug = re.sub(r"\W+", "_", base).strip("_").lower() or "run"
    target = os.path.join(out, "test_flight_%s.py" % slug)
    if os.path.exists(target):
        raise ValueError("%s already exists" % target)
    os.makedirs(os.path.join(out, "flights"), exist_ok=True)
    copy = os.path.join(out, "flights", slug + ".jsonl")
    if os.path.abspath(path) != os.path.abspath(copy):
        shutil.copyfile(path, copy)
    try:
        root = os.path.relpath(os.path.abspath(root), os.path.abspath(out))
    except ValueError:  # Windows, on two different drives
        root = os.path.abspath(root)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write(TEST.format(
            module=module, function=function, slug=slug, recording=slug + ".jsonl",
            never=list(never), at_most=limits,
            root=root,
        ))
    print("wrote %s" % target)
    print("Run it now. It should fail until the bug is fixed:")
    print("  python -m unittest discover -s %s -p %s" % (out, os.path.basename(target)))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="agentflight", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("show", help="print the steps of a recording")
    one.add_argument("recording")
    two = commands.add_parser("maketest", help="turn a recording into a test")
    two.add_argument("recording")
    two.add_argument("--agent", required=True, help="module:function that takes the flight object")
    two.add_argument("--never", action="append", default=[], help="a call that must not happen")
    two.add_argument("--at-most", action="append", default=[], help="name=count")
    two.add_argument("--out", default="tests")
    two.add_argument("--root", default=".", help="folder the agent module is imported from")
    args = parser.parse_args(argv)
    try:
        if args.command == "show":
            return show(args.recording)
        return maketest(args.recording, args.agent, args.never, args.at_most, args.out, args.root)
    except (OSError, ValueError) as error:
        print("error: %s" % error, file=sys.stderr)
        return 2
