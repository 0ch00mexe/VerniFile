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
  { id: 'images', label: 'Фото / Скрины / Картинки' },
  { id: 'videos', label: 'Видео и ролики' },
  { id: 'documents', label: 'Документы' },
  { id: 'archives', label: 'Архивы' },
  { id: 'audio', label: 'Аудио' },
  { id: 'text', label: 'Текст' },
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
      return 'Удалённый файл';
    case 'trash_dir':
      return 'Найден в корзине';
    case 'mounted_file':
      return 'Файл на носителе';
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
        'Файл больше 256 МБ. Для дисков, SSD и телефонов скачайте оффлайн-версию ВерниФайл v4.0 для Windows, macOS или Linux.'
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
          fsHint: `${entries.length} объектов`,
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
    triggerBlobDownload(zipBlob, 'VerniFile_v4_Recovered.zip');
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
    <div className="min-h-screen flex flex-col bg-[#0B1120] text-slate-100">
      {/* Hidden image & folder pickers */}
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
      <header className="bg-[#111827] border-b border-slate-800">
        <div className="max-w-[1440px] mx-auto px-6 h-16 flex items-center justify-between gap-8">
          <a
            href="#top"
            onClick={(e) => {
              e.preventDefault();
              setActiveTab('recovery');
            }}
            className="text-lg font-bold tracking-tight text-slate-100 whitespace-nowrap shrink-0"
          >
            ВерниФайл
          </a>

          <nav
            className="hidden md:flex items-center gap-7 text-sm font-medium"
            aria-label="Основная навигация"
          >
            <button
              type="button"
              onClick={() => setActiveTab('recovery')}
              className={`py-1 border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'recovery'
                  ? 'border-blue-500 text-slate-100'
                  : 'border-transparent text-slate-400 hover:text-slate-100'
              }`}
            >
              Восстановление
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('desktop')}
              className={`py-1 border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'desktop'
                  ? 'border-blue-500 text-slate-100'
                  : 'border-transparent text-slate-400 hover:text-slate-100'
              }`}
            >
              Оффлайн-версии v4
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('guide')}
              className={`py-1 border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'guide'
                  ? 'border-blue-500 text-slate-100'
                  : 'border-transparent text-slate-400 hover:text-slate-100'
              }`}
            >
              Памятка
            </button>
          </nav>

          <div className="shrink-0">
            <button
              type="button"
              onClick={() => setActiveTab('desktop')}
              className="px-4 py-2 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-500 rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-500"
            >
              Скачать v4.0
            </button>
          </div>
        </div>

        {/* Mobile navigation row */}
        <div className="md:hidden border-t border-slate-800 px-4 py-2 flex items-center gap-4 overflow-x-auto text-xs font-medium">
          <button
            type="button"
            onClick={() => setActiveTab('recovery')}
            className={`py-1 whitespace-nowrap shrink-0 ${
              activeTab === 'recovery' ? 'text-blue-400 font-semibold' : 'text-slate-400'
            }`}
          >
            Восстановление
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('desktop')}
            className={`py-1 whitespace-nowrap shrink-0 ${
              activeTab === 'desktop' ? 'text-blue-400 font-semibold' : 'text-slate-400'
            }`}
          >
            Оффлайн-версии v4
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('guide')}
            className={`py-1 whitespace-nowrap shrink-0 ${
              activeTab === 'guide' ? 'text-blue-400 font-semibold' : 'text-slate-400'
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
          <div className="max-w-[1440px] mx-auto px-6 py-6 grid grid-cols-1 lg:grid-cols-[296px_1fr] gap-6 items-start">
            {/* Left Sidebar */}
            <aside className="bg-[#111827] border border-slate-800 rounded-xl p-5 space-y-6">
              {/* Source Menu Panel */}
              <div>
                <h2 className="text-xs font-semibold text-slate-400 mb-3">
                  1. Выбор телефона, флешки или диска
                </h2>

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
                  className="w-full px-3 py-2 text-xs font-medium text-slate-100 bg-slate-800/80 border border-slate-700 rounded-lg focus:outline-none focus:border-blue-500 disabled:text-slate-500"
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
                  <div className="mt-3 p-3.5 bg-slate-900 border border-slate-800 rounded-lg">
                    <div className="flex items-start gap-2.5">
                      {activeSource.kind === 'usb_folder' ? (
                        <Usb className="w-4 h-4 text-blue-400 shrink-0 mt-0.5" />
                      ) : (
                        <HardDrive className="w-4 h-4 text-blue-400 shrink-0 mt-0.5" />
                      )}
                      <div className="min-w-0">
                        <div className="text-sm font-semibold text-slate-100 truncate">
                          {activeSource.name}
                        </div>
                        <div className="text-xs text-slate-400 mt-0.5 font-mono tabular-nums">
                          {formatBytes(activeSource.size)} · {activeSource.fsHint}
                        </div>
                      </div>
                    </div>

                    <div className="mt-3 pt-3 border-t border-slate-800 flex items-center gap-2">
                      <button
                        type="button"
                        disabled={isScanning}
                        onClick={() => void startScanWithSource(activeSource)}
                        className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-500 disabled:opacity-50 rounded-md transition-colors whitespace-nowrap"
                      >
                        <RotateCw className="w-3.5 h-3.5" />
                        Сканировать
                      </button>
                      {activeSource.isSample && (
                        <button
                          type="button"
                          onClick={() => void handleDownloadSampleImage()}
                          className="px-2.5 py-1.5 text-xs font-medium text-slate-300 bg-slate-800 border border-slate-700 hover:bg-slate-700 rounded-md transition-colors whitespace-nowrap"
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
                    onClick={() => void handleConnectFolderSource('USB / Флешка')}
                    className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 text-xs font-semibold text-blue-300 bg-blue-950/70 border border-blue-800/70 hover:bg-blue-900/60 disabled:opacity-50 rounded-lg transition-colors whitespace-nowrap"
                  >
                    <Usb className="w-3.5 h-3.5" />
                    Выбрать подключённую флешку
                  </button>
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => void handleConnectFolderSource('Телефон')}
                    className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 text-xs font-semibold text-slate-200 bg-slate-800/80 border border-slate-700 hover:bg-slate-800 disabled:opacity-50 rounded-lg transition-colors whitespace-nowrap"
                  >
                    <Smartphone className="w-3.5 h-3.5" />
                    Восстановить с телефона
                  </button>
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => fileInputRef.current?.click()}
                    className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 text-xs font-semibold text-slate-200 bg-slate-800/80 border border-slate-700 hover:bg-slate-800 disabled:opacity-50 rounded-lg transition-colors whitespace-nowrap"
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    Открыть образ (.img / .dd)
                  </button>
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => void handleRunSampleDisk()}
                    className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 text-xs font-medium text-slate-400 hover:text-slate-100 bg-slate-900 hover:bg-slate-800 disabled:opacity-50 rounded-lg transition-colors whitespace-nowrap"
                  >
                    Тестовая флешка (фото + видео)
                  </button>
                </div>
              </div>

              {/* Scan Mode */}
              <div className="pt-5 border-t border-slate-800">
                <h2 className="text-xs font-semibold text-slate-400 mb-3">
                  2. Режим сканирования
                </h2>
                <div className="grid grid-cols-2 gap-1 p-1 bg-[#0B1120] border border-slate-800 rounded-lg">
                  <button
                    type="button"
                    disabled={isScanning}
                    onClick={() => setScanMode('quick')}
                    className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap ${
                      scanMode === 'quick'
                        ? 'bg-slate-800 text-slate-100'
                        : 'text-slate-400 hover:text-slate-200'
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
                        ? 'bg-slate-800 text-slate-100'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    Глубокий
                  </button>
                </div>
                <p className="text-xs text-slate-400 mt-2 leading-relaxed">
                  {scanMode === 'quick'
                    ? 'Проверяет корзину, фото, скриншоты, видео и удалённые записи, отсеивая битые фрагменты.'
                    : 'Полный побайтовый поиск с проверкой структуры каждого файла.'}
                </p>
              </div>

              {/* Category Filter */}
              <div className="pt-5 border-t border-slate-800">
                <h2 className="text-xs font-semibold text-slate-400 mb-2.5">
                  3. Фильтр по типам
                </h2>
                <div className="space-y-1">
                  {CATEGORY_LABELS.map((cat) => {
                    const active = categoryFilter === cat.id;
                    return (
                      <button
                        key={cat.id}
                        type="button"
                        onClick={() => {
                          setCategoryFilter(cat.id);
                          setFolderFilter('all');
                        }}
                        className={`w-full flex items-center justify-between px-3 py-2 text-xs rounded-lg transition-colors ${
                          active
                            ? 'bg-blue-950/80 text-blue-300 font-semibold'
                            : 'text-slate-300 hover:bg-slate-800/70 font-medium'
                        }`}
                      >
                        <span className="truncate">{cat.label}</span>
                        <span className="font-mono tabular-nums text-slate-400">
                          {categoryCounts[cat.id]}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Desktop v4 Link */}
              <div className="pt-5 border-t border-slate-800">
                <p className="text-xs text-slate-400 leading-relaxed">
                  Для телефонов Android (кэш Telegram/WhatsApp/VK, автопереподключение по USB), дисков на 1 ТБ+ и 4K-видео до 64 ГБ скачайте Версию 4.0 для ПК:
                </p>
                <button
                  type="button"
                  onClick={() => setActiveTab('desktop')}
                  className="mt-2 text-xs font-semibold text-blue-400 hover:text-blue-300 transition-colors"
                >
                  Скачать ВерниФайл v4.0 (Windows / macOS / Linux) →
                </button>
              </div>
            </aside>

            {/* Main Viewport */}
            <section className="min-w-0 space-y-5">
              {scanError && (
                <div className="bg-red-950/60 border border-red-800/80 rounded-xl px-5 py-4 flex items-center justify-between gap-4 text-sm text-red-200">
                  <div className="flex items-center gap-2.5">
                    <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
                    <span>{scanError}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setScanError(null)}
                    className="text-xs font-semibold text-red-300 hover:text-red-100 whitespace-nowrap"
                  >
                    Скрыть
                  </button>
                </div>
              )}

              {/* Scanning Progress Banner */}
              {isScanning && scanProgress && (
                <div className="bg-[#111827] border border-slate-800 rounded-xl p-6">
                  <div className="flex flex-wrap items-center justify-between gap-4 mb-4">
                    <div>
                      <h2 className="text-base font-semibold text-slate-100">
                        Оффлайн-сканирование носителя...
                      </h2>
                      <p className="text-xs text-slate-400 mt-0.5 font-mono tabular-nums">
                        {formatBytes(scanProgress.scannedBytes)} из{' '}
                        {formatBytes(scanProgress.totalBytes)} · Целых: {scanProgress.foundCount} · Отсеяно битых: {scanProgress.skippedBroken}
                      </p>
                    </div>

                    <div className="flex items-center gap-4">
                      <span className="text-lg font-bold font-mono tabular-nums text-blue-400">
                        {scanProgress.percent}%
                      </span>
                      <button
                        type="button"
                        onClick={handleStopScan}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-slate-200 bg-slate-800 hover:bg-slate-700 rounded-lg transition-colors whitespace-nowrap"
                      >
                        <Square className="w-3.5 h-3.5" />
                        Остановить
                      </button>
                    </div>
                  </div>

                  <div className="h-2 w-full bg-slate-800 rounded-full overflow-hidden">
                    <div
                      className="h-full w-full bg-blue-500 transition-transform duration-150 ease-out"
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
                  className={`bg-[#111827] border-2 border-dashed rounded-xl p-8 sm:p-14 text-center transition-colors ${
                    isDragOver
                      ? 'border-blue-500 bg-blue-950/30'
                      : 'border-slate-800 hover:border-slate-700'
                  }`}
                >
                  <div className="w-12 h-12 mx-auto mb-5 rounded-xl bg-slate-800/80 border border-slate-700 flex items-center justify-center">
                    <Usb className="w-5 h-5 text-blue-400" />
                  </div>

                  <h1 className="text-2xl sm:text-3xl font-bold text-slate-100 tracking-tight text-balance max-w-xl mx-auto">
                    ВерниФайл 4.0 — восстановление с умной сортировкой
                  </h1>
                  <p className="text-sm sm:text-base text-slate-400 mt-3 max-w-xl mx-auto leading-relaxed">
                    Полностью оффлайн. Находит целые фото, видео, документы и кэш мессенджеров (Telegram, WhatsApp, VK) и сразу раскладывает Фото с камеры, Скриншоты, Картинки и Видео в разные папки.
                  </p>

                  <div className="mt-7 flex flex-wrap items-center justify-center gap-3">
                    <button
                      type="button"
                      onClick={() => void handleConnectFolderSource('USB / Флешка')}
                      className="px-6 py-3 text-sm font-semibold text-white bg-blue-600 hover:bg-blue-500 rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-500"
                    >
                      Выбрать подключённую флешку
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleConnectFolderSource('Телефон')}
                      className="px-5 py-3 text-sm font-semibold text-slate-200 bg-slate-800 border border-slate-700 hover:bg-slate-700 rounded-lg transition-colors whitespace-nowrap shrink-0"
                    >
                      Восстановить с телефона
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleRunSampleDisk()}
                      className="px-5 py-3 text-sm font-medium text-slate-300 bg-slate-900 border border-slate-800 hover:bg-slate-800 rounded-lg transition-colors whitespace-nowrap shrink-0"
                    >
                      Проверить на тестовой флешке
                    </button>
                  </div>

                  <div className="mt-9 pt-6 border-t border-slate-800 grid grid-cols-1 sm:grid-cols-3 gap-5 text-left max-w-2xl mx-auto">
                    <div>
                      <div className="text-xs font-semibold text-slate-100">1. Умные папки v4.0</div>
                      <div className="text-xs text-slate-400 mt-1">Скриншоты, картинки, фото с камеры, записи экрана и мессенджеры больше не в куче.</div>
                    </div>
                    <div>
                      <div className="text-xs font-semibold text-slate-100">2. Кэш Android и TG</div>
                      <div className="text-xs text-slate-400 mt-1">Настольная v4.0 сразу заходит в кэш Telegram, WhatsApp, VK и Viber на телефоне.</div>
                    </div>
                    <div>
                      <div className="text-xs font-semibold text-slate-100">3. Без потерь при обрыве</div>
                      <div className="text-xs text-slate-400 mt-1">При отходе кабеля журнал сохраняется, а уже спасённые файлы не скачиваются повторно.</div>
                    </div>
                  </div>
                </div>
              )}

              {/* Results State */}
              {!isScanning && summary && (
                <>
                  {summary.completedCleanly && (
                    <div className="bg-emerald-950/50 border border-emerald-700/70 rounded-xl px-5 py-4 flex flex-wrap items-center justify-between gap-4">
                      <div className="flex items-center gap-3">
                        <div className="w-8 h-8 rounded-full bg-emerald-600 text-white flex items-center justify-center shrink-0">
                          <CheckCircle2 className="w-5 h-5" />
                        </div>
                        <div>
                          <div className="text-sm font-bold text-emerald-100">
                            Восстановление полностью завершено
                          </div>
                          <div className="text-xs text-emerald-300/90 mt-0.5 tabular-nums">
                            Найдено целых файлов: {summary.intactCount} · Папок: {availableFolders.length} · Отсеяно битых: {summary.skippedBroken}
                          </div>
                        </div>
                      </div>

                      <button
                        type="button"
                        disabled={selectedIds.size === 0}
                        onClick={handleDownloadSelected}
                        className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 rounded-lg transition-colors whitespace-nowrap shrink-0"
                      >
                        <Download className="w-3.5 h-3.5" />
                        Скачать по папкам ({selectedIds.size})
                      </button>
                    </div>
                  )}

                  {/* 4-Column Summary Strip */}
                  <div className="bg-[#111827] border border-slate-800 rounded-xl grid grid-cols-2 md:grid-cols-4 divide-y md:divide-y-0 md:divide-x divide-slate-800">
                    <div className="p-5">
                      <div className="text-xs text-slate-400">Целых файлов</div>
                      <div className="text-2xl font-bold font-mono tabular-nums text-emerald-400 mt-1">
                        {summary.intactCount}
                      </div>
                    </div>
                    <div className="p-5">
                      <div className="text-xs text-slate-400">Отсеяно битых</div>
                      <div className="text-2xl font-bold font-mono tabular-nums text-slate-300 mt-1">
                        {summary.skippedBroken}
                      </div>
                    </div>
                    <div className="p-5">
                      <div className="text-xs text-slate-400">Умных папок</div>
                      <div className="text-2xl font-bold font-mono tabular-nums text-slate-100 mt-1">
                        {availableFolders.length}
                      </div>
                    </div>
                    <div className="p-5">
                      <div className="text-xs text-slate-400">
                        Объём · {summary.durationMs} мс
                      </div>
                      <div className="text-2xl font-bold font-mono tabular-nums text-slate-100 mt-1">
                        {formatBytes(summary.totalRecoverableBytes)}
                      </div>
                    </div>
                  </div>

                  {/* Sorted Folders Strip */}
                  {availableFolders.length > 0 && (
                    <div className="bg-[#111827] border border-slate-800 rounded-xl p-4">
                      <div className="text-xs font-semibold text-slate-400 mb-2.5">
                        Умная сортировка по папкам
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setFolderFilter('all')}
                          className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg transition-colors whitespace-nowrap ${
                            folderFilter === 'all'
                              ? 'bg-blue-600 text-white'
                              : 'bg-slate-800/80 text-slate-300 hover:bg-slate-800'
                          }`}
                        >
                          Все папки ({results.length})
                        </button>
                        {availableFolders.map(([folder, count]) => (
                          <button
                            key={folder}
                            type="button"
                            onClick={() => setFolderFilter(folder)}
                            className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg transition-colors whitespace-nowrap ${
                              folderFilter === folder
                                ? 'bg-blue-600 text-white'
                                : 'bg-slate-800/80 text-slate-300 hover:bg-slate-800'
                            }`}
                          >
                            <Folder className="w-3.5 h-3.5 opacity-80" />
                            <span>{folder}</span>
                            <span className="font-mono opacity-80">({count})</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Table & Toolbar Container */}
                  <div className="bg-[#111827] border border-slate-800 rounded-xl overflow-hidden">
                    <div className="p-4 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
                      <div className="relative flex-1 min-w-[220px] max-w-sm">
                        <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                        <input
                          type="text"
                          value={searchQuery}
                          onChange={(e) => setSearchQuery(e.target.value)}
                          placeholder="Поиск по имени, формату или папке..."
                          className="w-full pl-9 pr-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 bg-slate-900 border border-slate-700 rounded-lg focus:outline-none focus:border-blue-500 transition-colors"
                        />
                      </div>

                      <button
                        type="button"
                        disabled={selectedIds.size === 0}
                        onClick={handleDownloadSelected}
                        className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-500 rounded-lg transition-colors whitespace-nowrap shrink-0"
                      >
                        <Download className="w-3.5 h-3.5" />
                        Восстановить выбранные по папкам ({selectedIds.size})
                      </button>
                    </div>

                    {filteredFiles.length === 0 ? (
                      <div className="p-12 text-center">
                        <p className="text-sm font-medium text-slate-200">
                          По выбранным фильтрам файлы не найдены
                        </p>
                        <button
                          type="button"
                          onClick={() => {
                            setCategoryFilter('all');
                            setFolderFilter('all');
                            setSearchQuery('');
                          }}
                          className="mt-3 px-4 py-2 text-xs font-semibold text-blue-400 hover:text-blue-300"
                        >
                          Сбросить фильтры
                        </button>
                      </div>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left border-collapse">
                          <thead>
                            <tr className="border-b border-slate-800 bg-slate-900/70 text-xs font-medium text-slate-400">
                              <th className="py-2.5 pl-4 pr-2 w-10">
                                <input
                                  type="checkbox"
                                  checked={allVisibleSelected}
                                  onChange={toggleSelectAllVisible}
                                  aria-label="Выбрать все видимые файлы"
                                  className="w-4 h-4 rounded border-slate-600 bg-slate-800 text-blue-500 focus:ring-blue-500"
                                />
                              </th>
                              <th className="py-2.5 px-3">Имя файла</th>
                              <th className="py-2.5 px-3">Папка назначения</th>
                              <th className="py-2.5 px-3">Состояние</th>
                              <th className="py-2.5 px-3 text-right">Размер</th>
                              <th className="py-2.5 pl-3 pr-4 text-right">Действия</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-800/70 text-sm">
                            {filteredFiles.map((file) => {
                              const Icon = getCategoryIcon(file.category);
                              const checked = selectedIds.has(file.id);
                              return (
                                <tr
                                  key={file.id}
                                  className={`h-11 transition-colors ${
                                    checked ? 'bg-blue-950/35' : 'hover:bg-slate-800/40'
                                  }`}
                                >
                                  <td className="pl-4 pr-2">
                                    <input
                                      type="checkbox"
                                      checked={checked}
                                      onChange={() => toggleSelectOne(file.id)}
                                      aria-label={`Выбрать ${file.name}`}
                                      className="w-4 h-4 rounded border-slate-600 bg-slate-800 text-blue-500 focus:ring-blue-500"
                                    />
                                  </td>
                                  <td className="px-3 py-2">
                                    <div className="flex items-center gap-2.5 min-w-0">
                                      <Icon className="w-4 h-4 text-slate-500 shrink-0" />
                                      <div className="min-w-0">
                                        <div className="font-medium text-slate-100 truncate max-w-[260px]">
                                          {file.name}
                                        </div>
                                        <div className="text-xs text-slate-400 truncate max-w-[300px]">
                                          {file.extension.toUpperCase()} · {getMethodLabel(file.sourceMethod)}
                                        </div>
                                      </div>
                                    </div>
                                  </td>
                                  <td className="px-3 py-2 text-xs text-slate-300 whitespace-nowrap font-mono">
                                    {file.folderPath}/
                                  </td>
                                  <td className="px-3 py-2 whitespace-nowrap">
                                    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-emerald-400">
                                      <CheckCircle2 className="w-3.5 h-3.5" />
                                      Целый
                                    </span>
                                  </td>
                                  <td className="px-3 py-2 text-right font-mono text-xs text-slate-300 tabular-nums whitespace-nowrap">
                                    {formatBytes(file.size)}
                                  </td>
                                  <td className="pl-3 pr-4 py-2 text-right whitespace-nowrap">
                                    <div className="inline-flex items-center gap-1.5">
                                      <button
                                        type="button"
                                        onClick={() => setPreviewFile(file)}
                                        className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-slate-300 hover:text-white bg-slate-800 hover:bg-slate-700 rounded-md transition-colors"
                                        title="Открыть предпросмотр"
                                      >
                                        <Eye className="w-3.5 h-3.5" />
                                        <span className="hidden sm:inline">Открыть</span>
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => handleDownloadSingle(file)}
                                        className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-blue-300 hover:text-blue-200 bg-blue-950/70 hover:bg-blue-900/70 rounded-md transition-colors"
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
      <footer className="border-t border-slate-800 bg-[#111827] mt-10">
        <div className="max-w-[1440px] mx-auto px-6 py-4 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-400">
          <span>ВерниФайл v4.0 · Полностью оффлайн · Внешние сетевые запросы заблокированы</span>
          <div className="flex items-center gap-4">
            <button
              type="button"
              onClick={() => setActiveTab('desktop')}
              className="hover:text-slate-100 transition-colors"
            >
              Windows · macOS · Linux
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('guide')}
              className="hover:text-slate-100 transition-colors"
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
