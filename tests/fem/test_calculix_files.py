"""The CalculiX reference fails loudly on corrupt files (no ccx needed: runs in CI).

A truncated number in the .dat still parses as a float (cutting 6 characters off the last line
gave a 2.75e-7 error, inside the 1e-6 agreement bound), and a .inp missing a *CLOAD line runs
with exit 0 on a different load (review-task-14-verdict, Important 1).
"""

import errno
import importlib.util
import subprocess
from pathlib import Path

import pytest
import torch

_spec = importlib.util.spec_from_file_location(
    "calculix_check", Path(__file__).resolve().parents[2] / "tools" / "calculix_check.py"
)
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)

NSHAPE = (3, 2, 2)


def dat_text(u):
    """A .dat in ccx's layout for nodal values u (n_nodes, 3)."""
    lines = ["", "                        S T E P       1", "", ""]
    lines += [" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01", ""]
    lines += [f"{i + 1:10d} {a: .6E} {b: .6E} {c: .6E}" for i, (a, b, c) in enumerate(u.tolist())]
    return "\n".join(lines) + "\n"


def sample():
    g = torch.Generator().manual_seed(0)
    return torch.randn(3 * 2 * 2, 3, generator=g, dtype=torch.float64) * 1e-2


def test_well_formed_dat_parses_exactly(tmp_path):
    u = sample()
    path = tmp_path / "job.dat"
    path.write_text(dat_text(u))
    got = cc.read_dat_displacements(path, NSHAPE)
    expect = torch.tensor(
        [[float(f"{v:.6E}") for v in row] for row in u.tolist()], dtype=torch.float64
    )
    assert torch.equal(got, expect.T.reshape(3, *NSHAPE))


def test_dat_accepts_fortran_three_digit_exponents(tmp_path):
    """Fortran's E13.6 drops the E when the exponent needs three digits: -1.234567-100."""
    lines = dat_text(torch.zeros(12, 3, dtype=torch.float64)).splitlines()
    lines[6] = f"{1:10d} -1.234567-100  2.500000+123  0.000000E+00"
    path = tmp_path / "job.dat"
    path.write_text("\n".join(lines) + "\n")
    got = cc.read_dat_displacements(path, NSHAPE)
    assert got[:, 0, 0, 0].tolist() == [-1.234567e-100, 2.5e123, 0.0]
    lines[6] = lines[6].replace("-1.234567-100", "-1.234567-10")  # cut: neither form matches
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(cc.CcxOutputError, match="malformed displacement line"):
        cc.read_dat_displacements(path, NSHAPE)


@pytest.mark.parametrize("cut", [1, 4, 6, 8])
def test_dat_truncated_inside_a_number_raises(tmp_path, cut):
    path = tmp_path / "job.dat"
    path.write_text(dat_text(sample()).rstrip("\n")[:-cut] + "\n")
    with pytest.raises(cc.CcxOutputError, match="malformed displacement line"):
        cc.read_dat_displacements(path, NSHAPE)


def test_dat_missing_a_node_line_raises(tmp_path):
    lines = dat_text(sample()).splitlines()
    del lines[8]  # a node in the middle of the block
    path = tmp_path / "job.dat"
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(cc.CcxOutputError, match="11 displacement line"):
        cc.read_dat_displacements(path, NSHAPE)


def test_dat_with_a_repeated_node_or_two_blocks_raises(tmp_path):
    text = dat_text(sample())
    lines = text.splitlines()
    lines[7] = lines[6]  # node 2 replaced by a second node 1
    path = tmp_path / "job.dat"
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(cc.CcxOutputError, match="repeated node 1"):
        cc.read_dat_displacements(path, NSHAPE)
    path.write_text(text + text)
    with pytest.raises(cc.CcxOutputError, match="one displacement block, found 2"):
        cc.read_dat_displacements(path, NSHAPE)


def beam():
    E = torch.full((2, 1, 1), 1900.0, dtype=torch.float64)
    fixed = torch.zeros(NSHAPE, dtype=torch.bool)
    fixed[0] = True
    F = torch.zeros(3, *NSHAPE, dtype=torch.float64)
    F[2, -1] = -0.25
    F[0, -1, 0, 0] = 0.1
    return E, F, fixed


def test_inp_missing_a_cload_line_raises(tmp_path):
    E, F, fixed = beam()
    path = tmp_path / "job.inp"
    cloads = cc.write_inp(path, E, F, fixed, 0.35, 1.0)
    assert len(cloads) == 5  # 4 tip nodes in z, one in x
    cc.verify_inp(path, cloads)
    lines = path.read_text().splitlines()
    lines.remove(cloads[2])
    path.write_text("\n".join(lines))
    with pytest.raises(cc.CcxOutputError, match="4 line\\(s\\), 5 were written"):
        cc.verify_inp(path, cloads)


