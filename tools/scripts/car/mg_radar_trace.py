#!/usr/bin/env python3
"""Replay MG HS radar handover from local rlogs or read the recorded event from qlogs. Parked comparison requires segment 0 of an rlog."""

import argparse
import json
from pathlib import Path

from openpilot.selfdrive.car.mg_radar_monitor import MgRadarMonitor
from openpilot.tools.lib.logreader import LogReader


def trace(path: Path) -> dict:
  reports: list[dict] = []
  windows: list[dict] = []
  monitor = MgRadarMonitor(reports.append)
  window_status = "missing_route_start"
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
    if msg.which() == "sentinel" and msg.sentinel.type == "startOfRoute":
      # A later segment can begin in Park too. Only compare controller startup.
      monitor = MgRadarMonitor(reports.append, windows.append)
      window_status = "incomplete_window"
    if msg.which() != "can":
      continue
    monitor.update(msg.logMonoTime, ((f.address, f.dat, f.src) for f in msg.can))
    if reports:
      report = reports[0]
      report["offset_s"] = round((report["onset_ns"] - start) / 1e9, 4)
      if windows:
        report["stock_window"] = windows[0]
      return report
  if qlog:
    return {"event": None, "reason": "no recorded mg_ecm_0d event, need full rlog for parked comparison"}
  return {"observed_fb": monitor.last_fb is not None, "onset_ns": None,
          "stock_window": windows[0] if windows else {"status": window_status}}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("logs", type=Path, nargs="+")
  args = parser.parse_args()
  for path in args.logs:
    if not path.is_file():
      parser.error(f"expected a local log file: {path}")
    print(json.dumps({"file": path.name, **trace(path)}))
