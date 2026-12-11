#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Лазарь v5.0 (Lazarus v5) — Тёмная тема + Умная сортировка + Кэш мессенджеров — Универсальная оффлайн-утилита восстановления
удалённых фото, видео (до 64 ГБ), документов и архивов с любых носителей:
USB-флешки, карты памяти, внешние и внутренние HDD/SSD, телефоны Android и резервные копии iPhone.

Полностью оффлайн: сетевые модули не импортируются и не используются.

Архитектура v3.0:
1. Единый список всех носителей с мгновенным тихим автоопределением флешек (0 миганий терминала).
2. Двухэтапный гибридный движок:
   - Этап 1: Нативный парсер таблицы NTFS ($MFT) — восстанавливает настоящие имена файлов,
     даты создания и даже огромные фрагментированные 4K-видео целиком по карте кластеров!
   - Этап 2: Глубокий потоковый поиск по сигнатурам (до 64 ГБ на видео) для 20+ форматов:
     MP4, MOV, AVI, MKV/WebM, 3GP, JPG, PNG, HEIC, WebP, GIF, CR2/DNG, PDF, DOCX/XLSX/PPTX,
     ZIP, 7Z, RAR, WAV, FLAC, MP3 — с полной проверкой целостности и без нарезки видео на кадры.
3. Умная дедупликация (никаких дублей между Этапом 1 и Этапом 2).
4. Контроль свободного места на диске назначения + пауза/продолжение + автовосстановление
   после случайного отключения кабеля с сохранением точной позиции.
5. Автоматическая раскладка по папкам (Фото/ГГГГ-ММ, Видео/ГГГГ-ММ, Документы, Архивы, Аудио)
   и итоговый отчёт.
