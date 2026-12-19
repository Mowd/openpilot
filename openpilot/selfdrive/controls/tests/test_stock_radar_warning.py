from types import SimpleNamespace

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.stock_radar_warning import LOST_T_START, T_HOLD, T_START, V_LEAD_WINDOW, StockRadarWarning, \
                                                                    needs_braking


def car_state(v=10.8, radar_lead=False, accel_request=0.0, cruise=True, brake=False, valid=True, a_ego=0.0, gas=False):
  return SimpleNamespace(stockRadarValid=valid, stockRadarLead=radar_lead, stockAccelRequest=accel_request, vEgo=v,
                         aEgo=a_ego, brakePressed=brake, gasPressed=gas, cruiseState=SimpleNamespace(enabled=cruise))


def lead(d=38.0, v=2.8, present=True):
  return SimpleNamespace(present=present, dRel=d, vLead=v)


def run_both(w, cs, ld, seconds=0.5):
  out = (False, False)
  for _ in range(round(seconds / DT_CTRL)):
    out = w.update(cs, ld)
  return out


def run(w, cs, ld, seconds=0.5):
  """the "BRAKE!" warning"""
  return run_both(w, cs, ld, seconds)[0]


def lost(w, cs, ld, seconds=1.0):
  """the "radar lost the car ahead" prompt"""
  return run_both(w, cs, ld, seconds)[1]


