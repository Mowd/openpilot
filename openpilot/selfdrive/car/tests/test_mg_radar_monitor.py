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
