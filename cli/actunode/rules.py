"""Rules over a robot's whole state-message sequence (Phase 3, D-71): pure functions, no network.

Input is the ordered messages of ONE robot from the live feed ({"topic": ..., "payload": ...}): its `/state`
messages and its `/connection` messages. Each rule reports at most its first violation. A rule that needs a field
a message lacks skips that message; the schema validator reports missing fields.
"""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass

PAUSED_MOVE_M = 0.05  # a paused robot may drift this far between two state messages (position noise)


@dataclass(frozen=True)
class Violation:
    rule: str
    robot: str
    explanation: str
    header_id: int | None
    timestamp: str | None

    def describe(self) -> str:
        return f"{self.rule}: {self.explanation} (headerId {self.header_id}, timestamp {self.timestamp})"


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _num(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def states(messages: list[dict]) -> Iterator[tuple[dict, bool]]:
    """Each state payload, with whether a connection message other than ONLINE came since the previous state."""
    broke = False
    for message in messages:
        payload = message.get("payload")
        if not isinstance(payload, dict):
            continue
        topic = str(message.get("topic", ""))
        if topic.endswith("/connection"):
            broke = broke or (
                isinstance(payload.get("connectionState"), str) and payload["connectionState"] != "ONLINE"
            )
        elif topic.endswith("/state"):
            yield payload, broke
            broke = False


def count_states(messages: list[dict]) -> int:
    return sum(1 for _ in states(messages))


def _violation(rule: str, robot: str, state: dict, explanation: str) -> list[Violation]:
    header, stamp = state.get("headerId"), state.get("timestamp")
    return [
        Violation(rule, robot, explanation, header if _int(header) else None, stamp if isinstance(stamp, str) else None)
    ]


def header_id_increases(robot: str, messages: list[dict]) -> list[Violation]:
    previous, broke = None, False
    for state, broken_before in states(messages):
        broke = broke or broken_before
        header = state.get("headerId")
        if not _int(header):
            continue
        if previous is not None and header <= previous and not broke:
            what = "repeated" if header == previous else "went back"
            return _violation(
                "header_id_increases",
                robot,
                state,
                f"headerId {what}: {header} after {previous}, with no connection loss or restart in between",
            )
        previous, broke = header, False
    return []


def _never_goes_back(rule: str, field: str, robot: str, messages: list[dict]) -> list[Violation]:
    order, previous = None, None
    for state, _ in states(messages):
        order_id, value = state.get("orderId"), state.get(field)
        if not isinstance(order_id, str) or not order_id:
            order, previous = None, None
            continue
        if not _int(value):
            continue
        if order_id == order and previous is not None and value < previous:
            return _violation(
                rule, robot, state, f"{field} went back from {previous} to {value} within order {order_id}"
            )
        order, previous = order_id, value
    return []


def last_node_never_goes_back(robot: str, messages: list[dict]) -> list[Violation]:
    return _never_goes_back("last_node_never_goes_back", "lastNodeSequenceId", robot, messages)


def order_update_never_goes_back(robot: str, messages: list[dict]) -> list[Violation]:
    return _never_goes_back("order_update_never_goes_back", "orderUpdateId", robot, messages)


def _xy(state: dict) -> tuple[float, float] | None:
    position = state.get("agvPosition")
    if isinstance(position, dict) and _num(position.get("x")) and _num(position.get("y")):
        return position["x"], position["y"]
    return None


def paused_robot_stands_still(robot: str, messages: list[dict]) -> list[Violation]:
    previous = None
    for state, _ in states(messages):
        if state.get("paused") is True and previous is not None and previous.get("paused") is True:
            if state.get("driving") is True or previous.get("driving") is True:
                return _violation("paused_robot_stands_still", robot, state, "the robot reports driving while paused")
            before, now = _xy(previous), _xy(state)
            if before and now and math.dist(before, now) > PAUSED_MOVE_M:
                return _violation(
                    "paused_robot_stands_still",
                    robot,
                    state,
                    f"the robot moved {math.dist(before, now):.2f} m between two state messages while paused "
                    f"(at most {PAUSED_MOVE_M} m allowed)",
                )
        previous = state
    return []


def finished_means_stopped(robot: str, messages: list[dict]) -> list[Violation]:
    for state, _ in states(messages):
        if state.get("nodeStates") == [] and state.get("edgeStates") == [] and state.get("driving") is True:
            return _violation(
                "finished_means_stopped",
                robot,
                state,
                "the robot reports driving with no nodes or edges left (no order, or it finished or was cancelled)",
            )
    return []


RULES: dict[str, Callable[[str, list[dict]], list[Violation]]] = {
    "header_id_increases": header_id_increases,
    "last_node_never_goes_back": last_node_never_goes_back,
    "order_update_never_goes_back": order_update_never_goes_back,
    "paused_robot_stands_still": paused_robot_stands_still,
    "finished_means_stopped": finished_means_stopped,
}


def check(robot: str, messages: list[dict], names: tuple[str, ...] | list[str] = tuple(RULES)) -> list[Violation]:
    """The first violation of each named rule in this robot's messages."""
    return [v for name in names for v in RULES[name](robot, messages)]
