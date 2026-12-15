from __future__ import annotations

import json
import math

import pytest

from piscan_pi.points import decode, sample_frame, sample_points
from piscan_pi.recorder import record_session
from piscan_pi.simulator import Frame


def make_session(root, *, poses=((0.0, 0.0, 0.0, 0.0), (10.0, 0.0, 0.0, math.pi / 2)),
                 point_frame="sensor", points=((1.0, 0.0, 0.0),)):
    """Two revolutions of one point, at known poses, in the sensor frame."""

    frames = [
        Frame(timestamp_ns=index * 100_000_000, points=points, pose=pose, imu=None)
        for index, pose in enumerate(poses)
    ]
    return record_session(
        root,
        frames,
        name="posed fixture",
        source="replay",
        point_frame=point_frame,
    )


def test_frames_are_composed_when_the_session_says_sensor_frame(tmp_path) -> None:
    session = make_session(tmp_path)

    sample = sample_points(session.path, max_points=100, even=True)

    assert sample.composed is True
    assert (sample.posed_frames, sample.total_frames) == (2, 2)

    points = sorted(decode(sample.data)["points"])
    # Frame 0: (1,0,0) at the origin with no yaw.
    assert points[0] == pytest.approx((1.0, 0.0, 0.0), abs=1e-5)
    # Frame 1: the same local point, rotated 90° about z, then moved 10 m in x.
    assert points[1] == pytest.approx((10.0, 1.0, 0.0), abs=1e-5)


def test_a_session_without_point_frame_is_stacked_not_guessed(tmp_path) -> None:
    session = make_session(tmp_path, point_frame=None)

    sample = sample_points(session.path, max_points=100, even=True)

    assert sample.composed is False
    points = sorted(decode(sample.data)["points"])
    # Both revolutions land on top of each other: no pose was applied.
    assert points[0] == pytest.approx((1.0, 0.0, 0.0), abs=1e-5)
    assert points[1] == pytest.approx((1.0, 0.0, 0.0), abs=1e-5)
    assert sample.posed_frames == 0


def test_a_partially_posed_session_is_not_called_registered(tmp_path) -> None:
    session = make_session(tmp_path, poses=(None, (10.0, 0.0, 0.0, 0.0)))

    sample = sample_points(session.path, max_points=100, even=True)

    assert sample.composed is False
    assert (sample.posed_frames, sample.total_frames) == (1, 2)


def test_sample_frame_returns_one_revolution(tmp_path) -> None:
    session = make_session(
        tmp_path,
        poses=((0.0, 0.0, 0.0, 0.0), (10.0, 0.0, 0.0, 0.0), (20.0, 0.0, 0.0, 0.0)),
        points=((5.0, 6.0, 7.0),),
    )

    sample = sample_frame(session.path, 1)

    assert sample.count == 1
    assert sample.point_frame == "sensor"
    # Raw, sensor frame: the pose is deliberately not applied.
    assert decode(sample.data)["points"][0] == pytest.approx((5.0, 6.0, 7.0), abs=1e-6)


def test_sample_frame_past_the_end_is_an_error(tmp_path) -> None:
    session = make_session(tmp_path)

    with pytest.raises(IndexError):
        sample_frame(session.path, 99)


def test_the_metadata_records_the_point_frame(tmp_path) -> None:
    session = make_session(tmp_path)
    metadata = json.loads((session.path / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["frames"]["point_frame"] == "sensor"

    unstated = make_session(tmp_path / "two", point_frame=None)
    metadata = json.loads((unstated.path / "metadata.json").read_text(encoding="utf-8"))
    assert "point_frame" not in metadata["frames"]


def test_point_stride_decodes_every_nth_point(tmp_path) -> None:
    from piscan_pi.recorder import iter_raw_frames

    points = tuple((float(index), 0.0, 0.0) for index in range(100))
    session = record_session(
        tmp_path,
        [Frame(timestamp_ns=0, points=points, pose=None, imu=None)],
        name="stride fixture",
        source="replay",
    )
    raw = session.path / "raw" / "frames.bin"

    strided = next(iter_raw_frames(raw, point_stride=10))
    assert len(strided["points"]) == 10
    assert strided["points"][0][0] == 0.0
    assert strided["points"][1][0] == 10.0
    assert strided["points"][-1][0] == 90.0


def test_a_single_huge_frame_is_sampled_without_building_every_point(tmp_path) -> None:
    points = tuple((float(index), 1.0, 2.0) for index in range(5000))
    session = record_session(
        tmp_path,
        [Frame(timestamp_ns=0, points=points, pose=None, imu=None)],
        name="one big frame",
        source="replay",
    )

    sample = sample_points(session.path, max_points=500, even=True)

    assert 400 <= sample.count <= 500
    decoded = decode(sample.data)["points"]
    assert decoded[1][0] == pytest.approx(10.0)  # every 10th point
    assert all(point[1:] == (1.0, 2.0) for point in decoded)


def test_sample_frame_strides_a_huge_frame(tmp_path) -> None:
    points = tuple((float(index), 0.0, 0.0) for index in range(3000))
    session = record_session(
        tmp_path,
        [Frame(timestamp_ns=0, points=points, pose=None, imu=None)],
        name="big frame",
        source="replay",
    )

    sample = sample_frame(session.path, 0, max_points=300)

    assert 200 <= sample.count <= 300
    assert decode(sample.data)["points"][1][0] == pytest.approx(10.0)


def test_legacy_bag_sessions_are_composed_as_sensor_frame(tmp_path) -> None:
    session = record_session(
        tmp_path,
        [
            Frame(timestamp_ns=0, points=((1.0, 0.0, 0.0),), pose=(0.0, 0.0, 0.0, 0.0), imu=None),
            Frame(timestamp_ns=100, points=((1.0, 0.0, 0.0),), pose=(10.0, 0.0, 0.0, 0.0), imu=None),
        ],
        name="legacy bag fixture",
        source="replay",
        point_frame=None,
        frame_metadata={"decoder": "bag-to-session (PointCloud2, decoded by the vendor)"},
    )

    sample = sample_points(session.path, max_points=100, even=True)

    assert sample.point_frame == "sensor"
    assert sample.composed is True
    points = sorted(decode(sample.data)["points"])
    assert points[0] == pytest.approx((1.0, 0.0, 0.0), abs=1e-5)
    assert points[1] == pytest.approx((11.0, 0.0, 0.0), abs=1e-5)
