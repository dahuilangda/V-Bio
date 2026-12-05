# PyMOL Skill

[简体中文](README_zh.md)

An agent skill that lets an assistant operate PyMOL for the user through a persistent local session. The user says what they want in plain words; the assistant loads a structure, inspects it, selects, colors and labels, measures contacts, pockets, interfaces and surface areas, aligns models, applies publication styles and renders figures, one command at a time.

## Requirements

- Python 3.9 or later on the machine that runs the assistant.
- conda or mamba to install PyMOL.
- Permission for the assistant's commands to connect to 127.0.0.1.
- Codex, Claude Code, WorkBuddy or another assistant that reads `SKILL.md`.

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
python3 pymol/scripts/pymol_ctl.py inspect
python3 pymol/scripts/pymol_ctl.py pocket "complex and resn BEN" --select pocket
python3 pymol/scripts/pymol_ctl.py style pocket complex --cavity
python3 pymol/scripts/pymol_ctl.py render draft.png --draft
python3 pymol/scripts/pymol_ctl.py stop
```

| Group | Commands |
| --- | --- |
| Session | `doctor`, `start`, `stop`, `status`, `connect`, `history` |
| Data | `load` a structure, result ZIP, `.vbio` workspace, map, saved session or PDB entry; `save`; `inspect`; `sequence` |
| Selections and objects | `select`, `atoms`, `object`, `states` |
| Editing | `edit` hydrogens, waters, chain IDs, residue numbers, secondary structure |
| View | `show`, `hide`, `color`, `spectrum`, `label`, `set`, `get`, `unset`, `setting` |
| Style | `style` studio, complex, pocket, plddt, peptide, surface, silhouette, align |
| Analysis | `measure`, `contacts`, `pocket`, `interface`, `sasa`, `align` |
| Maps and fields | `map`, `electrostatics`, `symmetry` |
| Figures | `camera`, `scene`, `render`, `movie` |
| Escape hatch | `cmd`, `py` |

Every command prints JSON. Exit code `0` is success, `1` an error with its diagnostic on stderr, `2` invalid usage. `--help` lists the options of every command. Commands marked read-only change nothing.

## Layout

```
pymol/
  SKILL.md                 Instructions for the agent
  scripts/pymol_ctl.py     Client: session management and commands
  scripts/pymol_server.py  Server: runs inside the PyMOL environment
  scripts/pymol_ops/       Operations, one module per group, and their registry
  references/              Selections, viewing, analysis, figures, palettes, workflows, troubleshooting
tests/                     Unit tests and tests against a real PyMOL
```

The client uses only the Python standard library and runs without PyMOL installed. `start` locates the PyMOL environment and launches the server there.

## Development

```bash
python3 -m unittest discover -s pymol-skill/tests
```

The unit tests run without PyMOL. Set `PYMOL_SKILL_TEST_PYTHON` to the Python of a PyMOL environment to also run the integration tests, which start headless sessions and drive every command.

```bash
PYMOL_SKILL_TEST_PYTHON=~/miniforge3/envs/pymol/bin/python \
  python3 -m unittest discover -s pymol-skill/tests
```

One integration test fetches a structure from the RCSB and is skipped without network access.

PyMOL is a trademark of Schrödinger, LLC.
