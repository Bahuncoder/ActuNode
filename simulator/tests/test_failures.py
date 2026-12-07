"""Failure injection (D-42): low battery, disconnect, invalid payload; the shared command fixture."""

import json
import sys
import time
import warnings
from pathlib import Path

import pytest

from simulator.__main__ import step
from simulator.messages import malformed_payload
from simulator.publisher import RobotConnection
from simulator.robot import BLOCKED, FAILED, MAX_PENDING_MALFORMED, MOVING, Robot
from simulator.tests.helpers import (
    BOTH,
    FakeConnection,
    act,
    driving_robot,
    make_order,
    official,
    run,
    run_until_done,
    types,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "contracts" / "failure_commands.json"


def command(failure, action="inject", **params):
    return json.dumps({"failure": failure, "action": action, "params": params}).encode()


def error(robot, error_type):
    return next(e for e in robot.errors if e["errorType"] == error_type)


# --- Contract fixture ---------------------------------------------------------------------------------------------


# The exact result of every fixture entry, matched by (failure, action, params): parameter drift between the backend
# and the simulator (a renamed key, another default) changes the text and fails here.
EXPECTED_RESULTS = {
    ("LOW_BATTERY", "inject", (("level", 12),)): "battery set to 12%",
    ("DISCONNECT", "inject", (("duration_s", 3), ("mode", "broken"))): "disconnect for 3 s (broken)",
    ("DISCONNECT", "inject", (("duration_s", 4), ("mode", "offline"))): "disconnect for 4 s (offline)",
    ("UNRESPONSIVE", "inject", (("duration_s", 5),)): "unresponsive for 5 s",
    ("INVALID_PAYLOAD", "inject", (("count", 2), ("kind", "schema"))): "2 malformed message(s) queued: schema",
    ("BLOCKED_PATH", "inject", ()): "path blocked",
    ("BLOCKED_PATH", "clear", ()): "path cleared",
    ("LOW_BATTERY", "clear", ()): "battery restored to {before:g}%",
    ("SPEED", "inject", (("m_per_s", 3.5),)): "speed set to 3.5 m/s",
    ("BATCHED_STATE", "inject", (("every_s", 7),)): "state message every 7 s",
    ("SPEED", "clear", ()): "speed restored to 1 m/s",
    ("BATCHED_STATE", "clear", ()): "state messages back to normal",
    ("ACTION_FAILURE", "inject", (("action_type", "pick"), ("count", 2))): "next 2 pick action(s) will fail",
    (
        "ERROR",
        "inject",
        (("description", "dirty"), ("level", "FATAL"), ("type", "scannerDirty")),
    ): "FATAL error scannerDirty injected",
    ("ACTION_FAILURE", "clear", ()): "pending action failures cleared",
    ("ERROR", "clear", ()): "error cleared",
}
# What a clear needs first (the inject with default parameters).
PRECONDITION = {
    "BLOCKED_PATH": "BLOCKED_PATH",
    "LOW_BATTERY": "LOW_BATTERY",
    "SPEED": "SPEED",
    "BATCHED_STATE": "BATCHED_STATE",
    "ACTION_FAILURE": "ACTION_FAILURE",
    "ERROR": "ERROR",
}
PRECONDITION_PARAMS = {"ACTION_FAILURE": {"action_type": "pick"}, "ERROR": {"level": "FATAL"}}


@BOTH
def test_every_command_of_the_backend_fixture_gives_its_exact_result(major):
    if not FIXTURE.exists():
        pytest.skip("contracts/failure_commands.json does not exist yet")
    entries = json.loads(FIXTURE.read_text())
    assert entries
    seen = set()
    unknown = []
    for entry in entries:
        key = (entry["failure"], entry["action"], tuple(sorted(entry.get("params", {}).items())))
        if key not in EXPECTED_RESULTS:
            unknown.append(key)
            continue
        seen.add(key)
        robot = driving_robot(major)
        before = robot.battery
        if entry["action"] == "clear":
            robot.handle_command_payload(
                command(PRECONDITION[entry["failure"]], **PRECONDITION_PARAMS.get(entry["failure"], {}))
            )
        assert robot.handle_command_payload(json.dumps(entry).encode()) == EXPECTED_RESULTS[key].format(
            before=before
        ), entry
    assert not unknown, f"fixture entries without an expected result: {unknown}"
    missing = set(EXPECTED_RESULTS) - seen
    if missing:
        warnings.warn(f"expected results not in the fixture (yet): {sorted(missing)}", stacklevel=1)


def test_commands_without_params_are_still_accepted():
    robot = driving_robot("v2")

    assert robot.handle_command_payload(json.dumps({"failure": "BLOCKED_PATH", "action": "inject"}).encode()) == (
        "path blocked"
    )
    assert robot.handle_command_payload(json.dumps({"failure": "LOW_BATTERY", "action": "inject"}).encode()) == (
        "battery set to 15%"
    )


# --- BLOCKED_PATH level -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("major, level", [("v2", "WARNING"), ("v3", "CRITICAL")])
def test_path_blocked_level_follows_the_version(major, level):
    robot = driving_robot(major)
    robot.block_path()

    assert robot.mission_status == BLOCKED
    assert error(robot, "pathBlocked")["errorLevel"] == level


# --- LOW_BATTERY --------------------------------------------------------------------------------------------------


def test_low_battery_inject_sets_level_and_clear_restores_it():
    robot = driving_robot("v2")
    before = robot.battery

    assert robot.handle_command_payload(command("LOW_BATTERY", level=12)) == "battery set to 12%"
    assert robot.battery == 12
    assert robot.handle_command_payload(command("LOW_BATTERY", "clear")) == f"battery restored to {before:g}%"
    assert robot.battery == before
    assert "batteryLow" not in types(robot)


def empty_robot():
    robot = Robot("robot_01", x=30.0, y=30.0)  # outside the charging area
    robot.accept_order(make_order(points=((30, 30), (60, 30))))
    return robot


def test_low_battery_clear_after_empty_drops_battery_empty_and_the_mission_stays_failed():
    robot = empty_robot()
    robot.handle_command_payload(command("LOW_BATTERY", level=1))
    run(robot, 10)
    assert robot.battery == 0 and types(robot) == ["batteryEmpty"]

    assert robot.handle_command_payload(command("LOW_BATTERY", "clear")) == "battery restored to 100%"

    assert robot.battery == 100 and types(robot) == []
    assert robot.mission_status == FAILED


def test_low_battery_inject_after_empty_drops_battery_empty_and_reports_low():
    robot = empty_robot()
    robot.battery = 1.0
    run(robot, 10)
    assert types(robot) == ["batteryEmpty"]

    robot.handle_command_payload(command("LOW_BATTERY", level=12))

    assert types(robot) == ["batteryLow"] and robot.mission_status == FAILED


def test_low_battery_clear_without_injection_is_ignored():
    robot = Robot("robot_01")

    assert robot.handle_command_payload(command("LOW_BATTERY", "clear")) == "ignored clear: not injected"


@pytest.mark.parametrize("params", [{"level": 0}, {"level": 100}, {"level": "low"}, {"level": True}])
def test_low_battery_level_out_of_range_is_ignored(params):
    robot = Robot("robot_01")

    assert robot.handle_command_payload(command("LOW_BATTERY", **params)).startswith("ignored")
    assert robot.battery == 100


@pytest.mark.parametrize("major, level", [("v2", "WARNING"), ("v3", "URGENT")])
def test_battery_low_error_while_below_threshold(major, level):
    robot = driving_robot(major)
    robot.handle_command_payload(command("LOW_BATTERY", level=15))
    state = robot.state_message()

    [low] = [e for e in state["errors"] if e["errorType"] == "batteryLow"]
    assert low["errorLevel"] == level and "15%" in low["errorDescription"] and low["errorReferences"] == []
    assert not list(official(major, "state").iter_errors(state))
    run(robot, 2)  # keeps driving
    assert robot.mission_status == MOVING and robot.velocity > 0


def test_battery_low_appears_when_draining_below_the_threshold_and_changes_the_signature():
    robot = driving_robot("v2")
    robot.battery = 20.1  # just above the threshold
    robot.update(0.01)
    assert "batteryLow" not in types(robot)

    signatures = {robot.event_signature()}
    run(robot, 2)
    signatures.add(robot.event_signature())

    assert "batteryLow" in types(robot) and 0 < robot.battery < 20
    assert len(signatures) == 2


def test_battery_low_is_removed_when_charged_to_the_threshold():
    robot = Robot("robot_01")  # idle in the charging area
    robot.battery = 15.0
    robot.update(0.1)
    assert "batteryLow" in types(robot)
    before = robot.event_signature()

    run(robot, 6)

    assert robot.battery >= 20 and "batteryLow" not in types(robot)
    assert robot.event_signature() != before


def test_battery_empty_replaces_battery_low_and_charging_brings_it_back():
    robot = Robot("robot_01", x=30.0, y=30.0)  # outside the charging area
    robot.accept_order(make_order(points=((30, 30), (60, 30))))
    robot.battery = 1.0
    run(robot, 10)
    assert robot.battery == 0 and types(robot) == ["batteryEmpty"]

    robot.x, robot.y = 1.0, 1.0
    robot.mission_status = "IDLE"
    run(robot, 2)
    assert types(robot) == ["batteryLow"]


# --- DISCONNECT (robot side) --------------------------------------------------------------------------------------


def test_disconnect_inject_only_records_the_request():
    robot = driving_robot("v2")

    assert robot.handle_command_payload(command("DISCONNECT", duration_s=30, mode="offline")) == (
        "disconnect for 30 s (offline)"
    )
    assert robot.disconnect_requested == (30, "offline")
    assert robot.mission_status == MOVING


def test_disconnect_defaults_and_bad_values():
    robot = Robot("robot_01")

    robot.handle_command_payload(command("DISCONNECT"))
    assert robot.disconnect_requested == (10, "broken")
    robot.disconnect_requested = None
    for params in ({"duration_s": 0}, {"duration_s": 301}, {"mode": "sulk"}, {"duration_s": "x"}):
        assert robot.handle_command_payload(command("DISCONNECT", **params)).startswith("ignored")
    assert robot.disconnect_requested is None


# --- DISCONNECT (publisher side) ----------------------------------------------------------------------------------


class FakeSocket:
    def __init__(self, calls):
        self.calls = calls

    def close(self):
        self.calls.append("socket.close")


class FakeInfo:
    def wait_for_publish(self, timeout=None):
        pass


class FakeClient:
    def __init__(self):
        self.calls = []
        self.published = []
        self.wills = []
        self.connected = True

    def is_connected(self):
        return self.connected

    def publish(self, topic_name, payload, **kwargs):
        self.calls.append("publish")
        self.published.append((topic_name, payload, kwargs))
        return FakeInfo()

    def disconnect(self):
        self.calls.append("disconnect")
        self.connected = False

    def loop_stop(self):
        self.calls.append("loop_stop")

    def loop_start(self):
        self.calls.append("loop_start")

    def reconnect(self):
        self.calls.append("reconnect")

    def socket(self):
        return FakeSocket(self.calls)

    def subscribe(self, topics):
        pass

    def will_set(self, topic_name, payload, **kwargs):
        self.wills.append(json.loads(payload))


def settle(connection):
    """Wait for the connection's helper thread (the drop or the reconnect) to finish."""
    if connection._helper is not None:
        connection._helper.join(5)


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def connection_with_fake(**robot_args):
    clock = Clock()
    connection = RobotConnection(Robot("robot_01", **robot_args), "127.0.0.1", 1, clock=clock)
    connection._client = FakeClient()
    return connection, connection._client, clock


def test_broken_disconnect_drops_the_connection_without_mqtt_disconnect_and_reconnects_later():
    connection, client, clock = connection_with_fake()
    connection.robot.handle_command_payload(command("DISCONNECT", duration_s=5, mode="broken"))

    step([connection], 1, 1000)
    settle(connection)

    assert client.calls == ["socket.close", "loop_stop"] or client.calls == ["loop_stop", "socket.close"]
    assert "disconnect" not in client.calls  # no MQTT DISCONNECT: the broker publishes the will
    assert connection.robot.disconnect_requested is None

    client.calls.clear()
    clock.now += 4.9
    step([connection], 2, 1)  # periodic, but away: nothing is published, nothing reconnects
    settle(connection)
    assert client.calls == []

    clock.now += 0.2
    step([connection], 3, 1000)
    settle(connection)
    assert client.calls == ["reconnect", "loop_start"]


def test_offline_disconnect_publishes_offline_then_disconnects_cleanly():
    connection, client, clock = connection_with_fake()
    connection.robot.handle_command_payload(command("DISCONNECT", duration_s=5, mode="offline"))

    step([connection], 1, 1000)
    settle(connection)

    assert client.calls == ["publish", "disconnect", "loop_stop"]
    topic_name, payload, kwargs = client.published[0]
    assert topic_name == connection.connection_topic and json.loads(payload)["connectionState"] == "OFFLINE"
    assert kwargs == {"qos": 1, "retain": True}

    client.calls.clear()
    clock.now += 5.1
    step([connection], 2, 1000)
    settle(connection)
    assert client.calls == ["reconnect", "loop_start"]


@pytest.mark.parametrize("mode", ["broken", "offline"])
def test_robot_keeps_simulating_and_publishes_nothing_while_away(mode):
    connection, client, clock = connection_with_fake()
    robot = connection.robot
    robot.accept_order(make_order(points=((0, 0), (30, 0))))
    robot.handle_command_payload(command("DISCONNECT", duration_s=5, mode=mode))
    step([connection], 1, 1000)
    settle(connection)
    client.calls.clear()
    client.published.clear()
    x = robot.x

    for tick in range(2, 22):
        step([connection], tick, 1)  # periodic every tick

    assert client.published == [] and client.calls == []
    assert robot.x > x and robot.mission_status == MOVING


def test_second_disconnect_request_while_away_is_ignored_with_a_result():
    connection, client, clock = connection_with_fake()
    robot = connection.robot
    robot.handle_command_payload(command("DISCONNECT", duration_s=5))
    step([connection], 1, 1000)
    settle(connection)
    client.calls.clear()

    assert robot.handle_command_payload(command("DISCONNECT", duration_s=50, mode="offline")) == (
        "ignored DISCONNECT: already disconnected"
    )
    step([connection], 2, 1000)
    clock.now += 5.1
    step([connection], 3, 1000)
    settle(connection)

    assert client.calls == ["reconnect", "loop_start"]


def test_disconnect_while_the_reconnect_is_running_is_ignored():
    connection, client, clock = connection_with_fake()
    robot = connection.robot
    robot.handle_command_payload(command("DISCONNECT", duration_s=1))
    step([connection], 1, 1000)
    settle(connection)
    clock.now += 1.1
    client.reconnect = lambda: time.sleep(0.3)
    step([connection], 2, 1000)  # the helper is reconnecting now

    assert robot.handle_command_payload(command("DISCONNECT")) == "ignored DISCONNECT: already disconnected"
    settle(connection)
    step([connection], 3, 1000)  # the reconnect finished: the link is up again
    assert robot.handle_command_payload(command("DISCONNECT")).startswith("disconnect for")


def test_two_disconnect_commands_in_one_tick_start_one_disconnect():
    robot = Robot("robot_01")

    assert robot.handle_command_payload(command("DISCONNECT", duration_s=5)) == "disconnect for 5 s (broken)"
    assert robot.handle_command_payload(command("DISCONNECT", duration_s=9)) == (
        "ignored DISCONNECT: already disconnected"
    )
    assert robot.disconnect_requested == (5, "broken")


def test_failed_reconnect_is_retried_and_stop_while_away_does_not_raise():
    connection, client, clock = connection_with_fake()
    connection.robot.handle_command_payload(command("DISCONNECT", duration_s=1))
    step([connection], 1, 1000)
    settle(connection)
    attempts = []

    def refuse():
        attempts.append(clock.now)
        raise ConnectionRefusedError

    client.reconnect = refuse
    clock.now += 1.1
    step([connection], 2, 1000)
    settle(connection)
    clock.now += 0.5
    step([connection], 3, 1000)  # sees the failure; the retry is due RECONNECT_RETRY_S later
    settle(connection)
    clock.now += 2.0
    step([connection], 4, 1000)
    settle(connection)

    assert len(attempts) == 2
    connection.stop()


class SlowClient(FakeClient):
    def loop_stop(self):
        time.sleep(0.5)
        super().loop_stop()

    def reconnect(self):
        time.sleep(0.5)
        super().reconnect()


@pytest.mark.parametrize("mode", ["broken", "offline"])
def test_disconnect_never_blocks_the_simulation_thread(mode):
    connection, _, clock = connection_with_fake()
    connection._client = client = SlowClient()
    connection.robot.handle_command_payload(command("DISCONNECT", duration_s=1, mode=mode))

    started = time.monotonic()
    step([connection], 1, 1000)
    assert time.monotonic() - started < 0.05
    settle(connection)

    clock.now += 1.1
    started = time.monotonic()
    step([connection], 2, 1000)
    assert time.monotonic() - started < 0.05
    settle(connection)
    assert "reconnect" in client.calls


# --- UNRESPONSIVE ---------------------------------------------------------------------------------------------------


def start_unresponsive(duration_s=5):
    connection, client, clock = connection_with_fake()
    connection.robot.accept_order(make_order(points=((0, 0), (30, 0))))
    step([connection], 0, 1)
    connection.robot.handle_command_payload(command("UNRESPONSIVE", duration_s=duration_s))
    step([connection], 1, 1000)
    return connection, client, clock


def test_unresponsive_defaults_bad_values_and_clear():
    robot = Robot("robot_01")
    assert robot.handle_command_payload(command("UNRESPONSIVE")) == "unresponsive for 10 s"
    for params in ({"duration_s": 0}, {"duration_s": 301}, {"duration_s": True}, {"duration_s": 1.5}, {"mode": "x"}):
        other = Robot("robot_02")
        assert other.handle_command_payload(command("UNRESPONSIVE", **params)).startswith("ignored")
        assert other.unresponsive_requested is None
    assert robot.handle_command_payload(command("UNRESPONSIVE", "clear")).startswith("ignored clear")


def test_unresponsive_publishes_nothing_but_keeps_the_connection_and_the_robot_moving():
    connection, client, clock = start_unresponsive()
    robot = connection.robot
    client.calls.clear()
    client.published.clear()
    x = robot.x

    for tick in range(2, 22):
        step([connection], tick, 1)  # periodic every tick

    assert client.published == [] and client.calls == []  # no state, no connection change, no reconnect
    assert robot.x > x and robot.mission_status == MOVING
    assert not connection.away


def test_unresponsive_drops_orders_and_instant_actions_and_counts_them():
    connection, client, clock = start_unresponsive()
    robot = connection.robot
    order_id = robot.order_id
    errors = list(robot.errors)
    connection.inbox.put(
        (connection.order_topic, json.dumps(make_order(order_id="other", points=((0, 0), (5, 0)))).encode())
    )
    connection.inbox.put((connection.instant_topic, b"{}"))
    step([connection], 2, 1000)

    assert robot.order_id == order_id and robot.errors == errors
    assert connection._ignored == 2


def test_unresponsive_still_takes_injection_commands_and_ignores_a_second_one():
    connection, client, clock = start_unresponsive()
    robot = connection.robot
    for failure in ("UNRESPONSIVE", "DISCONNECT"):
        connection.inbox.put((connection.inject_topic, command(failure, duration_s=50)))
    step([connection], 2, 1000)
    assert connection._ignored == 0  # commands, not orders: not counted
    assert robot.unresponsive_requested is None and robot.disconnect_requested is None
    assert robot.handle_command_payload(command("UNRESPONSIVE")) == "ignored UNRESPONSIVE: already unresponsive"
    assert robot.handle_command_payload(command("DISCONNECT")) == "ignored DISCONNECT: already unresponsive"
    clock.now += 5.1
    step([connection], 3, 1000)
    assert not robot.unresponsive  # the second injection did not extend the window


def test_unresponsive_ends_with_an_immediate_state_and_continuing_header_ids_and_applies_commands_again(caplog):
    connection, client, clock = start_unresponsive()
    robot = connection.robot
    step([connection], 2, 1)  # a periodic tick while silent
    # the state topic's last headerId before the window
    last = robot._header_ids["state"]
    client.published.clear()
    connection.inbox.put((connection.instant_topic, b"{}"))
    step([connection], 3, 1000)
    clock.now += 5.1
    with caplog.at_level("WARNING"):
        step([connection], 4, 1000)  # not periodic: the end itself triggers the state

    assert [t for t, *_ in client.published] == [connection.state_topic]
    assert json.loads(client.published[0][1])["headerId"] == last + 1
    assert "responsive again; ignored 1 command(s)" in caplog.text
    client.published.clear()
    request = {"actions": [{"actionType": "stateRequest", "actionId": "s1", "blockingType": "HARD"}]}
    connection.inbox.put((connection.instant_topic, json.dumps(request).encode()))
    step([connection], 5, 1000)  # applied again: the stateRequest is answered with a state
    assert json.loads(client.published[0][1])["headerId"] == last + 2


def test_unresponsive_is_ignored_while_disconnected_and_disconnect_while_unresponsive():
    robot = Robot("robot_01")
    robot.link_down = True
    assert robot.handle_command_payload(command("UNRESPONSIVE")) == "ignored UNRESPONSIVE: already disconnected"


# --- Connect handling (S-8): paho's thread only flags, the simulation thread publishes ----------------------------


def test_on_connect_only_subscribes_and_flags_without_touching_the_robot():
    connection, client, clock = connection_with_fake()
    subscriptions = []
    client.subscribe = subscriptions.append
    headers = dict(connection.robot._header_ids)

    connection._on_connect(client, None, None, type("RC", (), {"is_failure": False})(), None)

    assert subscriptions and client.published == [] and client.wills == []
    assert connection.robot._header_ids == headers


@BOTH
def test_step_announces_online_factsheet_and_state_once_after_a_connect(major):
    connection, client, clock = connection_with_fake(vda_major=major)
    connection._on_connect(client, None, None, type("RC", (), {"is_failure": False})(), None)

    step([connection], 1, 1000)

    assert [t for t, _, _ in client.published] == [
        connection.connection_topic,
        connection.factsheet_topic,
        connection.state_topic,
    ]
    online = json.loads(client.published[0][1])
    assert online["connectionState"] == "ONLINE" and client.published[0][2] == {"qos": 1, "retain": True}
    assert client.wills[-1]["headerId"] > online["headerId"]  # the will for the next connect is refreshed
    client.published.clear()
    step([connection], 2, 1000)
    assert client.published == []


def test_state_follows_online_right_after_a_reconnect():
    connection, client, clock = connection_with_fake()
    connection.robot.handle_command_payload(command("DISCONNECT", duration_s=1))
    step([connection], 1, 1000)
    settle(connection)
    clock.now += 1.1
    step([connection], 2, 1000)
    settle(connection)
    step([connection], 3, 1000)  # reconnected
    client.published.clear()

    connection._on_connect(client, None, None, type("RC", (), {"is_failure": False})(), None)
    step([connection], 4, 1000)

    assert [t for t, _, _ in client.published] == [
        connection.connection_topic,
        connection.factsheet_topic,
        connection.state_topic,
    ]


# --- INVALID_PAYLOAD ----------------------------------------------------------------------------------------------


def test_invalid_payload_inject_queues_the_requested_count():
    robot = Robot("robot_01")

    assert robot.handle_command_payload(command("INVALID_PAYLOAD", kind="schema", count=3)) == (
        "3 malformed message(s) queued: schema"
    )
    assert robot.malformed_requests == ["schema"] * 3


@pytest.mark.parametrize(
    "params", [{"kind": "nope"}, {"kind": "schema", "count": 0}, {"kind": "schema", "count": 11}, {}]
)
def test_invalid_payload_bad_params_are_ignored(params):
    robot = Robot("robot_01")

    assert robot.handle_command_payload(command("INVALID_PAYLOAD", **params)).startswith("ignored")
    assert robot.malformed_requests == []


def test_malformed_messages_go_out_one_per_tick_between_normal_states():
    connection, client, clock = connection_with_fake()
    connection.robot.handle_command_payload(command("INVALID_PAYLOAD", kind="not-json", count=3))

    for tick in range(1, 5):
        step([connection], tick, 1)

    sent = [payload for _, payload, _ in client.published]
    assert sent.count(b"{not json") == 3
    assert all(topic_name == connection.state_topic for topic_name, _, _ in client.published)
    normal = [json.loads(p)["headerId"] for p in sent if p != b"{not json"]
    assert len(normal) == 4 and normal == sorted(normal)
    # between normal states: each malformed message follows a normal one
    assert [p == b"{not json" for p in sent] == [False, True, False, True, False, True, False]


@BOTH
def test_malformed_payloads_are_flagged_by_the_backend_validator(major):
    sys.path.insert(0, str(ROOT / "backend"))
    try:
        from app.validator import Validator
    except ImportError:
        pytest.skip("backend validator not importable")
    finally:
        sys.path.remove(str(ROOT / "backend"))
    robot = Robot("robot_01", vda_major=major)
    topic_name = f"uagv/{major}/ActuNode/robot_01/state"
    expected = {
        "not-json": "invalid-json",
        "schema": "schema",
        "wrong-serial": "topic-mismatch",
        "wrong-version": "version-mismatch",
    }
    validator = Validator()
    for kind, rule in expected.items():
        raw = malformed_payload(robot, kind)
        assert isinstance(raw, bytes)
        try:
            payload, valid = json.loads(raw), True
        except ValueError:
            payload, valid = None, False
        issues = validator.check(topic_name, payload, valid)
        assert rule in {i["rule"] for i in issues}, (kind, issues)
        if kind in ("wrong-serial", "wrong-version"):
            assert not [i for i in issues if i["rule"] == "schema"]  # only the one thing is wrong


# --- Parameters are checked strictly (I-4) ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure, params",
    [
        ("LOW_BATTERY", {"lvl": 5}),
        ("LOW_BATTERY", {"level": 5, "extra": 1}),
        ("DISCONNECT", {"duration": 5}),
        ("INVALID_PAYLOAD", {"kind": "schema", "cnt": 2}),
        ("BLOCKED_PATH", {"x": 1}),
    ],
)
def test_unknown_param_keys_are_rejected_for_every_failure(failure, params):
    robot = driving_robot("v2")
    unknown = next(key for key in params if key not in ("level", "kind"))

    assert robot.handle_command_payload(command(failure, **params)) == f"ignored {failure}: unknown param {unknown}"
    assert robot.battery > 90 and robot.mission_status == MOVING
    assert robot.disconnect_requested is None and robot.malformed_requests == []


