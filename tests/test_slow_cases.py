import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("slow_cases", ROOT / "tools" / "slow_cases.py")
slow_cases = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(slow_cases)


def test_one_case_per_test_function_parameters_together():
    ids = [
        "tests/fem/test_solve.py::test_f32[3e-5-1]",
        "tests/fem/test_solve.py::test_f32[3e-5-4]",
        "tests/a.py::test_x",
        "tests/a.py::Klass::test_y[p]",
        "tests/fem/test_solve.py::test_other",
    ]
    assert slow_cases.cases(ids) == [
        "tests/fem/test_solve.py::test_f32",
        "tests/a.py::test_x",
        "tests/a.py::Klass::test_y",
        "tests/fem/test_solve.py::test_other",
    ]


def test_collects_the_slow_tests_of_this_repo():
    got = slow_cases.cases(slow_cases.collect(["-m", "slow", "--ignore=tests/dashboard"]))
    assert "tests/topopt/test_optimize.py::test_conditions_can_change_mid_run" in got
    assert "tests/fem/test_solve.py::test_float32_converges_on_high_contrast" in got
    assert len(got) == len(set(got)) >= 5
    assert not any("[" in c or c.startswith("tests/dashboard") for c in got)


def test_main_prints_a_runner_cases_string(capsys, monkeypatch):
    ids = ["t/a.py::x[1]", "t/a.py::x[2]", "t/b.py::y"]
    monkeypatch.setattr(slow_cases, "collect", lambda args: ids)
    assert slow_cases.main([]) == 0
    assert capsys.readouterr().out.strip() == "t/a.py::x; t/b.py::y"
