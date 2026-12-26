# agent-flight-recorder

[![CI](https://github.com/rcortez056-spec/agent-flight-recorder/actions/workflows/ci.yml/badge.svg)](https://github.com/rcortez056-spec/agent-flight-recorder/actions/workflows/ci.yml)

Record what your AI agent did, replay it without touching anything real, and turn a bad run into a test.

Python 3.11+, standard library only. Everything stays on your computer.

## The problem

An agent does something wrong once: it sends a refund twice, emails the wrong person, deletes the wrong row. You read the logs, change the code or the prompt, and hope. Running it again costs money, might touch real systems, and may not do the same thing.

A flight recorder keeps the whole run: every model call and every tool call, with what went in and what came back. Later, your code runs again against that record. The real functions are never called.

## Try it

```bash
git clone https://github.com/rcortez056-spec/agent-flight-recorder.git
cd agent-flight-recorder
python examples/refund_agent.py
```

The example agent has a real kind of bug. The payment call times out after the money has moved, and the agent tries again. It is made up: no model is called and no money is involved.

```bash
python -m agentflight show double_refund.jsonl
```

```
 1. model decide {"args": ["My order arrived broken, please refund it."]}
      -> {"action": "refund", "order_id": "A-1042"}
 2. tool  lookup_order {"args": ["A-1042"]}
      -> {"order_id": "A-1042", "amount_usd": 20}
 3. tool  send_refund {"args": ["A-1042", 20]}
      error: TimeoutError: payment service did not answer
 4. tool  send_refund {"args": ["A-1042", 20]}
      -> {"status": "sent"}
run finished
```

The run "finished" with no error, and the customer was paid twice. Turn it into a test by saying what must not happen:

```bash
python -m agentflight maketest double_refund.jsonl --agent refund_agent:run --at-most send_refund=1 --root examples
python -m unittest discover -s tests -p test_flight_double_refund.py
```

```
AssertionError: send_refund was called 2 time(s); the limit is 1
```

Now fix the agent. `examples/refund_agent_fixed.py` hands a timeout to a person instead of retrying. Point the import in the new test at `refund_agent_fixed`, run it again, and it passes.

## Use it in your own agent

Write your agent as a function that takes the recorder, and wrap the calls you care about:

```python
from agentflight import Recorder

def run(flight):
    ask = flight.model(my_model_call)
    search = flight.tool(search_orders)
    refund = flight.tool(send_refund)
    ...

with Recorder("runs/today.jsonl") as flight:
    run(flight)
```

Your functions can use any provider or framework, because the recorder only sees what goes in and comes out. Install with `pip install git+https://github.com/rcortez056-spec/agent-flight-recorder.git`.

## Two ways to replay

| | Strict (default) | For tests (`strict=False`) |
| --- | --- | --- |
| Use it to | Check that nothing changed | Check that a fix works |
| Order | Same calls, same order | Any order |
| Skipping a call | Fails | Allowed |
| A new or changed call | Fails | Fails, unless you give a stub for it |
| Rules | `never`, `at_most` | `never`, `at_most` |

A broken rule still fails the test when the agent catches every error.

## Works with agent-trace-diff

A recording is one JSON object per line, which [agent-trace-diff](https://github.com/rcortez056-spec/agent-trace-diff) reads as it is. Record before and after a change, and it shows the first step that differs:

```bash
python -m tracediff before.jsonl after.jsonl
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## Honest limits

- It records only the calls you wrap. Time, random numbers and anything read some other way are not recorded.
- Async functions, calls running at the same time, and a wrapped call inside another wrapped call are not supported.
- Values are saved as JSON, so a tuple comes back as a list. An input that can't be saved stops the call before it runs.
- A recording can hold private data. Fields named like `api_key`, `token`, `password` or `authorization` are replaced with `[redacted]`, but secrets under other names, inside text, or in error messages are not found. Read a recording before you share it.
- Because of that redaction, a replay hands back `[redacted]` where the real value was.
- A recorded error comes back as the same built-in type (`TimeoutError`, `ValueError`). A library's own error type comes back as `ReplayedError`.
- A test proves your code handles that recorded run. It does not prove the model will answer the same way next time, because the model is not called.
- It has been tested with its own made-up agent, not with a live model or a production system.

## License

MIT
