"""The recorder and the replayer. Standard library only."""

import builtins
import functools
import inspect
import json
import os

REDACTED = "[redacted]"
SECRET_NAMES = ("api_key", "apikey", "token", "password", "secret", "authorization")


class Diverged(Exception):
    """The code asked for something the recording cannot answer, or broke a rule."""


class ReplayedError(Exception):
    """A recorded error whose type is not a Python built-in."""


def _is_secret(key):
    key = str(key).lower().replace("-", "_")
    return any(key == name or key.endswith("_" + name) for name in SECRET_NAMES)


def _redact(value):
    if isinstance(value, dict):
        return {k: REDACTED if _is_secret(k) else _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _as_json(value, what):
    """Return value as it will look after a trip through JSON."""
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as error:
        raise TypeError("%s cannot be saved as JSON: %s" % (what, error)) from None


def _call_input(args, kwargs, name):
    value = {}
    if args:
        value["args"] = list(args)
    if kwargs:
        value["kwargs"] = kwargs
    return _redact(_as_json(value, "the input to " + name))


def load(path):
    """Return the steps of a recording."""
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class _Flight:
    def tool(self, fn=None, name=None):
        return self._wrap("tool", fn, name)

    def model(self, fn=None, name=None):
        return self._wrap("model", fn, name)

    def _wrap(self, kind, fn, name):
        if fn is None:
            return functools.partial(self._wrap, kind, name=name)
        if inspect.iscoroutinefunction(fn):
            raise TypeError("async functions are not supported yet")
        step_name = name or fn.__name__

        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            return self._call(kind, step_name, fn, args, kwargs)

        return wrapped


class Recorder(_Flight):
    """Run the real functions and write one line per call to path.

    Each line is on disk before the next call starts. While a call is running,
    path + ".pending" names it, so a killed process still shows where it died.
    """

    def __init__(self, path):
        self.path = str(path)
        self.pending = self.path + ".pending"
        self._busy = False
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)

    def __enter__(self):
        open(self.path, "w", encoding="utf-8").close()
        if os.path.exists(self.pending):
            os.remove(self.pending)
        return self

    def __exit__(self, kind, error, trace):
        end = {"type": "end", "name": "run_end"}
        if error is not None:
            end["error"] = {"type": kind.__name__, "message": str(error)}
        self._write(end)
        return False

    def _write(self, step):
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(step) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def _call(self, kind, name, fn, args, kwargs):
        if self._busy:
            raise RuntimeError("%s was called inside another recorded call, which is not supported" % name)
        step = {"type": kind, "name": name, "input": _call_input(args, kwargs, name)}
        with open(self.pending, "w", encoding="utf-8") as handle:
            json.dump(step, handle)
        self._busy = True
        try:
            result = fn(*args, **kwargs)
        except BaseException as error:
            step["error"] = {"type": type(error).__name__, "message": str(error)}
            self._finish(step)
            raise
        finally:
            self._busy = False
        try:
            saved = _as_json(result, "the result of " + name)
        except TypeError as error:
            # The call already happened, so it must still be on the record.
            step["unsaved_output"] = str(error)
            self._finish(step)
            raise
        step["output"] = _redact(saved)
        self._finish(step)
        return saved

    def _finish(self, step):
        self._write(step)
        os.remove(self.pending)


def _raise_recorded(error):
    cls = getattr(builtins, error["type"], None)
    if isinstance(cls, type) and issubclass(cls, Exception):
        try:
            rebuilt = cls(error["message"])
        except TypeError:
            rebuilt = None
        if rebuilt is not None:
            raise rebuilt
    raise ReplayedError("%s: %s" % (error["type"], error["message"]))


class Replayer(_Flight):
    """Answer every wrapped call from a recording. The real function is never run.

    strict=True: the same calls, with the same inputs, in the same order.
    strict=False: for testing changed code. A call is matched by name and input,
    in any order, each recorded answer used once. Skipping a call is allowed.

    never: names that must not be called. at_most: {name: count}.
    stubs: {name: function} for calls your new code makes that were not recorded.
    """

    def __init__(self, path, strict=True, never=(), at_most=None, stubs=None):
        steps = load(path)
        self.steps = [s for s in steps if s.get("type") != "end"]
        self.end = next((s for s in steps if s.get("type") == "end"), None)
        self.strict = strict
        self.limits = dict(at_most or {})
        self.limits.update({name: 0 for name in never})
        self.stubs = dict(stubs or {})
        self._reset()

    def _reset(self):
        self.unused = list(self.steps)
        self.counts = {}
        self.problems = []

    def _fail(self, message):
        # Kept as well as raised, so agent code that catches everything cannot hide it.
        self.problems.append(message)
        raise Diverged(message)

    def _call(self, kind, name, fn, args, kwargs):
        value = _call_input(args, kwargs, name)
        self.counts[name] = self.counts.get(name, 0) + 1
        if name in self.limits and self.counts[name] > self.limits[name]:
            self._fail("%s was called %d time(s); the limit is %d" % (name, self.counts[name], self.limits[name]))
        candidates = self.unused[:1] if self.strict else self.unused
        for index, step in enumerate(candidates):
            if (step["type"], step["name"], step.get("input")) == (kind, name, value):
                del self.unused[index]
                if "error" in step:
                    _raise_recorded(step["error"])
                if "unsaved_output" in step:
                    self._fail("the result of %s was not saved: %s" % (name, step["unsaved_output"]))
                return json.loads(json.dumps(step["output"]))
        if name in self.stubs:
            return self.stubs[name](*args, **kwargs)
        expected = ""
        if self.strict and self.unused:
            step = self.unused[0]
            expected = " The recording expects %s %s next." % (step["name"], json.dumps(step.get("input")))
        self._fail("the recording has no answer for %s %s.%s" % (name, json.dumps(value), expected))

    def check(self, run):
        """Call run(self). Raise AssertionError if it breaks a rule or fails."""
        self._reset()
        try:
            result = run(self)
        except Exception as error:
            reason = self.problems[0] if self.problems else "the run raised %s: %s" % (type(error).__name__, error)
            raise AssertionError(reason) from error
        if self.problems:
            raise AssertionError(self.problems[0])
        if self.strict and self.unused:
            raise AssertionError("the run stopped early: %d recorded call(s) were never made" % len(self.unused))
        return result
