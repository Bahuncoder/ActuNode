# ActuNode build plan

The plan as written in *Company Vision & Full Execution Plan* (October 2026; kept in `docs/company/`,
not in git). This file is the reference and does not track status. **Progress is tracked in
[PROGRESS.md](PROGRESS.md).**

## First-week sprint: "What to build this week" (plan p. 15)

- **Day 1**: Git repo, Docker Compose with Mosquitto, FastAPI skeleton, React app
- **Day 2**: Robot simulator process: `robot_id`, `x`, `y`, `battery`, `mission_status`, MQTT status publishing
- **Day 3**: Mission sender endpoint + state machine `IDLE → ACCEPTED → MOVING → COMPLETED`
- **Day 4**: Robots on a web page + raw MQTT message stream
- **Day 5**: One failure: `BLOCKED_PATH`, shown in the UI and logged
- **Day 6**: Record messages to a JSONL session file
- **Day 7**: Replay the JSONL file + short demo video

**Definition of done:** a friend can clone the repo, run one command, open a local URL,
create three robots, send one mission, inject one failure, and replay the session.

## Eight-week build plan (plan p. 7)

Week 1 starts Friday 9 October 2026; each week runs Friday to Thursday.

| Week | Dates | Objective | Output |
|---|---|---|---|
| 1 | 9–15 Oct | Study VDA 5050 concepts, MQTT topics, AMR state machines | Notes + message schemas + Docker Mosquitto |
| 2 | 16–22 Oct | One fake AMR process with battery, pose and state | Robot publishes status every second |
| 3 | 23–29 Oct | Mission sender and state transitions | Move job from start to destination |
| 4 | 30 Oct – 5 Nov | Simulate 5–10 robots and a simple warehouse map | Multi-robot screen with location/state |
| 5 | 6–12 Nov | Message inspector and validation | Readable message stream + errors |
| 6 | 13–19 Nov | Failure injection | Blocked path, low battery, disconnect, invalid payload |
| 7 | 20–26 Nov | Record/replay | Session file can reproduce incident |
| 8 | 27 Nov – 3 Dec | Publish demo + README + 3-minute video | GitHub repo + pitch demo for friends/integrators |

## After the eight weeks: six-month milestones (plan p. 8)

1. **Developer credibility**: easy to run, documented message flow, sample scenarios, blog posts, failure cases.
2. **Real integrations**: connect one real AMR or open-source robot stack (ROS 2 demos, open-source simulation, a low-cost robot).
3. **Automated tests**: scenarios become test suites; `robotlab test` validates an integration.
4. **First external users**: system integrators, robotics clubs, warehouse engineers, small AMR vendors.

## Phase 2: weeks 9–16 (written 13 Oct 2026, D-44)

The eight-week plan ended with v0.1.0. Phase 2 turns the six-month milestones above into weeks, in this
order: scenario tests first (milestone 3: the product step that needs no hardware), sample scenarios on top
of them (milestone 1), then one real open-source robot stack (milestone 2); milestone 4 (first users) runs
alongside through outreach. Dates continue the calendar for reference only: a week is done when its work
and its quality gate are done (D-30). **Decision point after Week 10:** what the first user conversations
say can reorder weeks 11–16.

| Week | Dates (reference) | Objective | Output |
|---|---|---|---|
| 9 | 4–10 Dec | Scenario format and runner | A scenario file (YAML: steps such as send mission, inject failure, wait; expectations such as robot status, error, connection, validation rule) and an `actunode test` command that runs it against the stack, with readable and JUnit XML output and exit codes. The P-1042 incident passes as a scenario. |
| 10 | 11–17 Dec | Expectations and sample scenarios | "Within N s" / "never" timing semantics, expectations on messages (topic + JSON pattern), every run recorded as a session; five sample scenarios (P-1042, low battery during a mission, disconnect during a mission, invalid traffic, cancel and resume) shipped in `scenarios/`. Decision point. |
| 11 | 18–24 Dec | Testing a system under test | Scenarios that check what an external master control does when ActuNode's simulated robots misbehave (e.g. "after pathBlocked, the master sends cancelOrder or an order update within 10 s"): ActuNode simulates the robots, an external fleet manager sends the orders. Output: the plan's demo question "does the system cancel, reroute or escalate?" answered by a scenario. |
| 12 | 25–31 Dec | Scenarios in CI | A Docker-based runner (`docker compose run … actunode test scenarios/`) and a GitHub Actions example; ActuNode's own CI runs the sample scenarios. |
| 13 | 1–7 Jan | Real stack, part 1 | A ROS 2 simulated robot (Nav2, headless) behind the open-source VDA 5050 connector, as an optional Docker profile; ActuNode sends it a mission and validates its traffic. |
| 14 | 8–14 Jan | Real stack, part 2 | The sample scenarios run against the ROS 2 robot; a conformance report of what passes and fails (and upstream reports where the connector deviates from the spec); a "connect your own robot" guide. |
| 15 | 15–21 Jan | Developer credibility | Failure-case catalogue, scenario gallery, message-flow walkthroughs; drafts of two blog posts for the founder to publish. |
| 16 | 22–28 Jan | Ready for external users | Onboarding path from the README to a first passing scenario, issue triage routine, v0.2.0 release. |

Each week ends with its quality gate (independent review, tests for every fix, e2e in all CI configurations,
docs), as in Weeks 1–8.

