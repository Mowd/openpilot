import unittest

from openpilot.selfdrive.car.mg_radar_monitor import MgRadarMonitor


def frame(addr, value=0, src=0):
  return addr, bytes([value]) + bytes(7), src


class TestMgRadarMonitor(unittest.TestCase):
  def setUp(self):
    self.reports = []
    self.monitor = MgRadarMonitor(self.reports.append)

  def send(self, ms, *frames):
    self.monitor.update(ms * 1_000_000, frames)

  def test_handover(self):
    self.send(0, frame(0xFB, 0x11), frame(0x242), frame(0x244), frame(0x246), frame(0x350, src=1))
    self.send(20, frame(0x242, src=192))
    for ms in range(40, 270, 20):
      self.send(ms, frame(0x242, src=128), frame(0xFB, 0x11))
    self.send(270, frame(0xFB, 0x0D))
    self.send(280, frame(0x242, src=128), frame(0xFB, 0x0D))
    self.assertFalse(self.reports)
    self.send(290, frame(0xFB, 0x0D))
    self.send(310, frame(0xFB, 0x01))
    self.assertEqual(len(self.reports), 1)
    event = self.reports[0]
    self.assertEqual(event["onset_ns"], 270_000_000)
    self.assertEqual(event["previous_byte"], 0x11)
    self.assertEqual(event["age_ms"], {"rx242": 270, "rx244": 270, "rx246": 270, "rx350_bus1": 270, "echo242": 10, "rejected242": 250})
    self.assertEqual(event["first_echo_age_ms"], 230)
    self.assertEqual(event["echo_count"], 12)
    self.assertEqual(event["max_242_gap_ms"], 40)

  def test_only_full_bus_zero_samples(self):
    for t in range(0, 200, 10):
      self.send(t, frame(0xFB, 0x0D, 2), frame(0xFB, 0x0D, 128), (0xFB, b"\x0d", 0), frame(0xFB, 0x05))
    self.assertFalse(self.reports)

  def test_transients_and_sparse_samples(self):
    for t in (0, 10, 100, 200, 300, 310):
      self.send(t, frame(0xFB, 0x0D))
    for t, value in enumerate((0x01, 0x05, 0x09, 0x11, 0x0D, 0x09)):
      self.send(320 + t * 10, frame(0xFB, value))
    self.assertFalse(self.reports)

  def test_partial_trace_and_duplicates(self):
    self.send(100, *[frame(0xFB, 0x0D)] * 3)
    self.assertFalse(self.reports)
    self.send(110, frame(0xFB, 0x0D))
    self.assertFalse(self.reports)
    self.send(120, frame(0xFB, 0x0D))
    event = self.reports[0]
    self.assertIsNone(event["previous_byte"])
    self.assertIsNone(event["first_echo_age_ms"])
    self.assertEqual(event["age_ms"], {})

  def test_latest_stock_frame_restarts_echo_window(self):
    self.send(0, frame(0x242, src=128))
    self.send(40, frame(0x242, 0xCD))
    self.send(60, frame(0x242, 0x95, src=128))
    for t in (80, 90, 100):
      self.send(t, frame(0xFB, 0x0D))
    self.assertEqual(self.reports[0]["last_rx_counter"], 9)
    self.assertEqual(self.reports[0]["first_echo_counter"], 2)
    self.assertEqual(self.reports[0]["echo_count"], 1)
    self.assertEqual(self.reports[0]["max_242_gap_ms"], 20)


class TestParkedComparison(unittest.TestCase):
  def replay(self, *, start=True, gear=1, speed=0, fb=0x11, bus=1, gap=None, stride=10, before_start=()):
    self.events = []
    self.windows = []
    self.monitor = MgRadarMonitor(self.events.append, self.windows.append)
    self.monitor.update(0, before_start)
    if start:
      self.monitor.update(0, [frame(0x1FD, src=128)])
    for ms in range(0, 5000, stride):
      frames = [frame(0xFB, fb), frame(0x242), frame(0x244), frame(0x246),
                (0x194, bytes(3) + bytes([gear]) + bytes(4), 0), (0x23C, bytes(3) + bytes([speed]) + bytes(4), 0)]
      if gap is None or ms not in gap:
        frames.append(frame(0x350, src=bus))
      self.monitor.update(ms * 1_000_000, iter(frames))
    self.monitor.update(5_000_000_000, [])
    self.monitor.update(6_000_000_000, [])

  def test_one_summary_then_late_onset(self):
    self.replay(before_start=[(0x734, b"\x03\x22" + bytes(6), 128)])
    self.assertEqual(len(self.windows), 1)
    self.assertEqual(self.windows[0]["status"], "matches_route_140")
    self.assertEqual(self.windows[0]["fb_bytes"], [0x11])
    self.assertEqual(self.windows[0]["counts"]["bus0_0fb"], 500)
    for ms in (6010, 6020, 6030):
      self.monitor.update(ms * 1_000_000, [frame(0xFB, 0x0D)])
    self.assertEqual(self.events[0]["onset_ns"], 6_010_000_000)

  def test_rejected_steering_is_not_startup(self):
    self.replay(start=False, before_start=[frame(0x1FD, src=192)])
    self.assertFalse(self.windows)

  def test_gap_wrong_bus_and_low_rate(self):
    for kwargs in ({"gap": range(150)}, {"gap": range(500, 700)}, {"gap": range(4800, 5000)}, {"bus": 0}, {"stride": 20}):
      with self.subTest(**kwargs):
        self.replay(**kwargs)
        self.assertEqual(self.windows[0]["status"], "insufficient_data")

  def test_gear_speed_and_fb(self):
    for kwargs, status in (({"gear": 4}, "not_parked"), ({"gear": 0x11}, "not_parked"), ({"speed": 1}, "not_parked"),
                           ({"fb": 5}, "different_fb")):
      with self.subTest(**kwargs):
        self.replay(**kwargs)
        self.assertEqual(self.windows[0]["status"], status)

  def test_radar_tx_before_startup_invalidates_window(self):
    for tx in (frame(0x242, src=192), frame(0x244, src=128), frame(0x246, src=128), (0x734, b"\x03\x28" + bytes(6), 128)):
      with self.subTest(tx=tx):
        self.replay(before_start=[tx])
        self.assertEqual(self.windows[0]["status"], "unexpected_radar_tx")

  def test_sustained_onset_takes_precedence(self):
    self.replay(fb=0x0D)
    self.assertFalse(self.windows)
    self.assertEqual(self.events[0]["onset_ns"], 0)
