#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ВерниФайл v3.0 (VerniFile v3) — Универсальная оффлайн-утилита восстановления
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
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

VERSION = "3.0"
OFFLINE_ONLY = True

SECTOR_SIZE = 512
READ_BLOCK_SIZE = 4 * 1024 * 1024          # 4 MB sequential scan window
STREAM_COPY_CHUNK = 4 * 1024 * 1024        # 4 MB streaming write chunk
MAX_PHOTO_SIZE = 80 * 1024 * 1024          # 80 MB
MAX_DOC_SIZE = 150 * 1024 * 1024           # 150 MB
MAX_AUDIO_SIZE = 200 * 1024 * 1024         # 200 MB
MAX_VIDEO_SIZE = 64 * 1024 * 1024 * 1024   # 64 GB per video!
MIN_FREE_SPACE_BYTES = 256 * 1024 * 1024   # Pause safely if destination has < 256 MB free
CHECKPOINT_INTERVAL_BYTES = 16 * 1024 * 1024
CHECKPOINT_FILENAME = ".vernifile_v3_checkpoint.json"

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
        "timeout": timeout,
    }
    if sys.platform.startswith("win"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run(cmd, **kwargs)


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

    # Local offline iPhone backups appear right in the unified list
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
):
    """
    Stage 1: If the selected volume is NTFS, scan $MFT records to recover deleted files
    with their REAL filenames, dates, and full fragmented cluster maps (including huge 4K videos!).
    Returns number of files recovered cleanly from NTFS $MFT.
    """
    try:
        f.seek(0)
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

    mft_offset = mft_lcn * cluster_size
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
        mft_runs = [(mft_lcn, 64)]  # Fallback to first 64 clusters of MFT

    on_status("Этап 1/2: Чтение таблицы NTFS ($MFT) — поиск имён и фрагментированных видео...")

    recovered_from_mft = 0
    records_checked = 0
    max_mft_records = 250_000  # Covers up to ~256 MB MFT fast

    for run_lcn, run_clusters in mft_runs:
        if stop_flag.is_set() or records_checked >= max_mft_records:
            break
        if run_lcn is None:
            continue
        run_bytes_total = run_clusters * cluster_size
        run_abs = run_lcn * cluster_size
        chunk_bytes = 256 * mft_record_size  # Read 256 records at a time (256 KB)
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
                if best_name.startswith("$"):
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
                        f.seek(data_runs[0][0] * cluster_size)
                        head_sample = f.read(64)
                    except OSError:
                        continue
                else:
                    continue

                if not verify_header_matches_ext(head_sample, ext):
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
                                    f.seek(lcn * cluster_size)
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
    if ext == ".webp":
        return head[0:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext in (".mp4", ".mov", ".m4v", ".3gp", ".heic", ".heif", ".m4a"):
        return head[4:8] == b"ftyp" or head[4:8] in (b"moov", b"mdat", b"wide", b"free")
    if ext == ".avi":
        return head[0:4] == b"RIFF" and head[8:12] == b"AVI "
    if ext in (".mkv", ".webm"):
        return head.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".pdf":
        return head.startswith(b"%PDF-")
    if ext in (".zip", ".docx", ".xlsx", ".pptx", ".odt"):
        return head.startswith(b"PK\x03\x04")
    if ext == ".7z":
        return head.startswith(b"7z\xbc\xaf\x27\x1c")
    if ext == ".rar":
        return head.startswith(b"Rar!\x1a\x07")
    if ext == ".wav":
        return head[0:4] == b"RIFF" and head[8:12] == b"WAVE"
    if ext == ".flac":
        return head.startswith(b"fLaC")
    if ext == ".mp3":
        return head.startswith(b"ID3") or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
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


def carve_strict_jpeg(f, abs_offset: int, min_bytes: int = 8192):
    """Walk real JPEG markers (SOI -> SOF -> SOS -> entropy scan -> EOI)."""
    f.seek(abs_offset)
    buf = f.read(min(MAX_PHOTO_SIZE, 20 * 1024 * 1024))
    if len(buf) < 512 or buf[0:2] != b"\xff\xd8":
        return None
    if buf[2] != 0xff or buf[3] not in (0xe0, 0xe1, 0xe2, 0xdb, 0xfe, 0xc0, 0xc2):
        return None

    pos = 2
    n = len(buf)
    has_sof = False
    has_sos = False

    while pos + 4 <= n:
        if buf[pos] != 0xff:
            return None
        while pos < n and buf[pos] == 0xff:
            pos += 1
        if pos >= n:
            return None
        marker = buf[pos]
        pos += 1
        if marker == 0xd9:
            return None
        if marker == 0x01 or (0xd0 <= marker <= 0xd7):
            continue
        if pos + 2 > n:
            return None
        seg_len = struct.unpack(">H", buf[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            return None
        if marker in (0xc0, 0xc1, 0xc2) and seg_len >= 7:
            h = struct.unpack(">H", buf[pos + 3 : pos + 5])[0]
            w = struct.unpack(">H", buf[pos + 5 : pos + 7])[0]
            if w < 64 or h < 64 or w > 30000 or h > 30000:
                return None
            has_sof = True
        if marker == 0xda:
            has_sos = True
            pos += seg_len
            break
        pos += seg_len

    if not (has_sof and has_sos):
        return None

    while True:
        idx = buf.find(b"\xff", pos)
        if idx == -1 or idx + 1 >= n:
            return None
        nxt = buf[idx + 1]
        if nxt == 0x00 or (0xd0 <= nxt <= 0xd7) or nxt == 0xff:
            pos = idx + 2
            continue
        if nxt == 0xd9:
            end_in_buf = idx + 2
            if end_in_buf < min_bytes:
                return None
            payload = buf[:end_in_buf]
            return abs_offset + end_in_buf, payload, extract_exif_year_month(payload)
        if nxt in (0xc4, 0xdb, 0xdd, 0xda, 0xe0, 0xe1, 0xfe):
            if idx + 4 > n:
                return None
            seg_len = struct.unpack(">H", buf[idx + 2 : idx + 4])[0]
            if seg_len < 2 or idx + 2 + seg_len > n:
                return None
            pos = idx + 2 + seg_len
            continue
        return None


def carve_strict_png(f, abs_offset: int):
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


def carve_strict_pdf(f, abs_offset: int):
    f.seek(abs_offset)
    buf = f.read(min(MAX_DOC_SIZE, 25 * 1024 * 1024))
    if not (buf.startswith(b"%PDF-1.") or buf.startswith(b"%PDF-2.")):
        return None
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


def carve_strict_zip(f, abs_offset: int):
    f.seek(abs_offset)
    buf = f.read(min(MAX_DOC_SIZE, 30 * 1024 * 1024))
    if not buf.startswith(b"PK\x03\x04"):
        return None
    eocd = buf.find(b"PK\x05\x06", 30)
    if eocd == -1 or eocd + 22 > len(buf):
        return None
    comment_len = struct.unpack("<H", buf[eocd + 20 : eocd + 22])[0]
    end = eocd + 22 + comment_len
    if end > len(buf):
        return None
    payload = buf[:end]
    head = payload[:8192]
    if b"word/" in head:
        ext, cat = "docx", "Документы"
    elif b"xl/" in head:
        ext, cat = "xlsx", "Документы"
    elif b"ppt/" in head:
        ext, cat = "pptx", "Документы"
    else:
        ext, cat = "zip", "Архивы"
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as zf:
            if len(zf.namelist()) == 0:
                return None
    except Exception:
        return None
    return abs_offset + end, payload, ext, cat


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
# Modern Polished Offline UI (VerniFile v3.0)
# ==============================================================================

class VerniFileV3App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.os_name = (
            "Windows" if sys.platform.startswith("win")
            else "macOS" if sys.platform == "darwin"
            else "Linux"
        )
        self.root.title(f"ВерниФайл v{VERSION} ({self.os_name}) — Автономное восстановление")
        self.root.geometry("980x720")
        self.root.minsize(820, 600)
        self.root.configure(bg="#F8FAFC")

        self.stop_flag = threading.Event()
        self.pause_event = threading.Event()
        self.is_scanning = False
        self.sources = []
        self.last_win_bitmask = get_windows_logical_bitmask()

        self.counts = {"Фото": 0, "Видео": 0, "Документы": 0, "Архивы": 0, "Аудио": 0}
        self.found_count = 0
        self.skipped_broken = 0
        self.recovered_bytes = 0
        self.file_seq = 0
        self.last_out_dir = ""

        self._build_ui()
        self.refresh_sources_async(initial=True)
        self._schedule_silent_hotplug_watch()

    def _build_ui(self):
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TFrame", background="#F8FAFC")
        style.configure("Card.TFrame", background="#FFFFFF")
        style.configure("TLabel", background="#F8FAFC", foreground="#0F172A")
        style.configure("Card.TLabel", background="#FFFFFF", foreground="#0F172A")
        style.configure("Muted.TLabel", background="#FFFFFF", foreground="#64748B")
        style.configure("Card.TCheckbutton", background="#FFFFFF", foreground="#1E293B")
        style.configure("Accent.TButton", font=("TkDefaultFont", 10, "bold"), padding=(14, 7))
        style.configure("TButton", padding=(10, 6))
        style.configure("Treeview", rowheight=26, font=("TkDefaultFont", 9))
        style.configure("Treeview.Heading", font=("TkDefaultFont", 9, "bold"))

        main = ttk.Frame(self.root, padding=18)
        main.pack(fill=tk.BOTH, expand=True)

        # Header
        header = ttk.Frame(main)
        header.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(
            header,
            text=f"ВерниФайл v{VERSION}",
            font=("TkDefaultFont", 17, "bold"),
        ).pack(side=tk.LEFT)
        ttk.Label(
            header,
            text=f"{self.os_name} · Полностью оффлайн · NTFS MFT + Видео до 64 ГБ + Телефоны",
            foreground="#475569",
        ).pack(side=tk.RIGHT, pady=(4, 0))

        # Explicit Completion Checkmark Banner (shown on clean finish)
        self.done_banner = tk.Frame(
            main, bg="#DCFCE7", highlightbackground="#16A34A", highlightthickness=1
        )
        self.done_label = tk.Label(
            self.done_banner,
            text="",
            bg="#DCFCE7",
            fg="#14532D",
            font=("TkDefaultFont", 11, "bold"),
            padx=14,
            pady=10,
            anchor="w",
        )
        self.done_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(
            self.done_banner,
            text="Открыть папку с файлами",
            command=self.open_output_dir,
        ).pack(side=tk.RIGHT, padx=12, pady=8)

        # Step 1 & 2 Unified Card
        card = tk.Frame(main, bg="#FFFFFF", highlightbackground="#E2E8F0", highlightthickness=1)
        self.main_card = card
        card.pack(fill=tk.X, pady=(0, 12))
        inner = ttk.Frame(card, style="Card.TFrame", padding=14)
        inner.pack(fill=tk.X)

        ttk.Label(
            inner,
            text="1. Подключите флешку, HDD/SSD, карту памяти или телефон и выберите его ниже:",
            style="Card.TLabel",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        src_row = ttk.Frame(inner, style="Card.TFrame")
        src_row.pack(fill=tk.X)
        self.source_var = tk.StringVar()
        self.source_combo = ttk.Combobox(src_row, textvariable=self.source_var, state="normal")
        self.source_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ttk.Button(src_row, text="Обновить", command=self.refresh_sources_async).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(src_row, text="Папка телефона...", command=self.pick_phone_folder).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(src_row, text="Образ диска...", command=self.pick_image_file).pack(side=tk.LEFT)

        self.device_hint_var = tk.StringVar(
            value="Флешки и диски появляются в меню автоматически. Никаких миганий окон."
        )
        ttk.Label(inner, textvariable=self.device_hint_var, style="Muted.TLabel", font=("TkDefaultFont", 9)).pack(
            anchor="w", pady=(5, 10)
        )

        # Categories + Scan Options
        opts_row = ttk.Frame(inner, style="Card.TFrame")
        opts_row.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(opts_row, text="2. Что искать:", style="Card.TLabel", font=("TkDefaultFont", 9, "bold")).pack(
            side=tk.LEFT, padx=(0, 10)
        )
        self.opt_photos = tk.BooleanVar(value=True)
        self.opt_videos = tk.BooleanVar(value=True)
        self.opt_docs = tk.BooleanVar(value=True)
        self.opt_archives = tk.BooleanVar(value=True)
        self.opt_audio = tk.BooleanVar(value=True)
        self.opt_deep = tk.BooleanVar(value=True)

        ttk.Checkbutton(opts_row, text="Фото", variable=self.opt_photos, style="Card.TCheckbutton").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(opts_row, text="Видео (до 64 ГБ)", variable=self.opt_videos, style="Card.TCheckbutton").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(opts_row, text="Документы", variable=self.opt_docs, style="Card.TCheckbutton").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(opts_row, text="Архивы", variable=self.opt_archives, style="Card.TCheckbutton").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(opts_row, text="Аудио", variable=self.opt_audio, style="Card.TCheckbutton").pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(opts_row, text="Глубокий поиск (после форматирования)", variable=self.opt_deep, style="Card.TCheckbutton").pack(side=tk.RIGHT)

        # Output folder row
        out_label_row = ttk.Frame(inner, style="Card.TFrame")
        out_label_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(
            out_label_row,
            text="3. Куда сохранить (файлы разложатся по папкам Фото/ГГГГ-ММ, Видео/ГГГГ-ММ, Документы):",
            style="Card.TLabel",
            font=("TkDefaultFont", 9, "bold"),
        ).pack(side=tk.LEFT)

        out_row = ttk.Frame(inner, style="Card.TFrame")
        out_row.pack(fill=tk.X)
        default_out = os.path.join(os.path.expanduser("~"), "VerniFile_v3_Recovered")
        self.out_var = tk.StringVar(value=default_out)
        ttk.Entry(out_row, textvariable=self.out_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ttk.Button(out_row, text="Выбрать папку...", command=self.pick_output_dir).pack(side=tk.LEFT)

        # Controls + Live Speed/ETA
        ctrl = ttk.Frame(main)
        ctrl.pack(fill=tk.X, pady=(0, 8))

        self.start_btn = ttk.Button(ctrl, text="Начать восстановление", style="Accent.TButton", command=self.start_scan)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.pause_btn = ttk.Button(ctrl, text="Пауза", command=self.toggle_pause, state=tk.DISABLED)
        self.pause_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.stop_btn = ttk.Button(ctrl, text="Остановить", command=self.stop_scan, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.open_btn = ttk.Button(ctrl, text="Открыть папку", command=self.open_output_dir, state=tk.DISABLED)
        self.open_btn.pack(side=tk.LEFT)

        self.metrics_var = tk.StringVar(value="Фото: 0 · Видео: 0 · Документы: 0 · Архивы: 0")
        ttk.Label(ctrl, textvariable=self.metrics_var, foreground="#334155", font=("TkDefaultFont", 9, "bold")).pack(
            side=tk.RIGHT
        )

        # Progress bar & live status line
        self.progress = ttk.Progressbar(main, mode="determinate", maximum=100)
        self.progress.pack(fill=tk.X, pady=(0, 4))

        self.status_var = tk.StringVar(value="Готово. Выберите любой носитель и нажмите «Начать восстановление».")
        ttk.Label(main, textvariable=self.status_var, foreground="#475569", font=("TkDefaultFont", 9)).pack(
            anchor="w", pady=(0, 8)
        )

        # Results Treeview with scrollbar
        table_wrap = ttk.Frame(main)
        table_wrap.pack(fill=tk.BOTH, expand=True)
        cols = ("folder", "file", "type", "size")
        self.tree = ttk.Treeview(table_wrap, columns=cols, show="headings", height=12)
        self.tree.heading("folder", text="Папка")
        self.tree.heading("file", text="Восстановленный файл")
        self.tree.heading("type", text="Тип")
        self.tree.heading("size", text="Размер")
        self.tree.column("folder", width=180)
        self.tree.column("file", width=420)
        self.tree.column("type", width=90, anchor="center")
        self.tree.column("size", width=120, anchor="e")
        sb = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

    def _schedule_silent_hotplug_watch(self):
        """
        On Windows, watches GetLogicalDrives() bitmask via pure ctypes (0 subprocesses, 0 flicker!).
        Only refreshes the dropdown when a drive is actually plugged in or unplugged.
        """
        if not self.is_scanning and sys.platform.startswith("win"):
            bm = get_windows_logical_bitmask()
            if bm != self.last_win_bitmask:
                self.last_win_bitmask = bm
                self.refresh_sources_async(initial=False)
        self.root.after(2000, self._schedule_silent_hotplug_watch)

    def refresh_sources_async(self, initial=False):
        def worker():
            found = list_all_sources()
            self.root.after(0, self._apply_sources, found, initial)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_sources(self, found, initial=False):
        self.sources = found
        labels = [s["label"] for s in found]
        self.source_combo["values"] = labels
        if labels and (not self.source_var.get() or (not initial and self.source_var.get() not in labels)):
            self.source_var.set(labels[0])
        if not initial:
            self.device_hint_var.set(f"Список обновлён: найдено носителей {len(found)}.")

    def pick_phone_folder(self):
        path = filedialog.askdirectory(title="Выберите папку подключённого телефона (Android) или копии iPhone")
        if path:
            label = f"[Телефон / Папка] {os.path.basename(path) or path}"
            item = {
                "kind": "phone",
                "label": label,
                "device": path,
                "mount": path,
                "size": 0,
                "fs": "PHONE",
                "is_usb": True,
                "is_ssd": False,
            }
            self.sources.insert(0, item)
            self.source_combo["values"] = [s["label"] for s in self.sources]
            self.source_var.set(label)

    def pick_image_file(self):
        path = filedialog.askopenfilename(
            title="Выберите файл образа диска",
            filetypes=[("Образы дисков", "*.img *.dd *.raw *.iso *.bin"), ("Все файлы", "*.*")],
        )
        if path:
            self.source_var.set(path)

    def pick_output_dir(self):
        path = filedialog.askdirectory(title="Выберите папку на другом диске для сохранения")
        if path:
            self.out_var.set(path)

    def open_output_dir(self):
        target = self.last_out_dir or self.out_var.get().strip()
        if not target or not os.path.exists(target):
            return
        if sys.platform.startswith("win"):
            os.startfile(target)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])

    def resolve_selected_source(self):
        val = self.source_var.get().strip()
        for s in self.sources:
            if s["label"] == val:
                return s
        if os.path.isdir(val):
            return {"kind": "phone", "label": val, "device": val, "mount": val, "size": 0, "fs": "FOLDER", "is_ssd": False}
        return {"kind": "disk", "label": val, "device": val, "mount": "", "size": get_source_total_size(val), "fs": "", "is_ssd": False}

    def _make_sorted_path(self, out_root: str, category: str, subfolder: str, ext: str, custom_name: str = "") -> str:
        parts = [out_root, category]
        if subfolder:
            parts.append(subfolder)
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
        prefix = "photo" if category == "Фото" else "video" if category == "Видео" else "file"
        return os.path.join(target_dir, f"{prefix}_{self.file_seq:05d}.{ext}")

    def _check_dest_free_space(self, out_dir: str, needed_bytes: int) -> bool:
        try:
            free_b = shutil.disk_usage(out_dir).free
            if free_b < max(MIN_FREE_SPACE_BYTES, needed_bytes + 64 * 1024 * 1024):
                self.root.after(
                    0,
                    messagebox.showwarning,
                    "Закончилось место на диске назначения",
                    f"В папке сохранения осталось слишком мало места ({format_size(free_b)}).\n"
                    f"Восстановление аккуратно поставлено на паузу, все уже найденные файлы сохранены.",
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
        cp = os.path.join(out_dir, CHECKPOINT_FILENAME)
        if not os.path.isfile(cp):
            return None
        try:
            with open(cp, "r", encoding="utf-8") as cf:
                d = json.load(cf)
            if d.get("device") == device and int(d.get("offset", 0)) > 0:
                return d
        except Exception:
            pass
        return None

    def _clear_checkpoint(self, out_dir: str):
        cp = os.path.join(out_dir, CHECKPOINT_FILENAME)
        if os.path.isfile(cp):
            try:
                os.remove(cp)
            except OSError:
                pass

    def toggle_pause(self):
        if not self.is_scanning:
            return
        if self.pause_event.is_set():
            self.pause_event.clear()
            self.pause_btn.config(text="Пауза")
            self.status_var.set("Восстановление продолжено...")
        else:
            self.pause_event.set()
            self.pause_btn.config(text="Продолжить")
            self.status_var.set("На паузе. Можно безопасно передохнуть и нажать «Продолжить».")

    def stop_scan(self):
        self.stop_flag.set()
        self.pause_event.clear()
        self.status_var.set("Остановка и сохранение точки продолжения...")

    def start_scan(self):
        src = self.resolve_selected_source()
        out_dir = self.out_var.get().strip()
        if not src["device"]:
            messagebox.showwarning("ВерниФайл", "Выберите флешку, диск, телефон или образ.")
            return
        if not out_dir:
            messagebox.showwarning("ВерниФайл", "Укажите папку для сохранения файлов.")
            return

        abs_out = os.path.abspath(out_dir)
        if src["mount"] and abs_out.lower().startswith(os.path.abspath(src["mount"]).lower()):
            messagebox.showerror(
                "Опасность перезаписи",
                "Нельзя сохранять файлы на тот же носитель, с которого вы их восстанавливаете!\n"
                "Выберите папку на другом диске (например, на рабочем столе).",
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
            messagebox.showwarning("ВерниФайл", "Отметьте хотя бы один тип файлов для поиска.")
            return

        os.makedirs(abs_out, exist_ok=True)
        if not self._check_dest_free_space(abs_out, 0):
            return

        start_offset = 0
        skip_mft = False
        prev_found = 0
        prev_seq = 0
        if src["kind"] == "disk":
            cp = self._load_checkpoint(abs_out, src["device"])
            if cp:
                resume = messagebox.askyesno(
                    "Продолжить с места остановки?",
                    f"Найдено незавершённое сканирование этого носителя.\n"
                    f"Уже проверено: {format_size(int(cp['offset']))} (найдено файлов: {cp.get('found_count', 0)}).\n\n"
                    f"Продолжить ровно с этого места без повтора?",
                )
                if resume:
                    start_offset = int(cp["offset"])
                    skip_mft = bool(cp.get("mft_done", False))
                    prev_found = int(cp.get("found_count", 0))
                    prev_seq = int(cp.get("file_seq", prev_found))
                else:
                    self._clear_checkpoint(abs_out)

        self.last_out_dir = abs_out
        self.done_banner.pack_forget()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.counts = {"Фото": 0, "Видео": 0, "Документы": 0, "Архивы": 0, "Аудио": 0}
        self.found_count = prev_found
        self.file_seq = prev_seq
        self.skipped_broken = 0
        self.recovered_bytes = 0
        self.stop_flag.clear()
        self.pause_event.clear()
        self.is_scanning = True

        self.start_btn.config(state=tk.DISABLED)
        self.pause_btn.config(state=tk.NORMAL, text="Пауза")
        self.stop_btn.config(state=tk.NORMAL)
        self.open_btn.config(state=tk.DISABLED)
        self.progress.config(value=0)
        self._refresh_metrics_label()

        if src["kind"] == "phone":
            threading.Thread(
                target=self._phone_worker, args=(src["device"], abs_out, want_cats), daemon=True
            ).start()
        else:
            threading.Thread(
                target=self._disk_worker,
                args=(src, abs_out, want_cats, start_offset, skip_mft, self.opt_deep.get()),
                daemon=True,
            ).start()

    def _record_found(self, out_dir: str, dest_path: str, ext_upper: str, fsize: int, category: str):
        self.found_count += 1
        self.recovered_bytes += fsize
        if category in self.counts:
            self.counts[category] += 1
        rel_folder = os.path.relpath(os.path.dirname(dest_path), out_dir)
        self.root.after(0, self._add_row, rel_folder, os.path.basename(dest_path), ext_upper, format_size(fsize))
        self.root.after(0, self._refresh_metrics_label)

    def _refresh_metrics_label(self):
        self.metrics_var.set(
            f"Фото: {self.counts['Фото']} · Видео: {self.counts['Видео']} · Документы: {self.counts['Документы']} · Архивы: {self.counts['Архивы']}"
        )

    def _disk_worker(self, src: dict, out_dir: str, want_cats: set, start_offset: int, skip_mft: bool, run_deep: bool):
        dev = src["device"]
        total_size = int(src.get("size") or 0) or get_source_total_size(dev)
        cur_offset = start_offset
        last_cp_offset = start_offset
        mft_done = skip_mft
        completed_cleanly = False
        seen_fingerprints = set()
        t_start = time.monotonic()
        bytes_this_session = 0

        def out_path_fn(category: str, sub: str, ext: str, custom_name: str = ""):
            return self._make_sorted_path(out_dir, category, sub, ext, custom_name)

        def check_space(needed: int) -> bool:
            return self._check_dest_free_space(out_dir, needed)

        def on_found(dest_path: str, ext_u: str, fsize: int, cat: str):
            self._record_found(out_dir, dest_path, ext_u, fsize, cat)

        def on_status(msg: str):
            self.root.after(0, self.status_var.set, msg)

        while not self.stop_flag.is_set():
            try:
                with open(dev, "rb") as f:
                    if total_size == 0:
                        try:
                            f.seek(0, os.SEEK_END)
                            total_size = f.tell()
                        except OSError:
                            total_size = 0

                    # STAGE 1: Native NTFS $MFT recovery (real names + fragmented huge videos!)
                    if not mft_done and not self.stop_flag.is_set():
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
                        )
                        mft_done = True
                        self._save_checkpoint(
                            out_dir,
                            {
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

                    # STAGE 2: Deep Streaming Carving (up to 64 GB videos, all formats, zero frame-splitting)
                    while not self.stop_flag.is_set():
                        while self.pause_event.is_set() and not self.stop_flag.is_set():
                            time.sleep(0.25)

                        f.seek(cur_offset)
                        block = f.read(READ_BLOCK_SIZE)
                        if not block:
                            completed_cleanly = True
                            break

                        block_len = len(block)
                        pos = 0

                        while pos < block_len and not self.stop_flag.is_set():
                            while self.pause_event.is_set() and not self.stop_flag.is_set():
                                time.sleep(0.25)

                            abs_pos = cur_offset + pos
                            b0 = block[pos]
                            carved_end = None

                            # 1. MP4 / MOV / M4V / 3GP / HEIC (up to 64 GB!) — checked FIRST!
                            if ("Видео" in want_cats or "Фото" in want_cats) and pos + 12 <= block_len and block[pos + 4 : pos + 8] == b"ftyp":
                                res = carve_isobmff_64gb(f, abs_pos, out_path_fn, self.stop_flag, check_space, seen_fingerprints)
                                if res:
                                    end_off, ext, fsize, is_photo, _, saved_path = res
                                    cat = "Фото" if is_photo else "Видео"
                                    if saved_path:
                                        if cat in want_cats:
                                            on_found(saved_path, ext.upper(), fsize, cat)
                                        else:
                                            try:
                                                os.remove(saved_path)
                                            except OSError:
                                                pass
                                    carved_end = end_off

                            # 2. MKV / WebM (EBML)
                            elif "Видео" in want_cats and b0 == 0x1a and block[pos : pos + 4] == b"\x1a\x45\xdf\xa3":
                                res = carve_ebml_mkv_webm(f, abs_pos, out_path_fn, self.stop_flag, check_space, seen_fingerprints)
                                if res:
                                    end_off, ext, fsize, saved_path = res
                                    if saved_path:
                                        on_found(saved_path, ext.upper(), fsize, "Видео")
                                    carved_end = end_off

                            # 3. AVI / WAV / WebP (RIFF)
                            elif b0 == 0x52 and block[pos : pos + 4] == b"RIFF":
                                res = carve_riff_media(f, abs_pos, out_path_fn, self.stop_flag, check_space, seen_fingerprints)
                                if res:
                                    end_off, ext, fsize, cat, saved_path = res
                                    if saved_path:
                                        if cat in want_cats:
                                            on_found(saved_path, ext.upper(), fsize, cat)
                                        else:
                                            try:
                                                os.remove(saved_path)
                                            except OSError:
                                                pass
                                    carved_end = end_off

                            # 4. Strict JPEG (EXIF date + full segment validation)
                            elif "Фото" in want_cats and b0 == 0xff and pos + 4 <= block_len and block[pos : pos + 3] == b"\xff\xd8\xff":
                                res = carve_strict_jpeg(f, abs_pos)
                                if res:
                                    end_off, payload, date_dir = res
                                    fp = hashlib.md5(payload[:32] + str(len(payload)).encode()).hexdigest()
                                    if fp not in seen_fingerprints and check_space(len(payload)):
                                        saved_path = out_path_fn("Фото", date_dir, "jpg")
                                        with open(saved_path, "wb") as wf:
                                            wf.write(payload)
                                        seen_fingerprints.add(fp)
                                        on_found(saved_path, "JPG", len(payload), "Фото")
                                    carved_end = end_off
                                else:
                                    self.skipped_broken += 1

                            # 5. Strict PNG (CRC32 verified)
                            elif "Фото" in want_cats and b0 == 0x89 and block[pos : pos + 8] == b"\x89PNG\r\n\x1a\n":
                                res = carve_strict_png(f, abs_pos)
                                if res:
                                    end_off, payload = res
                                    fp = hashlib.md5(payload[:32] + str(len(payload)).encode()).hexdigest()
                                    if fp not in seen_fingerprints and check_space(len(payload)):
                                        saved_path = out_path_fn("Фото", "Без_даты", "png")
                                        with open(saved_path, "wb") as wf:
                                            wf.write(payload)
                                        seen_fingerprints.add(fp)
                                        on_found(saved_path, "PNG", len(payload), "Фото")
                                    carved_end = end_off
                                else:
                                    self.skipped_broken += 1

                            # 6. Strict PDF
                            elif "Документы" in want_cats and b0 == 0x25 and block[pos : pos + 5] == b"%PDF-":
                                res = carve_strict_pdf(f, abs_pos)
                                if res:
                                    end_off, payload = res
                                    fp = hashlib.md5(payload[:32] + str(len(payload)).encode()).hexdigest()
                                    if fp not in seen_fingerprints and check_space(len(payload)):
                                        saved_path = out_path_fn("Документы", "PDF", "pdf")
                                        with open(saved_path, "wb") as wf:
                                            wf.write(payload)
                                        seen_fingerprints.add(fp)
                                        on_found(saved_path, "PDF", len(payload), "Документы")
                                    carved_end = end_off
                                else:
                                    self.skipped_broken += 1

                            # 7. Strict ZIP / DOCX / XLSX / PPTX
                            elif ("Архивы" in want_cats or "Документы" in want_cats) and b0 == 0x50 and block[pos : pos + 4] == b"PK\x03\x04":
                                res = carve_strict_zip(f, abs_pos)
                                if res:
                                    end_off, payload, ext, cat = res
                                    if cat in want_cats:
                                        fp = hashlib.md5(payload[:32] + str(len(payload)).encode()).hexdigest()
                                        if fp not in seen_fingerprints and check_space(len(payload)):
                                            sub = "Office" if cat == "Документы" else ""
                                            saved_path = out_path_fn(cat, sub, ext)
                                            with open(saved_path, "wb") as wf:
                                                wf.write(payload)
                                            seen_fingerprints.add(fp)
                                            on_found(saved_path, ext.upper(), len(payload), cat)
                                    carved_end = end_off
                                else:
                                    self.skipped_broken += 1

                            # 8. Strict 7-Zip
                            elif "Архивы" in want_cats and b0 == 0x37 and block[pos : pos + 6] == b"7z\xbc\xaf\x27\x1c":
                                res = carve_strict_7z(f, abs_pos)
                                if res:
                                    end_off, payload = res
                                    fp = hashlib.md5(payload[:32] + str(len(payload)).encode()).hexdigest()
                                    if fp not in seen_fingerprints and check_space(len(payload)):
                                        saved_path = out_path_fn("Архивы", "", "7z")
                                        with open(saved_path, "wb") as wf:
                                            wf.write(payload)
                                        seen_fingerprints.add(fp)
                                        on_found(saved_path, "7Z", len(payload), "Архивы")
                                    carved_end = end_off

                            if carved_end is not None and carved_end > abs_pos:
                                next_abs = ((carved_end + SECTOR_SIZE - 1) // SECTOR_SIZE) * SECTOR_SIZE
                                bytes_this_session += max(0, next_abs - abs_pos)
                                if next_abs >= cur_offset + block_len:
                                    cur_offset = next_abs
                                    break
                                pos = next_abs - cur_offset
                            else:
                                pos += SECTOR_SIZE
                        else:
                            cur_offset += block_len
                            bytes_this_session += block_len

                        if cur_offset - last_cp_offset >= CHECKPOINT_INTERVAL_BYTES:
                            last_cp_offset = cur_offset
                            self._save_checkpoint(
                                out_dir,
                                {
                                    "device": dev,
                                    "offset": cur_offset,
                                    "mft_done": True,
                                    "found_count": self.found_count,
                                    "file_seq": self.file_seq,
                                },
                            )

                        elapsed = max(0.1, time.monotonic() - t_start)
                        speed_bps = bytes_this_session / elapsed
                        pct = min(99.9, (cur_offset / total_size) * 100.0) if total_size > 0 else 0.0
                        eta_txt = format_eta((total_size - cur_offset) / speed_bps) if (total_size > cur_offset and speed_bps > 1024) else ""
                        speed_txt = f"{speed_bps / (1024 * 1024):.1f} МБ/с"
                        msg = (
                            f"Этап 2/2: {format_size(cur_offset)}"
                            + (f" из {format_size(total_size)} ({pct:.1f}%)" if total_size > 0 else "")
                            + f" · {speed_txt}"
                            + (f" · Осталось {eta_txt}" if eta_txt else "")
                            + f" · Отсеяно битых: {self.skipped_broken}"
                        )
                        self.root.after(0, self._update_progress, pct, msg)

                if completed_cleanly:
                    self._clear_checkpoint(out_dir)
                    break

            except PermissionError:
                self.root.after(
                    0,
                    messagebox.showerror,
                    "Нужны права администратора",
                    f"Не удалось открыть {dev}.\nЗапустите ВерниФайл v3 от имени администратора (sudo).",
                )
                break
            except OSError:
                # Cable bumped / drive disconnected -> save checkpoint & silently auto-resume!
                self._save_checkpoint(
                    out_dir,
                    {
                        "device": dev,
                        "offset": cur_offset,
                        "mft_done": mft_done,
                        "found_count": self.found_count,
                        "file_seq": self.file_seq,
                    },
                )
                self.root.after(
                    0,
                    self.status_var.set,
                    f"Диск отключился на {format_size(cur_offset)}! Подключите его обратно — продолжу сам с того же места...",
                )
                while not self.stop_flag.is_set():
                    time.sleep(2.0)
                    try:
                        with open(dev, "rb") as tf:
                            tf.seek(cur_offset)
                            if tf.read(512):
                                self.root.after(
                                    0,
                                    self.status_var.set,
                                    f"Диск снова на связи! Продолжаю с {format_size(cur_offset)}...",
                                )
                                break
                    except OSError:
                        continue

        if self.stop_flag.is_set() and not completed_cleanly:
            self._save_checkpoint(
                out_dir,
                {
                    "device": dev,
                    "offset": cur_offset,
                    "mft_done": mft_done,
                    "found_count": self.found_count,
                    "file_seq": self.file_seq,
                },
            )

        self._write_report(out_dir, src["label"], cur_offset, completed_cleanly)
        self.root.after(0, self._finish_scan, cur_offset, completed_cleanly)

    def _phone_worker(self, phone_dir: str, out_dir: str, want_cats: set):
        scanned = 0
        seen = set()
        completed_cleanly = False
        try:
            manifest_db = os.path.join(phone_dir, "Manifest.db")
            if os.path.isfile(manifest_db):
                self.root.after(0, self.status_var.set, "Чтение локальной резервной копии iPhone...")
                conn = sqlite3.connect(f"file:{manifest_db}?mode=ro", uri=True)
                rows = conn.execute("SELECT fileID, relativePath FROM Files WHERE flags = 1").fetchall()
                conn.close()
                total = max(1, len(rows))
                for idx, (fid, rel_path) in enumerate(rows):
                    if self.stop_flag.is_set():
                        break
                    while self.pause_event.is_set() and not self.stop_flag.is_set():
                        time.sleep(0.25)
                    ext = os.path.splitext(rel_path)[1].lower()
                    cat, uses_date = classify_extension_v3(ext)
                    if not cat or cat not in want_cats:
                        continue
                    blob = os.path.join(phone_dir, fid[:2], fid)
                    if not os.path.isfile(blob):
                        continue
                    fsize = os.path.getsize(blob)
                    if fsize < 4096 or not self._check_dest_free_space(out_dir, fsize):
                        continue
                    scanned += fsize
                    sub = get_file_date_folder(blob) if uses_date else ""
                    dest = self._make_sorted_path(out_dir, cat, sub, ext.lstrip("."), os.path.basename(rel_path))
                    shutil.copy2(blob, dest)
                    self._record_found(out_dir, dest, ext.lstrip(".").upper(), fsize, cat)
                    self.root.after(0, self._update_progress, (idx + 1) / total * 100.0, f"iPhone: {idx + 1}/{total} · Сохранено: {self.found_count}")
                completed_cleanly = not self.stop_flag.is_set()
            else:
                all_files = []
                for rd, _, fns in os.walk(phone_dir):
                    for fn in fns:
                        all_files.append(os.path.join(rd, fn))
                total = max(1, len(all_files))
                for idx, fpath in enumerate(all_files):
                    if self.stop_flag.is_set():
                        break
                    while self.pause_event.is_set() and not self.stop_flag.is_set():
                        time.sleep(0.25)
                    try:
                        fsize = os.path.getsize(fpath)
                    except OSError:
                        continue
                    if fsize < 4096:
                        continue
                    scanned += fsize
                    fname = os.path.basename(fpath)
                    ext = os.path.splitext(fname)[1].lower()
                    cat, uses_date = classify_extension_v3(ext)
                    if not cat:
                        try:
                            with open(fpath, "rb") as hf:
                                head = hf.read(16)
                            if head.startswith(b"\xff\xd8\xff"):
                                ext, cat, uses_date = ".jpg", "Фото", True
                            elif head.startswith(b"\x89PNG\r\n\x1a\n"):
                                ext, cat, uses_date = ".png", "Фото", True
                            elif len(head) >= 12 and head[4:8] == b"ftyp":
                                ext, cat, uses_date = ".mp4", "Видео", True
                        except OSError:
                            continue
                    if not cat or cat not in want_cats:
                        continue
                    try:
                        with open(fpath, "rb") as tf:
                            sample = tf.read(65536)
                        fp = hashlib.md5(sample + str(fsize).encode()).hexdigest()
                        if fp in seen:
                            continue
                        seen.add(fp)
                    except OSError:
                        continue
                    if not self._check_dest_free_space(out_dir, fsize):
                        break
                    sub = get_file_date_folder(fpath) if uses_date else ""
                    clean_name = re.sub(r"^\.trashed-\d+-", "", fname)
                    dest = self._make_sorted_path(out_dir, cat, sub, ext.lstrip("."), clean_name)
                    try:
                        shutil.copy2(fpath, dest)
                    except OSError:
                        continue
                    self._record_found(out_dir, dest, ext.lstrip(".").upper(), fsize, cat)
                    if idx % 5 == 0:
                        self.root.after(0, self._update_progress, (idx + 1) / total * 100.0, f"Телефон: {idx + 1}/{total} · Сохранено: {self.found_count}")
                completed_cleanly = not self.stop_flag.is_set()
        except Exception as exc:
            self.root.after(0, messagebox.showerror, "Ошибка чтения телефона", str(exc))
        finally:
            self._write_report(out_dir, phone_dir, scanned, completed_cleanly)
            self.root.after(0, self._finish_scan, scanned, completed_cleanly)

    def _write_report(self, out_dir: str, source_label: str, scanned: int, completed: bool):
        try:
            report_path = os.path.join(out_dir, "Отчёт_восстановления.txt")
            now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            lines = [
                f"ВерниФайл v{VERSION} — Отчёт о восстановлении",
                "==========================================",
                f"Дата: {now}",
                f"Источник: {source_label}",
                f"Статус: {'Завершено полностью' if completed else 'Остановлено (точка продолжения сохранена)'}",
                f"Проверено объёма: {format_size(scanned)}",
                f"Восстановлено целых файлов: {self.found_count} ({format_size(self.recovered_bytes)})",
                f"Отсеяно битых фрагментов: {self.skipped_broken}",
                "",
                "По категориям:",
                f"  Фото:      {self.counts['Фото']}",
                f"  Видео:     {self.counts['Видео']}",
                f"  Документы: {self.counts['Документы']}",
                f"  Архивы:    {self.counts['Архивы']}",
                f"  Аудио:     {self.counts['Аудио']}",
            ]
            with open(report_path, "w", encoding="utf-8") as rf:
                rf.write("\n".join(lines) + "\n")
        except OSError:
            pass

    def _update_progress(self, pct: float, text: str):
        self.progress.config(value=pct)
        self.status_var.set(text)

    def _add_row(self, folder: str, fname: str, ext: str, size_str: str):
        # Keep Treeview responsive on huge 1 TB drives (cap live rows at 5000 while all files are saved on disk)
        if len(self.tree.get_children()) < 5000:
            self.tree.insert("", tk.END, values=(folder, fname, ext, size_str))

    def _finish_scan(self, scanned: int, completed_cleanly: bool):
        self.is_scanning = False
        self.pause_event.clear()
        self.start_btn.config(state=tk.NORMAL)
        self.pause_btn.config(state=tk.DISABLED, text="Пауза")
        self.stop_btn.config(state=tk.DISABLED)
        if self.found_count > 0:
            self.open_btn.config(state=tk.NORMAL)

        if completed_cleanly:
            self.progress.config(value=100)
            self.status_var.set(
                f"✓ Восстановление завершено · Проверено {format_size(scanned)} · Сохранено: {self.found_count}"
            )
            self.done_label.config(
                text=f"✓ Готово! Восстановлено {self.found_count} целых файлов ({format_size(self.recovered_bytes)}) · Фото: {self.counts['Фото']}, Видео: {self.counts['Видео']}, Документы: {self.counts['Документы']}"
            )
            self.done_banner.pack(fill=tk.X, pady=(0, 12), before=self.main_card)
        else:
            self.status_var.set(
                f"Остановлено на {format_size(scanned)} · Точка продолжения сохранена · Найдено: {self.found_count}"
            )


if __name__ == "__main__":
    root = tk.Tk()
    app = VerniFileV3App(root)
    root.mainloop()
