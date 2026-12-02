#!/usr/bin/env python3
"""Mol-1 结构预测引擎封装（V-Bio capability）。

在 vbio-mol1-runtime 镜像内运行，职责：
  平台 yaml/JSON 输入 -> Mol-1 推理 JSON -> mol runner 推理 -> cif + 置信度汇总

输入二选一：
  --yaml       平台设计 yaml（constraints.bond / modifications 等平台约定）
  --input-json Mol-1 推理 JSON（AF3 server 风格，顶层为 list，单个 dict 亦接受）

支持：
  modifications {position, ccd}   -> {ptmType: "CCD_<ccd>", ptmPosition}
  ligand  {ccd: X} / {smiles: S}  -> {"ligand": "CCD_X"} / {"ligand": S}
  ion     {ccd: X}                -> {"ion": X}
  constraints.bond                -> covalent_bonds（含环肽头尾 N(1)-C(L)）
  cyclic: true                    -> 自动生成头尾 N(1)-C(L) bond

MSA 与模板由平台按输入文档逐链准备，经 --msa-manifest / --templates-manifest
写入 proteinChain 的 unpairedMsaPath / templatesPath。

输出：<output_dir>/summary.json（置信度与产物路径）+ predictions/*.cif
"""
from __future__ import annotations
import sys

import argparse
import subprocess
import json
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.runtime.backends.request import with_cyclic_bonds  # noqa: E402


def _build_ccd_overlay(custom_molecules: list[dict], work_dir: Path) -> Path:
    import pickle
    from rdkit import Chem

    from backend.runtime.custom_ccd_builder import build_custom_ccd_bundle

    source_common = Path("/cache/common")
    source_cif = source_common / "components.cif"
    source_pkl = source_common / "components.cif.rdkit_mol.pkl"
    if not source_cif.is_file():
        raise RuntimeError(f"标准 CCD components.cif 不存在: {source_cif}")
    if not source_pkl.is_file():
        raise RuntimeError(f"标准 CCD rdkit 缓存不存在: {source_pkl}")

    overlay_root = work_dir / "ccd_overlay"
    overlay_common = overlay_root / "common"
    overlay_common.mkdir(parents=True, exist_ok=True)
    merged_cif = overlay_common / "components.cif"
    merged_pkl = overlay_common / "components.cif.rdkit_mol.pkl"

    if merged_cif.is_file() and merged_pkl.is_file():
        return overlay_root

    custom_cif_text, custom_mols = build_custom_ccd_bundle(custom_molecules)
    if not custom_cif_text.strip():
        raise ValueError("custom_ccd_molecules 未产生任何有效残基。")

    merged_cif.write_text(source_cif.read_text(errors="replace").rstrip()
                          + "\n" + custom_cif_text + "\n")

    for entry in source_common.iterdir():
        if entry.name in {"components.cif", "components.cif.rdkit_mol.pkl"}:
            continue
        target = overlay_common / entry.name
        if target.is_symlink():
            continue
        target.symlink_to(entry)

    Chem.SetDefaultPickleProperties(Chem.PropertyPickleOptions.AllProps)
    with source_pkl.open("rb") as handle:
        mols = pickle.load(handle)
    mols.update(custom_mols)
    with merged_pkl.open("wb") as handle:
        pickle.dump(mols, handle)

    print(f"CCD overlay built: {overlay_root} ({len(custom_mols)} custom residues)", file=sys.stderr)
    return overlay_root


# ---------------------------------------------------------------- 输入转换

def _to_mol_modifications(mods: list | None) -> list[dict]:
    out = []
    for m in mods or []:
        if not isinstance(m, dict):
            raise ValueError(f"modification entry must be a mapping: {m!r}")
        ccd = str(m.get("ccd") or m.get("ptmType") or "").strip().upper()
        ccd = ccd[4:] if ccd.startswith("CCD_") else ccd
        pos = int(m.get("position") or m.get("ptmPosition") or 0)
        if not ccd or pos <= 0:
            raise ValueError(f"modification missing ccd/position: {m!r}")
        out.append({"ptmType": f"CCD_{ccd}", "ptmPosition": pos})
    return out


NONSTANDARD_AA_LETTER_CCD = {"O": "PYL", "U": "SEC"}
PROTEIN_KNOWN_LETTERS = frozenset("ARNDCQEGHILKMFPSTWYVX")


