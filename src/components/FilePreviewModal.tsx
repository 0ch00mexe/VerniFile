import React, { useEffect, useMemo, useState } from 'react';
import { X, Download, CheckCircle2, AlertTriangle } from 'lucide-react';
import { RecoveredFile, formatBytes } from '../utils/recoveryEngine';

interface FilePreviewModalProps {
  file: RecoveredFile | null;
  onClose: () => void;
  onDownload: (file: RecoveredFile) => void;
}

function buildHexLines(data: Uint8Array, limit = 512): string[] {
  const slice = data.subarray(0, Math.min(data.length, limit));
  const lines: string[] = [];
  for (let offset = 0; offset < slice.length; offset += 16) {
    const row = slice.subarray(offset, offset + 16);
    const addr = offset.toString(16).padStart(6, '0').toUpperCase();
    const hexParts: string[] = [];
    let ascii = '';
    for (let i = 0; i < 16; i++) {
      if (i < row.length) {
        const b = row[i];
        hexParts.push(b.toString(16).padStart(2, '0').toUpperCase());
        ascii += b >= 0x20 && b <= 0x7e ? String.fromCharCode(b) : '.';
      } else {
        hexParts.push('  ');
        ascii += ' ';
      }
    }
    lines.push(`${addr}  ${hexParts.slice(0, 8).join(' ')}  ${hexParts.slice(8).join(' ')}  |${ascii}|`);
  }
  return lines;
}

