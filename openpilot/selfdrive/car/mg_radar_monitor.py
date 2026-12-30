"""Passive MG HS PHEV handover diagnostics. Never interpret an echo as ECU acceptance."""

from collections.abc import Callable, Iterable

# Raw byte 0, not the single ACCStsHSC2 bit. No verified enum for 0x0D.
ECM = 0xFB
ACC = 0x242
TX_ECHO = 128
TX_REJECTED = 192
TRACKED = {(0, ACC): "rx242", (0, 0x244): "rx244", (0, 0x246): "rx246", (1, 0x350): "rx350_bus1",
           (0, 0x251): "rx251", (TX_ECHO, ACC): "echo242", (TX_REJECTED, ACC): "rejected242"}


class MgRadarMonitor:
  """Capture the first sustained 0x0D in a drive, including frames consumed during CI.init."""

  def __init__(self, report: Callable[[dict], None]):
    self.report = report
    self.done = False
    self.last: dict[str, int] = {}
    self.first_echo: int | None = None
    self.echo_count = 0
    self.stock_counter: int | None = None
    self.echo_counter: int | None = None
    self.max_gap = 0
    self.previous: int | None = None
    self.last_fb: int | None = None
    self.pending: dict = {}
    self.samples = 0

  def update(self, now: int, frames: Iterable[tuple[int, bytes, int]]) -> None:
    if self.done:
      return
    for addr, data, src in frames:
      if len(data) != 8:
        continue
      if addr == ECM and src == 0:
        if self.last_fb is not None and (now < self.last_fb or now - self.last_fb > 50_000_000):
          self.samples = 0
          self.previous = None
        if now == self.last_fb and self.samples and data[0] == 0x0D:
          continue
        self.last_fb = now
        if data[0] != 0x0D:
          self.samples = 0
          self.previous = data[0]
          continue
        if not self.samples:
          # Freeze the timestamps at onset, not when the third sample confirms it.
          self.pending = {
            "onset_ns": now, "previous_byte": self.previous,
            "age_ms": {k: round((now - ts) / 1e6, 3) for k, ts in self.last.items()},
            "first_echo_age_ms": None if self.first_echo is None else round((now - self.first_echo) / 1e6, 3),
            "last_rx_counter": self.stock_counter, "first_echo_counter": self.echo_counter,
            "echo_count": self.echo_count, "max_242_gap_ms": round(self.max_gap / 1e6, 3) if self.echo_count else None,
          }
        self.samples += 1
        if self.samples >= 3:
          self.done = True
          self.report(self.pending)
          return
      elif (key := TRACKED.get((src, addr))) is not None:
        if key == "rx242":
          self.stock_counter = (data[0] >> 3) & 0xF
          self.echo_counter = None
          self.first_echo = None
          self.echo_count = self.max_gap = 0
        elif key == "echo242":
          if self.first_echo is None:
            self.first_echo = now
            self.echo_counter = (data[0] >> 3) & 0xF
          prev = self.last.get("echo242") if self.echo_count else self.last.get("rx242")
          if prev is not None:
            self.max_gap = max(self.max_gap, now - prev)
          self.echo_count += 1
        self.last[key] = now
