# PyMOL Skill

[简体中文](README_zh.md)

An agent skill that installs PyMOL and operates it through a persistent local session. The agent loads a structure, inspects it, measures contacts, pockets, interfaces and surface areas, aligns models, applies publication styling and renders figures, one command at a time.

## Requirements

- Python 3.9 or later on the machine that runs the agent.
- conda or mamba to install PyMOL.
- One of Codex, Claude Code, WorkBuddy or another assistant that reads `SKILL.md`.
- Permission for the assistant's commands to connect to 127.0.0.1.

## Install

Copy `pymol/` into the assistant's skill directory.

| Assistant | Project scope | User scope |
| --- | --- | --- |
| Codex | `.agents/skills/pymol/` | `~/.agents/skills/pymol/` |
| Claude Code | `.claude/skills/pymol/` | `~/.claude/skills/pymol/` |
| WorkBuddy | `.workbuddy/skills/pymol/` | `~/.workbuddy/skills/pymol/` |

Install PyMOL and verify that the skill finds it:

```bash
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
python3 pymol/scripts/pymol_ctl.py doctor
```

`doctor` prints the PyMOL version, checks that the client can reach the loopback address, and exits with code 0 when a headless session can start.

## Usage

```bash
python3 pymol/scripts/pymol_ctl.py start
python3 pymol/scripts/pymol_ctl.py load model.cif --name complex
python3 pymol/scripts/pymol_ctl.py inspect complex
python3 pymol/scripts/pymol_ctl.py style pocket complex --cavity
python3 pymol/scripts/pymol_ctl.py render draft.png --draft
python3 pymol/scripts/pymol_ctl.py stop
```

| Command | Purpose |
| --- | --- |
| `doctor` | Locate PyMOL, report version and session state. |
| `start`, `stop`, `status` | Manage the persistent headless session. |
| `connect` | Attach to a PyMOL started with `pymol -R`. |
| `load` | Load a structure or a V-Bio `.vbio` workspace or result ZIP. |
| `inspect` | List chains, non-natural residues, ligands, metals and B-factor range. |
| `cmd`, `py` | Run any PyMOL command or Python in the session. |
| `align` | Superpose two objects and report RMSD. |
| `contacts`, `pocket`, `interface`, `sasa` | Structural measurements. |
| `style`, `camera` | Publication styling and view control. |
| `render`, `save` | Write a PNG or a `.pse` session. |
| `history` | List the operations run in the session. |

Every command prints JSON and lists its options with `--help`. Exit code `0` is success, `1` an error with its diagnostic on stderr, `2` invalid usage.

## Layout

```
pymol/
  SKILL.md                 Instructions for the agent
  scripts/pymol_ctl.py     Client: session management and commands
  scripts/pymol_server.py  Server: runs inside the PyMOL environment
  scripts/pymol_ops.py     Analysis, styling and rendering
  references/              Installation, analysis, style, palettes, recipes
tests/test_pymol_ctl.py    Unit and integration tests
```

The client uses only the Python standard library and runs without PyMOL installed. `start` locates the PyMOL environment and launches the server there.

## Development

```bash
python3 -m unittest discover -s pymol-skill/tests
```

The logic tests run without PyMOL. Set `PYMOL_SKILL_TEST_PYTHON` to the Python of a PyMOL environment to also run the integration tests, which start a headless session and drive every command.

```bash
PYMOL_SKILL_TEST_PYTHON=~/miniforge3/envs/pymol/bin/python \
  python3 -m unittest discover -s pymol-skill/tests
```

PyMOL is a trademark of Schrödinger, LLC.
