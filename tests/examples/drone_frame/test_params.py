import pytest
import yaml

from tests.examples.drone_frame.helpers import DEFAULT
from trabec.examples.drone_frame.cases import parse_params
from trabec.examples.drone_frame.geometry import FrameParams
from trabec.examples.drone_frame.loads import MassParams


def _params():
    return yaml.safe_load(DEFAULT.read_text())["params"]


def test_default_params_parse():
    p = parse_params(_params(), DEFAULT.parent)
    assert p.frame == FrameParams()
    assert p.masses_g == MassParams() == MassParams(motor=32.0, payload=382.0)
    assert p.loads_N["thrust_max"] == 15 and p.case_weights["crash"] == 1.0
    assert p.reference_outline == DEFAULT.parent / "reference" / "x_frame_outline.json"
    assert p.reference_outline.is_file()


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d.update(bogus=1), "bogus"),
        (lambda d: d.pop("reference_outline"), "reference_outline"),
        (lambda d: d["frame"].update(bogus=1), "bogus"),
        (lambda d: d["loads_N"].update(bogus=1), "bogus"),
        (lambda d: d["loads_N"].pop("crash"), "crash"),
        (lambda d: d["case_weights"].pop("yaw"), "yaw"),
        (lambda d: d["loads_N"].update(crash=-1.0), "crash"),
        (lambda d: d["case_weights"].update(roll=-1.0), "roll"),
        (lambda d: d["frame"].update(post_z_mm=[6.0, 12.0, 18.0]), "post_z_mm"),
        (lambda d: d["frame"].update(post_z_mm=[12.0, 6.0]), "post_z_mm"),
        (lambda d: d.pop("masses_g"), "masses_g"),
        (lambda d: d["masses_g"].update(bogus=1.0), "bogus"),
        (lambda d: d["masses_g"].pop("payload"), "payload"),
        (lambda d: d["masses_g"].update(motor=0.0), "motor"),
    ],
)
def test_bad_params_are_rejected(mutate, match):
    params = _params()
    mutate(params)
    with pytest.raises(ValueError, match=match):
        parse_params(params, DEFAULT.parent)