"""

import gc
import io
import os
import re
import sys
import json
import time
import zlib
import struct
import shutil
import ctypes
import hashlib
import zipfile
import sqlite3
import datetime
import queue
import tempfile
import importlib
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# In PyInstaller --windowed builds on Windows, stdout/stderr are None;
# third-party libraries (comtypes/mtp) may write to them during init.
if sys.stdout is None:
    try:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    except Exception:
        pass
if sys.stderr is None:
    try:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    except Exception:
        pass

VERSION = "8.0.2"
OFFLINE_ONLY = True

SECTOR_SIZE = 512
READ_BLOCK_SIZE = 16 * 1024 * 1024         # 16 MB sequential scan window (max USB 3.0 / SSD throughput!)
STREAM_COPY_CHUNK = 4 * 1024 * 1024        # 4 MB streaming write chunk
MAX_PHOTO_SIZE = 80 * 1024 * 1024          # 80 MB
MAX_DOC_SIZE = 150 * 1024 * 1024           # 150 MB
MAX_AUDIO_SIZE = 200 * 1024 * 1024         # 200 MB
MAX_VIDEO_SIZE = 64 * 1024 * 1024 * 1024   # 64 GB per video!
MIN_FREE_SPACE_BYTES = 256 * 1024 * 1024   # Pause safely if destination has < 256 MB free
CHECKPOINT_INTERVAL_BYTES = 64 * 1024 * 1024
CHECKPOINT_FILENAME = ".lazarus_v8_checkpoint.json"
LEGACY_CHECKPOINT_FILENAMES = (
    ".lazarus_v8_checkpoint.json",
    ".lazarus_v5_checkpoint.json",
    ".vernifile_v5_checkpoint.json",
    ".vernifile_v4_checkpoint.json",
    ".vernifile_v3_checkpoint.json",
)

VALID_ISOBMFF_BOXES = {
    b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"meta",
    b"uuid", b"pdin", b"styp", b"sidx", b"moof", b"mfra", b"udta",
    b"pnot", b"pict", b"jp2h", b"jp2c", b"meco", b"ssix", b"prft",
}

VIDEO_BRANDS = {
    b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42",
    b"M4V ", b"M4A ", b"qt  ", b"3gp4", b"3gp5", b"3gp6", b"3g2a",
    b"avc1", b"MSNV", b"ndas", b"ndsc", b"ndsh", b"ndsm", b"ndsp",
    b"ndss", b"ndxc", b"ndxh", b"ndxm", b"ndxp", b"ndxs", b"f4v ",
    b"kddi", b"mmp4", b"XAVC", b"crx ",
}

HEIC_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"avif"}

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".heic", ".heif", ".webp", ".bmp", ".cr2", ".nef", ".dng", ".arw"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".3gp", ".webm", ".mts", ".m2ts"}
DOC_EXTS = {".pdf", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".odt", ".rtf", ".txt"}
ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg"}


# ==============================================================================
# Silent OS Helpers & Unified Device Discovery (Zero Console Flicker!)
# ==============================================================================

def run_hidden_subprocess(cmd, timeout=6):
    """Run an OS utility silently with zero console window flashing on Windows."""
    kwargs = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if sys.platform.startswith("win"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run(cmd, **kwargs)


def _win_keep_awake(enable: bool):
    """Prevent Windows sleep / idle USB power-down during long multi-hour phone or disk recoveries."""
    if not sys.platform.startswith("win"):
        return
    try:
        # ES_CONTINUOUS (0x80000000) | ES_SYSTEM_REQUIRED (0x00000001)
        flags = 0x80000001 if enable else 0x80000000
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def _win_soft_reset_wpd_device(mtp_name: str) -> bool:
    """
    Virtual USB replug for wedged Android/Huawei WPD MTP sessions on Windows.
    Requires Administrator privileges (Disable-PnpDevice / Enable-PnpDevice on WPD class).
    Returns True if at least one matching WPD device was cycled cleanly.
    """
    if not sys.platform.startswith("win") or not is_admin():
        return False
    safe_name = re.sub(r"[^A-Za-z0-9А-Яа-яЁё _\-\.]", "", str(mtp_name or "")).strip()[:40]
    ps_script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$devs = @(Get-PnpDevice -Class WPD -Status OK);"
        f"$q = '{safe_name}';"
        "if ($q) { $m = @($devs | Where-Object { $_.FriendlyName -like ('*' + $q + '*') }); if ($m.Count -gt 0) { $devs = $m } }"
        "if ($devs.Count -eq 0) { exit 2 }"
        "$cycled = 0;"
        "foreach ($d in $devs) {"
        "  Disable-PnpDevice -InstanceId $d.InstanceId -Confirm:$false | Out-Null;"
        "  Start-Sleep -Milliseconds 1800;"
        "  Enable-PnpDevice -InstanceId $d.InstanceId -Confirm:$false | Out-Null;"
        "  $cycled++;"
        "}"
        "if ($cycled -gt 0) { Write-Output ('RESET_OK:' + $cycled); exit 0 } else { exit 3 }"
    )
    try:
        res = run_hidden_subprocess(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            timeout=25,
        )
        return res.returncode == 0 and "RESET_OK:" in (res.stdout or "")
    except Exception:
        return False


class _WinHandleProc:
    """Thin wrapper around a Win32 process HANDLE returned by CreateProcessWithTokenW."""

    def __init__(self, h_proc):
        self._h = h_proc
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._k32.WaitForSingleObject.restype = ctypes.c_uint32
        self._k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._k32.TerminateProcess.restype = ctypes.c_int
        self._k32.CloseHandle.argtypes = [ctypes.c_void_p]
        self._k32.CloseHandle.restype = ctypes.c_int

    def poll(self):
        if not self._h:
            return 0
        res = self._k32.WaitForSingleObject(self._h, 0)
        return None if res == 0x00000102 else 0  # WAIT_TIMEOUT = 258

    def terminate(self):
        if self._h:
            try:
                self._k32.TerminateProcess(self._h, 1)
            except Exception:
                pass

    def close(self):
        if self._h:
            try:
                self._k32.CloseHandle(self._h)
            except Exception:
                pass
            self._h = None


def spawn_windows_mtp_powershell(ps_file: str, cfg_file: str):
    """
    Spawn hidden STA PowerShell for Windows MTP access.
    CRITICAL on Windows 11: when VerniFile is launched as Administrator (High IL),
    Shell.Application MTP CopyHere fails silently across the elevation boundary.
    Duplicating explorer.exe's Medium-IL token via CreateProcessWithTokenW runs the
    MTP helper at the exact same Medium Integrity Level as Windows Explorer!
    Falls back seamlessly to normal subprocess.Popen if not elevated or if unavailable.
    """
    cmd_args = [
        "powershell.exe", "-STA", "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-WindowStyle", "Hidden", "-File", ps_file, "-ConfigFile", cfg_file,
    ]
    is_admin = False
    try:
        is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        is_admin = False

    if is_admin:
        try:
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

            user32.GetShellWindow.argtypes = []
            user32.GetShellWindow.restype = wintypes.HWND
            user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowThreadProcessId.restype = wintypes.DWORD

            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
            advapi32.OpenProcessToken.restype = wintypes.BOOL
            advapi32.DuplicateTokenEx.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                ctypes.c_int, ctypes.c_int, ctypes.POINTER(wintypes.HANDLE),
            ]
            advapi32.DuplicateTokenEx.restype = wintypes.BOOL

            class STARTUPINFOW(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("lpReserved", wintypes.LPWSTR),
                    ("lpDesktop", wintypes.LPWSTR),
                    ("lpTitle", wintypes.LPWSTR),
                    ("dwX", wintypes.DWORD),
                    ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD),
                    ("dwYSize", wintypes.DWORD),
                    ("dwXCountChars", wintypes.DWORD),
                    ("dwYCountChars", wintypes.DWORD),
                    ("dwFillAttribute", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD),
                    ("wShowWindow", wintypes.WORD),
                    ("cbReserved2", wintypes.WORD),
                    ("lpReserved2", ctypes.c_void_p),
                    ("hStdInput", wintypes.HANDLE),
                    ("hStdOutput", wintypes.HANDLE),
                    ("hStdError", wintypes.HANDLE),
                ]

            class PROCESS_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("hProcess", wintypes.HANDLE),
                    ("hThread", wintypes.HANDLE),
                    ("dwProcessId", wintypes.DWORD),
                    ("dwThreadId", wintypes.DWORD),
                ]

            advapi32.CreateProcessWithTokenW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPWSTR,
                wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION),
            ]
            advapi32.CreateProcessWithTokenW.restype = wintypes.BOOL

            hwnd = user32.GetShellWindow()
            if hwnd:
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value:
                    h_proc = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
                    if h_proc:
                        try:
                            h_tok = wintypes.HANDLE()
                            if advapi32.OpenProcessToken(h_proc, 0x0002, ctypes.byref(h_tok)):  # TOKEN_DUPLICATE
                                try:
                                    h_dup = wintypes.HANDLE()
                                    access = 0x0001 | 0x0002 | 0x0008 | 0x0080 | 0x0100
                                    if advapi32.DuplicateTokenEx(h_tok, access, None, 2, 1, ctypes.byref(h_dup)):
                                        try:
                                            si = STARTUPINFOW()
                                            si.cb = ctypes.sizeof(STARTUPINFOW)
                                            si.dwFlags = 0x00000001  # STARTF_USESHOWWINDOW
                                            si.wShowWindow = 0       # SW_HIDE
                                            pi = PROCESS_INFORMATION()
                                            cmd_str = subprocess.list2cmdline(cmd_args)
                                            buf = ctypes.create_unicode_buffer(cmd_str)
                                            ok = advapi32.CreateProcessWithTokenW(
                                                h_dup, 0, None, buf, 0x08000000, None, None,
                                                ctypes.byref(si), ctypes.byref(pi),
                                            )
                                            if ok and pi.hProcess:
                                                if pi.hThread:
                                                    kernel32.CloseHandle(pi.hThread)
                                                return _WinHandleProc(pi.hProcess)
                                        finally:
                                            kernel32.CloseHandle(h_dup)
                                finally:
                                    kernel32.CloseHandle(h_tok)
                        finally:
                            kernel32.CloseHandle(h_proc)
        except Exception:
            pass

    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return subprocess.Popen(
        cmd_args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        startupinfo=si,
        creationflags=0x08000000,
    )


def format_size(num: int) -> str:
    if num < 1024:
        return f"{num} Б"
    if num < 1024 * 1024:
        return f"{num / 1024:.1f} КБ"
    if num < 1024 * 1024 * 1024:
        return f"{num / (1024 * 1024):.2f} МБ"
    if num < 1024 * 1024 * 1024 * 1024:
        return f"{num / (1024 * 1024 * 1024):.2f} ГБ"
    return f"{num / (1024 * 1024 * 1024 * 1024):.2f} ТБ"


def format_eta(seconds: float) -> str:
    if seconds <= 0 or seconds > 86400 * 7:
        return "расчёт..."
    sec = int(seconds)
    if sec < 60:
        return f"~{sec} сек"
    mins, rem = divmod(sec, 60)
    if mins < 60:
        return f"~{mins} мин {rem} сек"
    hrs, rem_m = divmod(mins, 60)
    return f"~{hrs} ч {rem_m} мин"


def get_windows_logical_bitmask() -> int:
    if not sys.platform.startswith("win"):
        return 0
    try:
        return int(ctypes.windll.kernel32.GetLogicalDrives())
    except Exception:
        return 0


def find_default_iphone_backup_dirs():
    candidates = []
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            candidates.append(os.path.join(appdata, "Apple Computer", "MobileSync", "Backup"))
        candidates.append(os.path.join(home, "Apple", "MobileSync", "Backup"))
    elif sys.platform == "darwin":
        candidates.append(os.path.join(home, "Library", "Application Support", "MobileSync", "Backup"))

    found = []
    for base in candidates:
        if os.path.isdir(base):
            try:
                for sub in os.listdir(base):
                    full = os.path.join(base, sub)
                    if os.path.isdir(full) and os.path.isfile(os.path.join(full, "Manifest.db")):
                        found.append(full)
            except OSError:
                pass
    return found


def find_huawei_hisuite_backup_dirs():
    """Detect local offline Huawei HiSuite backups (Windows/macOS)."""
    found = []
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, "Documents", "Hisuite", "backup"),
        os.path.join(home, "Documents", "HiSuite", "backup"),
        os.path.join(home, "OneDrive", "Documents", "Hisuite", "backup"),
        os.path.join(home, "OneDrive", "Документы", "Hisuite", "backup"),
    ]
    seen_paths = set()
    for base in candidates:
        if os.path.isdir(base):
            try:
                for sub in os.listdir(base):
                    full = os.path.join(base, sub)
                    if os.path.isdir(full) and full not in seen_paths:
                        seen_paths.add(full)
                        found.append(full)
            except OSError:
                pass
    return found


def _win_com_init():
    """Safely initialize COM on the current thread (STA-first to match comtypes/WPD)."""
    try:
        ole32 = ctypes.windll.ole32
        # Try STA (2) first to avoid RPC_E_CHANGED_MODE / apartment deadlocks with comtypes
        hr = ole32.CoInitializeEx(None, 2)
        if hr in (0, 1):  # S_OK or S_FALSE
            return True
        if hr == -2147417850:  # RPC_E_CHANGED_MODE — already initialized in another mode
            return False
        hr2 = ole32.CoInitializeEx(None, 0)
        return hr2 in (0, 1)
    except Exception:
        return False


def _win_com_uninit(should_uninit: bool):
    if not should_uninit:
        return
    # Never tear down COM on the main Tkinter thread
    if threading.current_thread() is threading.main_thread():
        return
    try:
        ctypes.windll.ole32.CoUninitialize()
    except Exception:
        pass


_WPD_LOAD_LOCK = threading.Lock()
_WPD_MOD_CACHED = False
_WPD_MOD_OBJ = None
_WPD_LOAD_ERROR = ""
_WPD_LAST_ERROR = ""


def _wpd_com_init() -> bool:
    if not sys.platform.startswith("win"):
        return False
    try:
        import comtypes
        comtypes.CoInitialize()
        return True
    except Exception:
        return _win_com_init()


def _wpd_com_uninit(should_uninit: bool):
    if not should_uninit:
        return
    if threading.current_thread() is threading.main_thread() and "--wpd-worker" not in sys.argv and "--check-wpd" not in sys.argv:
        return
    try:
        import comtypes
        comtypes.CoUninitialize()
        return
    except Exception:
        pass
    _win_com_uninit(should_uninit)


def _force_kill_process(proc):
    """Forcibly terminate a child worker process so the OS kernel immediately releases USB/WPD handles."""
    if proc is None:
        return
    try:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    if sys.platform.startswith("win"):
                        try:
                            subprocess.run(
                                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=3,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            )
                        except Exception:
                            pass
    except Exception:
        pass


def spawn_wpd_worker_process(cfg_file: str):
    """Spawn an isolated, hard-killable WPD worker subprocess (zero console window, clean MTA COM)."""
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--wpd-worker", cfg_file]
    else:
        cmd = [sys.executable, os.path.abspath(__file__), "--wpd-worker", cfg_file]
    kwargs = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform.startswith("win"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(cmd, **kwargs)


_WPD_RES_DEFAULT_CACHE = None
_WPD_RES_DEFAULT_CANDIDATES = None
_WPD_GETSTREAM_WINNER = None
_WPD_ISTREAM_READ_PROTO = None


def _fill_pkey_guid(pkey_obj, guid_str: str) -> bool:
    """Populate a COM _tagpropertykey.fmtid safely even when fmtid uses a module-local GUID struct."""
    try:
        from comtypes import GUID
        g = GUID(guid_str)
        try:
            pkey_obj.fmtid = g
            return True
        except Exception:
            if ctypes.sizeof(pkey_obj.fmtid) == ctypes.sizeof(g):
                ctypes.memmove(ctypes.byref(pkey_obj.fmtid), ctypes.byref(g), ctypes.sizeof(g))
                return True
    except Exception:
        pass
    try:
        import uuid
        u = uuid.UUID(guid_str)
        raw = u.bytes_le
        if ctypes.sizeof(pkey_obj.fmtid) == 16:
            buf = (ctypes.c_ubyte * 16)(*raw)
            ctypes.memmove(ctypes.byref(pkey_obj.fmtid), buf, 16)
            return True
    except Exception:
        pass
    return False


def _get_wpd_resource_default_candidates(win_access=None) -> list:
    """Build all valid WPD_RESOURCE_DEFAULT ({E81E79BE-34F0-41BF-B53F-F1A06AE87842}, pid=0) key structs."""
    global _WPD_RES_DEFAULT_CACHE, _WPD_RES_DEFAULT_CANDIDATES
    if _WPD_RES_DEFAULT_CANDIDATES:
        return _WPD_RES_DEFAULT_CANDIDATES

    cands = []
    if win_access is not None:
        for attr in ("WPD_RESOURCE_DEFAULT", "_WPD_RESOURCE_DEFAULT"):
            existing = getattr(win_access, attr, None)
            if existing is not None:
                cands.append(existing)

    for mod_name in ("comtypes.gen.PortableDeviceApiLib", "comtypes.gen.PortableDeviceTypesLib"):
        try:
            m = importlib.import_module(mod_name)
            pkey_cls = getattr(m, "_tagpropertykey", None)
            if pkey_cls is not None:
                key = pkey_cls()
                if _fill_pkey_guid(key, "{E81E79BE-34F0-41BF-B53F-F1A06AE87842}"):
                    key.pid = 0
                    cands.append(key)
        except Exception:
            pass

    if cands:
        _WPD_RES_DEFAULT_CANDIDATES = cands
        _WPD_RES_DEFAULT_CACHE = cands[0]
    return cands


def _get_wpd_resource_default(win_access=None):
    """Build or reuse WPD_RESOURCE_DEFAULT ({E81E79BE-34F0-41BF-B53F-F1A06AE87842}, pid=0)."""
    cands = _get_wpd_resource_default_candidates(win_access)
    return cands[0] if cands else None


def _get_istream_read_proto():
    """Return cached Windows ctypes.WINFUNCTYPE for ISequentialStream::Read (COM vtable slot #3)."""
    global _WPD_ISTREAM_READ_PROTO
    if _WPD_ISTREAM_READ_PROTO is not None:
        return _WPD_ISTREAM_READ_PROTO
    if not sys.platform.startswith("win") or not hasattr(ctypes, "WINFUNCTYPE"):
        return None
    _WPD_ISTREAM_READ_PROTO = ctypes.WINFUNCTYPE(
        ctypes.c_long,                  # HRESULT
        ctypes.c_void_p,                # this (IStream*)
        ctypes.c_void_p,                # void *pv
        ctypes.c_ulong,                 # ULONG cb
        ctypes.POINTER(ctypes.c_ulong), # ULONG *pcbRead
    )
    return _WPD_ISTREAM_READ_PROTO


def _find_wpd_content_iface(obj):
    """Find underlying IPortableDeviceContent COM interface (with .Transfer()) on a WPD device or item."""
    if obj is None:
        return None
    try:
        if callable(getattr(obj, "Transfer", None)):
            return obj
    except Exception:
        pass
    checked = set()
    queue_objs = [obj]
    for _depth in range(4):
        next_objs = []
        for cur in queue_objs:
            if cur is None or id(cur) in checked:
                continue
            checked.add(id(cur))
            candidates = []
            for attr in (
                "content", "_content", "pdc", "_pdc", "device_content", "_device_content",
                "dev", "_dev", "device", "_device", "parent", "_parent", "port_dev", "_port_dev",
                "portable_device", "_portable_device", "win_dev", "_win_dev",
            ):
                try:
                    v = getattr(cur, attr, None)
                    if v is not None:
                        candidates.append(v)
                except Exception:
                    pass
            try:
                for v in vars(cur).values():
                    if v is not None and not isinstance(v, (str, bytes, int, float, bool)):
                        candidates.append(v)
            except Exception:
                pass
            for sub in candidates:
                try:
                    if callable(getattr(sub, "Transfer", None)):
                        return sub
                except Exception:
                    pass
                try:
                    c_fn = getattr(sub, "Content", None)
                    if callable(c_fn):
                        c_obj = c_fn()
                        if callable(getattr(c_obj, "Transfer", None)):
                            return c_obj
                except Exception:
                    pass
                next_objs.append(sub)
        queue_objs = next_objs
    return None


def _find_wpd_object_id(item) -> str:
    """Extract the WPD object ID string (e.g. 'o1A2') from a PortableDeviceContent wrapper."""
    if item is None:
        return ""
    for attr in (
        "object_id", "_object_id", "content_id", "_content_id",
        "objectID", "_objectID", "obj_id", "_obj_id", "objectid", "_objectid", "id", "_id",
    ):
        try:
            val = getattr(item, attr, None)
            if isinstance(val, str) and val and "/" not in val and "\\" not in val:
                return val
        except Exception:
            pass
    try:
        for k, val in vars(item).items():
            kl = str(k).lower()
            if "id" in kl and not any(bad in kl for bad in ("parent", "device", "dev", "serial", "storage")):
                if isinstance(val, str) and val and "/" not in val and "\\" not in val:
                    return val
    except Exception:
        pass
    return ""


def _invoke_wpd_get_stream(resources, obj_id: str, key_cands: list):
    """Call IPortableDeviceResources::GetStream across comtypes marshaling variants, caching the winner."""
    global _WPD_GETSTREAM_WINNER

    def _try_call(k, mode_idx: int):
        opt_u = ctypes.c_ulong(0)
        if mode_idx == 0:
            res = resources.GetStream(obj_id, k, 0, ctypes.byref(opt_u))
        elif mode_idx == 1:
            res = resources.GetStream(obj_id, ctypes.byref(k), 0, ctypes.byref(opt_u))
        elif mode_idx == 2:
            res = resources.GetStream(obj_id, k, 0, opt_u)
        elif mode_idx == 3:
            res = resources.GetStream(obj_id, ctypes.byref(k), 0, opt_u)
        elif mode_idx == 4:
            res = resources.GetStream(obj_id, k, 0, 0)
        else:
            res = resources.GetStream(obj_id, ctypes.pointer(k), 0, ctypes.pointer(opt_u))
        return res, int(opt_u.value)

    if _WPD_GETSTREAM_WINNER is not None:
        ki, mi = _WPD_GETSTREAM_WINNER
        if ki < len(key_cands):
            try:
                return _try_call(key_cands[ki], mi), ""
            except Exception as exc:
                if not isinstance(exc, (ctypes.ArgumentError, TypeError)):
                    return (None, 0), f"GetStream: {type(exc).__name__}: {exc}"[:120]

    last_err = ""
    for ki, k in enumerate(key_cands):
        for mi in range(6):
            try:
                out = _try_call(k, mi)
                _WPD_GETSTREAM_WINNER = (ki, mi)
                return out, ""
            except Exception as exc:
                last_err = f"GetStream[k{ki}/m{mi}]: {type(exc).__name__}: {exc}"[:140]
                if not isinstance(exc, (ctypes.ArgumentError, TypeError)):
                    return (None, 0), last_err
    return (None, 0), last_err or "GetStream_failed"


def _wpd_fast_download_stream(
    content_iface,
    obj_id: str,
    dest_path: str,
    expected_size: int = 0,
    win_access=None,
    should_stop_fn=None,
) -> tuple:
    """
    Download a WPD file directly via IPortableDeviceResources::GetStream + raw C
    ISequentialStream::Read (COM vtable slot #3) into a reusable 256KB-1MB buffer.
    Bypasses comtypes RemoteRead Python-list marshaling (~100x faster, ~20-40 MB/s),
    streams directly to disk with live flushing, and enforces EOF + runaway-size guards.
    Returns (used_fast: bool, bytes_written: int, err: str).
    """
    read_proto = _get_istream_read_proto()
    key_cands = _get_wpd_resource_default_candidates(win_access)
    if read_proto is None or not key_cands or content_iface is None or not obj_id:
        return False, 0, "fast_unavailable"

    resources = None
    stream_obj = None
    total_written = 0
    try:
        resources = content_iface.Transfer()
        if resources is None:
            return False, 0, "transfer_none"

        (res, opt_from_ref), gs_err = _invoke_wpd_get_stream(resources, obj_id, key_cands)
        if res is None:
            return False, 0, gs_err

        opt_buf = opt_from_ref if opt_from_ref > 0 else 262144
        if isinstance(res, tuple):
            for elem in res:
                if isinstance(elem, int):
                    if elem > 0:
                        opt_buf = int(elem)
                elif isinstance(elem, ctypes.c_ulong):
                    if int(elem.value) > 0:
                        opt_buf = int(elem.value)
                elif elem is not None:
                    stream_obj = elem
        else:
            stream_obj = res

        if stream_obj is None:
            return False, 0, "stream_none"

        raw_ptr = ctypes.cast(stream_obj, ctypes.c_void_p)
        if not raw_ptr.value:
            return False, 0, "stream_null"

        vtable_ptr = ctypes.cast(raw_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        read_addr = vtable_ptr[3]  # ISequentialStream::Read
        if not read_addr:
            return False, 0, "vtable_read_null"

        read_fn = read_proto(read_addr)
        chunk_size = max(262144, min(1024 * 1024, opt_buf if opt_buf > 0 else 262144))
        buf = ctypes.create_string_buffer(chunk_size)
        buf_view = memoryview(buf)
        max_allowed = (
            max(expected_size + 8 * 1024 * 1024, int(expected_size * 1.35))
            if expected_size > 0
            else 0
        )

        since_flush = 0
        with open(dest_path, "wb", buffering=256 * 1024) as wf:
            while True:
                if should_stop_fn is not None and should_stop_fn():
                    break
                cb_read = ctypes.c_ulong(0)
                hr = read_fn(raw_ptr, buf, chunk_size, ctypes.byref(cb_read))
                if hr < 0:
                    return True, total_written, f"IStream::Read HRESULT=0x{hr & 0xFFFFFFFF:08X}"
                n = int(cb_read.value)
                if n == 0:
                    break
                if n > chunk_size:
                    n = chunk_size
                wf.write(buf_view[:n])
                total_written += n
                since_flush += n
                if since_flush >= 256 * 1024:
                    wf.flush()
                    since_flush = 0
                if max_allowed > 0 and total_written > max_allowed:
                    return True, total_written, f"runaway_stream:{total_written}"
                if hr == 1:  # S_FALSE = EOF reached cleanly
                    break
            wf.flush()

        return True, total_written, ""
    except Exception as exc:
        return (total_written > 0), total_written, f"{type(exc).__name__}: {exc}"[:140]
    finally:
        if stream_obj is not None:
            try:
                del stream_obj
            except Exception:
                pass
        if resources is not None:
            try:
                del resources
            except Exception:
                pass


def _load_win_wpd_module():
    """
    Load native Windows Portable Devices (WPD / PortableDeviceApi.dll) backend via mtp + comtypes.
    1) Fast path: import pre-bundled comtypes.gen.PortableDeviceApiLib / PortableDeviceTypesLib
       and mtp.win_access directly (zero disk writes inside PyInstaller --onefile!).
    2) Fallback path: generate wrappers into %TEMP%\\vernifile_wpd_gen when running from raw .py source.
    """
    global _WPD_MOD_CACHED, _WPD_MOD_OBJ, _WPD_LOAD_ERROR
    if not sys.platform.startswith("win"):
        return None
    if _WPD_MOD_CACHED:
        return _WPD_MOD_OBJ
    with _WPD_LOAD_LOCK:
        if _WPD_MOD_CACHED:
            return _WPD_MOD_OBJ

        err_msgs = []

        # Path 1: Pre-bundled comtypes.gen modules frozen into the .exe (fastest & cleanest)
        try:
            import comtypes  # noqa: F401
            import comtypes.client  # noqa: F401
            try:
                import comtypes.gen.PortableDeviceApiLib  # noqa: F401
                import comtypes.gen.PortableDeviceTypesLib  # noqa: F401
            except Exception:
                pass
            from mtp import win_access
            if callable(getattr(win_access, "get_portable_devices", None)):
                _WPD_MOD_OBJ = win_access
                _WPD_LOAD_ERROR = ""
                _WPD_MOD_CACHED = True
                return _WPD_MOD_OBJ
            err_msgs.append("mtp.win_access missing get_portable_devices")
        except Exception as exc1:
            err_msgs.append(f"prebundled: {type(exc1).__name__}: {exc1}")

        # Path 2: Runtime generation into a writable %TEMP% directory (for running from raw .py source)
        try:
            gen_dir = os.path.join(tempfile.gettempdir(), "lazarus_wpd_gen")
            os.makedirs(gen_dir, exist_ok=True)
            import comtypes
            import comtypes.client
            comtypes.client.gen_dir = gen_dir
            try:
                import comtypes.gen
                if hasattr(comtypes.gen, "__path__") and gen_dir not in comtypes.gen.__path__:
                    comtypes.gen.__path__.insert(0, gen_dir)
                spec = getattr(comtypes.gen, "__spec__", None)
                if spec is not None and getattr(spec, "submodule_search_locations", None) is not None:
                    if gen_dir not in spec.submodule_search_locations:
                        spec.submodule_search_locations.insert(0, gen_dir)
            except Exception:
                pass
            if gen_dir not in sys.path:
                sys.path.insert(0, gen_dir)
            importlib.invalidate_caches()
            co = _wpd_com_init()
            try:
                comtypes.client.GetModule("PortableDeviceApi.dll")
                comtypes.client.GetModule("PortableDeviceTypes.dll")
            finally:
                _wpd_com_uninit(co)
            importlib.invalidate_caches()
            if "mtp.win_access" in sys.modules:
                del sys.modules["mtp.win_access"]
            from mtp import win_access
            if callable(getattr(win_access, "get_portable_devices", None)):
                _WPD_MOD_OBJ = win_access
                _WPD_LOAD_ERROR = ""
            else:
                _WPD_MOD_OBJ = None
                err_msgs.append("runtime: mtp.win_access missing get_portable_devices")
        except Exception as exc2:
            _WPD_MOD_OBJ = None
            err_msgs.append(f"runtime: {type(exc2).__name__}: {exc2}")

        if _WPD_MOD_OBJ is None:
            _WPD_LOAD_ERROR = " | ".join(err_msgs)
        _WPD_MOD_CACHED = True
        return _WPD_MOD_OBJ



# ==============================================================================
# v4.0 Smart Semantic Media Classifier + Android/Telegram Cache Zone Helpers
# ==============================================================================

_MESSENGER_RULES = (
    ("Telegram", ("org.telegram", "challegram", "telegram", "/tg/", "\\tg\\")),
    ("WhatsApp", ("com.whatsapp", "whatsapp")),
    ("Viber", ("com.viber", "viber")),
    ("VK", ("com.vkontakte", "vkontakte", "/vk/", "\\vk\\")),
    ("Instagram", ("com.instagram", "instagram")),
    ("TikTok", ("com.zhiliaoapp", "tiktok", "musically")),
    ("Discord", ("com.discord", "discord")),
)

_MESSENGER_PKG_HINTS = (
    "telegram", "challegram", "whatsapp", "viber", "vkontakte",
    "instagram", "tiktok", "zhiliaoapp", "musically", "snapchat",
    "discord", "skype", "signal", "tam.tam", "odnoklassniki",
    "huawei.photos", "gallery", "camera", "miui.gallery",
    "sec.android.gallery", "google.android.apps.photos",
)

_JUNK_ANDROID_PKGS = (
    "com.google.android.gms", "com.google.android.gsf", "com.android.vending",
    "com.android.chrome", "com.huawei.hms", "com.huawei.hwid",
    "com.huawei.appmarket", "com.huawei.systemmanager", "com.huawei.powergenie",
    "com.huawei.android.launcher", "com.android.systemui", "com.android.providers",
    "com.yandex.browser", "org.mozilla", "com.microsoft.emmx",
)

_CAMERA_EXIF_MARKERS = (
    b"HUAWEI", b"Apple", b"SAMSUNG", b"Xiaomi", b"Redmi", b"POCO",
    b"Canon", b"Nikon", b"SONY", b"Google", b"HONOR", b"OnePlus",
    b"OPPO", b"vivo", b"realme", b"LEICA", b"FUJIFILM", b"GoPro",
    b"DJI", b"HMD Global", b"motorola", b"ASUS", b"Meizu", b"TECNO",
)


def _is_messenger_or_gallery_pkg(pkg_name: str) -> bool:
    low = (pkg_name or "").strip().lower()
    return any(h in low for h in _MESSENGER_PKG_HINTS)


def _is_junk_android_pkg(pkg_name: str) -> bool:
    low = (pkg_name or "").strip().lower()
    return any(low.startswith(j) for j in _JUNK_ANDROID_PKGS)


def _detect_messenger_source(rel_path: str, orig_name: str) -> str:
    path_low = (rel_path or "").replace("\\", "/").lower()
    name_low = (orig_name or "").lower()
    for app_name, keys in _MESSENGER_RULES:
        if any(k in path_low for k in keys):
            return app_name
    if re.search(r"^(img|vid|ptt|aud|stk)-\d{8}-wa\d+", name_low):
        return "WhatsApp"
    if re.search(r"^(photo|video|document|doc)_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}", name_low):
        return "Telegram"
    if name_low.startswith("tg_") or name_low.startswith("telegram_"):
        return "Telegram"
    if name_low.startswith("viber_image") or name_low.startswith("viber_video"):
        return "Viber"
    return ""


def _has_camera_exif(head: bytes) -> bool:
    if not head or len(head) < 32:
        return False
    scan_slice = head[:65536]
    if b"Exif\x00\x00" not in scan_slice:
        return False
    if any(m in scan_slice for m in _CAMERA_EXIF_MARKERS):
        return True
    for tag_le, tag_be in (
        (b"\x03\x90", b"\x90\x03"),
        (b"\x9a\x82", b"\x82\x9a"),
        (b"\x9d\x82", b"\x82\x9d"),
    ):
        if tag_le in scan_slice or tag_be in scan_slice:
            return True
    return False


def _is_screen_resolution_png(head: bytes) -> bool:
    if not head or len(head) < 24 or not head.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    try:
        w, h = struct.unpack(">II", head[16:24])
    except struct.error:
        return False
    if w <= 0 or h <= 0:
        return False
    short_side = min(w, h)
    long_side = max(w, h)
    if short_side < 720 or long_side < 1080:
        return False
    ratio = long_side / float(short_side)
    return 1.30 <= ratio <= 2.45


def classify_smart_v4(
    base_cat: str,
    orig_name: str = "",
    ext: str = "",
    rel_path: str = "",
    head: bytes = b"",
    date_sub: str = "",
    is_thumb: bool = False,
):
    path_low = (rel_path or "").replace("\\", "/").lower()
    name_low = (orig_name or "").lower()
    ext_low = (ext or "").lower().lstrip(".")
    is_trashed = name_low.startswith(".trashed-") or "/.trash" in path_low or "/recycle" in path_low

    def _join_sub(*parts):
        clean = [p for p in parts if p]
        return os.path.join(*clean) if clean else ""

    date_part = "Корзина" if is_trashed else (date_sub or "")

    # 1. Extracted thumbnails / .thumbnails previews
    if is_thumb or "/.thumbnails" in path_low or "/thumbnails/" in path_low or "thumbdata" in name_low:
        return "Превью и кэш", _join_sub(date_part or "Кэш_телефона"), "Картинки"

    # 2. Messengers (Telegram, WhatsApp, Viber, VK, Instagram, TikTok, Discord)
    messenger = _detect_messenger_source(rel_path, orig_name)
    if messenger:
        kind_sub = (
            "Фото" if base_cat == "Фото"
            else "Видео" if base_cat == "Видео"
            else base_cat or "Файлы"
        )
        return "Мессенджеры", _join_sub(messenger, kind_sub, date_part), "Мессенджеры"

    # 3. Images: Screenshots vs Camera Photos vs Saved Pictures / Memes
    if base_cat == "Фото":
        is_ss_path = any(k in path_low for k in ("screenshot", "снимок", "снимки", "скрин"))
        is_ss_name = bool(re.match(r"^(screenshot|screen[_-]|snimok|снимок|скрин|scr_|s_\d{8})", name_low))
        if is_ss_path or is_ss_name:
            return "Скриншоты", date_part, "Скриншоты"

        has_cam_exif = _has_camera_exif(head)
        if ext_low == "png" and not has_cam_exif and _is_screen_resolution_png(head):
            return "Скриншоты", date_part, "Скриншоты"

        is_cam_path = any(k in path_low for k in ("/dcim/camera", "/dcim/100", "/dcim/opencamera", "dcim/camera"))
        is_cam_name = bool(re.match(r"^(img_\d|pxl_\d|dsc\w?\d|huawei|mvimg_|burst|photo_cam)", name_low))
        is_raw_or_heic = ext_low in ("heic", "heif", "dng", "cr2", "nef", "arw")
        is_non_cam_format = ext_low in ("png", "webp", "gif", "bmp")

        if has_cam_exif or is_cam_path or is_raw_or_heic or (is_cam_name and not is_non_cam_format):
            return "Фото с камеры", date_part, "Фото"

        return "Картинки", date_part, "Картинки"

    # 4. Videos: Screen Recordings vs Camera Videos vs Clips/Downloaded Videos
    if base_cat == "Видео":
        is_sr_path = any(k in path_low for k in ("screenrecord", "screen_record", "recordings/screen", "записи экрана", "screenshots"))
        is_sr_name = bool(re.match(r"^(svid_|screenrecorder|screen[_-]record|screen_\d|запись)", name_low))
        if is_sr_path or is_sr_name:
            return "Записи экрана", date_part, "Скриншоты"

        is_cam_vpath = any(k in path_low for k in ("/dcim/camera", "/dcim/100", "dcim/camera", "/dcim/opencamera"))
        is_cam_vname = bool(re.match(r"^(vid_\d|mov_\d|pxl_\d|mvi_\d|gopr|dji_|huawei)", name_low))
        if is_cam_vpath or is_cam_vname:
            return "Видео с камеры", date_part, "Видео"

        return "Видео и ролики", date_part, "Видео"

    if base_cat == "Документы":
        return "Документы", date_sub if date_sub else "", "Документы"
    if base_cat == "Архивы":
        return "Архивы", "", "Архивы"
    if base_cat == "Аудио":
        return "Аудио", "", "Аудио"
    return base_cat or "Прочее", date_sub, "Документы"


def _phone_dir_priority(name: str, rel_parent: str = "") -> tuple:
    low = (name or "").strip().lower()
    parent_low = (rel_parent or "").replace("\\", "/").lower()

    if parent_low.endswith("/android/data") or parent_low.endswith("/android/media") or parent_low in ("android/data", "android/media"):
        if "telegram" in low or "challegram" in low:
            return (0, low)
        if "whatsapp" in low:
            return (1, low)
        if any(k in low for k in ("viber", "vkontakte", "instagram", "tiktok", "zhiliaoapp")):
            return (2, low)
        if any(k in low for k in ("huawei.photos", "gallery", "camera", "photo")):
            return (3, low)
        return (5, low)

    if parent_low.endswith("/android") or parent_low == "android":
        if low == "data":
            return (0, low)
        if low == "media":
            return (1, low)
        return (5, low)

    if low in ("dcim", "camera", ".thumbnails", ".trash", "trash", "recycle"):
        return (0, low)
    if low in ("telegram", "whatsapp", "viber", "vk", "android"):
        return (1, low)
    if low in ("pictures", "screenshots", "movies", "video", "videos", "recordings", "download", "downloads", "documents", "huawei", "music"):
        return (2, low)
    return (4, low)


def _stage_total_bytes(stage_root: str) -> int:
    total = 0
    try:
        for root_p, _, fnames in os.walk(stage_root):
            for fn in fnames:
                if fn.startswith("_"):
                    continue
                try:
                    total += os.path.getsize(os.path.join(root_p, fn))
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _empty_counts_v4() -> dict:
    return {
        "Фото": 0,
        "Скриншоты": 0,
        "Картинки": 0,
        "Видео": 0,
        "Мессенджеры": 0,
        "Документы": 0,
        "Архивы": 0,
        "Аудио": 0,
    }


def _top_folder_to_metric_bucket(rel_top: str) -> str:
    mapping = {
        "Фото с камеры": "Фото",
        "Фото": "Фото",
        "Скриншоты": "Скриншоты",
        "Записи экрана": "Скриншоты",
        "Картинки": "Картинки",
        "Превью и кэш": "Картинки",
        "Видео с камеры": "Видео",
        "Видео и ролики": "Видео",
        "Видео": "Видео",
        "Мессенджеры": "Мессенджеры",
        "Документы": "Документы",
        "Архивы": "Архивы",
        "Аудио": "Аудио",
    }
    return mapping.get(rel_top, "")


def _scan_existing_recovered(out_dir: str, stop_evt: threading.Event = None, rows_out: list = None):
    """
    Fast O(N) pre-index using os.scandir() (no disk payload reads!) so even 30,000+
    already recovered files are indexed in <0.3 seconds without freezing startup.
    """
    name_sizes = set()
    fps = set()
    counts = _empty_counts_v4()
    total_count = 0
    total_bytes = 0
    if not out_dir or not os.path.isdir(out_dir):
        return name_sizes, fps, counts, total_count, total_bytes

    def _walk_fast(cur_dir: str, rel_top: str, rel_folder: str):
        nonlocal total_count, total_bytes
        if stop_evt is not None and stop_evt.is_set():
            return
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    if stop_evt is not None and stop_evt.is_set():
                        return
                    fn = entry.name
                    if entry.is_dir(follow_symlinks=False):
                        if fn.startswith("_lazarus_mtp_") or fn.startswith("_vernifile_mtp_") or fn.startswith("."):
                            continue
                        next_top = rel_top or fn
                        next_rel = f"{rel_folder}/{fn}" if rel_folder else fn
                        _walk_fast(entry.path, next_top, next_rel)
                    elif entry.is_file(follow_symlinks=False):
                        if fn in LEGACY_CHECKPOINT_FILENAMES or fn == "Отчёт_восстановления.txt" or fn.startswith("."):
                            continue
                        try:
                            sz = entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            continue
                        if sz < 1024:
                            continue
                        low_fn = fn.lower()
                        name_sizes.add((low_fn, sz))
                        stem, ext = os.path.splitext(low_fn)
                        m = re.match(r"^(.+)_\d+$", stem)
                        if m:
                            name_sizes.add((m.group(1) + ext, sz))
                        total_count += 1
                        total_bytes += sz
                        bucket = _top_folder_to_metric_bucket(rel_top)
                        if bucket and bucket in counts:
                            counts[bucket] += 1
                        if rows_out is not None and len(rows_out) < 2000:
                            rows_out.append((entry.path, rel_folder or rel_top or "Файлы", fn, format_size(sz), bucket))
        except OSError:
            pass

    _walk_fast(out_dir, "", "")
    return name_sizes, fps, counts, total_count, total_bytes


def _dismiss_win_mtp_error_popups(stop_evt: threading.Event):
    """
    Safety net when Windows Explorer Shell.Application fallback is used:
    1) Silently closes modal MTP copy-error dialogs ('Ошибка при копировании...').
    2) Silently hides Windows Explorer's 'Копирование...' / 'Copying...' progress window
       that belongs to VerniFile (_vernifile_mtp_) WITHOUT cancelling the copy!
    """
    if not sys.platform.startswith("win"):
        return
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.EnumChildWindows.argtypes = [wintypes.HWND, WNDENUMPROC, wintypes.LPARAM]
        user32.EnumChildWindows.restype = wintypes.BOOL

        error_titles = (
            "Ошибка при копировании файла или папки",
            "Error Copying File or Folder",
            "Ошибка копирования файла или папки",
            "Прерванное действие",
            "Interrupted Action",
        )
        progress_prefixes = (
            "копирование",
            "copying",
            "вычисление",
            "calculating",
        )
        WM_CLOSE = 0x0010
        WM_COMMAND = 0x0111
        SW_HIDE = 0

        title_buf = ctypes.create_unicode_buffer(256)
        cls_buf = ctypes.create_unicode_buffer(128)
        child_buf = ctypes.create_unicode_buffer(512)

        def _has_app_marker(parent_hwnd) -> bool:
            found = [False]

            def _child_cb(ch_hwnd, _lp):
                try:
                    n = user32.GetWindowTextW(ch_hwnd, child_buf, 512)
                    if n > 0:
                        low_txt = child_buf.value.lower()
                        if "_lazarus_mtp_" in low_txt or "_vernifile_mtp_" in low_txt:
                            found[0] = True
                            return False
                except Exception:
                    pass
                return True

            try:
                user32.EnumChildWindows(parent_hwnd, WNDENUMPROC(_child_cb), 0)
            except Exception:
                pass
            return found[0]

        def _enum_cb(hwnd, _lp):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                cn = user32.GetClassNameW(hwnd, cls_buf, 128)
                cls = cls_buf.value if cn > 0 else ""
                if cls not in ("#32770", "OperationStatusWindow"):
                    return True
                tn = user32.GetWindowTextW(hwnd, title_buf, 256)
                t_low = (title_buf.value if tn > 0 else "").strip().lower()
                if not t_low:
                    return True
                if any(t_low.startswith(p) for p in progress_prefixes):
                    if cls == "#32770" or _has_app_marker(hwnd):
                        user32.ShowWindow(hwnd, SW_HIDE)
            except Exception:
                pass
            return True

        enum_proc = WNDENUMPROC(_enum_cb)
        while not stop_evt.is_set():
            for title in error_titles:
                try:
                    hwnd = user32.FindWindowW("#32770", title)
                    if hwnd:
                        user32.PostMessageW(hwnd, WM_COMMAND, 2, 0)  # IDCANCEL
                        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                        user32.PostMessageW(hwnd, WM_COMMAND, 1, 0)  # IDOK
                except Exception:
                    pass
            try:
                user32.EnumWindows(enum_proc, 0)
            except Exception:
                pass
            stop_evt.wait(0.025)
    except Exception:
        pass


def _find_wpd_devices_sync():
    win_access = _load_win_wpd_module()
    if win_access is None:
        return None
    co_init = False
    try:
        co_init = _wpd_com_init()
        wpd_devs = win_access.get_portable_devices()
        devices = []
        for d in wpd_devs or []:
            try:
                name = str(getattr(d, "name", "") or "").strip()
                desc = str(getattr(d, "description", "") or "").strip()
                dev_id = str(getattr(d, "devicename", "") or getattr(d, "serialnumber", "") or name or desc).strip()
                low_all = f"{name} {desc} {dev_id}".lower()
                if any(k in low_all for k in ("cd-rom", "cdrom", "cdfs", "hisuite")) and "mtp" not in low_all:
                    continue
                label = name or desc or "Телефон MTP"
                if desc and desc.lower() != label.lower() and desc.lower() not in label.lower():
                    label = f"{label} ({desc})"
                devices.append({"name": label, "path": dev_id, "type": "WPD"})
            finally:
                if hasattr(d, "close"):
                    try:
                        d.close()
                    except Exception:
                        pass
        return devices
    except Exception:
        return None
    finally:
        _wpd_com_uninit(co_init)


def find_windows_mtp_devices(timeout: float = 6.0):
    """
    Detect connected Android/Huawei/HarmonyOS/iPhone MTP portable devices on Windows.
    Protected by a hard thread timeout so a locked/hung MTP phone can NEVER freeze the app.
    """
    if not sys.platform.startswith("win"):
        return []

    # 1. Direct WPD API (mtp.win_access) inside a timeout-bounded worker thread
    wpd_box = {"done": False, "devs": None}

    def _wpd_probe():
        wpd_box["devs"] = _find_wpd_devices_sync()
        wpd_box["done"] = True

    t = threading.Thread(target=_wpd_probe, daemon=True)
    t.start()
    t.join(timeout=timeout)
    if wpd_box["done"] and wpd_box["devs"]:
        return wpd_box["devs"]

    # 2. Fallback: hidden Shell.Application probe (also strictly bounded by timeout)
    ps_script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$sh = New-Object -ComObject Shell.Application; "
        "$pc = $sh.Namespace(17); "
        "$out = @(); "
        "foreach ($it in $pc.Items()) { "
        "  if (-not $it.IsFileSystem -and $it.Path) { "
        "    $p = $it.Path.ToLower(); "
        "    $t = if ($it.Type) { $it.Type } else { '' }; "
        "    if ($p -like '*usb#*' -or $p -like '*wpdbusenum*' -or $p -like '*wpd*' -or "
        "        $t -match 'Mobile|Phone|Portable|MTP|Переносн|Мобильн|Телеф|Портатив') { "
        "      $out += [PSCustomObject]@{ Name = $it.Name; Path = $it.Path; Type = $t }; "
        "    } "
        "  } "
        "}; "
        "if ($out.Count -gt 0) { $out | ConvertTo-Json -Compress }"
    )
    try:
        res = run_hidden_subprocess(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            raw = json.loads(res.stdout.strip())
            if isinstance(raw, dict):
                raw = [raw]
            devices = []
            for d in raw:
                name = (d.get("Name") or "Телефон MTP").strip()
                path = (d.get("Path") or "").strip()
                if path:
                    devices.append({"name": name, "path": path, "type": (d.get("Type") or "").strip()})
            return devices
    except Exception:
        pass
    return []


def list_fast_local_sources():
    """Instant (<5 ms) local/USB drive list so the UI is immediately interactive at launch."""
    usb_items = []
    disk_items = []
    if sys.platform.startswith("win"):
        try:
            kernel32 = ctypes.windll.kernel32
            bitmask = kernel32.GetLogicalDrives()
            for i in range(26):
                if not (bitmask & (1 << i)):
                    continue
                letter = chr(ord("A") + i)
                root_path = f"{letter}:\\"
                dtype = kernel32.GetDriveTypeW(root_path)
                if dtype not in (2, 3):
                    continue
                vol_buf = ctypes.create_unicode_buffer(256)
                fs_buf = ctypes.create_unicode_buffer(64)
                kernel32.GetVolumeInformationW(root_path, vol_buf, 256, None, None, None, fs_buf, 64)
                vol_name = vol_buf.value.strip() or "Локальный том"
                fs_name = fs_buf.value.strip()
                total_bytes = ctypes.c_ulonglong(0)
                kernel32.GetDiskFreeSpaceExW(root_path, None, ctypes.byref(total_bytes), None)
                size_val = total_bytes.value
                is_usb = dtype == 2
                tag = "[USB Флешка]" if is_usb else "[Диск]"
                fs_part = f" · {fs_name}" if fs_name else ""
                item = {
                    "kind": "disk",
                    "label": f"{tag} {letter}: — {vol_name} ({format_size(size_val)}{fs_part})",
                    "device": f"\\\\.\\{letter}:",
                    "mount": root_path,
                    "size": size_val,
                    "fs": fs_name.upper(),
                    "is_usb": is_usb,
                    "is_ssd": False,
                }
                (usb_items if is_usb else disk_items).append(item)
        except Exception:
            pass
    return usb_items + disk_items


def find_linux_mtp_phone_dirs():
    found = []
    if not sys.platform.startswith("linux"):
        return found
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gvfs = f"/run/user/{uid}/gvfs"
    if os.path.isdir(gvfs):
        try:
            for item in os.listdir(gvfs):
                if item.startswith("mtp:"):
                    full = os.path.join(gvfs, item)
                    if os.path.isdir(full):
                        found.append(full)
        except OSError:
            pass
    return found


def get_source_total_size(src: str) -> int:
    try:
        if os.path.isfile(src):
            return os.path.getsize(src)
    except OSError:
        pass
    try:
        with open(src, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            if pos > 0:
                return pos
    except OSError:
        pass
    return 0


def list_all_sources():
    """
    Unified device list: USB flash/SD cards, HDD/SSD volumes & physical disks,
    connected Android MTP mounts, and local offline iPhone backups.
    Returns list of dicts: {kind, label, device, mount, size, fs, is_usb, is_ssd}
    """
    usb_items = []
    phone_items = []
    disk_items = []

    if sys.platform.startswith("win"):
        # 1. Pure Win32 API logical volumes (instant, zero processes, zero flicker!)
        try:
            kernel32 = ctypes.windll.kernel32
            bitmask = kernel32.GetLogicalDrives()
            for i in range(26):
                if not (bitmask & (1 << i)):
                    continue
                letter = chr(ord("A") + i)
                root_path = f"{letter}:\\"
                dtype = kernel32.GetDriveTypeW(root_path)
                if dtype not in (2, 3):
                    continue
                vol_buf = ctypes.create_unicode_buffer(256)
                fs_buf = ctypes.create_unicode_buffer(64)
                kernel32.GetVolumeInformationW(root_path, vol_buf, 256, None, None, None, fs_buf, 64)
                vol_name = vol_buf.value.strip() or "Локальный том"
                fs_name = fs_buf.value.strip()
                total_bytes = ctypes.c_ulonglong(0)
                kernel32.GetDiskFreeSpaceExW(root_path, None, ctypes.byref(total_bytes), None)
                size_val = total_bytes.value
                is_usb = dtype == 2
                tag = "[USB Флешка / SD]" if is_usb else "[Диск]"
                fs_part = f" · {fs_name}" if fs_name else ""
                item = {
                    "kind": "disk",
                    "label": f"{tag} {letter}: — {vol_name} ({format_size(size_val)}{fs_part})",
                    "device": f"\\\\.\\{letter}:",
                    "mount": root_path,
                    "size": size_val,
                    "fs": fs_name.upper(),
                    "is_usb": is_usb,
                    "is_ssd": False,
                }
                (usb_items if is_usb else disk_items).append(item)
        except Exception:
            pass

        # 2. Hidden single WMI physical drive query (detects raw USB/HDD/SSD even if unformatted!)
        try:
            ps = run_hidden_subprocess(
                [
                    "powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                    "Get-CimInstance Win32_DiskDrive | Select-Object Index,Model,Size,InterfaceType,MediaType | ConvertTo-Json",
                ],
                timeout=5,
            )
            if ps.returncode == 0 and ps.stdout.strip():
                data = json.loads(ps.stdout)
                if isinstance(data, dict):
                    data = [data]
                for d in data:
                    idx = d.get("Index")
                    if idx is None:
                        continue
                    size_val = int(d.get("Size") or 0)
                    model = (d.get("Model") or "Накопитель").strip()
                    iface = (d.get("InterfaceType") or "").upper()
                    mtype = (d.get("MediaType") or "").lower()
                    is_usb = (iface == "USB") or ("removable" in mtype)
                    is_ssd = ("ssd" in model.lower()) or ("nvme" in model.lower()) or ("solid" in mtype)
                    tag = "[USB Флешка · Весь диск]" if is_usb else ("[SSD · Весь диск]" if is_ssd else "[HDD · Весь диск]")
                    item = {
                        "kind": "disk",
                        "label": f"{tag} #{idx}: {model} ({format_size(size_val)})",
                        "device": f"\\\\.\\PhysicalDrive{idx}",
                        "mount": "",
                        "size": size_val,
                        "fs": "",
                        "is_usb": is_usb,
                        "is_ssd": is_ssd,
                    }
                    (usb_items if is_usb else disk_items).append(item)
        except Exception:
            pass

        # 3. Native Windows MTP / WPD portable phones (Huawei P50, Samsung, Xiaomi, Pixel, etc.)
        for mtp in find_windows_mtp_devices():
            phone_items.append({
                "kind": "win_mtp",
                "label": f"[Телефон Android / MTP] {mtp['name']}",
                "device": f"win_mtp::{mtp['path']}",
                "mtp_name": mtp["name"],
                "mtp_path": mtp["path"],
                "mount": "",
                "size": 0,
                "fs": "MTP",
                "is_usb": True,
                "is_ssd": False,
            })

    elif sys.platform == "darwin":
        try:
            res = run_hidden_subprocess(["diskutil", "list"], timeout=6)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    ls = line.strip()
                    if ls.startswith("/dev/disk"):
                        dev_path = ls.split()[0]
                        is_ext = "external" in ls.lower()
                        rdev_path = dev_path.replace("/dev/disk", "/dev/rdisk")
                        info_res = run_hidden_subprocess(["diskutil", "info", dev_path], timeout=4)
                        vol_name, size_bytes, mnt, fs_name, is_ssd = "", 0, "", "", False
                        for il in info_res.stdout.splitlines():
                            if "Device / Media Name:" in il:
                                vol_name = il.split(":", 1)[1].strip()
                            elif "Disk Size:" in il:
                                m = re.search(r"\((\d+)\s+Bytes\)", il)
                                if m:
                                    size_bytes = int(m.group(1))
                            elif "Mount Point:" in il:
                                mnt = il.split(":", 1)[1].strip()
                            elif "File System Personality:" in il:
                                fs_name = il.split(":", 1)[1].strip().upper()
                            elif "Protocol:" in il and "USB" in il.upper():
                                is_ext = True
                            elif "Solid State:" in il and "yes" in il.lower():
                                is_ssd = True
                        tag = "[USB Флешка / Внешний]" if is_ext else ("[SSD]" if is_ssd else "[Диск]")
                        desc = vol_name or dev_path
                        if size_bytes > 0:
                            desc += f" ({format_size(size_bytes)})"
                        item = {
                            "kind": "disk",
                            "label": f"{tag} {dev_path} — {desc}",
                            "device": rdev_path,
                            "mount": mnt,
                            "size": size_bytes,
                            "fs": fs_name,
                            "is_usb": is_ext,
                            "is_ssd": is_ssd,
                        }
                        (usb_items if is_ext else disk_items).append(item)
        except Exception:
            pass

    else:
        try:
            res = run_hidden_subprocess(
                ["lsblk", "-J", "-b", "-o", "NAME,SIZE,MODEL,TRAN,RM,ROTA,FSTYPE,MOUNTPOINT"],
                timeout=6,
            )
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)

                def walk(nodes, parent_usb=False, parent_ssd=False):
                    for n in nodes:
                        name = n.get("NAME") or n.get("name")
                        size_val = int(n.get("SIZE") or n.get("size") or 0)
                        model = (n.get("MODEL") or n.get("model") or "").strip()
                        tran = (n.get("TRAN") or n.get("tran") or "").lower()
                        rm = n.get("RM") or n.get("rm")
                        rota = n.get("ROTA") if "ROTA" in n else n.get("rota")
                        fstype = (n.get("FSTYPE") or n.get("fstype") or "").upper()
                        mnt = n.get("MOUNTPOINT") or n.get("mountpoint") or ""
                        is_usb = parent_usb or (tran == "usb") or (rm in (True, 1, "1"))
                        is_ssd = parent_ssd or (not is_usb and rota in (False, 0, "0"))
                        if name and not name.startswith("loop") and size_val > 0:
                            tag = "[USB Флешка / SD]" if is_usb else ("[SSD]" if is_ssd else "[HDD]")
                            info = f"{tag} /dev/{name} ({format_size(size_val)})"
                            if model:
                                info += f" — {model}"
                            if fstype:
                                info += f" · {fstype}"
                            if mnt:
                                info += f" [{mnt}]"
                            item = {
                                "kind": "disk",
                                "label": info,
                                "device": f"/dev/{name}",
                                "mount": mnt,
                                "size": size_val,
                                "fs": fstype,
                                "is_usb": is_usb,
                                "is_ssd": is_ssd,
                            }
                            (usb_items if is_usb else disk_items).append(item)
                        walk(n.get("children") or [], is_usb, is_ssd)

                walk(data.get("blockdevices", []))
        except Exception:
            pass

        for mtp_dir in find_linux_mtp_phone_dirs():
            phone_items.append({
                "kind": "phone",
                "label": f"[Телефон Android MTP] {os.path.basename(mtp_dir)}",
                "device": mtp_dir,
                "mount": mtp_dir,
                "size": 0,
                "fs": "MTP",
                "is_usb": True,
                "is_ssd": False,
            })

    # Local offline iPhone & Huawei HiSuite backups appear right in the unified list
    for bdir in find_default_iphone_backup_dirs():
        phone_items.append({
            "kind": "phone",
            "label": f"[iPhone · Локальная копия] {os.path.basename(bdir)[:16]}",
            "device": bdir,
            "mount": bdir,
            "size": 0,
            "fs": "IOS_BACKUP",
            "is_usb": False,
            "is_ssd": False,
        })

    for hdir in find_huawei_hisuite_backup_dirs():
        phone_items.append({
            "kind": "phone",
            "label": f"[Huawei HiSuite · Копия] {os.path.basename(hdir)[:24]}",
            "device": hdir,
            "mount": hdir,
            "size": 0,
            "fs": "HISUITE_BACKUP",
            "is_usb": False,
            "is_ssd": False,
        })

    return usb_items + phone_items + disk_items


# ==============================================================================
# Stage 1: Native Pure-Python NTFS $MFT Deleted File & Fragment Map Parser
# Recovers REAL filenames + REAL dates + FRAGMENTED multi-GB videos!
# ==============================================================================

def _apply_ntfs_fixup(record: bytearray, sector_size: int = 512) -> bool:
    if len(record) < 48 or record[0:4] != b"FILE":
        return False
    usa_offset = struct.unpack_from("<H", record, 4)[0]
    usa_count = struct.unpack_from("<H", record, 6)[0]
    if usa_count < 2 or usa_offset + usa_count * 2 > len(record):
        return False
    usn = record[usa_offset : usa_offset + 2]
    for i in range(1, usa_count):
        sec_end = i * sector_size - 2
        if sec_end + 2 > len(record):
            break
        if record[sec_end : sec_end + 2] != usn:
            return False
        orig = record[usa_offset + i * 2 : usa_offset + i * 2 + 2]
        record[sec_end : sec_end + 2] = orig
    return True


def _decode_ntfs_data_runs(run_bytes: bytes):
    """
    Decode NTFS non-resident data runs into list of (lcn_or_None_if_sparse, cluster_count).
    Supports fragmented files of arbitrary size!
    """
    runs = []
    pos = 0
    n = len(run_bytes)
    cur_lcn = 0
    while pos < n:
        header = run_bytes[pos]
        pos += 1
        if header == 0:
            break
        len_size = header & 0x0F
        off_size = (header >> 4) & 0x0F
        if len_size == 0 or pos + len_size + off_size > n:
            break
        cluster_count = int.from_bytes(run_bytes[pos : pos + len_size], "little", signed=False)
        pos += len_size
        if off_size == 0:
            runs.append((None, cluster_count))
        else:
            delta = int.from_bytes(run_bytes[pos : pos + off_size], "little", signed=True)
            pos += off_size
            cur_lcn += delta
            if cur_lcn < 0:
                break
            runs.append((cur_lcn, cluster_count))
    return runs


def _ntfs_filetime_to_ym(ft: int) -> str:
    # Windows FILETIME: 100ns ticks since 1601-01-01
    if ft <= 116444736000000000:
        return "Без_даты"
    unix_ts = (ft - 116444736000000000) / 10_000_000.0
    if 946684800 <= unix_ts <= 2208988800:
        dt = datetime.datetime.utcfromtimestamp(unix_ts)
        return f"{dt.year:04d}-{dt.month:02d}"
    return "Без_даты"


def classify_extension_v3(ext_dot: str):
    e = ext_dot.lower()
    if e in IMAGE_EXTS:
        return "Фото", True
    if e in VIDEO_EXTS:
        return "Видео", True
    if e in DOC_EXTS:
        return "Документы", False
    if e in ARCHIVE_EXTS:
        return "Архивы", False
    if e in AUDIO_EXTS:
        return "Аудио", False
    return None, False


def find_ntfs_partition_offsets(f) -> list:
    """
    Auto-detect NTFS partition start offsets on BOTH logical volumes (\\\\.\\E:, offset 0)
    AND whole physical disks (\\\\.\\PhysicalDriveN, MBR & GPT partition tables!).
    """
    offsets = []
    candidates = [0]
    try:
        f.seek(0)
        sec0 = f.read(512)
        if len(sec0) >= 512 and sec0[3:11] == b"NTFS    ":
            return [0]
        if len(sec0) >= 512 and sec0[510:512] == b"\x55\xaa":
            is_gpt = False
            for i in range(4):
                entry = sec0[446 + i * 16 : 446 + (i + 1) * 16]
                ptype = entry[4]
                lba_start = struct.unpack_from("<I", entry, 8)[0]
                if ptype == 0xEE:
                    is_gpt = True
                elif ptype != 0 and lba_start > 0:
                    candidates.append(lba_start * 512)
            if is_gpt:
                f.seek(512)
                gpt_hdr = f.read(512)
                if len(gpt_hdr) >= 92 and gpt_hdr[0:8] == b"EFI PART":
                    part_lba = struct.unpack_from("<Q", gpt_hdr, 72)[0]
                    num_parts = min(128, struct.unpack_from("<I", gpt_hdr, 80)[0])
                    entry_size = struct.unpack_from("<I", gpt_hdr, 84)[0]
                    if 128 <= entry_size <= 512 and num_parts > 0:
                        f.seek(part_lba * 512)
                        tbl = f.read(num_parts * entry_size)
                        for i in range(num_parts):
                            e = tbl[i * entry_size : (i + 1) * entry_size]
                            if len(e) < 48 or e[0:16] == b"\x00" * 16:
                                continue
                            first_lba = struct.unpack_from("<Q", e, 32)[0]
                            if first_lba > 0:
                                candidates.append(first_lba * 512)
        seen = set()
        for off in candidates:
            if off in seen:
                continue
            seen.add(off)
            try:
                f.seek(off)
                b = f.read(512)
                if len(b) >= 512 and b[3:11] == b"NTFS    ":
                    offsets.append(off)
            except OSError:
                continue
    except OSError:
        pass
    return offsets


def scan_ntfs_deleted_mft(
    f,
    want_categories: set,
    out_path_fn,
    seen_fingerprints: set,
    stop_flag: threading.Event,
    pause_event: threading.Event,
    on_found,
    on_status,
    check_free_space,
    on_broken=None,
    save_partials: bool = True,
    part_offset: int = 0,
):
    """
    Stage 1: If the selected volume (or partition on PhysicalDrive) is NTFS, scan $MFT records to recover
    deleted files with their REAL filenames, dates, and full fragmented cluster maps (including huge 4K videos!).
    """
    try:
        f.seek(part_offset)
        boot = f.read(512)
    except OSError:
        return 0
    if len(boot) < 512 or boot[3:11] != b"NTFS    ":
        return 0

    bytes_per_sector = struct.unpack_from("<H", boot, 11)[0]
    sectors_per_cluster = boot[13]
    if bytes_per_sector not in (512, 1024, 2048, 4096) or sectors_per_cluster == 0:
        return 0
    cluster_size = bytes_per_sector * sectors_per_cluster
    mft_lcn = struct.unpack_from("<Q", boot, 48)[0]
    raw_rec_size = struct.unpack_from("<b", boot, 64)[0]
    mft_record_size = (1 << (-raw_rec_size)) if raw_rec_size < 0 else raw_rec_size * cluster_size
    if mft_record_size not in (1024, 2048, 4096):
        return 0

    mft_offset = part_offset + mft_lcn * cluster_size
    # Read Record 0 ($MFT itself) to get $MFT's own data runs
    try:
        f.seek(mft_offset)
        rec0 = bytearray(f.read(mft_record_size))
    except OSError:
        return 0
    if not _apply_ntfs_fixup(rec0, bytes_per_sector):
        return 0

    mft_runs = []
    attr_off = struct.unpack_from("<H", rec0, 20)[0]
    while attr_off + 16 <= len(rec0):
        atype = struct.unpack_from("<I", rec0, attr_off)[0]
        if atype == 0xFFFFFFFF:
            break
        alen = struct.unpack_from("<I", rec0, attr_off + 4)[0]
        if alen < 16 or attr_off + alen > len(rec0):
            break
        non_res = rec0[attr_off + 8]
        if atype == 0x80 and non_res == 1:
            run_off = struct.unpack_from("<H", rec0, attr_off + 32)[0]
            mft_runs = _decode_ntfs_data_runs(bytes(rec0[attr_off + run_off : attr_off + alen]))
            break
        attr_off += alen

    if not mft_runs:
        mft_runs = [(mft_lcn, 64)]

    on_status("Этап 1/2: Чтение таблицы NTFS ($MFT) — быстрый поиск имён и фрагментированных видео...")

    recovered_from_mft = 0
    records_checked = 0
    max_mft_records = 250_000

    for run_lcn, run_clusters in mft_runs:
        if stop_flag.is_set() or records_checked >= max_mft_records:
            break
        if run_lcn is None:
            continue
        run_bytes_total = run_clusters * cluster_size
        run_abs = part_offset + run_lcn * cluster_size
        chunk_bytes = 512 * mft_record_size  # Read 512 records at a time (512 KB)
        local_off = 0

        while local_off < run_bytes_total and not stop_flag.is_set() and records_checked < max_mft_records:
            while pause_event.is_set() and not stop_flag.is_set():
                time.sleep(0.25)

            to_read = min(chunk_bytes, run_bytes_total - local_off)
            try:
                f.seek(run_abs + local_off)
                raw_chunk = f.read(to_read)
            except OSError:
                break
            if not raw_chunk:
                break

            for rpos in range(0, len(raw_chunk) - mft_record_size + 1, mft_record_size):
                records_checked += 1
                if records_checked % 4000 == 0:
                    on_status(f"Этап 1/2 (NTFS MFT): проверено {records_checked} записей · восстановлено: {recovered_from_mft}")

                rec = bytearray(raw_chunk[rpos : rpos + mft_record_size])
                if rec[0:4] != b"FILE":
                    continue
                flags = struct.unpack_from("<H", rec, 22)[0]
                # We specifically want DELETED (bit 0 == 0) regular FILES (bit 1 == 0)
                if (flags & 0x01) != 0 or (flags & 0x02) != 0:
                    continue
                if not _apply_ntfs_fixup(rec, bytes_per_sector):
                    continue

                best_name = ""
                best_ns = -1
                date_folder = "Без_даты"
                resident_data = None
                data_runs = None
                real_size = 0

                aoff = struct.unpack_from("<H", rec, 20)[0]
                while aoff + 16 <= len(rec):
                    atype = struct.unpack_from("<I", rec, aoff)[0]
                    if atype == 0xFFFFFFFF:
                        break
                    alen = struct.unpack_from("<I", rec, aoff + 4)[0]
                    if alen < 16 or aoff + alen > len(rec):
                        break
                    non_res = rec[aoff + 8]
                    name_len = rec[aoff + 9]

                    if atype == 0x30 and non_res == 0:
                        val_off = struct.unpack_from("<H", rec, aoff + 20)[0]
                        fn_base = aoff + val_off
                        if fn_base + 66 <= aoff + alen:
                            ctime = struct.unpack_from("<Q", rec, fn_base + 8)[0]
                            fn_len = rec[fn_base + 64]
                            fn_ns = rec[fn_base + 65]
                            if fn_base + 66 + fn_len * 2 <= aoff + alen:
                                candidate = rec[fn_base + 66 : fn_base + 66 + fn_len * 2].decode("utf-16le", errors="ignore")
                                # Prefer Win32 / Win32&DOS namespace (1 or 3) over short DOS 8.3 (2)
                                if fn_ns in (1, 3) or best_ns == -1:
                                    best_name = candidate
                                    best_ns = fn_ns
                                    if date_folder == "Без_даты":
                                        date_folder = _ntfs_filetime_to_ym(ctime)

                    elif atype == 0x80 and name_len == 0:
                        if non_res == 0:
                            val_len = struct.unpack_from("<I", rec, aoff + 16)[0]
                            val_off = struct.unpack_from("<H", rec, aoff + 20)[0]
                            if aoff + val_off + val_len <= aoff + alen:
                                resident_data = bytes(rec[aoff + val_off : aoff + val_off + val_len])
                                real_size = val_len
                        else:
                            real_size = struct.unpack_from("<Q", rec, aoff + 48)[0]
                            run_off = struct.unpack_from("<H", rec, aoff + 32)[0]
                            data_runs = _decode_ntfs_data_runs(bytes(rec[aoff + run_off : aoff + alen]))

                    aoff += alen

                if not best_name or real_size < 4096 or real_size > MAX_VIDEO_SIZE:
                    continue
                if best_name.startswith("$") or best_name.startswith("._"):
                    continue

                ext = os.path.splitext(best_name)[1].lower()
                cat, uses_date = classify_extension_v3(ext)
                if not cat or cat not in want_categories:
                    continue

                if not check_free_space(real_size):
                    stop_flag.set()
                    break

                # Quick magic-byte verification on first 32 bytes so we don't recover overwritten clusters!
                head_sample = b""
                if resident_data is not None:
                    head_sample = resident_data[:64]
                elif data_runs and data_runs[0][0] is not None:
                    try:
                        f.seek(part_offset + data_runs[0][0] * cluster_size)
                        head_sample = f.read(64)
                    except OSError:
                        continue
                else:
                    continue

                if not verify_header_matches_ext(head_sample, ext):
                    if on_broken:
                        on_broken()
                    continue

                # Compute deduplication fingerprint (head + size)
                fp = hashlib.md5(head_sample[:32] + str(real_size).encode()).hexdigest()
                if fp in seen_fingerprints:
                    continue

                sub = date_folder if uses_date else ("PDF" if ext == ".pdf" else ("Office" if cat == "Документы" else ""))
                dest_path = out_path_fn(cat, sub, ext.lstrip("."), best_name)
                try:
                    with open(dest_path, "wb") as wf:
                        if resident_data is not None:
                            wf.write(resident_data)
                        else:
                            remaining = real_size
                            for lcn, ccount in data_runs:
                                if remaining <= 0 or stop_flag.is_set():
                                    break
                                run_len = min(remaining, ccount * cluster_size)
                                if lcn is None:
                                    z_left = run_len
                                    while z_left > 0 and not stop_flag.is_set():
                                        z_chunk = min(z_left, STREAM_COPY_CHUNK)
                                        wf.write(b"\x00" * z_chunk)
                                        z_left -= z_chunk
                                        remaining -= z_chunk
                                else:
                                    f.seek(part_offset + lcn * cluster_size)
                                    left_in_run = run_len
                                    while left_in_run > 0 and not stop_flag.is_set():
                                        buf = f.read(min(STREAM_COPY_CHUNK, left_in_run))
                                        if not buf:
                                            break
                                        wf.write(buf)
                                        left_in_run -= len(buf)
                                        remaining -= len(buf)
                    if os.path.getsize(dest_path) < min(real_size, 4096):
                        os.remove(dest_path)
                        if on_broken:
                            on_broken()
                        continue

                    is_raw_photo = ext in (".nef", ".cr2", ".dng", ".arw")
                    is_intact = verify_full_mft_file_integrity(dest_path, ext)

                    if is_intact:
                        # For intact RAW photos (.nef/.cr2/.dng/.arw), also extract an instantly-openable JPG preview!
                        if is_raw_photo:
                            prev_jpg = extract_embedded_jpeg_preview(dest_path, is_jpeg_source=False)
                            if prev_jpg and check_free_space(len(prev_jpg)):
                                base_no_ext = os.path.splitext(best_name)[0]
                                prev_path = out_path_fn("Фото", "Превью_RAW", "jpg", f"{base_no_ext}_preview.jpg")
                                try:
                                    with open(prev_path, "wb") as pf:
                                        pf.write(prev_jpg)
                                    on_found(prev_path, "JPG (RAW)", len(prev_jpg), "Фото")
                                except OSError:
                                    pass
                    else:
                        if save_partials:
                            # 1. Extract standalone zoomable EXIF/RAW JPEG preview so it NEVER turns gray on zoom!
                            if ext in (".jpg", ".jpeg") or is_raw_photo:
                                prev_jpg = extract_embedded_jpeg_preview(
                                    dest_path, is_jpeg_source=(ext in (".jpg", ".jpeg"))
                                )
                                if prev_jpg and check_free_space(len(prev_jpg)):
                                    base_no_ext = os.path.splitext(best_name)[0]
                                    prev_path = out_path_fn("Фото", "Превью_из_битых", "jpg", f"{base_no_ext}_preview.jpg")
                                    try:
                                        with open(prev_path, "wb") as pf:
                                            pf.write(prev_jpg)
                                        on_found(prev_path, "JPG (Превью)", len(prev_jpg), "Фото")
                                    except OSError:
                                        pass
                            # 2. Keep the original partial file separately so no partial pixels are ever lost!
                            partial_dest = out_path_fn("Частично_восстановленные", cat, ext.lstrip("."), best_name)
                            try:
                                os.replace(dest_path, partial_dest)
                                dest_path = partial_dest
                            except OSError:
                                pass
                            seen_fingerprints.add(fp)
                            recovered_from_mft += 1
                            on_found(dest_path, f"{ext.lstrip('.').upper()} (Част.)", real_size, cat)
                            continue
                        else:
                            os.remove(dest_path)
                            if on_broken:
                                on_broken()
                            continue
                except OSError:
                    if os.path.exists(dest_path):
                        try:
                            os.remove(dest_path)
                        except OSError:
                            pass
                    continue

                seen_fingerprints.add(fp)
                recovered_from_mft += 1
                on_found(dest_path, ext.lstrip(".").upper(), real_size, cat)

            local_off += to_read

    return recovered_from_mft


def verify_header_matches_ext(head: bytes, ext: str) -> bool:
    """Reject NTFS records whose clusters were already overwritten by other data."""
    if len(head) < 12:
        return False
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".gif":
        return head.startswith(b"GIF87a") or head.startswith(b"GIF89a")
    if ext == ".bmp":
        return head.startswith(b"BM")
    if ext in (".nef", ".cr2", ".dng", ".arw", ".tif", ".tiff"):
        return head.startswith(b"II\x2a\x00") or head.startswith(b"MM\x00\x2a")
    if ext == ".webp":
        return head[0:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext in (".mp4", ".mov", ".m4v", ".3gp", ".heic", ".heif", ".m4a"):
        return head[4:8] == b"ftyp" or head[4:8] in (b"moov", b"mdat", b"wide", b"free")
    if ext == ".avi":
        return head[0:4] == b"RIFF" and head[8:12] == b"AVI "
    if ext in (".mkv", ".webm"):
        return head.startswith(b"\x1a\x45\xdf\xa3")
    if ext in (".mts", ".m2ts"):
        return head[0] == 0x47 or (len(head) >= 5 and head[4] == 0x47)
    if ext == ".pdf":
        return head.startswith(b"%PDF-")
    if ext in (".zip", ".docx", ".xlsx", ".pptx", ".odt"):
        return head.startswith(b"PK\x03\x04")
    if ext in (".doc", ".xls", ".ppt"):
        return head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if ext == ".rtf":
        return head.startswith(b"{\\rtf")
    if ext == ".7z":
        return head.startswith(b"7z\xbc\xaf\x27\x1c")
    if ext == ".rar":
        return head.startswith(b"Rar!\x1a\x07")
    if ext == ".gz":
        return head.startswith(b"\x1f\x8b")
    if ext == ".wav":
        return head[0:4] == b"RIFF" and head[8:12] == b"WAVE"
    if ext == ".flac":
        return head.startswith(b"fLaC")
    if ext == ".ogg":
        return head.startswith(b"OggS")
    if ext == ".mp3":
        return head.startswith(b"ID3") or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    return True


def verify_full_mft_file_integrity(path: str, ext: str) -> bool:
    """
    Deep structural validation after NTFS MFT extraction.
    Catches half-overwritten JPEGs (where only the tiny EXIF preview survived and the body is gray!),
    overwritten NEF/RAW shells, broken PNGs, truncated PDFs/ZIPs, and unreadable videos.
    """
    try:
        fsize = os.path.getsize(path)
        if fsize < 512:
            return False

        if ext in (".jpg", ".jpeg"):
            if fsize > MAX_PHOTO_SIZE:
                return True
            with open(path, "rb") as jf:
                res = carve_strict_jpeg(jf, 0, min_bytes=512)
            if not res:
                return False
            end_off = res[0]
            # Real intact JPEG must reach near the actual end of the file (not stop at tiny EXIF thumb)
            return end_off >= int(fsize * 0.85)

        if ext == ".png":
            with open(path, "rb") as pf:
                res = carve_strict_png(pf, 0)
            return res is not None

        if ext in (".nef", ".cr2", ".dng", ".arw"):
            with open(path, "rb") as rf:
                hdr = rf.read(16)
                if len(hdr) < 8:
                    return False
                if hdr[:4] == b"II\x2a\x00":
                    endian = "<"
                elif hdr[:4] == b"MM\x00\x2a":
                    endian = ">"
                else:
                    return False
                ifd_off = struct.unpack(endian + "I", hdr[4:8])[0]
                if ifd_off < 8 or ifd_off + 2 > fsize:
                    return False
                rf.seek(ifd_off)
                ec_raw = rf.read(2)
                if len(ec_raw) < 2:
                    return False
                entry_count = struct.unpack(endian + "H", ec_raw)[0]
                if entry_count < 3 or entry_count > 256:
                    return False
                # Reject zero-wiped or overwritten tails
                rf.seek(max(0, fsize - 4096))
                tail = rf.read(4096)
                if len(set(tail)) <= 2:
                    return False
            return True

        if ext == ".pdf":
            with open(path, "rb") as pf:
                pf.seek(max(0, fsize - 4096))
                tail = pf.read(4096)
            return b"%%EOF" in tail

        if ext in (".zip", ".docx", ".xlsx", ".pptx", ".odt"):
            if fsize <= MAX_DOC_SIZE:
                with zipfile.ZipFile(path, "r") as zf:
                    return len(zf.namelist()) > 0
            return True

        if ext in (".mp4", ".mov", ".m4v", ".3gp"):
            with open(path, "rb") as vf:
                cur = 0
                seen = set()
                boxes = 0
                while cur + 8 <= fsize and boxes < 256:
                    vf.seek(cur)
                    hdr = vf.read(16)
                    if len(hdr) < 8:
                        break
                    s32, bt = struct.unpack(">I4s", hdr[:8])
                    if bt not in VALID_ISOBMFF_BOXES:
                        break
                    bs = struct.unpack(">Q", hdr[8:16])[0] if (s32 == 1 and len(hdr) >= 16) else s32
                    if bs < 8 or cur + bs > fsize + 65536:
                        break
                    seen.add(bt)
                    cur += bs
                    boxes += 1
                return (b"mdat" in seen) and (b"moov" in seen or b"moof" in seen)
    except Exception:
        return False
    return True


# ==============================================================================
# Stage 2: Strict Streaming Carvers (up to 64 GB Video, Zero Broken Files)
# ==============================================================================

def extract_exif_year_month(jpeg_bytes: bytes) -> str:
    m = re.search(rb"(20\d{2}|19\d{2}):(0[1-9]|1[0-2]):(0[1-9]|[12]\d|3[01])", jpeg_bytes[:65536])
    if m:
        return f"{m.group(1).decode()}-{m.group(2).decode()}"
    return "Без_даты"


def extract_mp4_year_month(header_bytes: bytes) -> str:
    idx = header_bytes.find(b"mvhd")
    if idx == -1 or idx + 20 > len(header_bytes):
        return "Без_даты"
    try:
        version = header_bytes[idx + 4]
        if version == 0:
            ctime = struct.unpack(">I", header_bytes[idx + 8 : idx + 12])[0]
        elif version == 1 and idx + 24 <= len(header_bytes):
            ctime = struct.unpack(">Q", header_bytes[idx + 8 : idx + 16])[0]
        else:
            return "Без_даты"
        unix_ts = ctime - 2082844800
        if 946684800 <= unix_ts <= 2208988800:
            dt = datetime.datetime.utcfromtimestamp(unix_ts)
            return f"{dt.year:04d}-{dt.month:02d}"
    except Exception:
        pass
    return "Без_даты"


def extract_embedded_jpeg_preview(source, is_jpeg_source: bool = True):
    """
    Extracts the largest intact, standalone JPEG preview embedded inside:
    - a half-overwritten JPEG's EXIF APP1 block (so the user can open & zoom it without turning gray!), or
    - a Nikon/Canon/Sony RAW file (.nef/.cr2/.dng/.arw) which embeds a crisp high-res JPEG preview.
    """
    try:
        if isinstance(source, (bytes, bytearray)):
            buf = bytes(source[: 2 * 1024 * 1024])
        else:
            with open(source, "rb") as sf:
                buf = sf.read(2 * 1024 * 1024)
    except OSError:
        return None

    if len(buf) < 1024:
        return None

    best_jpg = None
    search_pos = 2 if is_jpeg_source else 0
    attempts = 0
    n = len(buf)

    while search_pos < n - 512 and attempts < 24:
        idx = buf.find(b"\xff\xd8\xff", search_pos)
        if idx == -1:
            break
        attempts += 1
        # Validate candidate embedded JPEG cleanly
        res = carve_strict_jpeg(io.BytesIO(buf[idx:]), 0, min_bytes=1024, min_dim=32)
        if res:
            end_len, payload, _ = res
            if best_jpg is None or len(payload) > len(best_jpg):
                best_jpg = payload
            search_pos = idx + max(4, end_len)
        else:
            search_pos = idx + 3

    return best_jpg


def _parse_strict_jpeg_buffer(buf: bytes, start: int, min_bytes: int, min_dim: int):
    """
    Fast zero-copy JPEG marker walker on an in-memory buffer.
    Returns (end_rel_len, payload, exif_ym) on valid JPEG,
    'NEED_MORE' if truncated at buffer edge, or None if invalid/corrupted.
    """
    n = len(buf)
    if n - start < 512 or buf[start : start + 2] != b"\xff\xd8":
        return None
    if buf[start + 2] != 0xff or buf[start + 3] not in (0xe0, 0xe1, 0xe2, 0xdb, 0xfe, 0xc0, 0xc2):
        return None

    pos = start + 2
    max_pos = min(n, start + 20 * 1024 * 1024)
    has_sof = False
    has_sos = False

    while pos + 4 <= max_pos:
        if buf[pos] != 0xff:
            return None
        while pos < max_pos and buf[pos] == 0xff:
            pos += 1
        if pos >= max_pos:
            return "NEED_MORE" if max_pos == n else None
        marker = buf[pos]
        pos += 1
        if marker == 0xd9:
            return None
        if marker == 0x01 or (0xd0 <= marker <= 0xd7):
            continue
        if pos + 2 > max_pos:
            return "NEED_MORE" if max_pos == n else None
        seg_len = (buf[pos] << 8) | buf[pos + 1]
        if seg_len < 2:
            return None
        if pos + seg_len > max_pos:
            return "NEED_MORE" if max_pos == n else None
        if marker in (0xc0, 0xc1, 0xc2) and seg_len >= 7:
            h = (buf[pos + 3] << 8) | buf[pos + 4]
            w = (buf[pos + 5] << 8) | buf[pos + 6]
            if w < min_dim or h < min_dim or w > 30000 or h > 30000:
                return None
            has_sof = True
        if marker == 0xda:
            has_sos = True
            pos += seg_len
            break
        pos += seg_len

    if not (has_sof and has_sos):
        return "NEED_MORE" if pos >= n - 4 else None

    while True:
        idx = buf.find(b"\xff", pos, max_pos)
        if idx == -1 or idx + 1 >= max_pos:
            return "NEED_MORE" if max_pos == n else None
        nxt = buf[idx + 1]
        if nxt == 0x00 or (0xd0 <= nxt <= 0xd7) or nxt == 0xff:
            pos = idx + 2
            continue
        if nxt == 0xd9:
            end_len = (idx + 2) - start
            if end_len < min_bytes:
                return None
            payload = buf[start : idx + 2]
            return end_len, payload, extract_exif_year_month(payload)
        if nxt in (0xc4, 0xdb, 0xdd, 0xda, 0xe0, 0xe1, 0xfe):
            if idx + 4 > max_pos:
                return "NEED_MORE" if max_pos == n else None
            seg_len = (buf[idx + 2] << 8) | buf[idx + 3]
            if seg_len < 2:
                return None
            if idx + 2 + seg_len > max_pos:
                return "NEED_MORE" if max_pos == n else None
            pos = idx + 2 + seg_len
            continue
        return None


def carve_strict_jpeg(f, abs_offset: int, min_bytes: int = 8192, min_dim: int = 64, mem_buf=None, mem_off: int = 0):
    """
    Walk real JPEG markers (SOI -> SOF -> SOS -> entropy scan -> EOI).
    Uses in-RAM mem_buf first (0 disk seeks!), falling back to incremental disk reads (4 MB -> 20 MB)
    only when a photo spans across the 16 MB sequential block boundary!
    """
    if mem_buf is not None:
        r = _parse_strict_jpeg_buffer(mem_buf, mem_off, min_bytes, min_dim)
        if r is None:
            return None
        if r != "NEED_MORE":
            return abs_offset + r[0], r[1], r[2]

    # Incremental disk read (4 MB covers 95% of photos without wasting 20 MB seeks!)
    f.seek(abs_offset)
    buf = f.read(4 * 1024 * 1024)
    r = _parse_strict_jpeg_buffer(buf, 0, min_bytes, min_dim)
    if r == "NEED_MORE" and len(buf) == 4 * 1024 * 1024:
        buf += f.read(16 * 1024 * 1024)
        r = _parse_strict_jpeg_buffer(buf, 0, min_bytes, min_dim)
    if r is None or r == "NEED_MORE":
        return None
    return abs_offset + r[0], r[1], r[2]


def carve_strict_png(f, abs_offset: int, mem_buf=None, mem_off: int = 0):
    if mem_buf is not None and len(mem_buf) - mem_off >= 33:
        pos = mem_off
        end_lim = len(mem_buf)
        if mem_buf[pos : pos + 8] == b"\x89PNG\r\n\x1a\n":
            pos += 8
            seen_ihdr = False
            ok_in_mem = True
            while pos + 12 <= end_lim and (pos - mem_off) < MAX_PHOTO_SIZE:
                length, ctype = struct.unpack_from(">I4s", mem_buf, pos)
                if length > 32 * 1024 * 1024 or not all(65 <= b <= 90 or 97 <= b <= 122 for b in ctype):
                    return None
                if pos + 12 + length > end_lim:
                    ok_in_mem = False
                    break
                body = mem_buf[pos + 8 : pos + 8 + length]
                crc_exp = struct.unpack_from(">I", mem_buf, pos + 8 + length)[0]
                if (zlib.crc32(ctype + body) & 0xffffffff) != crc_exp:
                    return None
                if not seen_ihdr:
                    if ctype != b"IHDR" or length != 13:
                        return None
                    w, h = struct.unpack(">II", body[:8])
                    if w < 32 or h < 32 or w > 30000 or h > 30000:
                        return None
                    seen_ihdr = True
                pos += 12 + length
                if ctype == b"IEND":
                    total = pos - mem_off
                    return (abs_offset + total, mem_buf[mem_off:pos]) if total >= 512 else None
            if ok_in_mem:
                return None

    f.seek(abs_offset)
    sig = f.read(8)
    if sig != b"\x89PNG\r\n\x1a\n":
        return None
    chunks = [sig]
    total = 8
    seen_ihdr = False
    while total < MAX_PHOTO_SIZE:
        hdr = f.read(8)
        if len(hdr) < 8:
            return None
        length, ctype = struct.unpack(">I4s", hdr)
        if length > 32 * 1024 * 1024 or not all(65 <= b <= 90 or 97 <= b <= 122 for b in ctype):
            return None
        body_crc = f.read(length + 4)
        if len(body_crc) < length + 4:
            return None
        body = body_crc[:length]
        if (zlib.crc32(ctype + body) & 0xffffffff) != struct.unpack(">I", body_crc[length:])[0]:
            return None
        if not seen_ihdr:
            if ctype != b"IHDR" or length != 13:
                return None
            w, h = struct.unpack(">II", body[:8])
            if w < 32 or h < 32 or w > 30000 or h > 30000:
                return None
            seen_ihdr = True
        chunks.append(hdr)
        chunks.append(body_crc)
        total += 8 + length + 4
        if ctype == b"IEND":
            return (abs_offset + total, b"".join(chunks)) if total >= 512 else None
    return None


def carve_isobmff_64gb(f, abs_offset: int, out_path_fn, stop_flag, check_free_space, seen_fingerprints: set):
    """
    Streams & validates MP4 / MOV / M4V / 3GP / HEIC up to 64 GB with full 64-bit box support!
    """
    f.seek(abs_offset)
    first = f.read(32)
    if len(first) < 16 or first[4:8] != b"ftyp":
        return None
    ftyp_size = struct.unpack(">I", first[0:4])[0]
    if ftyp_size < 16 or ftyp_size > 256:
        return None

    brand = first[8:12]
    is_heic = brand in HEIC_BRANDS
    is_video = brand in VIDEO_BRANDS
    if not (is_heic or is_video):
        f.seek(abs_offset)
        ftyp_raw = f.read(ftyp_size)
        compat = [ftyp_raw[i : i + 4] for i in range(16, len(ftyp_raw) - 3, 4)]
        if any(b in HEIC_BRANDS for b in compat):
            is_heic = True
        elif any(b in VIDEO_BRANDS for b in compat):
            is_video = True
        else:
            return None

    ext = "heic" if is_heic else ("mov" if brand == b"qt  " else "mp4")

    cur = abs_offset
    seen_boxes = set()
    date_folder = "Без_даты"
    box_count = 0

    while cur - abs_offset < MAX_VIDEO_SIZE and box_count < 256:
        if stop_flag.is_set():
            return None
        f.seek(cur)
        hdr = f.read(16)
        if len(hdr) < 8:
            break
        size32, btype = struct.unpack(">I4s", hdr[:8])
        if btype not in VALID_ISOBMFF_BOXES:
            break
        if size32 == 1:
            if len(hdr) < 16:
                break
            box_size = struct.unpack(">Q", hdr[8:16])[0]
        elif size32 == 0:
            break
        else:
            box_size = size32
        if box_size < 8 or (cur - abs_offset) + box_size > MAX_VIDEO_SIZE:
            break
        seen_boxes.add(btype)
        if btype == b"moov" and date_folder == "Без_даты" and box_size <= 16 * 1024 * 1024:
            f.seek(cur)
            date_folder = extract_mp4_year_month(f.read(min(box_size, 512 * 1024)))
        cur += box_size
        box_count += 1

    total_size = cur - abs_offset
    if is_heic:
        if b"meta" not in seen_boxes or total_size < 4096:
            return None
    else:
        if b"mdat" not in seen_boxes or (b"moov" not in seen_boxes and b"moof" not in seen_boxes):
            return None
        if total_size < 16384:
            return None

    fp = hashlib.md5(first[:32] + str(total_size).encode()).hexdigest()
    if fp in seen_fingerprints:
        return abs_offset + total_size, ext, total_size, is_heic, date_folder, None  # Skip already recovered!

    if not check_free_space(total_size):
        stop_flag.set()
        return None

    dest_path = out_path_fn("Фото" if is_heic else "Видео", date_folder, ext, "")
    f.seek(abs_offset)
    remaining = total_size
    try:
        with open(dest_path, "wb") as wf:
            while remaining > 0 and not stop_flag.is_set():
                chunk = f.read(min(STREAM_COPY_CHUNK, remaining))
                if not chunk:
                    break
                wf.write(chunk)
                remaining -= len(chunk)
        if remaining > 0:
            os.remove(dest_path)
            return None
    except OSError:
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                pass
        return None

    seen_fingerprints.add(fp)
    return abs_offset + total_size, ext, total_size, is_heic, date_folder, dest_path


def carve_riff_media(f, abs_offset: int, out_path_fn, stop_flag, check_free_space, seen_fingerprints: set):
    """Handles AVI video, WAV audio, and WebP photos using exact RIFF chunk size."""
    f.seek(abs_offset)
    hdr = f.read(32)
    if len(hdr) < 16 or hdr[0:4] != b"RIFF":
        return None
    riff_size = struct.unpack("<I", hdr[4:8])[0]
    kind = hdr[8:12]
    if kind not in (b"AVI ", b"WAVE", b"WEBP"):
        return None
    total_size = riff_size + 8
    if total_size < 2048 or total_size > MAX_VIDEO_SIZE:
        return None
    if kind == b"AVI " and hdr[12:16] != b"LIST":
        return None
    if kind == b"WEBP" and total_size > MAX_PHOTO_SIZE:
        return None

    ext = "avi" if kind == b"AVI " else ("wav" if kind == b"WAVE" else "webp")
    cat = "Видео" if ext == "avi" else ("Аудио" if ext == "wav" else "Фото")
    sub = "Без_даты" if cat in ("Видео", "Фото") else ""

    fp = hashlib.md5(hdr[:32] + str(total_size).encode()).hexdigest()
    if fp in seen_fingerprints:
        return abs_offset + total_size, ext, total_size, cat, None

    if not check_free_space(total_size):
        stop_flag.set()
        return None

    dest_path = out_path_fn(cat, sub, ext, "")
    f.seek(abs_offset)
    remaining = total_size
    try:
        with open(dest_path, "wb") as wf:
            while remaining > 0 and not stop_flag.is_set():
                chunk = f.read(min(STREAM_COPY_CHUNK, remaining))
                if not chunk:
                    break
                wf.write(chunk)
                remaining -= len(chunk)
        if remaining > 0:
            os.remove(dest_path)
            return None
    except OSError:
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                pass
        return None

    seen_fingerprints.add(fp)
    return abs_offset + total_size, ext, total_size, cat, dest_path


def _read_ebml_vint(data: bytes, pos: int):
    if pos >= len(data):
        return None, 0
    first = data[pos]
    if first == 0:
        return None, 0
    length = 1
    mask = 0x80
    while (first & mask) == 0 and length < 8:
        mask >>= 1
        length += 1
    if pos + length > len(data):
        return None, 0
    val = first & (mask - 1)
    for i in range(1, length):
        val = (val << 8) | data[pos + i]
    return val, length


def carve_ebml_mkv_webm(f, abs_offset: int, out_path_fn, stop_flag, check_free_space, seen_fingerprints: set):
    """Streams & validates MKV / WebM video containers via EBML Header + Segment VINT size."""
    f.seek(abs_offset)
    hdr = f.read(128)
    if len(hdr) < 32 or hdr[0:4] != b"\x1a\x45\xdf\xa3":
        return None
    ebml_size, vint_len = _read_ebml_vint(hdr, 4)
    if not ebml_size or ebml_size > 128:
        return None
    ebml_end = 4 + vint_len + ebml_size
    if ebml_end + 12 > len(hdr):
        return None
    ebml_body = hdr[4 + vint_len : ebml_end]
    if b"webm" in ebml_body:
        ext = "webm"
    elif b"matroska" in ebml_body:
        ext = "mkv"
    else:
        return None

    # Segment element ID: 0x18 0x53 0x80 0x67
    if hdr[ebml_end : ebml_end + 4] != b"\x18\x53\x80\x67":
        return None
    seg_size, seg_vlen = _read_ebml_vint(hdr, ebml_end + 4)
    if not seg_size or seg_size < 8192 or seg_size > MAX_VIDEO_SIZE:
        return None
    total_size = ebml_end + 4 + seg_vlen + seg_size
    if total_size > MAX_VIDEO_SIZE:
        return None

    fp = hashlib.md5(hdr[:32] + str(total_size).encode()).hexdigest()
    if fp in seen_fingerprints:
        return abs_offset + total_size, ext, total_size, None

    if not check_free_space(total_size):
        stop_flag.set()
        return None

    dest_path = out_path_fn("Видео", "Без_даты", ext, "")
    f.seek(abs_offset)
    remaining = total_size
    try:
        with open(dest_path, "wb") as wf:
            while remaining > 0 and not stop_flag.is_set():
                chunk = f.read(min(STREAM_COPY_CHUNK, remaining))
                if not chunk:
                    break
                wf.write(chunk)
                remaining -= len(chunk)
        if remaining > 0:
            os.remove(dest_path)
            return None
    except OSError:
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                pass
        return None

    seen_fingerprints.add(fp)
    return abs_offset + total_size, ext, total_size, dest_path


def carve_strict_pdf(f, abs_offset: int, mem_buf=None, mem_off: int = 0):
    if mem_buf is not None:
        sub_end = min(len(mem_buf), mem_off + 25 * 1024 * 1024)
        if mem_buf[mem_off : mem_off + 7] in (b"%PDF-1.", b"%PDF-2."):
            eof = mem_buf.find(b"%%EOF", mem_off + 64, sub_end)
            if eof != -1:
                end = eof + 5
                while end < sub_end and mem_buf[end : end + 1] in (b"\r", b"\n"):
                    end += 1
                payload = mem_buf[mem_off:end]
                if b"/Root" in payload or b"xref" in payload:
                    return abs_offset + (end - mem_off), payload
                return None
            if sub_end - mem_off >= 25 * 1024 * 1024:
                return None

    f.seek(abs_offset)
    buf = f.read(4 * 1024 * 1024)
    if not (buf.startswith(b"%PDF-1.") or buf.startswith(b"%PDF-2.")):
        return None
    eof = buf.find(b"%%EOF", 64)
    if eof == -1 and len(buf) == 4 * 1024 * 1024:
        buf += f.read(21 * 1024 * 1024)
        eof = buf.find(b"%%EOF", 64)
    if eof == -1:
        return None
    end = eof + 5
    while end < len(buf) and buf[end : end + 1] in (b"\r", b"\n"):
        end += 1
    payload = buf[:end]
    if b"/Root" not in payload and b"xref" not in payload:
        return None
    return abs_offset + end, payload


def carve_strict_zip(f, abs_offset: int, mem_buf=None, mem_off: int = 0):
    buf = None
    if mem_buf is not None and mem_buf[mem_off : mem_off + 4] == b"PK\x03\x04":
        sub_end = min(len(mem_buf), mem_off + 30 * 1024 * 1024)
        eocd = mem_buf.find(b"PK\x05\x06", mem_off + 30, sub_end)
        if eocd != -1 and eocd + 22 <= sub_end:
            comment_len = struct.unpack_from("<H", mem_buf, eocd + 20)[0]
            end = eocd + 22 + comment_len
            if end <= sub_end:
                buf = mem_buf[mem_off:end]

    if buf is None:
        f.seek(abs_offset)
        raw = f.read(4 * 1024 * 1024)
        if not raw.startswith(b"PK\x03\x04"):
            return None
        eocd = raw.find(b"PK\x05\x06", 30)
        if eocd == -1 and len(raw) == 4 * 1024 * 1024:
            raw += f.read(26 * 1024 * 1024)
            eocd = raw.find(b"PK\x05\x06", 30)
        if eocd == -1 or eocd + 22 > len(raw):
            return None
        comment_len = struct.unpack("<H", raw[eocd + 20 : eocd + 22])[0]
        end = eocd + 22 + comment_len
        if end > len(raw):
            return None
        buf = raw[:end]

    head = buf[:8192]
    if b"word/" in head:
        ext, cat = "docx", "Документы"
    elif b"xl/" in head:
        ext, cat = "xlsx", "Документы"
    elif b"ppt/" in head:
        ext, cat = "pptx", "Документы"
    else:
        ext, cat = "zip", "Архивы"
    try:
        with zipfile.ZipFile(io.BytesIO(buf), "r") as zf:
            if len(zf.namelist()) == 0:
                return None
    except Exception:
        return None
    return abs_offset + len(buf), buf, ext, cat


def build_block_sig_regex(want_cats: set):
    """Compile ONE C-speed regex matching only selected file types (~2000 MB/s scan speed!)."""
    parts = []
    if "Видео" in want_cats or "Фото" in want_cats:
        parts.append(b"ftyp")
    if "Видео" in want_cats:
        parts.append(b"\x1a\x45\xdf\xa3")
    if "Видео" in want_cats or "Фото" in want_cats or "Аудио" in want_cats:
        parts.append(b"RIFF")
    if "Фото" in want_cats:
        parts.append(b"\xff\xd8\xff[\xe0\xe1\xe2\xdb\xfe\xc0\xc2]")
        parts.append(b"\x89PNG\r\n\x1a\n")
    if "Документы" in want_cats:
        parts.append(b"%PDF-[12]\\.")
    if "Документы" in want_cats or "Архивы" in want_cats:
        parts.append(b"PK\x03\x04")
    if "Архивы" in want_cats:
        parts.append(b"7z\xbc\xaf\x27\x1c")
    if not parts:
        return None
    return re.compile(b"|".join(parts))


def carve_strict_7z(f, abs_offset: int):
    """7-Zip stores exact NextHeaderOffset + NextHeaderSize right in its 32-byte signature header!"""
    f.seek(abs_offset)
    hdr = f.read(32)
    if len(hdr) < 32 or hdr[0:6] != b"7z\xbc\xaf\x27\x1c":
        return None
    next_off, next_size = struct.unpack("<QQ", hdr[12:28])
    total = 32 + next_off + next_size
    if total < 64 or total > MAX_DOC_SIZE:
        return None
    f.seek(abs_offset)
    payload = f.read(total)
    if len(payload) < total:
        return None
    return abs_offset + total, payload


def get_file_date_folder(filepath: str) -> str:
    try:
        ext = os.path.splitext(filepath)[1].lower()
        if ext in (".jpg", ".jpeg"):
            with open(filepath, "rb") as f:
                ym = extract_exif_year_month(f.read(65536))
                if ym != "Без_даты":
                    return ym
        mtime = os.path.getmtime(filepath)
        dt = datetime.datetime.fromtimestamp(mtime)
        if 2000 <= dt.year <= 2040:
            return f"{dt.year:04d}-{dt.month:02d}"
    except Exception:
        pass
    return "Без_даты"


# ==============================================================================
# Sector-Aligned Raw Device Reader (Prevents Windows Errno 22 on Unaligned Seeks)
# ==============================================================================

class SectorAlignedReader:
    """
    Wraps raw Windows volumes (\\\\.\\E:, \\\\.\\PhysicalDriveN) and disk images so ANY
    arbitrary seek() or read() size automatically aligns to 4096-byte sector boundaries.
    """

    def __init__(self, path: str, align: int = 4096, total_size: int = 0):
        self.path = path
        self.align = align
        self.total_size = int(total_size or 0)
        self.is_raw_win = sys.platform.startswith("win") and path.startswith("\\\\.\\")
        self._raw = open(path, "rb", buffering=0 if self.is_raw_win else -1)
        self._pos = 0
        self._cache_start = -1
        self._cache_data = b""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def close(self):
        try:
            self._raw.close()
        except OSError:
            pass

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_SET:
            self._pos = max(0, int(offset))
        elif whence == os.SEEK_CUR:
            self._pos = max(0, self._pos + int(offset))
        elif whence == os.SEEK_END:
            if not self.is_raw_win:
                self._raw.seek(offset, os.SEEK_END)
                self._pos = self._raw.tell()
            else:
                sz = self.total_size or get_source_total_size(self.path)
                self._pos = max(0, sz + int(offset))
        return self._pos

    def read(self, n: int = -1) -> bytes:
        if self.total_size > 0 and self._pos >= self.total_size:
            return b""
        if not self.is_raw_win:
            self._raw.seek(self._pos)
            data = self._raw.read(n) if n >= 0 else self._raw.read()
            self._pos += len(data)
            return data

        if n <= 0:
            return b""

        # Fast path: serve small reads (e.g. MP4 box headers, PNG chunks) from 64 KB sector cache
        if (
            self._cache_start >= 0
            and self._pos >= self._cache_start
            and self._pos + n <= self._cache_start + len(self._cache_data)
        ):
            rel = self._pos - self._cache_start
            out = self._cache_data[rel : rel + n]
            self._pos += len(out)
            return out

        a = self.align
        aligned_start = (self._pos // a) * a
        lead = self._pos - aligned_start
        # For small reads (< 64 KB), prefetch a 64 KB aligned window to cache sequential headers
        fetch_len = max(65536, ((lead + n + a - 1) // a) * a) if n < 65536 else ((lead + n + a - 1) // a) * a
        if self.total_size > 0 and aligned_start + fetch_len > self.total_size:
            avail = ((self.total_size - aligned_start) // a) * a
            if avail <= 0:
                return b""
            fetch_len = avail

        self._raw.seek(aligned_start)
        raw_buf = self._raw.read(fetch_len)
        if not raw_buf:
            return b""

        if len(raw_buf) <= 262144:
            self._cache_start = aligned_start
            self._cache_data = raw_buf

        out = raw_buf[lead : lead + n]
        self._pos += len(out)
        return out


def enable_hidpi():
    """Enable crisp HiDPI rendering on Windows 10/11 displays."""
    if sys.platform.startswith("win"):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass



# ==============================================================================
# Modern Dark Offline UI (VerniFile v4.0 — Sleek Graphite Dark Theme, Zero Deps)
# ==============================================================================


class _NeverHitPermissionError(Exception):
    pass


def is_admin() -> bool:
    """Return True if running with elevated privileges (Windows Admin or Unix root)."""
    if sys.platform.startswith("win"):
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def relaunch_as_admin() -> bool:
    """Relaunch VerniFile v5 elevated on Windows via UAC so raw disk / NTFS $MFT recovery works."""
    if not sys.platform.startswith("win"):
        return False
    try:
        if getattr(sys, "frozen", False):
            exe = sys.executable
            params = " ".join(f'"{a}"' for a in sys.argv[1:])
        else:
            exe = sys.executable
            script = os.path.abspath(sys.argv[0])
            params = " ".join([f'"{script}"'] + [f'"{a}"' for a in sys.argv[1:]])
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return int(ret) > 32
    except Exception:
        return False


def parse_windows_recycle_i_file(i_path: str):
    """
    Parse Windows $Recycle.Bin $I metadata file (Win7/8 v1 & Win10/11 v2)
    to recover the exact original filename and deletion date of the paired $R file.
    """
    try:
        with open(i_path, "rb") as f:
            data = f.read(4096)
        if len(data) < 28:
            return "", ""
        ver = struct.unpack_from("<Q", data, 0)[0]
        del_ft = struct.unpack_from("<Q", data, 16)[0]
        date_sub = ""
        if del_ft > 116444736000000000:
            try:
                unix_ts = (del_ft - 116444736000000000) / 10_000_000.0
                dt = datetime.datetime.fromtimestamp(unix_ts)
                if 2000 <= dt.year <= 2035:
                    date_sub = f"{dt.year:04d}-{dt.month:02d}"
            except Exception:
                pass
        if ver == 2 and len(data) >= 30:
            name_chars = struct.unpack_from("<I", data, 24)[0]
            raw_name = data[28 : 28 + min(name_chars, 520) * 2]
        else:
            raw_name = data[24:]
        orig_path = raw_name.decode("utf-16-le", errors="ignore").split("\x00", 1)[0].strip()
        return orig_path, date_sub
    except Exception:
        return "", ""


def pick_safe_default_output_dir(src_mount: str = "") -> str:
    """
    Automatically choose a safe destination folder on a DIFFERENT drive from src_mount
    so users never overwrite deleted data on the drive being scanned.
    """
    home_default = os.path.join(os.path.expanduser("~"), "Lazarus_Recovered")
    if not sys.platform.startswith("win") or not src_mount:
        return home_default
    src_drive = os.path.splitdrive(os.path.abspath(src_mount))[0].upper()
    home_drive = os.path.splitdrive(os.path.abspath(home_default))[0].upper()
    if not src_drive or home_drive != src_drive:
        return home_default
    # Source is on the same drive as Home (e.g. scanning C:!) -> pick another fixed/removable drive with max free space
    best_drive = ""
    best_free = 0
    try:
        k32 = ctypes.windll.kernel32
        bm = k32.GetLogicalDrives()
        for i in range(26):
            if not (bm & (1 << i)):
                continue
            letter = chr(ord("A") + i)
            drv = f"{letter}:"
            if drv == src_drive:
                continue
            root_p = f"{letter}:\\"
            if k32.GetDriveTypeW(root_p) not in (2, 3):
                continue
            try:
                free_b = shutil.disk_usage(root_p).free
                if free_b > best_free and free_b > 512 * 1024 * 1024:
                    best_free = free_b
                    best_drive = root_p
            except OSError:
                pass
    except Exception:
        pass
    if best_drive:
        return os.path.join(best_drive, "Lazarus_Recovered")
    return home_default


def _apply_win_dark_titlebar(root: tk.Tk, dark: bool = True):
    if not sys.platform.startswith("win"):
        return
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

        wid = root.winfo_id()
        hwnd = user32.GetParent(wid) or wid
        val = ctypes.c_int(1 if dark else 0)
        res = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        if res != 0:
            dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


# ==============================================================================
# Лазарь v8.0 — Unified Monochrome Terminal UI (coren33.com Design System)
# ==============================================================================

class VerniFileV5App:
    # Exact coren33.com monochrome terminal palettes (dark & light)
    THEMES = {
        "dark": {
            "BG_CANVAS": "#050505",
            "BG_SURFACE": "#050505",
            "BG_CARD": "#050505",
            "BG_CARD_HOVER": "#141414",
            "BG_ELEVATED": "#141414",
            "BG_SUBTLE": "#0D0D0D",
            "BORDER": "#3A3A3A",
            "BORDER_STRONG": "#FFFFFF",
            "TEXT_PRIMARY": "#FFFFFF",
            "TEXT_SECONDARY": "#E8E8E8",
            "TEXT_MUTED": "#8E8E8E",
            "ACCENT": "#FFFFFF",
            "ACCENT_FG": "#050505",
            "ACCENT_HOVER": "#050505",
            "ACCENT_SOFT": "#FFFFFF",
            "ACCENT_TEXT": "#050505",
            "GREEN": "#FFFFFF",
            "GREEN_BG": "#141414",
            "GREEN_HOVER": "#FFFFFF",
            "GREEN_TEXT": "#FFFFFF",
            "AMBER": "#FFFFFF",
            "AMBER_BG": "#141414",
            "AMBER_TEXT": "#FFFFFF",
            "PURPLE": "#8E8E8E",
            "PURPLE_BG": "#141414",
            "PURPLE_TEXT": "#E8E8E8",
            "RED_BG": "#050505",
            "RED_HOVER": "#DC2626",
            "RED_BORDER": "#EF4444",
            "RED_TEXT": "#FCA5A5",
            "DISABLED_BG": "#141414",
            "DISABLED_FG": "#525252",
            "DISABLED_BORDER": "#2A2A2A",
        },
        "light": {
            "BG_CANVAS": "#FFFFFF",
            "BG_SURFACE": "#FFFFFF",
            "BG_CARD": "#FFFFFF",
            "BG_CARD_HOVER": "#F2F2F2",
            "BG_ELEVATED": "#F2F2F2",
            "BG_SUBTLE": "#F7F7F7",
            "BORDER": "#C9C9C9",
            "BORDER_STRONG": "#050505",
            "TEXT_PRIMARY": "#050505",
            "TEXT_SECONDARY": "#171717",
            "TEXT_MUTED": "#696969",
            "ACCENT": "#050505",
            "ACCENT_FG": "#FFFFFF",
            "ACCENT_HOVER": "#FFFFFF",
            "ACCENT_SOFT": "#050505",
            "ACCENT_TEXT": "#FFFFFF",
            "GREEN": "#050505",
            "GREEN_BG": "#F2F2F2",
            "GREEN_HOVER": "#050505",
            "GREEN_TEXT": "#050505",
            "AMBER": "#050505",
            "AMBER_BG": "#F2F2F2",
            "AMBER_TEXT": "#050505",
            "PURPLE": "#696969",
            "PURPLE_BG": "#F2F2F2",
            "PURPLE_TEXT": "#171717",
            "RED_BG": "#FFFFFF",
            "RED_HOVER": "#B91C1C",
            "RED_BORDER": "#DC2626",
            "RED_TEXT": "#B91C1C",
            "DISABLED_BG": "#F2F2F2",
            "DISABLED_FG": "#A3A3A3",
            "DISABLED_BORDER": "#D4D4D4",
        },
        "matrix": {
            "BG_CANVAS": "#030804",
            "BG_SURFACE": "#030804",
            "BG_CARD": "#030804",
            "BG_CARD_HOVER": "#09170D",
            "BG_ELEVATED": "#08140B",
            "BG_SUBTLE": "#061008",
            "BORDER": "#184226",
            "BORDER_STRONG": "#00FF66",
            "TEXT_PRIMARY": "#00FF66",
            "TEXT_SECONDARY": "#C8F7D6",
            "TEXT_MUTED": "#5C9E70",
            "ACCENT": "#00FF66",
            "ACCENT_FG": "#030804",
            "ACCENT_HOVER": "#030804",
            "ACCENT_SOFT": "#00FF66",
            "ACCENT_TEXT": "#030804",
            "GREEN": "#00FF66",
            "GREEN_BG": "#08140B",
            "GREEN_HOVER": "#00FF66",
            "GREEN_TEXT": "#00FF66",
            "AMBER": "#00FF66",
            "AMBER_BG": "#08140B",
            "AMBER_TEXT": "#00FF66",
            "PURPLE": "#5C9E70",
            "PURPLE_BG": "#08140B",
            "PURPLE_TEXT": "#C8F7D6",
            "RED_BG": "#030804",
            "RED_HOVER": "#DC2626",
            "RED_BORDER": "#EF4444",
            "RED_TEXT": "#FCA5A5",
            "DISABLED_BG": "#08140B",
            "DISABLED_FG": "#2C5E3B",
            "DISABLED_BORDER": "#14331E",
        },
    }

    BG_CANVAS = "#050505"
    BG_SURFACE = "#050505"
    BG_CARD = "#050505"
    BG_CARD_HOVER = "#141414"
    BG_ELEVATED = "#141414"
    BG_SUBTLE = "#0D0D0D"
    BORDER = "#3A3A3A"
    BORDER_STRONG = "#FFFFFF"
    TEXT_PRIMARY = "#FFFFFF"
    TEXT_SECONDARY = "#E8E8E8"
    TEXT_MUTED = "#8E8E8E"
    ACCENT = "#FFFFFF"
    ACCENT_FG = "#050505"
    ACCENT_HOVER = "#050505"
    ACCENT_SOFT = "#FFFFFF"
    ACCENT_TEXT = "#050505"
    GREEN = "#FFFFFF"
    GREEN_BG = "#141414"
    GREEN_HOVER = "#FFFFFF"
    GREEN_TEXT = "#FFFFFF"
    AMBER = "#FFFFFF"
    AMBER_BG = "#141414"
    AMBER_TEXT = "#FFFFFF"
    PURPLE = "#8E8E8E"
    PURPLE_BG = "#141414"
    PURPLE_TEXT = "#E8E8E8"
    RED_BG = "#050505"
    RED_HOVER = "#DC2626"
    RED_BORDER = "#EF4444"
    RED_TEXT = "#FCA5A5"
    DISABLED_BG = "#141414"
    DISABLED_FG = "#525252"
    DISABLED_BORDER = "#2A2A2A"

    THEME_ORDER = ("dark", "matrix", "light")
    THEME_LABELS = {"dark": "◐ DARK", "matrix": "◐ MATRIX", "light": "◐ LIGHT"}

    def _apply_theme_tokens(self, mode: str):
        self._theme_mode = mode if mode in self.THEMES else "dark"
        palette = self.THEMES[self._theme_mode]
        for k, v in palette.items():
            setattr(self, k, v)

    def __init__(self, root: tk.Tk):
        self.root = root
        self._apply_theme_tokens("dark")
        self.os_name = (
            "Windows" if sys.platform.startswith("win")
            else "macOS" if sys.platform == "darwin"
            else "Linux"
        )
        # Unified coren33.com monospace typography across every control
        mono = (
            "Consolas" if sys.platform.startswith("win")
            else "Menlo" if sys.platform == "darwin"
            else "DejaVu Sans Mono"
        )
        self.ui_font = mono
        self.mono_font = mono
        self.root.title(f"ЛАЗАРЬ // v{VERSION}")
        self.root.geometry("1040x710")
        self.root.minsize(860, 580)
        self.root.configure(bg=self.BG_CANVAS)

        self._set_custom_icon()

        self.stop_flag = threading.Event()
        self.pause_event = threading.Event()
        self.is_scanning = False
        self.sources = []
        self.selected_source = None
        self._active_screen = "home"
        self.last_win_bitmask = get_windows_logical_bitmask()
        self._ui_queue = queue.Queue()
        self._filters_open = False
        self._refresh_gen = 0
        self._is_elevated = is_admin()
        self._active_filter_cat = "Все"
        self._recovered_items = []  # list of (full_path, rel_folder, fname, size_str, bucket)

        self.counts = _empty_counts_v4()
        self.found_count = 0
        self.skipped_broken = 0
        self.recovered_bytes = 0
        self.file_seq = 0
        self.last_out_dir = ""
        self._progress_pct = 0.0
        self._progress_done = False
        self._done_banner_text = ""
        self._row_index = 0

        self._init_vars()
        self._build_ui()

        # Defer all OS calls until AFTER mainloop paints the window (<50ms first paint!)
        self.root.after(40, self._drain_ui_queue)
        self.root.after(70, self._on_first_paint)
        self.root.after(2500, self._schedule_silent_hotplug_watch)

    def _init_vars(self):
        self.out_var = tk.StringVar(value=pick_safe_default_output_dir())
        self.status_var = tk.StringVar(value="> Готово к запуску. Нажмите «НАЧАТЬ ВОССТАНОВЛЕНИЕ».")
        self.pct_var = tk.StringVar(value="0%")
        self.summary_var = tk.StringVar(value="НАЙДЕНО: 0")
        self.home_status_var = tk.StringVar(value="ПОИСК НОСИТЕЛЕЙ...")
        self.ws_title_var = tk.StringVar(value="")

        self.opt_photos = tk.BooleanVar(value=True)
        self.opt_videos = tk.BooleanVar(value=True)
        self.opt_docs = tk.BooleanVar(value=True)
        self.opt_archives = tk.BooleanVar(value=True)
        self.opt_audio = tk.BooleanVar(value=True)
        self.opt_deep = tk.BooleanVar(value=True)
        self.opt_partials = tk.BooleanVar(value=True)

        self.opt_zone_messengers = tk.BooleanVar(value=True)
        self.opt_zone_camera = tk.BooleanVar(value=True)
        self.opt_zone_media = tk.BooleanVar(value=True)
        self.opt_zone_other_android = tk.BooleanVar(value=True)

    def _ui_post(self, fn, *args):
        """100% thread-safe UI dispatch: worker threads never touch Tkinter directly."""
        q = getattr(self, "_ui_queue", None)
        if q is not None:
            q.put((fn, args))
        else:
            try:
                self.root.after(0, fn, *args)
            except Exception:
                pass

    def _drain_ui_queue(self):
        q = getattr(self, "_ui_queue", None)
        if q is not None:
            processed = 0
            while processed < 120:
                try:
                    fn, args = q.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn(*args)
                except Exception:
                    pass
                processed += 1
        try:
            self.root.after(40, self._drain_ui_queue)
        except Exception:
            pass

    def _on_first_paint(self):
        _apply_win_dark_titlebar(self.root, dark=(self._theme_mode != "light"))
        # Instant (<5ms) Win32 local & USB drives appear immediately!
        fast = list_fast_local_sources()
        if fast:
            self._apply_sources(fast, initial=True)
        self.refresh_sources_async(initial=True)

    def _toggle_theme(self):
        """Cycle live coren33.com themes: dark (#050505) -> matrix (#030804 + #00FF66) -> light (#FFFFFF)."""
        idx = self.THEME_ORDER.index(self._theme_mode) if self._theme_mode in self.THEME_ORDER else 0
        next_mode = self.THEME_ORDER[(idx + 1) % len(self.THEME_ORDER)]
        self._apply_theme_tokens(next_mode)
        self.root.configure(bg=self.BG_CANVAS)
        _apply_win_dark_titlebar(self.root, dark=(self._theme_mode != "light"))
        self._set_custom_icon()

        # Snapshot live UI state before rebuilding widgets
        cur_screen = self._active_screen
        cur_src = self.selected_source
        cur_filters_open = self._filters_open
        cur_done_visible = bool(self._progress_done and self._done_banner_text)
        cur_pause_txt = self.pause_btn.cget("text") if hasattr(self, "pause_btn") else "ПАУЗА"

        if hasattr(self, "shell") and self.shell.winfo_exists():
            self.shell.destroy()

        self._build_ui()
        self._render_device_cards()

        if cur_screen == "workspace" and cur_src is not None:
            badge_txt, badge_bg, badge_fg, title, _ = self._source_visual_meta(cur_src)
            self.ws_badge.config(text=badge_txt, bg=badge_bg, fg=badge_fg)
            self.ws_title_var.set(title)
            self.home_frame.pack_forget()
            self.work_frame.pack(fill=tk.BOTH, expand=True)
            self._active_screen = "workspace"
            if cur_filters_open:
                self._filters_open = False
                self._toggle_filters()
            if cur_done_visible:
                self.done_label.config(text=self._done_banner_text)
                self.done_banner.pack(fill=tk.X, pady=(0, 14), before=self.setup_card)
        else:
            self._show_home_screen()

        # Restore button enablement & pause state accurately
        self._set_btn_enabled(self.start_btn, not self.is_scanning)
        self._set_btn_enabled(self.back_btn, not self.is_scanning)
        self._set_btn_enabled(self.pause_btn, self.is_scanning)
        self._set_btn_enabled(self.stop_btn, self.is_scanning)
        self._set_btn_enabled(self.open_btn, self.found_count > 0 or bool(self.last_out_dir))
        self.pause_btn.config(text=cur_pause_txt)

        # Repopulate results table & active category filter tab
        self._select_result_filter(self._active_filter_cat)
        self.root.after(20, self._draw_progress_bar)

    def _set_custom_icon(self):
        """Sharp square terminal icon (monochrome or phosphor Matrix green)."""
        try:
            img = tk.PhotoImage(width=32, height=32)
            bg = "#030804" if self._theme_mode == "matrix" else "#050505"
            fg = "#00FF66" if self._theme_mode == "matrix" else "#FFFFFF"
            # Crisp rising chevron + vertical stem inside 1px white frame
            glyph = set()
            for y in range(10, 24):
                glyph.add((15, y))
                glyph.add((16, y))
            for step in range(7):
                for dx in (0, 1):
                    glyph.add((15 - step, 10 + step + dx))
                    glyph.add((16 + step, 10 + step + dx))
            for x in range(10, 22):
                glyph.add((x, 24))
                glyph.add((x, 25))
            for y in range(32):
                row_cols = []
                for x in range(32):
                    is_border = x in (1, 30) and 1 <= y <= 30 or y in (1, 30) and 1 <= x <= 30
                    if is_border or (x, y) in glyph:
                        row_cols.append(fg)
                    else:
                        row_cols.append(bg)
                img.put("{" + " ".join(row_cols) + "}", to=(0, y))
            self._app_icon = img
            self.root.iconphoto(True, self._app_icon)
        except Exception:
            pass

    def _make_btn(self, parent, text, command, variant="secondary", padx=14, pady=8):
        """Sharp 0px-radius monochrome terminal button with coren33.com inverted hover."""
        if variant == "primary":
            bg, fg = self.TEXT_PRIMARY, self.BG_CANVAS
            hover_bg, hover_fg = self.BG_CANVAS, self.TEXT_PRIMARY
            border = self.TEXT_PRIMARY
            font_spec = (self.mono_font, 10, "bold")
        elif variant == "danger":
            bg, fg = self.RED_BG, self.RED_TEXT
            hover_bg, hover_fg = self.RED_HOVER, "#FFFFFF"
            border = self.RED_BORDER
            font_spec = (self.mono_font, 9, "bold")
        elif variant in ("success", "amber"):
            bg, fg = self.BG_CANVAS, self.TEXT_PRIMARY
            hover_bg, hover_fg = self.TEXT_PRIMARY, self.BG_CANVAS
            border = self.TEXT_PRIMARY
            font_spec = (self.mono_font, 9, "bold")
        elif variant == "ghost":
            bg, fg = self.BG_CANVAS, self.TEXT_SECONDARY
            hover_bg, hover_fg = self.TEXT_PRIMARY, self.BG_CANVAS
            border = self.BORDER
            font_spec = (self.mono_font, 9)
        else:
            bg, fg = self.BG_CANVAS, self.TEXT_PRIMARY
            hover_bg, hover_fg = self.TEXT_PRIMARY, self.BG_CANVAS
            border = self.BORDER_STRONG if variant == "strong" else self.BORDER
            font_spec = (self.mono_font, 9, "bold")

        wrap = tk.Frame(parent, bg=border, padx=1, pady=1)
        btn = tk.Button(
            wrap,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground=hover_fg,
            disabledforeground=self.DISABLED_FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=font_spec,
            padx=padx,
            pady=pady,
            cursor="hand2",
        )
        btn.pack(fill=tk.BOTH, expand=True)
        btn._normal_bg = bg
        btn._normal_fg = fg
        btn._hover_bg = hover_bg
        btn._hover_fg = hover_fg
        btn._border = border
        btn._variant = variant
        btn._wrap = wrap

        def on_enter(_e):
            if str(btn["state"]) != "disabled":
                btn.config(bg=hover_bg, fg=hover_fg)
                wrap.config(bg=self.RED_BORDER if variant == "danger" else self.TEXT_PRIMARY)

        def on_leave(_e):
            if str(btn["state"]) != "disabled":
                btn.config(bg=bg, fg=fg)
                wrap.config(bg=border)

        btn.bind("<Enter>", on_enter)
        btn.bind("<Leave>", on_leave)
        return wrap, btn

    def _set_btn_enabled(self, btn, enabled: bool):
        if enabled:
            btn.config(state=tk.NORMAL, bg=btn._normal_bg, fg=btn._normal_fg, cursor="hand2")
            btn._wrap.config(bg=btn._border)
        else:
            btn.config(state=tk.DISABLED, bg=self.DISABLED_BG, fg=self.DISABLED_FG, cursor="arrow")
            btn._wrap.config(bg=self.DISABLED_BORDER)

    def _make_toggle_chip(self, parent, label: str, var: tk.BooleanVar, accent_style: str = "blue"):
        wrap = tk.Frame(parent, padx=1, pady=1)
        btn = tk.Button(
            wrap,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(self.mono_font, 9),
            padx=10,
            pady=4,
            cursor="hand2",
        )
        btn.pack()

        def sync():
            if var.get():
                wrap.config(bg=self.TEXT_PRIMARY)
                btn.config(
                    text=f"[x] {label}",
                    bg=self.TEXT_PRIMARY,
                    fg=self.BG_CANVAS,
                    activebackground=self.BG_ELEVATED,
                    activeforeground=self.TEXT_PRIMARY,
                    font=(self.mono_font, 9, "bold"),
                )
            else:
                wrap.config(bg=self.BORDER)
                btn.config(
                    text=f"[ ] {label}",
                    bg=self.BG_CANVAS,
                    fg=self.TEXT_MUTED,
                    activebackground=self.BG_ELEVATED,
                    activeforeground=self.TEXT_PRIMARY,
                    font=(self.mono_font, 9),
                )

        def toggle():
            var.set(not var.get())
            sync()

        btn.config(command=toggle)
        sync()
        return wrap

    def _build_ui(self):
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure(
            "V5.Treeview",
            background=self.BG_SURFACE,
            foreground=self.TEXT_PRIMARY,
            fieldbackground=self.BG_SURFACE,
            bordercolor=self.BORDER,
            borderwidth=0,
            rowheight=30,
            font=(self.mono_font, 9),
        )
        style.configure(
            "V5.Treeview.Heading",
            background=self.BG_ELEVATED,
            foreground=self.TEXT_PRIMARY,
            relief="flat",
            borderwidth=0,
            padding=(12, 8),
            font=(self.mono_font, 9, "bold"),
        )
        style.map(
            "V5.Treeview.Heading",
            background=[("active", self.BORDER), ("pressed", self.BORDER_STRONG)],
            foreground=[("active", self.TEXT_PRIMARY), ("pressed", self.TEXT_PRIMARY)],
        )
        style.map(
            "V5.Treeview",
            background=[("selected", self.TEXT_PRIMARY)],
            foreground=[("selected", self.BG_CANVAS)],
        )
        style.configure(
            "V5.Vertical.TScrollbar",
            background=self.BORDER,
            troughcolor=self.BG_CANVAS,
            bordercolor=self.BG_CANVAS,
            arrowcolor=self.TEXT_MUTED,
            relief="flat",
        )

        self.shell = tk.Frame(self.root, bg=self.BG_CANVAS, padx=26, pady=18)
        self.shell.pack(fill=tk.BOTH, expand=True)

        # Global Top Bar — exact coren33.com navbar anatomy
        top_bar = tk.Frame(self.shell, bg=self.BG_CANVAS)
        top_bar.pack(fill=tk.X, pady=(0, 12))

        brand = tk.Frame(top_bar, bg=self.BG_CANVAS)
        brand.pack(side=tk.LEFT)
        tk.Label(
            brand, text="ЛАЗАРЬ", bg=self.BG_CANVAS, fg=self.TEXT_PRIMARY, font=(self.mono_font, 17, "bold")
        ).pack(side=tk.LEFT)

        ver_box = tk.Frame(brand, bg=self.TEXT_PRIMARY, padx=1, pady=1)
        ver_box.pack(side=tk.LEFT, padx=(10, 0), pady=(2, 0))
        tk.Label(
            ver_box,
            text=f"v{VERSION}",
            bg=self.BG_CANVAS,
            fg=self.TEXT_PRIMARY,
            font=(self.mono_font, 8, "bold"),
            padx=6,
            pady=2,
        ).pack()

        tk.Label(
            brand,
            text="// LOCAL RECOVERY SYSTEM",
            bg=self.BG_CANVAS,
            fg=self.TEXT_MUTED,
            font=(self.mono_font, 9),
        ).pack(side=tk.LEFT, padx=(12, 0), pady=(3, 0))

        right_hdr = tk.Frame(top_bar, bg=self.BG_CANVAS)
        right_hdr.pack(side=tk.RIGHT)
        if sys.platform.startswith("win") and not self._is_elevated:
            adm_w, _ = self._make_btn(
                right_hdr, "ДОСТУП К ДИСКАМ (АДМИН)", self._on_request_admin, variant="strong", padx=10, pady=4
            )
            adm_w.pack(side=tk.LEFT, padx=(0, 10))
        tk.Label(
            right_hdr, text="OFFLINE", bg=self.BG_CANVAS, fg=self.TEXT_MUTED, font=(self.mono_font, 9)
        ).pack(side=tk.LEFT, padx=(0, 10), pady=(1, 0))

        # Signature coren33.com ◐ theme switcher: DARK -> MATRIX -> LIGHT
        theme_lbl = self.THEME_LABELS.get(self._theme_mode, "◐ DARK")
        theme_w, _ = self._make_btn(
            right_hdr, theme_lbl, self._toggle_theme, variant="strong", padx=10, pady=3
        )
        theme_w.pack(side=tk.LEFT)

        # Sharp 1px full-width navbar divider (coren33.com signature)
        tk.Frame(self.shell, bg=self.BORDER_STRONG, height=1).pack(fill=tk.X, pady=(0, 18))

        # Container for the 2 screens
        self.screen_container = tk.Frame(self.shell, bg=self.BG_CANVAS)
        self.screen_container.pack(fill=tk.BOTH, expand=True)

        self._build_home_screen()
        self._build_workspace_screen()
        self._show_home_screen()

    # ---------- SCREEN 1: HOME HUB (VISUAL DEVICE CARDS) ----------
    def _build_home_screen(self):
        self.home_frame = tk.Frame(self.screen_container, bg=self.BG_CANVAS)

        hero = tk.Frame(self.home_frame, bg=self.BG_CANVAS)
        hero.pack(fill=tk.X, pady=(0, 14))
        tk.Label(
            hero,
            text="> ВЫБЕРИТЕ НОСИТЕЛЬ",
            bg=self.BG_CANVAS,
            fg=self.TEXT_PRIMARY,
            font=(self.mono_font, 13, "bold"),
        ).pack(side=tk.LEFT)

        tk.Label(
            hero,
            textvariable=self.home_status_var,
            bg=self.BG_CANVAS,
            fg=self.TEXT_MUTED,
            font=(self.mono_font, 9),
        ).pack(side=tk.RIGHT, pady=(2, 0))

        # Scrollable Device Cards Area
        cards_outer = tk.Frame(self.home_frame, bg=self.BG_CANVAS)
        cards_outer.pack(fill=tk.BOTH, expand=True)

        self.cards_canvas = tk.Canvas(cards_outer, bg=self.BG_CANVAS, highlightthickness=0, bd=0)
        cards_sb = ttk.Scrollbar(
            cards_outer, orient="vertical", command=self.cards_canvas.yview, style="V5.Vertical.TScrollbar"
        )
        self.cards_canvas.configure(yscrollcommand=cards_sb.set)
        self.cards_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        cards_sb.pack(side=tk.RIGHT, fill=tk.Y)

        self.cards_inner = tk.Frame(self.cards_canvas, bg=self.BG_CANVAS)
        self.cards_win_id = self.cards_canvas.create_window((0, 0), window=self.cards_inner, anchor="nw")

        def _sync_scroll(_e=None):
            self.cards_canvas.configure(scrollregion=self.cards_canvas.bbox("all"))

        def _sync_width(e):
            self.cards_canvas.itemconfigure(self.cards_win_id, width=e.width)

        self.cards_inner.bind("<Configure>", _sync_scroll)
        self.cards_canvas.bind("<Configure>", _sync_width)

        def _on_wheel(e):
            try:
                delta = -1 * int(e.delta / 120) if e.delta else 0
                if delta:
                    self.cards_canvas.yview_scroll(delta, "units")
            except Exception:
                pass

        self.cards_canvas.bind("<MouseWheel>", _on_wheel)

        # Clean Bottom Strip
        tk.Frame(self.home_frame, bg=self.BORDER, height=1).pack(fill=tk.X, pady=(12, 12))
        bottom_bar = tk.Frame(self.home_frame, bg=self.BG_CANVAS)
        bottom_bar.pack(fill=tk.X)

        ref_w, _ = self._make_btn(bottom_bar, "↻ ОБНОВИТЬ СПИСОК", self.refresh_sources_async, variant="strong", padx=13, pady=7)
        ref_w.pack(side=tk.LEFT, padx=(0, 8))
        fld_w, _ = self._make_btn(bottom_bar, "./ВЫБРАТЬ ПАПКУ", self.pick_phone_folder, padx=13, pady=7)
        fld_w.pack(side=tk.LEFT, padx=(0, 8))
        img_w, _ = self._make_btn(bottom_bar, "./ОБРАЗ ДИСКА", self.pick_image_file, padx=13, pady=7)
        img_w.pack(side=tk.LEFT)

    def _source_visual_meta(self, src: dict):
        kind = src.get("kind", "disk")
        lbl = src.get("label", "")
        size_val = int(src.get("size") or 0)
        fs = (src.get("fs") or "").upper()

        if kind == "win_mtp":
            title = src.get("mtp_name") or lbl.replace("[Телефон Android / MTP]", "").strip() or "Телефон Android"
            return "ТЕЛЕФОН", self.TEXT_PRIMARY, self.BG_CANVAS, title, "WPD MTP · фото, видео, скриншоты, кэш Telegram / WhatsApp"
        if kind == "phone":
            title = os.path.basename(src.get("device", "")) or lbl
            return "ПАПКА", self.BG_ELEVATED, self.TEXT_PRIMARY, title, "Телефон, карта памяти или локальная копия"
        if src.get("is_usb"):
            clean = re.sub(r"^\[[^\]]+\]\s*", "", lbl)
            sub_parts = [p for p in [format_size(size_val) if size_val else "", fs, "Корзина + глубокий поиск"] if p]
            return "USB", self.TEXT_PRIMARY, self.BG_CANVAS, clean, " · ".join(sub_parts)
        clean = re.sub(r"^\[[^\]]+\]\s*", "", lbl)
        badge = "SSD" if src.get("is_ssd") else "ДИСК"
        sub_parts = [p for p in [format_size(size_val) if size_val else "", fs, "Корзина + NTFS + глубокий поиск"] if p]
        return badge, self.BG_ELEVATED, self.TEXT_PRIMARY, clean, " · ".join(sub_parts)

    def _render_device_cards(self):
        for w in self.cards_inner.winfo_children():
            w.destroy()

        if not self.sources:
            empty = tk.Frame(self.cards_inner, bg=self.BG_SURFACE, highlightbackground=self.BORDER, highlightthickness=1)
            empty.pack(fill=tk.X, pady=12)
            tk.Label(
                empty,
                text="> Подключите телефон, флешку или нажмите «ОБНОВИТЬ СПИСОК»",
                bg=self.BG_SURFACE,
                fg=self.TEXT_MUTED,
                font=(self.mono_font, 10),
                pady=34,
            ).pack()
            return

        # Order cleanly: Phones first, then USB flash/SD, then PC Drives
        phones = [s for s in self.sources if s.get("kind") in ("win_mtp", "phone")]
        usbs = [s for s in self.sources if s.get("kind") == "disk" and s.get("is_usb")]
        disks = [s for s in self.sources if s.get("kind") == "disk" and not s.get("is_usb")]
        ordered = phones + usbs + disks

        for src in ordered:
            badge_txt, badge_bg, badge_fg, title, subtitle = self._source_visual_meta(src)
            card = tk.Frame(
                self.cards_inner,
                bg=self.BG_CARD,
                highlightbackground=self.BORDER,
                highlightthickness=1,
                cursor="hand2",
            )
            card.pack(fill=tk.X, pady=(0, 8))

            row = tk.Frame(card, bg=self.BG_CARD, padx=16, pady=13, cursor="hand2")
            row.pack(fill=tk.X)

            badge_wrap = tk.Frame(row, bg=self.BORDER_STRONG, padx=1, pady=1, cursor="hand2")
            badge_wrap.pack(side=tk.LEFT, padx=(0, 14))
            badge = tk.Label(
                badge_wrap,
                text=badge_txt,
                bg=badge_bg,
                fg=badge_fg,
                font=(self.mono_font, 8, "bold"),
                width=9,
                pady=4,
                cursor="hand2",
            )
            badge.pack()

            text_col = tk.Frame(row, bg=self.BG_CARD, cursor="hand2")
            text_col.pack(side=tk.LEFT, fill=tk.X, expand=True)

            t_lbl = tk.Label(
                text_col,
                text=title,
                bg=self.BG_CARD,
                fg=self.TEXT_PRIMARY,
                font=(self.mono_font, 11, "bold"),
                anchor="w",
                cursor="hand2",
            )
            t_lbl.pack(fill=tk.X)

            s_lbl = tk.Label(
                text_col,
                text=subtitle,
                bg=self.BG_CARD,
                fg=self.TEXT_MUTED,
                font=(self.mono_font, 9),
                anchor="w",
                cursor="hand2",
            )
            s_lbl.pack(fill=tk.X, pady=(2, 0))

            arrow = tk.Label(
                row,
                text="→",
                bg=self.BG_CARD,
                fg=self.TEXT_MUTED,
                font=(self.mono_font, 13, "bold"),
                cursor="hand2",
            )
            arrow.pack(side=tk.RIGHT, padx=(10, 2))

            widgets = (card, row, badge_wrap, badge, text_col, t_lbl, s_lbl, arrow)

            def _bind_card(s_obj=src, c_w=card, r_w=row, tc_w=text_col, tl=t_lbl, sl=s_lbl, ar=arrow, all_w=widgets):
                def on_enter(_e):
                    c_w.config(bg=self.BG_CARD_HOVER, highlightbackground=self.BORDER_STRONG)
                    r_w.config(bg=self.BG_CARD_HOVER)
                    tc_w.config(bg=self.BG_CARD_HOVER)
                    tl.config(bg=self.BG_CARD_HOVER)
                    sl.config(bg=self.BG_CARD_HOVER)
                    ar.config(bg=self.BG_CARD_HOVER, fg=self.TEXT_PRIMARY)

                def on_leave(_e):
                    c_w.config(bg=self.BG_CARD, highlightbackground=self.BORDER)
                    r_w.config(bg=self.BG_CARD)
                    tc_w.config(bg=self.BG_CARD)
                    tl.config(bg=self.BG_CARD)
                    sl.config(bg=self.BG_CARD)
                    ar.config(bg=self.BG_CARD, fg=self.TEXT_MUTED)

                def on_click(_e):
                    self._open_workspace(s_obj)

                for w in all_w:
                    w.bind("<Enter>", on_enter)
                    w.bind("<Leave>", on_leave)
                    w.bind("<Button-1>", on_click)

            _bind_card()

    # ---------- SCREEN 2: FOCUSED RECOVERY WORKSPACE ----------
    def _build_workspace_screen(self):
        self.work_frame = tk.Frame(self.screen_container, bg=self.BG_CANVAS)

        # Navigation & Selected Device Header
        nav_row = tk.Frame(self.work_frame, bg=self.BG_CANVAS)
        nav_row.pack(fill=tk.X, pady=(0, 14))

        back_w, self.back_btn = self._make_btn(nav_row, "← НОСИТЕЛИ", self._go_back_home, variant="strong", padx=11, pady=5)
        back_w.pack(side=tk.LEFT, padx=(0, 14))

        ws_badge_wrap = tk.Frame(nav_row, bg=self.BORDER_STRONG, padx=1, pady=1)
        ws_badge_wrap.pack(side=tk.LEFT, padx=(0, 10))
        self.ws_badge = tk.Label(
            ws_badge_wrap, text="ДИСК", bg=self.TEXT_PRIMARY, fg=self.BG_CANVAS, font=(self.mono_font, 8, "bold"), padx=9, pady=4
        )
        self.ws_badge.pack()

        tk.Label(
            nav_row,
            textvariable=self.ws_title_var,
            bg=self.BG_CANVAS,
            fg=self.TEXT_PRIMARY,
            font=(self.mono_font, 13, "bold"),
        ).pack(side=tk.LEFT)

        flt_w, self.filters_btn = self._make_btn(nav_row, "ФИЛЬТРЫ ▸", self._toggle_filters, variant="secondary", padx=11, pady=5)
        flt_w.pack(side=tk.RIGHT)

        # Done Banner (hidden until complete — inverted terminal bar)
        self.done_banner = tk.Frame(self.work_frame, bg=self.TEXT_PRIMARY, highlightbackground=self.BORDER_STRONG, highlightthickness=1)
        self.done_label = tk.Label(
            self.done_banner,
            text="",
            bg=self.TEXT_PRIMARY,
            fg=self.BG_CANVAS,
            font=(self.mono_font, 10, "bold"),
            padx=14,
            pady=10,
            anchor="w",
        )
        self.done_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        done_open_w, _ = self._make_btn(self.done_banner, "ОТКРЫТЬ ПАПКУ", self.open_output_dir, variant="strong", padx=14, pady=6)
        done_open_w.pack(side=tk.RIGHT, padx=12, pady=7)

        # Destination + Collapsible Filters Card
        self.setup_card = tk.Frame(self.work_frame, bg=self.BG_SURFACE, highlightbackground=self.BORDER, highlightthickness=1)
        self.setup_card.pack(fill=tk.X, pady=(0, 14))
        s_in = tk.Frame(self.setup_card, bg=self.BG_SURFACE, padx=16, pady=12)
        s_in.pack(fill=tk.X)

        dest_row = tk.Frame(s_in, bg=self.BG_SURFACE)
        dest_row.pack(fill=tk.X)

        tk.Label(
            dest_row, text="СОХРАНИТЬ В:", bg=self.BG_SURFACE, fg=self.TEXT_MUTED, font=(self.mono_font, 9, "bold")
        ).pack(side=tk.LEFT, padx=(0, 10))

        out_border = tk.Frame(dest_row, bg=self.BORDER, padx=1, pady=1)
        out_border.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        tk.Entry(
            out_border,
            textvariable=self.out_var,
            bg=self.BG_ELEVATED,
            fg=self.TEXT_PRIMARY,
            relief="flat",
            bd=0,
            font=(self.mono_font, 10),
            insertbackground=self.TEXT_PRIMARY,
        ).pack(fill=tk.BOTH, expand=True, padx=10, pady=6)

        pick_out_w, _ = self._make_btn(dest_row, "ИЗМЕНИТЬ...", self.pick_output_dir, variant="strong", padx=12, pady=5)
        pick_out_w.pack(side=tk.LEFT)

        # Collapsible Filter Drawer (HIDDEN by default!)
        self.filters_panel = tk.Frame(s_in, bg=self.BG_SURFACE)
        tk.Frame(self.filters_panel, bg=self.BORDER, height=1).pack(fill=tk.X, pady=(12, 10))

        types_row = tk.Frame(self.filters_panel, bg=self.BG_SURFACE)
        types_row.pack(fill=tk.X)
        for lbl, var in [
            ("Фото", self.opt_photos),
            ("Видео", self.opt_videos),
            ("Документы", self.opt_docs),
            ("Архивы", self.opt_archives),
            ("Аудио", self.opt_audio),
        ]:
            self._make_toggle_chip(types_row, lbl, var).pack(side=tk.LEFT, padx=(0, 6))
        self._make_toggle_chip(types_row, "Глубокий поиск", self.opt_deep).pack(side=tk.RIGHT)
        self._make_toggle_chip(types_row, "Превью", self.opt_partials).pack(side=tk.RIGHT, padx=(0, 6))

        self.phone_zones_frame = tk.Frame(self.filters_panel, bg=self.BG_SURFACE)
        tk.Label(
            self.phone_zones_frame, text="ЗОНЫ ТЕЛЕФОНА:", bg=self.BG_SURFACE, fg=self.TEXT_MUTED, font=(self.mono_font, 9)
        ).pack(side=tk.LEFT, padx=(0, 8))
        for lbl, var in [
            ("Мессенджеры и кэш", self.opt_zone_messengers),
            ("Камера", self.opt_zone_camera),
            ("Скриншоты и загрузки", self.opt_zone_media),
            ("Остальные папки", self.opt_zone_other_android),
        ]:
            self._make_toggle_chip(self.phone_zones_frame, lbl, var, accent_style="green").pack(side=tk.LEFT, padx=(0, 6))

        # Action Controls + Clean Live Counter
        ctrl_row = tk.Frame(self.work_frame, bg=self.BG_CANVAS)
        ctrl_row.pack(fill=tk.X, pady=(0, 14))

        start_w, self.start_btn = self._make_btn(ctrl_row, "НАЧАТЬ ВОССТАНОВЛЕНИЕ", self.start_scan, variant="primary", padx=18, pady=9)
        start_w.pack(side=tk.LEFT, padx=(0, 8))

        pause_w, self.pause_btn = self._make_btn(ctrl_row, "ПАУЗА", self.toggle_pause, variant="strong", padx=13, pady=9)
        pause_w.pack(side=tk.LEFT, padx=(0, 8))

        stop_w, self.stop_btn = self._make_btn(ctrl_row, "СТОП", self.stop_scan, variant="danger", padx=13, pady=9)
        stop_w.pack(side=tk.LEFT, padx=(0, 8))

        open_w, self.open_btn = self._make_btn(ctrl_row, "ОТКРЫТЬ ПАПКУ", self.open_output_dir, variant="strong", padx=13, pady=9)
        open_w.pack(side=tk.LEFT)

        self._set_btn_enabled(self.pause_btn, False)
        self._set_btn_enabled(self.stop_btn, False)
        self._set_btn_enabled(self.open_btn, False)

        tk.Label(
            ctrl_row,
            textvariable=self.summary_var,
            bg=self.BG_CANVAS,
            fg=self.TEXT_PRIMARY,
            font=(self.mono_font, 10, "bold"),
        ).pack(side=tk.RIGHT, padx=(10, 2))

        # Progress Card (sharp 1px terminal box + crisp 6px solid monochrome bar)
        prog_card = tk.Frame(self.work_frame, bg=self.BG_SURFACE, highlightbackground=self.BORDER_STRONG, highlightthickness=1)
        prog_card.pack(fill=tk.X, pady=(0, 12))
        p_in = tk.Frame(prog_card, bg=self.BG_SURFACE, padx=16, pady=12)
        p_in.pack(fill=tk.X)

        p_top = tk.Frame(p_in, bg=self.BG_SURFACE)
        p_top.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            p_top, textvariable=self.status_var, bg=self.BG_SURFACE, fg=self.TEXT_SECONDARY, font=(self.mono_font, 9), anchor="w"
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            p_top, textvariable=self.pct_var, bg=self.BG_SURFACE, fg=self.TEXT_PRIMARY, font=(self.mono_font, 10, "bold")
        ).pack(side=tk.RIGHT, padx=(10, 0))

        self.progress_canvas = tk.Canvas(p_in, height=6, bg=self.BG_ELEVATED, highlightthickness=0, bd=0)
        self.progress_canvas.pack(fill=tk.X)
        self.progress_canvas.bind("<Configure>", self._draw_progress_bar)

        # Quick Category Filter Tabs above Results Table (coren33.com sharp bordered strip)
        self.cat_bar = tk.Frame(self.work_frame, bg=self.BG_CANVAS)
        self.cat_bar.pack(fill=tk.X, pady=(0, 8))
        self._cat_tab_btns = {}
        self._cat_tab_wraps = {}
        for c_name in ("Все", "Фото", "Скриншоты", "Картинки", "Видео", "Мессенджеры", "Документы"):
            is_act = c_name == self._active_filter_cat
            tw = tk.Frame(self.cat_bar, bg=self.BORDER_STRONG if is_act else self.BORDER, padx=1, pady=1)
            tw.pack(side=tk.LEFT, padx=(0, 4))
            btn = tk.Button(
                tw,
                text=c_name.upper(),
                command=lambda n=c_name: self._select_result_filter(n),
                bg=self.TEXT_PRIMARY if is_act else self.BG_CANVAS,
                fg=self.BG_CANVAS if is_act else self.TEXT_MUTED,
                activebackground=self.TEXT_PRIMARY,
                activeforeground=self.BG_CANVAS,
                relief="flat",
                bd=0,
                highlightthickness=0,
                font=(self.mono_font, 8, "bold" if is_act else "normal"),
                padx=9,
                pady=4,
                cursor="hand2",
            )
            btn.pack()
            self._cat_tab_btns[c_name] = btn
            self._cat_tab_wraps[c_name] = tw

        tk.Label(
            self.cat_bar,
            text="2x клик — открыть файл",
            bg=self.BG_CANVAS,
            fg=self.TEXT_MUTED,
            font=(self.mono_font, 8),
        ).pack(side=tk.RIGHT, pady=(4, 0))

        # Results Table
        table_card = tk.Frame(self.work_frame, bg=self.BG_SURFACE, highlightbackground=self.BORDER_STRONG, highlightthickness=1)
        table_card.pack(fill=tk.BOTH, expand=True)

        cols = ("folder", "file", "size")
        self.tree = ttk.Treeview(table_card, columns=cols, show="headings", style="V5.Treeview")
        self.tree.heading("folder", text="ПАПКА", anchor="w")
        self.tree.heading("file", text="ФАЙЛ", anchor="w")
        self.tree.heading("size", text="РАЗМЕР", anchor="e")
        self.tree.column("folder", width=260, anchor="w")
        self.tree.column("file", width=480, anchor="w")
        self.tree.column("size", width=110, anchor="e")
        self.tree.tag_configure("even", background=self.BG_SURFACE, foreground=self.TEXT_PRIMARY)
        self.tree.tag_configure("odd", background=self.BG_SUBTLE, foreground=self.TEXT_PRIMARY)
        self.tree.bind("<Double-1>", self._open_selected_tree_file)

        sb = ttk.Scrollbar(table_card, orient="vertical", command=self.tree.yview, style="V5.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

    def _show_home_screen(self):
        self._active_screen = "home"
        self.work_frame.pack_forget()
        self.home_frame.pack(fill=tk.BOTH, expand=True)

    def _open_workspace(self, src: dict):
        self._active_screen = "workspace"
        self.selected_source = src
        badge_txt, badge_bg, badge_fg, title, _ = self._source_visual_meta(src)
        self.ws_badge.config(text=badge_txt, bg=badge_bg, fg=badge_fg)
        self.ws_title_var.set(title)

        # Auto-pick a safe output drive different from the source drive
        cur_out = self.out_var.get().strip()
        src_mount = src.get("mount") or ""
        if not cur_out or (src_mount and os.path.abspath(cur_out).lower().startswith(os.path.abspath(src_mount).lower())):
            self.out_var.set(pick_safe_default_output_dir(src_mount))

        # Contextual phone zones ONLY when phone is selected
        is_phone = src.get("kind") in ("win_mtp", "phone")
        if is_phone and self._filters_open and not self.phone_zones_frame.winfo_ismapped():
            self.phone_zones_frame.pack(fill=tk.X, pady=(8, 0))
        elif not is_phone and self.phone_zones_frame.winfo_ismapped():
            self.phone_zones_frame.pack_forget()

        self.done_banner.pack_forget()
        self.home_frame.pack_forget()
        self.work_frame.pack(fill=tk.BOTH, expand=True)

    def _go_back_home(self):
        if self.is_scanning:
            messagebox.showinfo("Лазарь", "Сначала нажмите «СТОП», чтобы вернуться к выбору носителя.")
            return
        self._show_home_screen()
        self.refresh_sources_async(initial=False)

    def _toggle_filters(self):
        self._filters_open = not self._filters_open
        if self._filters_open:
            self.filters_btn.config(text="ФИЛЬТРЫ ▾")
            self.filters_panel.pack(fill=tk.X)
            is_phone = bool(self.selected_source and self.selected_source.get("kind") in ("win_mtp", "phone"))
            if is_phone and not self.phone_zones_frame.winfo_ismapped():
                self.phone_zones_frame.pack(fill=tk.X, pady=(8, 0))
            elif not is_phone and self.phone_zones_frame.winfo_ismapped():
                self.phone_zones_frame.pack_forget()
        else:
            self.filters_btn.config(text="ФИЛЬТРЫ ▸")
            self.filters_panel.pack_forget()

    def _draw_progress_bar(self, _event=None):
        c = self.progress_canvas
        w = max(10, c.winfo_width())
        h = max(6, c.winfo_height())
        c.delete("all")
        c.create_rectangle(0, 0, w, h, fill=self.BG_ELEVATED, outline="")
        fill_w = int(w * max(0.0, min(100.0, self._progress_pct)) / 100.0)
        if fill_w > 0:
            c.create_rectangle(0, 0, fill_w, h, fill=self.TEXT_PRIMARY, outline="")

    def _on_request_admin(self):
        if relaunch_as_admin():
            self.root.destroy()

    def _prompt_admin_elevation(self, dev_label: str):
        if sys.platform.startswith("win") and not is_admin():
            ask = messagebox.askyesno(
                "Нужны права администратора",
                f"Чтобы выполнить глубокий поиск удалённых файлов на «{dev_label}», Windows требует запуск от имени администратора.\n\n"
                f"Перезапустить Лазарь с правами администратора прямо сейчас?",
            )
            if ask and relaunch_as_admin():
                self.root.destroy()
        else:
            messagebox.showwarning(
                "Нет доступа к диску",
                f"Операционная система не дала прямой доступ к «{dev_label}». Запустите программу с правами администратора (sudo / Администратор).",
            )

    def _schedule_silent_hotplug_watch(self):
        if not self.is_scanning and sys.platform.startswith("win"):
            bm = get_windows_logical_bitmask()
            if bm != self.last_win_bitmask:
                self.last_win_bitmask = bm
                self.refresh_sources_async(initial=False)
        try:
            self.root.after(2500, self._schedule_silent_hotplug_watch)
        except Exception:
            pass

    def refresh_sources_async(self, initial=False):
        self._refresh_gen += 1
        gen = self._refresh_gen
        self.home_status_var.set("Поиск подключённых устройств...")

        def worker():
            found = list_all_sources()
            self._ui_post(self._apply_sources, found, initial, gen)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_sources(self, found, initial=False, gen=None):
        if gen is not None and gen != self._refresh_gen:
            return
        self.sources = found
        self.home_status_var.set(f"Найдено носителей: {len(found)}")
        self._render_device_cards()

    def pick_phone_folder(self):
        path = filedialog.askdirectory(title="Выберите папку телефона, карты памяти или копии")
        if path:
            item = {
                "kind": "phone",
                "label": f"[Папка] {os.path.basename(path) or path}",
                "device": path,
                "mount": path,
                "size": 0,
                "fs": "PHONE",
                "is_usb": True,
                "is_ssd": False,
            }
            self.sources.insert(0, item)
            self._render_device_cards()
            self._open_workspace(item)

    def pick_image_file(self):
        path = filedialog.askopenfilename(
            title="Выберите файл образа диска",
            filetypes=[("Образы дисков", "*.img *.dd *.raw *.iso *.bin"), ("Все файлы", "*.*")],
        )
        if path:
            item = {
                "kind": "disk",
                "label": os.path.basename(path),
                "device": path,
                "mount": "",
                "size": get_source_total_size(path),
                "fs": "IMAGE",
                "is_usb": False,
                "is_ssd": False,
            }
            self._open_workspace(item)

    def pick_output_dir(self):
        path = filedialog.askdirectory(title="Выберите папку на другом диске для сохранения")
        if path:
            self.out_var.set(path)

    def open_output_dir(self):
        target = self.last_out_dir or self.out_var.get().strip()
        if not target or not os.path.exists(target):
            return
        self._open_path_in_os(target)

    def _open_path_in_os(self, target: str):
        try:
            if sys.platform.startswith("win"):
                os.startfile(target)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])
        except Exception:
            pass

    def _open_selected_tree_file(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        fpath = getattr(self, "_iid_to_path", {}).get(iid)
        if fpath and os.path.exists(fpath):
            self._open_path_in_os(fpath)

    def _select_result_filter(self, cat_name: str):
        self._active_filter_cat = cat_name
        for name, btn in self._cat_tab_btns.items():
            active = name == cat_name
            btn.config(
                bg=self.TEXT_PRIMARY if active else self.BG_CANVAS,
                fg=self.BG_CANVAS if active else self.TEXT_MUTED,
                font=(self.mono_font, 8, "bold" if active else "normal"),
            )
            tw = self._cat_tab_wraps.get(name)
            if tw is not None:
                tw.config(bg=self.BORDER_STRONG if active else self.BORDER)
        self._rebuild_tree_filtered()

    def _matches_filter(self, bucket: str) -> bool:
        f = self._active_filter_cat
        if f == "Все":
            return True
        if f == "Документы":
            return bucket in ("Документы", "Архивы", "Аудио")
        return bucket == f

    def _rebuild_tree_filtered(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._iid_to_path = {}
        self._row_index = 0
        for full_path, rel_folder, fname, size_str, bucket in self._recovered_items[-3000:]:
            if self._matches_filter(bucket):
                tag = "even" if (self._row_index % 2 == 0) else "odd"
                self._row_index += 1
                iid = self.tree.insert("", tk.END, values=(rel_folder, fname, size_str), tags=(tag,))
                self._iid_to_path[iid] = full_path

    def _make_sorted_path(self, out_root: str, category: str, subfolder: str, ext: str, custom_name: str = "") -> str:
        parts = [out_root, category]
        if subfolder:
            for seg in subfolder.replace("\\", "/").split("/"):
                if seg:
                    parts.append(seg)
        target_dir = os.path.join(*parts)
        os.makedirs(target_dir, exist_ok=True)
        self.file_seq += 1
        if custom_name:
            base, _ = os.path.splitext(custom_name)
            safe = re.sub(r'[<>:"/\\|?*]', "_", base).strip()[:90] or "file"
            fname = f"{safe}.{ext}"
            candidate = os.path.join(target_dir, fname)
            if os.path.exists(candidate):
                fname = f"{safe}_{self.file_seq:04d}.{ext}"
                candidate = os.path.join(target_dir, fname)
            return candidate
        prefix = (
            "photo" if category in ("Фото", "Фото с камеры")
            else "screen" if category in ("Скриншоты", "Записи экрана")
            else "pic" if category in ("Картинки", "Превью и кэш")
            else "video" if category in ("Видео", "Видео с камеры", "Видео и ролики")
            else "file"
        )
        return os.path.join(target_dir, f"{prefix}_{self.file_seq:05d}.{ext}")

    def _check_dest_free_space(self, out_dir: str, needed_bytes: int) -> bool:
        try:
            free_b = shutil.disk_usage(out_dir).free
            if free_b < max(MIN_FREE_SPACE_BYTES, needed_bytes + 64 * 1024 * 1024):
                self._ui_post(
                    messagebox.showwarning,
                    "Закончилось место на диске назначения",
                    f"В папке сохранения осталось слишком мало места ({format_size(free_b)}).\n"
                    f"Восстановление остановлено, все найденные файлы сохранены.",
                )
                return False
        except OSError:
            pass
        return True

    def _save_checkpoint(self, out_dir: str, payload: dict):
        cp = os.path.join(out_dir, CHECKPOINT_FILENAME)
        try:
            with open(cp + ".tmp", "w", encoding="utf-8") as cf:
                json.dump(payload, cf, ensure_ascii=False, indent=2)
            os.replace(cp + ".tmp", cp)
        except OSError:
            pass

    def _load_checkpoint(self, out_dir: str, device: str):
        for fname in LEGACY_CHECKPOINT_FILENAMES:
            cp = os.path.join(out_dir, fname)
            if not os.path.isfile(cp):
                continue
            try:
                with open(cp, "r", encoding="utf-8") as cf:
                    d = json.load(cf)
                if d.get("kind", "disk") == "disk" and d.get("device") == device and int(d.get("offset", 0)) > 0:
                    return d
            except Exception:
                pass
        return None

    def _load_mtp_checkpoint(self, out_dir: str, device: str, mtp_name: str):
        for fname in LEGACY_CHECKPOINT_FILENAMES:
            cp = os.path.join(out_dir, fname)
            if not os.path.isfile(cp):
                continue
            try:
                with open(cp, "r", encoding="utf-8") as cf:
                    d = json.load(cf)
                if d.get("kind") != "win_mtp":
                    continue
                same_dev = (device and d.get("device") == device) or (
                    mtp_name and d.get("mtp_name") == mtp_name
                )
                if same_dev and (d.get("done_files") or d.get("done_dirs") or d.get("found_count", 0) > 0):
                    return d
            except Exception:
                pass
        return None

    def _clear_checkpoint(self, out_dir: str):
        for fname in LEGACY_CHECKPOINT_FILENAMES:
            cp = os.path.join(out_dir, fname)
            if os.path.exists(cp):
                try:
                    os.remove(cp)
                except OSError:
                    pass

    def _get_phone_zones(self) -> dict:
        return {
            "messengers": bool(self.opt_zone_messengers.get()),
            "camera": bool(self.opt_zone_camera.get()),
            "media": bool(self.opt_zone_media.get()),
            "other_android": bool(self.opt_zone_other_android.get()),
        }

    def toggle_pause(self):
        if not self.is_scanning:
            return
        if self.pause_event.is_set():
            self.pause_event.clear()
            self.pause_btn.config(text="ПАУЗА")
            self.status_var.set("Восстановление продолжено...")
        else:
            self.pause_event.set()
            self.pause_btn.config(text="ПРОДОЛЖИТЬ")
            self.status_var.set("На паузе.")

    def stop_scan(self):
        self.stop_flag.set()
        self.pause_event.clear()
        self.status_var.set("Остановка и сохранение журнала...")

    def start_scan(self):
        src = self.selected_source
        if not src or not src.get("device"):
            messagebox.showwarning("Лазарь", "Выберите носитель.")
            return
        out_dir = self.out_var.get().strip()
        if not out_dir:
            messagebox.showwarning("Лазарь", "Укажите папку для сохранения.")
            return

        abs_out = os.path.abspath(out_dir)
        if src.get("mount") and abs_out.lower().startswith(os.path.abspath(src["mount"]).lower()):
            messagebox.showerror(
                "Выберите другой диск",
                "Нельзя сохранять файлы на тот же диск, с которого вы их восстанавливаете — это может перезаписать удалённые данные.\n\n"
                "Укажите папку на другом диске или на флешке.",
            )
            return

        want_cats = set()
        if self.opt_photos.get():
            want_cats.add("Фото")
        if self.opt_videos.get():
            want_cats.add("Видео")
        if self.opt_docs.get():
            want_cats.add("Документы")
        if self.opt_archives.get():
            want_cats.add("Архивы")
        if self.opt_audio.get():
            want_cats.add("Аудио")
        if not want_cats:
            messagebox.showwarning("Лазарь", "Отметьте хотя бы один тип файлов в фильтрах.")
            return

        phone_zones = self._get_phone_zones()
        if src["kind"] in ("win_mtp", "phone") and not any(phone_zones.values()):
            messagebox.showwarning("Лазарь", "Отметьте хотя бы один раздел телефона в фильтрах.")
            return

        os.makedirs(abs_out, exist_ok=True)
        if not self._check_dest_free_space(abs_out, 0):
            return

        start_offset = 0
        skip_mft = False
        prev_found = 0
        prev_seq = 0
        prev_recovered_bytes = 0
        prev_counts = _empty_counts_v4()
        mtp_resume_cp = None
        if src["kind"] == "disk":
            cp = self._load_checkpoint(abs_out, src["device"])
            if cp:
                resume = messagebox.askyesno(
                    "Продолжить с места остановки?",
                    f"Уже проверено: {format_size(int(cp['offset']))} (найдено файлов: {cp.get('found_count', 0)}).\n\n"
                    f"Продолжить с этого места без повтора?",
                )
                if resume:
                    start_offset = int(cp["offset"])
                    skip_mft = bool(cp.get("mft_done", False))
                    prev_found = int(cp.get("found_count", 0))
                    prev_seq = int(cp.get("file_seq", prev_found))
                else:
                    self._clear_checkpoint(abs_out)
        elif src["kind"] == "win_mtp":
            cp = self._load_mtp_checkpoint(abs_out, src["device"], src.get("mtp_name", ""))
            if cp:
                resume = messagebox.askyesno(
                    "Продолжить с места остановки?",
                    f"Уже сохранено файлов: {cp.get('found_count', 0)}.\n\n"
                    f"Продолжить ровно с места остановки без повтора?",
                )
                if resume:
                    mtp_resume_cp = cp
                    prev_found = int(cp.get("found_count", 0))
                    prev_seq = int(cp.get("file_seq", prev_found))
                    prev_recovered_bytes = int(cp.get("recovered_bytes", 0))
                    if isinstance(cp.get("counts"), dict):
                        for k in prev_counts:
                            prev_counts[k] = int(cp["counts"].get(k, 0))
                else:
                    self._clear_checkpoint(abs_out)

        self.last_out_dir = abs_out
        self.done_banner.pack_forget()
        self._recovered_items = []
        self._iid_to_path = {}
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.counts = prev_counts
        self.found_count = prev_found
        self.file_seq = prev_seq
        self.skipped_broken = 0
        self.recovered_bytes = prev_recovered_bytes
        self.stop_flag.clear()
        self.pause_event.clear()
        self.is_scanning = True

        self._row_index = 0
        self._progress_pct = 0.0
        self._progress_done = False
        self.pct_var.set("0%")
        self._draw_progress_bar()

        self._set_btn_enabled(self.start_btn, False)
        self._set_btn_enabled(self.back_btn, False)
        self._set_btn_enabled(self.pause_btn, True)
        self.pause_btn.config(text="ПАУЗА")
        self._set_btn_enabled(self.stop_btn, True)
        self._set_btn_enabled(self.open_btn, self.found_count > 0)
        self._refresh_metrics_label()
        self.status_var.set("Подключение к носителю...")

        if src["kind"] == "win_mtp":
            threading.Thread(
                target=self._win_mtp_worker, args=(src, abs_out, want_cats, mtp_resume_cp, phone_zones), daemon=True
            ).start()
        elif src["kind"] == "phone":
            threading.Thread(
                target=self._phone_worker, args=(src["device"], abs_out, want_cats, phone_zones), daemon=True
            ).start()
        else:
            threading.Thread(
                target=self._disk_worker,
                args=(src, abs_out, want_cats, start_offset, skip_mft, self.opt_deep.get(), self.opt_partials.get()),
                daemon=True,
            ).start()

    def _scan_recycle_and_trash(self, mount_dir: str, out_dir: str, want_cats: set, seen: set) -> int:
        """
        Stage 0 Instant PC/USB Recovery:
        Recovers intact deleted files from $Recycle.Bin (parsing $I metadata to restore exact original names!),
        RECYCLER, and macOS/Linux .Trash* folders before deep sector scanning even begins.
        """
        scanned = 0
        candidates = []
        for tname in ("$Recycle.Bin", "$RECYCLE.BIN", "RECYCLER", ".Trashes", ".Trash-1000"):
            p = os.path.join(mount_dir, tname)
            if os.path.isdir(p):
                candidates.append(p)
        if not candidates:
            return 0

        for trash_root in candidates:
            if self.stop_flag.is_set():
                break
            try:
                for root_p, _dirs, fnames in os.walk(trash_root):
                    if self.stop_flag.is_set():
                        break
                    # Map $Rxxxxxx -> original name/date from $Ixxxxxx
                    meta_map = {}
                    for fn in fnames:
                        if fn.startswith("$I") or fn.startswith("$i"):
                            orig_p, d_sub = parse_windows_recycle_i_file(os.path.join(root_p, fn))
                            if orig_p:
                                meta_map[fn[2:].lower()] = (os.path.basename(orig_p), orig_p, d_sub)

                    for fn in fnames:
                        if self.stop_flag.is_set():
                            break
                        if fn.startswith("$I") or fn.startswith("$i") or fn.lower() in ("desktop.ini", "info2"):
                            continue
                        full = os.path.join(root_p, fn)
                        if not os.path.isfile(full):
                            continue
                        orig_name = fn
                        rel_hint = root_p
                        if fn.startswith("$R") or fn.startswith("$r"):
                            key = fn[2:].lower()
                            if key in meta_map:
                                orig_name, rel_hint, _ = meta_map[key]
                        scanned += self._process_phone_file(
                            full, orig_name, out_dir, want_cats, seen, move_file=False, rel_path=rel_hint
                        )
            except OSError:
                continue
        return scanned

    def _record_found(self, out_dir: str, dest_path: str, ext_upper: str, fsize: int, metric_bucket: str):
        self.found_count += 1
        self.recovered_bytes += fsize
        bucket = metric_bucket
        if bucket in self.counts:
            self.counts[bucket] += 1
        else:
            mapped = _top_folder_to_metric_bucket(bucket)
            if mapped and mapped in self.counts:
                self.counts[mapped] += 1
                bucket = mapped
        rel_folder = os.path.relpath(os.path.dirname(dest_path), out_dir)
        self._ui_post(self._add_row, dest_path, rel_folder, os.path.basename(dest_path), format_size(fsize), bucket)
        self._ui_post(self._refresh_metrics_label)

    def _refresh_metrics_label(self):
        if self.found_count > 0:
            self.summary_var.set(f"Найдено: {self.found_count} · {format_size(self.recovered_bytes)}")
            if hasattr(self, "open_btn"):
                self._set_btn_enabled(self.open_btn, True)
        else:
            self.summary_var.set("Найдено: 0")

    def _disk_worker(self, src: dict, out_dir: str, want_cats: set, start_offset: int, skip_mft: bool, run_deep: bool, save_partials: bool = True):
        dev = src["device"]
        total_size = int(src.get("size") or 0) or get_source_total_size(dev)
        cur_offset = start_offset
        last_cp_offset = start_offset
        mft_done = skip_mft
        completed_cleanly = False
        seen_fingerprints = set()
        t_start = time.monotonic()
        bytes_this_session = 0
        current_read_size = READ_BLOCK_SIZE
        consecutive_bad_reads = 0
        narrow_until_offset = 0
        last_disconnect_offset = -1
        same_offset_disconnects = 0

        def out_path_fn(category: str, sub: str, ext: str, custom_name: str = ""):
            if category in ("Фото", "Видео") and sub not in ("Превью_RAW", "Превью_из_битых"):
                top_f, sub_f, _ = classify_smart_v4(
                    category, custom_name, ext, "", b"", sub, is_thumb=False
                )
                return self._make_sorted_path(out_dir, top_f, sub_f, ext, custom_name)
            if sub in ("Превью_RAW", "Превью_из_битых"):
                return self._make_sorted_path(out_dir, "Превью и кэш", sub, ext, custom_name)
            return self._make_sorted_path(out_dir, category, sub, ext, custom_name)

        def check_space(needed: int) -> bool:
            return self._check_dest_free_space(out_dir, needed)

        def on_found(dest_path: str, ext_u: str, fsize: int, cat: str):
            rel_top = os.path.relpath(os.path.dirname(dest_path), out_dir).split(os.sep)[0]
            bucket = _top_folder_to_metric_bucket(rel_top) or cat
            self._record_found(out_dir, dest_path, ext_u, fsize, bucket)

        def on_status(msg: str):
            self._ui_post(self.status_var.set, msg)

        mount_dir = src.get("mount") or ""
        if mount_dir and os.path.isdir(mount_dir) and start_offset == 0 and not skip_mft:
            self._ui_post(self._update_progress, 2.0, "Этап 1/3 · Проверка корзины и недавно удалённых файлов...")
            scanned += self._scan_recycle_and_trash(mount_dir, out_dir, want_cats, seen_fingerprints)

        while not self.stop_flag.is_set():
            try:
                with SectorAlignedReader(dev, total_size=total_size) as f:
                    if total_size == 0:
                        try:
                            f.seek(0, os.SEEK_END)
                            total_size = f.tell()
                        except OSError:
                            total_size = 0

                    if not mft_done and not self.stop_flag.is_set():
                        def on_broken():
                            self.skipped_broken += 1

                        ntfs_parts = find_ntfs_partition_offsets(f)
                        for p_off in ntfs_parts:
                            if self.stop_flag.is_set():
                                break
                            scan_ntfs_deleted_mft(
                                f,
                                want_cats,
                                out_path_fn,
                                seen_fingerprints,
                                self.stop_flag,
                                self.pause_event,
                                on_found,
                                on_status,
                                check_space,
                                on_broken,
                                save_partials=save_partials,
                                part_offset=p_off,
                            )
                        if not self.stop_flag.is_set():
                            mft_done = True
                            self._save_checkpoint(
                                out_dir,
                                {
                                    "kind": "disk",
                                    "device": dev,
                                    "offset": cur_offset,
                                    "mft_done": True,
                                    "found_count": self.found_count,
                                    "file_seq": self.file_seq,
                                },
                            )

                    if not run_deep:
                        completed_cleanly = not self.stop_flag.is_set()
                        if completed_cleanly:
                            self._clear_checkpoint(out_dir)
                        break

                    f.seek(cur_offset)
                    while not self.stop_flag.is_set():
                        while self.pause_event.is_set() and not self.stop_flag.is_set():
                            time.sleep(0.25)
                        if self.stop_flag.is_set():
                            break

                        block_offset = cur_offset
                        if narrow_until_offset > 0 and block_offset >= narrow_until_offset:
                            current_read_size = READ_BLOCK_SIZE
                            narrow_until_offset = 0

                        try:
                            chunk = f.read(current_read_size)
                            consecutive_bad_reads = 0
                        except OSError as read_err:
                            winerr = getattr(read_err, "winerror", 0) or 0
                            eno = getattr(read_err, "errno", 0) or 0
                            if winerr in (21, 55, 1167, 433, 2, 3, 19, 1006, 1117) or eno in (19, 6):
                                raise
                            if current_read_size > 65536:
                                current_read_size = max(65536, current_read_size // 8)
                                narrow_until_offset = block_offset + READ_BLOCK_SIZE
                                f.seek(block_offset)
                                continue
                            consecutive_bad_reads += 1
                            skip_sz = 65536 if consecutive_bad_reads < 6 else 1024 * 1024
                            cur_offset = block_offset + skip_sz
                            if total_size > 0 and cur_offset >= total_size:
                                completed_cleanly = True
                                self._clear_checkpoint(out_dir)
                                break
                            f.seek(cur_offset)
                            self._ui_post(
                                self.status_var.set,
                                f"Пропуск битого сектора ({format_size(cur_offset)}) · Найдено: {self.found_count}",
                            )
                            continue

                        if not chunk:
                            completed_cleanly = True
                            self._clear_checkpoint(out_dir)
                            break

                        n = len(chunk)
                        pos = 0
                        next_offset = block_offset + n

                        while pos < n and not self.stop_flag.is_set():
                            found_any = False

                            if "Видео" in want_cats or "Фото" in want_cats:
                                ftyp_idx = chunk.find(b"ftyp", pos + 4)
                                if ftyp_idx != -1 and ftyp_idx >= 4:
                                    bstart = ftyp_idx - 4
                                    sz_box = struct.unpack(">I", chunk[bstart : bstart + 4])[0]
                                    brand = chunk[ftyp_idx + 4 : ftyp_idx + 8] if ftyp_idx + 8 <= n else b""
                                    if 16 <= sz_box <= 128 and (brand in VIDEO_BRANDS or brand in HEIC_BRANDS):
                                        abs_pos = block_offset + bstart
                                        res = carve_isobmff_64gb(f, abs_pos, out_path_fn, self.stop_flag, check_space, seen_fingerprints)
                                        f.seek(next_offset)
                                        if res:
                                            dest, cat, ext_u, fsz = res
                                            on_found(dest, ext_u, fsz, cat)
                                            pos = bstart + min(fsz, n - bstart)
                                            if abs_pos + fsz > next_offset:
                                                next_offset = ((abs_pos + fsz + SECTOR_SIZE - 1) // SECTOR_SIZE) * SECTOR_SIZE
                                            found_any = True
                                        else:
                                            self.skipped_broken += 1
                                            pos = ftyp_idx + 4
                                            found_any = True

                            if not found_any and "Видео" in want_cats:
                                mkv_idx = chunk.find(b"\x1a\x45\xdf\xa3", pos)
                                if mkv_idx != -1 and mkv_idx < pos + 4096:
                                    abs_pos = block_offset + mkv_idx
                                    res = carve_ebml_mkv_webm(f, abs_pos, out_path_fn, self.stop_flag, check_space, seen_fingerprints)
                                    f.seek(next_offset)
                                    if res:
                                        dest, cat, ext_u, fsz = res
                                        on_found(dest, ext_u, fsz, cat)
                                        pos = mkv_idx + min(fsz, n - mkv_idx)
                                        found_any = True

                            if not found_any and ("Видео" in want_cats or "Аудио" in want_cats or "Фото" in want_cats):
                                riff_idx = chunk.find(b"RIFF", pos)
                                if riff_idx != -1 and riff_idx + 12 <= n and chunk[riff_idx + 8 : riff_idx + 12] in (b"AVI ", b"WAVE", b"WEBP"):
                                    abs_pos = block_offset + riff_idx
                                    res = carve_riff_media(f, abs_pos, out_path_fn, self.stop_flag, check_space, seen_fingerprints)
                                    f.seek(next_offset)
                                    if res:
                                        dest, cat, ext_u, fsz = res
                                        if cat in want_cats:
                                            on_found(dest, ext_u, fsz, cat)
                                        else:
                                            try:
                                                os.remove(dest)
                                            except OSError:
                                                pass
                                        pos = riff_idx + min(fsz, n - riff_idx)
                                        found_any = True

                            if not found_any and "Фото" in want_cats:
                                jpg_idx = chunk.find(b"\xff\xd8\xff", pos)
                                if jpg_idx != -1:
                                    res = _parse_strict_jpeg_buffer(chunk, jpg_idx)
                                    if res == "NEED_MORE":
                                        f.seek(block_offset + jpg_idx)
                                        big_buf = f.read(MAX_PHOTO_SIZE)
                                        f.seek(next_offset)
                                        res = _parse_strict_jpeg_buffer(big_buf, 0)
                                    if res and res != "NEED_MORE":
                                        end_len, payload, date_dir = res
                                        fp = hashlib.md5(payload[:65536] + str(len(payload)).encode()).hexdigest()
                                        if fp not in seen_fingerprints and check_space(len(payload)):
                                            top_f, sub_f, bucket = classify_smart_v4(
                                                "Фото", "", "jpg", "", payload[:65536], date_dir
                                            )
                                            saved_path = self._make_sorted_path(out_dir, top_f, sub_f, "jpg")
                                            with open(saved_path, "wb") as wf:
                                                wf.write(payload)
                                            seen_fingerprints.add(fp)
                                            self._record_found(out_dir, saved_path, "JPG", len(payload), bucket)
                                        pos = jpg_idx + min(end_len, n - jpg_idx)
                                        found_any = True
                                    else:
                                        if save_partials:
                                            f.seek(block_offset + jpg_idx)
                                            probe_j = f.read(2 * 1024 * 1024)
                                            f.seek(next_offset)
                                            emb = _extract_embedded_jpeg_preview(probe_j)
                                            if emb:
                                                fp_e = hashlib.md5(emb).hexdigest()
                                                if fp_e not in seen_fingerprints and check_space(len(emb)):
                                                    saved_path = self._make_sorted_path(out_dir, "Превью и кэш", "Превью_из_битых", "jpg")
                                                    with open(saved_path, "wb") as wf:
                                                        wf.write(emb)
                                                    seen_fingerprints.add(fp_e)
                                                    self._record_found(out_dir, saved_path, "JPG (Превью)", len(emb), "Картинки")
                                        self.skipped_broken += 1
                                        pos = jpg_idx + 3
                                        found_any = True

                            if not found_any and "Фото" in want_cats:
                                png_idx = chunk.find(b"\x89PNG\r\n\x1a\n", pos)
                                if png_idx != -1:
                                    res = _parse_strict_png_buffer(chunk, png_idx)
                                    if res == "NEED_MORE":
                                        f.seek(block_offset + png_idx)
                                        big_buf = f.read(MAX_PHOTO_SIZE)
                                        f.seek(next_offset)
                                        res = _parse_strict_png_buffer(big_buf, 0)
                                    if res and res != "NEED_MORE":
                                        end_len, payload = res
                                        fp = hashlib.md5(payload[:65536] + str(len(payload)).encode()).hexdigest()
                                        if fp not in seen_fingerprints and check_space(len(payload)):
                                            top_f, sub_f, bucket = classify_smart_v4(
                                                "Фото", "", "png", "", payload[:64], "Без_даты"
                                            )
                                            saved_path = self._make_sorted_path(out_dir, top_f, sub_f, "png")
                                            with open(saved_path, "wb") as wf:
                                                wf.write(payload)
                                            seen_fingerprints.add(fp)
                                            self._record_found(out_dir, saved_path, "PNG", len(payload), bucket)
                                        pos = png_idx + min(end_len, n - png_idx)
                                        found_any = True
                                    else:
                                        self.skipped_broken += 1
                                        pos = png_idx + 8
                                        found_any = True

                            if not found_any and "Документы" in want_cats:
                                pdf_idx = chunk.find(b"%PDF-1.", pos)
                                if pdf_idx != -1:
                                    eof_idx = chunk.find(b"%%EOF", pdf_idx + 16)
                                    if eof_idx != -1 and (eof_idx - pdf_idx) <= MAX_DOC_SIZE:
                                        payload = chunk[pdf_idx : eof_idx + 5]
                                        fp = hashlib.md5(payload[:65536] + str(len(payload)).encode()).hexdigest()
                                        if fp not in seen_fingerprints and check_space(len(payload)):
                                            saved_path = self._make_sorted_path(out_dir, "Документы", "PDF", "pdf")
                                            with open(saved_path, "wb") as wf:
                                                wf.write(payload)
                                            seen_fingerprints.add(fp)
                                            self._record_found(out_dir, saved_path, "PDF", len(payload), "Документы")
                                        pos = eof_idx + 5
                                        found_any = True

                            if not found_any and ("Архивы" in want_cats or "Документы" in want_cats):
                                zip_idx = chunk.find(b"PK\x03\x04", pos)
                                if zip_idx != -1:
                                    eocd = chunk.find(b"PK\x05\x06", zip_idx + 30)
                                    if eocd != -1 and eocd + 22 <= n:
                                        c_len = struct.unpack("<H", chunk[eocd + 20 : eocd + 22])[0]
                                        end_z = eocd + 22 + c_len
                                        if end_z <= n and (end_z - zip_idx) <= MAX_DOC_SIZE:
                                            payload = chunk[zip_idx:end_z]
                                            ext = _detect_office_zip_ext(payload)
                                            cat = "Документы" if ext in ("docx", "xlsx", "pptx") else "Архивы"
                                            if cat in want_cats:
                                                fp = hashlib.md5(payload[:65536] + str(len(payload)).encode()).hexdigest()
                                                if fp not in seen_fingerprints and check_space(len(payload)):
                                                    sub = "Office" if cat == "Документы" else ""
                                                    saved_path = self._make_sorted_path(out_dir, cat, sub, ext)
                                                    with open(saved_path, "wb") as wf:
                                                        wf.write(payload)
                                                    seen_fingerprints.add(fp)
                                                    self._record_found(out_dir, saved_path, ext.upper(), len(payload), cat)
                                            pos = end_z
                                            found_any = True

                            if not found_any and "Архивы" in want_cats:
                                sz_idx = chunk.find(b"7z\xbc\xaf\x27\x1c", pos)
                                if sz_idx != -1 and sz_idx + 32 <= n:
                                    nh_off = struct.unpack("<Q", chunk[sz_idx + 12 : sz_idx + 20])[0]
                                    nh_sz = struct.unpack("<Q", chunk[sz_idx + 20 : sz_idx + 28])[0]
                                    end_7z = sz_idx + 32 + nh_off + nh_sz
                                    if 64 < (end_7z - sz_idx) <= MAX_DOC_SIZE and end_7z <= n:
                                        payload = chunk[sz_idx:end_7z]
                                        fp = hashlib.md5(payload[:65536] + str(len(payload)).encode()).hexdigest()
                                        if fp not in seen_fingerprints and check_space(len(payload)):
                                            saved_path = self._make_sorted_path(out_dir, "Архивы", "", "7z")
                                            with open(saved_path, "wb") as wf:
                                                wf.write(payload)
                                            seen_fingerprints.add(fp)
                                            self._record_found(out_dir, saved_path, "7Z", len(payload), "Архивы")
                                        pos = end_7z
                                        found_any = True

                            if not found_any:
                                break

                        cur_offset = next_offset
                        bytes_this_session += (cur_offset - block_offset)
                        f.seek(cur_offset)

                        if cur_offset - last_cp_offset >= CHECKPOINT_INTERVAL_BYTES:
                            self._save_checkpoint(
                                out_dir,
                                {
                                    "kind": "disk",
                                    "device": dev,
                                    "offset": cur_offset,
                                    "mft_done": mft_done,
                                    "found_count": self.found_count,
                                    "file_seq": self.file_seq,
                                },
                            )
                            last_cp_offset = cur_offset

                        elapsed = max(0.2, time.monotonic() - t_start)
                        speed = bytes_this_session / elapsed
                        if total_size > 0:
                            pct = min(99.9, (cur_offset / total_size) * 100.0)
                            rem = max(0, total_size - cur_offset) / max(1.0, speed)
                            eta = f" · Осталось: {format_eta(rem)}" if speed > 1024 * 100 else ""
                            txt = (
                                f"Проверено {format_size(cur_offset)} / {format_size(total_size)} "
                                f"({format_size(int(speed))}/с{eta}) · Целых: {self.found_count}"
                            )
                        else:
                            pct = 50.0
                            txt = f"Проверено {format_size(cur_offset)} ({format_size(int(speed))}/с) · Целых: {self.found_count}"
                        self._ui_post(self._update_progress, pct, txt)

                    if completed_cleanly or self.stop_flag.is_set():
                        break

            except PermissionError:
                self._ui_post(self._prompt_admin_elevation, src.get("label", dev))
                break
            except _NeverHitPermissionError:
                self._ui_post(
                    messagebox.showerror,
                    "Нужны права администратора",
                    "Чтобы напрямую читать флешку или диск, запустите Лазарь от имени администратора.",
                )
                break
            except OSError:
                self._save_checkpoint(
                    out_dir,
                    {
                        "kind": "disk",
                        "device": dev,
                        "offset": cur_offset,
                        "mft_done": mft_done,
                        "found_count": self.found_count,
                        "file_seq": self.file_seq,
                    },
                )
                if cur_offset == last_disconnect_offset:
                    same_offset_disconnects += 1
                else:
                    last_disconnect_offset = cur_offset
                    same_offset_disconnects = 1

                if same_offset_disconnects >= 2:
                    wait_txt = (
                        f"Диск перезагрузился на битом участке ({format_size(cur_offset)}). "
                        f"Жду переподключения, чтобы перепрыгнуть проблемный сектор..."
                    )
                else:
                    wait_txt = (
                        f"Связь с носителем пропала на {format_size(cur_offset)}! "
                        f"Подключите кабель обратно — жду (сохранено: {self.found_count})..."
                    )
                self._ui_post(self.status_var.set, wait_txt)
                while not self.stop_flag.is_set():
                    time.sleep(2.0)
                    try:
                        with SectorAlignedReader(dev, total_size=total_size) as test_f:
                            probe = test_f.read(512)
                            if probe:
                                if same_offset_disconnects >= 2:
                                    if not mft_done and cur_offset == 0:
                                        mft_done = True
                                        msg = "Диск на связи! Пропускаю битую таблицу MFT и перехожу к глубокому поиску..."
                                    else:
                                        skip_table = (
                                            64 * 1024 * 1024,
                                            256 * 1024 * 1024,
                                            1024 * 1024 * 1024,
                                            2 * 1024 * 1024 * 1024,
                                        )
                                        skip_step = skip_table[min(same_offset_disconnects - 2, len(skip_table) - 1)]
                                        cur_offset += skip_step
                                        last_disconnect_offset = cur_offset
                                        self._save_checkpoint(
                                            out_dir,
                                            {
                                                "kind": "disk",
                                                "device": dev,
                                                "offset": cur_offset,
                                                "mft_done": mft_done,
                                                "found_count": self.found_count,
                                                "file_seq": self.file_seq,
                                            },
                                        )
                                        msg = f"Диск на связи! Пропущен тяжёлый битый участок (+{format_size(skip_step)}), продолжаю с {format_size(cur_offset)}..."
                                else:
                                    msg = f"Диск снова на связи! Продолжаю с {format_size(cur_offset)}..."
                                self._ui_post(self.status_var.set, msg)
                                break
                    except OSError:
                        continue

        if self.stop_flag.is_set() and not completed_cleanly:
            self._save_checkpoint(
                out_dir,
                {
                    "kind": "disk",
                    "device": dev,
                    "offset": cur_offset,
                    "mft_done": mft_done,
                    "found_count": self.found_count,
                    "file_seq": self.file_seq,
                },
            )

        self._write_report(out_dir, src["label"], cur_offset, completed_cleanly)
        self._ui_post(self._finish_scan, cur_offset, completed_cleanly)

    def _extract_thumbdata_jpegs(self, thumb_path: str, out_dir: str, seen: set) -> int:
        saved = 0
        chunk_sz = 8 * 1024 * 1024
        try:
            with open(thumb_path, "rb") as tf:
                overlap = b""
                while not self.stop_flag.is_set():
                    while self.pause_event.is_set() and not self.stop_flag.is_set():
                        time.sleep(0.25)
                    raw = tf.read(chunk_sz)
                    if not raw:
                        break
                    buf = overlap + raw
                    pos = 0
                    n = len(buf)
                    while pos < n - 512 and not self.stop_flag.is_set():
                        idx = buf.find(b"\xff\xd8\xff", pos)
                        if idx == -1:
                            break
                        res = _parse_strict_jpeg_buffer(buf, idx, min_bytes=2048, min_dim=48)
                        if res and res != "NEED_MORE":
                            end_len, payload, _ = res
                            fp = hashlib.md5(payload).hexdigest()
                            if fp not in seen:
                                if not self._check_dest_free_space(out_dir, len(payload)):
                                    self.stop_flag.set()
                                    break
                                dest = self._make_sorted_path(out_dir, "Превью и кэш", "Кэш_телефона", "jpg")
                                with open(dest, "wb") as wf:
                                    wf.write(payload)
                                seen.add(fp)
                                self._record_found(out_dir, dest, "JPG (Кэш)", len(payload), "Картинки")
                                saved += 1
                            pos = idx + max(4, end_len)
                        else:
                            pos = idx + 3
                    overlap = buf[-512 * 1024 :] if len(buf) > 512 * 1024 else b""
        except OSError:
            pass
        return saved

    def _process_phone_file(
        self,
        fpath: str,
        orig_name: str,
        out_dir: str,
        want_cats: set,
        seen: set,
        move_file: bool = False,
        rel_path: str = "",
    ) -> int:
        try:
            fsize = os.path.getsize(fpath)
        except OSError:
            return 0
        if fsize < 2048:
            return 0

        fname = orig_name or os.path.basename(fpath)
        low_name = fname.lower()

        if ".thumbdata" in low_name or low_name.startswith("thumbdata"):
            if "Фото" in want_cats:
                self._extract_thumbdata_jpegs(fpath, out_dir, seen)
            return fsize

        ext = os.path.splitext(fname)[1].lower()
        if not ext:
            ext = os.path.splitext(os.path.basename(fpath))[1].lower()
        cat, uses_date = classify_extension_v3(ext)

        try:
            with open(fpath, "rb") as tf:
                sample = tf.read(65536)
        except OSError:
            return fsize

        if not cat:
            if sample.startswith(b"\xff\xd8\xff"):
                ext, cat, uses_date = ".jpg", "Фото", True
            elif sample.startswith(b"\x89PNG\r\n\x1a\n"):
                ext, cat, uses_date = ".png", "Фото", True
            elif len(sample) >= 12 and sample[0:4] == b"RIFF" and sample[8:12] == b"WEBP":
                ext, cat, uses_date = ".webp", "Фото", True
            elif len(sample) >= 12 and sample[4:8] == b"ftyp":
                brand = sample[8:12]
                if brand in HEIC_BRANDS:
                    ext, cat, uses_date = ".heic", "Фото", True
                else:
                    ext, cat, uses_date = ".mp4", "Видео", True
            elif sample.startswith(b"%PDF-"):
                ext, cat, uses_date = ".pdf", "Документы", False
            elif sample.startswith(b"\x1a\x45\xdf\xa3"):
                ext, cat, uses_date = ".mkv", "Видео", True

        if not cat or cat not in want_cats:
            return fsize
        if fsize < 4096 and not low_name.startswith(".trashed-"):
            return fsize

        fp = hashlib.md5(sample + str(fsize).encode()).hexdigest()
        if fp in seen:
            return fsize
        seen.add(fp)

        if not self._check_dest_free_space(out_dir, fsize):
            self.stop_flag.set()
            return fsize

        date_sub = get_file_date_folder(fpath) if uses_date else ""
        top_folder, sub_folder, metric_bucket = classify_smart_v4(
            cat,
            orig_name=fname,
            ext=ext.lstrip("."),
            rel_path=rel_path,
            head=sample,
            date_sub=date_sub,
            is_thumb=False,
        )
        clean_name = re.sub(r"^\.trashed-\d+-", "", fname)
        dest = self._make_sorted_path(out_dir, top_folder, sub_folder, ext.lstrip("."), clean_name)
        moved_ok = False
        for _mv_try in range(3):
            try:
                if move_file:
                    shutil.move(fpath, dest)
                else:
                    shutil.copy2(fpath, dest)
                moved_ok = True
                break
            except OSError:
                time.sleep(0.12)
        if not moved_ok and move_file:
            try:
                shutil.copy2(fpath, dest)
                moved_ok = True
            except OSError:
                moved_ok = False
        if not moved_ok:
            return fsize
        self._record_found(out_dir, dest, ext.lstrip(".").upper(), fsize, metric_bucket)
        return fsize

    def _run_win_wpd_mtp(
        self,
        src: dict,
        out_dir: str,
        stage_root: str,
        want_cats: set,
        seen: set,
        watchdog: dict = None,
        phone_zones: dict = None,
    ):
        win_access = _load_win_wpd_module()
        if win_access is None:
            return False, 0, False

        zones = phone_zones or {"messengers": True, "camera": True, "media": True, "other_android": True}
        mtp_name = src.get("mtp_name") or src.get("label") or "Телефон MTP"
        mtp_path = src.get("mtp_path") or ""
        scanned = 0
        files_processed = 0
        items_seen = 0
        dirs_done = 0
        dev = None
        co_init = False
        abort_evt = watchdog.get("abort") if watchdog else None

        def _touch(cur_item: str = None):
            if watchdog is not None:
                watchdog["last_activity"] = time.monotonic()
                if cur_item is not None:
                    watchdog["current_item"] = cur_item

        def _should_stop() -> bool:
            return self.stop_flag.is_set() or (abort_evt is not None and abort_evt.is_set())

        allowed_exts = set()
        if "Фото" in want_cats:
            allowed_exts |= IMAGE_EXTS
        if "Видео" in want_cats:
            allowed_exts |= VIDEO_EXTS
        if "Документы" in want_cats:
            allowed_exts |= DOC_EXTS
        if "Архивы" in want_cats:
            allowed_exts |= ARCHIVE_EXTS
        if "Аудио" in want_cats:
            allowed_exts |= AUDIO_EXTS

        hard_skip_dirs = {
            "obb", "code_cache", "shader_cache", "gpucache", "webview", "app_webview",
            "lib", "oat", "dex", "no_backup", "shared_prefs", "databases", "logs", "log", "crash",
        }
        skip_names = {".nomedia", "desktop.ini", "thumbs.db"}
        media_dir_re = re.compile(
            r"thumb|trash|cache|files|whatsapp|telegram|challegram|viber|vkontakte|instagram|tiktok|dcim|pictures|movies|camera|huawei|download|documents|photo|video|gallery|screenshot|record|изображ|фото|видео|загрузк|документ|камера",
            re.IGNORECASE,
        )

        def _extract_wpd_children(node, raise_on_err: bool = False):
            if node is None:
                return []
            if isinstance(node, (list, tuple)):
                return list(node)
            if hasattr(node, "get_children") and callable(node.get_children):
                try:
                    res = node.get_children()
                    return list(res) if res else []
                except Exception:
                    if raise_on_err:
                        raise
                    return []
            ch_attr = getattr(node, "children", None)
            if callable(ch_attr):
                try:
                    res = ch_attr()
                    return list(res) if res else []
                except Exception:
                    if raise_on_err:
                        raise
                    return []
            if isinstance(ch_attr, (list, tuple)):
                return list(ch_attr)
            return []

        def _get_wpd_storages(dev_obj):
            if dev_obj is None:
                return []
            for attempt in range(2):
                try:
                    if hasattr(dev_obj, "get_content") and callable(dev_obj.get_content):
                        rc = dev_obj.get_content()
                        ch = _extract_wpd_children(rc)
                        if ch:
                            return ch
                except Exception:
                    pass
                try:
                    ch2 = _extract_wpd_children(dev_obj)
                    if ch2:
                        return ch2
                except Exception:
                    pass
                if attempt == 0 and hasattr(dev_obj, "open") and callable(dev_obj.open):
                    try:
                        dev_obj.open()
                    except Exception:
                        pass
                else:
                    break
            return []

        global _WPD_LAST_ERROR
        try:
            co_init = _wpd_com_init()
            _touch("")
            self._ui_post(self.status_var.set, f"Телефон ({mtp_name}): прямое подключение WPD (без окон Windows)...")

            devs = win_access.get_portable_devices() or []
            if not devs:
                _WPD_LAST_ERROR = "WPD: get_portable_devices() вернул пустой список"
                return False, 0, False

            preferred = []
            others = []
            for d in devs:
                d_id = str(getattr(d, "devicename", "") or getattr(d, "serialnumber", "") or "")
                d_name = str(getattr(d, "name", "") or "")
                d_desc = str(getattr(d, "description", "") or "")
                is_match = False
                if mtp_path and d_id and (d_id == mtp_path or d_id.lower() in mtp_path.lower() or mtp_path.lower() in d_id.lower()):
                    is_match = True
                elif mtp_name and (
                    d_name == mtp_name
                    or (d_name and d_name.lower() in mtp_name.lower())
                    or (d_desc and d_desc.lower() in mtp_name.lower())
                ):
                    is_match = True
                (preferred if is_match else others).append(d)

            top_children = []
            for cand in preferred + others:
                _touch("")
                ch = _get_wpd_storages(cand)
                if ch:
                    dev = cand
                    top_children = ch
                    break

            for d in devs:
                if d is not dev and hasattr(d, "close"):
                    try:
                        d.close()
                    except Exception:
                        pass

            if not top_children:
                _WPD_LAST_ERROR = f"WPD: найдено устройств {len(devs)}, но память телефона закрыта/пуста"
                return False, 0, False
            _WPD_LAST_ERROR = ""

            def is_wpd_dir(item, depth: int) -> bool:
                if depth == 0:
                    return True
                ct = getattr(item, "content_type", None)
                if ct in (0, 1):
                    return True
                ct_s = str(ct or "").lower()
                if any(k in ct_s for k in ("folder", "functional", "storage", "device")):
                    return True
                if "file" in ct_s:
                    return False
                return getattr(item, "size", 0) == 0 and hasattr(item, "get_children") and "." not in str(getattr(item, "name", ""))

            done_dirs_set = watchdog.get("done_dirs") if watchdog is not None else set()
            done_files_set = watchdog.get("done_files") if watchdog is not None else set()
            blocked_set = watchdog.get("blocked_items") if watchdog is not None else set()
            existing_ns_set = watchdog.get("existing_ns") if watchdog is not None else set()
            save_cp_cb = watchdog.get("save_cp") if watchdog is not None else None
            done_dirs_low = {d.lower() for d in done_dirs_set}
            done_files_low = {f.lower() for f in done_files_set}
            blocked_low = {b.lower() for b in blocked_set}
            consecutive_errors = 0
            disconnected = False

            def walk_wpd(node, rel_path: str, depth: int, allow_cache: bool = True):
                nonlocal scanned, files_processed, items_seen, dirs_done, consecutive_errors, disconnected
                if depth > 14 or _should_stop() or disconnected:
                    return
                rel_low = rel_path.lower()
                if rel_low in done_dirs_low or rel_low in blocked_low:
                    return
                dirs_done += 1
                _touch(rel_path)
                self._ui_post(
                    self._update_progress,
                    min(95.0, 5.0 + (files_processed % 90)),
                    f"Телефон ({mtp_name}): {rel_path} · Сохранено: {self.found_count}",
                )
                try:
                    children = _extract_wpd_children(node, raise_on_err=True)
                except Exception:
                    consecutive_errors += 1
                    if consecutive_errors >= 12:
                        disconnected = True
                        if watchdog is not None:
                            watchdog["disconnected"] = True
                        if save_cp_cb:
                            save_cp_cb(scanned)
                    return
                consecutive_errors = 0
                _touch(rel_path)
                if not children:
                    if not disconnected and not _should_stop():
                        done_dirs_set.add(rel_path)
                        done_dirs_low.add(rel_low)
                        if save_cp_cb:
                            save_cp_cb(scanned)
                    return

                file_items = []
                dir_items = []
                for item in children:
                    iname = str(getattr(item, "name", "") or "").strip()
                    if not iname:
                        continue
                    ilow = iname.lower()
                    if is_wpd_dir(item, depth + 1):
                        if ilow in hard_skip_dirs:
                            continue
                        if (not allow_cache) and ilow == "cache":
                            continue
                        dir_items.append((iname, item))
                    else:
                        file_items.append((iname, item))

                dir_items.sort(key=lambda pair: _phone_dir_priority(pair[0], rel_path))

                for iname, item in file_items:
                    if _should_stop() or disconnected:
                        return
                    while self.pause_event.is_set() and not _should_stop():
                        _touch()
                        time.sleep(0.25)

                    items_seen += 1
                    if items_seen % 15 == 0:
                        _touch(rel_path)

                    low = iname.lower()
                    if low in skip_names:
                        continue

                    item_key = f"{rel_path}/{iname}"
                    item_low = item_key.lower()
                    if item_low in done_files_low or item_low in blocked_low:
                        continue

                    ext = os.path.splitext(low)[1]
                    is_special = ("thumbdata" in low) or low.startswith(".trashed-")
                    want = False
                    if is_special:
                        want = True
                    elif ext and ext in allowed_exts:
                        want = True
                    elif (not ext) and media_dir_re.search(rel_path):
                        want = True
                    if not want:
                        continue

                    raw_size = getattr(item, "size", None)
                    fsize_est = int(raw_size or 0)
                    if raw_size is not None and fsize_est == 0 and not is_special:
                        continue

                    clean_low = re.sub(r"^\.trashed-\d+-", "", low)
                    if fsize_est > 0 and not is_special and (clean_low, fsize_est) in existing_ns_set:
                        done_files_set.add(item_key)
                        done_files_low.add(item_low)
                        files_processed += 1
                        continue

                    if fsize_est > 0 and not self._check_dest_free_space(out_dir, fsize_est):
                        self.stop_flag.set()
                        return

                    _touch(item_key)
                    if fsize_est >= 8 * 1024 * 1024 or files_processed == 0 or files_processed % 5 == 0:
                        sz_txt = f" ({format_size(fsize_est)})" if fsize_est > 0 else ""
                        self._ui_post(
                            self._update_progress,
                            min(95.0, 5.0 + (files_processed % 90)),
                            f"Телефон ({mtp_name}): {iname}{sz_txt} · Сохранено: {self.found_count}",
                        )

                    safe_tmp = re.sub(r'[<>:"/\\|?*]', "_", iname)[:80] or f"item_{files_processed}"
                    tmp_path = os.path.join(stage_root, f"wpd_{files_processed}_{safe_tmp}")
                    try:
                        if hasattr(item, "download_file"):
                            item.download_file(tmp_path)
                        elif hasattr(item, "download"):
                            item.download(tmp_path)
                        else:
                            continue
                    except Exception:
                        if os.path.exists(tmp_path):
                            try:
                                os.remove(tmp_path)
                            except OSError:
                                pass
                        # Mark unreadable/locked file so we never stall or loop on it after reconnect
                        blocked_set.add(item_key)
                        blocked_low.add(item_low)
                        consecutive_errors += 1
                        _touch(rel_path)
                        if consecutive_errors >= 25:
                            disconnected = True
                            if watchdog is not None:
                                watchdog["disconnected"] = True
                            if save_cp_cb:
                                save_cp_cb(scanned)
                            return
                        continue

                    if not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) == 0:
                        if os.path.exists(tmp_path):
                            try:
                                os.remove(tmp_path)
                            except OSError:
                                pass
                        blocked_set.add(item_key)
                        blocked_low.add(item_low)
                        consecutive_errors += 1
                        if consecutive_errors >= 25:
                            disconnected = True
                            if watchdog is not None:
                                watchdog["disconnected"] = True
                            if save_cp_cb:
                                save_cp_cb(scanned)
                            return
                        continue

                    consecutive_errors = 0
                    _touch(rel_path)
                    if _should_stop():
                        if os.path.exists(tmp_path):
                            try:
                                os.remove(tmp_path)
                            except OSError:
                                pass
                        return

                    files_processed += 1
                    got_b = self._process_phone_file(
                        tmp_path, iname, out_dir, want_cats, seen, move_file=True, rel_path=rel_path
                    )
                    scanned += got_b
                    if got_b > 0 and fsize_est > 0:
                        existing_ns_set.add((clean_low, fsize_est))
                    if os.path.exists(tmp_path):
                        try:
                            os.remove(tmp_path)
                        except OSError:
                            pass

                    done_files_set.add(item_key)
                    done_files_low.add(item_low)
                    if save_cp_cb and (files_processed == 1 or files_processed % 5 == 0):
                        save_cp_cb(scanned)

                    if files_processed == 1 or files_processed % 3 == 0:
                        self._ui_post(
                            self._update_progress,
                            min(95.0, 5.0 + (files_processed % 90)),
                            f"Телефон ({mtp_name}): обработано {files_processed} · Сохранено: {self.found_count} ({format_size(self.recovered_bytes)})",
                        )

                for iname, item in dir_items:
                    if _should_stop() or disconnected:
                        return
                    next_rel = f"{rel_path}/{iname}" if rel_path else iname
                    walk_wpd(item, next_rel, depth + 1, allow_cache=allow_cache)

                if not _should_stop() and not disconnected:
                    done_dirs_set.add(rel_path)
                    done_dirs_low.add(rel_low)
                    if save_cp_cb:
                        save_cp_cb(scanned)

            for st in top_children:
                if _should_stop() or disconnected:
                    break
                st_name = str(getattr(st, "name", "") or "Память телефона")
                _touch(st_name)
                self._ui_post(self.status_var.set, f"Телефон ({mtp_name}): открываю «{st_name}»...")
                try:
                    root_entries = _extract_wpd_children(st, raise_on_err=True)
                except Exception:
                    consecutive_errors += 1
                    if consecutive_errors >= 5:
                        disconnected = True
                        if watchdog is not None:
                            watchdog["disconnected"] = True
                    continue
                _touch(st_name)

                root_map = {}
                root_dirs = []
                for it in root_entries:
                    nm = str(getattr(it, "name", "") or "").strip()
                    if nm and is_wpd_dir(it, 1):
                        root_map[nm.lower()] = (nm, it)
                        root_dirs.append((nm, it))

                messenger_pkgs = []
                other_android_pkgs = []
                if "android" in root_map and (zones["messengers"] or zones["other_android"] or zones["camera"]):
                    and_name, and_node = root_map["android"]
                    _touch(f"{st_name}/{and_name}")
                    self._ui_post(self.status_var.set, f"Телефон ({mtp_name}): поиск кэша Telegram/WhatsApp в Android...")
                    try:
                        and_sub = _extract_wpd_children(and_node, raise_on_err=True)
                    except Exception:
                        and_sub = []
                    _touch(f"{st_name}/{and_name}")
                    for sub_it in and_sub:
                        snm = str(getattr(sub_it, "name", "") or "").strip()
                        if snm.lower() not in ("data", "media"):
                            continue
                        _touch(f"{st_name}/{and_name}/{snm}")
                        self._ui_post(self.status_var.set, f"Телефон ({mtp_name}): читаю {and_name}/{snm}...")
                        try:
                            pkgs = _extract_wpd_children(sub_it, raise_on_err=True)
                        except Exception:
                            pkgs = []
                        _touch(f"{st_name}/{and_name}/{snm}")
                        for pkg_it in pkgs:
                            pnm = str(getattr(pkg_it, "name", "") or "").strip()
                            if not pnm or _is_junk_android_pkg(pnm):
                                continue
                            prel = f"{st_name}/{and_name}/{snm}/{pnm}"
                            if _is_messenger_or_gallery_pkg(pnm):
                                messenger_pkgs.append((pnm, pkg_it, prel))
                            else:
                                other_android_pkgs.append((pnm, pkg_it, prel))
                    messenger_pkgs.sort(key=lambda x: _phone_dir_priority(x[0], "android/data"))

                # STAGE 1A: Messengers & caches (Android/data/org.telegram.messenger/cache, WhatsApp, Viber, VK...)
                if zones["messengers"]:
                    for top_m in ("telegram", "whatsapp", "viber", "vk"):
                        if top_m in root_map and not _should_stop() and not disconnected:
                            nm, node = root_map[top_m]
                            walk_wpd(node, f"{st_name}/{nm}", 1, allow_cache=True)
                    for pnm, pkg_it, prel in messenger_pkgs:
                        if _should_stop() or disconnected:
                            break
                        walk_wpd(pkg_it, prel, 3, allow_cache=True)

                # STAGE 1B: Camera & Gallery (DCIM, Camera, .thumbnails, .trash)
                if zones["camera"]:
                    for top_c in ("dcim", "camera"):
                        if top_c in root_map and not _should_stop() and not disconnected:
                            nm, node = root_map[top_c]
                            walk_wpd(node, f"{st_name}/{nm}", 1, allow_cache=True)

                # STAGE 1C: Screenshots, Pictures, Movies, Downloads, Documents, Huawei, Recordings
                if zones["media"]:
                    for top_med in ("screenshots", "pictures", "movies", "recordings", "download", "downloads", "documents", "huawei", "music"):
                        if top_med in root_map and not _should_stop() and not disconnected:
                            nm, node = root_map[top_med]
                            walk_wpd(node, f"{st_name}/{nm}", 1, allow_cache=True)

                # STAGE 2: Other non-junk Android/data apps + custom folders
                if zones["other_android"]:
                    handled_roots = {
                        "android", "dcim", "camera", "telegram", "whatsapp", "viber", "vk",
                        "screenshots", "pictures", "movies", "recordings", "download", "downloads",
                        "documents", "huawei", "music", "alarms", "notifications", "ringtones", "podcasts",
                    }
                    for nm, node in root_dirs:
                        if nm.lower() in handled_roots or nm.lower() in hard_skip_dirs:
                            continue
                        if _should_stop() or disconnected:
                            break
                        walk_wpd(node, f"{st_name}/{nm}", 1, allow_cache=False)
                    for pnm, pkg_it, prel in other_android_pkgs:
                        if _should_stop() or disconnected:
                            break
                        walk_wpd(pkg_it, prel, 3, allow_cache=False)

            completed_cleanly = (not _should_stop()) and (not disconnected)
            return True, scanned, completed_cleanly
        except Exception as wpd_exc:
            _WPD_LAST_ERROR = f"{type(wpd_exc).__name__}: {wpd_exc}"
            return False, scanned, False
        finally:
            if dev is not None and hasattr(dev, "close"):
                try:
                    dev.close()
                except Exception:
                    pass
            _wpd_com_uninit(co_init)

    def _wait_for_win_mtp_reconnect(
        self, mtp_name: str, max_wait_sec: int = 600, require_replug: bool = False
    ) -> bool:
        deadline = time.monotonic() + max_wait_sec
        saw_unplug = not require_replug
        if require_replug:
            try:
                self._ui_post(self.root.bell)
            except Exception:
                pass
        while not self.stop_flag.is_set() and time.monotonic() < deadline:
            try:
                devs = find_windows_mtp_devices()
            except Exception:
                devs = []

            if not saw_unplug:
                if not devs:
                    saw_unplug = True
                    self._ui_post(
                        self.status_var.set,
                        f"Кабель отключён — теперь ВСТАВЬТЕ кабель обратно и выберите «Передача файлов» (Сохранено: {self.found_count})",
                    )
                else:
                    self._ui_post(
                        self.status_var.set,
                        f"Телефон «{mtp_name}» завис на USB — ВЫДЕРНИТЕ кабель и вставьте обратно (Сохранено: {self.found_count})",
                    )
            else:
                if devs:
                    for _ in range(10):
                        if self.stop_flag.is_set():
                            return False
                        time.sleep(0.25)
                    self._ui_post(
                        self.status_var.set,
                        f"Телефон «{mtp_name}» снова на связи! Продолжаю ровно с места остановки...",
                    )
                    return True
                self._ui_post(
                    self.status_var.set,
                    f"Связь с телефоном «{mtp_name}» пропала — подключите кабель и разблокируйте экран (Сохранено: {self.found_count})",
                )

            for _ in range(6):
                if self.stop_flag.is_set():
                    return False
                time.sleep(0.25)
        return False

    def _win_mtp_worker(
        self,
        src: dict,
        out_dir: str,
        want_cats: set,
        resume_cp: dict = None,
        phone_zones: dict = None,
    ):
        scanned = int(resume_cp.get("scanned", 0)) if resume_cp else 0
        seen = set(resume_cp.get("seen_fps", [])) if resume_cp else set()
        completed_cleanly = False
        mtp_name = src.get("mtp_name") or src.get("label") or "Телефон MTP"
        mtp_path = src.get("mtp_path") or ""
        zones = phone_zones or {"messengers": True, "camera": True, "media": True, "other_android": True}

        os.makedirs(out_dir, exist_ok=True)
        stage_root = os.path.join(out_dir, f"_lazarus_mtp_{int(time.time())}")
        os.makedirs(stage_root, exist_ok=True)

        self._ui_post(self.status_var.set, "Проверка уже сохранённых файлов...")
        existing_rows = []
        existing_ns, existing_fps, existing_counts, existing_total, existing_bytes = _scan_existing_recovered(
            out_dir, self.stop_flag, rows_out=existing_rows
        )
        seen |= existing_fps
        if existing_total > self.found_count:
            self.found_count = existing_total
            self.file_seq = max(self.file_seq, existing_total)
            self.recovered_bytes = max(self.recovered_bytes, existing_bytes)
            for k in self.counts:
                self.counts[k] = max(self.counts[k], existing_counts.get(k, 0))
            self._ui_post(self._refresh_metrics_label)
        if existing_rows and not self._recovered_items:
            for r_path, r_folder, r_fn, r_sz, r_bucket in existing_rows:
                self._ui_post(self._add_row, r_path, r_folder, r_fn, r_sz, r_bucket)

        raw_blocked = set(resume_cp.get("blocked_items", [])) if resume_cp else set()
        # Only keep individual file paths (with extension) in blocked_items — never block whole folders!
        blocked_items = {b for b in raw_blocked if os.path.splitext(os.path.basename(b))[1]}
        completed_dirs = set(resume_cp.get("done_dirs", [])) if resume_cp else set()
        completed_files = set(resume_cp.get("done_files", [])) if resume_cp else set()
        cp_lock = threading.Lock()

        def _save_mtp_cp(extra_scanned: int = 0):
            with cp_lock:
                if not completed_files and not completed_dirs and not blocked_items and self.found_count == 0:
                    return
                self._save_checkpoint(
                    out_dir,
                    {
                        "kind": "win_mtp",
                        "device": src.get("device", ""),
                        "mtp_name": mtp_name,
                        "done_dirs": sorted(completed_dirs),
                        "done_files": sorted(completed_files),
                        "blocked_items": sorted(blocked_items),
                        "seen_fps": sorted(seen),
                        "counts": dict(self.counts),
                        "found_count": self.found_count,
                        "file_seq": self.file_seq,
                        "recovered_bytes": self.recovered_bytes,
                        "scanned": scanned + extra_scanned,
                    },
                )

        allowed_exts = set()
        type_keywords = []
        if "Фото" in want_cats:
            allowed_exts |= IMAGE_EXTS
            type_keywords.extend(["jpg", "jpeg", "png", "gif", "heic", "heif", "webp", "bmp", "raw", "dng", "nef", "cr2", "рисунок", "изображ", "фото", "image", "picture"])
        if "Видео" in want_cats:
            allowed_exts |= VIDEO_EXTS
            type_keywords.extend(["mp4", "mov", "m4v", "avi", "mkv", "3gp", "webm", "видео", "фильм", "клип", "video", "movie"])
        if "Документы" in want_cats:
            allowed_exts |= DOC_EXTS
            type_keywords.extend(["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "rtf", "txt", "документ", "таблиц", "презентац", "document", "text"])
        if "Архивы" in want_cats:
            allowed_exts |= ARCHIVE_EXTS
            type_keywords.extend(["zip", "rar", "7z", "архив", "сжатая", "archive", "compressed"])
        if "Аудио" in want_cats:
            allowed_exts |= AUDIO_EXTS
            type_keywords.extend(["mp3", "wav", "m4a", "flac", "ogg", "аудио", "звук", "музык", "audio", "sound"])

        global _WPD_LOAD_ERROR, _WPD_LAST_ERROR
        wpd_stalls = 0
        wpd_reconnects = 0
        wpd_crash_retries = 0
        wpd_rotations = 0
        wpd_soft_resets = 0
        wpd_ever_worked = False
        wpd_available = True
        wpd_retried_without_done_dirs = False
        wpd_run_idx = 0
        wpd_files_processed = max(0, self.found_count)
        wpd_dirs_done = 0
        recent_zero_byte_stalls = []
        wpd_stop_reason = ""
        # Proactive WPD session rotation: Huawei/EMUI MTP responder wedges after ~10-20 min
        # in one unbroken session. Rotating cleanly every 60 files or 4 min flushes phone & Windows
        # WPD handles before a freeze can ever happen!
        wpd_max_files_per_session = 60
        wpd_max_session_sec = 240.0

        def _wpd_pct() -> float:
            # Smooth living progress that advances visibly across folders & files
            step_val = (wpd_dirs_done * 0.6) + (wpd_files_processed * 0.35)
            return min(95.0, 5.0 + (step_val % 90.0))

        def _sleep_interruptible(sec: float):
            end_t = time.monotonic() + max(0.0, sec)
            while not self.stop_flag.is_set() and time.monotonic() < end_t:
                time.sleep(min(0.2, max(0.02, end_t - time.monotonic())))

        _win_keep_awake(True)
        try:
          while wpd_available and not self.stop_flag.is_set() and wpd_stalls < 120 and wpd_reconnects < 60:
            wpd_run_idx += 1
            run_stage = os.path.join(stage_root, f"wpd_r_{wpd_run_idx}")
            os.makedirs(run_stage, exist_ok=True)
            stop_file = os.path.join(run_stage, "_stop.flag")
            pause_file = os.path.join(run_stage, "_pause.flag")
            events_file = os.path.join(run_stage, "_wpd_events.jsonl")
            cfg_file = os.path.join(run_stage, "_wpd_cfg.json")

            cfg_payload = {
                "targetPath": mtp_path,
                "targetName": mtp_name,
                "stageRoot": run_stage,
                "stopFile": stop_file,
                "pauseFile": pause_file,
                "eventsFile": events_file,
                "allowedExts": sorted(allowed_exts),
                "skipItems": sorted(blocked_items | completed_files),
                "doneDirs": sorted(completed_dirs),
                "existingNS": [f"{nm}|{sz}" for nm, sz in existing_ns],
                "zones": zones,
                "maxFilesPerSession": wpd_max_files_per_session,
                "maxSessionSec": wpd_max_session_sec,
            }
            with open(cfg_file, "w", encoding="utf-8") as cf:
                json.dump(cfg_payload, cf, ensure_ascii=False)
            with open(events_file, "w", encoding="utf-8") as ef:
                ef.write("")

            if wpd_run_idx == 1:
                self._ui_post(self.status_var.set, f"Телефон ({mtp_name}): прямое подключение WPD (без окон Windows)...")

            wpd_proc = None
            try:
                wpd_proc = spawn_wpd_worker_process(cfg_file)
            except Exception as exc:
                _WPD_LAST_ERROR = f"spawn_wpd_worker: {type(exc).__name__}: {exc}"
                shutil.rmtree(run_stage, ignore_errors=True)
                wpd_available = False
                break

            read_pos = 0
            done_signal = False
            wpd_done_info = None
            wpd_import_failed = False
            wpd_not_found = False
            wpd_empty = False
            wpd_disconnected = False
            wpd_error_run = False
            wpd_rotate_run = False
            stalled_this_run = False
            stall_reason = ""

            active_try_key = ""
            active_try_name = ""
            active_try_size = 0
            active_try_fast = False
            active_tmp_path = ""
            file_start_ts = 0.0
            file_last_grow_ts = 0.0
            file_last_bytes = -1
            last_dir = ""
            last_activity_ts = time.monotonic()
            last_ui_ts = 0.0

            try:
                while not done_signal:
                    if self.stop_flag.is_set():
                        try:
                            with open(stop_file, "w", encoding="utf-8") as sf:
                                sf.write("1")
                        except OSError:
                            pass
                        break

                    if self.pause_event.is_set():
                        if not os.path.exists(pause_file):
                            try:
                                with open(pause_file, "w", encoding="utf-8") as pf:
                                    pf.write("1")
                            except OSError:
                                pass
                        pause_t0 = time.monotonic()
                        while self.pause_event.is_set() and not self.stop_flag.is_set():
                            time.sleep(0.2)
                        paused_dur = time.monotonic() - pause_t0
                        last_activity_ts += paused_dur
                        if active_tmp_path:
                            file_start_ts += paused_dur
                            file_last_grow_ts += paused_dur
                        if os.path.exists(pause_file):
                            try:
                                os.remove(pause_file)
                            except OSError:
                                pass
                        continue

                    new_lines = []
                    try:
                        with open(events_file, "rb") as ef:
                            ef.seek(read_pos)
                            raw_chunk = ef.read()
                            if raw_chunk:
                                last_nl = raw_chunk.rfind(b"\n")
                                if last_nl != -1:
                                    read_pos += last_nl + 1
                                    text = raw_chunk[: last_nl + 1].decode("utf-8", errors="replace")
                                    new_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                    except OSError:
                        pass

                    for raw_ln in new_lines:
                        try:
                            ev = json.loads(raw_ln)
                        except Exception:
                            continue
                        etype = ev.get("t", "")
                        now = time.monotonic()
                        last_activity_ts = now

                        if etype == "WPD_IMPORT_FAIL":
                            _WPD_LOAD_ERROR = str(ev.get("err") or "WPD unavailable")
                            wpd_import_failed = True
                            done_signal = True
                            break
                        elif etype == "WPD_READY":
                            wpd_ever_worked = True
                            recent_zero_byte_stalls.clear()
                            _WPD_LAST_ERROR = ""
                            self._ui_post(
                                self._update_progress,
                                _wpd_pct(),
                                f"Телефон ({mtp_name}): подключён по WPD · поиск фото и файлов...",
                            )
                            last_ui_ts = now
                        elif etype == "WPD_NOT_FOUND":
                            _WPD_LAST_ERROR = str(ev.get("err") or "device not found")
                            wpd_not_found = True
                            done_signal = True
                            break
                        elif etype == "WPD_EMPTY":
                            _WPD_LAST_ERROR = str(ev.get("err") or "storages empty")
                            wpd_empty = True
                            done_signal = True
                            break
                        elif etype == "WPD_DISCONNECTED":
                            wpd_disconnected = True
                            done_signal = True
                            break
                        elif etype == "WPD_ERROR":
                            _WPD_LAST_ERROR = str(ev.get("err") or "runtime error")
                            wpd_error_run = True
                            done_signal = True
                            break
                        elif etype == "WPD_ROTATE":
                            wpd_rotate_run = True
                            done_signal = True
                            break
                        elif etype == "WPD_DONE":
                            wpd_done_info = ev
                            done_signal = True
                            break
                        elif etype == "DIR":
                            last_dir = str(ev.get("rel") or "")
                            wpd_dirs_done += 1
                            active_try_key = ""
                            active_tmp_path = ""
                            if (now - last_ui_ts) >= 0.25 or wpd_dirs_done <= 3:
                                self._ui_post(
                                    self._update_progress,
                                    _wpd_pct(),
                                    f"Телефон ({mtp_name}): {last_dir} · Проверено: {wpd_files_processed} · Сохранено: {self.found_count}",
                                )
                                last_ui_ts = now
                        elif etype == "HB":
                            hb_rel = str(ev.get("rel") or last_dir)
                            if hb_rel:
                                last_dir = hb_rel
                            if (now - last_ui_ts) >= 1.0 and not active_tmp_path:
                                self._ui_post(
                                    self._update_progress,
                                    _wpd_pct(),
                                    f"Телефон ({mtp_name}): сканирую {last_dir or 'память'} · Проверено: {wpd_files_processed} · Сохранено: {self.found_count}",
                                )
                                last_ui_ts = now
                        elif etype == "SKIP_DONE":
                            key = str(ev.get("key") or "")
                            if key:
                                completed_files.add(key)
                            wpd_files_processed += 1
                            active_try_key = ""
                            active_tmp_path = ""
                            if (now - last_ui_ts) >= 0.35:
                                self._ui_post(
                                    self._update_progress,
                                    _wpd_pct(),
                                    f"Телефон ({mtp_name}): проверено {wpd_files_processed} · Сохранено: {self.found_count}",
                                )
                                last_ui_ts = now
                        elif etype == "SKIP_FAIL":
                            key = str(ev.get("key") or "")
                            if key:
                                blocked_items.add(key)
                                if len(blocked_items) % 5 == 0:
                                    _save_mtp_cp()
                            active_try_key = ""
                            active_tmp_path = ""
                        elif etype == "DONE_DIR":
                            rel_done = str(ev.get("rel") or "")
                            if rel_done:
                                completed_dirs.add(rel_done)
                                _save_mtp_cp()
                        elif etype == "TRY":
                            active_try_key = str(ev.get("key") or "")
                            active_try_name = str(ev.get("name") or os.path.basename(active_try_key))
                            active_try_size = int(ev.get("size") or 0)
                            active_try_fast = bool(ev.get("fast", False))
                            active_tmp_path = str(ev.get("tmp") or "")
                            file_start_ts = now
                            file_last_grow_ts = now
                            file_last_bytes = 0
                            if active_try_size > 0 and not self._check_dest_free_space(out_dir, active_try_size):
                                self.stop_flag.set()
                                try:
                                    with open(stop_file, "w", encoding="utf-8") as sf:
                                        sf.write("1")
                                except OSError:
                                    pass
                                done_signal = True
                                break
                            if (now - last_ui_ts) >= 0.25 or active_try_size >= 4 * 1024 * 1024 or wpd_files_processed == 0:
                                sz_txt = f" ({format_size(active_try_size)})" if active_try_size > 0 else ""
                                checked_disp = max(wpd_files_processed, self.found_count)
                                self._ui_post(
                                    self._update_progress,
                                    _wpd_pct(),
                                    f"Телефон ({mtp_name}): {active_try_name}{sz_txt} · Проверено: {checked_disp} · Сохранено: {self.found_count}",
                                )
                                last_ui_ts = now
                        elif etype == "MODE_FALLBACK":
                            active_try_fast = False
                            err_fb = str(ev.get("err") or "")
                            if err_fb and not _WPD_LAST_ERROR:
                                _WPD_LAST_ERROR = f"fast_stream_fallback: {err_fb}"
                        elif etype == "FILE":
                            staged_path = str(ev.get("tmp") or "")
                            rel_dir = str(ev.get("rel") or last_dir)
                            orig_name = str(ev.get("name") or os.path.basename(staged_path))
                            fsize_est = int(ev.get("size") or 0)
                            active_try_key = ""
                            active_tmp_path = ""
                            recent_zero_byte_stalls.clear()
                            wpd_files_processed += 1
                            got_b = 0
                            if staged_path and os.path.isfile(staged_path):
                                got_b = self._process_phone_file(
                                    staged_path, orig_name, out_dir, want_cats, seen, move_file=True, rel_path=rel_dir
                                )
                                scanned += got_b
                                if got_b > 0:
                                    clow = re.sub(r"^\.trashed-\d+-", "", orig_name.lower())
                                    existing_ns.add((clow, fsize_est if fsize_est > 0 else got_b))
                                if os.path.exists(staged_path):
                                    try:
                                        os.remove(staged_path)
                                    except OSError:
                                        pass
                            completed_files.add(f"{rel_dir}/{orig_name}")
                            last_activity_ts = time.monotonic()
                            if wpd_files_processed == 1 or wpd_files_processed % 5 == 0:
                                _save_mtp_cp()
                            if wpd_files_processed == 1 or (time.monotonic() - last_ui_ts) >= 0.25:
                                self._ui_post(
                                    self._update_progress,
                                    _wpd_pct(),
                                    f"Телефон ({mtp_name}): проверено {wpd_files_processed} · Сохранено: {self.found_count} ({format_size(self.recovered_bytes)})",
                                )
                                last_ui_ts = time.monotonic()

                    if done_signal:
                        break

                    now = time.monotonic()
                    if not new_lines:
                        if wpd_proc.poll() is not None:
                            # Drain any final events flushed right before process exit
                            time.sleep(0.15)
                            try:
                                with open(events_file, "rb") as ef:
                                    ef.seek(read_pos)
                                    tail_txt = ef.read().decode("utf-8", errors="replace")
                                for ln in tail_txt.splitlines():
                                    ln = ln.strip()
                                    if not ln:
                                        continue
                                    try:
                                        ev = json.loads(ln)
                                    except Exception:
                                        continue
                                    et = ev.get("t", "")
                                    if et == "WPD_IMPORT_FAIL":
                                        _WPD_LOAD_ERROR = str(ev.get("err") or "WPD unavailable")
                                        wpd_import_failed = True
                                    elif et == "WPD_NOT_FOUND":
                                        wpd_not_found = True
                                    elif et == "WPD_EMPTY":
                                        wpd_empty = True
                                    elif et == "WPD_DISCONNECTED":
                                        wpd_disconnected = True
                                    elif et == "WPD_ERROR":
                                        _WPD_LAST_ERROR = str(ev.get("err") or "runtime error")
                                        wpd_error_run = True
                                    elif et == "WPD_ROTATE":
                                        wpd_rotate_run = True
                                    elif et == "WPD_DONE":
                                        wpd_done_info = ev
                            except OSError:
                                pass
                            done_signal = True
                            break

                        # Three ironclad watchdogs:
                        # 1) Runaway file growth guard (defeats infinite RemoteRead write loops immediately!)
                        # 2) Per-file zero-progress stall guard (22s if flowing then stopped, 25-90s if 0 bytes)
                        # 3) Hard per-file wall-clock cap (max ~46s for a 3.3MB photo, up to 600s for huge videos)
                        if active_tmp_path:
                            cur_b = 0
                            try:
                                if os.path.isfile(active_tmp_path):
                                    cur_b = os.path.getsize(active_tmp_path)
                            except OSError:
                                cur_b = 0

                            if active_try_size > 0:
                                max_allowed_b = max(active_try_size + 8 * 1024 * 1024, int(active_try_size * 1.35))
                                if cur_b > max_allowed_b:
                                    stall_reason = "runaway_size"
                                    stalled_this_run = True
                                    break

                            if cur_b > file_last_bytes:
                                file_last_bytes = cur_b
                                file_last_grow_ts = now
                                last_activity_ts = now

                            el_sec = max(0, int(now - file_start_ts))
                            if (now - last_ui_ts) >= 0.4 and el_sec >= 1:
                                if cur_b > 0 and active_try_size > 0:
                                    sz_info = f" ({format_size(cur_b)} / {format_size(active_try_size)} · {el_sec}с)"
                                elif active_try_size > 0:
                                    sz_info = f" ({format_size(active_try_size)} · {el_sec}с)"
                                else:
                                    sz_info = f" ({el_sec}с)"
                                checked_disp = max(wpd_files_processed, self.found_count)
                                self._ui_post(
                                    self._update_progress,
                                    _wpd_pct(),
                                    f"Телефон ({mtp_name}): {active_try_name}{sz_info} · Проверено: {checked_disp} · Сохранено: {self.found_count}",
                                )
                                last_ui_ts = now

                            if file_last_bytes > 0:
                                no_grow_limit = 22.0
                            elif active_try_fast:
                                # Direct C IStream writes live to disk immediately (<1-2s on healthy USB)
                                no_grow_limit = 18.0
                            elif active_try_size > 0:
                                # Fallback download_file buffers in RAM before flushing
                                no_grow_limit = max(35.0, min(120.0, (active_try_size / (150 * 1024)) + 30.0))
                            else:
                                no_grow_limit = 45.0

                            if active_try_fast:
                                wall_limit = (
                                    max(45.0, min(600.0, (active_try_size / (200 * 1024)) + 35.0))
                                    if active_try_size > 0
                                    else 150.0
                                )
                            else:
                                wall_limit = (
                                    max(120.0, min(900.0, (active_try_size / (40 * 1024)) + 90.0))
                                    if active_try_size > 0
                                    else 240.0
                                )

                            if (now - file_last_grow_ts) >= no_grow_limit:
                                stall_reason = "no_progress"
                                stalled_this_run = True
                                break
                            if (now - file_start_ts) >= wall_limit:
                                stall_reason = "wall_timeout"
                                stalled_this_run = True
                                break
                        else:
                            idle_limit = 60.0 if wpd_ever_worked else 30.0
                            if (now - last_activity_ts) >= idle_limit:
                                stall_reason = "dir_timeout"
                                stalled_this_run = True
                                break

                        time.sleep(0.08)
            finally:
                _force_kill_process(wpd_proc)
                shutil.rmtree(run_stage, ignore_errors=True)

            if self.stop_flag.is_set():
                _save_mtp_cp()
                shutil.rmtree(stage_root, ignore_errors=True)
                self._write_report(out_dir, f"Телефон MTP (WPD): {mtp_name}", scanned, False)
                self._ui_post(self._finish_scan, scanned, False)
                return

            if wpd_done_info is not None and not self.stop_flag.is_set():
                d_dirs = int(wpd_done_info.get("dirs") or 0)
                d_seen = int(wpd_done_info.get("seen") or 0)
                d_skip_dirs = int(wpd_done_info.get("skipped_dirs") or 0)
                d_root_dirs = int(wpd_done_info.get("root_dirs") or 0)
                if d_root_dirs == 0 and d_dirs == 0 and d_seen == 0:
                    # Storage enumerated 0 folders (locked screen / USB Charging Only / MTP init glitch)
                    wpd_empty = True
                    completed_cleanly = False
                elif (
                    d_dirs == 0
                    and d_seen == 0
                    and d_skip_dirs > 0
                    and (completed_dirs or blocked_items)
                    and not wpd_retried_without_done_dirs
                ):
                    # Stale checkpoint skipped all folders — clear done_dirs & verify everything cleanly!
                    # Already-recovered files on disk are still skipped instantly via existing_ns (0 duplicates).
                    wpd_retried_without_done_dirs = True
                    completed_dirs.clear()
                    blocked_items = {b for b in blocked_items if os.path.splitext(os.path.basename(b))[1]}
                    completed_cleanly = False
                    _save_mtp_cp()
                    self._ui_post(
                        self.status_var.set,
                        f"Телефон ({mtp_name}): проверка всех папок телефона (уже сохранённые файлы пропускаются)...",
                    )
                    _sleep_interruptible(0.8)
                    continue
                else:
                    completed_cleanly = True

            if completed_cleanly:
                self._clear_checkpoint(out_dir)
                shutil.rmtree(stage_root, ignore_errors=True)
                self._write_report(out_dir, f"Телефон MTP (WPD): {mtp_name}", scanned, True)
                self._ui_post(self._finish_scan, scanned, True)
                return

            if wpd_import_failed:
                wpd_available = False
                break

            if wpd_rotate_run:
                # Proactive clean session rotation — NEVER counts as a stall or error!
                wpd_rotations += 1
                recent_zero_byte_stalls.clear()
                _save_mtp_cp()
                self._ui_post(
                    self._update_progress,
                    _wpd_pct(),
                    f"Телефон ({mtp_name}): плановое обновление USB-сеанса (#{wpd_rotations}) · Сохранено: {self.found_count}",
                )
                _sleep_interruptible(1.8)
                continue

            if stalled_this_run:
                wpd_stalls += 1
                if active_try_key:
                    had_bytes = file_last_bytes > 0
                    if not had_bytes:
                        recent_zero_byte_stalls.append(active_try_key)
                    else:
                        recent_zero_byte_stalls.clear()
                    blocked_items.add(active_try_key)

                    if len(recent_zero_byte_stalls) >= 2:
                        # Two consecutive 0-byte stalls = phone MTP responder wedged or screen locked.
                        # Unblock those innocent files, try automatic software USB/WPD reset (if admin),
                        # or wait for a real cable unplug + replug (never silently spin forever!).
                        for k in recent_zero_byte_stalls:
                            blocked_items.discard(k)
                        recent_zero_byte_stalls.clear()
                        _save_mtp_cp()
                        wpd_reconnects += 1
                        if is_admin():
                            wpd_soft_resets += 1
                            self._ui_post(
                                self.status_var.set,
                                f"Телефон ({mtp_name}): авто-сброс USB-соединения (#{wpd_soft_resets}) без выдёргивания кабеля...",
                            )
                            reset_ok = _win_soft_reset_wpd_device(mtp_name)
                            if reset_ok:
                                _sleep_interruptible(3.5)
                                self._ui_post(
                                    self.status_var.set,
                                    f"Телефон ({mtp_name}): USB обновлён программно · продолжаю (Сохранено: {self.found_count})",
                                )
                                continue
                        else:
                            # First attempt: quick 4s clean WPD session cooldown before asking to replug
                            if wpd_reconnects % 2 == 1:
                                self._ui_post(
                                    self.status_var.set,
                                    f"Телефон ({mtp_name}): сброс USB-сеанса (4с) · Сохранено: {self.found_count}",
                                )
                                _sleep_interruptible(4.0)
                                continue
                        if self._wait_for_win_mtp_reconnect(mtp_name, require_replug=True):
                            continue
                        wpd_stop_reason = "Телефон перестал отвечать — переподключите кабель и продолжите"
                        break

                    _save_mtp_cp()
                    reason_ru = "бесконечное чтение" if stall_reason == "runaway_size" else "завис"
                    self._ui_post(
                        self._update_progress,
                        _wpd_pct(),
                        f"Телефон ({mtp_name}): пропуск «{active_try_name}» ({reason_ru}) · продолжаю (Сохранено: {self.found_count})",
                    )
                    _sleep_interruptible(0.8)
                    continue
                else:
                    if not wpd_ever_worked:
                        # WPD itself hung during initial handshake — fall back cleanly
                        _WPD_LAST_ERROR = "WPD initial handshake timeout"
                        wpd_available = False
                        break
                    # On directory timeout, try software USB reset first if admin before skipping folder
                    if is_admin() and stall_reason == "dir_timeout" and (wpd_stalls % 2 == 1):
                        wpd_soft_resets += 1
                        _save_mtp_cp()
                        self._ui_post(
                            self.status_var.set,
                            f"Телефон ({mtp_name}): авто-сброс USB-сеанса (#{wpd_soft_resets})...",
                        )
                        if _win_soft_reset_wpd_device(mtp_name):
                            _sleep_interruptible(3.5)
                            continue
                    _save_mtp_cp()
                    short_dir = os.path.basename(last_dir) if last_dir else "папка"
                    self._ui_post(
                        self._update_progress,
                        _wpd_pct(),
                        f"Телефон ({mtp_name}): повторный вход в «{short_dir}» после сброса сеанса...",
                    )
                    _sleep_interruptible(2.0)
                    continue

            if wpd_disconnected or (wpd_not_found and (wpd_ever_worked or self.found_count > 0)):
                _save_mtp_cp()
                wpd_reconnects += 1
                if is_admin() and wpd_disconnected and _win_soft_reset_wpd_device(mtp_name):
                    _sleep_interruptible(3.5)
                    continue
                if self._wait_for_win_mtp_reconnect(mtp_name):
                    continue
                wpd_stop_reason = "Телефон не вернулся на связь"
                break

            if wpd_empty:
                if wpd_ever_worked or self.found_count > 0:
                    _save_mtp_cp()
                    wpd_reconnects += 1
                    if self._wait_for_win_mtp_reconnect(mtp_name):
                        continue
                    wpd_stop_reason = "Экран телефона заблокирован — разблокируйте и продолжите"
                    break
                # Storage locked before recovery even started — let fallback/warning handle cleanly
                wpd_available = False
                break

            if wpd_ever_worked and wpd_crash_retries < 25:
                wpd_crash_retries += 1
                if active_try_key:
                    blocked_items.add(active_try_key)
                _save_mtp_cp()
                self._ui_post(
                    self.status_var.set,
                    f"Телефон ({mtp_name}): перезапуск сеанса WPD ({wpd_crash_retries}/25) · Сохранено: {self.found_count}",
                )
                _sleep_interruptible(1.5)
                continue

            if not wpd_ever_worked:
                wpd_available = False
                break

            if not wpd_stop_reason:
                wpd_stop_reason = "Сеанс WPD завершён — нажмите «Начать восстановление» для продолжения"
            break
        finally:
          _win_keep_awake(False)

        if self.stop_flag.is_set():
            _save_mtp_cp()
            shutil.rmtree(stage_root, ignore_errors=True)
            self._write_report(out_dir, f"Телефон MTP: {mtp_name}", scanned, False)
            self._ui_post(self._finish_scan, scanned, False)
            return

        # If WPD already connected and worked, never fall back to noisy Windows Explorer CopyHere popups!
        if wpd_ever_worked:
            _save_mtp_cp()
            shutil.rmtree(stage_root, ignore_errors=True)
            self._write_report(out_dir, f"Телефон MTP (WPD): {mtp_name}", scanned, False)
            self._ui_post(self._finish_scan, scanned, False, wpd_stop_reason)
            return

        ps_code = r'''
param([string]$ConfigFile)
$ErrorActionPreference = 'SilentlyContinue'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$cfg = Get-Content -LiteralPath $ConfigFile -Raw -Encoding UTF8 | ConvertFrom-Json
$TargetPath = [string]$cfg.targetPath
$TargetName = [string]$cfg.targetName
$StageRoot  = [string]$cfg.stageRoot
$StopFile   = [string]$cfg.stopFile
$EventsFile = [string]$cfg.eventsFile
$TypeRegex  = [string]$cfg.typeRegex
$ZoneMessengers   = [bool]$cfg.zones.messengers
$ZoneCamera       = [bool]$cfg.zones.camera
$ZoneMedia        = [bool]$cfg.zones.media
$ZoneOtherAndroid = [bool]$cfg.zones.other_android

$allowedExts = @{}
foreach ($e in $cfg.allowedExts) { if ($e) { $allowedExts[$e.ToLower()] = $true } }
$skipItems = @{}
foreach ($s in $cfg.skipItems) { if ($s) { $skipItems[$s.ToLower()] = $true } }
$doneDirs = @{}
foreach ($d in $cfg.doneDirs) { if ($d) { $doneDirs[$d.ToLower()] = $true } }
$existingNS = @{}
foreach ($ns in $cfg.existingNS) { if ($ns) { $existingNS[$ns.ToLower()] = $true } }

function Emit-Event([string]$line) {
    try { [System.IO.File]::AppendAllText($EventsFile, $line + "`n", $utf8NoBom) } catch {}
}

$sh = New-Object -ComObject Shell.Application
$pc = $sh.Namespace(17)
if (-not $pc) { Emit-Event "MTP_NOT_FOUND"; exit 0 }

$devItem = $null
foreach ($it in @($pc.Items())) {
    if ($TargetPath -and $it.Path -eq $TargetPath) { $devItem = $it; break }
}
if (-not $devItem -and $TargetName) {
    foreach ($it in @($pc.Items())) {
        if ($it.Name -eq $TargetName) { $devItem = $it; break }
    }
}
if (-not $devItem) { Emit-Event "MTP_NOT_FOUND"; exit 0 }

function Open-ShellFolder($item) {
    $f = $null
    try { $f = $item.GetFolder } catch {}
    if (-not $f) { try { $f = $sh.Namespace($item.Path) } catch {} }
    return $f
}

$devFolder = Open-ShellFolder $devItem
if (-not $devFolder) { Emit-Event "MTP_EMPTY"; exit 0 }
$storages = @($devFolder.Items())
if ($storages.Count -eq 0) { Emit-Event "MTP_EMPTY"; exit 0 }

$hardSkipDirs = @('obb','code_cache','shader_cache','gpucache','webview','app_webview','lib','oat','dex','no_backup','shared_prefs','databases','logs','log','crash')
$skipFiles = @('.nomedia','desktop.ini','thumbs.db')
$junkPkgs = @('com.google.android.gms','com.google.android.gsf','com.android.vending','com.android.chrome','com.huawei.hms','com.huawei.hwid','com.huawei.appmarket','com.huawei.systemmanager','com.huawei.powergenie','com.huawei.android.launcher','com.android.systemui','com.android.providers','com.yandex.browser','org.mozilla')

function Is-MessengerPkg([string]$n) {
    $l = $n.ToLower()
    return ($l -match 'telegram|challegram|whatsapp|viber|vkontakte|instagram|tiktok|zhiliaoapp|musically|snapchat|discord|huawei\.photos|gallery|camera')
}
function Is-JunkPkg([string]$n) {
    $l = $n.ToLower()
    foreach ($j in $junkPkgs) { if ($l.StartsWith($j)) { return $true } }
    return $false
}

$script:seq = 0
$script:dirsDone = 0
$script:seenFiles = 0
$script:copiedFiles = 0
$script:consecFails = 0
$script:disconnected = $false

function Walk-MtpFolder($folder, [string]$relPath, [int]$depth, [bool]$allowCache) {
    if ($depth -gt 14 -or $script:disconnected -or (Test-Path $StopFile)) { return }
    $relLow = $relPath.ToLower()
    if ($doneDirs.ContainsKey($relLow) -or $skipItems.ContainsKey($relLow)) { return }

    $script:dirsDone++
    Emit-Event ("DIR|" + $relPath)

    $items = @()
    try { $items = @($folder.Items()) } catch {
        $script:consecFails++
        if ($script:consecFails -ge 12) { $script:disconnected = $true; Emit-Event "MTP_DISCONNECTED" }
        return
    }
    $script:consecFails = 0

    $filesList = @()
    $dirsList  = @()
    foreach ($it in $items) {
        if ($script:disconnected -or (Test-Path $StopFile)) { return }
        $nm = [string]$it.Name
        if (-not $nm) { continue }
        $nlow = $nm.ToLower()
        if ($it.IsFolder) {
            if ($hardSkipDirs -contains $nlow) { continue }
            if ((-not $allowCache) -and $nlow -eq 'cache') { continue }
            $dirsList += $it
        } else {
            $filesList += $it
        }
    }

    foreach ($it in $filesList) {
        if ($script:disconnected -or (Test-Path $StopFile)) { return }
        $name = [string]$it.Name
        $low = $name.ToLower()
        $itemKey = ($relPath + "/" + $name).ToLower()
        if ($skipFiles -contains $low -or $skipItems.ContainsKey($itemKey)) { continue }

        $script:seenFiles++
        if ($script:seenFiles % 25 -eq 0) { Emit-Event ("HB|" + $script:seenFiles + "|" + $relPath) }

        $ext = [System.IO.Path]::GetExtension($low)
        $itype = if ($it.Type) { ([string]$it.Type).ToLower() } else { '' }
        $isSpecial = ($low -like '*thumbdata*') -or ($low -like '.trashed-*')
        $inMediaDir = ($relLow -match 'thumb|trash|cache|files|whatsapp|telegram|challegram|viber|vkontakte|instagram|tiktok|dcim|pictures|movies|camera|huawei|download|documents|photo|video|gallery|screenshot|record|изображ|фото|видео|загрузк|документ|камера')

        $want = $false
        if ($isSpecial) { $want = $true }
        elseif ($ext -and $allowedExts.ContainsKey($ext)) { $want = $true }
        elseif ($TypeRegex -and $itype -and ($itype -match $TypeRegex)) { $want = $true }
        elseif ((-not $ext) -and $inMediaDir) { $want = $true }
        if (-not $want) { continue }

        $sz = 0
        try { $sz = [int64]$it.Size } catch { $sz = 0 }
        if ($sz -gt 0 -and -not $isSpecial) {
            $cleanLow = $low -replace '^\.trashed-\d+-', ''
            if ($existingNS.ContainsKey($cleanLow + "|" + $sz)) {
                Emit-Event ("SKIP_DONE|" + $relPath + "/" + $name)
                continue
            }
        }

        Emit-Event ("TRY|" + $relPath + "/" + $name + "|" + $name)

        $script:seq++
        $slot = Join-Path $StageRoot ("s_" + $script:seq)
        New-Item -ItemType Directory -Path $slot -Force | Out-Null
        $slotNs = $sh.Namespace($slot)
        if (-not $slotNs) { Remove-Item -LiteralPath $slot -Recurse -Force; continue }
        try { $slotNs.CopyHere($it, 1556) } catch {
            Remove-Item -LiteralPath $slot -Recurse -Force
            Emit-Event ("SKIP_FAIL|" + $relPath + "/" + $name)
            $script:consecFails++
            if ($script:consecFails -ge 20) { $script:disconnected = $true; Emit-Event "MTP_DISCONNECTED"; return }
            continue
        }

        $copied = $null; $lastLen = -1; $stableTicks = 0
        for ($w = 0; $w -lt 360; $w++) {
            if (Test-Path $StopFile) { break }
            $found = @(Get-ChildItem -LiteralPath $slot -File -Force)
            if ($found.Count -gt 0) {
                $f0 = $found[0]; $curLen = $f0.Length
                if ($curLen -gt 0 -and $curLen -eq $lastLen) {
                    $stableTicks++
                    if ($stableTicks -ge 1) {
                        try { $fs = [System.IO.File]::Open($f0.FullName, 'Open', 'Read', 'None'); $fs.Close(); $copied = $f0; break } catch {}
                    }
                } else { $stableTicks = 0 }
                $lastLen = $curLen
            } elseif ($w -gt 100) { break }
            Start-Sleep -Milliseconds 150
        }

        if ($copied) {
            $script:consecFails = 0; $script:copiedFiles++
            Emit-Event ("FILE|" + $copied.FullName + "|" + $relPath + "|" + $name + "|" + $slot)
        } else {
            Remove-Item -LiteralPath $slot -Recurse -Force
            Emit-Event ("SKIP_FAIL|" + $relPath + "/" + $name)
            $script:consecFails++
            if ($script:consecFails -ge 20) { $script:disconnected = $true; Emit-Event "MTP_DISCONNECTED"; return }
        }
    }

    foreach ($it in $dirsList) {
        if ($script:disconnected -or (Test-Path $StopFile)) { return }
        $dname = [string]$it.Name
        $nextRel = if ($relPath) { "$relPath/$dname" } else { $dname }
        if ($doneDirs.ContainsKey($nextRel.ToLower()) -or $skipItems.ContainsKey($nextRel.ToLower())) { continue }
        $subFolder = Open-ShellFolder $it
        if ($subFolder) { Walk-MtpFolder $subFolder $nextRel ($depth + 1) $allowCache }
    }

    if (-not $script:disconnected -and -not (Test-Path $StopFile)) { Emit-Event ("DONE_DIR|" + $relPath) }
}

$script:rootDirsTotal = 0
foreach ($st in $storages) {
    if ($script:disconnected -or (Test-Path $StopFile)) { break }
    $stName = [string]$st.Name
    $stFolder = Open-ShellFolder $st
    if (-not $stFolder) { continue }

    $rootMap = @{}
    $rootDirs = @()
    foreach ($it in @($stFolder.Items())) {
        $nm = [string]$it.Name
        if ($nm -and $it.IsFolder) { $rootMap[$nm.ToLower()] = $it; $rootDirs += $it }
    }
    $script:rootDirsTotal += $rootDirs.Count

    $msgPkgs = @(); $otherPkgs = @()
    if ($rootMap.ContainsKey('android') -and ($ZoneMessengers -or $ZoneOtherAndroid -or $ZoneCamera)) {
        $andIt = $rootMap['android']; $andName = [string]$andIt.Name
        $andF = Open-ShellFolder $andIt
        if ($andF) {
            foreach ($sub in @($andF.Items())) {
                $snm = [string]$sub.Name
                if ($snm.ToLower() -notin @('data','media')) { continue }
                $subF = Open-ShellFolder $sub
                if (-not $subF) { continue }
                foreach ($pkg in @($subF.Items())) {
                    $pnm = [string]$pkg.Name
                    if (-not $pnm -or (Is-JunkPkg $pnm)) { continue }
                    $entry = @{ item = $pkg; rel = "$stName/$andName/$snm/$pnm"; name = $pnm }
                    if (Is-MessengerPkg $pnm) { $msgPkgs += $entry } else { $otherPkgs += $entry }
                }
            }
        }
    }

    if ($ZoneMessengers) {
        foreach ($tm in @('telegram','whatsapp','viber','vk')) {
            if ($rootMap.ContainsKey($tm) -and -not $script:disconnected -and -not (Test-Path $StopFile)) {
                $f = Open-ShellFolder $rootMap[$tm]
                if ($f) { Walk-MtpFolder $f ("$stName/" + [string]$rootMap[$tm].Name) 1 $true }
            }
        }
        foreach ($e in $msgPkgs) {
            if ($script:disconnected -or (Test-Path $StopFile)) { break }
            $f = Open-ShellFolder $e.item
            if ($f) { Walk-MtpFolder $f $e.rel 3 $true }
        }
    }
    if ($ZoneCamera) {
        foreach ($tc in @('dcim','camera')) {
            if ($rootMap.ContainsKey($tc) -and -not $script:disconnected -and -not (Test-Path $StopFile)) {
                $f = Open-ShellFolder $rootMap[$tc]
                if ($f) { Walk-MtpFolder $f ("$stName/" + [string]$rootMap[$tc].Name) 1 $true }
            }
        }
    }
    if ($ZoneMedia) {
        foreach ($td in @('screenshots','pictures','movies','recordings','download','downloads','documents','huawei','music')) {
            if ($rootMap.ContainsKey($td) -and -not $script:disconnected -and -not (Test-Path $StopFile)) {
                $f = Open-ShellFolder $rootMap[$td]
                if ($f) { Walk-MtpFolder $f ("$stName/" + [string]$rootMap[$td].Name) 1 $true }
            }
        }
    }
    if ($ZoneOtherAndroid) {
        $handled = @('android','dcim','camera','telegram','whatsapp','viber','vk','screenshots','pictures','movies','recordings','download','downloads','documents','huawei','music','alarms','notifications','ringtones','podcasts')
        foreach ($rd in $rootDirs) {
            $rnm = [string]$rd.Name
            if ($handled -contains $rnm.ToLower() -or $hardSkipDirs -contains $rnm.ToLower()) { continue }
            if ($script:disconnected -or (Test-Path $StopFile)) { break }
            $f = Open-ShellFolder $rd
            if ($f) { Walk-MtpFolder $f "$stName/$rnm" 1 $false }
        }
        foreach ($e in $otherPkgs) {
            if ($script:disconnected -or (Test-Path $StopFile)) { break }
            $f = Open-ShellFolder $e.item
            if ($f) { Walk-MtpFolder $f $e.rel 3 $false }
        }
    }
}
if (-not $script:disconnected -and -not (Test-Path $StopFile)) {
    if ($script:rootDirsTotal -eq 0 -and $script:dirsDone -eq 0) {
        Emit-Event "MTP_EMPTY"
    } else {
        Emit-Event ("MTP_DONE|" + $script:dirsDone + "|" + $script:seenFiles + "|" + $script:copiedFiles)
    }
}
'''

        proc = None
        got_empty = False
        got_not_found = False
        files_processed = 0
        stall_recoveries = 0
        ps_reconnects = 0
        ps_crash_retries = 0
        max_stall_recoveries = 80
        stop_reason = ""
        popup_stop = threading.Event()
        popup_thread = threading.Thread(target=_dismiss_win_mtp_error_popups, args=(popup_stop,), daemon=True)
        popup_thread.start()
        try:
            ps_file = os.path.join(stage_root, "_mtp_scan.ps1")
            with open(ps_file, "w", encoding="utf-8-sig") as pf:
                pf.write(ps_code)

            run_idx = 0
            while not self.stop_flag.is_set():
                run_idx += 1
                run_stage = os.path.join(stage_root, f"r_{run_idx}")
                os.makedirs(run_stage, exist_ok=True)
                stop_file = os.path.join(run_stage, "_stop.flag")
                events_file = os.path.join(run_stage, "_events.log")
                cfg_file = os.path.join(run_stage, "_config.json")

                cfg_payload = {
                    "targetPath": mtp_path,
                    "targetName": mtp_name,
                    "stageRoot": run_stage,
                    "stopFile": stop_file,
                    "eventsFile": events_file,
                    "allowedExts": sorted(allowed_exts),
                    "typeRegex": "|".join(sorted(set(type_keywords))),
                    "skipItems": sorted(blocked_items | completed_files),
                    "doneDirs": sorted(completed_dirs),
                    "existingNS": [f"{nm}|{sz}" for nm, sz in existing_ns],
                    "zones": zones,
                }
                with open(cfg_file, "w", encoding="utf-8") as cf:
                    json.dump(cfg_payload, cf, ensure_ascii=False)
                with open(events_file, "w", encoding="utf-8") as ef:
                    ef.write("")

                if run_idx == 1:
                    self._ui_post(self.status_var.set, f"Подключение к телефону {mtp_name} по MTP...")
                proc = spawn_windows_mtp_powershell(ps_file, cfg_file)

                read_pos = 0
                done_signal = False
                stalled_this_run = False
                disconnected_this_run = False
                last_activity_ts = time.monotonic()
                last_stage_bytes = 0
                last_dir = ""
                last_try_key = ""
                last_try_name = ""

                while not done_signal:
                    if self.stop_flag.is_set():
                        try:
                            with open(stop_file, "w", encoding="utf-8") as sf:
                                sf.write("1")
                        except OSError:
                            pass
                        break
                    while self.pause_event.is_set() and not self.stop_flag.is_set():
                        last_activity_ts = time.monotonic()
                        time.sleep(0.25)

                    new_lines = []
                    try:
                        with open(events_file, "rb") as ef:
                            ef.seek(read_pos)
                            raw_chunk = ef.read()
                            if raw_chunk:
                                last_nl = raw_chunk.rfind(b"\n")
                                if last_nl != -1:
                                    read_pos += last_nl + 1
                                    text = raw_chunk[: last_nl + 1].decode("utf-8", errors="replace")
                                    new_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                    except OSError:
                        pass

                    for line in new_lines:
                        last_activity_ts = time.monotonic()
                        if line == "MTP_NOT_FOUND":
                            got_not_found = True
                            done_signal = True
                            break
                        elif line == "MTP_EMPTY":
                            got_empty = True
                            done_signal = True
                            break
                        elif line == "MTP_DISCONNECTED":
                            disconnected_this_run = True
                            done_signal = True
                            break
                        elif line.startswith("MTP_DONE|"):
                            completed_cleanly = not self.stop_flag.is_set()
                            done_signal = True
                            break
                        elif line.startswith("DONE_DIR|"):
                            completed_dirs.add(line[9:])
                            _save_mtp_cp()
                        elif line.startswith("SKIP_DONE|"):
                            completed_files.add(line[10:])
                            files_processed += 1
                        elif line.startswith("SKIP_FAIL|"):
                            blocked_items.add(line[10:])
                            if len(blocked_items) % 5 == 0:
                                _save_mtp_cp()
                        elif line.startswith("HB|"):
                            hb_parts = line.split("|", 2)
                            if len(hb_parts) >= 3:
                                last_dir = hb_parts[2]
                        elif line.startswith("DIR|"):
                            last_dir = line[4:]
                            self._ui_post(
                                self._update_progress,
                                min(95.0, 5.0 + (files_processed % 90)),
                                f"Телефон ({mtp_name}): {last_dir} · Сохранено: {self.found_count}",
                            )
                        elif line.startswith("TRY|"):
                            t_parts = line.split("|", 2)
                            last_try_key = t_parts[1] if len(t_parts) >= 2 else ""
                            last_try_name = t_parts[2] if len(t_parts) >= 3 else os.path.basename(last_try_key)
                            self._ui_post(
                                self._update_progress,
                                min(95.0, 5.0 + (files_processed % 90)),
                                f"Телефон ({mtp_name}): копирую {last_try_name} · Сохранено: {self.found_count}",
                            )
                        elif line.startswith("FILE|"):
                            last_try_key = ""
                            parts = line.split("|", 4)
                            if len(parts) >= 5:
                                staged_path, rel_dir, orig_name, slot_dir = parts[1], parts[2], parts[3], parts[4]
                                files_processed += 1
                                if os.path.isfile(staged_path):
                                    got_b = self._process_phone_file(
                                        staged_path, orig_name, out_dir, want_cats, seen, move_file=True, rel_path=rel_dir
                                    )
                                    scanned += got_b
                                    if got_b > 0:
                                        clow = re.sub(r"^\.trashed-\d+-", "", orig_name.lower())
                                        existing_ns.add((clow, got_b))
                                shutil.rmtree(slot_dir, ignore_errors=True)
                                completed_files.add(f"{rel_dir}/{orig_name}")
                                if files_processed == 1 or files_processed % 5 == 0:
                                    _save_mtp_cp()
                                if files_processed == 1 or files_processed % 3 == 0:
                                    self._ui_post(
                                        self._update_progress,
                                        min(95.0, 5.0 + (files_processed % 90)),
                                        f"Телефон ({mtp_name}): обработано {files_processed} · Сохранено: {self.found_count} ({format_size(self.recovered_bytes)})",
                                    )

                    if done_signal:
                        break
                    if not new_lines:
                        if proc.poll() is not None:
                            time.sleep(0.2)
                            try:
                                with open(events_file, "rb") as ef:
                                    ef.seek(read_pos)
                                    tail = ef.read().decode("utf-8", errors="replace").strip()
                                if "MTP_DISCONNECTED" in tail:
                                    disconnected_this_run = True
                                elif "MTP_EMPTY" in tail:
                                    got_empty = True
                                elif "MTP_NOT_FOUND" in tail:
                                    got_not_found = True
                                elif "MTP_DONE" in tail:
                                    completed_cleanly = not self.stop_flag.is_set()
                            except OSError:
                                pass
                            done_signal = True
                            break

                        cur_b = _stage_total_bytes(run_stage)
                        if cur_b != last_stage_bytes:
                            last_stage_bytes = cur_b
                            last_activity_ts = time.monotonic()
                        elif (time.monotonic() - last_activity_ts) >= 75.0:
                            stalled_this_run = True
                            break
                        time.sleep(0.08)

                if proc:
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                    if hasattr(proc, "close"):
                        proc.close()
                    proc = None
                shutil.rmtree(run_stage, ignore_errors=True)

                if disconnected_this_run and not self.stop_flag.is_set() and ps_reconnects < 30:
                    _save_mtp_cp()
                    ps_reconnects += 1
                    if self._wait_for_win_mtp_reconnect(mtp_name):
                        continue
                    stop_reason = "Телефон не вернулся на связь"
                    break

                if got_empty and self.found_count > 0 and not self.stop_flag.is_set() and ps_reconnects < 30:
                    # Phone screen likely auto-locked mid-scan — wait for unlock and continue!
                    got_empty = False
                    _save_mtp_cp()
                    ps_reconnects += 1
                    if self._wait_for_win_mtp_reconnect(mtp_name):
                        continue
                    stop_reason = "Экран телефона заблокирован — разблокируйте и продолжите"
                    break

                if stalled_this_run and not self.stop_flag.is_set() and stall_recoveries < max_stall_recoveries:
                    stall_recoveries += 1
                    # Block stuck file, never permanently block top-level folders like DCIM or Android
                    if last_try_key:
                        blocked_items.add(last_try_key)
                    elif last_dir and last_dir.count("/") >= 2:
                        blocked_items.add(last_dir)
                    _save_mtp_cp()
                    short_off = os.path.basename(last_try_key or last_dir) if (last_try_key or last_dir) else "файл"
                    self._ui_post(
                        self._update_progress,
                        min(95.0, 5.0 + (files_processed % 90)),
                        f"Телефон ({mtp_name}): пропуск зависшего «{short_off}» · продолжаю (Сохранено: {self.found_count})",
                    )
                    time.sleep(0.8)
                    continue

                # If PowerShell exited unexpectedly without MTP_DONE / MTP_EMPTY / MTP_NOT_FOUND, retry cleanly!
                if (
                    not completed_cleanly
                    and not got_empty
                    and not got_not_found
                    and not self.stop_flag.is_set()
                    and ps_crash_retries < 12
                ):
                    ps_crash_retries += 1
                    if last_try_key:
                        blocked_items.add(last_try_key)
                    _save_mtp_cp()
                    self._ui_post(
                        self.status_var.set,
                        f"Телефон ({mtp_name}): переподключение сеанса ({ps_crash_retries}/12) · Сохранено: {self.found_count}",
                    )
                    time.sleep(1.5)
                    continue

                if not completed_cleanly and not self.stop_flag.is_set() and not stop_reason:
                    if got_empty:
                        stop_reason = "Память телефона закрыта — разблокируйте экран"
                    elif got_not_found:
                        stop_reason = "Телефон отключился от USB"
                    else:
                        stop_reason = "Телефон прервал передачу — нажмите «Начать восстановление» для продолжения"
                break

            if got_empty and self.found_count == 0:
                self._ui_post(
                    messagebox.showwarning,
                    "Память телефона закрыта",
                    f"Телефон «{mtp_name}» подключён, но не открыл доступ к памяти.\n\n"
                    "1. Разблокируйте экран телефона.\n"
                    "2. В шторке USB выберите «Передача файлов» (MTP).\n"
                    "3. Нажмите «Начать восстановление» ещё раз.",
                )
            elif got_not_found and self.found_count == 0:
                self._ui_post(
                    messagebox.showwarning,
                    "Телефон не найден",
                    f"Телефон «{mtp_name}» отключился. Проверьте кабель, нажмите «Обновить» и повторите.",
                )
        except Exception as exc:
            stop_reason = f"Ошибка чтения телефона: {exc}"
            self._ui_post(messagebox.showerror, "Ошибка чтения телефона MTP", str(exc))
        finally:
            popup_stop.set()
            if completed_cleanly:
                self._clear_checkpoint(out_dir)
            else:
                _save_mtp_cp()
            if proc:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                if hasattr(proc, "close"):
                    proc.close()
            shutil.rmtree(stage_root, ignore_errors=True)
            self._write_report(out_dir, f"Телефон MTP: {mtp_name}", scanned, completed_cleanly)
            self._ui_post(self._finish_scan, scanned, completed_cleanly, stop_reason)

    def _phone_worker(self, phone_dir: str, out_dir: str, want_cats: set, phone_zones: dict = None):
        scanned = 0
        existing_rows = []
        existing_ns, seen, existing_counts, existing_total, existing_bytes = _scan_existing_recovered(
            out_dir, rows_out=existing_rows
        )
        if existing_total > self.found_count:
            self.found_count = existing_total
            self.file_seq = max(self.file_seq, existing_total)
            self.recovered_bytes = max(self.recovered_bytes, existing_bytes)
            for k in self.counts:
                self.counts[k] = max(self.counts[k], existing_counts.get(k, 0))
            self._ui_post(self._refresh_metrics_label)
        if existing_rows and not self._recovered_items:
            for r_path, r_folder, r_fn, r_sz, r_bucket in existing_rows:
                self._ui_post(self._add_row, r_path, r_folder, r_fn, r_sz, r_bucket)
        completed_cleanly = False
        try:
            manifest_db = os.path.join(phone_dir, "Manifest.db")
            if os.path.isfile(manifest_db):
                self._ui_post(self.status_var.set, "Чтение локальной резервной копии iPhone...")
                conn = sqlite3.connect(f"file:{manifest_db}?mode=ro", uri=True)
                rows = conn.execute("SELECT fileID, relativePath FROM Files WHERE flags = 1").fetchall()
                conn.close()
                total = max(1, len(rows))
                for idx, (fid, rel_path) in enumerate(rows):
                    if self.stop_flag.is_set():
                        break
                    while self.pause_event.is_set() and not self.stop_flag.is_set():
                        time.sleep(0.25)
                    blob = os.path.join(phone_dir, fid[:2], fid)
                    if not os.path.isfile(blob):
                        continue
                    scanned += self._process_phone_file(
                        blob, os.path.basename(rel_path), out_dir, want_cats, seen, move_file=False, rel_path=os.path.dirname(rel_path)
                    )
                    if idx % 5 == 0:
                        self._ui_post(self._update_progress, (idx + 1) / total * 100.0, f"iPhone: {idx + 1}/{total} · Сохранено: {self.found_count}")
                completed_cleanly = not self.stop_flag.is_set()
            else:
                all_files = []
                for rd, dirs, fns in os.walk(phone_dir):
                    dirs.sort(key=lambda d: _phone_dir_priority(d, os.path.relpath(rd, phone_dir)))
                    for fn in fns:
                        all_files.append((os.path.join(rd, fn), os.path.relpath(rd, phone_dir)))
                total = max(1, len(all_files))
                for idx, (fpath, rel_d) in enumerate(all_files):
                    if self.stop_flag.is_set():
                        break
                    while self.pause_event.is_set() and not self.stop_flag.is_set():
                        time.sleep(0.25)
                    scanned += self._process_phone_file(
                        fpath, os.path.basename(fpath), out_dir, want_cats, seen, move_file=False, rel_path=rel_d
                    )
                    if idx % 5 == 0:
                        self._ui_post(self._update_progress, (idx + 1) / total * 100.0, f"Телефон: {idx + 1}/{total} · Сохранено: {self.found_count}")
                completed_cleanly = not self.stop_flag.is_set()
        except Exception as exc:
            self._ui_post(messagebox.showerror, "Ошибка чтения телефона", str(exc))
        finally:
            self._write_report(out_dir, phone_dir, scanned, completed_cleanly)
            self._ui_post(self._finish_scan, scanned, completed_cleanly)



    def _write_report(self, out_dir: str, source_label: str, scanned: int, completed: bool):
        try:
            report_path = os.path.join(out_dir, "Отчёт_восстановления.txt")
            now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            lines = [
                f"Лазарь v{VERSION} — Отчёт о восстановлении",
                "==========================================",
                f"Дата: {now}",
                f"Источник: {source_label}",
                f"Статус: {'Завершено полностью' if completed else 'Остановлено (журнал сохранён)'}",
                f"Проверено объёма: {format_size(scanned)}",
                f"Восстановлено целых файлов: {self.found_count} ({format_size(self.recovered_bytes)})",
                f"Отсеяно битых фрагментов: {self.skipped_broken}",
                "",
                "По папкам:",
                f"  Фото с камеры:     {self.counts['Фото']}",
                f"  Скриншоты/экраны:  {self.counts['Скриншоты']}",
                f"  Картинки и кэш:    {self.counts['Картинки']}",
                f"  Видео и ролики:    {self.counts['Видео']}",
                f"  Мессенджеры:       {self.counts['Мессенджеры']}",
                f"  Документы:         {self.counts['Документы']}",
                f"  Архивы:            {self.counts['Архивы']}",
                f"  Аудио:             {self.counts['Аудио']}",
            ]
            if _WPD_LOAD_ERROR or _WPD_LAST_ERROR:
                lines.append("")
                if _WPD_LOAD_ERROR:
                    lines.append(f"Диагностика WPD (загрузка): {_WPD_LOAD_ERROR}")
                if _WPD_LAST_ERROR:
                    lines.append(f"Диагностика WPD (сеанс): {_WPD_LAST_ERROR}")
            with open(report_path, "w", encoding="utf-8") as rf:
                rf.write("\n".join(lines) + "\n")
        except OSError:
            pass

    def _update_progress(self, pct: float, text: str):
        self._progress_pct = max(0.0, min(100.0, pct))
        self.pct_var.set(f"{self._progress_pct:.0f}%")
        self._draw_progress_bar()
        self.status_var.set(text)

    def _add_row(self, full_path: str, folder: str, fname: str, size_str: str, bucket: str = ""):
        self._recovered_items.append((full_path, folder, fname, size_str, bucket))
        if not hasattr(self, "_iid_to_path"):
            self._iid_to_path = {}
        if self._matches_filter(bucket) and len(self.tree.get_children()) < 5000:
            tag = "even" if (self._row_index % 2 == 0) else "odd"
            self._row_index += 1
            iid = self.tree.insert("", tk.END, values=(folder, fname, size_str), tags=(tag,))
            self._iid_to_path[iid] = full_path

    def _finish_scan(self, scanned: int, completed_cleanly: bool, reason: str = ""):
        self.is_scanning = False
        self.pause_event.clear()
        self._set_btn_enabled(self.start_btn, True)
        self._set_btn_enabled(self.back_btn, True)
        self._set_btn_enabled(self.pause_btn, False)
        self.pause_btn.config(text="ПАУЗА")
        self._set_btn_enabled(self.stop_btn, False)
        if self.found_count > 0:
            self._set_btn_enabled(self.open_btn, True)

        if completed_cleanly:
            self._progress_pct = 100.0
            self._progress_done = True
            self.pct_var.set("100%")
            self._draw_progress_bar()
            self.status_var.set(f"Готово · Сохранено файлов: {self.found_count} ({format_size(self.recovered_bytes)})")
            self._done_banner_text = f"[OK] ГОТОВО · ВОССТАНОВЛЕНО {self.found_count} ФАЙЛОВ ({format_size(self.recovered_bytes)})"
            self.done_label.config(text=self._done_banner_text)
            self.done_banner.pack(fill=tk.X, pady=(0, 14), before=self.setup_card)
        elif reason and not self.stop_flag.is_set():
            self.status_var.set(f"{reason} · Журнал сохранён · Найдено: {self.found_count}")
        else:
            self.status_var.set(f"Остановлено · Журнал сохранён · Найдено: {self.found_count}")


def _run_cli_wpd_worker(cfg_file: str) -> int:
    """
    Isolated, hard-killable native Windows WPD (PortableDeviceApi) child worker.
    Runs in a clean zero-Tkinter process, streams JSON-line events to eventsFile,
    and releases all WPD/USB handles cleanly on exit or kill.
    """
    try:
        with open(cfg_file, "r", encoding="utf-8-sig") as cf:
            cfg = json.load(cf)
    except Exception:
        return 2

    target_path = str(cfg.get("targetPath") or "")
    target_name = str(cfg.get("targetName") or "")
    stage_root = str(cfg.get("stageRoot") or "")
    stop_file = str(cfg.get("stopFile") or "")
    pause_file = str(cfg.get("pauseFile") or "")
    events_file = str(cfg.get("eventsFile") or "")
    allowed_exts = {str(e).lower() for e in (cfg.get("allowedExts") or []) if e}
    skip_low = {str(s).lower() for s in (cfg.get("skipItems") or []) if s}
    done_dirs_low = {str(d).lower() for d in (cfg.get("doneDirs") or []) if d}
    existing_ns_low = {str(ns).lower() for ns in (cfg.get("existingNS") or []) if ns}
    zones = cfg.get("zones") or {"messengers": True, "camera": True, "media": True, "other_android": True}
    max_files_per_session = int(cfg.get("maxFilesPerSession") or 80)
    max_session_sec = float(cfg.get("maxSessionSec") or 300.0)

    def emit(obj: dict):
        if not events_file:
            return
        try:
            with open(events_file, "a", encoding="utf-8") as ef:
                ef.write(json.dumps(obj, ensure_ascii=False) + "\n")
                ef.flush()
        except OSError:
            pass

    def should_stop() -> bool:
        return bool(stop_file and os.path.exists(stop_file))

    def wait_if_paused():
        while pause_file and os.path.exists(pause_file) and not should_stop():
            time.sleep(0.25)

    win_access = _load_win_wpd_module()
    if win_access is None:
        emit({"t": "WPD_IMPORT_FAIL", "err": _WPD_LOAD_ERROR or "mtp.win_access unavailable"})
        return 2

    hard_skip_dirs = {
        "obb", "code_cache", "shader_cache", "gpucache", "webview", "app_webview",
        "lib", "oat", "dex", "no_backup", "shared_prefs", "databases", "logs", "log", "crash",
    }
    skip_names = {".nomedia", "desktop.ini", "thumbs.db"}
    media_dir_re = re.compile(
        r"thumb|trash|cache|files|whatsapp|telegram|challegram|viber|vkontakte|instagram|tiktok|dcim|pictures|movies|camera|huawei|download|documents|photo|video|gallery|screenshot|record|изображ|фото|видео|загрузк|документ|камера",
        re.IGNORECASE,
    )

    def safe_attr(obj, name: str, default=None):
        try:
            return getattr(obj, name, default)
        except Exception:
            return default

    def extract_children(node, raise_on_err: bool = False):
        if node is None:
            return []
        if isinstance(node, (list, tuple)):
            return list(node)
        gc_fn = safe_attr(node, "get_children", None)
        if callable(gc_fn):
            try:
                res = gc_fn()
                return list(res) if res else []
            except Exception:
                if raise_on_err:
                    raise
                return []
        ch_attr = safe_attr(node, "children", None)
        if callable(ch_attr):
            try:
                res = ch_attr()
                return list(res) if res else []
            except Exception:
                if raise_on_err:
                    raise
                return []
        if isinstance(ch_attr, (list, tuple)):
            return list(ch_attr)
        return []

    def get_storages(dev_obj):
        if dev_obj is None:
            return []
        for attempt in range(2):
            try:
                get_c = safe_attr(dev_obj, "get_content", None)
                if callable(get_c):
                    rc = get_c()
                    ch = extract_children(rc)
                    if ch:
                        return ch
            except Exception:
                pass
            try:
                ch2 = extract_children(dev_obj)
                if ch2:
                    return ch2
            except Exception:
                pass
            open_fn = safe_attr(dev_obj, "open", None)
            if attempt == 0 and callable(open_fn):
                try:
                    open_fn()
                except Exception:
                    pass
            else:
                break
        return []

    def is_wpd_dir(item, depth: int) -> bool:
        if depth == 0:
            return True
        ct = safe_attr(item, "content_type", None)
        if ct in (0, 1):
            return True
        ct_s = str(ct or "").lower()
        if any(k in ct_s for k in ("folder", "functional", "storage", "device")):
            return True
        if "file" in ct_s:
            return False
        return (safe_attr(item, "size", 0) == 0) and callable(safe_attr(item, "get_children", None)) and ("." not in str(safe_attr(item, "name", "") or ""))

    co_init = False
    dev = None
    try:
        co_init = _wpd_com_init()
        devs = win_access.get_portable_devices() or []
        if not devs:
            emit({"t": "WPD_NOT_FOUND", "err": "get_portable_devices returned empty"})
            return 0

        preferred = []
        others = []
        for d in devs:
            d_id = str(safe_attr(d, "devicename", "") or safe_attr(d, "serialnumber", "") or "")
            d_name = str(safe_attr(d, "name", "") or "")
            d_desc = str(safe_attr(d, "description", "") or "")
            is_match = False
            if target_path and d_id and (d_id == target_path or d_id.lower() in target_path.lower() or target_path.lower() in d_id.lower()):
                is_match = True
            elif target_name and (
                d_name == target_name
                or (d_name and d_name.lower() in target_name.lower())
                or (d_desc and d_desc.lower() in target_name.lower())
            ):
                is_match = True
            (preferred if is_match else others).append(d)

        top_children = []
        for cand in preferred + others:
            ch = get_storages(cand)
            if ch:
                dev = cand
                top_children = ch
                break

        for d in devs:
            if d is not dev:
                close_fn = safe_attr(d, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        pass

        if not top_children:
            emit({"t": "WPD_EMPTY", "err": f"devices={len(devs)} but storage locked/empty"})
            return 0

        os.makedirs(stage_root, exist_ok=True)
        dev_label = str(safe_attr(dev, "name", "") or target_name or "WPD")
        dev_content_iface = _find_wpd_content_iface(dev)
        if dev_content_iface is None and top_children:
            dev_content_iface = _find_wpd_content_iface(top_children[0])
        fast_stream_disabled = False
        emit({
            "t": "WPD_READY",
            "dev": dev_label,
            "storages": len(top_children),
            "fast_iface": bool(dev_content_iface is not None),
        })

        dirs_done = 0
        skipped_done_dirs = 0
        root_dirs_total = 0
        items_seen = 0
        files_downloaded = 0
        dl_seq = 0
        consecutive_errors = 0
        had_dir_errors = False
        disconnected = False
        rotate_requested = False
        session_start_ts = time.monotonic()
        last_hb_ts = session_start_ts

        def walk_wpd(node, rel_path: str, depth: int, allow_cache: bool = True) -> bool:
            nonlocal dirs_done, skipped_done_dirs, items_seen, files_downloaded, dl_seq, consecutive_errors, had_dir_errors, disconnected, rotate_requested, last_hb_ts, fast_stream_disabled
            if depth > 14 or should_stop() or disconnected or rotate_requested:
                return False
            wait_if_paused()
            if should_stop() or rotate_requested:
                return False
            rel_low = rel_path.lower()
            if rel_low in done_dirs_low or rel_low in skip_low:
                skipped_done_dirs += 1
                return True

            dirs_done += 1
            emit({"t": "DIR", "rel": rel_path})
            last_hb_ts = time.monotonic()

            children = None
            last_list_exc = None
            for list_try in range(2):
                try:
                    children = extract_children(node, raise_on_err=True)
                    last_list_exc = None
                    break
                except Exception as exc:
                    last_list_exc = exc
                    if list_try == 0 and not should_stop():
                        time.sleep(0.6)
            if last_list_exc is not None:
                had_dir_errors = True
                consecutive_errors += 1
                if consecutive_errors >= 6:
                    disconnected = True
                    emit({"t": "WPD_DISCONNECTED", "err": f"list_dir: {type(last_list_exc).__name__}"})
                return False
            consecutive_errors = 0

            if not children:
                # Never permanently mark top-level media folders (DCIM, Camera, Pictures, etc.) as done
                # on an empty listing — Huawei MTP can transiently return [] when busy or waking up.
                if depth >= 3 and not disconnected and not should_stop():
                    done_dirs_low.add(rel_low)
                    emit({"t": "DONE_DIR", "rel": rel_path})
                return True

            file_items = []
            dir_items = []
            for idx_c, item in enumerate(children):
                if should_stop() or disconnected:
                    return False
                if idx_c > 0 and idx_c % 50 == 0:
                    now_c = time.monotonic()
                    if (now_c - last_hb_ts) >= 1.5:
                        emit({"t": "HB", "seen": items_seen, "rel": rel_path})
                        last_hb_ts = now_c
                iname = str(safe_attr(item, "name", "") or "").strip()
                if not iname:
                    continue
                ilow = iname.lower()
                if is_wpd_dir(item, depth + 1):
                    if ilow in hard_skip_dirs:
                        continue
                    if (not allow_cache) and ilow == "cache":
                        continue
                    dir_items.append((iname, item))
                else:
                    file_items.append((iname, item))

            dir_items.sort(key=lambda pair: _phone_dir_priority(pair[0], rel_path))

            for iname, item in file_items:
                if should_stop() or disconnected or rotate_requested:
                    return False
                wait_if_paused()
                if should_stop() or rotate_requested:
                    return False

                items_seen += 1
                now_f = time.monotonic()
                if items_seen % 15 == 0 or (now_f - last_hb_ts) >= 2.0:
                    emit({"t": "HB", "seen": items_seen, "rel": rel_path})
                    last_hb_ts = now_f

                low = iname.lower()
                if low in skip_names:
                    continue

                item_key = f"{rel_path}/{iname}"
                item_low = item_key.lower()
                if item_low in skip_low:
                    continue

                ext = os.path.splitext(low)[1]
                is_special = ("thumbdata" in low) or low.startswith(".trashed-")
                want = False
                if is_special:
                    want = True
                elif ext and ext in allowed_exts:
                    want = True
                elif (not ext) and media_dir_re.search(rel_path):
                    want = True
                if not want:
                    continue

                raw_size = safe_attr(item, "size", None)
                try:
                    fsize_est = int(raw_size or 0)
                except Exception:
                    fsize_est = 0
                if raw_size is not None and fsize_est == 0 and not is_special:
                    continue

                clean_low = re.sub(r"^\.trashed-\d+-", "", low)
                if fsize_est > 0 and not is_special and f"{clean_low}|{fsize_est}" in existing_ns_low:
                    skip_low.add(item_low)
                    emit({"t": "SKIP_DONE", "key": item_key})
                    continue

                dl_seq += 1
                safe_tmp = re.sub(r'[<>:"/\\|?*]', "_", iname)[:80] or f"item_{dl_seq}"
                tmp_path = os.path.join(stage_root, f"wpd_{dl_seq}_{safe_tmp}")

                item_content_iface = None if fast_stream_disabled else (_find_wpd_content_iface(item) or dev_content_iface)
                item_obj_id = "" if fast_stream_disabled else _find_wpd_object_id(item)
                use_fast_try = bool(
                    (not fast_stream_disabled)
                    and sys.platform.startswith("win")
                    and item_content_iface is not None
                    and item_obj_id
                )
                emit({
                    "t": "TRY",
                    "key": item_key,
                    "name": iname,
                    "size": fsize_est,
                    "tmp": tmp_path,
                    "fast": use_fast_try,
                })

                dl_err = ""
                fast_handled = False
                if use_fast_try:
                    used_fast, written_b, fast_err = _wpd_fast_download_stream(
                        item_content_iface,
                        item_obj_id,
                        tmp_path,
                        expected_size=fsize_est,
                        win_access=win_access,
                        should_stop_fn=should_stop,
                    )
                    if used_fast and not fast_err and written_b > 0:
                        fast_handled = True
                    elif used_fast and fast_err:
                        # Stream opened and failed mid-transfer (e.g. runaway or USB read error)
                        fast_handled = True
                        dl_err = fast_err
                    else:
                        # Fast-path setup not supported on this wrapper/driver — fall back seamlessly
                        if fast_err in ("fast_unavailable", "transfer_none", "stream_none", "vtable_read_null"):
                            fast_stream_disabled = True
                        emit({"t": "MODE_FALLBACK", "err": fast_err})

                if not fast_handled:
                    try:
                        dl_fn = safe_attr(item, "download_file", None)
                        if not callable(dl_fn):
                            dl_fn = safe_attr(item, "download", None)
                        if not callable(dl_fn):
                            continue
                        dl_fn(tmp_path)
                    except Exception as exc:
                        dl_err = f"{type(exc).__name__}: {exc}"[:160]

                if dl_err or (not os.path.isfile(tmp_path)) or os.path.getsize(tmp_path) == 0:
                    if os.path.exists(tmp_path):
                        try:
                            os.remove(tmp_path)
                        except OSError:
                            pass
                    skip_low.add(item_low)
                    emit({"t": "SKIP_FAIL", "key": item_key, "err": dl_err or "empty file"})
                    consecutive_errors += 1
                    if consecutive_errors >= 25:
                        disconnected = True
                        emit({"t": "WPD_DISCONNECTED", "err": "25 consecutive download failures"})
                        return False
                    continue

                consecutive_errors = 0
                files_downloaded += 1
                skip_low.add(item_low)
                if fsize_est > 0 and not is_special:
                    existing_ns_low.add(f"{clean_low}|{fsize_est}")
                emit({"t": "FILE", "tmp": tmp_path, "rel": rel_path, "name": iname, "size": fsize_est})
                last_hb_ts = time.monotonic()

                # Synchronous handoff: wait briefly while parent moves/removes tmp_path (usually <5ms, bounded at 12s)
                wait_start = time.monotonic()
                wait_hb = wait_start
                while os.path.exists(tmp_path) and not should_stop():
                    if (time.monotonic() - wait_start) >= 12.0:
                        break
                    time.sleep(0.03)
                    if (time.monotonic() - wait_hb) >= 3.0:
                        emit({"t": "HB", "seen": items_seen, "rel": rel_path})
                        wait_hb = time.monotonic()

                if files_downloaded % 20 == 0:
                    gc.collect()

                # Proactive WPD session rotation before Huawei/EMUI MTP responder leaks handles (~10-20 min)
                session_elapsed = time.monotonic() - session_start_ts
                if (
                    (max_files_per_session > 0 and files_downloaded >= max_files_per_session)
                    or (max_session_sec > 0 and files_downloaded >= 5 and session_elapsed >= max_session_sec)
                ):
                    rotate_requested = True
                    emit({"t": "WPD_ROTATE", "files": files_downloaded, "sec": round(session_elapsed, 1)})
                    return False

            sub_all_ok = True
            for iname, item in dir_items:
                if should_stop() or disconnected or rotate_requested:
                    return False
                next_rel = f"{rel_path}/{iname}" if rel_path else iname
                if not walk_wpd(item, next_rel, depth + 1, allow_cache=allow_cache):
                    sub_all_ok = False

            if sub_all_ok and not should_stop() and not disconnected and not rotate_requested:
                done_dirs_low.add(rel_low)
                emit({"t": "DONE_DIR", "rel": rel_path})
            return sub_all_ok

        for st in top_children:
            if should_stop() or disconnected or rotate_requested:
                break
            st_name = str(safe_attr(st, "name", "") or "Память телефона")
            emit({"t": "HB", "seen": items_seen, "rel": st_name})
            root_entries = []
            st_exc = None
            for st_try in range(2):
                try:
                    root_entries = extract_children(st, raise_on_err=True)
                    st_exc = None
                    if root_entries:
                        break
                except Exception as exc:
                    st_exc = exc
                if st_try == 0 and not should_stop():
                    time.sleep(0.8)
            if st_exc is not None:
                had_dir_errors = True
                disconnected = True
                emit({"t": "WPD_DISCONNECTED", "err": f"storage_root: {type(st_exc).__name__}"})
                break

            root_map = {}
            root_dirs = []
            for it in root_entries:
                nm = str(safe_attr(it, "name", "") or "").strip()
                if nm and is_wpd_dir(it, 1):
                    root_map[nm.lower()] = (nm, it)
                    root_dirs.append((nm, it))
            root_dirs_total += len(root_dirs)

            messenger_pkgs = []
            other_android_pkgs = []
            if "android" in root_map and (zones.get("messengers") or zones.get("other_android") or zones.get("camera")):
                and_name, and_node = root_map["android"]
                emit({"t": "HB", "seen": items_seen, "rel": f"{st_name}/{and_name}"})
                try:
                    and_sub = extract_children(and_node, raise_on_err=True)
                except Exception:
                    and_sub = []
                for sub_it in and_sub:
                    snm = str(safe_attr(sub_it, "name", "") or "").strip()
                    if snm.lower() not in ("data", "media"):
                        continue
                    emit({"t": "HB", "seen": items_seen, "rel": f"{st_name}/{and_name}/{snm}"})
                    try:
                        pkgs = extract_children(sub_it, raise_on_err=True)
                    except Exception:
                        pkgs = []
                    for pkg_it in pkgs:
                        pnm = str(safe_attr(pkg_it, "name", "") or "").strip()
                        if not pnm or _is_junk_android_pkg(pnm):
                            continue
                        prel = f"{st_name}/{and_name}/{snm}/{pnm}"
                        if _is_messenger_or_gallery_pkg(pnm):
                            messenger_pkgs.append((pnm, pkg_it, prel))
                        else:
                            other_android_pkgs.append((pnm, pkg_it, prel))
                messenger_pkgs.sort(key=lambda x: _phone_dir_priority(x[0], "android/data"))

            if zones.get("messengers"):
                for top_m in ("telegram", "whatsapp", "viber", "vk"):
                    if top_m in root_map and not should_stop() and not disconnected and not rotate_requested:
                        nm, node = root_map[top_m]
                        walk_wpd(node, f"{st_name}/{nm}", 1, allow_cache=True)
                for pnm, pkg_it, prel in messenger_pkgs:
                    if should_stop() or disconnected or rotate_requested:
                        break
                    walk_wpd(pkg_it, prel, 3, allow_cache=True)

            if zones.get("camera"):
                for top_c in ("dcim", "camera"):
                    if top_c in root_map and not should_stop() and not disconnected and not rotate_requested:
                        nm, node = root_map[top_c]
                        walk_wpd(node, f"{st_name}/{nm}", 1, allow_cache=True)

            if zones.get("media"):
                for top_med in ("screenshots", "pictures", "movies", "recordings", "download", "downloads", "documents", "huawei", "music"):
                    if top_med in root_map and not should_stop() and not disconnected and not rotate_requested:
                        nm, node = root_map[top_med]
                        walk_wpd(node, f"{st_name}/{nm}", 1, allow_cache=True)

            if zones.get("other_android"):
                handled_roots = {
                    "android", "dcim", "camera", "telegram", "whatsapp", "viber", "vk",
                    "screenshots", "pictures", "movies", "recordings", "download", "downloads",
                    "documents", "huawei", "music", "alarms", "notifications", "ringtones", "podcasts",
                }
                for nm, node in root_dirs:
                    if nm.lower() in handled_roots or nm.lower() in hard_skip_dirs:
                        continue
                    if should_stop() or disconnected or rotate_requested:
                        break
                    walk_wpd(node, f"{st_name}/{nm}", 1, allow_cache=False)
                for pnm, pkg_it, prel in other_android_pkgs:
                    if should_stop() or disconnected or rotate_requested:
                        break
                    walk_wpd(pkg_it, prel, 3, allow_cache=False)

        if not should_stop() and not disconnected and not rotate_requested:
            if root_dirs_total == 0:
                emit({"t": "WPD_EMPTY", "err": "storage root returned 0 folders (locked or MTP not ready)"})
            elif had_dir_errors:
                emit({"t": "WPD_DISCONNECTED", "err": "one or more folders failed to enumerate"})
            else:
                emit({
                    "t": "WPD_DONE",
                    "dirs": dirs_done,
                    "seen": items_seen,
                    "files": files_downloaded,
                    "skipped_dirs": skipped_done_dirs,
                    "root_dirs": root_dirs_total,
                })
        return 0
    except Exception as exc:
        emit({"t": "WPD_ERROR", "err": f"{type(exc).__name__}: {exc}"[:200]})
        return 1
    finally:
        if dev is not None:
            close_fn = safe_attr(dev, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
        gc.collect()
        _wpd_com_uninit(co_init)


def _run_cli_wpd_self_check(out_file: str = "") -> int:
    """Headless self-check used during Windows CI build to verify bundled WPD inside the frozen .exe."""
    mod = _load_win_wpd_module()
    lines = []
    ok = False
    if mod is None:
        lines.append(f"WPD_FAIL: {_WPD_LOAD_ERROR or 'module is None'}")
    else:
        co = _wpd_com_init()
        try:
            devs = mod.get_portable_devices()
            n_devs = len(devs) if devs is not None else 0
            for d in devs or []:
                if hasattr(d, "close"):
                    try:
                        d.close()
                    except Exception:
                        pass
            pd_cls = getattr(mod, "PortableDevice", None)
            pdc_cls = getattr(mod, "PortableDeviceContent", None)
            has_dl = bool(
                pdc_cls is not None
                and (hasattr(pdc_cls, "download_file") or hasattr(pdc_cls, "download"))
            )
            fast_cands = _get_wpd_resource_default_candidates(mod)
            has_fast_key = len(fast_cands) > 0
            has_fast_proto = _get_istream_read_proto() is not None
            lines.append(
                f"WPD_OK: devices={n_devs} has_PortableDevice={pd_cls is not None} "
                f"has_PortableDeviceContent={pdc_cls is not None} has_download={has_dl} "
                f"fast_key={has_fast_key}({len(fast_cands)}) fast_proto={has_fast_proto}"
            )
            ok = bool(has_fast_key and has_fast_proto)
        except Exception as exc:
            lines.append(f"WPD_FAIL: runtime {type(exc).__name__}: {exc}")
        finally:
            _wpd_com_uninit(co)
    msg = "\n".join(lines) + "\n"
    if out_file:
        try:
            with open(out_file, "w", encoding="utf-8") as f:
                f.write(msg)
        except OSError:
            pass
    try:
        sys.stdout.write(msg)
        sys.stdout.flush()
    except Exception:
        pass
    return 0 if ok else 1


if __name__ == "__main__":
    if "--wpd-worker" in sys.argv:
        idx = sys.argv.index("--wpd-worker")
        cfg_arg = sys.argv[idx + 1] if (idx + 1) < len(sys.argv) else ""
        sys.exit(_run_cli_wpd_worker(cfg_arg))
    if "--check-wpd" in sys.argv:
        idx = sys.argv.index("--check-wpd")
        out_path = sys.argv[idx + 1] if (idx + 1) < len(sys.argv) else ""
        sys.exit(_run_cli_wpd_self_check(out_path))
    enable_hidpi()
    root = tk.Tk()
    app = VerniFileV5App(root)
    root.mainloop()