def _expand_protein_sequence(sequence: str, modifications: list[dict]) -> tuple[str, list[dict]]:
    letters = list(str(sequence or "").strip().upper())
    unknown: dict[str, list[int]] = {}
    generated: list[dict] = []
    for i, ch in enumerate(letters):
        if ch in PROTEIN_KNOWN_LETTERS:
            continue
        ccd = NONSTANDARD_AA_LETTER_CCD.get(ch)
        if ccd is None:
            unknown.setdefault(ch, []).append(i + 1)
            continue
        letters[i] = "X"
        generated.append({"ptmType": f"CCD_{ccd}", "ptmPosition": i + 1})
    if unknown:
        detail = ", ".join(
            f"'{ch}' @ {positions}" for ch, positions in sorted(unknown.items()))
        raise ValueError(
            f"protein sequence contains non-amino-acid letters: {detail}")
    return "".join(letters), modifications + generated


def _to_mol_id_list(raw_id) -> list[str]:
    if raw_id is None:
        return []
    if isinstance(raw_id, (list, tuple)):
        return [str(x) for x in raw_id]
    return [str(raw_id)]


def _to_mol_sequences(sequences: list[dict]) -> list[dict]:
    out = []
    for entry in sequences or []:
        for kind, entity in (entry or {}).items():
            ids = _to_mol_id_list(entity.get("id"))
            count = int(entity["count"]) if entity.get("count") else max(len(ids), 1)
            if kind == "proteinChain":
                mods = _to_mol_modifications(entity.get("modifications"))
                sequence, mods = _expand_protein_sequence(entity["sequence"], mods)
                seq_entry = {
                    "sequence": sequence,
                    "count": count,
                    **({"id": ids} if ids else {}),
                    **({"modifications": mods} if mods else {}),
                }
                out.append({"proteinChain": seq_entry})
            elif kind in ("dnaSequence", "rnaSequence"):
                out.append({kind: {
                    "sequence": entity["sequence"],
                    "count": count,
                    **({"id": ids} if ids else {}),
                }})
            elif kind == "ligand":
                if entity.get("ccd"):
                    raw = entity["ccd"]
                    codes = ([str(c).strip().upper() for c in raw]
                             if isinstance(raw, (list, tuple))
                             else [str(raw).strip().upper()])
                    codes = [c[4:] if c.startswith("CCD_") else c
                             for c in codes if c]
                    lig = f"CCD_{'_'.join(codes)}"
                else:
                    lig = str(entity.get("smiles") or entity.get("ligand") or "").strip()
                    if not lig:
                        raise ValueError(f"ligand entry missing smiles/ccd: {entity}")
                out.append({"ligand": {"ligand": lig,
                                       "count": count,
                                       **({"id": ids} if ids else {})}})
            elif kind == "ion":
                ion = str(entity.get("ccd") or entity.get("ion") or "").strip().upper()
                ion = ion[4:] if ion.startswith("CCD_") else ion
                out.append({"ion": {"ion": ion,
                                    "count": count,
                                    **({"id": ids} if ids else {})}})
            else:
                raise ValueError(f"unsupported entity kind: {kind}")
    return out


def _to_mol_bonds(bonds: list[dict] | None) -> list[dict]:
    required = ("entity1", "position1", "atom1", "entity2", "position2", "atom2")
    out = []
    for b in bonds or []:
        if not isinstance(b, dict):
            raise ValueError(f"bond entry must be a mapping: {b!r}")
        missing = [k for k in required if b.get(k) in (None, "")]
        if missing:
            raise ValueError(f"bond missing required keys {missing}: {b!r}")
        out.append({
            "entity1": str(b["entity1"]),
            "copy1": int(b["copy1"]) if b.get("copy1") is not None else 1,
            "position1": str(b["position1"]),
            "atom1": str(b["atom1"]),
            "entity2": str(b["entity2"]),
            "copy2": int(b["copy2"]) if b.get("copy2") is not None else 1,
            "position2": str(b["position2"]),
            "atom2": str(b["atom2"]),
        })
    return out