def test_a_failed_write_raises_naming_the_file(tmp_path, monkeypatch):
    def full(self, *a, **k):
        raise OSError(errno.EDQUOT, "Disk quota exceeded")

    monkeypatch.setattr(Path, "write_text", full)
    E, F, fixed = beam()
    with pytest.raises(OSError, match="job.inp .*over quota"):
        cc.write_inp(tmp_path / "job.inp", E, F, fixed, 0.35, 1.0)


def fake_ccx(monkeypatch, stdout, returncode=0, dat=True, dat_text_=None):
    """Replace the ccx executable by a stand-in (version 9.99) that writes a .dat for the beam."""
    seen = {}

    def run(cmd, cwd=None, **kw):
        if cmd[1:] == ["-v"]:  # ccx -v exits non-zero
            return subprocess.CompletedProcess(cmd, 201, stdout="\nThis is Version 9.99\n\n")
        seen["cwd"] = Path(cwd)
        if dat_text_ is not None:
            (Path(cwd) / "job.dat").write_text(dat_text_)
            return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")
        if dat:
            (Path(cwd) / "job.dat").write_text(dat_text(torch.zeros(12, 3, dtype=torch.float64)))
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(cc, "find_ccx", lambda: ("ccx", {}))
    monkeypatch.setattr(cc.subprocess, "run", run)
    return seen


def test_run_ccx_needs_the_termination_marker(tmp_path, monkeypatch):
    E, F, fixed = beam()
    fake_ccx(monkeypatch, stdout=" STEP 1\n")
    with pytest.raises(cc.CcxOutputError, match="finished=False"):
        cc.run_ccx(E, F, fixed, 0.35, 1.0, workdir=tmp_path)
    fake_ccx(monkeypatch, stdout=" Job finished\n", returncode=201)
    with pytest.raises(cc.CcxOutputError, match="exit 201"):
        cc.run_ccx(E, F, fixed, 0.35, 1.0, workdir=tmp_path)


def test_ccx_errors_name_the_version_and_a_possible_format_change(tmp_path, monkeypatch):
    E, F, fixed = beam()
    note = r"ccx 9\.99; these checks expect ccx 2\.21's output.*may have changed the output format"
    fake_ccx(monkeypatch, stdout=" STEP 1\n")
    with pytest.raises(cc.CcxOutputError, match=f"finished=False.*{note}"):
        cc.run_ccx(E, F, fixed, 0.35, 1.0, workdir=tmp_path)
    cut = dat_text(torch.zeros(12, 3, dtype=torch.float64)).rstrip("\n")[:-3] + "\n"
    fake_ccx(monkeypatch, stdout=" Job finished\n", dat_text_=cut)
    with pytest.raises(cc.CcxOutputError, match=f"malformed displacement line.*{note}"):
        cc.run_ccx(E, F, fixed, 0.35, 1.0, workdir=tmp_path)


def test_run_ccx_works_inside_the_given_directory(tmp_path, monkeypatch):
    E, F, fixed = beam()
    seen = fake_ccx(monkeypatch, stdout="\n Job finished\n\n")
    u = cc.run_ccx(E, F, fixed, 0.35, 1.0, workdir=tmp_path / "ccx")
    assert u.shape == (3, *NSHAPE) and seen["cwd"].parent == tmp_path / "ccx"
    assert not seen["cwd"].exists()  # a private directory, removed afterwards


def test_inp_leaves_out_cells_without_stiffness(tmp_path):
    # ccx refuses a zero modulus; E = 0 cells (inactive ones) carry nothing, so they are not
    # written, and no material is made for 0
    E, F, fixed = beam()
    E[1] = 0.0
    path = tmp_path / "job.inp"
    cc.write_inp(path, E, F * 0, fixed, 0.35, 1.0)
    lines = path.read_text().splitlines()
    start = lines.index("*ELEMENT, TYPE=C3D8, ELSET=EALL") + 1
    stop = next(i for i in range(start, len(lines)) if lines[i].startswith("*"))
    assert [line.split(",")[0] for line in lines[start:stop]] == ["1"]  # element ids = cells
    assert int((E > 0).sum()) == stop - start
    elastic = [lines[i + 1] for i, line in enumerate(lines) if line == "*ELASTIC"]
    assert elastic == ["1900.0, 0.35"]


def test_run_ccx_refuses_loads_the_solver_would_drop(tmp_path, monkeypatch):
    E, F, fixed = beam()
    active = torch.tensor([True, False]).reshape(2, 1, 1)  # the tip nodes touch no active cell
    E = torch.where(active, E, 0.0)  # inactive cells carry nothing (solve refuses E > 0 there)
    fake_ccx(monkeypatch, stdout=" Job finished\n")
    with pytest.raises(ValueError, match="row 0: 4 node"):
        cc.run_ccx(E, F, fixed, 0.35, 1.0, active=active, workdir=tmp_path)