@pytest.mark.parametrize("failure", ["LOW_BATTERY", "BLOCKED_PATH", "DISCONNECT", "INVALID_PAYLOAD"])
def test_params_on_clear_are_rejected(failure):
    robot = driving_robot("v2")
    robot.handle_command_payload(command("LOW_BATTERY", level=12))
    robot.block_path()

    assert robot.handle_command_payload(command(failure, "clear", level=5)) == (
        f"ignored {failure}: unknown param level"
    )
    assert robot.battery == 12 and robot.mission_status == BLOCKED


# --- Pending malformed messages are capped (S-1) ------------------------------------------------------------------


def test_pending_malformed_messages_are_capped_per_robot():
    robot = Robot("robot_01")

    assert robot.handle_command_payload(command("INVALID_PAYLOAD", kind="schema", count=8)) == (
        "8 malformed message(s) queued: schema"
    )
    result = robot.handle_command_payload(command("INVALID_PAYLOAD", kind="schema", count=5))

    assert result == "2 malformed message(s) queued: schema (3 dropped: at most 10 pending)"
    assert len(robot.malformed_requests) == MAX_PENDING_MALFORMED == 10
    assert robot.handle_command_payload(command("INVALID_PAYLOAD", kind="schema")) == (
        "0 malformed message(s) queued: schema (1 dropped: at most 10 pending)"
    )
    assert len(robot.malformed_requests) == 10


