import pytest
import torch

from trabec.problem.domain import Domain, cell_centres, node_coords


def masks(shape=(3, 2, 2)):
    design = torch.ones(shape, dtype=torch.bool)
    solid = torch.zeros(shape, dtype=torch.bool)
    solid[0] = True
    design[0] = False
    return design, solid, torch.zeros(shape, dtype=torch.bool)


def test_active_is_design_or_solid():
    design, solid, void = masks()
    void[2, 1, 1], design[2, 1, 1] = True, False
    d = Domain(design, solid, void, 2.0, (0.0, 0.0, 0.0))
    assert torch.equal(d.active, ~void)


@pytest.mark.parametrize("bad", ["overlap", "gap", "shape", "dtype"])
def test_masks_must_partition_the_grid(bad):
    design, solid, void = masks()
    if bad == "overlap":
        design[0, 0, 0] = True
    elif bad == "gap":
        design[1, 0, 0] = False
    elif bad == "shape":
        void = torch.zeros(3, 2, 3, dtype=torch.bool)
    else:
        void = void.float()
    with pytest.raises(ValueError, match="Domain"):
        Domain(design, solid, void, 1.0, (0.0, 0.0, 0.0))


def test_coordinates_are_cell_centres_and_nodes():
    X, Y, Z = cell_centres((3, 2, 4), 2.0, (1.0, -1.0, -4.0))
    assert X.shape == Y.shape == Z.shape == (3, 2, 4)
    assert X[:, 0, 0].tolist() == [2.0, 4.0, 6.0]
    assert Y[0, :, 0].tolist() == [0.0, 2.0] and Z[0, 0, :].tolist() == [-3.0, -1.0, 1.0, 3.0]
    NX, NY, NZ = node_coords((3, 2, 4), 2.0, (1.0, -1.0, -4.0))
    assert NX.shape == (4, 3, 5) and NX[:, 0, 0].tolist() == [1.0, 3.0, 5.0, 7.0]
    assert NZ[0, 0, :].tolist() == [-4.0, -2.0, 0.0, 2.0, 4.0]
    X32, _, _ = cell_centres((3, 2, 4), 2.0, (1.0, -1.0, -4.0), dtype=torch.float32)
    assert X32.dtype == torch.float32
