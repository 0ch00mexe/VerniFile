#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ВерниФайл (VerniFile) — Автономная кроссплатформенная утилита восстановления удалённых файлов
для Windows, macOS и Linux. Сетевые модули не используются.
"""

import os
import sys
import json
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

CHUNK_SIZE = 2 * 1024 * 1024
MAX_CARVE_SIZE = 25 * 1024 * 1024

SIGNATURES = [
    ("png", b"\x89PNG\r\n\x1a\n", b"IEND\xaeB`\x82", 8),
    ("jpg", b"\xff\xd8\xff", b"\xff\xd9", 2),
    ("gif", b"GIF89a", b"\x00;", 2),
    ("pdf", b"%PDF-", b"%%EOF", 5),
    ("zip", b"PK\x03\x04", b"PK\x05\x06", 22),
]


def format_size(num: int) -> str:
    if num < 1024:
        return f"{num} Б"
    if num < 1024 * 1024:
        return f"{num / 1024:.1f} КБ"
    if num < 1024 * 1024 * 1024:
        return f"{num / (1024 * 1024):.2f} МБ"
    return f"{num / (1024 * 1024 * 1024):.2f} ГБ"


def list_available_drives():
    usb_drives = []
    other_drives = []

    if sys.platform.startswith("win"):
        try:
            ps_phys = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_DiskDrive | Select-Object Index,Model,Size,InterfaceType,MediaType | ConvertTo-Json",
                ],
                capture_output=True,
                text=True,
                timeout=6,
            )
            if ps_phys.returncode == 0 and ps_phys.stdout.strip():
                data = json.loads(ps_phys.stdout)
                if isinstance(data, dict):
                    data = [data]
                for item in data:
                    idx = item.get("Index")
                    if idx is None:
                        continue
                    size = int(item.get("Size") or 0)
                    model = (item.get("Model") or "Накопитель").strip()
                    iface = (item.get("InterfaceType") or "").upper()
                    mtype = (item.get("MediaType") or "").lower()
                    is_usb = (iface == "USB") or ("removable" in mtype)
                    tag = "[USB Флешка]" if is_usb else "[Диск]"
                    label = f"{tag} Физический #{idx}: {model} ({format_size(size)})"
                    entry = (label, f"\\\\.\\PhysicalDrive{idx}", "")
                    (usb_drives if is_usb else other_drives).append(entry)
        except Exception:
            pass

        try:
            ps_log = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_LogicalDisk | Select-Object DeviceID,VolumeName,Size,DriveType | ConvertTo-Json",
                ],
                capture_output=True,
                text=True,
                timeout=6,
            )
            if ps_log.returncode == 0 and ps_log.stdout.strip():
                data = json.loads(ps_log.stdout)
                if isinstance(data, dict):
                    data = [data]
                for item in data:
                    dev = item.get("DeviceID", "")
                    if not dev:
                        continue
                    size = int(item.get("Size") or 0)
                    vol = (item.get("VolumeName") or "Без имени").strip()
                    is_rem = int(item.get("DriveType") or 0) == 2
                    tag = "[USB Том]" if is_rem else "[Раздел]"
                    label = f"{tag} {dev} — {vol} ({format_size(size)})"
                    entry = (label, f"\\\\.\\{dev}", f"{dev}\\")
                    (usb_drives if is_rem else other_drives).append(entry)
        except Exception:
            pass

    elif sys.platform == "darwin":
        try:
            res = subprocess.run(["diskutil", "list"], capture_output=True, text=True, timeout=6)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    line_s = line.strip()
                    if line_s.startswith("/dev/disk"):
                        dev_path = line_s.split()[0]
                        is_ext = "external" in line_s.lower()
                        rdev_path = dev_path.replace("/dev/disk", "/dev/rdisk")
                        tag = "[USB / Внешний]" if is_ext else "[Диск]"
                        info_res = subprocess.run(
                            ["diskutil", "info", dev_path],
                            capture_output=True,
                            text=True,
                            timeout=4,
                        )
                        vol_name, size_txt, mnt = "", "", ""
                        for iline in info_res.stdout.splitlines():
                            if "Device / Media Name:" in iline:
                                vol_name = iline.split(":", 1)[1].strip()
                            elif "Disk Size:" in iline:
                                size_txt = iline.split(":", 1)[1].split("(")[0].strip()
                            elif "Mount Point:" in iline:
                                mnt = iline.split(":", 1)[1].strip()
                            elif "Protocol:" in iline and "USB" in iline.upper():
                                is_ext = True
                                tag = "[USB Флешка]"
                        desc = vol_name or dev_path
                        if size_txt:
                            desc += f" ({size_txt})"
                        label = f"{tag} {dev_path} — {desc}"
                        entry = (label, rdev_path, mnt)
                        (usb_drives if is_ext else other_drives).append(entry)
        except Exception:
            pass

    else:
        try:
            res = subprocess.run(
                ["lsblk", "-J", "-b", "-o", "NAME,SIZE,MODEL,TRAN,RM,MOUNTPOINT"],
                capture_output=True,
                text=True,
                timeout=6,
            )
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)

                def walk(nodes, parent_usb=False):
                    for n in nodes:
                        name = n.get("NAME") or n.get("name")
                        size = int(n.get("SIZE") or n.get("size") or 0)
                        model = (n.get("MODEL") or n.get("model") or "").strip()
                        tran = (n.get("TRAN") or n.get("tran") or "").lower()
                        rm = n.get("RM") or n.get("rm")
                        mnt = n.get("MOUNTPOINT") or n.get("mountpoint") or ""
                        is_usb = parent_usb or (tran == "usb") or (rm in (True, 1, "1"))
                        if name and not name.startswith("loop"):
                            tag = "[USB Флешка]" if is_usb else "[Диск]"
                            info = f"{tag} /dev/{name} ({format_size(size)})"
                            if model:
                                info += f" — {model}"
                            if mnt:
                                info += f" [{mnt}]"
                            entry = (info, f"/dev/{name}", mnt)
                            (usb_drives if is_usb else other_drives).append(entry)
                        walk(n.get("children") or [], is_usb)

                walk(data.get("blockdevices", []))
        except Exception:
            pass

    return usb_drives + other_drives


class VerniFileApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        os_name = "Windows" if sys.platform.startswith("win") else "macOS" if sys.platform == "darwin" else "Linux"
        self.root.title(f"ВерниФайл ({os_name}) — Оффлайн-восстановление файлов")
        self.root.geometry("860x620")
        self.root.minsize(740, 520)

        self.stop_flag = threading.Event()
        self.is_scanning = False
        self.drives = []
        self.found_count = 0
        self.last_out_dir = ""

        self._build_ui(os_name)
        self.refresh_drives()
        self._schedule_usb_poll()

    def _build_ui(self, os_name: str):
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")

        main = ttk.Frame(self.root, padding=16)
        main.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(main)
        header.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(header, text=f"ВерниФайл ({os_name})", font=("TkDefaultFont", 16, "bold")).pack(side=tk.LEFT)
        ttk.Label(header, text="Полностью оффлайн · Без интернета", foreground="#475569").pack(side=tk.RIGHT)

        src_frame = ttk.LabelFrame(main, text="1. Выберите флешку, диск или файл образа", padding=10)
        src_frame.pack(fill=tk.X, pady=(0, 10))

        self.source_var = tk.StringVar()
        self.drive_combo = ttk.Combobox(src_frame, textvariable=self.source_var, state="normal")
        self.drive_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))

        ttk.Button(src_frame, text="Обновить флешки", command=self.refresh_drives).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(src_frame, text="Файл образа...", command=self.pick_image_file).pack(side=tk.LEFT)

        types_frame = ttk.LabelFrame(main, text="2. Какие файлы искать", padding=10)
        types_frame.pack(fill=tk.X, pady=(0, 10))
        self.type_vars = {
            "png": tk.BooleanVar(value=True),
            "jpg": tk.BooleanVar(value=True),
            "gif": tk.BooleanVar(value=True),
            "pdf": tk.BooleanVar(value=True),
            "zip": tk.BooleanVar(value=True),
        }
        labels = {
            "png": "Фото PNG",
            "jpg": "Фото JPEG",
            "gif": "Анимации GIF",
            "pdf": "Документы PDF",
            "zip": "Архивы и Office (ZIP/DOCX/XLSX)",
        }
        for key, var in self.type_vars.items():
            ttk.Checkbutton(types_frame, text=labels[key], variable=var).pack(side=tk.LEFT, padx=(0, 14))

        out_frame = ttk.LabelFrame(main, text="3. Куда сохранить (выберите другой диск)", padding=10)
        out_frame.pack(fill=tk.X, pady=(0, 10))

        default_out = os.path.join(os.path.expanduser("~"), "VerniFile_Recovered")
        self.out_var = tk.StringVar(value=default_out)
        ttk.Entry(out_frame, textvariable=self.out_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ttk.Button(out_frame, text="Обзор...", command=self.pick_output_dir).pack(side=tk.LEFT)

        ctrl_frame = ttk.Frame(main)
        ctrl_frame.pack(fill=tk.X, pady=(4, 8))

        self.start_btn = ttk.Button(ctrl_frame, text="Начать восстановление", command=self.start_scan)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.stop_btn = ttk.Button(ctrl_frame, text="Остановить", command=self.stop_scan, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.open_btn = ttk.Button(ctrl_frame, text="Открыть папку", command=self.open_output_dir, state=tk.DISABLED)
        self.open_btn.pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="Подключите флешку и выберите её в меню выше.")
        ttk.Label(ctrl_frame, textvariable=self.status_var).pack(side=tk.RIGHT)

        self.progress = ttk.Progressbar(main, mode="indeterminate")
        self.progress.pack(fill=tk.X, pady=(0, 10))

        cols = ("file", "type", "size", "offset")
        self.tree = ttk.Treeview(main, columns=cols, show="headings", height=12)
        self.tree.heading("file", text="Восстановленный файл")
        self.tree.heading("type", text="Тип")
        self.tree.heading("size", text="Размер")
        self.tree.heading("offset", text="Позиция")
        self.tree.column("file", width=340)
        self.tree.column("type", width=90, anchor="center")
        self.tree.column("size", width=120, anchor="e")
        self.tree.column("offset", width=140, anchor="e")
        self.tree.pack(fill=tk.BOTH, expand=True)

    def _schedule_usb_poll(self):
        if not self.is_scanning:
            self.refresh_drives(silent=True)
        self.root.after(3000, self._schedule_usb_poll)

    def refresh_drives(self, silent=False):
        new_drives = list_available_drives()
        labels = [label for label, _, _ in new_drives]
        old_labels = list(self.drive_combo["values"]) if self.drive_combo["values"] else []
        self.drives = new_drives
        if labels != old_labels:
            self.drive_combo["values"] = labels
            if labels and (not self.source_var.get() or not silent):
                self.source_var.set(labels[0])

    def pick_image_file(self):
        path = filedialog.askopenfilename(
            title="Выберите образ диска",
            filetypes=[("Образы дисков", "*.img *.dd *.raw *.iso *.bin"), ("Все файлы", "*.*")],
        )
        if path:
            self.source_var.set(path)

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

    def resolve_source(self):
        val = self.source_var.get().strip()
        for label, dev, mnt in self.drives:
            if label == val:
                return dev, mnt
        return val, ""

    def start_scan(self):
        src, mnt = self.resolve_source()
        out_dir = self.out_var.get().strip()
        if not src:
            messagebox.showwarning("ВерниФайл", "Выберите флешку, диск или файл образа в меню.")
            return
        if not out_dir:
            messagebox.showwarning("ВерниФайл", "Укажите папку для сохранения файлов.")
            return

        abs_out = os.path.abspath(out_dir)
        if mnt and abs_out.lower().startswith(os.path.abspath(mnt).lower()):
            messagebox.showerror(
                "Опасность перезаписи",
                "Нельзя сохранять файлы на ту же флешку или диск! Выберите папку на другом диске.",
            )
            return

        active_sigs = [s for s in SIGNATURES if self.type_vars[s[0]].get()]
        if not active_sigs:
            messagebox.showwarning("ВерниФайл", "Выберите хотя бы один тип файлов для поиска.")
            return

        os.makedirs(abs_out, exist_ok=True)
        self.last_out_dir = abs_out
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.found_count = 0
        self.stop_flag.clear()
        self.is_scanning = True
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.open_btn.config(state=tk.DISABLED)
        self.progress.start(12)
        self.status_var.set("Идёт поиск файлов...")

        threading.Thread(
            target=self._scan_worker,
            args=(src, abs_out, active_sigs),
            daemon=True,
        ).start()

    def stop_scan(self):
        self.stop_flag.set()
        self.status_var.set("Остановка...")

    def _scan_worker(self, src, out_dir, active_sigs):
        scanned = 0
        overlap = b""
        base_offset = 0
        try:
            with open(src, "rb") as f:
                while not self.stop_flag.is_set():
                    chunk = f.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    data = overlap + chunk
                    for ext, header, footer, tail_len in active_sigs:
                        idx = 0
                        while not self.stop_flag.is_set():
                            pos = data.find(header, idx)
                            if pos == -1 or pos > len(data) - 64:
                                break
                            end_pos = data.find(footer, pos + len(header), pos + MAX_CARVE_SIZE)
                            if end_pos != -1:
                                payload = data[pos : end_pos + tail_len]
                                self.found_count += 1
                                fname = f"recovered_{self.found_count:04d}.{ext}"
                                fpath = os.path.join(out_dir, fname)
                                with open(fpath, "wb") as wf:
                                    wf.write(payload)
                                abs_off = base_offset + pos
                                self.root.after(0, self._add_row, fname, ext.upper(), format_size(len(payload)), f"0x{abs_off:08X}")
                                idx = end_pos + tail_len
                            else:
                                idx = pos + len(header)
                    scanned += len(chunk)
                    keep = min(len(data), 65536)
                    base_offset += len(data) - keep
                    overlap = data[-keep:]
                    self.root.after(0, self.status_var.set, f"Проверено: {format_size(scanned)} · Найдено: {self.found_count}")
        except PermissionError:
            self.root.after(
                0,
                messagebox.showerror,
                "Нужны права администратора",
                f"Не удалось открыть {src}. Запустите программу от имени администратора (sudo).",
            )
        except Exception as exc:
            self.root.after(0, messagebox.showerror, "Ошибка чтения", str(exc))
        finally:
            self.root.after(0, self._finish_scan, scanned)

    def _add_row(self, fname, ext, size_str, offset_str):
        self.tree.insert("", tk.END, values=(fname, ext, size_str, offset_str))

    def _finish_scan(self, scanned):
        self.is_scanning = False
        self.progress.stop()
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        if self.found_count > 0:
            self.open_btn.config(state=tk.NORMAL)
        self.status_var.set(f"Готово: проверено {format_size(scanned)}, найдено файлов: {self.found_count}")


if __name__ == "__main__":
    root = tk.Tk()
    app = VerniFileApp(root)
    root.mainloop()
