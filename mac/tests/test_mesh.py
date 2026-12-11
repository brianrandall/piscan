from __future__ import annotations

import numpy as np

from piscan.mesh import voxel_surface


def bounds(surface):
    vertices = np.array([v for face in surface.faces for v in face], dtype=float)
    return vertices.min(axis=0), vertices.max(axis=0)


def test_a_single_cell_is_a_closed_box() -> None:
    surface = voxel_surface(np.array([[0.05, 0.05, 0.05]]), size=0.1)

    assert surface.cells == 1
    assert surface.face_count == 6
    low, high = bounds(surface)
    assert np.allclose(low, (0.0, 0.0, 0.0))
    assert np.allclose(high, (0.1, 0.1, 0.1))


def test_axes_are_not_swapped() -> None:
    """An asymmetric block would expose a transposed grid immediately."""

    # Three cells along x, one along y and z.
    points = np.array([[x, 0.05, 0.05] for x in (0.05, 0.15, 0.25)])
    surface = voxel_surface(points, size=0.1)

    low, high = bounds(surface)
    assert np.allclose(low, (0.0, 0.0, 0.0))
    assert np.allclose(high, (0.3, 0.1, 0.1))
    assert surface.cells == 3


def test_coplanar_cells_merge_into_one_face() -> None:
    points = np.array([[0.05, 0.05, 0.05], [0.15, 0.05, 0.05]])
    surface = voxel_surface(points, size=0.1)

    # Two cells side by side merge into one 0.2 x 0.1 x 0.1 box: six quads,
    # not twelve, and the long sides are single faces.
    assert surface.face_count == 6
    areas = sorted(
        float(
            np.linalg.norm(
                np.cross(
                    np.array(face[1]) - np.array(face[0]),
                    np.array(face[2]) - np.array(face[0]),
                )
            )
        )
        for face in surface.faces
    )
    assert np.allclose(areas, [0.01, 0.01, 0.02, 0.02, 0.02, 0.02])


def test_empty_input_is_rejected() -> None:
    import pytest

    with pytest.raises(ValueError):
        voxel_surface(np.empty((0, 3)), size=0.1)


def test_min_cell_points_filters_noise() -> None:
    points = np.array(
        [
            [0.05, 0.05, 0.05],
            [0.05, 0.05, 0.05],
            [0.55, 0.05, 0.05],  # a single stray point
        ]
    )
    surface = voxel_surface(points, size=0.1, min_cell_points=2)
    assert surface.cells == 1
