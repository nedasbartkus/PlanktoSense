"""Peak / dip finding and the provisional wavelength fit on synthetic spectra."""

import numpy as np
import pytest
from planktosense_analysis.wavelength import WavelengthCalibration

from gaudi_tests.analysis.peaks import find_features, load_spectrum, smooth
from gaudi_tests.analysis.wavelength import (
    Point,
    covers,
    fit_points,
    nm_at,
    nm_per_px,
    parse_nm,
    parse_points,
    pixel_of,
    residuals,
)

X = np.arange(600, dtype=float)


def gauss(c, sigma, a):
    return a * np.exp(-0.5 * ((X - c) / sigma) ** 2)


def test_find_peaks_subpixel_width_and_order():
    s = 10 + gauss(150.3, 4, 100) + gauss(320.7, 6, 60) + gauss(480.0, 3, 5)
    peaks = find_features(s, "peak", prominence=0.1, smooth_width=1)
    assert [round(p.column) for p in peaks] == [150, 321]  # 5 DN peak below 10 %
    assert peaks[0].column == pytest.approx(150.3, abs=0.15)
    assert peaks[1].column == pytest.approx(320.7, abs=0.15)
    assert peaks[0].prominence == pytest.approx(100, rel=0.02)
    assert peaks[0].fwhm == pytest.approx(2.355 * 4, rel=0.05)
    assert len(find_features(s, "peak", prominence=0.02, smooth_width=1)) == 3


def test_find_dips_in_a_continuum_and_column_window():
    cont = 200 * np.exp(-0.5 * ((X - 300) / 150) ** 2)
    s = cont - gauss(250.0, 2, 30) - gauss(400.0, 2, 20)
    dips = find_features(s, "dip", prominence=0.05, smooth_width=3)
    assert [round(d.column) for d in dips] == [250, 400]
    assert dips[0].prominence > dips[1].prominence
    inside = find_features(s, "dip", prominence=0.05, smooth_width=3, cols=(300, 600))
    assert [round(d.column) for d in inside] == [400]
    with pytest.raises(ValueError):
        find_features(s, "valley")


def test_find_features_min_distance_and_flat():
    s = gauss(100, 1.5, 50) + gauss(103, 1.5, 40)
    assert len(find_features(s, "peak", 0.05, 1, min_distance=8)) == 1
    assert find_features(np.zeros(50), "peak") == []


def test_smooth():
    assert np.allclose(smooth(np.ones(10), 5), 1)
    assert smooth(np.arange(10.0), 3)[5] == pytest.approx(5)
    assert len(smooth(np.arange(10.0), 4)) == 10


def test_load_spectrum_csv_and_npz(tmp_path):
    csv = tmp_path / "spectrum.csv"
    csv.write_text("column,value,smoothed\n0,1.5,1\n1,2.5,2\n2,3.5,3\n")
    cols, vals = load_spectrum(csv)
    assert cols.tolist() == [0, 1, 2] and vals.tolist() == [1.5, 2.5, 3.5]
    npz = tmp_path / "rec.npz"
    np.savez(npz, spectra=np.array([[1.0, 3.0], [3.0, 5.0]]))
    cols, vals = load_spectrum(npz)
    assert cols.tolist() == [0, 1] and vals.tolist() == [2, 4]
    np.savez(npz, other=np.zeros(3))
    with pytest.raises(ValueError):
        load_spectrum(npz)


def test_parse_nm_and_points():
    assert parse_nm("D")[0] == pytest.approx(589.29)
    assert parse_nm("hg546")[0] == pytest.approx(546.07)
    assert parse_nm("612.5") == (612.5, "")
    with pytest.raises(ValueError):
        parse_nm("X")
    with pytest.raises(ValueError):
        parse_nm("50")
    pts = parse_points("100:450, 512.4:D,")
    assert [(p.pixel, round(p.nm, 2)) for p in pts] == [(100, 450), (512.4, 589.29)]
    with pytest.raises(ValueError):
        parse_points("100-450")


def test_fit_two_points_is_a_line():
    cal, degree = fit_points([Point(300, 450), Point(700, 650)], 1280, "v")
    assert degree == 1 and cal.rms_residual_nm is None
    assert nm_at(cal, 500) == pytest.approx(550)
    assert nm_per_px(cal, 0) == pytest.approx(0.5)
    assert pixel_of(cal, 600) == pytest.approx(600)
    assert pixel_of(cal, 2000) is None
    assert covers(cal, (300, 1000), (670, 730))
    assert not covers(cal, (300, 700), (670, 730))


def test_fit_recovers_a_curved_dispersion(tmp_path):
    def true(p):
        return 380 + 0.42 * p + 2e-5 * p**2

    pts = [Point(p, true(p)) for p in (310, 420, 520, 610, 690)]
    cal, degree = fit_points(pts, 1280, "v", max_degree=3, source="s", notes="n")
    assert degree == 3
    assert max(abs(r) for r in residuals(cal, pts)) < 1e-6
    assert nm_at(cal, 1000) == pytest.approx(true(1000), abs=0.01)
    cal.save(tmp_path / "w.json")
    assert WavelengthCalibration.load(tmp_path / "w.json").coefficients == cal.coefficients
    three, d3 = fit_points(pts[:3], 1280, "v")
    assert d3 == 1 and three.rms_residual_nm > 0  # one spare point for the residual


def test_fit_lowers_degree_until_monotonic_and_validates():
    # a wild cubic through 5 points turns over within the 1280-px sensor; lower degrees do not
    nm = (450, 500, 510, 520, 640)  # cubic and quadratic turn over on the sensor
    pts = [Point(p, w) for p, w in zip((300, 400, 500, 600, 700), nm, strict=True)]
    cal, degree = fit_points(pts, 1280, "v")
    assert degree == 1
    assert np.all(np.diff(cal.wavelengths()) > 0)
    with pytest.raises(ValueError):
        fit_points([Point(1, 450)], 1280, "v")
    with pytest.raises(ValueError):
        fit_points([Point(1, 450), Point(1, 500)], 1280, "v")


def test_led_first_and_second_order_give_a_line():
    assert parse_nm("LED2")[0] == 2 * parse_nm("LED")[0]
    # measured: LED peak at column 356.7, its second order at 1018.4
    cal, degree = fit_points(
        [Point(356.7, parse_nm("LED")[0]), Point(1018.4, parse_nm("LED2")[0])], 1280, "v"
    )
    assert degree == 1
    assert nm_per_px(cal, 500) == pytest.approx(450 / (1018.4 - 356.7))
    assert nm_at(cal, 470) == pytest.approx(527, abs=1)  # G filter peak: a sanity check
    assert pixel_of(cal, 0) is None  # zero order (2 x 356.7 - 1018.4 = -305) is off-sensor
