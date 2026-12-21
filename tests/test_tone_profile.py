import pytest
from pydantic import ValidationError

from core.tone_profile import GRAPHIC_EQ_BANDS_HZ, ToneProfile


def test_defaults_are_flat_and_complete():
    p = ToneProfile()
    assert list(p.graphic_eq) == list(GRAPHIC_EQ_BANDS_HZ)
    assert all(v == 0.0 for v in p.graphic_eq.values())
    assert p.hpf_hz is None and p.lpf_hz is None and p.eq_enabled and p.output_gain_db == 0.0


def test_partial_bands_fill_flat_and_negative_zero_normalised():
    p = ToneProfile(graphic_eq={125: 6, 2000: -6, 65: -0.0})
    assert p.graphic_eq[125] == 6.0 and p.graphic_eq[2000] == -6.0 and p.graphic_eq[500] == 0.0
    assert str(p.graphic_eq[65]) == "0.0"  # not -0.0


@pytest.mark.parametrize("kw", [
    {"graphic_eq": {100: 1.0}},
    {"graphic_eq": {125: 12.5}},
    {"graphic_eq": {125: float("nan")}},
    {"hpf_hz": 10},
    {"hpf_hz": 600},
    {"lpf_hz": 2000},
    {"lpf_hz": 24000},
    {"level_db": -13},
    {"output_gain_db": 30},
    {"unknown_field": 1},
])
def test_rejects_out_of_range_and_unknown(kw):
    with pytest.raises(ValidationError):
        ToneProfile(**kw)


def test_assignment_is_validated_and_describe():
    p = ToneProfile(graphic_eq={125: 6, 2000: -6}, hpf_hz=40)
    with pytest.raises(ValidationError):
        p.level_db = 99
    d = p.describe()
    assert "125 +6.0" in d and "2k -6.0" in d and "HPF 40 Hz" in d and "LPF off" in d
