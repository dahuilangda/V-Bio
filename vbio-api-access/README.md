# V-Bio API Access and PyMOL Skills

[简体中文](README_zh.md)

Two skills for AI assistants, installed together from one directory. `vbio` prepares, submits, and tracks V-Bio jobs through the API Access gateway and moves tasks between V-Bio deployments as `.vbio` workspace archives. `pymol` lets the assistant operate PyMOL for the user through a persistent local session to load results, inspect, measure, and render.

## Install

Copy [`vbio/`](vbio/) and [`pymol/`](pymol/) to the assistant's skills directory.

| Assistant | Project | User |
| --- | --- | --- |
| Codex | `.agents/skills/vbio/`, `.agents/skills/pymol/` | `~/.agents/skills/vbio/`, `~/.agents/skills/pymol/` |
| Claude Code | `.claude/skills/vbio/`, `.claude/skills/pymol/` | `~/.claude/skills/vbio/`, `~/.claude/skills/pymol/` |
| WorkBuddy | `.workbuddy/skills/vbio/`, `.workbuddy/skills/pymol/` | `~/.workbuddy/skills/vbio/`, `~/.workbuddy/skills/pymol/` |
| ZCode | `.zcode/skills/` or `.agents/skills/` | `~/.zcode/skills/` or `~/.agents/skills/` |

Or install both for the current user with one command, into the directory Codex and ZCode share:

```sh
git clone --depth 1 https://github.com/dahuilangda/V-Bio.git \
  && mkdir -p ~/.agents/skills \
  && cp -r V-Bio/vbio-api-access/vbio V-Bio/vbio-api-access/pymol ~/.agents/skills/ \
  && rm -rf V-Bio
```

Then select `vbio` and `pymol` in the assistant's skill list. `pymol` needs PyMOL on the machine; see [Install PyMOL](#install-pymol).

## API Access skill

The client is a single Python script. It validates a job manifest locally, sends it to the gateway, and keeps a record of every task in the working directory. The `SKILL.md` tells an assistant when and how to call the client.

| Workflow | Submit | Follow | Download |
| --- | --- | --- | --- |
| Prediction | yes | yes | `.zip` or `.vbio` |
| Virtual Screening | yes | yes | `.zip` or `.vbio`, ranking as JSON |
| Docking | yes | yes | `.zip` or `.vbio` |
| Peptide Design | yes, with [ESM3 or RFD4](vbio/references/peptide-design.md) | yes | `.zip` or `.vbio` |
| Lead Optimization | web app only | yes | `.zip` or `.vbio` |

Any workflow can also be imported into a project from a `.vbio` archive.

### Requirements

- Python 3.8 or later on the machine that runs the assistant. The client uses only the standard library.
- curl on `PATH`.
- Network access to the gateway.
- A project token with Submit permission. Create it in V-Bio under **API → Token Registry**.

![Token registry](assets/token-registry.png)

### Setup

Open **API → Command Builder → Environment** in V-Bio for the gateway URL and project ID.

```sh
export VBIO_API_BASE='https://<host>/vbio-api'
export VBIO_PROJECT_ID='<project uuid>'
read -rsp 'V-Bio token: ' VBIO_API_TOKEN
export VBIO_API_TOKEN
```

![Command Builder environment](assets/command-builder.png)

Start the assistant from the same shell so it inherits the variables. A token is bound to one project. For a second project, use a second environment or pass the connection as JSON on stdin with `--connection-stdin`. Details are in [connection setup](vbio/references/connection.md).

When the assistant starts a fresh shell for every command, save the connection once. The command asks for the three settings and keeps them in `~/.vbio/connection.json`, readable by their owner alone.

```sh
python3 <skill>/scripts/vbio.py connection save
```

### Usage

Run the client from the working directory that should hold the task records.

```sh
python3 <skill>/scripts/vbio.py connection save
python3 <skill>/scripts/vbio.py project
python3 <skill>/scripts/vbio.py submit job.json --dry-run
python3 <skill>/scripts/vbio.py submit job.json --approved-preview <preview_id>
python3 <skill>/scripts/vbio.py wait <task_id> --format vbio
python3 <skill>/scripts/vbio.py import task.vbio
```

| Command | Purpose |
| --- | --- |
| `connection` | `save` the connection settings for this user, or `clear` them. |
| `project` | Check the project, its workflow, and the token's Submit permission. |
| `capabilities` | List the features and constraints of every engine. |
| `residues` | Convert SMILES into residue definitions for one engine. |
| `submit` | Validate a manifest offline with `--dry-run`, or send it. |
| `tasks` | List task records kept in this working directory. Works offline. |
| `status` | Read the state of one or more tasks from the gateway. |
| `wait` | Poll one task until it finishes and download its archive. |
| `results` | Download the result archive. `--format zip` for engine output, `--format vbio` for a workspace. |
| `workspace` | Download the task as a `.vbio` workspace. Same as `results --format vbio`. |
| `import` | Upload a `.vbio` workspace into the configured project. |
| `cancel`, `delete` | Stop a running task, or delete a finished task and its results. Both need `--yes`. |
| `metrics` | Read the summary metrics of a finished prediction. |
| `screening` | Read the compound ranking of a Virtual Screening task. |
| `stats` | Summarize the tasks recorded in this working directory. |

