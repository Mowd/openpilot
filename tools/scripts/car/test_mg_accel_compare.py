import unittest
from dataclasses import replace
from types import SimpleNamespace

from tools.scripts.car.mg_accel_compare import Sample, match, measured, observations


class TestMGAccelCompare(unittest.TestCase):
  @staticmethod
  def message(t, src=128, pressure=bytes(6), brake=False):
    # Synthetic frames for the offline decoder, including the six-byte brake pressure message.
    frames = [(0xFB, bytes(8)), (0x251, bytes(8)), (0x23C, bytes.fromhex("0000028000000000")),
              (0xC9, bytes(8)), (0xAF, bytes(3) + bytes([0x80 if brake else 0]) + bytes(4)),
              (0x214, pressure), (0x194, bytes(3) + bytes([4]) + bytes(4))]
    can = [SimpleNamespace(address=addr, src=0, dat=data) for addr, data in frames]
    can.append(SimpleNamespace(address=0x242, src=src, dat=bytes.fromhex("85b8ff8fffd07f00")))
    return SimpleNamespace(which=lambda: "can", logMonoTime=t, can=can)

  def test_source_freshness_and_brake(self):
    stale = self.message(60_000_000)
    stale.can = stale.can[-1:]
    inputs = [self.message(0), stale, self.message(70_000_000, src=192), self.message(80_000_000, pressure=bytes(8)),
              self.message(90_000_000, brake=True), self.message(100_000_000, src=0)]
    first, *ignored = observations(inputs, "test", 128)
    self.assertAlmostEqual(first.request, 0.1)
    self.assertEqual(ignored, [None] * 4)

  def test_set_speed_and_bus_one_activity_expire(self):
    msg = self.message(0)
    msg.can[:0] = [SimpleNamespace(address=0x350, src=1, dat=bytes(8)),
                   SimpleNamespace(address=0x340, src=1, dat=bytes(8)),
                   SimpleNamespace(address=0x246, src=128, dat=(40 * 64).to_bytes(2, "big") + bytes(6))]
    fresh, stale = observations([msg, self.message(110_000_000)], "test", 128)
    self.assertEqual(fresh.set_kph, 40.)
    self.assertTrue(fresh.bus1_other and fresh.bus1_350)
    self.assertIsNone(stale.set_kph)
    self.assertFalse(stale.bus1_other or stale.bus1_350)

  def test_window_boundaries(self):
    samples = list(observations((self.message(i * 20_000_000) for i in range(51)), "test", 128))
    ramp = [replace(s, kph=s.kph + 3.6 * s.ns / 1e9) for s in samples]
    [(mid, accel)] = measured(ramp)
    self.assertEqual(mid.ns, 500_000_000)
    self.assertAlmostEqual(accel, 1.0)
    self.assertFalse(list(measured(ramp[:24] + [None] + ramp[25:])))
    self.assertFalse(list(measured(ramp[:22] + ramp[28:])))

  def test_exact_payload_nearest_speed_no_reuse(self):
    s = Sample("test", 0, bytes(8), 10., 13, 0, 0, False)
    ref = replace(s, segment="reference", fb=5, kph=10.1)
    others = [(replace(ref, kph=11.1), 0.1), (replace(ref, payload=bytes(7) + b"X"), 0.2)]
    pairs = list(match([*others, (ref, -0.2)], [(s, 0.0), (s, 0.1)]))
    self.assertEqual(pairs, [(ref, -0.2, s, 0.0)])