# --- injectedFailures in the state (S-3) --------------------------------------------------------------------------


@BOTH
def test_state_lists_the_failures_that_can_be_cleared(major):
    robot = driving_robot(major)

    def listed():
        state = robot.state_message()
        assert not list(official(major, "state").iter_errors(state))
        return state["actunode"]["injectedFailures"]

    signatures = [robot.event_signature()]
    assert listed() == []
    robot.handle_command_payload(command("LOW_BATTERY", level=12))
    signatures.append(robot.event_signature())
    assert listed() == ["LOW_BATTERY"]
    robot.handle_command_payload(command("BLOCKED_PATH"))
    signatures.append(robot.event_signature())
    assert listed() == ["BLOCKED_PATH", "LOW_BATTERY"]
    robot.handle_command_payload(command("BLOCKED_PATH", "clear"))
    signatures.append(robot.event_signature())
    assert listed() == ["LOW_BATTERY"]
    robot.handle_command_payload(command("LOW_BATTERY", "clear"))
    signatures.append(robot.event_signature())
    assert listed() == []
    assert all(a != b for a, b in zip(signatures, signatures[1:], strict=False))


# --- SPEED and BATCHED_STATE (D-68) -------------------------------------------------------------------------------


def dense_robot(**injected):
    """A robot on a line of nodes 0.3 m apart, past the ACCEPTED tick."""
    robot = Robot("robot_01")
    robot.accept_order(make_order(points=tuple((i * 0.3, 0) for i in range(60))))
    robot.update(0.1)
    for failure, params in injected.items():
        robot.handle_command_payload(command(failure, **params))
    return robot


