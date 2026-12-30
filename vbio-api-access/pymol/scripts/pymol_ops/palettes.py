from __future__ import annotations

from typing import Any

PALETTES: dict[str, dict[str, Any]] = {
    "atlas": {
        "chains": ["83B8CB", "BACA85", "A485AC", "D08780", "EBD9A2", "604879", "D99965", "94C9B6", "BC8A9E", "898EAA"],
        "copy_shades": (0.0, 0.42, -0.16, 0.25, -0.34),
        "nucleic": ["397C76", "BDA987", "A5D8CC", "998BA7"],
        "ligand": "EDAB73",
        "binder": "93503F",
        "receptor": "AEC6D0",
        "pocket": "5C8CA1",
        "surface": "D3DFE1",
        "non_natural": "B75D7B",
        "contact": "393541",
        "hotspot": "90B2B8",
    },
    "slate": {
        "chains": ["B1B9C4", "829CA2", "B5988B", "847F97", "C0B69C", "7E939B", "AFA7BC", "829988"],
        "binder": "355E76",
        "receptor": "B9C3CD",
        "surface": "DBE0E5",
        "ligand": "537B90",
        "pocket": "84909C",
        "contact": "455466",
        "hotspot": "A2B0BE",
        "non_natural": "947282",
    },
    "sage": {
        "chains": ["A1B9AD", "AEA6C1", "CBAC98", "7D9BA8", "8E897F", "C7BB8C", "8888A1", "AE8891"],
        "binder": "785675",
        "receptor": "ACC2B5",
        "surface": "DCE5DF",
        "ligand": "865B73",
        "pocket": "6C9087",
        "contact": "4B5C57",
        "hotspot": "98B3A6",
        "non_natural": "95655C",
    },
    "sand": {
        "chains": ["C7BBA6", "7A9C9B", "A3AFBD", "B78D83", "BBA5BB", "8C9782", "9F927E", "74829A"],
        "binder": "226965",
        "receptor": "CCBFAD",
        "surface": "E9E4DB",
        "ligand": "347976",
        "pocket": "9C8F7B",
        "contact": "5D554B",
        "hotspot": "C6B79D",
        "non_natural": "915C53",
    },
    "npg": {
        "chains": ["3C5488", "00A087", "E64B35", "4DBBD5", "F39B7F", "8491B4", "91D1C2", "7E6148"],
        "ligand": "F39B7F",
        "binder": "00A087",
        "receptor": "C7D0D8",
        "pocket": "7F8F9F",
        "surface": "DDE3EA",
        "non_natural": "7E6148",
        "contact": "36495E",
        "hotspot": "E64B35",
    },
    "lancet": {
        "chains": ["00468B", "ED0000", "42B540", "0099B4", "925E9F", "FDAF91", "AD002A", "ADB6B6"],
        "ligand": "FDAF91",
        "binder": "0099B4",
        "receptor": "CBD5DF",
        "pocket": "7D8FA3",
        "surface": "DCE4EC",
        "non_natural": "925E9F",
        "contact": "2C3E50",
        "hotspot": "ED0000",
    },
    "nejm": {
        "chains": ["BC3C29", "0072B5", "E18727", "20854E", "7876B1", "6F99AD", "FFDC91", "EE4C97"],
        "ligand": "E18727",
        "binder": "0072B5",
        "receptor": "CBD3DB",
        "pocket": "8494A6",
        "surface": "DDE3EA",
        "non_natural": "EE4C97",
        "contact": "34495E",
        "hotspot": "BC3C29",
    },
    "jama": {
        "chains": ["374E55", "DF8F44", "00A1D5", "B24745", "79AF97", "6A6599", "80796B"],
        "ligand": "DF8F44",
        "binder": "00A1D5",
        "receptor": "C9D1D8",
        "pocket": "7C8A96",
        "surface": "DAE0E6",
        "non_natural": "B24745",
        "contact": "2F3E4E",
        "hotspot": "B24745",
    },
    "aaas": {
        "chains": ["3B4992", "EE0000", "008B45", "631879", "008280", "BB0021", "5F559B", "A20056"],
        "ligand": "008280",
        "binder": "008B45",
        "receptor": "C8D0DA",
        "pocket": "7A8899",
        "surface": "D9E0E8",
        "non_natural": "631879",
        "contact": "2B3648",
        "hotspot": "EE0000",
    },
    "okabe-ito": {
        "chains": ["0072B2", "E69F00", "009E73", "D55E00", "56B4E9", "CC79A7", "F0E442", "000000"],
        "ligand": "E69F00",
        "binder": "0072B2",
        "receptor": "CED4DA",
        "pocket": "7C8792",
        "surface": "DEE3E8",
        "non_natural": "CC79A7",
        "contact": "344454",
        "hotspot": "D55E00",
    },
    "tableau": {
        "chains": ["4E79A7", "F28E2B", "E15759", "76B7B2", "59A14F", "EDC948", "B07AA1", "FF9DA7", "9C755F", "BAB0AC"],
        "ligand": "F28E2B",
        "binder": "76B7B2",
        "receptor": "C9D2DC",
        "pocket": "7F8C9C",
        "surface": "DCE2E9",
        "non_natural": "B07AA1",
        "contact": "33475B",
        "hotspot": "E15759",
    },
    "tol-muted": {
        "chains": ["332288", "88CCEE", "44AA99", "117733", "999933", "DDCC77", "CC6677", "882255", "AA4499"],
        "ligand": "AA4499",
        "binder": "44AA99",
        "receptor": "CCD4DB",
        "pocket": "7D8996",
        "surface": "DCE2E8",
        "non_natural": "CC6677",
        "contact": "2F3E4E",
        "hotspot": "CC6677",
    },
    "mono": {
        "chains": ["8C97A5", "1F6E6C", "C84B31", "5F6B7A", "AEB8C2", "3D4A5A"],
        "ligand": "1F6E6C",
        "binder": "C84B31",
        "receptor": "C8D1D9",
        "pocket": "8C96A0",
        "surface": "D8DEE4",
        "non_natural": "C84B31",
        "contact": "2F3E4E",
        "hotspot": "C84B31",
    },
}

