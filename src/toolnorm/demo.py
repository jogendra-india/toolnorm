"""``toolnorm demo``: a scripted tool breaks in five ways. The checks are the real ones."""

from __future__ import annotations

import json
import os
import random
import sys
import textwrap
import time
from typing import Any

from .guard import ToolNorm

SEED = 7


def list_orders(day: int) -> dict[str, Any]:
    """The pretend tool: orders of one day, with prices in dollars."""
    rng = random.Random(SEED * 1000 + day)
    orders = [
        {
            "id": f"A{day:02}{i:02}",
            "price": round(rng.uniform(8, 90), 2),
            "status": rng.choice(["paid", "paid", "shipped"]),
        }
        for i in range(rng.randint(2, 5))
    ]
    return {"day": f"day-{day}", "orders": orders}


def _cents(result: dict[str, Any]) -> dict[str, Any]:
    orders = [{**o, "price": round(o["price"] * 100)} for o in result["orders"]]
    return {**result, "orders": orders}


def _no_status(result: dict[str, Any]) -> dict[str, Any]:
    orders = [{k: v for k, v in o.items() if k != "status"} for o in result["orders"]]
    return {**result, "orders": orders}


def scenes() -> list[tuple[str, int, Any]]:
    return [
        ("a normal day", 41, list_orders(41)),
        ("the database is down, but the tool still says OK", 42, {"day": "day-42", "orders": []}),
        ("a stuck cache answers with another day", 43, list_orders(41)),
        ("an update switches prices from dollars to cents", 44, _cents(list_orders(44))),
        ("an update drops a field", 45, _no_status(list_orders(45))),
        ("the reply is cut off", 46, json.dumps(list_orders(46))[:70]),
    ]


def play(pause: bool = True) -> int:
    color = sys.stdout.isatty() and "NO_COLOR" not in os.environ

    def paint(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if color else text

    def wait(seconds: float) -> None:
        sys.stdout.flush()
        if pause:
            time.sleep(seconds)

    guard = ToolNorm(":memory:")
    print(paint("1", "ToolNorm demo") + ": a scripted tool, real checks, no model.\n")
    warned = sum(
        not guard.check("list_orders", {"day": day}, list_orders(day)).ok for day in range(1, 41)
    )
    print(f"list_orders(day) answered 40 times. Learned what is normal. Warnings: {warned}")
    wait(1.5)
    for number, (title, day, result) in enumerate(scenes(), 1):
        verdict = guard.check("list_orders", {"day": day}, result)
        text = result if isinstance(result, str) else json.dumps(result)
        text = text if len(text) <= 74 else text[:71] + "..."
        print(f"\n{paint('1', f'{number}. {title}')}\n   {paint('2', text)}")
        wait(1.0)
        if verdict.ok:
            print("   " + paint("32", "no warning"))
        else:
            full = f"[ToolNorm] Warning: ... {verdict.findings[0].message}. ..."
            for line in textwrap.wrap(verdict.warning if number == 2 else full, 74):
                print("   " + paint("33", line))
        wait(2.0)
    print("\nThe tool reported success every time. The warnings are what the agent would see.")
    guard.close()
    return 0
