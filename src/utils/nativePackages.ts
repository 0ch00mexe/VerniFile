import { buildZipBlob } from './zipBuilder';
import vernifileV2Source from '../../desktop/vernifile_v2.py?raw';
import vernifileV1Source from '../../desktop/vernifile_desktop.py?raw';

export type TargetOS = 'windows' | 'macos' | 'linux';
export type PackageVersion = 'v2' | 'v1';

export interface OsPackageSpec {
  id: TargetOS;
  name: string;
  subtitle: string;
  arch: string;
  deviceFormat: string;
  quickCommand: string;
  launcherFile: string;
  mainScriptFile: string;
  builderFile: string;
  requirements: string[];
  steps: string[];
  safetyNote: string;
}

export const V2_HIGHLIGHTS: string[] = [
  'Настоящее восстановление видео (MP4, MOV, AVI) без нарезки на отдельные кадры',
  'Проверка целостности фото и документов — битые файлы автоматически отсеиваются',
  'Сортировка по папкам: Фото/ГГГГ-ММ, Видео/ГГГГ-ММ, Документы, Архивы, Аудио',
  'Без мигания чёрного окна терминала на Windows (скрытый запуск и Win32 API)',
  'Автосохранение прогресса: если кабель диска случайно отошёл, восстановление продолжится с того же места',
  'Вкладка «Телефон»: восстановление фото и видео с Android и локальных резервных копий iPhone',
  'Явная зелёная галочка завершения работы и кнопка открытия папки с результатами',
];

export function getOsSpec(os: TargetOS, version: PackageVersion): OsPackageSpec {
  const isV2 = version === 'v2';
  const suffix = isV2 ? '_v2' : '';

  if (os === 'windows') {
    return {
      id: 'windows',
      name: 'Windows',
      subtitle: isV2
        ? 'Версия 2.0 · Без мигания терминала, видео, папки, автопродолжение'
        : 'Версия 1.0 (архив) · Базовая автономная сборка для Windows 10/11',
      arch: 'x86_64 · ARM64',
      deviceFormat: '[USB Флешка] \\\\.\\PhysicalDriveN и диски D:, E:, F:',
      quickCommand: `python vernifile${suffix}_windows.py`,
      launcherFile: `Запуск_Windows${suffix}.bat`,
      mainScriptFile: `vernifile${suffix}_windows.py`,
      builderFile: `Собрать_EXE${suffix}.bat`,
      requirements: [
        'Windows 10 или Windows 11 (интернет не нужен)',
        'Python 3.10+ (или готовый .exe из GitHub Releases / Собрать_EXE.bat)',
        'Запуск от имени администратора для доступа к флешкам и дискам',
      ],
      steps: [
        'Распакуйте архив на рабочий стол или другой диск (не на ту флешку, которую восстанавливаете).',
        `Подключите флешку, диск или телефон и нажмите правой кнопкой по Запуск_Windows${suffix}.bat → «Запуск от имени администратора».`,
        'Выберите носитель в меню, укажите папку на другом диске и нажмите «Начать восстановление».',
      ],
      safetyNote:
        'Работает строго оффлайн без сетевых библиотек. Если кабель случайно отойдёт, v2 сохранит точку остановки и продолжит с того же гигабайта.',
    };
  }

  if (os === 'macos') {
    return {
      id: 'macos',
      name: 'macOS',
      subtitle: isV2
        ? 'Версия 2.0 · Видео, папки по дате, iPhone-копии, автопродолжение'
        : 'Версия 1.0 (архив) · Базовая автономная сборка для macOS 12+',
      arch: 'ARM64 (M1–M4) · Intel x64',
      deviceFormat: '[USB Флешка] /dev/rdiskN и тома /Volumes/*',
      quickCommand: `sudo python3 vernifile${suffix}_macos.py`,
      launcherFile: `Запуск_macOS${suffix}.command`,
      mainScriptFile: `vernifile${suffix}_macos.py`,
      builderFile: `build_app_macos${suffix}.sh`,
      requirements: [
        'macOS 12 Monterey и выше (интернет не нужен)',
        'Python 3 с модулем tkinter (или готовое .app из GitHub Releases)',
        'Права администратора (sudo) для чтения /dev/rdiskN',
      ],
      steps: [
        'Распакуйте архив и подключите флешку, карту памяти или внешний диск к Mac.',
        `Откройте Запуск_macOS${suffix}.command (при первом запуске: Ctrl + клик → Открыть).`,
        'Выберите нужный диск или локальную копию iPhone и папку сохранения на Mac.',
      ],
      safetyNote:
        'Полностью оффлайн, открывает диски строго только для чтения и защищает от сохранения на тот же том.',
    };
  }

  return {
    id: 'linux',
    name: 'Linux',
    subtitle: isV2
      ? 'Версия 2.0 · Видео, сортировка по папкам, автопродолжение при обрыве'
      : 'Версия 1.0 (архив) · Базовая автономная сборка для Linux',
    arch: 'x86_64 · ARM64',
    deviceFormat: '[USB Флешка] /dev/sdX, /dev/nvmeXnY и /dev/mmcblkX',
    quickCommand: `sudo python3 vernifile${suffix}_linux.py`,
    launcherFile: `start_linux${suffix}.sh`,
    mainScriptFile: `vernifile${suffix}_linux.py`,
    builderFile: `build_bin_linux${suffix}.sh`,
    requirements: [
      'Ubuntu, Debian, Fedora, Arch и другие (интернет не нужен)',
      'Python 3 + python3-tk (sudo apt install python3-tk)',
      'Права root (sudo или pkexec) для чтения блочных устройств',
    ],
    steps: [
      'Распакуйте архив и подключите флешку или карту памяти.',
      `Запустите ./start_linux${suffix}.sh (или откройте ярлык VerniFile${suffix}.desktop).`,
      'Выберите USB-накопитель в выпадающем меню и укажите папку на другом разделе.',
    ],
    safetyNote:
      'Сетевые модули отсутствуют. Рекомендуется отмонтировать флешку (umount) перед глубоким сканированием.',
  };
}

