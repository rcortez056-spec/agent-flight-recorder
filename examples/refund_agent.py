"""A made-up refund agent with a real kind of bug. Nothing real is contacted.

The payment call times out after the money has already moved, and the agent
simply tries again.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agentflight import Recorder  # noqa: E402

SENT = []


def decide(message):
    """Stands in for a model call."""
    return {"action": "refund", "order_id": "A-1042"}


def lookup_order(order_id):
    return {"order_id": order_id, "amount_usd": 20}


def send_refund(order_id, amount_usd):
    SENT.append((order_id, amount_usd))
    if len(SENT) == 1:
        raise TimeoutError("payment service did not answer")
    return {"status": "sent"}


def run(flight):
    model = flight.model(decide)
    lookup = flight.tool(lookup_order)
    refund = flight.tool(send_refund)

    plan = model("My order arrived broken, please refund it.")
    order = lookup(plan["order_id"])
    try:
        return refund(order["order_id"], order["amount_usd"])
    except TimeoutError:
        return refund(order["order_id"], order["amount_usd"])  # the bug


if __name__ == "__main__":
    with Recorder("double_refund.jsonl") as flight:
        run(flight)
    print("Refunds sent: %d. Recording saved to double_refund.jsonl" % len(SENT))
