# SDK integration test guide

For Maxence and SDK maintainers. The CLI targets the S1 SDK 0.1.0 manual. Unit tests use contract doubles; no real SDK or robot integration result is claimed yet.

## 1. Install in an isolated environment

Run from the repository root. Start on Linux or macOS, the platforms documented by the SDK.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install /path/to/p1_ros2_0.1.0/src/p1_sdk
python -m pip install -e .
pulsar --version
pulsar --json doctor
python -m unittest discover -s tests -v
```

Expected: CLI version 0.2.0, `sdk_available: true`, and all unit tests pass. `doctor` checks importability, not API compatibility. OpenSSL is used by the upstream fake agent; check its availability if the fake agent fails to start.

## 2. Run local packaging examples

```sh
pulsar bundle validate examples/inspection
pulsar bundle compile examples/inspection --output inspection.pulsar-bundle
pulsar bundle info inspection.pulsar-bundle
```

Expected: valid schema, manifest plus resource file, verified checksums. Repeating compile against the same output must fail without overwriting it. Choose a new filename to rebuild.

## 3. Exercise the upstream protocol test agent

```sh
pulsar --fake robot status
pulsar --fake robot readiness
pulsar --fake robot watch --count 3
pulsar --fake execution trace --count 3
pulsar --fake service echo robot state --count 3
pulsar --fake log --lines 20
```

Each command starts and closes its own upstream `FakeAgent`; these commands do not share a persistent session. Confirm three fresh NDJSON records for each bounded telemetry stream. The test agent is not a physics simulation. Record unsupported test agent queries separately from results from the real agent.

## 4. Verify commands that only read robot data against S1

Use a dedicated paired client. Reusing an identity can replace another client's connection. Run observers from a separate pairing identity if an execution client is active.

```sh
pulsar --pairing /secure/path/pairing.txt login sdk-test
pulsar --profile sdk-test robot status
pulsar --profile sdk-test robot readiness
pulsar --profile sdk-test robot phases
pulsar --profile sdk-test robot watch --count 10
pulsar --profile sdk-test sessions list
pulsar --profile sdk-test sessions files SESSION_FOLDER
pulsar --profile sdk-test sessions fetch SESSION_FOLDER journal.json --output downloaded-journal.json
pulsar journal downloaded-journal.json --csv downloaded-journal.csv
```

Replace SESSION_FOLDER with a returned session. Confirm the downloaded byte count and hash; an existing output must never be overwritten. Pairing files and downloaded sessions stay outside Git.

## 5. Validate attached execution separately

Do this only in the robot's normal commissioning setup, after checking the selected phase and readiness. Starting a phase can actuate hardware even though this CLI never arms the velocity gate or sends velocity commands.

```sh
pulsar --profile sdk-test execution start --bundle inspection.pulsar-bundle --duration 30
```

Expected: `phase.started`, then `phase.ended` if the phase finishes. On timeout or Ctrl+C, the client requests quit and closes. Verify the actual robot stop independently; a quit acknowledgement is not proof of physical stop. Check that refusing a start does not stop another client's phase. The CLI should reject starting when a phase is already active.

From a separately paired observer:

```sh
pulsar --pairing /secure/path/observer-pairing.txt execution trace --count 10
```

`execution stop` explicitly requests quit for the active phase. It is not an emergency stop. `logout sdk-test` removes the local profile reference but does not revoke robot pairing credentials.

## Integration results to record

| Check | Result to record |
| --- | --- |
| Environment | OS, Python, SDK version/commit, robot model |
| Robot constructor | pairing file support, allowed_phases, expect_model |
| Queries | status, readiness, sessions.list, session.files, logs.tail |
| Telemetry | state.seq, dataclass serialization, unknown values, disconnect |
| Downloads | get_file return order, existing temporary destination, checksums |
| Execution | start return folder, wait_phase_end, quit, lease ownership |
| Journal | read_journal keys, CSV writer behavior |
| Cleanup | client/test agent stops on success, failure and Ctrl+C |

Include commands, exit codes and sanitized output in an issue. Do not include pairing URLs, tokens, private keys or raw robot recordings. `bundle install` and `service list` intentionally return exit 6 until the SDK exposes those capabilities.