def yaml_to_mol_jobs(yaml_path: Path) -> list[dict]:
    """平台设计 yaml -> Mol-1 jobs。

    cyclic: true 由 with_cyclic_bonds 换成头尾 N(1)-C(L) bond。constraints.bond
    的 [chain,pos,atom] 寻址换算为 entity 序号。
    """
    data = with_cyclic_bonds(yaml.safe_load(yaml_path.read_text()) or {})
    sequences = []
    used_chain_ids = set()
    auto_letter = 0

    for entry in data.get("sequences") or []:
        if not isinstance(entry, dict) or not entry:
            continue
        kind = str(next(iter(entry))).strip().lower()
        info = entry.get(kind) or {}
        for rid in _to_mol_id_list(info.get("id")):
            used_chain_ids.add(rid)
        if not info.get("id"):
            auto_letter += 1
            k = auto_letter
            while True:
                label = ""
                n = k
                while n > 0:
                    n, r = divmod(n - 1, 26)
                    label = chr(ord("A") + r) + label
                if label not in used_chain_ids:
                    break
                k += 1
            used_chain_ids.add(label)
            info["id"] = [label]
        if kind == "protein":
            kind = "proteinChain"
        elif kind == "dna":
            kind = "dnaSequence"
        elif kind == "rna":
            kind = "rnaSequence"
        sequences.append({kind: dict(info)})

    bonds = [c for c in data.get("constraints") or [] if isinstance(c, dict) and "bond" in c]

    chain_to_entity_copy = {}
    for entity_no, entry in enumerate(sequences, start=1):
        entity = next(iter(entry.values()))
        raw_ids = entity.get("id")
        chain_ids = raw_ids if isinstance(raw_ids, list) else ([raw_ids] if raw_ids else [])
        for copy_no, cid in enumerate(chain_ids, start=1):
            chain_to_entity_copy[str(cid).upper()] = (entity_no, copy_no)

    covalent = []
    for b in bonds:
        bond = b.get("bond") or b
        a1, a2 = bond.get("atom1") or {}, bond.get("atom2") or {}
        if isinstance(a1, list) and isinstance(a2, list):
            ref1 = chain_to_entity_copy.get(str(a1[0]).upper())
            ref2 = chain_to_entity_copy.get(str(a2[0]).upper())
            if ref1 is None or ref2 is None:
                raise ValueError(f"bond references unknown chain: {bond}")
            e1, copy1 = ref1
            e2, copy2 = ref2
            covalent.append({
                "entity1": str(e1), "copy1": copy1,
                "position1": str(a1[1]), "atom1": str(a1[2]),
                "entity2": str(e2), "copy2": copy2,
                "position2": str(a2[1]), "atom2": str(a2[2]),
            })
        elif isinstance(bond, dict):
            covalent.append(_to_mol_bonds([bond])[0])
        else:
            raise ValueError(f"unsupported bond form: {bond!r}")

    job = {
        "name": str(data.get("name") or data.get("title") or yaml_path.stem),
        "sequences": _to_mol_sequences(sequences),
        "covalent_bonds": covalent,
    }
    site = _pocket_site_from_yaml(data)
    if site:
        # mol-1-constraint：SITE 钉住受体口袋与 binder 的接触关系。
        # contacts 按输入序列的全序位置（b_residue=1）解释；作者编号与
        # 序列编号不一致的上传由候选链路以序列号注入（--constraints-json）。
        job["constraints"] = {"site": site}
    return [job]


def _pocket_site_from_yaml(data: dict) -> dict | None:
    contacts, binder = [], None
    for c in data.get("constraints") or []:
        if isinstance(c, dict) and "pocket" in c:
            pocket = c["pocket"] or {}
            binder = binder or str(pocket.get("binder") or "").strip() or None
            for contact in pocket.get("contacts") or []:
                if isinstance(contact, (list, tuple)) and len(contact) == 2:
                    contacts.append([str(contact[0]).upper(), int(contact[1])])
    if not contacts:
        return None
    partner = binder or ("B" if contacts[0][0] != "B" else "A")
    return {
        "source_chains": sorted({chain for chain, _num in contacts}),
        "partner_chains": [partner],
        "residue_ids": sorted(contacts, key=lambda x: (x[0], x[1])),
    }


# ---------------------------------------------------------------- 平台准备的输入

def attach_templates(jobs: list[dict], manifest_path: Path) -> None:
    manifest = json.loads(manifest_path.read_text())
    for job in jobs:
        for entry in job["sequences"]:
            entity = entry.get("proteinChain")
            if not entity or not entity.get("id"):
                continue
            ids = set(map(str, entity["id"]))
            matches = [group for group in manifest if ids & set(group["target_chain_ids"])]
            if not matches:
                continue
            if len(matches) > 1:
                raise ValueError(f"templates match {len(matches)} groups for chains {sorted(ids)}")
            entity["templatesPath"] = str(manifest_path.parent / matches[0]["path"])