Exit codes: `0` success, `1` error, `3` the task ended in `FAILURE` or `REVOKED`, `4` the wait budget ran out, `64` usage error, `130` interrupted.

### How it works

**Manifest.** A JSON object with `workflow`, `fields`, and `files`. The client checks it against the allowed keys for the workflow before any network call. See [input mapping](vbio/references/command-builder.md).

**Approval.** `submit --dry-run` prints a `preview_id` derived from the manifest, the files' checksums, and the connection. `--approved-preview <id>` sends the request only when that ID still matches, so a changed input cannot reuse an earlier approval.

**Task records.** `.vbio/tasks.sqlite3` in the working directory stores the task ID, name, last observed state, and downloaded paths, keyed by gateway, project, and task ID. It never stores the token.

**Archives.** A `.zip` is the raw engine output. A `.vbio` archive also carries the inputs, settings, and result metrics, and `import` recreates it as a new task in a project of the same workflow.

## PyMOL skill

An agent skill that opens PyMOL in a window on the user's machine and lets an assistant operate it, so the user watches every change. The user says what they want in plain words; the assistant loads a structure, inspects it, selects, colors and labels, measures contacts, pockets, interfaces and surface areas, aligns models, applies figure series and renders figures, one command at a time.

### Requirements

- Python 3.9 or later on the machine that runs the assistant.
- A desktop session on that machine.
- conda or mamba to install PyMOL.
- Permission for the assistant's commands to connect to 127.0.0.1.
- Codex, Claude Code, WorkBuddy or another assistant that reads `SKILL.md`.

### Install PyMOL

Install PyMOL and verify that the skill finds it:

```bash
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
python3 pymol/scripts/pymol_ctl.py doctor
```

`doctor` prints the PyMOL version, checks that the client can reach the loopback address, reports whether a window can open on this machine, and exits with code 0 when PyMOL can start.

Keep WorkBuddy in the same project directory across turns. Rotate the structure in PyMOL, then ask “Label the pocket from this angle.” Use `--keep-view` when restyling. Leave the window open and use `render` or `stop` only on request.

```bash
python3 pymol/scripts/pymol_ctl.py start
python3 pymol/scripts/pymol_ctl.py load model.cif --name complex
python3 pymol/scripts/pymol_ctl.py inspect
```

Use one view per request. A palette change keeps the current camera. Residue labels are optional and can be deleted as a separate object. For chemical interaction types, install [PLIP separately](pymol/references/troubleshooting.md#optional-plip-installation). `plip` reports interactions locally and draws them only with `--show`.

| Group | Commands |
| --- | --- |
| Session | `doctor`, `start`, `stop`, `status`, `connect`, `history` |
| Data | `load` a structure, result ZIP, `.vbio` workspace, map, saved session or PDB entry; `save`; `inspect`; `sequence` |
| Selections and objects | `select`, `atoms`, `object`, `states` |
| Editing | `edit` hydrogens, waters, chain IDs, residue numbers, secondary structure |
| View | `show`, `hide`, `color`, `spectrum`, `label`, `set`, `get`, `unset`, `setting` |
| Style | `style` studio, complex, pocket, interface, confidence, surface, align, in the figure series `atlas`, `journal`, `slides` or `mono` |
| Analysis | `measure`, `contacts`, `plip`, `pocket`, `interface`, `sasa`, `align` |
| Maps and fields | `map`, `electrostatics`, `symmetry` |
| Figures | `camera`, `scene`, `render`, `movie` |
| Escape hatch | `cmd`, `py` |

Every command prints JSON. Exit code `0` is success, `1` an error with its diagnostic on stderr, `2` invalid usage. `--help` lists the options of every command. Commands marked read-only change nothing.

## Layout

```
vbio/
  SKILL.md                 Instructions for the agent
  scripts/vbio.py          Client: manifests, submission, task records
  scripts/task_history.py  Local task records
  references/              Capability guide, peptide design, examples, API reference, input contract, connection
pymol/
  SKILL.md                 Instructions for the agent
  scripts/pymol_ctl.py     Client: session management and commands
  scripts/pymol_server.py  Server: runs inside the PyMOL environment
  scripts/pymol_ops/       Operations, one module per group, and their registry
  references/              Selections, viewing, analysis, figures, palettes, workflows, troubleshooting
assets/                   Screenshots of the Command Builder and the Token Registry
tests/                    Unit tests of both skills, and tests against a real PyMOL
```

The `pymol` client uses only the Python standard library and runs without PyMOL installed. `start` locates the PyMOL environment and launches the server there.

## Development

Run the tests from the repository root. `test_cli.py` targets a local mock gateway and needs no network; the `pymol` unit tests need no PyMOL. With `PYMOL_SKILL_TEST_PYTHON` pointing at the Python of a PyMOL environment, the integration tests also run: they start a headless session and execute every command.

```bash
python3 -m unittest discover -s vbio-api-access/tests
```

```bash
PYMOL_SKILL_TEST_PYTHON=~/miniforge3/envs/pymol/bin/python \
  python3 -m unittest discover -s vbio-api-access/tests
```

One integration test fetches a structure from RCSB and is skipped without a network.

PyMOL is a trademark of Schrödinger, LLC.
