import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  CheckCircle2,
  AlertTriangle,
  Download,
  Eye,
  FileArchive,
  FileCode2,
  FileImage,
  FileText,
  Film,
  Folder,
  FolderOpen,
  HardDrive,
  Music,
  RotateCw,
  Search,
  Smartphone,
  Square,
  Usb,
} from 'lucide-react';
import {
  FileCategory,
  MountedDriveFileEntry,
  RecoveredFile,
  ScanMode,
  ScanProgress,
  ScanSummary,
  formatBytes,
  scanBufferForDeletedFiles,
  scanMountedDriveFiles,
} from './utils/recoveryEngine';
import { generateSampleDiskImage } from './utils/sampleDiskGenerator';
import { buildZipBlob } from './utils/zipBuilder';
import { FilePreviewModal } from './components/FilePreviewModal';
import { DesktopBuildsView } from './components/DesktopBuildsView';
import { GuideView } from './components/GuideView';

type AppTab = 'recovery' | 'desktop' | 'guide';
type ThemeMode = 'light' | 'dark' | 'matrix';

const THEME_CYCLE: ThemeMode[] = ['dark', 'matrix', 'light'];
const THEME_LABELS: Record<ThemeMode, string> = {
  dark: 'DARK',
  matrix: 'MATRIX',
  light: 'LIGHT',
};

interface LoadedDiskSource {
  id: string;
  kind: 'image' | 'usb_folder';
  name: string;
  size: number;
  fsHint: string;
  buffer?: Uint8Array;
  entries?: MountedDriveFileEntry[];
  isSample?: boolean;
}

interface DirectoryHandleLike {
  name: string;
  kind: 'directory' | 'file';
  values?: () => AsyncIterable<DirectoryHandleLike>;
  getFile?: () => Promise<File>;
}

const CATEGORY_LABELS: { id: 'all' | FileCategory; label: string }[] = [
  { id: 'all', label: 'Все' },
  { id: 'images', label: 'Фото / Скрины' },
  { id: 'videos', label: 'Видео' },
  { id: 'documents', label: 'Документы' },
  { id: 'archives', label: 'Архивы' },
  { id: 'audio', label: 'Аудио' },
  { id: 'text', label: 'Текст' },
];

function detectFsHint(buf: Uint8Array): string {
  if (buf.length >= 512) {
    const decoder = new TextDecoder('ascii', { fatal: false });
    const bootHead = decoder.decode(buf.subarray(3, 11));
    if (bootHead.includes('MSDOS') || bootHead.includes('FAT')) return 'FAT32';
    if (bootHead.includes('NTFS')) return 'NTFS';
    if (bootHead.includes('EXFAT')) return 'EXFAT';
    if (buf[510] === 0x55 && buf[511] === 0xaa) return 'DISK_IMG';
  }
  return 'RAW_BIN';
}

function getCategoryIcon(category: FileCategory) {
  switch (category) {
    case 'images':
      return FileImage;
    case 'videos':
      return Film;
    case 'documents':
      return FileText;
    case 'archives':
      return FileArchive;
    case 'audio':
      return Music;
    case 'text':
    default:
      return FileCode2;
  }
}

function getMethodLabel(method: RecoveredFile['sourceMethod']): string {
  switch (method) {
    case 'fat_deleted':
      return 'FAT_DELETED';
    case 'trash_dir':
      return 'RECYCLE_BIN';
    case 'mounted_file':
      return 'MOUNTED';
    case 'signature':
    default:
      return 'RAW_CARVE';
  }
}

