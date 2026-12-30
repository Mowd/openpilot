#!/usr/bin/env python3
"""Replay MG HS radar handover from local rlogs or read the recorded event from qlogs. Each argument is an independent recording, ideally segment 0."""

import argparse
import json
from pathlib import Path

from openpilot.selfdrive.car.mg_radar_monitor import MgRadarMonitor
from openpilot.tools.lib.logreader import LogReader


def trace(path: Path) -> dict:
  reports: list[dict] = []
  monitor = MgRadarMonitor(reports.append)
  start = None
  qlog = 'qlog' in path.name
  for msg in LogReader(str(path)):
    if start is None:
      start = msg.logMonoTime
    if qlog:
      # Qlog CAN is sampled too slowly to calculate millisecond timing.
      if msg.which() == "errorLogMessage" and "mg_ecm_0d" in msg.errorLogMessage:
        try:
          event = json.loads(msg.errorLogMessage)["msg"]
        except (ValueError, TypeError, KeyError):
          continue
        if isinstance(event, dict) and event.get("event") == "mg_ecm_0d":
          return event
      continue
    if msg.which() != "can":
      continue
    monitor.update(msg.logMonoTime, ((f.address, f.dat, f.src) for f in msg.can))
    if reports:
      report = reports[0]
      report["offset_s"] = round((report["onset_ns"] - start) / 1e9, 4)
      return report
  if qlog:
    return {"event": None, "reason": "no recorded mg_ecm_0d event"}
  return {"observed_fb": monitor.last_fb is not None, "onset_ns": None}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("logs", type=Path, nargs="+")
  args = parser.parse_args()
  for path in args.logs:
    if not path.is_file():
      parser.error(f"expected a local log file: {path}")
    print(json.dumps({"file": path.name, **trace(path)}))
