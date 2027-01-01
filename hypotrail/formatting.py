"""Display numbers in the report without rounding the underlying results."""

from collections.abc import Callable
from decimal import Decimal


def percent(value: float) -> str:
    points = 100 * value
    places = 1
    while points and round(points, places) == 0:
        places += 1
    return f"{points:z.{places}f}"


def probability(value: float) -> str:
    if 0 < value < 0.001:
        return "less than 0.001"
    if 0.999 < value < 1:
        return "more than 0.999"
    return f"{value:#.3g}"


def span(low: float, high: float, show: Callable[[float], str] = percent) -> str:
    left, right = show(low), show(high)
    return left if left == right else f"from {left} to {right}"


def money(value: float) -> str:
    amount = Decimal(str(value))
    return f"{amount:f}" if 0 < value < 0.01 else f"{amount:.2f}"
