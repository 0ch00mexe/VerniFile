import { buildZipBlob } from './zipBuilder';
import vernifileV8Source from '../../desktop/vernifile_v5.py?raw';
import vernifileV4Source from '../../desktop/vernifile_v4.py?raw';
import vernifileV3Source from '../../desktop/vernifile_v3.py?raw';
import vernifileV2Source from '../../desktop/vernifile_v2.py?raw';
import vernifileV1Source from '../../desktop/vernifile_desktop.py?raw';

export type TargetOS = 'windows' | 'macos' | 'linux';
export type PackageVersion = 'v8' | 'v4' | 'v3' | 'v2' | 'v1';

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

export const V8_HIGHLIGHTS: string[] = [
  'Единый терминальный дизайн в стиле coren33.com: чёткие 1px рамки, строгая типографика и переключатель ◐ трёх тем (DARK / MATRIX зелёная / LIGHT) прямо в окне',
  'Авторотация USB/WPD-сеанса каждые 80 файлов или 5 минут — телефон Huawei/Android больше не зависает каждые 10–20 минут и не требует передёргивать кабель',
  'Программный авто-сброс USB (виртуальное переподключение WPD при правах администратора) + защита Windows от сна и отключения питания USB-портов',
  '100× более быстрая прямая потоковая выгрузка файлов по Windows WPD ISequentialStream без единого всплывающего окна Проводника',
  'Полная совместимость журнала с v5.0: если восстановление уже шло в папке на диске, Лазарь v8.0 продолжит точно с того же места без дублей',
  'Корзина Windows ($Recycle.Bin), NTFS $MFT, глубокий поиск видео до 64 ГБ и умная сортировка (Фото, Скриншоты, Картинки, Мессенджеры, Видео)',
];

export const V4_HIGHLIGHTS: string[] = [
  'Тёмная тема с нативной тёмной рамкой окна Windows и живыми счётчиками по каждой категории',
  'Умная сортировка без свалки в кучу: отдельно «Фото с камеры», «Скриншоты», «Картинки», «Записи экрана», «Видео с камеры», «Видео и ролики» и «Мессенджеры»',
  'Прямой доступ к кэшу мессенджеров на Android: Android/data/org.telegram.messenger/cache, WhatsApp, Viber, VK и Instagram идут в первую очередь',
  'Переключатели «Зоны телефона»: можно в один клик запустить поиск только по кэшу Telegram/WhatsApp/VK или по камере и скриншотам',
  'Автосохранение прогресса MTP: при выдёргивании кабеля или сне экрана журнал не стирается',
  'Полный гибридный движок для дисков и флешек: NTFS $MFT + потоковое восстановление видео до 64 ГБ, пауза и защита от переполнения диска',
];

export const V3_HIGHLIGHTS: string[] = [
  'Гибридный движок: чтение таблицы NTFS ($MFT) возвращает реальные имена, даты и фрагментированные 4K-видео',
  'Потоковое восстановление длинных видео до 64 ГБ (MP4, MOV, M4V, 3GP, AVI, MKV, WebM) без нарезки на кадры',
  'Подключи что угодно: флешки, SD-карты, внешние и внутренние HDD/SSD, Android и локальные копии iPhone',
  'Тихое автоопределение USB без единого мигания чёрного окна терминала на Windows (Win32 API)',
  'Пауза и продолжение, реальная скорость (МБ/с), прогноз времени и защита от переполнения диска сохранения',
  'Автопродолжение при обрыве провода на любом гигабайте и явная отметка завершения',
];

export const V2_HIGHLIGHTS: string[] = [
  'Настоящее восстановление видео (MP4, MOV, AVI) без нарезки на отдельные кадры',
  'Проверка целостности фото и документов — битые файлы автоматически отсеиваются',
  'Сортировка по папкам: Фото/ГГГГ-ММ, Видео/ГГГГ-ММ, Документы, Архивы, Аудио',
  'Без мигания чёрного окна терминала на Windows (скрытый запуск и Win32 API)',
  'Автосохранение прогресса: если кабель диска случайно отошёл, восстановление продолжится с того же места',
];

