from __future__ import annotations

import ctypes
import socket
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SystemMetricsSnapshot:
    ping_ms: int | None
    cpu_percent: float | None
    ram_percent: float | None
    logs_size_bytes: int
    db_size_bytes: int


class SystemMetricsService:
    def __init__(self, *, base_dir: Path, logs_dir: Path, data_dir: Path) -> None:
        self.base_dir = base_dir
        self.logs_dir = logs_dir
        self.data_dir = data_dir
        self._last_cpu_times: tuple[int, int, int] | None = None

    def collect(self) -> SystemMetricsSnapshot:
        return SystemMetricsSnapshot(
            ping_ms=self._measure_ping_ms(),
            cpu_percent=self._measure_cpu_percent(),
            ram_percent=self._measure_ram_percent(),
            logs_size_bytes=self._total_logs_size_bytes(),
            db_size_bytes=self._total_db_size_bytes(),
        )

    def _measure_ping_ms(self) -> int | None:
        start = time.perf_counter()
        try:
            with socket.create_connection(("8.8.8.8", 53), timeout=0.8):
                pass
        except OSError:
            return None
        return max(1, int((time.perf_counter() - start) * 1000))

    def _measure_cpu_percent(self) -> float | None:
        current = self._get_system_times()
        if current is None:
            return None
        if self._last_cpu_times is None:
            self._last_cpu_times = current
            return None

        idle_delta = current[0] - self._last_cpu_times[0]
        kernel_delta = current[1] - self._last_cpu_times[1]
        user_delta = current[2] - self._last_cpu_times[2]
        self._last_cpu_times = current

        total_delta = kernel_delta + user_delta
        if total_delta <= 0:
            return None
        busy_delta = total_delta - idle_delta
        usage = (busy_delta / total_delta) * 100.0
        return max(0.0, min(100.0, usage))

    def _measure_ram_percent(self) -> float | None:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        memory_status = MEMORYSTATUSEX()
        memory_status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        try:
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory_status)):
                return None
        except Exception:
            return None
        return float(memory_status.dwMemoryLoad)

    def _get_system_times(self) -> tuple[int, int, int] | None:
        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]

        idle = FILETIME()
        kernel = FILETIME()
        user = FILETIME()
        try:
            success = ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle),
                ctypes.byref(kernel),
                ctypes.byref(user),
            )
        except Exception:
            return None
        if not success:
            return None
        return (
            self._combine_filetime(idle),
            self._combine_filetime(kernel),
            self._combine_filetime(user),
        )

    @staticmethod
    def _combine_filetime(value) -> int:
        return (int(value.dwHighDateTime) << 32) | int(value.dwLowDateTime)

    def _total_logs_size_bytes(self) -> int:
        if not self.logs_dir.exists():
            return 0
        return sum(path.stat().st_size for path in self.logs_dir.glob("*.log") if path.is_file())

    def _total_db_size_bytes(self) -> int:
        if not self.data_dir.exists():
            return 0
        total = 0
        for pattern in ("*.db", "*.sqlite", "*.sqlite3"):
            for path in self.data_dir.glob(pattern):
                if path.is_file():
                    total += path.stat().st_size
        return total
