from __future__ import annotations

from camera_stream.devices import _parse_v4l2_formats


SAMPLE = """ioctl: VIDIOC_ENUM_FMT
\tType: Video Capture

\t[0]: 'MJPG' (Motion-JPEG, compressed)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.033s (30.000 fps)
\t\t\tInterval: Discrete 0.040s (25.000 fps)
\t\tSize: Discrete 640x480
\t\t\tInterval: Discrete 0.033s (30.000 fps)
"""


def test_parse_v4l2_formats() -> None:
    is_capture, formats = _parse_v4l2_formats(SAMPLE)
    assert is_capture is True
    assert len(formats) == 1
    fmt = formats[0]
    assert fmt["fourcc"] == "MJPG"
    assert len(fmt["sizes"]) == 2
    assert fmt["sizes"][0] == {"width": 1920, "height": 1080, "fps": [30, 25]}
    assert fmt["sizes"][1] == {"width": 640, "height": 480, "fps": [30]}


def test_parse_v4l2_formats_no_capture() -> None:
    is_capture, formats = _parse_v4l2_formats("ioctl: VIDIOC_ENUM_FMT\n\tType: Metadata Capture\n")
    assert is_capture is False
    assert formats == []
