#!/usr/bin/env python3
"""Parked check: does the MG HS front radar answer UDS communication control?

Run in P with the car on. This sends one extended session and one CommunicationControl
request to the radar at 0x734 on bus 0, prints the raw response, then asks the radar to
enable RX/TX again. A positive response to 0x28 means the later openpilot longitudinal
path can try to silence it. A negative response means that path is not available yet.

Stock AEB stays off while the radar is silent. Power-cycle the car afterwards.

usage: python3 tools/scripts/car/radar_uds_check.py
"""
import sys
import time
from subprocess import CalledProcessError, check_output

from opendbc.car.structs import CarParams
from panda import Panda

RADAR_TX = 0x734
RADAR_RX = 0x73C
BUS = 0


def send_isotp(panda, payload):
  frame = bytes([len(payload)]) + payload
  frame = frame.ljust(8, b"\x00")
  panda.can_send(RADAR_TX, frame, BUS)


def recv_radar(panda, timeout=1.0):
  deadline = time.monotonic() + timeout
  while time.monotonic() < deadline:
    for addr, dat, bus in panda.can_recv():
      if addr == RADAR_RX and bus == BUS:
        return bytes(dat)
    time.sleep(0.01)
  return None


def request(panda, payload, label):
  panda.can_recv()
  send_isotp(panda, payload)
  resp = recv_radar(panda)
  print(f"{label}: tx {payload.hex()} rx {None if resp is None else resp.hex()}")
  return resp


def main():
  try:
    check_output(["pidof", "pandad"])
    print("pandad is running, please kill openpilot before running this script! (aborted)")
    sys.exit(1)
  except CalledProcessError as e:
    if e.returncode != 1:
      raise

  panda = Panda()
  panda.set_safety_mode(CarParams.SafetyModel.elm327)
  print("radar UDS check on 0x734/0x73c bus 0")
  request(panda, b"\x10\x03", "extended session")
  resp = request(panda, b"\x28\x03\x01", "communication control disable rx/tx")
  if resp is None:
    print("no response: radar did not answer 0x28")
  elif resp[1] == 0x7F:
    print(f"negative response, NRC 0x{resp[3]:02x}")
  elif resp[1] == 0x68:
    print("positive response: radar accepted 0x28")
  else:
    print("unexpected response")
  request(panda, b"\x28\x00\x01", "communication control enable rx/tx")
  print("done. power-cycle the car before driving if the radar stayed silent")


if __name__ == "__main__":
  main()
