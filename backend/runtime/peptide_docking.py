DOCKING_MODES = ("fixed", "d_target_template", "induced_fit")


def docking_mode(options, backend, proposer):
    mode = options.get("peptideDockingMode", "fixed")
    if mode not in DOCKING_MODES:
        raise ValueError("Invalid peptideDockingMode")
    chirality = str(options.get("peptideChirality") or options.get("peptide_chirality") or "l").strip().lower()
    if mode != "fixed" and (backend != "protenix2dock" or proposer != "esm3" or chirality != "d"):
        raise ValueError("Receptor templates require D-peptide design with ESM3 and Protenix2Dock")
    return mode
