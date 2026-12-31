"""Passive MG HS PHEV handover diagnostics. Never interpret an echo as ECU acceptance."""

from collections.abc import Callable, Iterable

# Raw byte 0, not the single ACCStsHSC2 bit. No verified enum for 0x0D.
ECM = 0xFB
ACC = 0x242
TX_ECHO = 128
TX_REJECTED = 192
TRACKED = {(0, ACC): "rx242", (0, 0x244): "rx244", (0, 0x246): "rx246", (1, 0x350): "rx350_bus1",
           (0, 0x251): "rx251", (TX_ECHO, ACC): "echo242", (TX_REJECTED, ACC): "rejected242"}

# Route 140 after controller startup, Hz. Only original RX on the indicated bus counts.
STOCK_HZ = {(0, ECM): 100, (0, ACC): 50, (0, 0x244): 50, (0, 0x246): 50,
            (1, 0x350): 25, (0, 0x194): 40, (0, 0x23C): 50}
WINDOW_S = 5


class StockRadarWindow:
  """Compare a single parked startup window with route 140. Never feeds control decisions."""

  def __init__(self):
    self.start: int | None = None
    self.counts = dict.fromkeys(STOCK_HZ, 0)
    self.last: dict[tuple[int, int], int] = {}
    self.max_gap = dict.fromkeys(STOCK_HZ, 0)
    self.fb_bytes: set[int] = set()
    self.parked = True
    self.radar_tx = False
    self.ordered = True

  def observe(self, now: int, addr: int, data: bytes, src: int) -> None:
    if src in (TX_ECHO, TX_REJECTED):
      # Firmware queries also use 0x734. Only count communication control, or a radar frame.
      if addr in (ACC, 0x244, 0x246) or (addr == 0x734 and data[1] == 0x28):
        self.radar_tx = True
      # The first steering TX echo marks the end of initialization, even while disengaged.
      if self.start is None and src == TX_ECHO and addr == 0x1FD:
        self.start = now
      return

    key = (src, addr)
    if self.start is None or key not in STOCK_HZ:
      return
    prev = self.last.get(key, self.start)
    if now < prev:
      self.ordered = False
      return
    if self.last.get(key) != now:
      self.counts[key] += 1
    self.max_gap[key] = max(self.max_gap[key], now - prev)
    self.last[key] = now
    if addr == ECM:
      self.fb_bytes.add(data[0])
    elif addr == 0x194:
      self.parked &= (data[3] & 0x1F) == 1  # valid shift lever in Park
    elif addr == 0x23C:
      self.parked &= data[2] == data[3] == 0  # valid zero speed

  def result(self, now: int) -> dict | None:
    if self.start is None or now < self.start + WINDOW_S * 1_000_000_000:
      return None
    end = self.start + WINDOW_S * 1_000_000_000
    counts, gaps = {}, {}
    complete = self.ordered
    for key, hz in STOCK_HZ.items():
      name = f"bus{key[0]}_{key[1]:03x}"
      gap = max(self.max_gap[key], end - self.last.get(key, self.start))
      counts[name] = self.counts[key]
      gaps[name] = round(gap / 1e6, 3)
      # Reject sparse captures and gaps including the start and end of the window.
      complete &= gap <= 100_000_000 and self.counts[key] >= hz * WINDOW_S * 0.8
    if self.radar_tx:
      status = "unexpected_radar_tx"
    elif not complete:
      status = "insufficient_data"
    elif not self.parked:
      status = "not_parked"
    elif self.fb_bytes != {0x11}:
      status = "different_fb"
    else:
      status = "matches_route_140"
    return {"status": status, "start_ns": self.start, "duration_s": WINDOW_S, "counts": counts,
            "max_gap_ms": gaps, "fb_bytes": sorted(self.fb_bytes)}


class MgRadarMonitor:
  """Capture the first sustained 0x0D in a drive, including frames consumed during CI.init."""

  def __init__(self, report: Callable[[dict], None], report_window: Callable[[dict], None] | None = None):
    self.report_window = report_window
    self.window = StockRadarWindow() if report_window is not None else None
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
    if self.window is not None and self.report_window is not None:
      if (result := self.window.result(now)) is not None:
        self.report_window(result)
        self.window = None  # Continue monitoring for a later sustained 0x0D.
    for addr, data, src in frames:
      if len(data) != 8:
        continue
      if self.window is not None:
        self.window.observe(now, addr, data, src)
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
