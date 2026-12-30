# Troubleshooting

## Installation

Run `doctor` first. If `runtime_ok` is true, keep the existing runtime. The client checks `PATH`, active and registered conda environments, common installation directories and the isolated environment below. For desktop use, install PyMOL with mamba or conda if needed.

```bash
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
python3 <skill>/scripts/pymol_ctl.py doctor
```

`pymol-open-source` is the community build. PyMOL is a trademark of Schrödinger, LLC.

`doctor` reports the PyMOL binary, its version, whether PyMOL can start, whether a window can open on this machine (`desktop`), whether Python can reach the loopback address, whether `ffmpeg` is on PATH, and any active session. `install_commands` are built from the mamba or conda it found. Exit code 0 means a working runtime; `hints` lists what to do next.

Pass `--pymol-bin` or `--env <name>` to `doctor` and `start` when the environment has another name.

## Headless installation

For a Linux server without a desktop, use an existing PyMOL environment or install the open-source wheel in an isolated environment. The following commands were tested on Linux x86-64 with Python 3.12 and system OpenGL libraries.

```bash
runtime="$HOME/.local/share/vbio/pymol"
python3.12 -m venv "$runtime"
"$runtime/bin/python" -m pip install --only-binary=:all: "pymol-open-source==3.2.0a0.post5937"
python3 <skill>/scripts/pymol_ctl.py doctor
python3 <skill>/scripts/pymol_ctl.py start --headless
```

Check for `runtime_ok: true`, `loopback: true` and session mode `headless`. A headless session requires no display server. On platforms without a matching wheel use the conda package above. Install PLIP separately only for interaction analysis.

## The session

```bash
python3 <skill>/scripts/pymol_ctl.py status
python3 <skill>/scripts/pymol_ctl.py start
```

`start` opens a PyMOL window the assistant operates and the user can watch or use directly. `status` answers while another command is still running and reports `busy`. `start` reuses a window. If the state file points to a background job, use a separate file with `--session .pymol-session/window.json start` and keep that path on subsequent calls. `stop` closes the window and returns once the process has exited. The window stays open until `stop` or the user closes it.

A machine without a desktop session cannot open a window. `start` says so and starts nothing. Only for explicit batch work, `start --headless` runs the same commands without a window and exits after 30 minutes without a command. State lives in `.pymol-session/` under the working directory; set `PYMOL_CTL_STATE_FILE` to place it elsewhere.

A session that ended leaves no state behind: the next command reports `No active PyMOL session`. Its log is `.pymol-session/server.log`.

## Messages and what to do

| Message | Meaning | Do |
| --- | --- | --- |
| `No active PyMOL session` | Nothing is running, or the window was closed. | `start`. |
| `This machine has no desktop session` | The assistant runs where no window can open. | Run WorkBuddy on the user’s desktop. |
| `Selection '…' matched 0 atoms` | The selection parses but finds nothing. | Read names with `inspect`, name the object when several are loaded. |
| `Invalid selection name '…'` | PyMOL does not know the word. | It is an undefined object or selection name. Check `object list`. |
| `Object '…' is not loaded` | Wrong object name. | `object list`. |
| `An object named '…' already exists` | A new object needs a free name. | Choose another name or `object delete`. |
| `'…' takes no parameter` or `needs the parameter` | Wrong option or a missing argument. | `--help` for that command. |
| `… has one chain` / `has one state` | Nothing to split. | Nothing is wrong with the session. |
| `Statement N of M failed` | A `cmd` statement failed. | Later statements did not run. Fix the named statement. |
| `PyMOL aborts when 'rms' receives an empty selection` | `cmd` refused a command that would crash PyMOL. | Fix the selection, or use `align --rmsd-only`. |
| `… leaves the PyMOL interpreter in Python mode` | `cmd` refused `python`. | Use `py`. |
| `… did not finish within N s` | The operation still runs in the session. | Check `status`, wait, or pass a larger `--timeout`. |
| `The PyMOL session closed the connection` | PyMOL crashed or was ended. | Read the log, then `stop` and `start`. |
| `Could not reach the PyMOL session` | The process is gone or not ready. | `status`, then `start`. |
| `Per-atom values cannot be read back` | Settings set for a selection cannot be read. | `get` globally or for an object. |
| `PyMOL exposes no statistics for the map` | The map was created inside the session. | Load the map from a file. |
| `'…' has no letters or digits` | PyMOL cannot use the name. | Give a name with ASCII letters or digits. |

A diagnostic that comes with a traceback is a defect of the skill. Report it with the command that produced it.

## The assistant's sandbox

The session is a local process that the client reaches on 127.0.0.1. An assistant that runs commands in a sandbox must be allowed local connections. When `doctor` reports `loopback: false`, allow them in the sandbox settings of the assistant or run the commands outside the sandbox.

## Limits of open-source PyMOL

Not available, and reported as errors or missing commands when tried:

- Morphing between conformations, structure minimization, π-stacking detection, protonation at a pH, and TM-score.
- Measurement objects such as those made by `contacts --show` cannot be read back as atoms.
- Maps created inside the session with `map_new` have no statistics and cannot be saved.
- Settings that are set for a selection cannot be read back.
- Electrostatics is a vacuum Coulomb potential on residues PyMOL recognizes.

## Common mistakes

| Mistake | Result | Instead |
| --- | --- | --- |
| Objects and selections confused | Styling a selection works until the object changes | Use selections for viewing, `object create` or `object extract` for independent copies. |
| `show` on `polymer` for a ligand | The ligand disappears | Ligands are not polymers. Show them by name: `show sticks "<ligand selection>"`. |
| `byres A or B` | Everything gets selected | Parenthesize: `byres (A or B)`. |
| `within 5 of ligand` | The ligand is included | Add `and not ligand`. |
| Aligning without a copy | The mobile object moved | `object copy backup mobile` first, or `align --rmsd-only`. |
| Aligning two chains at once | A poor fit for a peptide binder | `align pred template --selection "chain B"`. |
| Waters removed by accident | They cannot come back | `reload` the file. `style` only hides them. |
| Bare names with several objects loaded | Every object with that chain is selected | Name the object: `pred and chain A`. |
| A long operation times out | The command returns, the session keeps working | `status`, then wait. |
| Hydrogens added with `edit add-hydrogens` | Histidines and hydroxyls may be wrong | Contacts do not need hydrogens. For charges, use a dedicated tool. |
| Hidden atoms count in measurements | Areas and contacts include them | Selections see all atoms. Remove what must not count. |


## Optional PLIP installation

Only interaction classification needs PLIP. Check `doctor` for `plip_bin`. Set `PLIP_BIN` to an executable path before starting the session, or put `plip` on PATH. The client also checks the following isolated environment. Run these commands with Python 3.12 available, for example from an active conda environment.

```bash
python3.12 -m venv "$HOME/.local/share/vbio/plip"
"$HOME/.local/share/vbio/plip/bin/python" -m pip install "plip==3.0.2"
"$HOME/.local/share/vbio/plip/bin/plip" --help
```

If Open Babel has no suitable wheel for the platform, follow the [PLIP installation guide](https://github.com/pharmai/plip#installation). Keep the PyMOL environment unchanged. Analysis uses local temporary files and removes them on completion.
