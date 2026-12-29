from __future__ import annotations

from camera_stream.controls import parse_v4l2_controls


SAMPLE = """User Controls

                     brightness 0x00980900 (int)    : min=-64 max=64 step=1 default=0 value=12 flags=has-min-max
        white_balance_automatic 0x0098090c (bool)   : default=1 value=1
      white_balance_temperature 0x0098091a (int)    : min=2800 max=6500 step=10 default=4600 value=4600 flags=inactive, has-min-max

Camera Controls

                  auto_exposure 0x009a0901 (menu)   : min=0 max=3 default=3 value=3 (Aperture Priority Mode)
				1: Manual Mode
				3: Aperture Priority Mode
                  exposure_time_absolute 0x009a0902 (int)    : min=1 max=10000 step=1 default=166 value=166 flags=inactive, has-min-max
                  zoom_absolute 0x009a090d (int)    : min=0 max=3 step=1 default=0 value=0 flags=has-min-max
"""


def test_parse_v4l2_controls() -> None:
    controls = parse_v4l2_controls(SAMPLE)
    by_name = {item["name"]: item for item in controls}
    assert by_name["brightness"]["group"] == "User Controls"
    assert by_name["brightness"]["type"] == "int"
    assert by_name["brightness"]["min"] == -64
    assert by_name["brightness"]["max"] == 64
    assert by_name["brightness"]["value"] == 12
    assert by_name["white_balance_automatic"]["type"] == "bool"
    assert by_name["white_balance_temperature"]["inactive"] is True
    auto = by_name["auto_exposure"]
    assert auto["type"] == "menu"
    assert auto["value"] == 3
    assert auto["menu"] == [
        {"value": 1, "label": "Manual Mode"},
        {"value": 3, "label": "Aperture Priority Mode"},
    ]
    assert by_name["zoom_absolute"]["max"] == 3
    assert by_name["zoom_absolute"]["step"] == 1
