# V-Bio API Access and PyMOL Skills

[简体中文](README_zh.md)

Use `vbio` to manage tasks and download results. Use `pymol` to inspect, measure and render structures. Install either skill or both.

## Install

Choose a target directory for [`vbio/`](vbio/) and [`pymol/`](pymol/).

| Assistant | Project | User |
| --- | --- | --- |
| Codex | `.agents/skills/vbio/`, `.agents/skills/pymol/` | `~/.agents/skills/vbio/`, `~/.agents/skills/pymol/` |
| Claude Code | `.claude/skills/vbio/`, `.claude/skills/pymol/` | `~/.claude/skills/vbio/`, `~/.claude/skills/pymol/` |
| WorkBuddy | `.workbuddy/skills/vbio/`, `.workbuddy/skills/pymol/` | `~/.workbuddy/skills/vbio/`, `~/.workbuddy/skills/pymol/` |
| ZCode | `.zcode/skills/` or `.agents/skills/` | `~/.zcode/skills/` or `~/.agents/skills/` |

### Install and update with Git

Run this on the machine hosting the assistant. These commands work on macOS and Linux. For a previous manual installation, check the directories above and `~/.codex/skills/`. Preserve local edits and move existing skill directories aside first. Multiple entry points can link to one checkout.

```sh
source_dir="$HOME/.local/share/vbio/source"
skills="$HOME/.agents/skills"
mkdir -p "$skills" "$(dirname "$source_dir")" &&
  git clone --depth 1 --sparse https://github.com/dahuilangda/V-Bio.git "$source_dir" &&
  git -C "$source_dir" sparse-checkout set vbio-api-access &&
  ln -s "$source_dir/vbio-api-access/vbio" "$source_dir/vbio-api-access/pymol" "$skills/"
```

Update both skills with one pull.

```sh
git -C "$HOME/.local/share/vbio/source" pull --ff-only
```

For ZIP installs, put the extracted skill directories in the locations above. Replace each directory as a unit on upgrade to avoid stale files. Reload the assistant's skills and check the installed entry points.

```sh
python3 "$HOME/.agents/skills/vbio/scripts/vbio.py" --help
python3 "$HOME/.agents/skills/pymol/scripts/pymol_ctl.py" doctor
```

`vbio` works on its own. Visualization requires [PyMOL](#install-pymol). Interaction classification also needs [PLIP](pymol/references/troubleshooting.md#optional-plip-installation). Open PyMOL sessions keep their original code. Save your work before starting a new session.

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

Get the gateway URL and project ID from **API → Command Builder → Environment**. To store the connection, run the following command in your own terminal. The prompt hides the token and saves the three settings in the owner-only file `~/.vbio/connection.json`.

![Command Builder environment](assets/command-builder.png)

```sh
python3 "$HOME/.agents/skills/vbio/scripts/vbio.py" connection save
```

Environment variables and `--connection-stdin` are also supported. Check [connection precedence](vbio/references/connection.md) when switching projects.

### Usage

Run the client in your project directory. Use `--dry-run` for offline validation and `project` to check the configured project.

```sh
client="$HOME/.agents/skills/vbio/scripts/vbio.py"
python3 "$client" submit job.json --dry-run
python3 "$client" project
```

After reviewing the manifest and project, submit the selected revision with `submit job.json --approved-preview <preview_id>`. Use the returned task ID with `wait <task_id> --format vbio` to monitor the job and download its workspace.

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

### Install PyMOL

The client needs Python 3.9 or later and access to the local loopback address. Run `doctor` above first. If `runtime_ok` is `true`, use the existing environment. Otherwise install with mamba or conda.

```sh
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
python3 "$HOME/.agents/skills/pymol/scripts/pymol_ctl.py" doctor
```

### Usage

Keep the same working directory. On a desktop, `start` opens or reuses a window. For [headless use](pymol/references/troubleshooting.md#headless-installation) on a server, replace `start` with `start --headless`.

```sh
viewer="$HOME/.agents/skills/pymol/scripts/pymol_ctl.py"
python3 "$viewer" start
python3 "$viewer" load model.cif --name pred
python3 "$viewer" inspect pred
```

`load` also accepts result ZIPs and `.vbio` files. Use `--keep-view` to preserve the camera, `render` to export the current view and `stop` to close the session.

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
