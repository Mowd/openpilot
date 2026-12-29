import math
from types import SimpleNamespace

import numpy as np

from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.stock_acc_curve_speed import A_DECEL, A_LAT_MAX, A_LAT_MAX_CAR, ACC_DELAY, FAR_BOOST, RISE_RATE, StockAccCurveSpeed, \
                                                          curve_speed

T = np.linspace(0, 10, 33)


def model(v, yaw_rate):
  """A constant speed path; yaw_rate per point (rad/s)."""
  yaw_rate = np.broadcast_to(np.asarray(yaw_rate, dtype=float), T.shape)
  return SimpleNamespace(position=SimpleNamespace(t=T.tolist(), x=(v * T).tolist()),
                         velocity=SimpleNamespace(x=[v] * len(T)),
                         orientationRate=SimpleNamespace(z=yaw_rate.tolist()))


class TestStockAccCurveSpeed:
  def test_straight_is_fast(self):
    assert curve_speed(model(25.0, 0.0)) > 100

  def test_curve_now(self):
    # 100 m radius right now: about sqrt(2.5 * 100) ~ 15.8 m/s, a little less as the same curve further ahead counts more
    v = 20.0
    target = curve_speed(model(v, v / 100.0))
    assert math.sqrt(A_LAT_MAX * 100.0 / (1 + FAR_BOOST)) < target < math.sqrt(A_LAT_MAX * 100.0)

  def test_curve_ahead_allows_braking_distance(self):
    v = 20.0
    yaw = np.where(T >= 5.0, v / 100.0, 0.0)  # straight for 5 s, then the curve
    dist = v * T[np.argmax(T >= 5.0)]
    # the ACC keeps going at v for ACC_DELAY before it brakes; 5 s ahead the curve counts FAR_BOOST more
    expected = math.sqrt(A_LAT_MAX * 100.0 / (1 + FAR_BOOST) + 2 * A_DECEL * (dist - v * ACC_DELAY))
    assert math.isclose(curve_speed(model(v, yaw)), expected, rel_tol=1e-3)
    assert curve_speed(model(v, yaw)) > curve_speed(model(v, v / 100.0))

  def test_acc_delay_slows_down_earlier(self):
    v = 20.0
    yaw = np.where(T >= 5.0, v / 100.0, 0.0)
    assert curve_speed(model(v, yaw)) < curve_speed(model(v, yaw), acc_delay=0.0)

  def test_curve_within_the_delay(self):
    # the curve starts before the ACC would even react: the curve speed itself, no braking distance
    v = 20.0
    yaw = np.where(T >= 1.0, v / 100.0, 0.0)
    assert math.sqrt(A_LAT_MAX * 100.0 / (1 + FAR_BOOST)) < curve_speed(model(v, yaw)) < math.sqrt(A_LAT_MAX * 100.0)

  def test_far_curves_count_more(self):
    # MG HS route b0: the model's path showed the S-curve's full curvature only once the car was in it
    v = 11.0
    yaw = np.where(T >= 4.0, v / 45.0, 0.0)  # R 45 m in 4 s
    dist = v * T[np.argmax(T >= 4.0)]
    unboosted = math.sqrt(A_LAT_MAX * 45.0 + 2 * A_DECEL * (dist - v * ACC_DELAY))
    assert curve_speed(model(v, yaw)) < unboosted

  def test_bad_model(self):
    empty = SimpleNamespace(position=SimpleNamespace(t=[], x=[]), velocity=SimpleNamespace(x=[]),
                            orientationRate=SimpleNamespace(z=[]))
    assert curve_speed(empty) == math.inf

  def test_inactive_is_zero(self):
    cs = StockAccCurveSpeed()
    assert cs.update(False, model(20.0, 0.2), True) == 0.0

  def test_drops_fast_rises_slow(self):
    cs = StockAccCurveSpeed()
    curve, straight = model(20.0, 0.2), model(20.0, 0.0)
    low = cs.update(True, curve, True)
    assert math.isclose(low, curve_speed(curve), rel_tol=1e-6)
    # one model frame later on a straight: only up by RISE_RATE * DT_MDL
    assert cs.update(True, straight, True) <= low + RISE_RATE * DT_MDL + 1e-6
    # no new model frame: unchanged
    assert cs.update(True, straight, False) == cs.target

  def test_per_car_lateral_limit(self):
    # MG HS (EPS capped at 3 Nm): lower lateral acceleration; other cars (MG ZS) keep A_LAT_MAX
    assert A_LAT_MAX_CAR["MG_HS"] < A_LAT_MAX
    hs = StockAccCurveSpeed("MG_HS").update(True, model(20.0, 0.2), True)
    zs = StockAccCurveSpeed("MG_ZS").update(True, model(20.0, 0.2), True)
    assert math.isclose(hs, curve_speed(model(20.0, 0.2), a_lat_max=A_LAT_MAX_CAR["MG_HS"]), rel_tol=1e-6)
    assert math.isclose(zs, curve_speed(model(20.0, 0.2), a_lat_max=A_LAT_MAX), rel_tol=1e-6)
    assert math.isclose(hs / zs, math.sqrt(A_LAT_MAX_CAR["MG_HS"] / A_LAT_MAX), rel_tol=1e-3)