def test_speed_changes_the_distance_per_tick_the_velocity_and_the_factsheet():
    robot = dense_robot()
    robot.update(0.1)
    assert robot.velocity == pytest.approx(1.0)
    assert robot.handle_command_payload(command("SPEED", m_per_s=3)) == "speed set to 3 m/s"
    x = robot.x
    robot.update(0.1)
    assert robot.x - x == pytest.approx(0.3) and robot.velocity == pytest.approx(3.0)
    assert robot.factsheet_message()["physicalParameters"]["speedMax"] == 3.0
    assert robot.injected_failures == ["SPEED"]
    assert robot.handle_command_payload(command("SPEED")) == "speed set to 2 m/s"  # default
    robot.handle_command_payload(command("SPEED", m_per_s=3))
    assert robot.handle_command_payload(command("SPEED", m_per_s=4.5)) == "speed set to 4.5 m/s"  # updates


def test_speed_clear_restores_the_default():
    robot = dense_robot(SPEED={"m_per_s": 5})
    assert robot.handle_command_payload(command("SPEED", "clear")) == "speed restored to 1 m/s"
    robot.update(0.1)
    assert robot.velocity == pytest.approx(1.0) and robot.injected_failures == []
    assert robot.factsheet_message()["physicalParameters"]["speedMax"] == 1.0


