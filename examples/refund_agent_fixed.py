"""The same agent with the bug fixed: a timeout goes to a person, not a retry."""

from refund_agent import decide, lookup_order, send_refund


def run(flight):
    model = flight.model(decide)
    lookup = flight.tool(lookup_order)
    refund = flight.tool(send_refund)

    plan = model("My order arrived broken, please refund it.")
    order = lookup(plan["order_id"])
    try:
        return refund(order["order_id"], order["amount_usd"])
    except TimeoutError:
        return {"status": "needs a person", "order_id": order["order_id"]}
