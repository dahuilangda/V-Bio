# Installation

PyMOL runs in its own conda environment. The client does not need it. It finds the environment on `PATH`, in `$CONDA_PREFIX`, in `$MAMBA_ROOT_PREFIX/envs/pymol`, in the usual miniforge, miniconda and anaconda locations, and in `~/.conda/environments.txt`.

## Install

```bash
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
```

With conda instead of mamba:

```bash
conda create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
```

`pymol-open-source` is the community build. PyMOL is a trademark of Schrödinger, LLC.

## Verify

```bash
python3 <skill>/scripts/pymol_ctl.py doctor
```

`doctor` reports the PyMOL binary, its version, whether a headless session can start, whether Python can connect to the loopback address, and any active session. `install_commands` are built from the mamba or conda it found. Exit code 0 means a working runtime; `hints` lists what to do next.

## Locations

- Linux and macOS: `envs/pymol/bin/pymol` and `envs/pymol/bin/python`.
- Windows: `envs/pymol/Scripts/pymol.exe`.

Pass `--pymol-bin` or `--env <name>` to `doctor` and `start` when the environment has another name.

## Notes

- The session is a local process that the client reaches on 127.0.0.1. An assistant that runs commands in a sandbox must be allowed local connections. When `doctor` reports `loopback: false`, allow them in the sandbox settings of the assistant or run the commands outside the sandbox.
- Headless rendering needs no display. `start` sets `QT_QPA_PLATFORM=offscreen` when it is unset.
- On a machine without conda, install Miniforge first. It provides `conda` and `mamba`.
- The first `render` in a session loads fonts and shaders and is slower than later ones.
- For electrostatic surfaces, add `apbs` and `pdb2pqr` from conda-forge to the same environment. See [recipes](recipes.md).