export const FilePreviewModal: React.FC<FilePreviewModalProps> = ({
  file,
  onClose,
  onDownload,
}) => {
  const [viewTab, setViewTab] = useState<'preview' | 'hex'>('preview');

  const blobUrl = useMemo(() => {
    if (!file) return null;
    const blob = new Blob([file.data as unknown as BlobPart], { type: file.mimeType });
    return URL.createObjectURL(blob);
  }, [file]);

  useEffect(() => {
    return () => {
      if (blobUrl) URL.revokeObjectURL(blobUrl);
    };
  }, [blobUrl]);

  useEffect(() => {
    setViewTab('preview');
  }, [file?.id]);

  useEffect(() => {
    if (!file) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [file, onClose]);

  const textPreview = useMemo(() => {
    if (!file) return '';
    if (file.extension === 'txt' || file.extension === 'json' || file.extension === 'svg') {
      const decoder = new TextDecoder('utf-8', { fatal: false });
      return decoder.decode(file.data.subarray(0, 32768));
    }
    return '';
  }, [file]);

  const hexLines = useMemo(() => {
    if (!file) return [];
    return buildHexLines(file.data, 512);
  }, [file]);

  if (!file) return null;

  const isImage = ['png', 'jpg', 'jpeg', 'gif', 'svg', 'webp'].includes(file.extension);
  const isVideo = ['mp4', 'mov', 'webm'].includes(file.extension);
  const isText = ['txt', 'json'].includes(file.extension);
  const isPdf = file.extension === 'pdf';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="preview-modal-title"
    >
      <div
        className="w-full max-w-3xl c33-card overflow-hidden flex flex-col max-h-[88vh]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Terminal title bar */}
        <div className="flex items-center justify-between gap-4 px-5 py-3 bg-[var(--text-heading)] text-[var(--bg-main)]">
          <div className="min-w-0">
            <h3
              id="preview-modal-title"
              className="text-sm font-bold truncate uppercase"
            >
              INSPECT // {file.name}
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 hover:opacity-70 transition-opacity cursor-pointer"
            aria-label="Закрыть предпросмотр"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Metadata bar */}
        <div className="px-5 py-3 border-b border-dashed border-[var(--border-light)] flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)] tabular-nums">
          <span className="text-[var(--text-heading)] font-bold">{file.folderPath}/</span>
          <span aria-hidden="true">·</span>
          <span>{file.extension.toUpperCase()}</span>
          <span aria-hidden="true">·</span>
          <span>{formatBytes(file.size)}</span>
          <span aria-hidden="true">·</span>
          <span className="inline-flex items-center gap-1 font-bold text-[var(--text-heading)]">
            {file.integrity === 'intact' ? (
              <>
                <CheckCircle2 className="w-3.5 h-3.5" />
                ЦЕЛЫЙ
              </>
            ) : (
              <>
                <AlertTriangle className="w-3.5 h-3.5" />
                ЧАСТИЧНЫЙ
              </>
            )}
          </span>
        </div>

        {/* Tabs & download */}
        <div className="flex items-center justify-between px-5 py-2.5 bg-[var(--bg-surface-elevated)] border-b border-[var(--text-heading)]">
          <div className="inline-flex border border-[var(--text-heading)] bg-[var(--bg-main)]">
            <button
              type="button"
              onClick={() => setViewTab('preview')}
              className={`px-3.5 py-1.5 text-xs font-bold uppercase whitespace-nowrap shrink-0 cursor-pointer ${
                viewTab === 'preview'
                  ? 'bg-[var(--text-heading)] text-[var(--bg-main)]'
                  : 'text-[var(--text-muted)] hover:text-[var(--text-heading)]'
              }`}
            >
              Предпросмотр
            </button>
            <button
              type="button"
              onClick={() => setViewTab('hex')}
              className={`px-3.5 py-1.5 text-xs font-bold uppercase border-l border-[var(--text-heading)] whitespace-nowrap shrink-0 cursor-pointer ${
                viewTab === 'hex'
                  ? 'bg-[var(--text-heading)] text-[var(--bg-main)]'
                  : 'text-[var(--text-muted)] hover:text-[var(--text-heading)]'
              }`}
            >
              Hex-дамп
            </button>
          </div>

          <button
            type="button"
            onClick={() => onDownload(file)}
            className="c33-btn-primary inline-flex items-center gap-2 px-4 py-1.5 text-xs uppercase whitespace-nowrap shrink-0 cursor-pointer"
          >
            <Download className="w-3.5 h-3.5" />
            Сохранить
          </button>
        </div>

        <div className="flex-1 overflow-auto p-5 bg-[var(--bg-main)]">
          {viewTab === 'hex' ? (
            <div className="bg-[var(--bg-surface-elevated)] border border-[var(--border-light)] text-[var(--text-heading)] p-4 text-xs leading-6 overflow-x-auto">
              {hexLines.map((line, idx) => (
                <div key={idx} className="whitespace-pre">
                  {line}
                </div>
              ))}
              {file.data.length > 512 && (
                <div className="mt-3 pt-2 border-t border-dashed border-[var(--border-light)] text-[var(--text-muted)]">
                  Показаны первые 512 байт из {formatBytes(file.size)}.
                </div>
              )}
            </div>
          ) : isImage && blobUrl ? (
            <div className="flex items-center justify-center bg-[var(--bg-surface-elevated)] border border-[var(--border-light)] p-6 min-h-[260px]">
              <img
                src={blobUrl}
                alt={file.name}
                referrerPolicy="no-referrer"
                className="max-w-full max-h-[420px] object-contain"
              />
            </div>
          ) : isVideo && blobUrl ? (
            <div className="flex flex-col items-center justify-center bg-black border border-[var(--text-heading)] p-4 min-h-[260px]">
              <video
                src={blobUrl}
                controls
                className="max-w-full max-h-[400px]"
              />
            </div>
          ) : isText ? (
            <pre className="bg-[var(--bg-surface-elevated)] border border-[var(--border-light)] p-5 text-xs text-[var(--text-main)] whitespace-pre-wrap leading-relaxed overflow-x-auto">
              {textPreview}
            </pre>
          ) : isPdf && blobUrl ? (
            <div className="border border-[var(--border-light)] overflow-hidden h-[420px]">
              <iframe
                src={blobUrl}
                title={file.name}
                className="w-full h-full border-0"
              />
            </div>
          ) : (
            <div className="border border-dashed border-[var(--border-light)] p-8 text-center">
              <p className="text-sm font-bold text-[var(--text-heading)]">
                Предпросмотр для .{file.extension} не поддерживается в браузере
              </p>
              <p className="text-xs text-[var(--text-muted)] mt-2">
                Откройте вкладку «Hex-дамп» для проверки заголовка или сразу сохраните файл на диск.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