@pytest.mark.parametrize("params", [{"m_per_s": True}, {"m_per_s": 0.09}, {"m_per_s": 5.1}, {"m_per_s": "2"}, {"x": 1}])
def test_speed_bad_params_are_ignored(params):
    robot = Robot("robot_01")
    assert robot.handle_command_payload(command("SPEED", **params)).startswith("ignored")
    assert robot.speed == 1.0


def test_one_tick_at_top_speed_passes_several_nodes():
    robot = dense_robot(SPEED={"m_per_s": 5})
    robot.update(0.1)  # 0.5 m, nodes 0.3 m apart: N0 was reached at once, so N1 is passed in this tick
    assert robot.last_node_sequence_id >= 2
    robot.update(0.1)
    robot.update(0.1)
    assert robot.last_node_sequence_id >= 8  # at least 4 nodes passed within 3 ticks


def batched_run(every_s=5, seconds=0):
    connection = FakeConnection(dense_robot(BATCHED_STATE={"every_s": every_s}))
    connection.robot.handle_command_payload(command("SPEED", m_per_s=3))
    connection.robot.factsheet_requested = False  # the fake connection has no factsheet to publish
    connection.robot.state_requested = False  # the injection's own immediate state is not what these count
    for tick in range(seconds * 10):
        step([connection], tick + 1, 1)  # a lab-wide periodic tick every step: it must not matter
    return connection