def attach_msa(jobs: list[dict], manifest_path: Path) -> None:
    paths = {entry["chain_id"]: entry["path"] for entry in json.loads(manifest_path.read_text())}
    for job in jobs:
        for entry in job["sequences"]:
            entity = entry.get("proteinChain")
            if not entity or not entity.get("id"):
                continue
            matches = [paths[chain] for chain in map(str, entity["id"]) if chain in paths]
            if matches:
                entity["unpairedMsaPath"] = matches[0]


# ---------------------------------------------------------------- 推理与汇总

def run_inference(input_json: Path, output_dir: Path, seed: int,
                  checkpoint_dir: str, use_msa: bool = True,
                  samples: int = 5, atom_confidence: bool = False,
                  use_template: bool = False) -> None:
    # mol-1-constraint 为默认推理模型：接受与 base 完全相同的 job 格式，
    # 额外支持 site/contact/exclusion 条件（无约束时等价 base，已实测）。
    # constraint 分支的 cpred 子命令承载该模型（pred 只认 mol-1-base）。
    checkpoint = Path(checkpoint_dir) / "mol-1-constraint.pt"
    cmd = ["mol", "cpred",
           "--input", str(input_json),
           "--out_dir", str(output_dir),
           "--seeds", str(seed),
           "--load_checkpoint_path", str(checkpoint),
           "--use_msa", "true" if use_msa else "false",
           "--sample", str(samples),
           "--use_template", "true" if use_template else "false"]
    if atom_confidence:
        cmd += ["--need_atom_confidence", "true"]
    result = subprocess.run(cmd, check=False, timeout=7200)
    if result.returncode != 0:
        raise RuntimeError(f"mol inference exited {result.returncode}")