export function getOsSpec(os: TargetOS, version: PackageVersion): OsPackageSpec {
  const suffix =
    version === 'v8' ? '_v8' : version === 'v4' ? '_v4' : version === 'v3' ? '_v3' : version === 'v2' ? '_v2' : '';

  if (os === 'windows') {
    return {
      id: 'windows',
      name: 'Windows',
      subtitle:
        version === 'v8'
          ? 'Версия 8.0 · Дизайн coren33.com (◐ тёмная/светлая), авторотация USB-сеанса без зависаний Huawei/Android, прямой WPD, Корзина + NTFS MFT'
          : version === 'v4'
          ? 'Версия 4.0 · Тёмная тема, умная сортировка (Скрины/Фото/Картинки/TG), кэш Android, WPD MTP и NTFS MFT'
          : version === 'v3'
          ? 'Версия 3.0 · NTFS MFT, видео до 64 ГБ, SSD/HDD, флешки, телефоны, пауза и ETA'
          : version === 'v2'
          ? 'Версия 2.0 · Без мигания терминала, видео, папки, автопродолжение'
          : 'Версия 1.0 (архив) · Базовая автономная сборка для Windows 10/11',
      arch: 'x86_64 · ARM64',
      deviceFormat: '[Телефон MTP / USB / SSD / HDD] \\\\.\\D:, \\\\.\\PhysicalDriveN и WPD',
      quickCommand: `python lazarus${suffix}_windows.py`,
      launcherFile: `Запуск_Windows${suffix}.bat`,
      mainScriptFile: `lazarus${suffix}_windows.py`,
      builderFile: `Собрать_EXE${suffix}.bat`,
      requirements: [
        'Windows 10 или Windows 11 (интернет не нужен)',
        'Готовый Lazarus_v8_Windows.exe из GitHub Releases или Python 3.10+ (для WPD: comtypes)',
        'Запуск от имени администратора для прямого доступа к дискам и программного авто-сброса USB',
      ],
      steps: [
        'Распакуйте архив на рабочий стол или другой диск (не на тот носитель, который восстанавливаете).',
        `Подключите телефон (режим «Передача файлов»), флешку или HDD/SSD и откройте Запуск_Windows${suffix}.bat от имени администратора.`,
        'Выберите носитель, проверьте папку сохранения на другом диске и нажмите «НАЧАТЬ ВОССТАНОВЛЕНИЕ».',
      ],
      safetyNote:
        'Работает строго оффлайн без сетевых модулей. При обрыве кабеля или плановом обновлении USB-сеанса прогресс сохраняется, а уже найденные файлы не скачиваются повторно.',
    };
  }

  if (os === 'macos') {
    return {
      id: 'macos',
      name: 'macOS',
      subtitle:
        version === 'v8'
          ? 'Версия 8.0 · Единый дизайн coren33.com (◐ тёмная/светлая), умная сортировка, копии iPhone и видео до 64 ГБ'
          : version === 'v4'
          ? 'Версия 4.0 · Тёмная тема, умная сортировка медиа, кэш мессенджеров, копии iPhone и видео до 64 ГБ'
          : version === 'v3'
          ? 'Версия 3.0 · Видео до 64 ГБ, NTFS MFT, флешки/SSD/HDD, копии iPhone и Android'
          : version === 'v2'
          ? 'Версия 2.0 · Видео, папки по дате, iPhone-копии, автопродолжение'
          : 'Версия 1.0 (архив) · Базовая автономная сборка для macOS 12+',
      arch: 'ARM64 (M1–M4) · Intel x64',
      deviceFormat: '[USB / SSD / Телефон] /dev/rdiskN, /Volumes/* и копии iPhone',
      quickCommand: `sudo python3 lazarus${suffix}_macos.py`,
      launcherFile: `Запуск_macOS${suffix}.command`,
      mainScriptFile: `lazarus${suffix}_macos.py`,
      builderFile: `build_app_macos${suffix}.sh`,
      requirements: [
        'macOS 12 Monterey и выше (интернет не нужен)',
        'Python 3 с модулем tkinter (или готовое .app из GitHub Releases)',
        'Права администратора (sudo) для чтения /dev/rdiskN',
      ],
      steps: [
        'Распакуйте архив и подключите флешку, карту памяти, внешний диск или телефон к Mac.',
        `Откройте Запуск_macOS${suffix}.command (при первом запуске: Ctrl + клик → Открыть).`,
        'Выберите нужный диск или резервную копию iPhone и папку сохранения на Mac.',
      ],
      safetyNote:
        'Полностью оффлайн, открывает диски строго только для чтения и раскладывает скриншоты, фото и видео по разным папкам.',
    };
  }

  return {
    id: 'linux',
    name: 'Linux',
    subtitle:
      version === 'v8'
        ? 'Версия 8.0 · Монохромный терминальный дизайн coren33.com, умная сортировка, NTFS MFT и глубокий поиск до 64 ГБ'
        : version === 'v4'
        ? 'Версия 4.0 · Тёмная тема, умная сортировка (Фото/Скрины/Картинки/Мессенджеры), NTFS MFT и видео до 64 ГБ'
        : version === 'v3'
        ? 'Версия 3.0 · NTFS MFT, видео до 64 ГБ, все диски/SSD/флешки, пауза и автопродолжение'
        : version === 'v2'
        ? 'Версия 2.0 · Видео, сортировка по папкам, автопродолжение при обрыве'
        : 'Версия 1.0 (архив) · Базовая автономная сборка для Linux',
    arch: 'x86_64 · ARM64',
    deviceFormat: '[USB / SSD / HDD] /dev/sdX, /dev/nvmeXnY и /dev/mmcblkX',
    quickCommand: `sudo python3 lazarus${suffix}_linux.py`,
    launcherFile: `start_linux${suffix}.sh`,
    mainScriptFile: `lazarus${suffix}_linux.py`,
    builderFile: `build_bin_linux${suffix}.sh`,
    requirements: [
      'Ubuntu, Debian, Fedora, Arch и другие (интернет не нужен)',
      'Python 3 + python3-tk (sudo apt install python3-tk)',
      'Права root (sudo или pkexec) для чтения блочных устройств',
    ],
    steps: [
      'Распакуйте архив и подключите флешку, HDD/SSD или карту памяти.',
      `Запустите ./start_linux${suffix}.sh (или откройте ярлык Lazarus_${version}.desktop).`,
      'Выберите накопитель в списке и укажите папку на другом разделе.',
    ],
    safetyNote:
      'Сетевые модули отсутствуют. Рекомендуется отмонтировать носитель (umount) перед глубоким сканированием.',
  };
}

