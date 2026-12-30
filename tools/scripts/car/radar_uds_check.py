#!/usr/bin/env python3
"""Parked check: does silencing the MG HS front radar also stop 0x16C?

Run in P with the car on, after stopping openpilot. MG HS radar diagnostics answer on
the harness ADAS CAN, not through the OBD port, so this uses ELM327 with safety param 1.

Route 166 stopped 0x242 after 0x28, while bus 0 kept receiving a frozen 0x16C.
openpilot must not transmit 0x16C while that stock frame is still present.
This script counts both IDs, tries the current silence command, and if 0x16C remains
tries communication type 0x03 and radar subnet commands 1 through 14. Route 16b
rejected programming session with 7F 10 83 while the car was READY. The script
restores communication before exit.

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
RADAR_FRAME = 0x242
POWER_FRAME = 0x16C
BUS = 0


def send_isotp(panda, payload):
  frame = bytes([len(payload)]) + payload
  frame = frame.ljust(8, b"\x00")
  panda.can_send(RADAR_TX, frame, BUS)


def recv_radar(panda, timeout=1.5):
  deadline = time.monotonic() + timeout
  while time.monotonic() < deadline:
    for addr, dat, bus in panda.can_recv():
      if addr == RADAR_RX and bus < 128:
        return bus, bytes(dat)
    time.sleep(0.01)
  return None


def request(panda, payload, label):
  panda.can_recv()
  send_isotp(panda, payload)
  resp = recv_radar(panda)
  if resp is None:
    print(f"{label}: tx {payload.hex()} rx None")
    return None
  bus, dat = resp
  print(f"{label}: tx {payload.hex()} rx bus {bus} {dat.hex()}")
  return dat


def count_frames(panda, timeout=1.0):
  radar = 0
  power = 0
  power_payloads = set()
  deadline = time.monotonic() + timeout
  while time.monotonic() < deadline:
    for addr, dat, bus in panda.can_recv():
      if bus != BUS:
        continue
      if addr == RADAR_FRAME:
        radar += 1
      elif addr == POWER_FRAME:
        power += 1
        power_payloads.add(bytes(dat).hex())
    time.sleep(0.01)
  return radar, power, power_payloads


def report_counts(label, panda):
  radar, power, payloads = count_frames(panda)
  print(f"{label}: 0x242 {radar}  0x16C {power}  0x16C payloads {len(payloads)}")
  if payloads:
    print(f"  0x16C sample {sorted(payloads)[0]}")
  return radar, power


def accepted(resp):
  return resp is not None and len(resp) > 1 and resp[1] == 0x68


def main():
  try:
    check_output(["pidof", "pandad"])
    print("pandad is running, please kill openpilot before running this script! (aborted)")
    sys.exit(1)
  except CalledProcessError as e:
    if e.returncode != 1:
      raise

  panda = Panda()
  # Param 1 keeps the harness buses. Param 0 multiplexes the OBD port, and this radar does not answer there.
  panda.set_safety_mode(CarParams.SafetyModel.elm327, 1)
  print("radar UDS check on 0x734/0x73c bus 0, elm327 param 1")
  radar, power = report_counts("before", panda)
  if radar == 0:
    print("no 0x242: radar is not talking on bus 0. Turn the car on and retry before judging UDS.")
  if power == 0:
    print("no 0x16C: the power frame is already absent before the silence command.")

  request(panda, b"\x10\x03", "extended session")
  resp = request(panda, b"\x28\x03\x01", "communication control disable rx/tx, normal messages")
  if resp is None:
    print("no response: radar did not answer 0x28")
  elif len(resp) > 3 and resp[1] == 0x7F:
    print(f"negative response, NRC 0x{resp[3]:02x}")
  elif accepted(resp):
    print("positive response: radar accepted 0x28 03 01")
  else:
    print("unexpected response")

  radar, power = report_counts("after 0x28 03 01", panda)
  if radar == 0 and power == 0:
    print("0x16C stopped with the radar. openpilot can send its own power frame after this silence.")
  elif power > 0:
    print("0x16C still present. Trying communication type 0x03.")
    request(panda, b"\x10\x03", "extended session again")
    resp = request(panda, b"\x28\x03\x03", "communication control disable rx/tx, normal and network management")
    if accepted(resp):
      print("positive response: radar accepted 0x28 03 03")
    elif resp is not None and len(resp) > 3 and resp[1] == 0x7F:
      print(f"negative response, NRC 0x{resp[3]:02x}")
    radar, power = report_counts("after 0x28 03 03", panda)
    if power == 0:
      print("0x16C stopped only after communication type 0x03.")
    else:
      print("0x16C still present. Trying radar subnet commands 1 through 14.")
      stopped = False
      for subnet in range(1, 15):
        request(panda, b"\x10\x03", f"extended session before subnet {subnet}")
        comm = bytes([0x28, 0x03, (subnet << 4) | 0x03])
        resp = request(panda, comm, f"communication control subnet {subnet}")
        if resp is not None and len(resp) > 3 and resp[1] == 0x7F:
          print(f"negative response, NRC 0x{resp[3]:02x}")
        radar, power = report_counts(f"after subnet {subnet}", panda)
        if radar == 0 and power == 0:
          print(f"0x16C stopped after subnet {subnet}.")
          stopped = True
          break
      if not stopped:
        print("0x16C still present. Do not transmit a second 0x16C.")
        request(panda, b"\x10\x03", "extended session after subnet commands")
        request(panda, b"\x28\x03\x03", "communication control after subnet commands")

  request(panda, b"\x28\x00\x03", "communication control enable rx/tx, normal and network management")
  request(panda, b"\x28\x00\x01", "communication control enable rx/tx")
  report_counts("after restore", panda)
  print("done. power-cycle the car before driving if the radar stayed silent")


if __name__ == "__main__":
  main()