def test_batched_state_publishes_only_on_its_own_clock_and_reports_a_jump():
    connection = batched_run(5, 4)
    assert connection.published == 0
    assert connection.robot.last_node_sequence_id > 2  # nodes were passed, events happened, nothing sent
    before = connection.robot.last_node_sequence_id
    for tick in range(10):
        step([connection], tick, 1)
    assert connection.published == 1
    assert connection.robot.last_node_sequence_id - before > 2


def test_batched_state_still_answers_explicit_requests_at_once():
    connection = batched_run(30, 1)
    connection.robot.state_requested = True
    step([connection], 99, 1)
    assert connection.published == 1 and connection.robot.state_requested is False


def test_batched_state_clear_sends_a_state_at_once_and_events_publish_again():
    connection = batched_run(30, 1)
    assert connection.robot.handle_command_payload(command("BATCHED_STATE", "clear")) == "state messages back to normal"
    step([connection], 1, 1000)
    assert connection.published == 1
    step([connection], 2, 1000)  # moving: a node reached is an event again
    step([connection], 3, 1000)
    assert connection.published >= 2


def test_batched_state_reinjection_updates_the_interval_and_bad_params_are_ignored():
    robot = Robot("robot_01")
    assert robot.handle_command_payload(command("BATCHED_STATE")) == "state message every 5 s"
    assert robot.handle_command_payload(command("BATCHED_STATE", every_s=2)) == "state message every 2 s"
    for params in ({"every_s": True}, {"every_s": 1}, {"every_s": 31}, {"every_s": 2.5}, {"every_s": "5"}):
        assert robot.handle_command_payload(command("BATCHED_STATE", **params)).startswith("ignored")
    assert robot.batched_every_s == 2
    assert robot.handle_command_payload(command("BATCHED_STATE", "clear")) == "state messages back to normal"
    assert robot.handle_command_payload(command("BATCHED_STATE", "clear")).startswith("ignored clear")


