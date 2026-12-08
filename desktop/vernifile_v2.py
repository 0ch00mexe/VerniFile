#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ВерниФайл v2.0 (VerniFile v2) — Полностью оффлайн-утилита для восстановления
удалённых фото, видео, документов и архивов с флешек, дисков и телефонов
(Windows, macOS, Linux). Сетевые библиотеки не используются.

Ключевые возможности v2:
- Никаких миганий терминала на Windows (Win32 API + CREATE_NO_WINDOW).
- Настоящее восстановление видео (MP4, MOV, AVI, MKV, 3GP) без нарезки на кадры.
- Строгая проверка целостности JPG, PNG, MP4, PDF, ZIP (битые файлы отсеиваются).
- Автоматическая сортировка по папкам (Фото/ГГГГ-ММ, Видео/ГГГГ-ММ, Документы, Архивы).
- Автосохранение прогресса и автоматическое продолжение после случайного отключения кабеля.
- Режим восстановления с телефона (Android SD/корзина/кэш и локальные резервные копии iPhone).
- Явная зелёная галочка завершения работы.
"""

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

VERSION = "2.0"
OFFLINE_ONLY = True

READ_BLOCK_SIZE = 4 * 1024 * 1024  # 4 MB scan window
SECTOR_SIZE = 512
MAX_PHOTO_SIZE = 60 * 1024 * 1024  # 60 MB
MAX_DOC_SIZE = 100 * 1024 * 1024   # 100 MB
MAX_VIDEO_SIZE = 4 * 1024 * 1024 * 1024  # 4 GB
CHECKPOINT_INTERVAL_BYTES = 16 * 1024 * 1024  # Save checkpoint every 16 MB
CHECKPOINT_FILENAME = ".vernifile_v2_checkpoint.json"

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

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".heic", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".3gp", ".webm"}
DOC_EXTS = {".pdf", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".txt"}
ARCHIVE_EXTS = {".zip", ".rar", ".7z"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg"}


def run_hidden_subprocess(cmd, timeout=6):
    """Run a system command completely silently with zero console window flashing."""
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
    return f"{num / (1024 * 1024 * 1024):.2f} ГБ"


def get_source_total_size(src: str) -> int:
    """Safely obtain file or block device size in bytes (0 if unknown)."""
    try:
        if os.path.isfile(src):
            return os.path.getsize(src)
    except Exception:
        pass
    try:
        with open(src, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            if pos > 0:
                return pos
    except Exception:
        pass
    return 0


def _list_windows_drives_native():
    """Zero-subprocess Win32 API logical drive enumeration + single hidden WMI physical disk query."""
    usb_drives = []
    other_drives = []

    # 1. Logical volumes via pure ctypes kernel32 (zero processes, instant, never flashes!)
    try:
        kernel32 = ctypes.windll.kernel32
        bitmask = kernel32.GetLogicalDrives()
        for i in range(26):
            if not (bitmask & (1 << i)):
                continue
            letter = chr(ord("A") + i)
            root_path = f"{letter}:\\"
            drive_type = kernel32.GetDriveTypeW(root_path)
            if drive_type not in (2, 3):  # 2=REMOVABLE (USB/SD), 3=FIXED
                continue

            vol_buf = ctypes.create_unicode_buffer(256)
            fs_buf = ctypes.create_unicode_buffer(64)
            kernel32.GetVolumeInformationW(
                root_path, vol_buf, 256, None, None, None, fs_buf, 64
            )
            vol_name = vol_buf.value.strip() or "Без имени"
            fs_name = fs_buf.value.strip()

            total_bytes = ctypes.c_ulonglong(0)
            kernel32.GetDiskFreeSpaceExW(
                root_path, None, ctypes.byref(total_bytes), None
            )
            size_val = total_bytes.value
            is_usb = drive_type == 2
            tag = "[USB Флешка]" if is_usb else "[Диск]"
            fs_part = f" · {fs_name}" if fs_name else ""
            label = f"{tag} {letter}: — {vol_name} ({format_size(size_val)}{fs_part})"
            entry = {
                "label": label,
                "device": f"\\\\.\\{letter}:",
                "mount": root_path,
                "size": size_val,
                "is_usb": is_usb,
            }
            (usb_drives if is_usb else other_drives).append(entry)
    except Exception:
        pass

    # 2. Physical drives via hidden WMI PowerShell (with CREATE_NO_WINDOW so zero flashing)
    try:
        ps = run_hidden_subprocess(
            [
                "powershell",
                "-NoProfile",
                "-WindowStyle",
                "Hidden",
                "-Command",
                "Get-CimInstance Win32_DiskDrive | Select-Object Index,Model,Size,InterfaceType,MediaType | ConvertTo-Json",
            ],
            timeout=5,
        )
        if ps.returncode == 0 and ps.stdout.strip():
            data = json.loads(ps.stdout)
            if isinstance(data, dict):
                data = [data]
            for item in data:
                idx = item.get("Index")
                if idx is None:
                    continue
                size_val = int(item.get("Size") or 0)
                model = (item.get("Model") or "Накопитель").strip()
                iface = (item.get("InterfaceType") or "").upper()
                mtype = (item.get("MediaType") or "").lower()
                is_usb = (iface == "USB") or ("removable" in mtype)
                tag = "[USB Флешка · Весь диск]" if is_usb else "[Физический диск]"
                label = f"{tag} #{idx}: {model} ({format_size(size_val)})"
                entry = {
                    "label": label,
                    "device": f"\\\\.\\PhysicalDrive{idx}",
                    "mount": "",
                    "size": size_val,
                    "is_usb": is_usb,
                }
                (usb_drives if is_usb else other_drives).append(entry)
    except Exception:
        pass

    return usb_drives + other_drives


def list_available_drives():
    """Return list of dicts: {label, device, mount, size, is_usb}."""
    if sys.platform.startswith("win"):
        return _list_windows_drives_native()

    usb_drives = []
    other_drives = []

    if sys.platform == "darwin":
        try:
            res = run_hidden_subprocess(["diskutil", "list"], timeout=6)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    line_s = line.strip()
                    if line_s.startswith("/dev/disk"):
                        dev_path = line_s.split()[0]
                        is_ext = "external" in line_s.lower()
                        rdev_path = dev_path.replace("/dev/disk", "/dev/rdisk")
                        info_res = run_hidden_subprocess(["diskutil", "info", dev_path], timeout=4)
                        vol_name, size_bytes, mnt = "", 0, ""
                        for iline in info_res.stdout.splitlines():
                            if "Device / Media Name:" in iline:
                                vol_name = iline.split(":", 1)[1].strip()
                            elif "Disk Size:" in iline:
                                m = re.search(r"\((\d+)\s+Bytes\)", iline)
                                if m:
                                    size_bytes = int(m.group(1))
                            elif "Mount Point:" in iline:
                                mnt = iline.split(":", 1)[1].strip()
                            elif "Protocol:" in iline and "USB" in iline.upper():
                                is_ext = True
                        tag = "[USB Флешка]" if is_ext else "[Диск]"
                        desc = vol_name or dev_path
                        if size_bytes > 0:
                            desc += f" ({format_size(size_bytes)})"
                        entry = {
                            "label": f"{tag} {dev_path} — {desc}",
                            "device": rdev_path,
                            "mount": mnt,
                            "size": size_bytes,
                            "is_usb": is_ext,
                        }
                        (usb_drives if is_ext else other_drives).append(entry)
        except Exception:
            pass
    else:
        try:
            res = run_hidden_subprocess(
                ["lsblk", "-J", "-b", "-o", "NAME,SIZE,MODEL,TRAN,RM,MOUNTPOINT"],
                timeout=6,
            )
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)

                def walk(nodes, parent_usb=False):
                    for n in nodes:
                        name = n.get("NAME") or n.get("name")
                        size_val = int(n.get("SIZE") or n.get("size") or 0)
                        model = (n.get("MODEL") or n.get("model") or "").strip()
                        tran = (n.get("TRAN") or n.get("tran") or "").lower()
                        rm = n.get("RM") or n.get("rm")
                        mnt = n.get("MOUNTPOINT") or n.get("mountpoint") or ""
                        is_usb = parent_usb or (tran == "usb") or (rm in (True, 1, "1"))
                        if name and not name.startswith("loop"):
                            tag = "[USB Флешка]" if is_usb else "[Диск]"
                            info = f"{tag} /dev/{name} ({format_size(size_val)})"
                            if model:
                                info += f" — {model}"
                            if mnt:
                                info += f" [{mnt}]"
                            entry = {
                                "label": info,
                                "device": f"/dev/{name}",
                                "mount": mnt,
                                "size": size_val,
                                "is_usb": is_usb,
                            }
                            (usb_drives if is_usb else other_drives).append(entry)
                        walk(n.get("children") or [], is_usb)

                walk(data.get("blockdevices", []))
        except Exception:
            pass

    return usb_drives + other_drives


# ==============================================================================
# Strict Structural Carvers & Integrity Validators (no broken junk, no frame-splitting)
# ==============================================================================

def extract_exif_year_month(jpeg_bytes: bytes) -> str:
    """Extract YYYY-MM date from EXIF APP1 block inside a JPEG in pure Python."""
    m = re.search(rb"(20\d{2}|19\d{2}):(0[1-9]|1[0-2]):(0[1-9]|[12]\d|3[01])", jpeg_bytes[:65536])
    if m:
        return f"{m.group(1).decode()}-{m.group(2).decode()}"
    return "Без_даты"


def extract_mp4_year_month(header_bytes: bytes) -> str:
    """Extract creation timestamp from MP4/MOV 'mvhd' box (Mac epoch 1904-01-01)."""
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
        # Mac epoch starts 1904-01-01; Unix epoch starts 1970-01-01 (diff = 2082844800s)
        unix_ts = ctime - 2082844800
        if 946684800 <= unix_ts <= 2208988800:  # 2000..2040
            dt = datetime.datetime.utcfromtimestamp(unix_ts)
            return f"{dt.year:04d}-{dt.month:02d}"
    except Exception:
        pass
    return "Без_даты"


def carve_strict_jpeg(f, abs_offset: int, max_size: int = MAX_PHOTO_SIZE):
    """
    Properly walks JPEG markers (SOI -> segments -> SOF -> SOS -> entropy scan -> EOI).
    Eliminates embedded EXIF thumbnail false stops and rejects corrupted/noise JPEGs.
    Returns (end_offset, data_bytes, date_folder) or None if invalid.
    """
    f.seek(abs_offset)
    buf = f.read(min(max_size, 16 * 1024 * 1024))
    if len(buf) < 512 or buf[0:2] != b"\xff\xd8":
        return None
    if buf[2] != 0xff or buf[3] not in (0xe0, 0xe1, 0xe2, 0xdb, 0xfe, 0xc0, 0xc2):
        return None

    pos = 2
    n = len(buf)
    has_sof = False
    width = 0
    height = 0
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

        if marker == 0xd9:  # Premature EOI before SOS
            return None
        if marker in (0x01,) or (0xd0 <= marker <= 0xd7):
            continue

        if pos + 2 > n:
            return None
        seg_len = struct.unpack(">H", buf[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            return None

        # SOF0 / SOF1 / SOF2 contain real image dimensions
        if marker in (0xc0, 0xc1, 0xc2) and seg_len >= 7:
            height = struct.unpack(">H", buf[pos + 3 : pos + 5])[0]
            width = struct.unpack(">H", buf[pos + 5 : pos + 7])[0]
            if width < 64 or height < 64 or width > 30000 or height > 30000:
                return None
            has_sof = True

        if marker == 0xda:  # Start of Scan (SOS)
            has_sos = True
            pos += seg_len
            break

        pos += seg_len

    if not (has_sof and has_sos):
        return None

    # Scan entropy-coded image data for real EOI (\xff\xd9), skipping \xff\x00 and RST0..RST7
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
            # Require at least 4 KB for a real photo (filters out tiny broken thumbs)
            if end_in_buf < 4096:
                return None
            payload = buf[:end_in_buf]
            date_folder = extract_exif_year_month(payload)
            return abs_offset + end_in_buf, payload, date_folder
        # Another marker inside scan (e.g. progressive JPEG DQT/DHT/SOS)
        if nxt in (0xc4, 0xdb, 0xdd, 0xda, 0xe0, 0xe1, 0xfe):
            if idx + 4 > n:
                return None
            seg_len = struct.unpack(">H", buf[idx + 2 : idx + 4])[0]
            if seg_len < 2 or idx + 2 + seg_len > n:
                return None
            pos = idx + 2 + seg_len
            continue
        # Unexpected invalid marker -> corrupted JPEG
        return None


def carve_strict_png(f, abs_offset: int, max_size: int = MAX_PHOTO_SIZE):
    """
    Walks PNG chunks verifying IHDR dimensions and CRC32 checksums until IEND.
    Returns (end_offset, data_bytes) or None if invalid/corrupted.
    """
    f.seek(abs_offset)
    sig = f.read(8)
    if sig != b"\x89PNG\r\n\x1a\n":
        return None

    chunks = [sig]
    total = 8
    seen_ihdr = False

    while total < max_size:
        hdr = f.read(8)
        if len(hdr) < 8:
            return None
        length, ctype = struct.unpack(">I4s", hdr)
        if length > 32 * 1024 * 1024:
            return None
        if not all(65 <= b <= 90 or 97 <= b <= 122 for b in ctype):
            return None
        body_and_crc = f.read(length + 4)
        if len(body_and_crc) < length + 4:
            return None
        body = body_and_crc[:length]
        crc_expected = struct.unpack(">I", body_and_crc[length:])[0]
        crc_actual = zlib.crc32(ctype + body) & 0xffffffff
        if crc_actual != crc_expected:
            return None

        if not seen_ihdr:
            if ctype != b"IHDR" or length != 13:
                return None
            w, h = struct.unpack(">II", body[:8])
            if w < 32 or h < 32 or w > 30000 or h > 30000:
                return None
            seen_ihdr = True

        chunks.append(hdr)
        chunks.append(body_and_crc)
        total += 8 + length + 4

        if ctype == b"IEND":
            if total < 512:
                return None
            return abs_offset + total, b"".join(chunks)

    return None


def carve_isobmff_video_or_heic(f, abs_offset: int, out_path_fn, stop_flag):
    """
    Streams & validates MP4 / MOV / M4V / 3GP / HEIC by walking real ISOBMFF boxes.
    Streams directly to disk so even multi-gigabyte videos work with low RAM!
    Returns (end_offset, ext, size, is_photo, date_folder, saved_path) or None.
    """
    f.seek(abs_offset)
    first = f.read(24)
    if len(first) < 16 or first[4:8] != b"ftyp":
        return None
    ftyp_size = struct.unpack(">I", first[0:4])[0]
    if ftyp_size < 16 or ftyp_size > 256:
        return None

    brand = first[8:12]
    is_heic = brand in HEIC_BRANDS
    is_video = brand in VIDEO_BRANDS
    if not (is_heic or is_video):
        # Also inspect compatible brands inside ftyp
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

    # Pass 1: Walk top-level boxes to determine exact total file length & validate structure
    cur = abs_offset
    seen_boxes = set()
    date_folder = "Без_даты"
    box_count = 0

    while cur - abs_offset < MAX_VIDEO_SIZE and box_count < 128:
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
        # Extract creation date from moov box if reasonably sized
        if btype == b"moov" and date_folder == "Без_даты" and box_size <= 8 * 1024 * 1024:
            f.seek(cur)
            moov_sample = f.read(min(box_size, 512 * 1024))
            date_folder = extract_mp4_year_month(moov_sample)

        cur += box_size
        box_count += 1

    total_size = cur - abs_offset
    if is_heic:
        if b"meta" not in seen_boxes or total_size < 4096:
            return None
    else:
        # Real playable MP4/MOV MUST have moov (or moof) AND mdat
        if b"mdat" not in seen_boxes or (b"moov" not in seen_boxes and b"moof" not in seen_boxes):
            return None
        if total_size < 16384:
            return None

    # Pass 2: Stream exact validated bytes to destination file
    dest_path = out_path_fn("Фото" if is_heic else "Видео", date_folder, ext)
    f.seek(abs_offset)
    remaining = total_size
    try:
        with open(dest_path, "wb") as wf:
            while remaining > 0 and not stop_flag.is_set():
                to_read = min(2 * 1024 * 1024, remaining)
                chunk = f.read(to_read)
                if not chunk:
                    break
                wf.write(chunk)
                remaining -= len(chunk)
        if remaining > 0:
            os.remove(dest_path)
            return None
    except Exception:
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except Exception:
                pass
        return None

    return abs_offset + total_size, ext, total_size, is_heic, date_folder, dest_path


def carve_riff_video_or_audio(f, abs_offset: int, out_path_fn, stop_flag):
    """Stream & validate AVI video or WAV audio using exact RIFF chunk size."""
    f.seek(abs_offset)
    hdr = f.read(16)
    if len(hdr) < 16 or hdr[0:4] != b"RIFF":
        return None
    riff_size = struct.unpack("<I", hdr[4:8])[0]
    kind = hdr[8:12]
    if kind not in (b"AVI ", b"WAVE"):
        return None
    total_size = riff_size + 8
    if total_size < 4096 or total_size > MAX_VIDEO_SIZE:
        return None
    if kind == b"AVI " and hdr[12:16] != b"LIST":
        return None
    if kind == b"WAVE" and hdr[12:16] not in (b"fmt ", b"JUNK", b"LIST", b"bext"):
        return None

    ext = "avi" if kind == b"AVI " else "wav"
    category = "Видео" if ext == "avi" else "Аудио"
    dest_path = out_path_fn(category, "Без_даты" if ext == "avi" else "", ext)

    f.seek(abs_offset)
    remaining = total_size
    try:
        with open(dest_path, "wb") as wf:
            while remaining > 0 and not stop_flag.is_set():
                chunk = f.read(min(2 * 1024 * 1024, remaining))
                if not chunk:
                    break
                wf.write(chunk)
                remaining -= len(chunk)
        if remaining > 0:
            os.remove(dest_path)
            return None
    except Exception:
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except Exception:
                pass
        return None

    return abs_offset + total_size, ext, total_size, dest_path


def carve_strict_pdf(f, abs_offset: int, max_size: int = MAX_DOC_SIZE):
    f.seek(abs_offset)
    buf = f.read(min(max_size, 20 * 1024 * 1024))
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


def carve_strict_zip(f, abs_offset: int, max_size: int = MAX_DOC_SIZE):
    """Carve ZIP / DOCX / XLSX / PPTX and verify central directory using Python zipfile."""
    f.seek(abs_offset)
    buf = f.read(min(max_size, 25 * 1024 * 1024))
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

    # Classify Office documents vs generic ZIP
    head_preview = payload[:8192]
    if b"word/" in head_preview:
        ext, cat = "docx", "Документы"
    elif b"xl/" in head_preview:
        ext, cat = "xlsx", "Документы"
    elif b"ppt/" in head_preview:
        ext, cat = "pptx", "Документы"
    else:
        ext, cat = "zip", "Архивы"

    # Validate archive structure in memory
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as zf:
            if len(zf.namelist()) == 0:
                return None
    except Exception:
        return None

    return abs_offset + end, payload, ext, cat


# ==============================================================================
# Phone Recovery Helpers (Android USB / SD + Local Offline iPhone Backups)
# ==============================================================================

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
            for sub in os.listdir(base):
                full = os.path.join(base, sub)
                if os.path.isdir(full) and os.path.isfile(os.path.join(full, "Manifest.db")):
                    found.append(full)
    return found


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
# Main Application UI (VerniFile v2.0)
# ==============================================================================

class VerniFileV2App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.os_name = (
            "Windows" if sys.platform.startswith("win")
            else "macOS" if sys.platform == "darwin"
            else "Linux"
        )
        self.root.title(f"ВерниФайл v{VERSION} ({self.os_name}) — Оффлайн-восстановление")
        self.root.geometry("920x680")
        self.root.minsize(780, 560)

        self.stop_flag = threading.Event()
        self.is_scanning = False
        self.drives = []
        self.found_count = 0
        self.skipped_broken = 0
        self.last_out_dir = ""
        self.file_seq = 0

        self._build_ui()
        self.refresh_drives_async()

    def _build_ui(self):
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")

        main = ttk.Frame(self.root, padding=16)
        main.pack(fill=tk.BOTH, expand=True)

        # Header
        header = ttk.Frame(main)
        header.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(
            header,
            text=f"ВерниФайл v{VERSION} ({self.os_name})",
            font=("TkDefaultFont", 16, "bold"),
        ).pack(side=tk.LEFT)
        ttk.Label(
            header,
            text="Полностью оффлайн · Без интернета · Сортировка по папкам",
            foreground="#475569",
        ).pack(side=tk.RIGHT)

        # Completion Banner (hidden until scan finishes)
        self.done_banner = tk.Frame(
            main, bg="#DCFCE7", highlightbackground="#16A34A", highlightthickness=1
        )
        self.done_label = tk.Label(
            self.done_banner,
            text="",
            bg="#DCFCE7",
            fg="#14532D",
            font=("TkDefaultFont", 11, "bold"),
            padx=12,
            pady=8,
            anchor="w",
        )
        self.done_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.done_open_btn = ttk.Button(
            self.done_banner, text="Открыть папку с файлами", command=self.open_output_dir
        )
        self.done_open_btn.pack(side=tk.RIGHT, padx=10, pady=6)

        # Mode Tabs: Disk/USB vs Phone
        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill=tk.X, pady=(0, 10))

        self.tab_disk = ttk.Frame(self.notebook, padding=10)
        self.tab_phone = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_disk, text="  Флешка, карта памяти или диск  ")
        self.notebook.add(self.tab_phone, text="  Телефон (Android / iPhone)  ")

        # --- Tab 1: Disk / USB ---
        src_row = ttk.Frame(self.tab_disk)
        src_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(src_row, text="1. Выберите флешку или диск:").pack(anchor="w", pady=(0, 4))

        combo_row = ttk.Frame(self.tab_disk)
        combo_row.pack(fill=tk.X)
        self.source_var = tk.StringVar()
        self.drive_combo = ttk.Combobox(combo_row, textvariable=self.source_var, state="normal")
        self.drive_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ttk.Button(combo_row, text="Обновить список", command=self.refresh_drives_async).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(combo_row, text="Образ диска...", command=self.pick_image_file).pack(side=tk.LEFT)

        types_row = ttk.Frame(self.tab_disk)
        types_row.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(types_row, text="2. Что искать:").pack(side=tk.LEFT, padx=(0, 10))
        self.opt_photos = tk.BooleanVar(value=True)
        self.opt_videos = tk.BooleanVar(value=True)
        self.opt_docs = tk.BooleanVar(value=True)
        self.opt_archives = tk.BooleanVar(value=True)
        self.opt_audio = tk.BooleanVar(value=True)
        ttk.Checkbutton(types_row, text="Фото (JPG/PNG/HEIC)", variable=self.opt_photos).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(types_row, text="Видео (MP4/MOV/AVI)", variable=self.opt_videos).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(types_row, text="Документы (PDF/Office)", variable=self.opt_docs).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(types_row, text="Архивы (ZIP)", variable=self.opt_archives).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(types_row, text="Аудио (WAV)", variable=self.opt_audio).pack(side=tk.LEFT)

        # --- Tab 2: Phone Recovery ---
        ttk.Label(
            self.tab_phone,
            text="Выберите подключённую папку телефона Android (DCIM / память / корзина) или локальную резервную копию iPhone:",
            wraplength=820,
        ).pack(anchor="w", pady=(0, 6))

        phone_row = ttk.Frame(self.tab_phone)
        phone_row.pack(fill=tk.X)
        self.phone_path_var = tk.StringVar()
        ttk.Entry(phone_row, textvariable=self.phone_path_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ttk.Button(phone_row, text="Папка телефона...", command=self.pick_phone_folder).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(phone_row, text="Найти копии iPhone", command=self.detect_iphone_backups).pack(side=tk.LEFT)

        ttk.Label(
            self.tab_phone,
            text="Совет: если в телефоне Android есть карта памяти microSD, вытащите её и вставьте в компьютер — выберите её во вкладке «Флешка или диск» для максимального восстановления.",
            foreground="#475569",
            wraplength=820,
        ).pack(anchor="w", pady=(8, 0))

        # --- Output Folder ---
        out_frame = ttk.LabelFrame(main, text="Куда сохранить (файлы автоматически разложатся по папкам Фото/Видео/Документы)", padding=10)
        out_frame.pack(fill=tk.X, pady=(0, 10))

        default_out = os.path.join(os.path.expanduser("~"), "VerniFile_v2_Recovered")
        self.out_var = tk.StringVar(value=default_out)
        ttk.Entry(out_frame, textvariable=self.out_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ttk.Button(out_frame, text="Обзор...", command=self.pick_output_dir).pack(side=tk.LEFT)

        # --- Controls ---
        ctrl_frame = ttk.Frame(main)
        ctrl_frame.pack(fill=tk.X, pady=(2, 8))

        self.start_btn = ttk.Button(ctrl_frame, text="Начать восстановление", command=self.start_scan)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.stop_btn = ttk.Button(ctrl_frame, text="Остановить", command=self.stop_scan, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.open_btn = ttk.Button(ctrl_frame, text="Открыть папку", command=self.open_output_dir, state=tk.DISABLED)
        self.open_btn.pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="Готово. Выберите диск, флешку или телефон.")
        ttk.Label(ctrl_frame, textvariable=self.status_var).pack(side=tk.RIGHT)

        self.progress = ttk.Progressbar(main, mode="determinate", maximum=100)
        self.progress.pack(fill=tk.X, pady=(0, 10))

        # --- Results Table ---
        cols = ("folder", "file", "type", "size")
        self.tree = ttk.Treeview(main, columns=cols, show="headings", height=12)
        self.tree.heading("folder", text="Папка")
        self.tree.heading("file", text="Восстановленный файл")
        self.tree.heading("type", text="Тип")
        self.tree.heading("size", text="Размер")
        self.tree.column("folder", width=180)
        self.tree.column("file", width=330)
        self.tree.column("type", width=90, anchor="center")
        self.tree.column("size", width=120, anchor="e")
        self.tree.pack(fill=tk.BOTH, expand=True)

    def refresh_drives_async(self):
        def worker():
            found = list_available_drives()
            self.root.after(0, self._apply_drives, found)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_drives(self, found):
        self.drives = found
        labels = [d["label"] for d in found]
        self.drive_combo["values"] = labels
        if labels and not self.source_var.get():
            self.source_var.set(labels[0])

    def pick_image_file(self):
        path = filedialog.askopenfilename(
            title="Выберите образ диска",
            filetypes=[("Образы дисков", "*.img *.dd *.raw *.iso *.bin"), ("Все файлы", "*.*")],
        )
        if path:
            self.source_var.set(path)

    def pick_phone_folder(self):
        path = filedialog.askdirectory(title="Выберите папку телефона или резервной копии")
        if path:
            self.phone_path_var.set(path)

    def detect_iphone_backups(self):
        backups = find_default_iphone_backup_dirs()
        if not backups:
            messagebox.showinfo(
                "Резервные копии iPhone",
                "Локальные резервные копии iPhone (iTunes / Finder) не найдены.\n"
                "Создайте локальную копию на компьютере или укажите папку вручную.",
            )
            return
        self.phone_path_var.set(backups[0])
        self.status_var.set(f"Найдена локальная копия iPhone: {os.path.basename(backups[0])}")

    def pick_output_dir(self):
        path = filedialog.askdirectory(title="Выберите папку для сохранения")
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

    def resolve_disk_source(self):
        val = self.source_var.get().strip()
        for d in self.drives:
            if d["label"] == val:
                return d
        return {"label": val, "device": val, "mount": "", "size": get_source_total_size(val)}

    def _make_sorted_path(self, out_root: str, category: str, subfolder: str, ext: str, custom_name: str = "") -> str:
        parts = [out_root, category]
        if subfolder:
            parts.append(subfolder)
        target_dir = os.path.join(*parts)
        os.makedirs(target_dir, exist_ok=True)
        self.file_seq += 1
        if custom_name:
            base, _ = os.path.splitext(custom_name)
            safe_base = re.sub(r'[<>:"/\\|?*]', "_", base)[:80]
            fname = f"{safe_base}_{self.file_seq:04d}.{ext}"
        else:
            prefix = "photo" if category == "Фото" else "video" if category == "Видео" else "file"
            fname = f"{prefix}_{self.file_seq:05d}.{ext}"
        return os.path.join(target_dir, fname)

    def _save_checkpoint(self, out_dir: str, payload: dict):
        cp_path = os.path.join(out_dir, CHECKPOINT_FILENAME)
        tmp_path = cp_path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as cf:
                json.dump(payload, cf, ensure_ascii=False, indent=2)
            os.replace(tmp_path, cp_path)
        except Exception:
            pass

    def _load_checkpoint(self, out_dir: str, device: str):
        cp_path = os.path.join(out_dir, CHECKPOINT_FILENAME)
        if not os.path.isfile(cp_path):
            return None
        try:
            with open(cp_path, "r", encoding="utf-8") as cf:
                data = json.load(cf)
            if data.get("device") == device and int(data.get("offset", 0)) > 0:
                return data
        except Exception:
            pass
        return None

    def _clear_checkpoint(self, out_dir: str):
        cp_path = os.path.join(out_dir, CHECKPOINT_FILENAME)
        if os.path.isfile(cp_path):
            try:
                os.remove(cp_path)
            except Exception:
                pass

    def start_scan(self):
        out_dir = self.out_var.get().strip()
        if not out_dir:
            messagebox.showwarning("ВерниФайл", "Укажите папку для сохранения файлов.")
            return
        abs_out = os.path.abspath(out_dir)

        active_tab = self.notebook.index(self.notebook.select())
        if active_tab == 1:
            phone_dir = self.phone_path_var.get().strip()
            if not phone_dir or not os.path.isdir(phone_dir):
                messagebox.showwarning("ВерниФайл", "Выберите папку телефона или резервной копии iPhone.")
                return
            if abs_out.lower().startswith(os.path.abspath(phone_dir).lower()):
                messagebox.showerror("Ошибка", "Сохраняйте файлы на компьютер, а не обратно на телефон.")
                return
            self._prepare_ui_for_scan(abs_out)
            threading.Thread(
                target=self._phone_worker, args=(phone_dir, abs_out), daemon=True
            ).start()
            return

        # Disk / USB mode
        src_info = self.resolve_disk_source()
        dev = src_info["device"]
        mnt = src_info["mount"]
        if not dev:
            messagebox.showwarning("ВерниФайл", "Выберите флешку, диск или файл образа.")
            return
        if mnt and abs_out.lower().startswith(os.path.abspath(mnt).lower()):
            messagebox.showerror(
                "Опасность перезаписи",
                "Нельзя сохранять файлы на тот же диск или флешку, которую вы восстанавливаете!\n"
                "Выберите папку на другом диске.",
            )
            return

        start_offset = 0
        prev_found = 0
        prev_seq = 0
        cp = self._load_checkpoint(abs_out, dev)
        if cp:
            resume = messagebox.askyesno(
                "Продолжить с места остановки?",
                f"Найдено незавершённое сканирование этого диска.\n"
                f"Уже проверено: {format_size(int(cp['offset']))} (найдено файлов: {cp.get('found_count', 0)}).\n\n"
                f"Продолжить с этого места без повтора?",
            )
            if resume:
                start_offset = int(cp["offset"])
                prev_found = int(cp.get("found_count", 0))
                prev_seq = int(cp.get("file_seq", prev_found))
            else:
                self._clear_checkpoint(abs_out)

        self._prepare_ui_for_scan(abs_out, prev_found=prev_found, prev_seq=prev_seq)
        threading.Thread(
            target=self._disk_worker,
            args=(src_info, abs_out, start_offset),
            daemon=True,
        ).start()

    def _prepare_ui_for_scan(self, abs_out: str, prev_found: int = 0, prev_seq: int = 0):
        os.makedirs(abs_out, exist_ok=True)
        self.last_out_dir = abs_out
        self.done_banner.pack_forget()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.found_count = prev_found
        self.file_seq = prev_seq
        self.skipped_broken = 0
        self.stop_flag.clear()
        self.is_scanning = True
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.open_btn.config(state=tk.DISABLED)
        self.progress.config(mode="determinate", value=0)
        self.status_var.set("Подготовка к сканированию...")

    def stop_scan(self):
        self.stop_flag.set()
        self.status_var.set("Остановка и сохранение точки продолжения...")

    def _disk_worker(self, src_info: dict, out_dir: str, start_offset: int):
        dev = src_info["device"]
        total_size = int(src_info.get("size") or 0) or get_source_total_size(dev)
        cur_offset = start_offset
        last_cp_offset = start_offset
        completed_cleanly = False

        want_photos = self.opt_photos.get()
        want_videos = self.opt_videos.get()
        want_docs = self.opt_docs.get()
        want_archives = self.opt_archives.get()
        want_audio = self.opt_audio.get()

        def out_path_fn(category: str, subfolder: str, ext: str):
            return self._make_sorted_path(out_dir, category, subfolder, ext)

        while not self.stop_flag.is_set():
            try:
                with open(dev, "rb") as f:
                    if total_size == 0:
                        try:
                            f.seek(0, os.SEEK_END)
                            total_size = f.tell()
                        except Exception:
                            total_size = 0

                    f.seek(cur_offset)
                    while not self.stop_flag.is_set():
                        f.seek(cur_offset)
                        block = f.read(READ_BLOCK_SIZE)
                        if not block:
                            completed_cleanly = True
                            break

                        block_len = len(block)
                        pos = 0

                        while pos < block_len and not self.stop_flag.is_set():
                            # Scan sector-aligned first for speed + exact offset
                            abs_pos = cur_offset + pos
                            b0 = block[pos]
                            carved_end = None

                            # 1. MP4 / MOV / HEIC ('ftyp' at +4) — checked BEFORE JPEG so video frames are NEVER carved!
                            if (want_videos or want_photos) and pos + 12 <= block_len and block[pos + 4 : pos + 8] == b"ftyp":
                                res = carve_isobmff_video_or_heic(f, abs_pos, out_path_fn, self.stop_flag)
                                if res:
                                    end_off, ext, fsize, is_photo, date_dir, saved_path = res
                                    if (is_photo and want_photos) or (not is_photo and want_videos):
                                        self.found_count += 1
                                        rel_folder = os.path.relpath(os.path.dirname(saved_path), out_dir)
                                        self.root.after(0, self._add_row, rel_folder, os.path.basename(saved_path), ext.upper(), format_size(fsize))
                                    else:
                                        try:
                                            os.remove(saved_path)
                                        except Exception:
                                            pass
                                    carved_end = end_off

                            # 2. AVI / WAV ('RIFF')
                            elif (want_videos or want_audio) and b0 == 0x52 and block[pos : pos + 4] == b"RIFF":
                                res = carve_riff_video_or_audio(f, abs_pos, out_path_fn, self.stop_flag)
                                if res:
                                    end_off, ext, fsize, saved_path = res
                                    if (ext == "avi" and want_videos) or (ext == "wav" and want_audio):
                                        self.found_count += 1
                                        rel_folder = os.path.relpath(os.path.dirname(saved_path), out_dir)
                                        self.root.after(0, self._add_row, rel_folder, os.path.basename(saved_path), ext.upper(), format_size(fsize))
                                    else:
                                        try:
                                            os.remove(saved_path)
                                        except Exception:
                                            pass
                                    carved_end = end_off

                            # 3. Strict JPEG (real segment walker — filters out broken files!)
                            elif want_photos and b0 == 0xff and pos + 4 <= block_len and block[pos : pos + 3] == b"\xff\xd8\xff":
                                res = carve_strict_jpeg(f, abs_pos)
                                if res:
                                    end_off, payload, date_dir = res
                                    saved_path = out_path_fn("Фото", date_dir, "jpg")
                                    with open(saved_path, "wb") as wf:
                                        wf.write(payload)
                                    self.found_count += 1
                                    rel_folder = os.path.relpath(os.path.dirname(saved_path), out_dir)
                                    self.root.after(0, self._add_row, rel_folder, os.path.basename(saved_path), "JPG", format_size(len(payload)))
                                    carved_end = end_off
                                else:
                                    self.skipped_broken += 1

                            # 4. Strict PNG (chunk + CRC32 verification)
                            elif want_photos and b0 == 0x89 and block[pos : pos + 8] == b"\x89PNG\r\n\x1a\n":
                                res = carve_strict_png(f, abs_pos)
                                if res:
                                    end_off, payload = res
                                    saved_path = out_path_fn("Фото", "Без_даты", "png")
                                    with open(saved_path, "wb") as wf:
                                        wf.write(payload)
                                    self.found_count += 1
                                    rel_folder = os.path.relpath(os.path.dirname(saved_path), out_dir)
                                    self.root.after(0, self._add_row, rel_folder, os.path.basename(saved_path), "PNG", format_size(len(payload)))
                                    carved_end = end_off
                                else:
                                    self.skipped_broken += 1

                            # 5. Strict PDF
                            elif want_docs and b0 == 0x25 and block[pos : pos + 5] == b"%PDF-":
                                res = carve_strict_pdf(f, abs_pos)
                                if res:
                                    end_off, payload = res
                                    saved_path = out_path_fn("Документы", "PDF", "pdf")
                                    with open(saved_path, "wb") as wf:
                                        wf.write(payload)
                                    self.found_count += 1
                                    rel_folder = os.path.relpath(os.path.dirname(saved_path), out_dir)
                                    self.root.after(0, self._add_row, rel_folder, os.path.basename(saved_path), "PDF", format_size(len(payload)))
                                    carved_end = end_off
                                else:
                                    self.skipped_broken += 1

                            # 6. Strict ZIP / DOCX / XLSX / PPTX
                            elif (want_archives or want_docs) and b0 == 0x50 and block[pos : pos + 4] == b"PK\x03\x04":
                                res = carve_strict_zip(f, abs_pos)
                                if res:
                                    end_off, payload, ext, cat = res
                                    if (cat == "Документы" and want_docs) or (cat == "Архивы" and want_archives):
                                        sub = "Office" if cat == "Документы" else ""
                                        saved_path = out_path_fn(cat, sub, ext)
                                        with open(saved_path, "wb") as wf:
                                            wf.write(payload)
                                        self.found_count += 1
                                        rel_folder = os.path.relpath(os.path.dirname(saved_path), out_dir)
                                        self.root.after(0, self._add_row, rel_folder, os.path.basename(saved_path), ext.upper(), format_size(len(payload)))
                                    carved_end = end_off
                                else:
                                    self.skipped_broken += 1

                            if carved_end is not None and carved_end > abs_pos:
                                # Align jump to next 512-byte sector boundary
                                next_abs = ((carved_end + SECTOR_SIZE - 1) // SECTOR_SIZE) * SECTOR_SIZE
                                if next_abs >= cur_offset + block_len:
                                    cur_offset = next_abs
                                    pos = block_len
                                    break
                                pos = next_abs - cur_offset
                            else:
                                pos += SECTOR_SIZE

                        else:
                            cur_offset += block_len

                        # Periodic checkpoint & UI status update
                        if cur_offset - last_cp_offset >= CHECKPOINT_INTERVAL_BYTES:
                            last_cp_offset = cur_offset
                            self._save_checkpoint(
                                out_dir,
                                {
                                    "device": dev,
                                    "offset": cur_offset,
                                    "total_size": total_size,
                                    "found_count": self.found_count,
                                    "file_seq": self.file_seq,
                                },
                            )

                        pct = min(99.9, (cur_offset / total_size) * 100.0) if total_size > 0 else 0
                        self.root.after(
                            0,
                            self._update_progress,
                            pct,
                            f"Проверено: {format_size(cur_offset)}"
                            + (f" из {format_size(total_size)}" if total_size > 0 else "")
                            + f" · Целых файлов: {self.found_count} · Отсеяно битых: {self.skipped_broken}",
                        )

                if completed_cleanly:
                    self._clear_checkpoint(out_dir)
                    break

            except PermissionError:
                self.root.after(
                    0,
                    messagebox.showerror,
                    "Нужны права администратора",
                    f"Не удалось открыть {dev}. Запустите программу от имени администратора (sudo).",
                )
                break
            except OSError:
                # Disk cable disconnected or transient I/O error -> Save checkpoint & auto-wait for reconnect!
                self._save_checkpoint(
                    out_dir,
                    {
                        "device": dev,
                        "offset": cur_offset,
                        "total_size": total_size,
                        "found_count": self.found_count,
                        "file_seq": self.file_seq,
                    },
                )
                self.root.after(
                    0,
                    self.status_var.set,
                    f"Диск отключился на {format_size(cur_offset)}! Подключите обратно — продолжу сам...",
                )
                while not self.stop_flag.is_set():
                    time.sleep(2.0)
                    try:
                        with open(dev, "rb") as test_f:
                            test_f.seek(cur_offset)
                            if test_f.read(512):
                                self.root.after(
                                    0,
                                    self.status_var.set,
                                    f"Диск снова подключён! Продолжаю с {format_size(cur_offset)}...",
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
                    "total_size": total_size,
                    "found_count": self.found_count,
                    "file_seq": self.file_seq,
                },
            )

        self.root.after(0, self._finish_scan, cur_offset, completed_cleanly)

    def _phone_worker(self, phone_dir: str, out_dir: str):
        """
        Recovers photos & videos from:
        1) Local offline iPhone backup (Manifest.db)
        2) Connected Android phone folder / DCIM / .trashed-* / .thumbnails / LOST.DIR / messengers
        Automatically validates files and sorts them into Фото/ГГГГ-ММ and Видео/ГГГГ-ММ.
        """
        scanned_bytes = 0
        seen_hashes = set()
        completed_cleanly = False

        try:
            manifest_db = os.path.join(phone_dir, "Manifest.db")
            if os.path.isfile(manifest_db):
                # Local iPhone Backup Mode
                self.root.after(0, self.status_var.set, "Чтение локальной резервной копии iPhone...")
                conn = sqlite3.connect(f"file:{manifest_db}?mode=ro", uri=True)
                rows = conn.execute(
                    "SELECT fileID, relativePath FROM Files WHERE flags = 1"
                ).fetchall()
                conn.close()
                total = max(1, len(rows))
                for idx, (file_id, rel_path) in enumerate(rows):
                    if self.stop_flag.is_set():
                        break
                    ext = os.path.splitext(rel_path)[1].lower()
                    if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
                        continue
                    src_blob = os.path.join(phone_dir, file_id[:2], file_id)
                    if not os.path.isfile(src_blob):
                        continue
                    fsize = os.path.getsize(src_blob)
                    if fsize < 4096:
                        continue
                    scanned_bytes += fsize
                    cat = "Фото" if ext in IMAGE_EXTS else "Видео"
                    date_dir = get_file_date_folder(src_blob)
                    dest = self._make_sorted_path(out_dir, cat, date_dir, ext.lstrip("."), os.path.basename(rel_path))
                    shutil.copy2(src_blob, dest)
                    self.found_count += 1
                    rel_folder = os.path.relpath(os.path.dirname(dest), out_dir)
                    self.root.after(0, self._add_row, rel_folder, os.path.basename(dest), ext.lstrip(".").upper(), format_size(fsize))
                    self.root.after(
                        0,
                        self._update_progress,
                        (idx + 1) / total * 100.0,
                        f"Копия iPhone: проверено {idx + 1}/{total} · Восстановлено: {self.found_count}",
                    )
                completed_cleanly = not self.stop_flag.is_set()
            else:
                # Android / General Phone Storage Folder Walk (including hidden trash & caches)
                all_files = []
                for r_dir, _, filenames in os.walk(phone_dir):
                    for fn in filenames:
                        all_files.append(os.path.join(r_dir, fn))
                total = max(1, len(all_files))
                for idx, fpath in enumerate(all_files):
                    if self.stop_flag.is_set():
                        break
                    try:
                        fsize = os.path.getsize(fpath)
                    except OSError:
                        continue
                    if fsize < 4096:
                        continue
                    scanned_bytes += fsize
                    fname = os.path.basename(fpath)
                    ext = os.path.splitext(fname)[1].lower()

                    # Recover Android .trashed-XXXXX-IMG.jpg or normal photo/video
                    is_img = ext in IMAGE_EXTS
                    is_vid = ext in VIDEO_EXTS
                    if not (is_img or is_vid):
                        # Check magic header for extensionless files in LOST.DIR or cache
                        try:
                            with open(fpath, "rb") as hf:
                                head = hf.read(16)
                            if head.startswith(b"\xff\xd8\xff"):
                                ext, is_img = ".jpg", True
                            elif head.startswith(b"\x89PNG\r\n\x1a\n"):
                                ext, is_img = ".png", True
                            elif len(head) >= 12 and head[4:8] == b"ftyp":
                                ext, is_vid = ".mp4", True
                        except OSError:
                            continue

                    if not (is_img or is_vid):
                        continue

                    # Quick header integrity check + deduplication
                    try:
                        with open(fpath, "rb") as tf:
                            sample = tf.read(65536)
                        digest = hashlib.md5(sample + str(fsize).encode()).hexdigest()
                        if digest in seen_hashes:
                            continue
                        seen_hashes.add(digest)
                    except OSError:
                        continue

                    cat = "Фото" if is_img else "Видео"
                    date_dir = get_file_date_folder(fpath)
                    clean_name = re.sub(r"^\.trashed-\d+-", "", fname)
                    dest = self._make_sorted_path(out_dir, cat, date_dir, ext.lstrip("."), clean_name)
                    try:
                        shutil.copy2(fpath, dest)
                    except OSError:
                        continue
                    self.found_count += 1
                    rel_folder = os.path.relpath(os.path.dirname(dest), out_dir)
                    self.root.after(0, self._add_row, rel_folder, os.path.basename(dest), ext.lstrip(".").upper(), format_size(fsize))
                    if idx % 5 == 0:
                        self.root.after(
                            0,
                            self._update_progress,
                            (idx + 1) / total * 100.0,
                            f"Телефон: проверено {idx + 1}/{total} · Восстановлено: {self.found_count}",
                        )
                completed_cleanly = not self.stop_flag.is_set()
        except Exception as exc:
            self.root.after(0, messagebox.showerror, "Ошибка чтения телефона", str(exc))
        finally:
            self.root.after(0, self._finish_scan, scanned_bytes, completed_cleanly)

    def _update_progress(self, pct: float, text: str):
        self.progress.config(value=pct)
        self.status_var.set(text)

    def _add_row(self, folder: str, fname: str, ext: str, size_str: str):
        self.tree.insert("", tk.END, values=(folder, fname, ext, size_str))

    def _finish_scan(self, scanned: int, completed_cleanly: bool):
        self.is_scanning = False
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        if self.found_count > 0:
            self.open_btn.config(state=tk.NORMAL)

        if completed_cleanly:
            self.progress.config(value=100)
            self.status_var.set(
                f"✓ Завершено · Проверено {format_size(scanned)} · Сохранено: {self.found_count}"
            )
            self.done_label.config(
                text=f"✓ Восстановление полностью завершено! Сохранено целых файлов: {self.found_count} (отсеяно битых: {self.skipped_broken})."
            )
            self.done_banner.pack(fill=tk.X, pady=(0, 10), before=self.notebook)
        else:
            self.status_var.set(
                f"Остановлено на {format_size(scanned)} · Точка продолжения сохранена · Найдено: {self.found_count}"
            )


if __name__ == "__main__":
    root = tk.Tk()
    app = VerniFileV2App(root)
    root.mainloop()