function triggerBlobDownload(blob: Blob, fileName: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function collectDirectoryEntries(
  dirHandle: DirectoryHandleLike,
  prefix = '',
  maxFiles = 4000
): Promise<MountedDriveFileEntry[]> {
  const collected: MountedDriveFileEntry[] = [];
  const walk = async (handle: DirectoryHandleLike, currentPrefix: string) => {
    if (!handle.values || collected.length >= maxFiles) return;
    for await (const child of handle.values()) {
      if (collected.length >= maxFiles) break;
      const rel = currentPrefix ? `${currentPrefix}/${child.name}` : child.name;
      if (child.kind === 'file' && child.getFile) {
        const file = await child.getFile();
        collected.push({
          name: child.name,
          relativePath: rel,
          file,
        });
      } else if (child.kind === 'directory') {
        await walk(child, rel);
      }
    }
  };
  await walk(dirHandle, prefix);
  return collected;
}

export default function App() {
  const [theme, setTheme] = useState<ThemeMode>(() => {
    try {
      const saved = localStorage.getItem('lazarus_theme');
      if (saved === 'dark' || saved === 'light' || saved === 'matrix') return saved;
    } catch {
      // ignore storage errors
    }
    return 'dark';
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('lazarus_theme', theme);
    } catch {
      // ignore storage errors
    }
  }, [theme]);

  const toggleTheme = () =>
    setTheme((prev) => {
      const idx = THEME_CYCLE.indexOf(prev);
      return THEME_CYCLE[(idx + 1) % THEME_CYCLE.length];
    });

  const [activeTab, setActiveTab] = useState<AppTab>('recovery');
  const [sources, setSources] = useState<LoadedDiskSource[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string>('');
  const [scanMode, setScanMode] = useState<ScanMode>('quick');
  const [isScanning, setIsScanning] = useState(false);
  const [scanProgress, setScanProgress] = useState<ScanProgress | null>(null);
  const [results, setResults] = useState<RecoveredFile[]>([]);
  const [summary, setSummary] = useState<ScanSummary | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);

  const [categoryFilter, setCategoryFilter] = useState<'all' | FileCategory>('all');
  const [folderFilter, setFolderFilter] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [previewFile, setPreviewFile] = useState<RecoveredFile | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const dirInputRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const pendingFolderPrefixRef = useRef<string>('USB / Том');

  const activeSource = useMemo(
    () => sources.find((s) => s.id === selectedSourceId) ?? null,
    [sources, selectedSourceId]
  );

  const upsertAndScanSource = async (
    source: LoadedDiskSource,
    modeOverride?: ScanMode
  ) => {
    setSources((prev) => {
      const exists = prev.some((item) => item.id === source.id);
      return exists ? prev.map((item) => (item.id === source.id ? source : item)) : [source, ...prev];
    });
    setSelectedSourceId(source.id);
    await startScanWithSource(source, modeOverride);
  };

  const startScanWithSource = async (
    source: LoadedDiskSource,
    modeOverride?: ScanMode
  ) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    const effectiveMode = modeOverride ?? scanMode;
    setActiveTab('recovery');
    setScanError(null);
    setFolderFilter('all');
    setIsScanning(true);
    setResults([]);
    setSummary(null);
    setSelectedIds(new Set());
    setScanProgress({
      scannedBytes: 0,
      totalBytes: source.size || 1,
      percent: 0,
      foundCount: 0,
      skippedBroken: 0,
      currentSector: 0,
    });

    try {
      const scanOutcome =
        source.kind === 'usb_folder' && source.entries
          ? await scanMountedDriveFiles(
              source.entries,
              effectiveMode,
              (p) => setScanProgress(p),
              controller.signal
            )
          : await scanBufferForDeletedFiles(
              source.buffer ?? new Uint8Array(),
              effectiveMode,
              (p) => setScanProgress(p),
              controller.signal
            );

      setResults(scanOutcome.files);
      setSummary(scanOutcome.summary);
      setSelectedIds(
        new Set(
          scanOutcome.files.filter((f) => f.integrity === 'intact').map((f) => f.id)
        )
      );
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        setScanError('Не удалось прочитать выбранный накопитель или образ.');
      }
    } finally {
      setIsScanning(false);
    }
  };

  const handleLoadUserFile = async (file: File) => {
    if (file.size > 256 * 1024 * 1024) {
      setScanError(
        'Файл больше 256 МБ. Для дисков ПК, флешек и телефонов скачайте настольную оффлайн-версию Лазарь v8.0.'
      );
      setActiveTab('recovery');
      return;
    }
    const arrayBuffer = await file.arrayBuffer();
    const buffer = new Uint8Array(arrayBuffer);
    const source: LoadedDiskSource = {
      id: `img-${file.name}-${file.size}`,
      kind: 'image',
      name: file.name,
      size: file.size,
      fsHint: detectFsHint(buffer),
      buffer,
      isSample: false,
    };
    await upsertAndScanSource(source);
  };

  const handleConnectFolderSource = async (prefixLabel: string) => {
    setScanError(null);
    pendingFolderPrefixRef.current = prefixLabel;
    const picker = (
      window as unknown as {
        showDirectoryPicker?: (opts?: { mode?: 'read' | 'readwrite' }) => Promise<DirectoryHandleLike>;
      }
    ).showDirectoryPicker;

    if (typeof picker === 'function') {
      try {
        const dirHandle = await picker({ mode: 'read' });
        const entries = await collectDirectoryEntries(dirHandle);
        const totalSize = entries.reduce((sum, e) => sum + e.file.size, 0);
        const source: LoadedDiskSource = {
          id: `usb-${dirHandle.name}-${entries.length}`,
          kind: 'usb_folder',
          name: `${prefixLabel}: ${dirHandle.name}`,
          size: totalSize,
          fsHint: `${entries.length} OBJ`,
          entries,
        };
        await upsertAndScanSource(source);
        return;
      } catch (err) {
        if ((err as Error).name === 'AbortError') {
          return;
        }
      }
    }

    dirInputRef.current?.click();
  };

  const handleDirectoryInputChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const fileList = e.target.files;
    if (!fileList || fileList.length === 0) return;

    const entries: MountedDriveFileEntry[] = [];
    let rootLabel = 'Подключённый носитель';
    for (let i = 0; i < fileList.length; i++) {
      const f = fileList[i];
      const rel = (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name;
      if (i === 0 && rel.includes('/')) {
        rootLabel = rel.split('/')[0];
      }
      entries.push({
        name: f.name,
        relativePath: rel,
        file: f,
      });
    }
    e.target.value = '';

    const totalSize = entries.reduce((sum, item) => sum + item.file.size, 0);
    const source: LoadedDiskSource = {
      id: `usb-${rootLabel}-${entries.length}`,
      kind: 'usb_folder',
      name: `${pendingFolderPrefixRef.current}: ${rootLabel}`,
      size: totalSize,
      fsHint: `${entries.length} OBJ`,
      entries,
    };
    await upsertAndScanSource(source);
  };

  const handleRunSampleDisk = async () => {
    const { bytes, fileName } = await generateSampleDiskImage();
    const source: LoadedDiskSource = {
      id: 'sample-flash-drive',
      kind: 'image',
      name: fileName,
      size: bytes.length,
      fsHint: detectFsHint(bytes),
      buffer: bytes,
      isSample: true,
    };
    await upsertAndScanSource(source);
  };

  const handleDownloadSampleImage = async () => {
    const buffer =
      activeSource?.isSample && activeSource.buffer
        ? activeSource.buffer
        : (await generateSampleDiskImage()).bytes;
    const blob = new Blob([buffer as unknown as BlobPart], {
      type: 'application/octet-stream',
    });
    triggerBlobDownload(blob, 'sample_flash_drive.img');
  };

  const handleStopScan = () => {
    abortRef.current?.abort();
    setIsScanning(false);
  };

  const categoryCounts = useMemo(() => {
    const counts: Record<'all' | FileCategory, number> = {
      all: results.length,
      images: 0,
      videos: 0,
      documents: 0,
      archives: 0,
      audio: 0,
      text: 0,
    };
    for (const f of results) {
      counts[f.category]++;
    }
    return counts;
  }, [results]);

  const availableFolders = useMemo(() => {
    const map = new Map<string, number>();
    for (const f of results) {
      map.set(f.folderPath, (map.get(f.folderPath) ?? 0) + 1);
    }
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [results]);

  const filteredFiles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return results.filter((f) => {
      if (categoryFilter !== 'all' && f.category !== categoryFilter) return false;
      if (folderFilter !== 'all' && f.folderPath !== folderFilter) return false;
      if (
        q &&
        !f.name.toLowerCase().includes(q) &&
        !f.extension.toLowerCase().includes(q) &&
        !f.folderPath.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [results, categoryFilter, folderFilter, searchQuery]);

  const allVisibleSelected =
    filteredFiles.length > 0 &&
    filteredFiles.every((f) => selectedIds.has(f.id));

  const toggleSelectAllVisible = () => {
    const next = new Set(selectedIds);
    if (allVisibleSelected) {
      for (const f of filteredFiles) next.delete(f.id);
    } else {
      for (const f of filteredFiles) next.add(f.id);
    }
    setSelectedIds(next);
  };

  const toggleSelectOne = (id: string) => {
    const next = new Set(selectedIds);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelectedIds(next);
  };

  const handleDownloadSingle = (file: RecoveredFile) => {
    const blob = new Blob([file.data as unknown as BlobPart], {
      type: file.mimeType,
    });
    triggerBlobDownload(blob, file.name);
  };

  const handleDownloadSelected = () => {
    const chosen = results.filter((f) => selectedIds.has(f.id));
    if (chosen.length === 0) return;
    if (chosen.length === 1) {
      handleDownloadSingle(chosen[0]);
      return;
    }
    const zipBlob = buildZipBlob(
      chosen.map((f) => ({
        name: `${f.folderPath}/${f.name}`,
        data: f.data,
      }))
    );
    triggerBlobDownload(zipBlob, 'Lazarus_v8_Recovered.zip');
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragOver(false);
    const file = e.dataTransfer.files?.[0];
    if (file) {
      void handleLoadUserFile(file);
    }
  };

  const progressPct = isScanning
    ? Math.max(0, Math.min(100, Math.round(scanProgress?.percent ?? 0)))
    : summary
    ? 100
    : 0;

  return (
    <div className="min-h-screen flex flex-col text-[var(--text-main)]">
      {/* Hidden file/folder inputs */}
      <input
        ref={fileInputRef}
        type="file"
        accept=".img,.dd,.raw,.bin,.iso,.dmg,application/octet-stream"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void handleLoadUserFile(f);
          e.target.value = '';
        }}
      />
      <input
        ref={dirInputRef}
        type="file"
        multiple
        {...({ webkitdirectory: '', directory: '' } as React.InputHTMLAttributes<HTMLInputElement>)}
        className="hidden"
        onChange={handleDirectoryInputChange}
      />

      {/* TOP NAVBAR — exact coren33.com anatomy */}
      <header className="sticky top-0 z-30 bg-[var(--bg-main)] border-b border-[var(--text-heading)]">
        <div className="max-w-[1240px] mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-4">
          {/* Left: Brand + rectangular version badge */}
          <button
            type="button"
            onClick={() => setActiveTab('recovery')}
            className="inline-flex items-center gap-2.5 shrink-0 cursor-pointer"
          >
            <span className="text-base font-extrabold tracking-[-0.07em] text-[var(--text-heading)]">
              ЛАЗАРЬ
            </span>
            <span className="px-1.5 py-0.5 text-[10px] font-bold uppercase border border-[var(--text-heading)] text-[var(--text-heading)] leading-none">
              v8.0
            </span>
          </button>

          {/* Center: ./ prefixed nav links */}
          <nav className="hidden md:flex items-center gap-6" aria-label="Разделы">
            {(
              [
                { id: 'recovery', label: 'восстановление' },
                { id: 'desktop', label: 'программа' },
                { id: 'guide', label: 'памятка' },
              ] as { id: AppTab; label: string }[]
            ).map((tab) => {
              const active = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`c33-nav-link text-sm whitespace-nowrap shrink-0 cursor-pointer transition-colors ${
                    active
                      ? 'font-bold text-[var(--text-heading)] underline underline-offset-4'
                      : 'font-medium text-[var(--text-main)]'
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </nav>

          {/* Right: ◐ Theme toggle (DARK / MATRIX / LIGHT) + primary CTA */}
          <div className="flex items-center gap-2.5 shrink-0">
            <button
              type="button"
              onClick={toggleTheme}
              title="Переключить тему: Dark / Matrix / Light"
              aria-label="Переключить тему"
              className="px-2.5 h-9 border border-[var(--text-heading)] bg-[var(--bg-main)] text-[var(--text-heading)] hover:bg-[var(--text-heading)] hover:text-[var(--bg-main)] inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider leading-none transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              <span className="text-sm leading-none">◐</span>
              <span>{THEME_LABELS[theme]}</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('desktop')}
              className="c33-btn-primary px-3.5 h-9 text-xs uppercase tracking-wider whitespace-nowrap shrink-0 cursor-pointer"
            >
              Скачать v8.0
            </button>
          </div>
        </div>

        {/* Mobile sub-nav strip */}
        <div className="md:hidden border-t border-[var(--border-light)] grid grid-cols-3 bg-[var(--bg-main)]">
          {(
            [
              { id: 'recovery', label: './поиск' },
              { id: 'desktop', label: './скачать' },
              { id: 'guide', label: './памятка' },
            ] as { id: AppTab; label: string }[]
          ).map((tab, idx) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`py-2.5 text-xs font-bold text-center cursor-pointer ${
                idx > 0 ? 'border-l border-[var(--border-light)]' : ''
              } ${
                activeTab === tab.id
                  ? 'bg-[var(--text-heading)] text-[var(--bg-main)]'
                  : 'text-[var(--text-main)]'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </header>

      {/* MAIN CONTENT */}
      <main className="flex-1">
        {activeTab === 'desktop' ? (
          <DesktopBuildsView />
        ) : activeTab === 'guide' ? (
          <GuideView
            onGoToRecovery={() => setActiveTab('recovery')}
            onGoToDesktop={() => setActiveTab('desktop')}
          />
        ) : !activeSource ? (
          /* ================= LANDING / HERO (exact coren33.com split terminal) ================= */
          <section
            className="max-w-[1240px] mx-auto px-4 sm:px-6 py-10 sm:py-16"
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragOver(true);
            }}
            onDragLeave={() => setIsDragOver(false)}
            onDrop={handleDrop}
          >
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-12 items-start">
              {/* Left Hero Copy */}
              <div className="lg:col-span-7">
                <div className="inline-flex items-center gap-2 border border-[var(--text-heading)] px-2 py-1 text-[11px] font-bold uppercase tracking-wider mb-6">
                  <span className="bg-[var(--text-heading)] text-[var(--bg-main)] px-1.5 py-0.5">
                    LOCAL
                  </span>
                  <span className="text-[var(--text-heading)]">
                    ./lazarus --offline --read-only
                  </span>
                </div>

                <h1 className="text-5xl sm:text-7xl font-extrabold text-[var(--text-heading)] tracking-[-0.09em] leading-[0.92]">
                  ЛАЗАРЬ
                  <span className="block font-normal text-3xl sm:text-5xl tracking-[-0.06em] mt-2">
                    возвращает файлы
                  </span>
                </h1>

                <p className="mt-7 mb-7 pl-4 border-l-[3px] border-[var(--text-heading)] text-sm sm:text-base text-[var(--text-main)] max-w-xl leading-relaxed">
                  Автономное восстановление случайно удалённых фото, видео до 64 ГБ, документов и кэша мессенджеров с дисков ПК, флешек, SD-карт и телефонов Android/Huawei. Без интернета, регистрации и отправки данных.
                </p>

                <div className="flex flex-wrap gap-3">
                  <button
                    type="button"
                    onClick={() => setActiveTab('desktop')}
                    className="c33-btn-primary px-5 py-3.5 text-xs uppercase tracking-wider inline-flex items-center gap-2 whitespace-nowrap shrink-0 cursor-pointer"
                  >
                    <Download className="w-4 h-4" />
                    Скачать Лазарь v8.0 для ПК
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleRunSampleDisk()}
                    className="c33-btn-secondary px-5 py-3.5 text-xs uppercase tracking-wider inline-flex items-center gap-2 whitespace-nowrap shrink-0 cursor-pointer"
                  >
                    Тестовый образ (.img)
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-x-6 gap-y-2 mt-7 text-[11px] text-[var(--text-muted)] uppercase">
                  <div>
                    <b className="text-[var(--text-heading)]">01</b> 100% оффлайн · 0 байт в сеть
                  </div>
                  <div>
                    <b className="text-[var(--text-heading)]">02</b> USB авторотация без зависаний
                  </div>
                  <div>
                    <b className="text-[var(--text-heading)]">03</b> Корзина + NTFS $MFT + 64 ГБ
                  </div>
                  <div>
                    <b className="text-[var(--text-heading)]">04</b> Умная сортировка по папкам
                  </div>
                </div>
              </div>

              {/* Right: coren33.com Terminal Window for direct browser source selection */}
              <div
                className={`lg:col-span-5 c33-card transition-colors ${
                  isDragOver ? 'bg-[var(--bg-surface-elevated)]' : ''
                }`}
              >
                <div className="px-4 py-2.5 bg-[var(--text-heading)] text-[var(--bg-main)] flex items-center justify-between text-[11px] font-bold uppercase tracking-wider">
                  <span>LAZARUS_BROWSER // INPUT</span>
                  <span>v8.0</span>
                </div>

                <div className="p-5 space-y-4">
                  <div className="text-xs text-[var(--text-main)] leading-relaxed">
                    <span className="text-[var(--text-muted)]">&gt; </span>
                    Выберите носитель, папку или перетащите бинарный образ диска (<code>.img</code>, <code>.dd</code>, <code>.raw</code>) для локальной проверки в браузере:
                  </div>

                  {/* Joined sharp source selector grid */}
                  <div className="grid grid-cols-1 border-t border-l border-[var(--text-heading)]">
                    <button
                      type="button"
                      onClick={() => void handleConnectFolderSource('Флешка / Диск')}
                      className="border-r border-b border-[var(--text-heading)] p-4 text-left flex items-center justify-between gap-3 bg-[var(--bg-main)] text-[var(--text-heading)] hover:bg-[var(--text-heading)] hover:text-[var(--bg-main)] transition-colors cursor-pointer group"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <Usb className="w-4 h-4 shrink-0" />
                        <div className="min-w-0">
                          <div className="text-xs font-bold uppercase">Открыть флешку или папку</div>
                          <div className="text-[11px] opacity-70 truncate mt-0.5">
                            USB, SD-карта, локальная папка
                          </div>
                        </div>
                      </div>
                      <span className="text-sm font-bold shrink-0">→</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => void handleConnectFolderSource('Телефон')}
                      className="border-r border-b border-[var(--text-heading)] p-4 text-left flex items-center justify-between gap-3 bg-[var(--bg-main)] text-[var(--text-heading)] hover:bg-[var(--text-heading)] hover:text-[var(--bg-main)] transition-colors cursor-pointer group"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <Smartphone className="w-4 h-4 shrink-0" />
                        <div className="min-w-0">
                          <div className="text-xs font-bold uppercase">Папка / копия телефона</div>
                          <div className="text-[11px] opacity-70 truncate mt-0.5">
                            DCIM, Telegram/WhatsApp кэш, резервная копия
                          </div>
                        </div>
                      </div>
                      <span className="text-sm font-bold shrink-0">→</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      className="border-r border-b border-[var(--text-heading)] p-4 text-left flex items-center justify-between gap-3 bg-[var(--bg-main)] text-[var(--text-heading)] hover:bg-[var(--text-heading)] hover:text-[var(--bg-main)] transition-colors cursor-pointer group"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <HardDrive className="w-4 h-4 shrink-0" />
                        <div className="min-w-0">
                          <div className="text-xs font-bold uppercase">Открыть образ диска (.img/.dd)</div>
                          <div className="text-[11px] opacity-70 truncate mt-0.5">
                            Посекторный поиск FAT32 и сигнатур до 256 МБ
                          </div>
                        </div>
                      </div>
                      <span className="text-sm font-bold shrink-0">→</span>
                    </button>
                  </div>

                  {scanError && (
                    <div className="p-3 border border-[var(--danger-border)] text-xs text-[var(--danger)]">
                      [ERR] {scanError}
                    </div>
                  )}

                  <div className="pt-2 border-t border-dashed border-[var(--border-light)] flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                    <span>
                      &gt; WAITING_FOR_MEDIA <span className="c33-cursor" />
                    </span>
                    <button
                      type="button"
                      onClick={() => void handleDownloadSampleImage()}
                      className="underline underline-offset-4 hover:text-[var(--text-heading)] cursor-pointer"
                    >
                      скачать .img
                    </button>
                  </div>
                </div>
              </div>
            </div>

            {/* Bottom 4-cell status bar (exact coren33.com .terminal-status-line) */}
            <div className="mt-12 grid grid-cols-2 lg:grid-cols-4 border-t border-b border-[var(--text-heading)] bg-[var(--bg-main)]">
              <div className="p-3.5 text-[11px] font-bold uppercase text-[var(--text-heading)]">
                WIN / MACOS / LINUX
              </div>
              <div className="p-3.5 text-[11px] font-bold uppercase text-[var(--text-heading)] border-l border-[var(--text-heading)]">
                WPD AUTO-ROTATE 80f/5m
              </div>
              <div className="p-3.5 text-[11px] font-bold uppercase text-[var(--text-heading)] border-t lg:border-t-0 lg:border-l border-[var(--text-heading)]">
                NTFS $MFT + RAW 64GB
              </div>
              <div className="p-3.5 text-[11px] font-bold uppercase text-[var(--text-heading)] border-t border-l lg:border-t-0 border-[var(--text-heading)]">
                STRICT OFFLINE · 0 TELEMETRY
              </div>
            </div>
          </section>
        ) : (
          /* ================= FOCUSED RECOVERY WORKSPACE ================= */
          <section className="max-w-[1240px] mx-auto px-4 sm:px-6 py-8">
            {/* Workspace top bar */}
            <div className="flex flex-wrap items-center justify-between gap-4 pb-5 mb-6 border-b border-[var(--text-heading)]">
              <div className="flex flex-wrap items-center gap-3 min-w-0">
                <button
                  type="button"
                  onClick={() => {
                    if (isScanning) handleStopScan();
                    setSelectedSourceId('');
                    setResults([]);
                    setSummary(null);
                  }}
                  className="c33-btn-secondary px-3 py-1.5 text-xs uppercase whitespace-nowrap shrink-0 cursor-pointer"
                >
                  ← Носители
                </button>
                <span className="px-2 py-1 text-[10px] font-bold uppercase bg-[var(--text-heading)] text-[var(--bg-main)] shrink-0">
                  {activeSource.fsHint}
                </span>
                <h1 className="text-base sm:text-lg font-extrabold text-[var(--text-heading)] truncate">
                  {activeSource.name}
                </h1>
                <span className="text-xs text-[var(--text-muted)] tabular-nums">
                  ({formatBytes(activeSource.size)})
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {/* Mode toggle */}
                <div className="inline-flex border border-[var(--text-heading)] bg-[var(--bg-main)]">
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => {
                      setScanMode('quick');
                      void startScanWithSource(activeSource, 'quick');
                    }}
                    className={`px-3 py-1.5 text-xs font-bold uppercase cursor-pointer ${
                      scanMode === 'quick'
                        ? 'bg-[var(--text-heading)] text-[var(--bg-main)]'
                        : 'text-[var(--text-muted)] hover:text-[var(--text-heading)]'
                    }`}
                  >
                    Быстрый
                  </button>
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => {
                      setScanMode('deep');
                      void startScanWithSource(activeSource, 'deep');
                    }}
                    className={`px-3 py-1.5 text-xs font-bold uppercase border-l border-[var(--text-heading)] cursor-pointer ${
                      scanMode === 'deep'
                        ? 'bg-[var(--text-heading)] text-[var(--bg-main)]'
                        : 'text-[var(--text-muted)] hover:text-[var(--text-heading)]'
                    }`}
                  >
                    Глубокий
                  </button>
                </div>

                {isScanning ? (
                  <button
                    type="button"
                    onClick={handleStopScan}
                    className="c33-btn-danger px-4 py-1.5 text-xs uppercase inline-flex items-center gap-1.5 cursor-pointer"
                  >
                    <Square className="w-3.5 h-3.5" />
                    Стоп
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => void startScanWithSource(activeSource)}
                    className="c33-btn-secondary px-4 py-1.5 text-xs uppercase inline-flex items-center gap-1.5 cursor-pointer"
                  >
                    <RotateCw className="w-3.5 h-3.5" />
                    Повторить
                  </button>
                )}

                <button
                  type="button"
                  disabled={selectedIds.size === 0 || isScanning}
                  onClick={handleDownloadSelected}
                  className="c33-btn-primary px-4 py-1.5 text-xs uppercase inline-flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
                >
                  <Download className="w-3.5 h-3.5" />
                  Сохранить ({selectedIds.size})
                </button>
              </div>
            </div>

            {scanError && (
              <div className="mb-5 p-3.5 border border-[var(--danger-border)] text-xs text-[var(--danger)]">
                [ERR] {scanError}
              </div>
            )}

            {/* Progress Card */}
            <div className="c33-card p-4 mb-6">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs mb-2.5 tabular-nums">
                <div className="text-[var(--text-main)]">
                  <span className="text-[var(--text-muted)]">&gt; </span>
                  {isScanning
                    ? `Сканирование · найдено: ${scanProgress?.foundCount ?? 0} · проверено: ${formatBytes(scanProgress?.scannedBytes ?? 0)}`
                    : summary
                    ? `Готово · найдено файлов: ${summary.totalFound} (${formatBytes(summary.totalRecoverableBytes)}) · целых: ${summary.intactCount}`
                    : 'Готово к сканированию'}
                </div>
                <div className="font-bold text-[var(--text-heading)]">{progressPct}%</div>
              </div>
              <div className="w-full h-1.5 bg-[var(--bg-surface-elevated)]">
                <div
                  className="h-full bg-[var(--text-heading)] transition-all duration-150"
                  style={{ width: `${progressPct}%` }}
                />
              </div>
            </div>

            {/* Category filter strip + Search */}
            <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
              <div className="flex flex-wrap border-t border-l border-[var(--text-heading)] bg-[var(--bg-main)]">
                {CATEGORY_LABELS.map((cat) => {
                  const active = categoryFilter === cat.id;
                  const count = categoryCounts[cat.id];
                  return (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => setCategoryFilter(cat.id)}
                      className={`px-3 py-1.5 text-xs font-bold uppercase border-r border-b border-[var(--text-heading)] tabular-nums whitespace-nowrap shrink-0 cursor-pointer ${
                        active
                          ? 'bg-[var(--text-heading)] text-[var(--bg-main)]'
                          : 'text-[var(--text-muted)] hover:text-[var(--text-heading)]'
                      }`}
                    >
                      {cat.label} [{count}]
                    </button>
                  );
                })}
              </div>

              <div className="relative min-w-[220px] flex-1 sm:flex-initial">
                <Search className="w-3.5 h-3.5 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Поиск файла или папки..."
                  className="w-full pl-8 pr-3 py-1.5 text-xs bg-[var(--bg-main)] border border-[var(--text-heading)] text-[var(--text-heading)] placeholder:text-[var(--text-muted)] focus:outline-none"
                />
              </div>
            </div>

            {/* Folder quick chips when multiple folders exist */}
            {availableFolders.length > 1 && (
              <div className="flex flex-wrap items-center gap-1.5 mb-4">
                <button
                  type="button"
                  onClick={() => setFolderFilter('all')}
                  className={`px-2.5 py-1 text-[11px] font-bold uppercase border cursor-pointer ${
                    folderFilter === 'all'
                      ? 'border-[var(--text-heading)] bg-[var(--text-heading)] text-[var(--bg-main)]'
                      : 'border-[var(--border-light)] text-[var(--text-muted)] hover:border-[var(--text-heading)]'
                  }`}
                >
                  Все папки ({results.length})
                </button>
                {availableFolders.map(([folderPath, count]) => (
                  <button
                    key={folderPath}
                    type="button"
                    onClick={() => setFolderFilter(folderPath)}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] border tabular-nums cursor-pointer ${
                      folderFilter === folderPath
                        ? 'border-[var(--text-heading)] bg-[var(--text-heading)] text-[var(--bg-main)] font-bold'
                        : 'border-[var(--border-light)] text-[var(--text-main)] hover:border-[var(--text-heading)]'
                    }`}
                  >
                    {folderFilter === folderPath ? (
                      <FolderOpen className="w-3 h-3" />
                    ) : (
                      <Folder className="w-3 h-3" />
                    )}
                    <span>{folderPath}</span>
                    <span className="opacity-70">({count})</span>
                  </button>
                ))}
              </div>
            )}

            {/* Results Table */}
            <div className="c33-card overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-[var(--bg-surface-elevated)] border-b border-[var(--text-heading)] text-[var(--text-heading)] uppercase">
                    <th className="py-2.5 px-3 w-10">
                      <input
                        type="checkbox"
                        checked={allVisibleSelected}
                        onChange={toggleSelectAllVisible}
                        aria-label="Выбрать все видимые файлы"
                        className="accent-[var(--text-heading)] cursor-pointer"
                      />
                    </th>
                    <th className="py-2.5 px-3 font-bold">Папка</th>
                    <th className="py-2.5 px-3 font-bold">Файл</th>
                    <th className="py-2.5 px-3 font-bold">Метод</th>
                    <th className="py-2.5 px-3 font-bold text-right">Размер</th>
                    <th className="py-2.5 px-3 font-bold text-right">Действия</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-light)]">
                  {filteredFiles.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-12 px-4 text-center text-[var(--text-muted)]">
                        {isScanning
                          ? '> Идёт чтение секторов и поиск сигнатур...'
                          : '> По выбранному фильтру файлы не найдены.'}
                      </td>
                    </tr>
                  ) : (
                    filteredFiles.map((file) => {
                      const Icon = getCategoryIcon(file.category);
                      const checked = selectedIds.has(file.id);
                      return (
                        <tr
                          key={file.id}
                          className="hover:bg-[var(--bg-surface-elevated)] transition-colors"
                        >
                          <td className="py-2.5 px-3">
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleSelectOne(file.id)}
                              aria-label={`Выбрать ${file.name}`}
                              className="accent-[var(--text-heading)] cursor-pointer"
                            />
                          </td>
                          <td className="py-2.5 px-3 text-[var(--text-muted)] whitespace-nowrap">
                            {file.folderPath}
                          </td>
                          <td className="py-2.5 px-3">
                            <button
                              type="button"
                              onClick={() => setPreviewFile(file)}
                              className="inline-flex items-center gap-2 text-[var(--text-heading)] font-bold hover:underline underline-offset-4 text-left cursor-pointer"
                            >
                              <Icon className="w-3.5 h-3.5 shrink-0 text-[var(--text-muted)]" />
                              <span className="truncate max-w-[260px] sm:max-w-[360px]">
                                {file.name}
                              </span>
                            </button>
                          </td>
                          <td className="py-2.5 px-3 whitespace-nowrap">
                            <span className="inline-flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                              {file.integrity === 'intact' ? (
                                <CheckCircle2 className="w-3 h-3 text-[var(--text-heading)]" />
                              ) : (
                                <AlertTriangle className="w-3 h-3 text-[var(--text-muted)]" />
                              )}
                              {getMethodLabel(file.sourceMethod)}
                            </span>
                          </td>
                          <td className="py-2.5 px-3 text-right tabular-nums text-[var(--text-main)] whitespace-nowrap">
                            {formatBytes(file.size)}
                          </td>
                          <td className="py-2.5 px-3 text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => setPreviewFile(file)}
                                className="c33-btn-muted px-2 py-1 text-[11px] inline-flex items-center gap-1 cursor-pointer"
                                title="Предпросмотр"
                              >
                                <Eye className="w-3 h-3" />
                                HEX
                              </button>
                              <button
                                type="button"
                                onClick={() => handleDownloadSingle(file)}
                                className="c33-btn-secondary px-2 py-1 text-[11px] inline-flex items-center gap-1 cursor-pointer"
                                title="Сохранить"
                              >
                                <Download className="w-3 h-3" />
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </main>

      {/* FOOTER */}
      <footer className="border-t border-[var(--text-heading)] bg-[var(--bg-main)] py-5">
        <div className="max-w-[1240px] mx-auto px-4 sm:px-6 flex flex-wrap items-center justify-between gap-3 text-xs text-[var(--text-muted)]">
          <div>
            <strong className="text-[var(--text-heading)]">ЛАЗАРЬ v8.0</strong> · LOCAL RECOVERY SYSTEM · 100% OFFLINE
          </div>
          <div>Все операции выполняются локально на вашем устройстве.</div>
        </div>
      </footer>

      <FilePreviewModal
        file={previewFile}
        onClose={() => setPreviewFile(null)}
        onDownload={handleDownloadSingle}
      />
    </div>
  );
}
