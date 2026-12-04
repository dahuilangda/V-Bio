# V-Bio API Access Skill

[简体中文](README_zh.md)

A client and a `SKILL.md` that let an AI assistant prepare, submit, and track V-Bio jobs through the API Access gateway, and move tasks between V-Bio deployments as `.vbio` workspace archives.

## Overview

The client is a single Python script. It validates a job manifest locally, sends it to the gateway, and keeps a record of every task in the working directory. The `SKILL.md` tells an assistant when and how to call the client.

| Workflow | Submit | Follow | Download |
| --- | --- | --- | --- |
| Prediction | yes | yes | `.zip` or `.vbio` |
| Virtual Screening | yes | yes | `.zip` or `.vbio`, ranking as JSON |
| Docking | yes | yes | `.zip` or `.vbio` |
| Peptide Design, Lead Optimization | web app only | yes | `.zip` or `.vbio` |

Any workflow can also be imported into a project from a `.vbio` archive.

## Requirements

- Python 3.8 or later on the machine that runs the assistant. The client uses only the standard library.
- curl on `PATH`.
- Network access to the gateway.
- A project token with Submit permission. Create it in V-Bio under **API → Token Registry**.

![Token registry](assets/token-registry.png)

## Install

Copy [`vbio/`](vbio/) into the assistant's skill directory.

| Assistant | Project scope | User scope |
| --- | --- | --- |
| Codex | `.agents/skills/vbio/` | `~/.agents/skills/vbio/` |
| Claude Code | `.claude/skills/vbio/` | `~/.claude/skills/vbio/` |
| WorkBuddy | `.workbuddy/skills/vbio/` | `~/.workbuddy/skills/vbio/` |

Then select `vbio` from the assistant's skill list.

## Setup

Open **API → Command Builder → Environment** in V-Bio for the gateway URL and project ID.

```sh
export VBIO_API_BASE='https://<host>/vbio-api'
export VBIO_PROJECT_ID='<project uuid>'
read -rsp 'V-Bio token: ' VBIO_API_TOKEN
export VBIO_API_TOKEN
```

![Command Builder environment](assets/command-builder.png)

Start the assistant from the same shell so it inherits the variables. A token is bound to one project. For a second project, use a second environment or pass the connection as JSON on stdin with `--connection-stdin`. Details are in [connection setup](vbio/references/connection.md).

## Usage

Run the client from the working directory that should hold the task records.

```sh
python3 <skill>/scripts/vbio.py project
python3 <skill>/scripts/vbio.py submit job.json --dry-run
python3 <skill>/scripts/vbio.py submit job.json --approved-preview <preview_id>
python3 <skill>/scripts/vbio.py wait <task_id> --format vbio
python3 <skill>/scripts/vbio.py import task.vbio
```

| Command | Purpose |
| --- | --- |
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

## How it works

**Manifest.** A JSON object with `workflow`, `fields`, and `files`. The client checks it against the allowed keys for the workflow before any network call. See [input mapping](vbio/references/command-builder.md).

**Approval.** `submit --dry-run` prints a `preview_id` derived from the manifest, the files' checksums, and the connection. `--approved-preview <id>` sends the request only when that ID still matches, so a changed input cannot reuse an earlier approval.

**Task records.** `.vbio/tasks.sqlite3` in the working directory stores the task ID, name, last observed state, and downloaded paths, keyed by gateway, project, and task ID. It never stores the token.

**Archives.** A `.zip` is the raw engine output. A `.vbio` archive also carries the inputs, settings, and result metrics, and `import` recreates it as a new task in a project of the same workflow.

## Layout

```
vbio/
  SKILL.md          Instructions for the agent
  scripts/vbio.py   Client: manifests, submission, task records
  scripts/task_history.py  Local task records
  references/       Capability guide, examples, API reference, input contract
assets/              Screenshots of the Command Builder and the Token Registry
tests/test_cli.py    Client tests against a local gateway stub
```

## Development

Run the test suite from the repository root. It starts a local mock gateway and needs no network.

```sh
python3 -m unittest discover -s vbio-api-access/tests
```