def test_unresponsive_still_silences_a_batched_robot():
    connection, client, clock = connection_with_fake()
    robot = connection.robot
    robot.accept_order(make_order(points=((0, 0), (30, 0))))
    robot.handle_command_payload(command("BATCHED_STATE", every_s=2))
    robot.handle_command_payload(command("UNRESPONSIVE", duration_s=60))
    client.published.clear()
    for tick in range(1, 60):
        step([connection], tick, 1000)
    assert client.published == []


def test_injecting_batched_state_requests_a_state_at_once_also_when_injected_again():
    robot = dense_robot()
    robot.state_requested = False
    robot.handle_command_payload(command("BATCHED_STATE", every_s=30))
    assert robot.state_requested is True  # injectedFailures shows now, not at the next batch
    robot.state_requested = False
    robot.handle_command_payload(command("BATCHED_STATE", every_s=10))
    assert robot.state_requested is True


def test_speed_factsheet_request_waits_while_unresponsive_and_goes_out_after():
    connection, client, clock = start_unresponsive(duration_s=5)
    robot = connection.robot
    robot.handle_command_payload(command("SPEED", m_per_s=3))
    client.published.clear()
    step([connection], 2, 1000)
    assert robot.factsheet_requested  # not published (unresponsive): the request stays
    assert connection.factsheet_topic not in [t for t, _, _ in client.published]
    clock.now += 6
    robot.update(0.1)
    step([connection], 3, 1000)
    assert connection.factsheet_topic in [t for t, _, _ in client.published]
    assert not robot.factsheet_requested
    assert robot.factsheet_message()["physicalParameters"]["speedMax"] == 3.0


# --- ACTION_FAILURE and ERROR (D-71) --------------------------------------------------------------------------------


def order_with_actions(major, *actions):
    """A short order whose first node carries the given (actionType, actionId) actions, then a drop at the end."""
    robot = Robot("robot_01", vda_major=major)
    order = make_order(points=((0, 0), (3, 0)))
    order["nodes"][0]["actions"] = [
        {"actionId": action_id, "actionType": kind, "blockingType": "HARD"} for kind, action_id in actions
    ]
    return robot, order


def action_status(robot, action_id):
    return next(a for a in robot.action_states if a["actionId"] == action_id)


@BOTH
def test_action_failure_fails_the_next_pick_and_leaves_no_load(major):
    robot, order = order_with_actions(major, ("pick", "a-pick"))
    assert robot.handle_command_payload(command("ACTION_FAILURE", action_type="pick")) == (
        "next 1 pick action(s) will fail"
    )
    assert robot.injected_failures == ["ACTION_FAILURE"]
    robot.accept_order(order)
    robot.update(0.1)
    robot.update(0.1)
    failed = action_status(robot, "a-pick")
    assert failed["actionStatus"] == "FAILED" and "injected failure" in failed[robot.v.result_key]
    assert robot.loads == [] and robot.injected_failures == []
    run_until_done(robot)
    assert robot.mission_status == "COMPLETED" and robot.errors == []  # the order finishes, no error entry


@BOTH
def test_action_failure_fails_a_drop_and_the_robot_keeps_the_load(major):
    robot, order = order_with_actions(major, ("pick", "a-pick"))
    robot.handle_command_payload(command("ACTION_FAILURE", action_type="drop"))
    robot.accept_order(order)
    run_until_done(robot)
    assert action_status(robot, "a-pick")["actionStatus"] == "FINISHED"
    drop = action_status(robot, "a-drop")
    assert drop["actionStatus"] == "FAILED" and "injected failure" in drop[robot.v.result_key]
    assert len(robot.loads) == 1  # the drop did not happen
    assert robot.mission_status == "COMPLETED"


@BOTH
def test_action_failure_counts_down_over_several_actions_and_only_hits_its_type(major):
    robot, order = order_with_actions(major, ("pick", "a-pick"), ("drop", "d-1"), ("pick", "p-2"))
    robot.handle_command_payload(command("ACTION_FAILURE", action_type="pick", count=2))
    robot.accept_order(order)
    run_until_done(robot)
    statuses = {a["actionId"]: a["actionStatus"] for a in robot.action_states}
    assert statuses["a-pick"] == "FAILED" and statuses["p-2"] == "FAILED"
    assert statuses["d-1"] == "FAILED"  # no load, the simulator's own failure
    assert robot.action_failures == {}