export function getMainScriptSource(version: PackageVersion): string {
  if (version === 'v8') return vernifileV8Source;
  if (version === 'v4') return vernifileV4Source;
  if (version === 'v3') return vernifileV3Source;
  if (version === 'v2') return vernifileV2Source;
  return vernifileV1Source;
}

export function buildOsPackageZip(
  os: TargetOS,
  version: PackageVersion = 'v8'
): { blob: Blob; filename: string } {
  const encoder = new TextEncoder();
  const spec = getOsSpec(os, version);
  const pythonCode = getMainScriptSource(version);
  const vTag = version;

  if (os === 'windows') {
    const bat = `@echo off
chcp 65001 >nul
title Лазарь ${vTag} для Windows (Оффлайн)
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
title Сборка автономного EXE Лазарь ${vTag}
python -m pip show pyinstaller >nul 2>&1
if %errorlevel% neq 0 (
    echo Установите PyInstaller: pip install pyinstaller
    pause
    exit /b 1
)
python -c "import comtypes, comtypes.client; comtypes.CoInitialize(); comtypes.client.GetModule('PortableDeviceApi.dll'); comtypes.client.GetModule('PortableDeviceTypes.dll')" >nul 2>&1
python -m PyInstaller --noconfirm --onefile --windowed --collect-all comtypes --collect-submodules comtypes.gen --hidden-import comtypes.stream --hidden-import comtypes.gen --hidden-import comtypes.gen.PortableDeviceApiLib --hidden-import comtypes.gen.PortableDeviceTypesLib --hidden-import mtp --hidden-import mtp.win_access --name "Lazarus_${vTag}_Windows" "%~dp0${spec.mainScriptFile}"
echo Готово! Файл находится в папке dist\\Lazarus_${vTag}_Windows.exe
pause
`;
    const readme = `Лазарь ${vTag} для Windows — Оффлайн-восстановление файлов\r\n========================================================\r\n\r\n1. Работает полностью без интернета.\r\n2. Нажмите правой кнопкой по ${spec.launcherFile} -> Запуск от имени администратора.\r\n3. Выберите телефон, флешку или HDD/SSD и папку для сохранения на другом диске.\r\n4. Авторотация USB-сеанса каждые 80 файлов / 5 минут предотвращает подвисание Huawei/Android.\r\n`;

    const blob = buildZipBlob([
      { name: spec.mainScriptFile, data: encoder.encode(pythonCode) },
      { name: spec.launcherFile, data: encoder.encode(bat) },
      { name: spec.builderFile, data: encoder.encode(buildExe) },
      { name: `README_Windows_${vTag}.txt`, data: encoder.encode(readme) },
    ]);
    return { blob, filename: `Lazarus_${vTag}_Windows_Offline.zip` };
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
python3 -m PyInstaller --noconfirm --onefile --windowed --name "Lazarus_${vTag}_macOS" "./${spec.mainScriptFile}"
echo "Готово: dist/Lazarus_${vTag}_macOS.app"
`;
    const readme = `Лазарь ${vTag} для macOS — Оффлайн-восстановление файлов\n======================================================\n\n1. Сеть полностью отключена.\n2. Подключите флешку, SSD/HDD или телефон и откройте ${spec.launcherFile}.\n3. Выберите носитель и папку сохранения на Mac.\n`;

    const blob = buildZipBlob([
      { name: spec.mainScriptFile, data: encoder.encode(pythonCode), executable: true },
      { name: spec.launcherFile, data: encoder.encode(commandScript), executable: true },
      { name: spec.builderFile, data: encoder.encode(buildMac), executable: true },
      { name: `README_macOS_${vTag}.txt`, data: encoder.encode(readme) },
    ]);
    return { blob, filename: `Lazarus_${vTag}_macOS_Offline.zip` };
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
python3 -m PyInstaller --noconfirm --onefile --windowed --name "Lazarus_${vTag}_Linux" "./${spec.mainScriptFile}"
echo "Готово: dist/Lazarus_${vTag}_Linux"
`;
  const desktopFile = `[Desktop Entry]
Type=Application
Name=Лазарь ${vTag} (Оффлайн)
Comment=Восстановление удалённых фото, видео и файлов без интернета
Exec=bash -c 'cd "$(dirname "%k")" && ./${spec.launcherFile}'
Icon=drive-harddisk
Terminal=false
Categories=System;Utility;
`;
  const readme = `Лазарь ${vTag} для Linux — Оффлайн-восстановление файлов\n======================================================\n\n1. Сеть полностью отключена.\n2. Подключите флешку или диск и запустите ./${spec.launcherFile} (требуется python3-tk).\n3. Файлы автоматически сортируются по умным папкам Фото с камеры, Скриншоты, Картинки, Мессенджеры, Видео и Документы.\n`;

  const blob = buildZipBlob([
    { name: spec.mainScriptFile, data: encoder.encode(pythonCode), executable: true },
    { name: spec.launcherFile, data: encoder.encode(shScript), executable: true },
    { name: spec.builderFile, data: encoder.encode(buildLinux), executable: true },
    { name: `Lazarus_${vTag}.desktop`, data: encoder.encode(desktopFile), executable: true },
    { name: `README_Linux_${vTag}.txt`, data: encoder.encode(readme) },
  ]);
  return { blob, filename: `Lazarus_${vTag}_Linux_Offline.zip` };
}
