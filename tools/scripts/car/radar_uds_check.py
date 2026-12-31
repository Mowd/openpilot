#!/usr/bin/env python3
"""Parked check: with the car powered but not READY, does programming session stop 0x16C?

Run in P after stopping openpilot. MG HS radar diagnostics answer on the harness
ADAS CAN, not through the OBD port, so this uses ELM327 with safety param 1.

READY already rejected programming session with 7F 10 83. This script silences the
radar, and if stock 0x16C remains it asks for programming session 0x10 02. It prints
a plain result, then restores communication. Drive startup does not send 0x10 02.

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
    print(f"{label}: 送出 {payload.hex()}，雷達沒有回答")
    return None
  bus, dat = resp
  print(f"{label}: 送出 {payload.hex()}，雷達回覆 {dat.hex()}")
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
  print(f"{label}: 雷達 0x242 有 {radar} 筆，動力幀 0x16C 有 {power} 筆")
  if payloads:
    print(f"  0x16C 內容範例 {sorted(payloads)[0]}")
  return radar, power


def nrc(resp):
  if resp is not None and len(resp) > 3 and resp[1] == 0x7F:
    return resp[3]
  return None


def accepted(resp, positive):
  return resp is not None and len(resp) > len(positive) and resp[1:1 + len(positive)] == positive


def restore(panda):
  request(panda, b"\x10\x03", "回到延伸診斷")
  request(panda, b"\x28\x00\x03", "恢復雷達收送，含網路管理")
  request(panda, b"\x28\x00\x01", "恢復雷達收送")
  report_counts("恢復之後", panda)


def main():
  try:
    check_output(["pidof", "pandad"])
    print("openpilot 還在跑，這次檢查沒有開始。")
    print("請先執行：tmux kill-session -t comma")
    print("然後再執行：python3 /data/openpilot/tools/scripts/car/radar_uds_check.py")
    sys.exit(1)
  except CalledProcessError as e:
    if e.returncode != 1:
      raise

  print("開始停車檢查。這次不要開車。")
  print("請確認：排檔在 P，儀表有亮，儀表沒有 READY。")

  panda = Panda()
  # Param 1 keeps the harness buses. Param 0 multiplexes the OBD port, and this radar does not answer there.
  panda.set_safety_mode(CarParams.SafetyModel.elm327, 1)

  radar, power = report_counts("檢查前", panda)
  if radar == 0:
    print("結果：車上沒有雷達訊號。請確認車子有通電，而且 comma 接的是車上線束，不是只插充電線。")
    sys.exit(1)
  if power == 0:
    print("檢查前就沒有 0x16C。後面仍會繼續，但這次不能判斷程式工作階段有沒有停掉它。")

  request(panda, b"\x10\x03", "進入延伸診斷")
  resp = request(panda, b"\x28\x03\x01", "請雷達停止一般訊息")
  if not accepted(resp, b"\x68"):
    print("結果：雷達沒有接受靜音。把上面整段輸出貼回來。")
    restore(panda)
    sys.exit(1)

  radar, power = report_counts("靜音之後", panda)
  if radar > 0:
    print("結果：雷達訊息還在。把上面整段輸出貼回來。")
    restore(panda)
    sys.exit(1)

  if power > 0:
    print("0x16C 還在。接著再試一次含網路管理的靜音。")
    request(panda, b"\x10\x03", "再次進入延伸診斷")
    request(panda, b"\x28\x03\x03", "請雷達停止一般訊息和網路管理")
    radar, power = report_counts("第二次靜音之後", panda)

  if power == 0:
    print("結果：靜音之後 0x16C 已經停了。先不要開車，把上面整段輸出貼回來。")
    restore(panda)
    print("檢查結束。請把車子完全熄火，等 10 秒，再正常啟動。")
    return

  print("0x16C 還在。現在詢問雷達能不能進入程式工作階段。")
  resp = request(panda, b"\x10\x02", "程式工作階段")
  code = nrc(resp)
  if code == 0x83:
    print("結果：雷達拒絕了，原因是車輛還在可行駛狀態。")
    print("請把車子完全熄火。不要踩煞車，再按一下啟動鍵，讓儀表亮起來但不要出現 READY。")
    print("然後重新執行這支腳本。")
    restore(panda)
    sys.exit(2)
  if not accepted(resp, b"\x50\x02"):
    if resp is None:
      print("結果：程式工作階段沒有得到回答。把上面整段輸出貼回來。")
    elif code is not None:
      print(f"結果：程式工作階段被拒絕，原因代碼是 0x{code:02x}。把上面整段輸出貼回來。")
    else:
      print("結果：程式工作階段回了預期以外的內容。把上面整段輸出貼回來。")
    restore(panda)
    sys.exit(1)

  radar, power = report_counts("程式工作階段之後", panda)
  if power == 0:
    print("結果：程式工作階段接受了，0x16C 也停了。先不要開車，把上面整段輸出貼回來。")
  else:
    print("結果：程式工作階段接受了，但 0x16C 還在。先不要開車，把上面整段輸出貼回來。")

  restore(panda)
  print("檢查結束。請把車子完全熄火，等 10 秒，再正常啟動。")
  print("若儀表一直顯示自動緊急煞車失效，再熄火一次。")


if __name__ == "__main__":
  main()
