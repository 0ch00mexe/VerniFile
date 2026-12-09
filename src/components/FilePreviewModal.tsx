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
        className="w-full max-w-3xl bg-[#111827] border border-slate-800 rounded-xl shadow-2xl overflow-hidden flex flex-col max-h-[88vh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-4 px-6 py-4 border-b border-slate-800">
          <div className="min-w-0">
            <h3
              id="preview-modal-title"
              className="text-base font-semibold text-slate-100 truncate"
            >
              {file.name}
            </h3>
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400 mt-0.5 font-mono tabular-nums">
              <span className="font-sans text-slate-300">{file.folderPath}/</span>
              <span aria-hidden="true">·</span>
              <span>{file.extension.toUpperCase()}</span>
              <span aria-hidden="true">·</span>
              <span>{formatBytes(file.size)}</span>
              <span aria-hidden="true">·</span>
              <span
                className={`inline-flex items-center gap-1 font-sans font-medium ${
                  file.integrity === 'intact' ? 'text-emerald-400' : 'text-amber-400'
                }`}
              >
                {file.integrity === 'intact' ? (
                  <>
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    Целый
                  </>
                ) : (
                  <>
                    <AlertTriangle className="w-3.5 h-3.5" />
                    Частичный
                  </>
                )}
              </span>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="p-2 text-slate-400 hover:text-slate-100 hover:bg-slate-800 rounded-lg transition-colors focus-visible:outline-2 focus-visible:outline-blue-500"
            aria-label="Закрыть предпросмотр"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="flex items-center justify-between px-6 py-2.5 bg-slate-900/70 border-b border-slate-800">
          <div className="inline-flex items-center gap-1 p-1 bg-[#0B1120] border border-slate-800 rounded-lg">
            <button
              type="button"
              onClick={() => setViewTab('preview')}
              className={`px-3 py-1 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                viewTab === 'preview'
                  ? 'bg-slate-800 text-slate-100'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              Предпросмотр
            </button>
            <button
              type="button"
              onClick={() => setViewTab('hex')}
              className={`px-3 py-1 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                viewTab === 'hex'
                  ? 'bg-slate-800 text-slate-100'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              Байты (Hex)
            </button>
          </div>

          <button
            type="button"
            onClick={() => onDownload(file)}
            className="inline-flex items-center gap-2 px-4 py-1.5 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-500 rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-500"
          >
            <Download className="w-3.5 h-3.5" />
            Сохранить файл
          </button>
        </div>

        <div className="flex-1 overflow-auto p-6 bg-[#0B1120]">
          {viewTab === 'hex' ? (
            <div className="bg-[#070B14] border border-slate-800 text-slate-200 rounded-lg p-4 font-mono text-xs leading-6 overflow-x-auto">
              {hexLines.map((line, idx) => (
                <div key={idx} className="whitespace-pre">
                  {line}
                </div>
              ))}
              {file.data.length > 512 && (
                <div className="mt-3 pt-2 border-t border-slate-800 text-slate-400">
                  Показаны первые 512 байт из {formatBytes(file.size)}.
                </div>
              )}
            </div>
          ) : isImage && blobUrl ? (
            <div className="flex items-center justify-center bg-[#111827] border border-slate-800 rounded-lg p-6 min-h-[260px]">
              <img
                src={blobUrl}
                alt={file.name}
                referrerPolicy="no-referrer"
                className="max-w-full max-h-[420px] object-contain rounded"
              />
            </div>
          ) : isVideo && blobUrl ? (
            <div className="flex flex-col items-center justify-center bg-black border border-slate-800 rounded-lg p-4 min-h-[260px]">
              <video
                src={blobUrl}
                controls
                className="max-w-full max-h-[400px] rounded"
              />
            </div>
          ) : isText ? (
            <pre className="bg-[#111827] border border-slate-800 rounded-lg p-5 font-mono text-xs text-slate-200 whitespace-pre-wrap leading-relaxed overflow-x-auto">
              {textPreview}
            </pre>
          ) : isPdf && blobUrl ? (
            <div className="bg-[#111827] border border-slate-800 rounded-lg overflow-hidden h-[420px]">
              <iframe
                src={blobUrl}
                title={file.name}
                className="w-full h-full border-0"
              />
            </div>
          ) : (
            <div className="bg-[#111827] border border-slate-800 rounded-lg p-8 text-center">
              <p className="text-sm font-medium text-slate-100">
                Предпросмотр для формата .{file.extension} не поддерживается в браузере
              </p>
              <p className="text-xs text-slate-400 mt-1.5">
                Вы можете проверить заголовок во вкладке «Байты (Hex)» или сразу сохранить файл на диск.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
