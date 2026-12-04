# PyMOL Installation Guide

Install open-source PyMOL into a dedicated conda/mamba environment so its Qt, OpenGL, and Python libraries stay isolated from other project tools.

## Recommended installation (`pymol-open-source`)

### Using mamba (fastest solver)

```bash
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
```

### Using conda

```bash
conda create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
```

### Installing into an existing environment

```bash
mamba install -c conda-forge -c schrodinger pymol-open-source -y
# or
conda install -c conda-forge -c schrodinger pymol-open-source -y
```

If strict channel priority blocks resolution with older default channels, run:

```bash
conda config --set channel_priority flexible
```

## Optional add-ons for electrostatics

For APBS electrostatic potential surfaces (`pdb2pqr` + `apbs`):

```bash
mamba install -n pymol -c conda-forge apbs pdb2pqr -y
```

## Verify headless rendering

Run the bundled health check or invoke PyMOL directly without opening a GUI:

```bash
conda run -n pymol pymol -cq -d "import pymol; print('PyMOL', pymol.cmd.get_version()[0])"
```

Or through the skill helper:

```bash
python3 scripts/pymol_fig.py doctor
```

If PyMOL lives in a non-default environment path, pass `--pymol-bin /path/to/envs/pymol/bin/pymol` or activate the environment before launching Codex, Claude Code, or WorkBuddy.

## Platform notes

- **macOS (Apple Silicon `arm64` & Intel `x86_64`)**: `conda-forge` ships native `osx-arm64` builds of `pymol-open-source`. If a user specifically needs the commercial `pymol-bundle` from the `schrodinger` channel on Apple Silicon, Schrödinger only provides `osx-64` packages (`conda create --platform osx-64 -n pymol -c conda-forge -c schrodinger pymol-bundle`). For open-source workflows, always prefer native `pymol-open-source`.
- **Linux headless servers (SSH / remote workstation / containers without X11)**: `pymol -cq script.pml` runs PyMOL's software ray tracer with no GPU or X server required. If Qt initialization complains about a missing display plugin, export `QT_QPA_PLATFORM=offscreen` (already set automatically by `pymol_fig.py`).
- **Windows (PowerShell / Conda Prompt)**: Run the same `mamba create` / `conda create` command inside Miniforge Prompt or Anaconda Prompt, then run `conda activate pymol`.
- **No conda/mamba installed yet**: Recommend [Miniforge](https://github.com/conda-forge/miniforge) (ships both `conda` and `mamba` preconfigured with `conda-forge`).
