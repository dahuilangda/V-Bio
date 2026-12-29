DOCKING_MODES = ("fixed", "fit")


def docking_mode(options, backend, proposer):
    mode = options.get("peptideDockingMode", "fixed")
    if mode not in DOCKING_MODES:
        raise ValueError("Invalid peptideDockingMode")
    chirality = str(options.get("peptideChirality") or options.get("peptide_chirality") or "l").strip().lower()
    if mode == "fit" and (backend != "protenix2dock" or proposer != "esm3" or chirality != "d"):
        raise ValueError("Fit requires D-peptide design with ESM3 and Protenix2Dock")
    if chirality == "d" and backend == "protenix":
        raise ValueError("Use Protenix2Dock for D-peptide design with Protenix")
    return mode