export function getMainScriptSource(version: PackageVersion): string {
  return version === 'v2' ? vernifileV2Source : vernifileV1Source;
}

export function buildOsPackageZip(
  os: TargetOS,
  version: PackageVersion = 'v2'
): { blob: Blob; filename: string } {
  const encoder = new TextEncoder();
  const spec = getOsSpec(os, version);
  const pythonCode = getMainScriptSource(version);
  const vTag = version === 'v2' ? 'v2' : 'v1';

  if (os === 'windows') {
    const bat = `@echo off
chcp 65001 >nul
title ВерниФайл ${vTag} для Windows (Оффлайн)
pythonw --version >nul 2>&1
if %errorlevel% equ 0 (
    start "" pythonw "%~dp0${spec.mainScriptFile}"
    exit /b 0
)
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [!] Python 3 не найден. Установите Python 3 или скачайте готовый .exe в разделе Releases на GitHub.
    pause
    exit /b 1
)
python "%~dp0${spec.mainScriptFile}"
`;
    const buildExe = `@echo off
chcp 65001 >nul
title Сборка автономного EXE ВерниФайл ${vTag}
python -m pip show pyinstaller >nul 2>&1
if %errorlevel% neq 0 (
    echo Установите PyInstaller: pip install pyinstaller
    pause
    exit /b 1
)
python -m PyInstaller --noconfirm --onefile --windowed --name "VerniFile_${vTag}_Windows" "%~dp0${spec.mainScriptFile}"
echo Готово! Файл находится в папке dist\\VerniFile_${vTag}_Windows.exe
pause
`;
    const readme = `ВерниФайл ${vTag} для Windows — Оффлайн-восстановление файлов\r\n========================================================\r\n\r\n1. Работает полностью без интернета.\r\n2. Нажмите правой кнопкой по ${spec.launcherFile} -> Запуск от имени администратора.\r\n3. Выберите флешку, диск или телефон и папку для сохранения на другом диске.\r\n4. Найденные файлы автоматически раскладываются по папкам Фото, Видео, Документы и Архивы.\r\n`;

    const blob = buildZipBlob([
      { name: spec.mainScriptFile, data: encoder.encode(pythonCode) },
      { name: spec.launcherFile, data: encoder.encode(bat) },
      { name: spec.builderFile, data: encoder.encode(buildExe) },
      { name: `README_Windows_${vTag}.txt`, data: encoder.encode(readme) },
    ]);
    return { blob, filename: `VerniFile_${vTag}_Windows_Offline.zip` };
  }

  if (os === 'macos') {
    const commandScript = `#!/bin/bash
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 не найден. Установите его через python.org или brew install python-tk"
  read -p "Нажмите Enter..."
  exit 1
fi
sudo python3 "./${spec.mainScriptFile}"
`;
    const buildMac = `#!/bin/bash
set -e
cd "$(dirname "$0")"
python3 -m PyInstaller --noconfirm --onefile --windowed --name "VerniFile_${vTag}_macOS" "./${spec.mainScriptFile}"
echo "Готово: dist/VerniFile_${vTag}_macOS.app"
`;
    const readme = `ВерниФайл ${vTag} для macOS — Оффлайн-восстановление файлов\n======================================================\n\n1. Сеть полностью отключена.\n2. Подключите флешку или диск и откройте ${spec.launcherFile}.\n3. Выберите носитель и папку сохранения на Mac.\n`;

    const blob = buildZipBlob([
      { name: spec.mainScriptFile, data: encoder.encode(pythonCode), executable: true },
      { name: spec.launcherFile, data: encoder.encode(commandScript), executable: true },
      { name: spec.builderFile, data: encoder.encode(buildMac), executable: true },
      { name: `README_macOS_${vTag}.txt`, data: encoder.encode(readme) },
    ]);
    return { blob, filename: `VerniFile_${vTag}_macOS_Offline.zip` };
  }

  const shScript = `#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Требуется Python 3 (sudo apt install python3 python3-tk)"
  exit 1
fi
if [ "$EUID" -ne 0 ]; then
  if command -v pkexec >/dev/null 2>&1; then
    exec pkexec env DISPLAY="$DISPLAY" XAUTHORITY="$XAUTHORITY" python3 "$(pwd)/${spec.mainScriptFile}"
  else
    exec sudo -E python3 "$(pwd)/${spec.mainScriptFile}"
  fi
fi
exec python3 "$(pwd)/${spec.mainScriptFile}"
`;
  const buildLinux = `#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
python3 -m PyInstaller --noconfirm --onefile --windowed --name "VerniFile_${vTag}_Linux" "./${spec.mainScriptFile}"
echo "Готово: dist/VerniFile_${vTag}_Linux"
`;
  const desktopFile = `[Desktop Entry]
Type=Application
Name=ВерниФайл ${vTag} (Оффлайн)
Comment=Восстановление удалённых фото, видео и файлов без интернета
Exec=bash -c 'cd "$(dirname "%k")" && ./${spec.launcherFile}'
Icon=drive-harddisk
Terminal=false
Categories=System;Utility;
`;
  const readme = `ВерниФайл ${vTag} для Linux — Оффлайн-восстановление файлов\n======================================================\n\n1. Сеть полностью отключена.\n2. Подключите флешку и запустите ./${spec.launcherFile} (требуется python3-tk).\n3. Файлы автоматически сортируются по папкам Фото, Видео, Документы и Архивы.\n`;

  const blob = buildZipBlob([
    { name: spec.mainScriptFile, data: encoder.encode(pythonCode), executable: true },
    { name: spec.launcherFile, data: encoder.encode(shScript), executable: true },
    { name: spec.builderFile, data: encoder.encode(buildLinux), executable: true },
    { name: `VerniFile_${vTag}.desktop`, data: encoder.encode(desktopFile), executable: true },
    { name: `README_Linux_${vTag}.txt`, data: encoder.encode(readme) },
  ]);
  return { blob, filename: `VerniFile_${vTag}_Linux_Offline.zip` };
}