def test_action_failure_clear_removes_pending_failures_and_bad_params_are_ignored():
    robot = Robot("robot_01")
    assert robot.handle_command_payload(command("ACTION_FAILURE", "clear")).startswith("ignored clear")
    for params in (
        {},
        {"action_type": "charge"},
        {"action_type": 1},
        {"action_type": "pick", "count": 0},
        {"action_type": "pick", "count": 11},
        {"action_type": "pick", "count": True},
        {"action_type": "pick", "x": 1},
    ):
        assert robot.handle_command_payload(command("ACTION_FAILURE", **params)).startswith("ignored"), params
    assert robot.action_failures == {}
    robot.handle_command_payload(command("ACTION_FAILURE", action_type="pick", count=3))
    assert robot.action_failures == {"pick": 3}
    assert robot.handle_command_payload(command("ACTION_FAILURE", "clear")) == "pending action failures cleared"
    assert robot.action_failures == {} and robot.injected_failures == []


@BOTH
def test_error_non_fatal_is_reported_in_every_state_and_the_robot_keeps_working(major):
    robot = driving_robot(major)
    assert robot.handle_command_payload(command("ERROR", level="WARNING", type="lidarDirty", description="wipe")) == (
        "WARNING error lidarDirty injected"
    )
    assert robot.injected_failures == ["ERROR"] and robot.state_requested
    for _ in range(3):
        robot.update(0.1)
        [reported] = robot.state_message()["errors"]
        assert reported["errorType"] == "lidarDirty" and reported["errorLevel"] == "WARNING"
        assert reported["errorDescription"] == "wipe"
    assert robot.mission_status == MOVING and robot.state_message()["driving"] is True
    assert robot.handle_command_payload(command("ERROR", "clear")) == "error cleared"
    assert robot.errors == [] and robot.injected_failures == []


@BOTH
def test_error_default_type_and_survives_a_dropped_error_of_the_same_type(major):
    robot = driving_robot(major)
    robot.handle_command_payload(command("ERROR", level="WARNING", type="batteryLow"))
    robot.handle_command_payload(command("ERROR", level="WARNING"))  # replaces the first
    assert types(robot) == ["injectedError"]
    robot.handle_command_payload(command("ERROR", level="WARNING", type="batteryLow"))
    robot.battery = 50
    robot.update(0.1)  # _sync_battery_low drops "batteryLow" errors
    assert types(robot) == ["batteryLow"]


def test_error_levels_follow_the_vda_version():
    for major, allowed, refused in (("v2", ("WARNING", "FATAL"), ("URGENT", "CRITICAL")), ("v3", ("URGENT",), ())):
        robot = Robot("robot_01", vda_major=major)
        for level in allowed:
            assert (
                robot.handle_command_payload(command("ERROR", level=level)) == f"{level} error injectedError injected"
            )
        for level in refused:
            result = robot.handle_command_payload(command("ERROR", level=level))
            assert result.startswith("ignored ERROR: level must be one of") and "WARNING" in result
    robot = Robot("robot_01")
    for params in (
        {},
        {"level": "SEVERE"},
        {"level": "FATAL", "type": "bad type"},
        {"level": "FATAL", "type": ""},
        {"level": "FATAL", "type": "a" * 65},
        {"level": "FATAL", "description": "x" * 201},
        {"level": "FATAL", "description": 3},
        {"level": "FATAL", "x": 1},
    ):
        assert robot.handle_command_payload(command("ERROR", **params)).startswith("ignored"), params
    assert robot.errors == [] and robot.handle_command_payload(command("ERROR", "clear")).startswith("ignored clear")


@BOTH
def test_fatal_error_stops_an_active_order_like_battery_empty_and_refuses_new_orders(major):
    robot = driving_robot(major)
    x = robot.x
    robot.handle_command_payload(command("ERROR", level="FATAL", type="scannerDirty"))
    robot.update(0.1)
    robot.update(0.1)
    state = robot.state_message()
    assert robot.mission_status == FAILED and robot.x == x
    assert state["driving"] is False and robot.velocity == 0
    assert state["orderId"] == "o-1" and state["nodeStates"]  # the order is kept, as after batteryEmpty
    assert types(robot) == ["scannerDirty"]
    # a new order is refused, an update of the stopped one gets the "not available" rejection
    assert robot.accept_order(make_order(order_id="o-2")) is False
    assert robot.order_id == "o-1"
    update = make_order(order_id="o-1")
    update["orderUpdateId"] = 1
    assert robot.accept_order(update) is False
    assert "FATAL" in robot.errors[-1]["errorDescription"]


@BOTH
def test_fatal_error_clear_lets_the_robot_work_again_like_a_recharged_battery(major):
    robot = driving_robot(major)
    robot.handle_command_payload(command("ERROR", level="FATAL"))
    robot.update(0.1)
    robot.update(0.1)
    robot.handle_command_payload(command("ERROR", "clear"))
    assert robot.errors == [] and robot.mission_status == FAILED  # stays FAILED, as after batteryEmpty recovers
    # As after batteryEmpty: the stopped order stays until a cancelOrder frees the robot, then a new order is taken.
    assert robot.accept_order(make_order(order_id="o-2")) is False
    act(robot, "cancelOrder", orderId="o-1")
    assert robot.accept_order(make_order(order_id="o-2", points=((robot.x, robot.y), (robot.x + 2, robot.y))))
    run_until_done(robot)
    assert robot.mission_status == "COMPLETED"


def test_fatal_error_on_an_idle_robot_refuses_orders_until_cleared():
    robot = Robot("robot_01")
    robot.handle_command_payload(command("ERROR", level="FATAL"))
    robot.update(0.1)
    assert robot.mission_status == "IDLE"
    assert robot.accept_order(make_order()) is False
    robot.handle_command_payload(command("ERROR", "clear"))
    assert robot.accept_order(make_order()) is True
