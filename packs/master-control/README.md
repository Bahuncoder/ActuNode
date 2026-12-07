# Master-control test pack

For a team that builds a master control (fleet manager). It asks: when a robot misbehaves, does your master
control do the sensible thing? Six scenarios, each one a habit real master controls get wrong.

## How to run it

Your master control drives the robot, not ActuNode. ActuNode simulates the robot (`robot_03`), breaks things on
it (injections), and only watches what your master control sends back on MQTT. Nothing is sent for you.

1. Start the lab and give your master control its own login:
   `docker compose run --rm mqtt-init add-master <name>` (see [CONNECT_YOUR_ROBOT.md](../../docs/CONNECT_YOUR_ROBOT.md)
   and the [example fleet manager](../../examples/fleet_manager/README.md)).
2. Let it drive `robot_03` between two locations, for example `RECEIVING_DOOR_1` and `LOADING_DOCK_1` (a pick at the
   first, a drop at the second), and extend orders in short bases on a dense map (the example:
   `--spacing 2 --base 4`).
3. Run the pack: `actunode test packs/master-control/` (or `ACTUNODE_SCENARIOS=./packs/master-control docker compose
   run --rm runner test scenarios/`). Every scenario also checks `rules: all` on the robot's state messages.

Change the topics, locations or timings in the YAML to fit your master control.

## The scenarios

| Scenario | What the robot does | A good master control | What fails it |
|---|---|---|---|
| `blocked_path_reaction` | Reports `pathBlocked` mid-leg and stops | Within 10 s cancels the order, reroutes (a new order) or pauses the robot for an operator | Silence: it waits for the aisle to clear and tells nobody |
| `base_extension` | Drives at 2 m/s on a dense map with a short released base | Extends the base while the robot is still driving | The robot stops at the end of its base and asks for more (`newBaseRequest`) for 30 s |
| `several_nodes_per_state` | Sends its state only every 3 s, so one state reports several nodes passed | Carries on | Takes the jump for a lost position and cancels the order |
| `failed_action` | The next drop ends FAILED; the order still finishes | Sends the next job within 30 s | Waits until every action is FINISHED, so the robot idles for good |
| `error_levels` | Reports a WARNING error, then a FATAL one (and is freed by a cancel), then both are cleared | Dispatches through the warning, sends nothing during the fatal error, resumes after | Holds orders on any error (a warning too), or keeps sending during a fatal error |
| `short_disconnect` | Loses its connection for 5 s mid-leg, then is ONLINE again | Carries on with the same order (updates with higher `orderUpdateId`) | Sends the order again from scratch (`orderUpdateId` 0): the robot rejects it as outdated |

With the example fleet manager the good options (the defaults) pass and the bad ones fail; see its README.
