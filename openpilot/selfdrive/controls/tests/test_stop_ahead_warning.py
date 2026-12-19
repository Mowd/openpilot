from types import SimpleNamespace

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.stop_ahead_warning import A_WARN, LEAD_DIST, MIN_SPEED, T_HOLD, T_START, StopAheadWarning


def car_state(v=13.9, a_ego=0.0, brake=False, gas=False):
  return SimpleNamespace(vEgo=v, aEgo=a_ego, brakePressed=brake, gasPressed=gas)


def model(a=-1.5):
  return SimpleNamespace(action=SimpleNamespace(desiredAcceleration=a))


def lead(present=False, d=100.0):
  return SimpleNamespace(present=present, dRel=d)


def run(w, cs, m, ld, seconds=1.0, active=True):
  out = False
  for _ in range(round(seconds / DT_CTRL)):
    out = w.update(active, cs, m, ld)
  return out


class TestStopAheadWarning:
  def test_stop_ahead(self):
    assert run(StopAheadWarning(), car_state(), model(), lead())

  def test_mild_braking_is_ignored(self):
    assert not run(StopAheadWarning(), car_state(), model(A_WARN + 0.2), lead())

  def test_not_behind_a_lead(self):
    # a car ahead: the stock ACC follows it (and the stock radar warnings cover a missed one)
    assert not run(StopAheadWarning(), car_state(), model(), lead(True, LEAD_DIST - 5))
    assert run(StopAheadWarning(), car_state(), model(), lead(True, LEAD_DIST + 5))

  def test_not_slow_or_already_slowing(self):
    assert not run(StopAheadWarning(), car_state(v=MIN_SPEED - 0.5), model(), lead())
    assert not run(StopAheadWarning(), car_state(a_ego=-1.2), model(), lead())

  def test_not_with_pedals_or_not_engaged(self):
    assert not run(StopAheadWarning(), car_state(brake=True), model(), lead())
    assert not run(StopAheadWarning(), car_state(gas=True), model(), lead())
    assert not run(StopAheadWarning(), car_state(), model(), lead(), active=False)

  def test_debounce_and_hold(self):
    w = StopAheadWarning()
    assert not run(w, car_state(), model(), lead(), seconds=T_START / 2)
    assert run(w, car_state(), model(), lead(), seconds=T_START)
    assert run(w, car_state(), model(0.0), lead(), seconds=T_HOLD / 2)
    assert not run(w, car_state(), model(0.0), lead(), seconds=T_HOLD)

  def test_driver_brakes_ends_it(self):
    w = StopAheadWarning()
    assert run(w, car_state(), model(), lead())
    assert not w.update(True, car_state(brake=True), model(), lead())