## Phase 3: the behaviour suite (weeks 17–24, written 7 Dec 2026, D-71)

Both people who answered discovery in full asked for the same thing: **scripted scenarios with pass/fail on the
whole state sequence**, for the behaviour VDA 5050 leaves open (an AGV integrator on the robot side, a master-control
engineer at an AMR company on the fleet-control side). That is stage 2 of the vision (test infrastructure), earned
by user demand as p. 14 asks. Phase 3 builds it for both sides and makes it easy for an outside team to run on
their own test setup in about 30 minutes. Money is not a goal of this phase (vision p. 8: feedback first).

| Week | Objective | Output |
|---|---|---|
| 17 | Rules over a whole state sequence | A `rules:` section in a scenario, checked against every state message of a robot for the whole run: lastNodeSequenceId never goes back within an order; orderUpdateId never goes back; headerId increases; a cancelled or paused robot does not move until a new order or `stopPause`; a finished order has no node or edge states and only FINISHED or FAILED actions. The report names the first message that broke a rule and the rule's spec section. |
| 18 | Master control under test | A scenario pack where ActuNode's simulated robots behave in ways the spec allows and the suite checks what the master control does next: a failed action (order counted as finished, next order sent), a short MQTT disconnect (same order kept, orderUpdateId continues), error levels (WARNING keeps dispatching, FATAL stops it), several nodes reached in one state. (Another map: Week 20, D-72.) |
| 19 | Robot under test | The robot-side list as a pack: lastNodeId on cancel mid-edge and after a reset, pause and resume between nodes, order update mid-mission, reconnect with the active order, single-node and empty orders. Runs against the simulator and the ROS 2 robot; report in the conformance docs. |
| 20 | Map version and factsheet vs reality | `mapVersion` modelled in the simulator and checked; an order for another map or map version refused, and the master control's answer checked; a check that compares a robot's factsheet (declared actions, speeds, limits) with what it actually does in a run. |
| 21 | Trial kit | One command that runs a pack against an outside broker (`actunode suite run --side master-control\|robot --broker …`), a shareable report (HTML and JUnit), and a "30-minute trial" guide written for someone who has never seen ActuNode. |
| 22 | Trials with the people who asked | Scenario packs built from each interviewee's own list, run with them on their test setup; what fails or is missing goes back into weeks 17–21. |
| 23 | Hosted beta | ActuNode Cloud live (waits on the founder's accounts, docs/HOSTED_DEPLOY.md), so a trial needs no Docker install. |
| 24 | Release | Quality gate, v0.5.0, a blog post "What VDA 5050 leaves open" built from the failure catalogue. |

**What the founder does alongside (not code):** the follow-up call (questions in docs/discovery/INTERVIEW_GUIDE.md,
"Follow-up call"); ask each interviewee how they judge pass/fail today and whether they would run a pack on a test
setup; ask each for one introduction; the hosted accounts; the ROS Discourse sign-in for the two held contacts;
publishing the blog drafts. Answers can reorder weeks 18–22.

## After Phase 2: the vision's longer road (plan pp. 7, 9, 10, 14; added 20 Nov 2026)

Phases 1 and 2 cover the vision's first two time steps. The rest, as the vision states it, for reference. The vision
says each later stage must be **earned by user demand, not imagined early** (p. 14), so the order after Phase 2 comes
from what users ask for (D-44), not from this list.

| Time (p. 7) | Step | Expansion stage (p. 14) | Business stage (p. 9) |
|---|---|---|---|
| 0–8 weeks | Open-source simulator | 1. Debugging lab: simulator, inspector, failure injection, replay | Free: open source, community adoption |
| 3 months | Integration lab | 2. Test infrastructure: scenario tests, CI for robot workflows | Pro developer: hosted scenarios, team workspaces, CI integration (monthly SaaS) |
| 6 months | Pilot with an integrator | (services) | Services: paid pilots that feed the roadmap |
| 12 months | Adapter SDK | 3. One API across VDA 5050, ROS 2 and vendor REST APIs | Integration team: private adapters, test suites, support (annual) |
| 24 months | Edge gateway | 4. An industrial computer between robots, PLCs, WMS and cloud | Enterprise: gateway, SSO, audit logs, custom connectors |
| later | Operations platform | 5. Traffic, analytics, exception handling, remote operations | |

**Customer discovery (p. 10):** 30 conversations in 60 days (by 8 Dec 2026), research and not a pitch, across five
segments: system integrators, AMR startups, warehouse engineers, university labs, open-source maintainers. Five
interviews a week (p. 12). No revenue target in the first phase: the goal is feedback (p. 8).

## Demo scenario (plan p. 5)

WMS job: move pallet **P-1042** from **Receiving Door 2** to **Storage A17**.
ActuNode turns it into a robot mission, publishes it, updates robot status, shows the route,
records every event. Then: inject a blocked path and verify the system cancels, reroutes or escalates.

## Weekly cadence (plan p. 12)

- **Monday**: choose the sprint objective.
- **Wednesday**: internal demo.
- **Friday**: ship something public or record a demo.
- **Weekend**: user outreach and learning (target: 30 conversations in 60 days).

## Guardrails

- Engineering tool first (logs, messages, replay), **not** a pretty fleet dashboard.
- VDA 5050 / MQTT only at the start. One workflow, done well.
- Keep schema/version support modular (VDA 5050 3.0 is new and will evolve).
- Real robot control only with safeguards; position the MVP as testing and debugging.