DEFAULT_PALETTE = "atlas"
ROLES = ("ligand", "binder", "receptor", "pocket", "surface", "non_natural", "contact", "hotspot")
ELEMENTS = {"N": "406EC5", "O": "C1514D", "S": "DDB961", "F": "67B896", "Cl": "519160", "P": "CE884F"}
CONFIDENCE = [(0.0, "FF7D45"), (50.0, "FFDB13"), (70.0, "65CBF3"), (90.0, "0053D6")]
YRB_CARBON = "0xF2D16B"


def rgb(code: str) -> list[float]:
    return [round(int(code[index:index + 2], 16) / 255.0, 4) for index in (0, 2, 4)]


def palette(name: str) -> dict[str, Any]:
    if name not in PALETTES:
        raise ValueError(f"Unknown palette '{name}'. Choose one of: {', '.join(PALETTES)}.")
    return PALETTES[name]


def entity_color(name: str, group: str, index: int, copy: int) -> str:
    colors = palette(name)
    cycle = colors["nucleic"] if group == "nucleic" else colors["chains"]
    slot = index % len(cycle)
    shades = colors.get("copy_shades", (0.0,))
    shade = shades[copy % len(shades)]
    if not shade:
        return f"{name}_{group}_{slot + 1}"
    target = (255, 245, 255) if shade > 0 else (22, 18, 42)
    base = bytes.fromhex(cycle[slot])
    return "0x" + bytes(round(c + abs(shade) * (t - c)) for c, t in zip(base, target)).hex().upper()


def register_palette(cmd: Any, name: str) -> dict[str, Any]:
    colors = palette(name)
    for role in ROLES:
        cmd.set_color(f"{name}_{role}", rgb(colors[role]))
    for index, code in enumerate(colors["chains"], start=1):
        cmd.set_color(f"{name}_chain_{index}", rgb(code))
    for index, code in enumerate(colors.get("nucleic", ()), start=1):
        cmd.set_color(f"{name}_nucleic_{index}", rgb(code))
    for low, code in CONFIDENCE:
        cmd.set_color(f"confidence_{int(low)}", rgb(code))
    for element, code in ELEMENTS.items():
        cmd.set_color(f"element_{element.lower()}", rgb(code))
    return colors
