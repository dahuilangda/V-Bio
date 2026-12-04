from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "pymol" / "scripts" / "pymol_fig.py"

SAMPLE_PDB = """\
ATOM      1  N   ALA A   1       1.000   1.000   1.000  1.00 94.50           N
ATOM      2  CA  ALA A   1       2.450   1.000   1.000  1.00 94.50           C
ATOM      3  N   GLY A   2       3.100   2.200   1.000  1.00 82.00           N
ATOM      4  CA  GLY A   2       4.550   2.200   1.000  1.00 82.00           C
ATOM      5  N   ALA B   1       8.000   1.000   1.000  1.00 65.00           N
ATOM      6  CA  ALA B   1       9.450   1.000   1.000  1.00 65.00           C
HETATM    7  CA  NLE B   2      10.800   1.500   1.000  1.00 91.00           C
HETATM    8  C1  LIG C   1       5.000   5.000   2.000  1.00 95.00           C
HETATM    9  O1  LIG C   1       6.200   5.000   2.000  1.00 95.00           O
HETATM   10 ZN    ZN D   1       3.000   4.000   2.000  1.00 99.00          ZN
END
"""

SAMPLE_CIF_UNIT_SCALE = """\
data_model
loop_
_atom_site.group_PDB
_atom_site.auth_asym_id
_atom_site.auth_comp_id
_atom_site.auth_seq_id
_atom_site.B_iso_or_equiv
ATOM A ALA 1 0.94
ATOM A LEU 2 0.78
HETATM B LIG 1 0.88
"""


def _make_vbio(root: Path) -> Path:
    res_zip = root / "inner_results.zip"
    with zipfile.ZipFile(res_zip, "w") as zf:
        zf.writestr("protenix/output/model_0.cif", SAMPLE_CIF_UNIT_SCALE)
    vbio = root / "demo.vbio"
    with zipfile.ZipFile(vbio, "w") as zf:
        zf.writestr(
            "workspace.json",
            json.dumps({
                "format": "vbio.workspace",
                "version": 1,
                "workflow": "prediction",
                "task": {"backend": "protenix", "structure_name": "model_0.cif"},
            }),
        )
        zf.write(res_zip, "results.zip")
        zf.writestr("evidence/template_comp_1.pdb", SAMPLE_PDB)
    return vbio


class PymolFigTests(unittest.TestCase):
    def _run(self, *args: str, cwd: Path, check_code: int = 0) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, check_code, proc.stderr + proc.stdout)
        return proc

    def test_gallery_and_doctor_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gallery = json.loads(self._run("gallery", cwd=root).stdout)
            self.assertIn("pocket", gallery["presets"])
            self.assertIn("nature", gallery["palettes"])
            self.assertIn("okabe-ito", gallery["palettes"])
            self.assertEqual(gallery["layouts"]["single"]["width"], 1051)

            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "doctor", "--pymol-bin", "/nonexistent/pymol"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            report = json.loads(proc.stdout)
            self.assertIn("-c conda-forge -c schrodinger pymol-open-source", report["install_commands"]["mamba"])
            self.assertIn("-c conda-forge -c schrodinger pymol-open-source", report["install_commands"]["conda"])

    def test_inspect_pdb_and_vbio_detects_scale_ligands_and_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdb = root / "complex.pdb"
            pdb.write_text(SAMPLE_PDB, encoding="utf-8")

            pdb_info = json.loads(self._run("inspect", str(pdb), cwd=root).stdout)
            self.assertEqual(pdb_info["plddt_scale"], "0-100")
            self.assertEqual([l["resn"] for l in pdb_info["ligands"]], ["LIG"])
            self.assertEqual(pdb_info["metals"], ["ZN"])
            chain_b = next(c for c in pdb_info["chains"] if c["chain_id"] == "B")
            self.assertEqual(chain_b["non_standard"], ["NLE"])

            vbio = _make_vbio(root)
            vbio_info = json.loads(self._run("inspect", str(vbio), cwd=root).stdout)
            self.assertEqual(vbio_info["plddt_scale"], "0-1")
            self.assertEqual(vbio_info["workflow"], "prediction")
            self.assertTrue(vbio_info["template_path"].endswith("template_comp_1.pdb"))

    def test_render_script_only_for_all_presets_and_palettes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdb = root / "complex.pdb"
            pdb.write_text(SAMPLE_PDB, encoding="utf-8")
            vbio = _make_vbio(root)

            for preset, src, extra in (
                ("complex", pdb, ["--palette", "nature", "--surface", "0.6"]),
                ("pocket", pdb, ["--palette", "cell", "--cavity", "--labels", "--transparent"]),
                ("plddt", vbio, ["--palette", "science"]),
                ("peptide", pdb, ["--palette", "okabe-ito", "--receptor", "A", "--binder", "B"]),
                ("align", vbio, ["--palette", "monochrome", "--align-method", "super"]),
                ("surface", pdb, ["--palette", "nature", "--layout", "wide"]),
                ("silhouette", pdb, ["--palette", "nature", "--rotate", "y,45", "--view", "1,0,0,0,1,0,0,0,1,0,0,-50,0,0,0,40,60,-20"]),
            ):
                out_prefix = root / "figs" / preset
                result = json.loads(
                    self._run("render", str(src), "--preset", preset, "--out", str(out_prefix), "--script-only", *extra, cwd=root).stdout
                )
                pml_path = Path(result["pml"])
                self.assertTrue(pml_path.is_file())
                script = pml_path.read_text(encoding="utf-8")
                self.assertIn("set orthoscopic, 1", script)
                self.assertIn("set antialias, 2", script)
                self.assertIn(f"save {out_prefix.with_suffix('.pse')}", script)
                self.assertIn("ray ", script)
                if preset == "plddt":
                    self.assertIn("b > 0.9", script)
                    self.assertIn("plddt_vhigh", script)
                if preset == "pocket":
                    self.assertIn("set ray_opaque_background, 0", script)
                    self.assertIn("set surface_cavity_mode, 2, pocket_surf", script)
                    self.assertIn("distance hbonds, lig, pocket, mode=2", script)
                if preset == "peptide":
                    self.assertIn("select non_natural, peptide and resn NLE", script)
                if preset == "align":
                    self.assertIn("template_comp_1.pdb", script)
                    self.assertIn("cmd.super(", script)
                if preset == "silhouette":
                    self.assertIn("set ray_shadow, 0", script)
                    self.assertIn("turn y, 45.00", script)
                    self.assertIn("set_view (1,0,0,", script)

            spaced_dir = root / "my figures"
            spaced_out = spaced_dir / "panel 1"
            spaced = json.loads(
                self._run("render", str(pdb), "--preset", "complex", "--out", str(spaced_out), "--script-only", cwd=root).stdout
            )
            spaced_pml = Path(spaced["pml"]).read_text(encoding="utf-8")
            self.assertIn(f'save "{spaced_out.with_suffix(".pse")}"', spaced_pml)


if __name__ == "__main__":
    unittest.main()
