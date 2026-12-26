import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "examples")]

import refund_agent  # noqa: E402
import refund_agent_fixed  # noqa: E402
from agentflight import Diverged, Recorder, Replayer, load  # noqa: E402
from agentflight.cli import main  # noqa: E402


def never_run(*args, **kwargs):
    raise AssertionError("the real function ran during replay")


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.path = os.path.join(self.folder, "run.jsonl")
        refund_agent.SENT.clear()

    def record(self, run):
        with Recorder(self.path) as flight:
            return run(flight)


class Recording(Base):
    def test_every_call_is_written(self):
        self.record(refund_agent.run)
        names = [s["name"] for s in load(self.path)]
        self.assertEqual(names, ["decide", "lookup_order", "send_refund", "send_refund", "run_end"])
        self.assertEqual(load(self.path)[2]["error"]["type"], "TimeoutError")
        self.assertFalse(os.path.exists(self.path + ".pending"))

    def test_a_failed_run_is_marked(self):
        def run(flight):
            flight.tool(lambda: 1 / 0, name="divide")()

        with self.assertRaises(ZeroDivisionError):
            self.record(run)
        self.assertEqual(load(self.path)[-1]["error"]["type"], "ZeroDivisionError")

    def test_secrets_are_not_saved(self):
        self.record(lambda f: f.tool(lambda **kw: {"access_token": "abc123"}, name="login")(api_key="sk-xyz"))
        with open(self.path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("abc123", text)
        self.assertNotIn("sk-xyz", text)

    def test_token_counts_are_kept(self):
        self.record(lambda f: f.model(lambda: {"input_tokens": 12}, name="m")())
        self.assertEqual(load(self.path)[0]["output"], {"input_tokens": 12})

    def test_unsavable_result_is_still_on_the_record(self):
        with self.assertRaises(TypeError):
            self.record(lambda f: f.tool(lambda: object(), name="odd")())
        self.assertEqual(load(self.path)[0]["name"], "odd")
        self.assertIn("unsaved_output", load(self.path)[0])

    def test_unsavable_input_stops_before_the_call(self):
        ran = []
        with self.assertRaises(TypeError):
            self.record(lambda f: f.tool(lambda x: ran.append(1), name="t")(object()))
        self.assertEqual(ran, [])

    def test_killed_run_shows_where_it_stopped(self):
        code = (
            "import os, sys; sys.path.insert(0, sys.argv[1])\n"
            "from agentflight import Recorder\n"
            "with Recorder(sys.argv[2]) as f:\n"
            "    f.tool(lambda: os._exit(9), name='charge_card')()\n"
        )
        subprocess.run([sys.executable, "-c", code, ROOT, self.path], check=False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["show", self.path])
        self.assertIn("run did not finish", out.getvalue())
        self.assertIn("charge_card", out.getvalue())


class Replaying(Base):
    def test_replay_never_runs_the_real_functions(self):
        first = self.record(refund_agent.run)
        refund_agent.SENT.clear()
        self.assertEqual(Replayer(self.path).check(refund_agent.run), first)
        self.assertEqual(refund_agent.SENT, [])

    def test_changed_input_is_caught(self):
        self.record(lambda f: f.tool(lambda x: x, name="t")(1))
        with self.assertRaises(Diverged):
            Replayer(self.path).tool(never_run, name="t")(2)

    def test_stopping_early_is_caught_when_strict(self):
        self.record(refund_agent.run)
        with self.assertRaises(AssertionError):
            Replayer(self.path).check(refund_agent_fixed.run)

    def test_limit_fails_the_buggy_agent_and_passes_the_fixed_one(self):
        self.record(refund_agent.run)
        refund_agent.SENT.clear()
        flight = Replayer(self.path, strict=False, at_most={"send_refund": 1})
        with self.assertRaises(AssertionError):
            flight.check(refund_agent.run)
        self.assertEqual(flight.check(refund_agent_fixed.run)["status"], "needs a person")
        self.assertEqual(refund_agent.SENT, [])

    def test_catching_everything_cannot_hide_a_broken_rule(self):
        self.record(lambda f: f.tool(lambda: 1, name="wipe")())

        def run(flight):
            try:
                flight.tool(never_run, name="wipe")()
            except Exception:
                pass

        with self.assertRaises(AssertionError):
            Replayer(self.path, strict=False, never=["wipe"]).check(run)

    def test_stub_answers_a_new_call(self):
        self.record(lambda f: f.tool(lambda: 1, name="a")())
        flight = Replayer(self.path, strict=False, stubs={"b": lambda: 2})
        self.assertEqual(flight.check(lambda f: f.tool(never_run, name="b")()), 2)


class MakingTests(Base):
    def make(self, module, out):
        self.record(refund_agent.run)
        with contextlib.redirect_stdout(io.StringIO()):
            code = main(["maketest", self.path, "--agent", module + ":run", "--at-most", "send_refund=1",
                         "--out", out, "--root", os.path.join(ROOT, "examples")])
        self.assertEqual(code, 0)
        env = dict(os.environ, PYTHONPATH=ROOT)
        return subprocess.run([sys.executable, os.path.join(out, "test_flight_run.py")],
                              capture_output=True, text=True, env=env)

    def test_generated_test_fails_on_the_bug(self):
        result = self.make("refund_agent", os.path.join(self.folder, "a"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("the limit is 1", result.stderr)

    def test_generated_test_passes_on_the_fix(self):
        result = self.make("refund_agent_fixed", os.path.join(self.folder, "b"))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_clean_run_needs_a_rule(self):
        self.record(refund_agent.run)
        with contextlib.redirect_stderr(io.StringIO()):
            code = main(["maketest", self.path, "--agent", "refund_agent:run", "--out", self.folder])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
