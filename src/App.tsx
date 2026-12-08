import React, { useMemo, useRef, useState } from 'react';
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
  FolderOpen,
  HardDrive,
  RotateCw,
  Search,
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
  { id: 'all', label: 'Все файлы' },
  { id: 'images', label: 'Изображения' },
  { id: 'documents', label: 'Документы' },
  { id: 'archives', label: 'Архивы' },
  { id: 'text', label: 'Текст и код' },
  { id: 'media', label: 'Мультимедиа' },
];

function detectFsHint(buf: Uint8Array): string {
  if (buf.length >= 512) {
    const decoder = new TextDecoder('ascii', { fatal: false });
    const bootHead = decoder.decode(buf.subarray(3, 11));
    if (bootHead.includes('MSDOS') || bootHead.includes('FAT')) return 'Флешка (FAT32)';
    if (bootHead.includes('NTFS')) return 'Диск Windows (NTFS)';
    if (bootHead.includes('EXFAT')) return 'Флешка (exFAT)';
    if (buf[510] === 0x55 && buf[511] === 0xaa) return 'Образ диска';
  }
  return 'Файл образа';
}

function getCategoryIcon(category: FileCategory) {
  switch (category) {
    case 'images':
      return FileImage;
    case 'documents':
      return FileText;
    case 'archives':
      return FileArchive;
    case 'media':
      return Film;
    case 'text':
    default:
      return FileCode2;
  }
}

