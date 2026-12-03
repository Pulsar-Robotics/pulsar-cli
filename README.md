# Pulsar CLI

A developer CLI for S1 bundles, phase execution, diagnostics, telemetry and session downloads, using the existing S1 Python SDK. Python 3.10+; ROS is not required.

![Pulsar CLI workflow: prepare, connect, execute and observe.](docs/images/pulsar-cli-workflow.png)

[Workflow vector diagram](docs/images/pulsar-cli-workflow.svg)

![Pulsar CLI architecture: commands and robot data pass through the Pulsar SDK between the CLI and S1.](docs/images/pulsar-cli-architecture.png)

[Architecture vector diagram](docs/images/pulsar-cli-architecture.svg)

Status: implemented against the SDK 0.1.0 manual shared on Slack. Tests use SDK contract doubles. The real SDK source/release is not available in this workspace, so SDK integration and robot validation are still pending. This package does not include or reimplement the robot transport.

SDK maintainers: follow the [integration test guide](docs/SDK_TESTING.md), starting with the upstream fake agent. A ready-to-compile recipe is included in [examples/inspection](examples/inspection/manifest.json).

## Pulsar workflow

Local bundle commands work without the SDK. A Pulsar bundle is a **phase recipe**: a versioned manifest selecting an existing SDK phase and its options, plus optional resources. Bundles describe phases already available through the Pulsar SDK.

```sh
pulsar bundle new inspection --phase readonly
pulsar bundle validate inspection
pulsar bundle compile inspection --output inspection.pulsar-bundle
pulsar bundle info inspection.pulsar-bundle
```

Edit `inspection/manifest.json` to configure the recipe:

```json
{
  "schema_version": 1,
  "name": "inspection",
  "version": "0.1.0",
  "phase": "readonly",
  "options": {}
}
```

Validation checks the local schema and files, not robot readiness or phase-specific options. Only `manifest.json` and `resources/` are packaged. Archives include SHA-256 checksums, reject duplicate/traversing paths and have a 32 MiB payload limit. Checksums detect corruption; archives are not signed. Resources are packaged for sharing and inspection; they are not uploaded or executed by `execution start`.

With the SDK installed and a dedicated pairing file:

```sh
pulsar --pairing pairing.txt login lab
pulsar --profile lab robot readiness
pulsar --profile lab execution start --bundle inspection.pulsar-bundle --duration 60
pulsar --profile lab execution trace --count 10
pulsar --profile lab execution stop
pulsar --profile lab service echo robot state --count 10
pulsar --profile lab log --lines 100
pulsar logout lab
```

`login` verifies the SDK connection and saves a reference to the pairing file under `~/.pulsar/profiles/`; it does not copy the pairing secret. Use `--profile NAME` explicitly. `PULSAR_CONFIG_DIR` overrides the config directory. `logout` only removes that local reference; it does not revoke robot credentials or disconnect other processes.

`execution start --phase NAME --options options.json` also supports direct phase invocation. It stays connected until the SDK reports phase completion, with a default 180-second maximum attached runtime. On timeout or Ctrl-C it requests phase stop before closing the connection. Stop requests are not confirmation that the robot has physically stopped. The CLI does not arm the velocity gate or send velocity commands; starting an SDK phase can nevertheless actuate the robot. Phase options and readiness remain enforced by the robot. There is no detached execution mode.

`execution trace` polls live status and emits NDJSON. `execution stop` sends the documented quit request; it is not an emergency stop.

`bundle install` and `service list` return an explicit unsupported error (exit 6): the documented SDK has neither a bundle deployment API nor a service discovery API. There is no simulated successful installation or fabricated registry. Publication, dependency resolution, signing and arbitrary application execution are not implemented.

## Install

Obtain the SDK release from the team, then install both packages:

```sh
python -m pip install /path/to/p1_ros2_0.1.0/src/p1_sdk
python -m pip install /path/to/pulsar-cli
pulsar doctor
```

To get this repository first:

```sh
git clone https://github.com/Pulsar-Robotics/pulsar-cli.git
cd pulsar-cli
python -m pip install -e .
```

The upstream package and model identifiers retain their historical `p1` names. The product is S1.

## Commands

Global options go before the command. Supply a pairing **file**, rather than a credential in shell history. Default: `~/.p1/pairing.txt`.

```sh
pulsar --pairing pairing.txt robot status
pulsar --pairing pairing.txt robot readiness
pulsar --pairing pairing.txt robot phases
pulsar --pairing pairing.txt robot watch --hz 2 --count 10
pulsar --json --pairing pairing.txt robot logs --lines 100
pulsar --pairing pairing.txt sessions list
pulsar --pairing pairing.txt sessions files SESSION
pulsar --pairing pairing.txt sessions fetch SESSION FILE --output download.bin
pulsar journal recording.bin --csv recording.csv
```

`phases` lists phase readiness through the documented readiness query. Diagnostic commands do not start phases; only explicit `execution start` requests a phase and its lease. Use a dedicated paired client: the SDK replaces an existing connection using the same client identity. A separate observer terminal needs a different paired client.

Output is JSON (indented by default; compact with `--json`). Watch emits NDJSON with fresh sequence numbers only and fails if telemetry stops arriving. Unknown numeric values become JSON `null`. Credential fields and pairing URLs are redacted; arbitrary SDK exception text is not printed.

Downloads verify the SHA-256 checksum and byte count before creating the destination, and refuse to overwrite existing files. CSV exports also refuse existing destinations.

## SDK stand-in

Once the SDK is installed:

```sh
pulsar --fake robot status
pulsar --fake robot watch --count 3
```

This starts the upstream protocol stand-in, not a physics simulation. The CLI closes its connection and stand-in on completion or interruption. `--model p1_v4` or `--model p1_v4_noarms` enforces a model match. `--timeout 15` controls connection/query and fresh-telemetry timeouts.

## Development

```sh
python -m unittest discover -s tests -v
```

Exit codes: 0 success, 2 invalid input/local file error, 3 missing SDK, 4 connection/SDK/telemetry failure, 5 download verification failure, 6 unsupported SDK capability, 130 interrupted. Argument syntax errors follow argparse's standard text output and exit code 2.

Reference: the team-provided S1 ROS 2 SDK manual, version 0.1.0. Request the SDK release and its documentation from Pulsar. The existing SDK CLI already provides `probe`, `echo`, `fake-agent` and `journal`; this package adds a structured operator command surface.


License: MIT for this CLI. The upstream SDK is distributed separately under its own terms.
