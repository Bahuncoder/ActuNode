"""The state-sequence rules (D-71): pass, fail and skip cases of each, as pure functions."""

from actunode import rules

T = "uagv/v2/ActuNode/robot_01"


def state(header, **fields):
    return {"topic": f"{T}/state", "payload": {"headerId": header, "timestamp": f"t{header}", **fields}}


def conn(value):
    return {"topic": f"{T}/connection", "payload": {"connectionState": value}}


def run(name, messages):
    return rules.RULES[name]("robot_01", messages)


def test_header_id_increases_passes_and_fails_on_decrease_and_repeat():
    assert run("header_id_increases", [state(1), state(2), state(5)]) == []
    (found,) = run("header_id_increases", [state(1), state(2), state(2), state(1)])
    assert (found.rule, found.robot, found.header_id, found.timestamp) == ("header_id_increases", "robot_01", 2, "t2")
    assert "repeated" in found.explanation
    assert "went back" in run("header_id_increases", [state(4), state(3)])[0].explanation


def test_header_id_reset_allowed_after_connection_loss_only():
    for lost in ("CONNECTIONBROKEN", "OFFLINE", "CONNECTION_BROKEN"):
        assert run("header_id_increases", [state(8), conn(lost), state(1)]) == []
    assert run("header_id_increases", [state(8), conn("ONLINE"), state(1)])  # ONLINE alone excuses nothing
    # the exception covers one gap only
    assert run("header_id_increases", [state(8), conn("OFFLINE"), state(1), state(1)])


def test_header_id_skips_messages_without_it():
    assert run("header_id_increases", [state(3), {"topic": f"{T}/state", "payload": {}}, state(4)]) == []


def test_last_node_and_order_update_never_go_back_within_an_order():
    for name, field in (
        ("last_node_never_goes_back", "lastNodeSequenceId"),
        ("order_update_never_goes_back", "orderUpdateId"),
    ):
        ok = [
            state(1, orderId="a", **{field: 2}),
            state(2, orderId="a", **{field: 2}),
            state(3, orderId="a", **{field: 4}),
        ]
        assert run(name, ok) == []
        bad = ok + [state(4, orderId="a", **{field: 0})]
        (found,) = run(name, bad)
        assert found.header_id == 4 and field in found.explanation
        # a new order, or no order, starts again
        assert run(name, ok + [state(4, orderId="b", **{field: 0})]) == []
        assert run(name, ok + [state(4, orderId="", **{field: 0}), state(5, orderId="", **{field: 0})]) == []
        assert run(name, ok + [state(4, orderId="a")]) == []  # field missing: skipped


def test_paused_robot_stands_still():
    def at(header, x, driving=False):
        return state(header, paused=True, driving=driving, agvPosition={"x": x, "y": 0.0})

    assert run("paused_robot_stands_still", [at(1, 1.0), at(2, 1.04)]) == []
    (found,) = run("paused_robot_stands_still", [at(1, 1.0), at(2, 1.2)])
    assert found.header_id == 2 and "moved" in found.explanation
    assert run("paused_robot_stands_still", [at(1, 1.0), at(2, 1.0, driving=True)])  # driving while paused
    # not paused in one of the two, or no position: nothing to compare
    assert run("paused_robot_stands_still", [at(1, 1.0), state(2, paused=False, agvPosition={"x": 9, "y": 0})]) == []
    assert run("paused_robot_stands_still", [at(1, 1.0), state(2, paused=True, driving=False)]) == []


def test_finished_means_stopped():
    done = {"nodeStates": [], "edgeStates": []}
    assert run("finished_means_stopped", [state(1, driving=False, **done)]) == []
    assert run("finished_means_stopped", [state(1, driving=True, nodeStates=[{}], edgeStates=[])]) == []
    assert run("finished_means_stopped", [state(1, **done)]) == []  # driving missing: skipped
    (found,) = run("finished_means_stopped", [state(1, driving=False, **done), state(2, driving=True, **done)])
    assert found.header_id == 2


def test_check_reports_the_first_violation_per_rule_and_counts_states():
    messages = [state(2), state(1), state(1), conn("ONLINE")]
    assert [v.rule for v in rules.check("robot_01", messages)] == ["header_id_increases"]
    assert rules.count_states(messages) == 3
    assert "headerId 1, timestamp t1" in rules.check("robot_01", messages)[0].describe()
