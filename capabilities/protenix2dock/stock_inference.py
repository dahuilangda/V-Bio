"""Stock Protenix inference with the platform's constraint channel."""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.peptide_engine import write_chain_state


def main() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--constrained_chains", default="")
    parser.add_argument("--input_json_path", required=True)
    args, _ = parser.parse_known_args()
    chains = [chain.strip() for chain in args.constrained_chains.split(",") if chain.strip()]
    while "--constrained_chains" in sys.argv:
        index = sys.argv.index("--constrained_chains")
        del sys.argv[index:index + 2]
    work_dir = Path(tempfile.mkdtemp(prefix="protenix_chain_state_"))
    guided = "--sample_diffusion.guidance.enable" in sys.argv
    if chains and not guided and write_chain_state(Path(args.input_json_path), work_dir, chains):
        sys.argv.extend(["--sample_diffusion.guidance.enable", "True"])
    from runner.inference import run

    run()


if __name__ == "__main__":
    main()