def _compact_pae_block(full_data: dict, max_dim: int = 134) -> dict | None:
    """token 级 PAE 矩阵降采样到 ≤max_dim，附带链边界，供 2D 热图直读。"""
    pae = full_data.get("token_pair_pae")
    asym = full_data.get("token_asym_id")
    if not isinstance(pae, list) or not pae or not isinstance(asym, list):
        return None
    n0 = len(pae)
    if n0 == 0 or not isinstance(pae[0], list):
        return None
    down = max(1, -(-n0 // max_dim))
    matrix, bounds = [], []
    for i in range(0, n0, down):
        row = []
        for j in range(0, n0, down):
            row.append(round(float(pae[i][j]), 2))
        matrix.append(row)
    for idx, chain in enumerate(asym):
        last = bounds[-1] if bounds else None
        if last and last["chain"] == chain:
            last["end"] = idx
        else:
            try:
                numeric = int(chain)
            except (TypeError, ValueError):
                numeric = len(bounds)
            bounds.append({"chain": numeric, "start": idx, "end": idx})
    return {"pae_matrix": matrix, "pae_chain_bounds": bounds}


def collect_summaries(output_dir: Path) -> tuple[list[dict], list[str]]:
    """读全部样本置信度；损坏文件不进结果，路径返回给调用方显式上报。"""
    summaries, skipped = [], []
    for conf in sorted(output_dir.glob(
            "*/seed_*/predictions/*summary_confidence*.json")):
        try:
            data = json.loads(conf.read_text())
        except (json.JSONDecodeError, OSError):
            skipped.append(str(conf))
            continue
        full = conf.parent / conf.name.replace(
            "_summary_confidence", "_full_data").replace(".json", ".json")
        pae_block = None
        try:
            pae_block = _compact_pae_block(json.loads(full.read_text()))
        except (json.JSONDecodeError, OSError):
            pae_block = None
        cif = conf.parent / conf.name.replace(
            "_summary_confidence", "").replace(".json", ".cif")
        summaries.append({
            "seed": conf.parent.parent.name,
            "confidence": data,
            "cif": str(cif) if cif.exists() else None,
            **({"pae_block": pae_block} if pae_block else {}),
        })
    return summaries, skipped


def main() -> None:
    ap = argparse.ArgumentParser(description="Mol-1 V-Bio engine wrapper")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--yaml", help="平台设计 yaml")
    src.add_argument("--input-json", help="Mol-1 推理 JSON（顶层 list）")
    ap.add_argument("--output-dir", required=True)
    ap.add_argument("--work-dir", default=None,
                    help="中间产物目录（默认 output-dir 同级 work/）")
    ap.add_argument("--seed", type=int, default=101)
    ap.add_argument("--checkpoint-dir", default=os.environ.get(
        "MOL_CHECKPOINT_DIR", "/cache/checkpoint"))
    ap.add_argument("--msa-manifest", type=str, default=None,
                    help="MSA 清单 JSON：每项含 chain_id 与 a3m 路径")
    ap.add_argument("--atom-confidence", action="store_true",
                    help="输出 token/原子级置信（含 PAE），供 ipSAE 等后处理使用")
    ap.add_argument("--constraints-json", type=str, default=None,
                    help="Mol-1-constraint 约束对象 JSON（site/contact/exclusion）；"
                         "设置后切换 mol-1-constraint 模型并合并进每个 job")
    ap.add_argument("--templates-manifest", type=str, default=None,
                    help="模板清单 JSON：每组含 target_chain_ids 与 AF3 格式的模板 JSON 路径")
    args = ap.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(args.work_dir or output_dir.parent / "work")
    work_dir.mkdir(parents=True, exist_ok=True)

    if args.yaml:
        yaml_data = yaml.safe_load(Path(args.yaml).read_text()) or {}
        custom_mols = yaml_data.get("custom_ccd_molecules") or []
        if custom_mols:
            os.environ["MOL_ROOT_DIR"] = str(
                _build_ccd_overlay(custom_mols, work_dir))

    if args.yaml:
        jobs = yaml_to_mol_jobs(Path(args.yaml))
    else:
        jobs = json.loads(Path(args.input_json).read_text())
        if isinstance(jobs, dict):
            jobs = [jobs]

    if args.constraints_json:
        constraints_obj = json.loads(Path(args.constraints_json).read_text())
        for job in jobs:
            job.setdefault("constraints", {})
            job["constraints"].update(constraints_obj)

    if args.msa_manifest:
        attach_msa(jobs, Path(args.msa_manifest))
    if args.templates_manifest:
        attach_templates(jobs, Path(args.templates_manifest))

    input_json = work_dir / "mol1_input.json"
    input_json.write_text(json.dumps(jobs, ensure_ascii=False, indent=1))

    run_inference(input_json, output_dir, args.seed, args.checkpoint_dir,
                  use_msa=bool(args.msa_manifest), atom_confidence=args.atom_confidence,
                  use_template=bool(args.templates_manifest))

    summaries, skipped = collect_summaries(output_dir)

    # MSA stats per protein chain: depth plus per-column coverage (0-100 int),
    # both from the a3m the inference actually consumed (cache / search /
    # self). Feeds the results-view MSA coverage plot.
    msa_stats = None
    total_depth = 0
    chain_stats = []
    for job in jobs:
        for entry in job["sequences"]:
            entity = entry.get("proteinChain")
            if not entity or not entity.get("unpairedMsaPath"):
                continue
            try:
                rows = [l.strip() for l in Path(entity["unpairedMsaPath"]).read_text().splitlines()
                        if l and not l.startswith((">", "#"))]
            except OSError:
                continue
            # Lowercase = insertion vs the query; coverage is per alignment
            # column of the query sequence.
            aligned = ["".join(ch for ch in r if not ch.islower()) for r in rows]
            depth = max(1, len(aligned))
            total_depth += depth
            seq_len = len(aligned[0]) if aligned else 0
            coverage = []
            if aligned and seq_len:
                filled = [0] * seq_len
                for r in aligned:
                    for c, ch in enumerate(r[:seq_len]):
                        if ch not in ("-", "."):
                            filled[c] += 1
                coverage = [round(100 * n / depth) for n in filled]
            raw_id = entity.get("id")
            chain_stats.append({
                "chain": str(raw_id[0] if isinstance(raw_id, list) and raw_id else (raw_id or "")),
                "length": len(str(entity.get("sequence") or "")) or seq_len,
                "depth": depth,
                "coverage": coverage,
            })
    if total_depth > 0:
        msa_stats = {"depth": total_depth, "chains": chain_stats}

    # pae_block 进 confidence（confidence 整体会作为任务行 confidence 存储）
    best = (max(summaries, key=lambda s: s["confidence"].get("ranking_score", 0))
            if summaries else None)
    if best and best.get("pae_block"):
        best["confidence"].update(best["pae_block"])
    summary = {
        "engine": "mol1",
        "input": str(input_json),
        "n_summaries": len(summaries),
        "skipped": skipped,
        "best": best,
        "msa": msa_stats,
        "summaries": summaries,
    }
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1, default=str))
    print(json.dumps({"ok": True, "n": len(summaries),
                      "best_ranking": (summary["best"] or {}).get(
                          "confidence", {}).get("ranking_score")},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
