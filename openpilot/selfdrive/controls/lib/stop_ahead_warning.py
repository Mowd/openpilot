"""
Fork feature (MG HS/ZS): prompt the driver when openpilot's model wants to stop ahead (red light, stop line) and
there is no car ahead to follow, on cars where the stock ACC controls the speed.

With openpilot controlling the speed, the model's wanted acceleration (modelV2.action.desiredAcceleration) stops the
car at red lights. Here the stock ACC keeps its set speed when there is no car ahead, so this only tells the driver.
Lowering the set speed instead (as for curves and slower leads) doesn't help enough: the model starts braking for a
light late and hard (-1.3 to -2.4 m/s^2) and the stock ACC only slows -0.3 to -0.6 m/s^2 per set speed step.

Replay on MG HS qlogs (11/21-12/19, 9.2 h above 20 km/h, 103 routes): the driver brakes for lights before the model
asks in almost every case, so this rarely prompts. At A_WARN (-1.1 m/s^2): 7 times, all while not engaged; 3 at a
stop (2 ahead of the driver's brake, by 0.9 and 3.0 s), 1 slowed down a lot, 3 didn't (~0.3/h); none in the 4 h engaged.
"""
from openpilot.selfdrive.controls.lib.stock_radar_warning import Debounce

A_WARN = -1.1  # m/s^2, the model wants at least this much braking
MIN_SPEED = 20 / 3.6  # m/s
LEAD_DIST = 60.0  # m, a closer lead is followed by the stock ACC (and its own warnings): not a stop ahead
A_EGO_MAX = -0.8  # m/s^2, not when the car is already slowing down this much
T_START = 0.5  # s
T_HOLD = 2.0  # s


class StopAheadWarning:
  def __init__(self):
    self.debounce = Debounce(T_START, T_HOLD)

  def update(self, active: bool, CS, model, lead) -> bool:
    """Every control frame (100 Hz): prompt that the model wants to stop ahead."""
    if not active or CS.brakePressed or CS.gasPressed:
      self.debounce.reset()
      return False
    no_lead = not lead.present or lead.dRel > LEAD_DIST
    stop_ahead = (no_lead and CS.vEgo > MIN_SPEED and CS.aEgo > A_EGO_MAX and
                  model.action.desiredAcceleration <= A_WARN)
    return self.debounce.update(stop_ahead)