class TestStockRadarWarning:
  def test_route_23(self):
    # HS route 23: 39 km/h, a car slowing to 10 km/h 38 m ahead, the radar doesn't track it, the ACC isn't braking
    assert run(StockRadarWarning(), car_state(), lead())

  def test_not_when_the_radar_sees_it(self):
    assert not run(StockRadarWarning(), car_state(radar_lead=True), lead())

  def test_route_53_acc_letting_go(self):
    # HS route 53: the lead changed lanes, a car at ~1 km/h 41 m ahead at 32 km/h; the radar's lead flag went 0 and
    # the ACC was letting go of the braking it did for the car that left (-1.4 -> -0.7 m/s^2): that braking doesn't count
    assert run(StockRadarWarning(), car_state(v=31.7 / 3.6, accel_request=-0.68), lead(d=41.3, v=0.7 / 3.6))
    # MG ZS: no ACC request (NaN), its measured deceleration doesn't count either
    nan = float('nan')
    assert run(StockRadarWarning(), car_state(accel_request=nan, a_ego=-2.0), lead())

  def test_route_bf_low_speed(self):
    # HS route bf: ~6.5 km/h in a queue, the lead almost stopped 4.7 m ahead, the radar dropped it and the ACC let go
    # of its braking to accelerate again
    assert run(StockRadarWarning(), car_state(v=6.5 / 3.6, accel_request=-0.26), lead(d=4.7, v=0.9 / 3.6))
    # but not once nearly stopped
    assert not run(StockRadarWarning(), car_state(v=0.5, accel_request=0.3), lead(d=3.0, v=0.0))

  def test_not_far_away_or_not_closing(self):
    assert not needs_braking(10.8, 80.0, 2.8)  # 10 s away
    assert not needs_braking(10.8, 20.0, 10.5)  # following at the same speed
    assert not needs_braking(10.8, 15.0, 12.0)  # pulling away
    assert not needs_braking(10.8, 9.0, 8.8)  # closing in within 4.5 s, but easing off a little is enough

  def test_not_without_a_lead_or_cruise(self):
    assert not run(StockRadarWarning(), car_state(), lead(present=False))
    assert not run(StockRadarWarning(), car_state(cruise=False), lead())
    assert not run(StockRadarWarning(), car_state(valid=False), lead())  # other cars

  def test_stops_when_the_driver_brakes(self):
    w = StockRadarWarning()
    assert run(w, car_state(), lead())
    assert not any(w.update(car_state(brake=True), lead()))

  def test_not_while_the_driver_is_on_the_gas(self):
    # HS routes e3 and 10e: the driver accelerating through a turn with a car close ahead
    assert not run(StockRadarWarning(), car_state(gas=True), lead())
    assert not lost(StockRadarWarning(), car_state(v=7.0, accel_request=1.0, gas=True), lead(d=8.0, v=7.0))
    w = StockRadarWarning()
    assert run(w, car_state(), lead())
    assert not any(w.update(car_state(gas=True), lead()))

  def test_debounce_and_hold(self):
    w = StockRadarWarning()
    # a single frame doesn't warn
    assert not run(w, car_state(), lead(), seconds=T_START / 2)
    assert run(w, car_state(), lead(), seconds=T_START)
    # once it ends: keeps warning a moment, then stops
    assert run(w, car_state(radar_lead=True), lead(), seconds=T_HOLD / 2)
    assert not run(w, car_state(radar_lead=True), lead(), seconds=T_HOLD)

  def test_lost_motorcycle(self):
    # HS route 26: a motorcycle ~25-35 m ahead at the same ~30 km/h, the radar lost it in a turn and the ACC
    # accelerated at +1 m/s^2: not closing in yet (no "BRAKE!"), but be ready
    w = StockRadarWarning()
    cs, ld = car_state(v=8.1, accel_request=0.8), lead(d=30.0, v=8.1)
    assert lost(w, cs, ld)
    assert not run(StockRadarWarning(), cs, ld)

  def test_lost_needs_the_acc_to_accelerate(self):
    assert not lost(StockRadarWarning(), car_state(v=8.1, accel_request=0.1), lead(d=30.0, v=8.1))
    # MG ZS: measured acceleration
    nan = float('nan')
    assert lost(StockRadarWarning(), car_state(v=8.1, accel_request=nan, a_ego=0.8), lead(d=30.0, v=8.1))

  def test_lost_not_far_tracked_or_pulling_away(self):
    assert not lost(StockRadarWarning(), car_state(v=8.1, accel_request=0.8), lead(d=60.0, v=8.1))  # 7 s gap
    # HS route 2a: a lead ~65-70 m ahead at the same ~57 km/h, dropped by the radar for a moment: not worth a prompt
    assert not lost(StockRadarWarning(), car_state(v=15.8, accel_request=0.7), lead(d=68.0, v=15.8))
    assert not lost(StockRadarWarning(), car_state(v=8.1, accel_request=0.8, radar_lead=True), lead(d=30.0, v=8.1))
    assert not lost(StockRadarWarning(), car_state(v=8.1, accel_request=0.8), lead(d=30.0, v=11.0))

  def test_lost_debounce(self):
    w = StockRadarWarning()
    cs, ld = car_state(v=8.1, accel_request=0.8), lead(d=30.0, v=8.1)
    assert not lost(w, cs, ld, seconds=LOST_T_START / 2)
    assert lost(w, cs, ld, seconds=LOST_T_START)

  def test_brake_warning_wins(self):
    # closing in fast while the ACC still accelerates: only "BRAKE!"
    w = StockRadarWarning()
    assert run_both(w, car_state(v=10.8, accel_request=0.5), lead(d=20.0, v=2.8), seconds=1.0) == (True, False)

  def test_route_3e_noisy_lead_speed(self):
    # HS route 3e: 34 km/h, a car at ~4 km/h 36 m ahead, but the camera's speed for it jumps up to 32 km/h every few
    # frames, so the raw speed never says "closing in" for T_START; its lowest speed of the last second does
    w = StockRadarWarning()
    cs = car_state(v=34 / 3.6, accel_request=0.05)
    warned = False
    for i in range(round(1.0 / DT_CTRL)):
      warned |= w.update(cs, lead(d=36.0, v=(4 if i % 15 < 5 else 32) / 3.6))[0]
    assert warned

  def test_low_lead_speed_expires(self):
    # a slow reading only counts for V_LEAD_WINDOW: the same lead then measured at its real speed doesn't warn
    w = StockRadarWarning()
    cs = car_state(v=34 / 3.6, accel_request=0.05)
    w.update(cs, lead(d=60.0, v=4 / 3.6))
    assert not run(w, cs, lead(d=36.0, v=30 / 3.6), seconds=V_LEAD_WINDOW + T_START + T_HOLD)
    # and a frame without a lead forgets it
    w = StockRadarWarning()
    w.update(cs, lead(d=60.0, v=4 / 3.6))
    w.update(cs, lead(present=False))
    assert not run(w, cs, lead(d=36.0, v=30 / 3.6), seconds=T_START)