function getMethodLabel(method: RecoveredFile['sourceMethod']): string {
  switch (method) {
    case 'fat_deleted':
      return 'Удалённый файл';
    case 'trash_dir':
      return 'Найден в корзине';
    case 'mounted_file':
      return 'Файл на флешке';
    case 'signature':
    default:
      return 'Найден в памяти';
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
  const [integrityFilter, setIntegrityFilter] = useState<'all' | 'intact'>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [previewFile, setPreviewFile] = useState<RecoveredFile | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const dirInputRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);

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
    setIsScanning(true);
    setResults([]);
    setSummary(null);
    setSelectedIds(new Set());
    setScanProgress({
      scannedBytes: 0,
      totalBytes: source.size || 1,
      percent: 0,
      foundCount: 0,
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
        'Файл больше 256 МБ. Для больших дисков и образов используйте оффлайн-программу для Windows, macOS или Linux.'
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

  const handleConnectUsbDrive = async () => {
    setScanError(null);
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
          name: `USB / Том: ${dirHandle.name}`,
          size: totalSize,
          fsHint: `${entries.length} объектов`,
          entries,
        };
        await upsertAndScanSource(source);
        return;
      } catch (err) {
        const name = (err as Error).name;
        if (name === 'AbortError') {
          return;
        }
        // If blocked inside iframe (SecurityError), fall back to webkitdirectory input
      }
    }

    dirInputRef.current?.click();
  };

  const handleDirectoryInputChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const fileList = e.target.files;
    if (!fileList || fileList.length === 0) return;

    const entries: MountedDriveFileEntry[] = [];
    let rootLabel = 'Подключённая флешка';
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
      name: `USB / Том: ${rootLabel}`,
      size: totalSize,
      fsHint: `${entries.length} объектов`,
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
      documents: 0,
      archives: 0,
      text: 0,
      media: 0,
    };
    for (const f of results) {
      counts[f.category]++;
    }
    return counts;
  }, [results]);

  const filteredFiles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return results.filter((f) => {
      if (categoryFilter !== 'all' && f.category !== categoryFilter) return false;
      if (integrityFilter === 'intact' && f.integrity !== 'intact') return false;
      if (
        q &&
        !f.name.toLowerCase().includes(q) &&
        !f.extension.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [results, categoryFilter, integrityFilter, searchQuery]);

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
        name: f.name,
        data: f.data,
      }))
    );
    triggerBlobDownload(zipBlob, 'recovered_files.zip');
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragOver(false);
    const file = e.dataTransfer.files?.[0];
    if (file) {
      void handleLoadUserFile(file);
    }
  };

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      {/* Hidden image & USB folder pickers */}
      <input
        ref={fileInputRef}
        type="file"
        className="hidden"
        accept=".img,.dd,.raw,.iso,.bin,*"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void handleLoadUserFile(file);
          e.target.value = '';
        }}
      />
      <input
        ref={dirInputRef}
        type="file"
        className="hidden"
        multiple
        {...({ webkitdirectory: '', directory: '' } as React.InputHTMLAttributes<HTMLInputElement>)}
        onChange={(e) => void handleDirectoryInputChange(e)}
      />

      {/* Top Bar: strict 3-zone contract */}
      <header className="bg-white border-b border-slate-200">
        <div className="max-w-[1440px] mx-auto px-6 h-16 flex items-center justify-between gap-8">
          {/* Zone 1: Single-line brand wordmark */}
          <a
            href="#top"
            onClick={(e) => {
              e.preventDefault();
              setActiveTab('recovery');
            }}
            className="text-lg font-bold tracking-tight text-slate-900 whitespace-nowrap shrink-0"
          >
            ВерниФайл
          </a>

          {/* Zone 2: Clean single-line nav links */}
          <nav
            className="hidden md:flex items-center gap-7 text-sm font-medium"
            aria-label="Основная навигация"
          >
            <button
              type="button"
              onClick={() => setActiveTab('recovery')}
              className={`py-1 border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'recovery'
                  ? 'border-blue-600 text-slate-900'
                  : 'border-transparent text-slate-600 hover:text-slate-900'
              }`}
            >
              Восстановление
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('desktop')}
              className={`py-1 border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'desktop'
                  ? 'border-blue-600 text-slate-900'
                  : 'border-transparent text-slate-600 hover:text-slate-900'
              }`}
            >
              Оффлайн-версии для ПК
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('guide')}
              className={`py-1 border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'guide'
                  ? 'border-blue-600 text-slate-900'
                  : 'border-transparent text-slate-600 hover:text-slate-900'
              }`}
            >
              Памятка
            </button>
          </nav>

          {/* Zone 3: Single primary action */}
          <div className="shrink-0">
            <button
              type="button"
              onClick={() => void handleConnectUsbDrive()}
              className="px-4 py-2 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-600"
            >
              Подключить флешку
            </button>
          </div>
        </div>

        {/* Mobile navigation row */}
        <div className="md:hidden border-t border-slate-100 px-4 py-2 flex items-center gap-4 overflow-x-auto text-xs font-medium">
          <button
            type="button"
            onClick={() => setActiveTab('recovery')}
            className={`py-1 whitespace-nowrap shrink-0 ${
              activeTab === 'recovery' ? 'text-blue-600 font-semibold' : 'text-slate-600'
            }`}
          >
            Восстановление
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('desktop')}
            className={`py-1 whitespace-nowrap shrink-0 ${
              activeTab === 'desktop' ? 'text-blue-600 font-semibold' : 'text-slate-600'
            }`}
          >
            Оффлайн-версии для ПК
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('guide')}
            className={`py-1 whitespace-nowrap shrink-0 ${
              activeTab === 'guide' ? 'text-blue-600 font-semibold' : 'text-slate-600'
            }`}
          >
            Памятка
          </button>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1">
        {activeTab === 'desktop' ? (
          <DesktopBuildsView />
        ) : activeTab === 'guide' ? (
          <GuideView
            onGoToRecovery={() => setActiveTab('recovery')}
            onGoToDesktop={() => setActiveTab('desktop')}
          />
        ) : (
          <div className="max-w-[1440px] mx-auto px-6 py-6 grid grid-cols-1 lg:grid-cols-[288px_1fr] gap-6 items-start">
            {/* Left Sidebar */}
            <aside className="bg-white border border-slate-200 rounded-xl p-5 space-y-6">
              {/* Source Menu Panel */}
              <div>
                <h2 className="text-xs font-semibold text-slate-500 mb-3">
                  1. Выбор флешки или диска
                </h2>

                {/* Drive Dropdown Menu */}
                <label htmlFor="drive-select" className="sr-only">
                  Выберите подключённую флешку или образ
                </label>
                <select
                  id="drive-select"
                  disabled={isScanning || sources.length === 0}
                  value={selectedSourceId}
                  onChange={(e) => {
                    const found = sources.find((s) => s.id === e.target.value);
                    if (found) {
                      setSelectedSourceId(found.id);
                      void startScanWithSource(found);
                    }
                  }}
                  className="w-full px-3 py-2 text-xs font-medium text-slate-900 bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:border-blue-600 disabled:text-slate-400"
                >
                  {sources.length === 0 ? (
                    <option value="">Список пуст — подключите носитель</option>
                  ) : (
                    sources.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} ({formatBytes(s.size)})
                      </option>
                    ))
                  )}
                </select>

                {activeSource && (
                  <div className="mt-3 p-3.5 bg-slate-50 border border-slate-200 rounded-lg">
                    <div className="flex items-start gap-2.5">
                      {activeSource.kind === 'usb_folder' ? (
                        <Usb className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" />
                      ) : (
                        <HardDrive className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" />
                      )}
                      <div className="min-w-0">
                        <div className="text-sm font-semibold text-slate-900 truncate">
                          {activeSource.name}
                        </div>
                        <div className="text-xs text-slate-500 mt-0.5 font-mono tabular-nums">
                          {formatBytes(activeSource.size)} · {activeSource.fsHint}
                        </div>
                      </div>
                    </div>

                    <div className="mt-3 pt-3 border-t border-slate-200 flex items-center gap-2">
                      <button
                        type="button"
                        disabled={isScanning}
                        onClick={() => void startScanWithSource(activeSource)}
                        className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-50 rounded-md transition-colors whitespace-nowrap"
                      >
                        <RotateCw className="w-3.5 h-3.5" />
                        Сканировать
                      </button>
                      {activeSource.isSample && (
                        <button
                          type="button"
                          onClick={() => void handleDownloadSampleImage()}
                          className="px-2.5 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 hover:bg-slate-100 rounded-md transition-colors whitespace-nowrap"
                          title="Скачать тестовый .img файл"
                        >
                          .img
                        </button>
                      )}
                    </div>
                  </div>
                )}

                <div className="mt-3 space-y-2">
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => void handleConnectUsbDrive()}
                    className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 text-xs font-semibold text-blue-700 bg-blue-50 hover:bg-blue-100 disabled:opacity-50 rounded-lg transition-colors whitespace-nowrap"
                  >
                    <Usb className="w-3.5 h-3.5" />
                    Выбрать подключённую флешку...
                  </button>
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => fileInputRef.current?.click()}
                    className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 disabled:opacity-50 rounded-lg transition-colors whitespace-nowrap"
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    Открыть образ (.img / .dd)
                  </button>
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => void handleRunSampleDisk()}
                    className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 text-xs font-medium text-slate-600 hover:text-slate-900 bg-slate-100 hover:bg-slate-200/70 disabled:opacity-50 rounded-lg transition-colors whitespace-nowrap"
                  >
                    Тестовая флешка (1.5 МБ)
                  </button>
                </div>
              </div>

              {/* Scan Mode */}
              <div className="pt-5 border-t border-slate-200">
                <h2 className="text-xs font-semibold text-slate-500 mb-3">
                  2. Режим сканирования
                </h2>
                <div className="grid grid-cols-2 gap-1 p-1 bg-slate-100 rounded-lg">
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => setScanMode('quick')}
                    className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap ${
                      scanMode === 'quick'
                        ? 'bg-white text-slate-900 shadow-xs'
                        : 'text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    Быстрый
                  </button>
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => setScanMode('deep')}
                    className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap ${
                      scanMode === 'deep'
                        ? 'bg-white text-slate-900 shadow-xs'
                        : 'text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    Глубокий
                  </button>
                </div>
                <p className="text-xs text-slate-500 mt-2 leading-relaxed">
                  {scanMode === 'quick'
                    ? 'Проверяет корзину и список недавно удалённых файлов.'
                    : 'Ищет файлы по всей памяти, даже после очистки или форматирования.'}
                </p>
              </div>

              {/* Category Filter */}
              <div className="pt-5 border-t border-slate-200">
                <h2 className="text-xs font-semibold text-slate-500 mb-2.5">
                  3. Фильтр по типам
                </h2>
                <div className="space-y-1">
                  {CATEGORY_LABELS.map((cat) => {
                    const active = categoryFilter === cat.id;
                    return (
                      <button
                        key={cat.id}
                        type="button"
                        onClick={() => setCategoryFilter(cat.id)}
                        className={`w-full flex items-center justify-between px-3 py-2 text-xs rounded-lg transition-colors ${
                          active
                            ? 'bg-blue-50 text-blue-700 font-semibold'
                            : 'text-slate-700 hover:bg-slate-100 font-medium'
                        }`}
                      >
                        <span className="truncate">{cat.label}</span>
                        <span className="font-mono tabular-nums text-slate-500">
                          {categoryCounts[cat.id]}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Offline Native Redirect Note */}
              <div className="pt-5 border-t border-slate-200">
                <p className="text-xs text-slate-600 leading-relaxed">
                  Для прямого чтения секторов флешек без ограничений браузера используйте автономную программу для вашей ОС:
                </p>
                <button
                  type="button"
                  onClick={() => setActiveTab('desktop')}
                  className="mt-2 text-xs font-semibold text-blue-600 hover:text-blue-700 transition-colors"
                >
                  Скачать оффлайн для Windows, macOS, Linux →
                </button>
              </div>
            </aside>

            {/* Main Viewport */}
            <section className="min-w-0 space-y-5">
              {scanError && (
                <div className="bg-red-50 border border-red-200 rounded-xl px-5 py-4 flex items-center justify-between gap-4 text-sm text-red-800">
                  <div className="flex items-center gap-2.5">
                    <AlertTriangle className="w-4 h-4 text-red-600 shrink-0" />
                    <span>{scanError}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setScanError(null)}
                    className="text-xs font-semibold text-red-700 hover:text-red-900 whitespace-nowrap"
                  >
                    Скрыть
                  </button>
                </div>
              )}

              {/* Scanning Progress Banner */}
              {isScanning && scanProgress && (
                <div className="bg-white border border-slate-200 rounded-xl p-6">
                  <div className="flex flex-wrap items-center justify-between gap-4 mb-4">
                    <div>
                      <h2 className="text-base font-semibold text-slate-900">
                        Оффлайн-сканирование носителя...
                      </h2>
                      <p className="text-xs text-slate-500 mt-0.5 font-mono tabular-nums">
                        {formatBytes(scanProgress.scannedBytes)} из{' '}
                        {formatBytes(scanProgress.totalBytes)} · Найдено: {scanProgress.foundCount}
                      </p>
                    </div>

                    <div className="flex items-center gap-4">
                      <span className="text-lg font-bold font-mono tabular-nums text-blue-600">
                        {scanProgress.percent}%
                      </span>
                      <button
                        type="button"
                        onClick={handleStopScan}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg transition-colors whitespace-nowrap"
                      >
                        <Square className="w-3.5 h-3.5" />
                        Остановить
                      </button>
                    </div>
                  </div>

                  <div className="h-2 w-full bg-slate-100 rounded-full overflow-hidden">
                    <div
                      className="h-full w-full bg-blue-600 transition-transform duration-150 ease-out"
                      style={{
                        transform: `scaleX(${Math.max(0.02, scanProgress.percent / 100)})`,
                        transformOrigin: 'left',
                      }}
                    />
                  </div>
                </div>
              )}

              {/* Empty / Dropzone State */}
              {!isScanning && !summary && (
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setIsDragOver(true);
                  }}
                  onDragLeave={() => setIsDragOver(false)}
                  onDrop={handleDrop}
                  className={`bg-white border-2 border-dashed rounded-xl p-8 sm:p-14 text-center transition-colors ${
                    isDragOver
                      ? 'border-blue-600 bg-blue-50/40'
                      : 'border-slate-300 hover:border-slate-400'
                  }`}
                >
                  <div className="w-12 h-12 mx-auto mb-5 rounded-xl bg-slate-100 border border-slate-200 flex items-center justify-center">
                    <Usb className="w-5 h-5 text-slate-700" />
                  </div>

                  <h1 className="text-2xl sm:text-3xl font-bold text-slate-900 tracking-tight text-balance max-w-xl mx-auto">
                    Простое восстановление удалённых файлов
                  </h1>
                  <p className="text-sm sm:text-base text-slate-600 mt-3 max-w-xl mx-auto leading-relaxed">
                    Работает полностью без интернета. Подключите флешку и выберите её в меню, перетащите файл образа диска или проверьте работу на встроенной тестовой флешке.
                  </p>

                  <div className="mt-7 flex flex-wrap items-center justify-center gap-3">
                    <button
                      type="button"
                      onClick={() => void handleConnectUsbDrive()}
                      className="px-6 py-3 text-sm font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-600"
                    >
                      Выбрать подключённую флешку
                    </button>
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      className="px-5 py-3 text-sm font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 rounded-lg transition-colors whitespace-nowrap shrink-0"
                    >
                      Открыть образ диска
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleRunSampleDisk()}
                      className="px-5 py-3 text-sm font-medium text-slate-600 bg-slate-100 hover:bg-slate-200/80 rounded-lg transition-colors whitespace-nowrap shrink-0"
                    >
                      Проверить на тестовой флешке
                    </button>
                  </div>

                  <div className="mt-8 pt-6 border-t border-slate-100 grid grid-cols-1 sm:grid-cols-3 gap-4 text-left max-w-2xl mx-auto">
                    <div>
                      <div className="text-xs font-semibold text-slate-900">1. Выберите носитель</div>
                      <div className="text-xs text-slate-500 mt-1">Подключённую флешку или сохранённый образ диска.</div>
                    </div>
                    <div>
                      <div className="text-xs font-semibold text-slate-900">2. Подождите поиск</div>
                      <div className="text-xs text-slate-500 mt-1">Утилита проверит память локально без отправки в сеть.</div>
                    </div>
                    <div>
                      <div className="text-xs font-semibold text-slate-900">3. Сохраните файлы</div>
                      <div className="text-xs text-slate-500 mt-1">Скачайте нужные фото и документы на другой диск.</div>
                    </div>
                  </div>
                </div>
              )}

              {/* Results State */}
              {!isScanning && summary && (
                <>
                  {/* 4-Column Summary Strip */}
                  <div className="bg-white border border-slate-200 rounded-xl grid grid-cols-2 md:grid-cols-4 divide-y md:divide-y-0 md:divide-x divide-slate-200">
                    <div className="p-5">
                      <div className="text-xs text-slate-500">Найдено файлов</div>
                      <div className="text-2xl font-bold font-mono tabular-nums text-slate-900 mt-1">
                        {summary.totalFound}
                      </div>
                    </div>
                    <div className="p-5">
                      <div className="text-xs text-slate-500">Целых файлов</div>
                      <div className="text-2xl font-bold font-mono tabular-nums text-green-700 mt-1">
                        {summary.intactCount}
                      </div>
                    </div>
                    <div className="p-5">
                      <div className="text-xs text-slate-500">Частичных</div>
                      <div className="text-2xl font-bold font-mono tabular-nums text-amber-700 mt-1">
                        {summary.partialCount}
                      </div>
                    </div>
                    <div className="p-5">
                      <div className="text-xs text-slate-500">
                        Объём · {summary.durationMs} мс
                      </div>
                      <div className="text-2xl font-bold font-mono tabular-nums text-slate-900 mt-1">
                        {formatBytes(summary.totalRecoverableBytes)}
                      </div>
                    </div>
                  </div>

                  {/* Table & Toolbar Container */}
                  <div className="bg-white border border-slate-200 rounded-xl overflow-hidden">
                    <div className="p-4 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-3 flex-1 min-w-[220px]">
                        <div className="relative flex-1 max-w-xs">
                          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                          <input
                            type="text"
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            placeholder="Поиск по имени или формату..."
                            className="w-full pl-9 pr-3 py-2 text-xs bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:border-blue-600 focus:bg-white transition-colors"
                          />
                        </div>

                        <div className="inline-flex items-center gap-1 p-1 bg-slate-100 rounded-lg">
                          <button
                            type="button"
                            onClick={() => setIntegrityFilter('all')}
                            className={`px-3 py-1 text-xs font-medium rounded-md transition-colors whitespace-nowrap ${
                              integrityFilter === 'all'
                                ? 'bg-white text-slate-900 shadow-xs'
                                : 'text-slate-600 hover:text-slate-900'
                            }`}
                          >
                            Все
                          </button>
                          <button
                            type="button"
                            onClick={() => setIntegrityFilter('intact')}
                            className={`px-3 py-1 text-xs font-medium rounded-md transition-colors whitespace-nowrap ${
                              integrityFilter === 'intact'
                                ? 'bg-white text-slate-900 shadow-xs'
                                : 'text-slate-600 hover:text-slate-900'
                            }`}
                          >
                            Только целые
                          </button>
                        </div>
                      </div>

                      <button
                        type="button"
                        disabled={selectedIds.size === 0}
                        onClick={handleDownloadSelected}
                        className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 disabled:bg-slate-300 disabled:text-slate-500 rounded-lg transition-colors whitespace-nowrap shrink-0"
                      >
                        <Download className="w-3.5 h-3.5" />
                        Восстановить выбранные ({selectedIds.size})
                      </button>
                    </div>

                    {filteredFiles.length === 0 ? (
                      <div className="p-12 text-center">
                        <p className="text-sm font-medium text-slate-900">
                          По выбранным фильтрам файлы не найдены
                        </p>
                        <button
                          type="button"
                          onClick={() => {
                            setCategoryFilter('all');
                            setIntegrityFilter('all');
                            setSearchQuery('');
                          }}
                          className="mt-3 px-4 py-2 text-xs font-semibold text-blue-600 hover:text-blue-700"
                        >
                          Сбросить фильтры
                        </button>
                      </div>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left border-collapse">
                          <thead>
                            <tr className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-500">
                              <th className="py-2.5 pl-4 pr-2 w-10">
                                <input
                                  type="checkbox"
                                  checked={allVisibleSelected}
                                  onChange={toggleSelectAllVisible}
                                  aria-label="Выбрать все видимые файлы"
                                  className="w-4 h-4 rounded border-slate-300 text-blue-600 focus:ring-blue-600"
                                />
                              </th>
                              <th className="py-2.5 px-3">Имя файла</th>
                              <th className="py-2.5 px-3">Состояние</th>
                              <th className="py-2.5 px-3 text-right">Размер</th>
                              <th className="py-2.5 pl-3 pr-4 text-right">Действия</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 text-sm">
                            {filteredFiles.map((file) => {
                              const Icon = getCategoryIcon(file.category);
                              const checked = selectedIds.has(file.id);
                              return (
                                <tr
                                  key={file.id}
                                  className={`h-11 transition-colors ${
                                    checked ? 'bg-blue-50/35' : 'hover:bg-slate-50'
                                  }`}
                                >
                                  <td className="pl-4 pr-2">
                                    <input
                                      type="checkbox"
                                      checked={checked}
                                      onChange={() => toggleSelectOne(file.id)}
                                      aria-label={`Выбрать ${file.name}`}
                                      className="w-4 h-4 rounded border-slate-300 text-blue-600 focus:ring-blue-600"
                                    />
                                  </td>
                                  <td className="px-3 py-2">
                                    <div className="flex items-center gap-2.5 min-w-0">
                                      <Icon className="w-4 h-4 text-slate-400 shrink-0" />
                                      <div className="min-w-0">
                                        <div className="font-medium text-slate-900 truncate max-w-[280px]">
                                          {file.name}
                                        </div>
                                        <div className="text-xs text-slate-500 truncate max-w-[340px]">
                                          {file.extension.toUpperCase()} · {getMethodLabel(file.sourceMethod)}
                                          {file.relativePath ? ` · ${file.relativePath}` : ''}
                                        </div>
                                      </div>
                                    </div>
                                  </td>
                                  <td className="px-3 py-2 whitespace-nowrap">
                                    {file.integrity === 'intact' ? (
                                      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-green-700">
                                        <CheckCircle2 className="w-3.5 h-3.5" />
                                        Целый
                                      </span>
                                    ) : (
                                      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-amber-700">
                                        <AlertTriangle className="w-3.5 h-3.5" />
                                        Частичный
                                      </span>
                                    )}
                                  </td>
                                  <td className="px-3 py-2 text-right font-mono text-xs text-slate-700 tabular-nums whitespace-nowrap">
                                    {formatBytes(file.size)}
                                  </td>
                                  <td className="pl-3 pr-4 py-2 text-right whitespace-nowrap">
                                    <div className="inline-flex items-center gap-1.5">
                                      <button
                                        type="button"
                                        onClick={() => setPreviewFile(file)}
                                        className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:text-slate-900 bg-slate-100 hover:bg-slate-200/80 rounded-md transition-colors"
                                        title="Открыть предпросмотр"
                                      >
                                        <Eye className="w-3.5 h-3.5" />
                                        <span className="hidden sm:inline">Открыть</span>
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => handleDownloadSingle(file)}
                                        className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-blue-700 hover:text-blue-800 bg-blue-50 hover:bg-blue-100 rounded-md transition-colors"
                                        title="Сохранить этот файл"
                                      >
                                        <Download className="w-3.5 h-3.5" />
                                        <span className="hidden sm:inline">Сохранить</span>
                                      </button>
                                    </div>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </>
              )}
            </section>
          </div>
        )}
      </main>

      {/* Quiet Footer */}
      <footer className="border-t border-slate-200 bg-white mt-10">
        <div className="max-w-[1440px] mx-auto px-6 py-4 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-500">
          <span>ВерниФайл · Полностью оффлайн · Внешние сетевые запросы заблокированы</span>
          <div className="flex items-center gap-4">
            <button
              type="button"
              onClick={() => setActiveTab('desktop')}
              className="hover:text-slate-900 transition-colors"
            >
              Windows · macOS · Linux
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('guide')}
              className="hover:text-slate-900 transition-colors"
            >
              Правила безопасности
            </button>
          </div>
        </div>
      </footer>

      {/* File Preview Modal */}
      <FilePreviewModal
        file={previewFile}
        onClose={() => setPreviewFile(null)}
        onDownload={handleDownloadSingle}
      />
    </div>
  );
}
