#!/usr/bin/env python3
"""Match moving MG HS PHEV acceleration requests in local rlogs. Output one CSV row per matched sample.

Use --stock for factory ACC and --experimental for openpilot longitudinal. The speed change is measured
over a centered one-second window. Adjacent observations overlap and are not independent trials.
"""
import argparse
import csv
import sys
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from openpilot.tools.lib.logreader import LogReader

MAX_GAP = 50_000_000
# 0x214 arrives every ~50 ms (up to 63 ms in route 164), unlike the faster pedal switch.
MAX_AGE = {0x214: 75_000_000}
HALF_WINDOW = 500_000_000
SENSOR_LENGTHS = {0xFB: 8, 0x251: 8, 0x23C: 8, 0xC9: 8, 0xAF: 8, 0x214: 6, 0x194: 8}


@dataclass(frozen=True, slots=True)
class Sample:
  segment: str
  ns: int
  payload: bytes
  kph: float
  fb: int
  response: int
  failure: int
  bus1_350: bool
  bus1_other: bool = False
  set_kph: float | None = None

  @property
  def request(self) -> float:
    return ((int.from_bytes(self.payload[:2], 'big') & 0x7FF) - 1444) / 200


def observations(messages, segment: str, source: int):
  """Read RX or TX echoes only. A missing or invalid input interrupts the observation."""
  last = {}
  seen_350 = seen_other = hud_time = None
  set_kph = None
  for msg in messages:
    if msg.which() != "can":
      continue
    now = msg.logMonoTime
    for frame in msg.can:
      addr = frame.address
      if addr in SENSOR_LENGTHS and frame.src == 0:
        data = frame.dat
        if len(data) == SENSOR_LENGTHS[addr]:
          last[addr] = (now, data)
        else:
          last.pop(addr, None)
      elif addr == 0x350 and frame.src == 1 and len(frame.dat) == 8:
        seen_350 = now
      elif addr in (0x340, 0x380) and frame.src == 1:
        seen_other = now
      elif addr == 0x246 and frame.src == source and len(frame.dat) == 8:
        hud_time = now
        set_kph = (int.from_bytes(frame.dat[:2], "big") & 0x7FFF) / 64
      elif addr == 0x242 and frame.src in (source, 192):
        d = frame.dat
        if frame.src != source or len(d) != 8 or ((d[5] >> 3) & 7) != 2 or len(last) != len(SENSOR_LENGTHS) or \
           any(not 0 <= now - t <= MAX_AGE.get(key, MAX_GAP) for key, (t, _) in last.items()):
          yield None
          continue
        speed = int.from_bytes(last[0x23C][1][2:4], 'big') / 64
        gear = last[0x194][1][3] & 0x1F
        hcu, ecm, pressure = last[0xAF][1], last[0xC9][1], last[0x214][1]
        if not 5 < speed < 512 or not 4 <= gear <= 11 or hcu[0] or ecm[4] or hcu[3] & 0x80 or pressure[1] > 1:
          yield None
          continue
        scs = last[0x251][1]
        sample = Sample(segment, now, d, speed, last[0xFB][1][0], (scs[0] >> 3) & 7, scs[1] >> 6,
                        seen_350 is not None and 0 <= now - seen_350 <= 100_000_000,
                        seen_other is not None and 0 <= now - seen_other <= 100_000_000,
                        set_kph if hud_time is not None and 0 <= now - hud_time <= MAX_GAP else None)
        yield sample if sample.request > 0 else None


def measured(samples):
  """Require continuous positive requests with no pedal input, including both sides of the sample."""
  run: list[Sample] = []
  for sample in samples:
    if sample is None or (run and not 0 < sample.ns - run[-1].ns <= MAX_GAP):
      yield from measure_run(run)
      run.clear()
    if sample is not None:
      run.append(sample)
  yield from measure_run(run)


def measure_run(run: list[Sample]):
  times = [s.ns for s in run]
  for s in run:
    if s.ns - times[0] < HALF_WINDOW or times[-1] - s.ns < HALF_WINDOW:
      continue
    left = run[bisect_left(times, s.ns - HALF_WINDOW)]
    right = run[bisect_left(times, s.ns + HALF_WINDOW)]
    yield s, (right.kph - left.kph) / 3.6 * 1e9 / (right.ns - left.ns)


def match(stock, experimental):
  """Pair on the full eight bytes and speed within 1 km/h. Never select on the outcome or reuse a reference."""
  by_payload = defaultdict(list)
  for sample, accel in stock:
    by_payload[sample.payload].append((sample, accel))
  for sample, accel in experimental:
    candidates = by_payload.get(sample.payload)
    if candidates:
      idx = min(range(len(candidates)), key=lambda i: abs(candidates[i][0].kph - sample.kph))
      if abs(candidates[idx][0].kph - sample.kph) <= 1:
        reference, ref_accel = candidates.pop(idx)
        yield reference, ref_accel, sample, accel


def load(paths: list[Path], source: int):
  for path in sorted(set(paths)):
    if not path.is_file() or 'qlog' in path.name:
      raise ValueError(f"Expected a local full rlog: {path}")
    yield from measured(observations(LogReader(str(path)), path.name, source))


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--stock', nargs='+', type=Path, required=True)
  parser.add_argument('--experimental', nargs='+', type=Path, required=True)
  args = parser.parse_args()
  writer = csv.writer(sys.stdout)
  fields = ('file', 'mono_ns', 'speed_kph', 'accel_mps2', 'fb_byte0', 'scs_response', 'scs_failure',
            'recent_bus1_350', 'recent_bus1_340_or_380', 'set_kph')
  writer.writerow(['request_mps2'] + [f'{mode}_{key}' for mode in ('stock', 'experimental') for key in fields])
  for ref, ref_accel, sample, accel in match(load(args.stock, 0), load(args.experimental, 128)):
    row = [sample.request]
    for s, a in ((ref, ref_accel), (sample, accel)):
      row.extend([s.segment, s.ns, s.kph, round(a, 4), f'0x{s.fb:02X}', s.response, s.failure, s.bus1_350, s.bus1_other, s.set_kph])
    writer.writerow(row)


if __name__ == '__main__':
  main()
