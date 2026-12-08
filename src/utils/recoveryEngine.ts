export type FileCategory = 'images' | 'documents' | 'archives' | 'text' | 'media';
export type IntegrityStatus = 'intact' | 'partial';
export type ScanMode = 'quick' | 'deep';

export interface RecoveredFile {
  id: string;
  name: string;
  extension: string;
  category: FileCategory;
  mimeType: string;
  size: number;
  offset: number;
  sector: number;
  integrity: IntegrityStatus;
  sourceMethod: 'fat_deleted' | 'signature' | 'trash_dir' | 'mounted_file';
  relativePath?: string;
  data: Uint8Array;
}

export interface ScanProgress {
  scannedBytes: number;
  totalBytes: number;
  percent: number;
  foundCount: number;
  currentSector: number;
}

export interface ScanSummary {
  totalFound: number;
  intactCount: number;
  partialCount: number;
  totalRecoverableBytes: number;
  durationMs: number;
  scannedBytes: number;
}

const SECTOR_SIZE = 512;
const MAX_CARVE_SIZE = 24 * 1024 * 1024; // 24 MB cap per carved file in browser memory

function matchBytes(buf: Uint8Array, pos: number, sig: number[]): boolean {
  if (pos + sig.length > buf.length) return false;
  for (let i = 0; i < sig.length; i++) {
    if (buf[pos + i] !== sig[i]) return false;
  }
  return true;
}

function findSequence(
  buf: Uint8Array,
  start: number,
  end: number,
  seq: number[]
): number {
  const limit = Math.min(end, buf.length) - seq.length;
  for (let i = start; i <= limit; i++) {
    let ok = true;
    for (let j = 0; j < seq.length; j++) {
      if (buf[i + j] !== seq[j]) {
        ok = false;
        break;
      }
    }
    if (ok) return i;
  }
  return -1;
}

function findFatDeletedHints(buf: Uint8Array): Map<number, string> {
  // Scan potential FAT directory sectors for 0xE5 deleted short-name entries
  // Returns map of cluster-ish/filename hints if readable ASCII
  const hints = new Map<number, string>();
  const scanLimit = Math.min(buf.length, 512 * 1024);
  for (let pos = 0; pos + 32 <= scanLimit; pos += 32) {
    if (buf[pos] === 0xe5) {
      const attr = buf[pos + 11];
      if ((attr & 0x0f) === 0x0f || attr === 0x00 || (attr & 0x08) !== 0) continue;
      let rawName = '';
      let valid = true;
      for (let i = 1; i < 8; i++) {
        const ch = buf[pos + i];
        if (ch === 0x20) break;
        if (ch < 0x21 || ch > 0x7e) {
          valid = false;
          break;
        }
        rawName += String.fromCharCode(ch);
      }
      if (!valid || rawName.length < 1) continue;
      let rawExt = '';
      for (let i = 8; i < 11; i++) {
        const ch = buf[pos + i];
        if (ch === 0x20) break;
        if (ch < 0x21 || ch > 0x7e) {
          valid = false;
          break;
        }
        rawExt += String.fromCharCode(ch);
      }
      if (!valid) continue;
      const view = new DataView(buf.buffer, buf.byteOffset + pos, 32);
      const fileSize = view.getUint32(28, true);
      if (fileSize > 0 && fileSize < 128 * 1024 * 1024) {
        const fullName = rawExt ? `_${rawName}.${rawExt.toLowerCase()}` : `_${rawName}`;
        hints.set(fileSize, fullName);
      }
    }
  }
  return hints;
}

function classifyZipExtension(slice: Uint8Array): { ext: string; mime: string; category: FileCategory } {
  const decoder = new TextDecoder('ascii', { fatal: false });
  const preview = decoder.decode(slice.subarray(0, Math.min(slice.length, 4096)));
  if (preview.includes('word/')) {
    return {
      ext: 'docx',
      mime: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      category: 'documents',
    };
  }
  if (preview.includes('xl/')) {
    return {
      ext: 'xlsx',
      mime: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      category: 'documents',
    };
  }
  if (preview.includes('ppt/')) {
    return {
      ext: 'pptx',
      mime: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
      category: 'documents',
    };
  }
  return {
    ext: 'zip',
    mime: 'application/zip',
    category: 'archives',
  };
}

function looksLikePrintableTextStart(buf: Uint8Array, pos: number): boolean {
  // Check for UTF-8 JSON object, XML/SVG, or plain readable UTF-8 text block on sector boundary
  if (pos % SECTOR_SIZE !== 0) return false;
  const b0 = buf[pos];
  if (b0 !== 0x7b && b0 !== 0x3c && !(b0 >= 0x41 && b0 <= 0x5a) && !(b0 >= 0xd0 && b0 <= 0xd1)) {
    return false;
  }
  // Verify next 48 bytes are valid text / whitespace (no control chars)
  const checkLen = Math.min(48, buf.length - pos);
  if (checkLen < 24) return false;
  let printable = 0;
  for (let i = 0; i < checkLen; i++) {
    const b = buf[pos + i];
    if (b === 0x00) break;
    if (b === 0x09 || b === 0x0a || b === 0x0d || (b >= 0x20 && b <= 0x7e) || b >= 0x80) {
      printable++;
    } else {
      return false;
    }
  }
  return printable >= 24;
}

export async function scanBufferForDeletedFiles(
  buffer: Uint8Array,
  mode: ScanMode,
  onProgress?: (p: ScanProgress) => void,
  signal?: AbortSignal
): Promise<{ files: RecoveredFile[]; summary: ScanSummary }> {
  const startTime = performance.now();
  const totalBytes = buffer.length;
  const files: RecoveredFile[] = [];
  const fatHints = findFatDeletedHints(buffer);

  const step = mode === 'quick' ? SECTOR_SIZE : 1;
  const yieldInterval = mode === 'quick' ? 512 * 1024 : 256 * 1024;
  let nextYield = yieldInterval;

  let pos = 0;
  let fileIndex = 1;

  const pushFile = (
    ext: string,
    category: FileCategory,
    mimeType: string,
    offset: number,
    endOffset: number,
    integrity: IntegrityStatus
  ) => {
    const data = buffer.slice(offset, endOffset);
    const size = data.length;
    const hintName = fatHints.get(size);
    const name = hintName
      ? hintName
      : `recovered_${String(fileIndex).padStart(3, '0')}.${ext}`;
    fileIndex++;
    files.push({
      id: `${offset}-${ext}-${fileIndex}`,
      name,
      extension: ext,
      category,
      mimeType,
      size,
      offset,
      sector: Math.floor(offset / SECTOR_SIZE),
      integrity,
      sourceMethod: hintName ? 'fat_deleted' : 'signature',
      data,
    });
  };

  while (pos < totalBytes) {
    if (signal?.aborted) {
      throw new DOMException('Scan aborted', 'AbortError');
    }

    if (pos >= nextYield) {
      nextYield += yieldInterval;
      onProgress?.({
        scannedBytes: pos,
        totalBytes,
        percent: Math.min(99, Math.round((pos / totalBytes) * 100)),
        foundCount: files.length,
        currentSector: Math.floor(pos / SECTOR_SIZE),
      });
      await new Promise((r) => setTimeout(r, 0));
    }

    // 1. PNG: 89 50 4E 47 0D 0A 1A 0A -> IEND AE 42 60 82
    if (matchBytes(buffer, pos, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) {
      const iendIdx = findSequence(
        buffer,
        pos + 8,
        pos + MAX_CARVE_SIZE,
        [0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82]
      );
      if (iendIdx !== -1) {
        const end = iendIdx + 8;
        pushFile('png', 'images', 'image/png', pos, end, 'intact');
        pos = mode === 'quick' ? Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE : end;
        continue;
      } else {
        const fallbackEnd = Math.min(totalBytes, pos + 256 * 1024);
        pushFile('png', 'images', 'image/png', pos, fallbackEnd, 'partial');
        pos += step;
        continue;
      }
    }

    // 2. JPEG: FF D8 FF (E0 | E1 | DB | FE) -> FF D9
    if (
      pos + 4 <= totalBytes &&
      buffer[pos] === 0xff &&
      buffer[pos + 1] === 0xd8 &&
      buffer[pos + 2] === 0xff &&
      (buffer[pos + 3] === 0xe0 ||
        buffer[pos + 3] === 0xe1 ||
        buffer[pos + 3] === 0xdb ||
        buffer[pos + 3] === 0xfe)
    ) {
      const eoiIdx = findSequence(
        buffer,
        pos + 4,
        pos + MAX_CARVE_SIZE,
        [0xff, 0xd9]
      );
      if (eoiIdx !== -1 && eoiIdx - pos > 128) {
        const end = eoiIdx + 2;
        pushFile('jpg', 'images', 'image/jpeg', pos, end, 'intact');
        pos = mode === 'quick' ? Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE : end;
        continue;
      } else if (eoiIdx === -1) {
        const fallbackEnd = Math.min(totalBytes, pos + 256 * 1024);
        pushFile('jpg', 'images', 'image/jpeg', pos, fallbackEnd, 'partial');
        pos += step;
        continue;
      }
    }

    // 3. GIF: GIF89a or GIF87a -> 00 3B
    if (
      matchBytes(buffer, pos, [0x47, 0x49, 0x46, 0x38, 0x39, 0x61]) ||
      matchBytes(buffer, pos, [0x47, 0x49, 0x46, 0x38, 0x37, 0x61])
    ) {
      const endIdx = findSequence(buffer, pos + 6, pos + MAX_CARVE_SIZE, [0x00, 0x3b]);
      if (endIdx !== -1) {
        const end = endIdx + 2;
        pushFile('gif', 'images', 'image/gif', pos, end, 'intact');
        pos = mode === 'quick' ? Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE : end;
        continue;
      }
    }

    // 4. PDF: %PDF- -> %%EOF
    if (matchBytes(buffer, pos, [0x25, 0x50, 0x44, 0x46, 0x2d])) {
      const eofIdx = findSequence(
        buffer,
        pos + 8,
        pos + MAX_CARVE_SIZE,
        [0x25, 0x25, 0x45, 0x4f, 0x46]
      );
      if (eofIdx !== -1) {
        let end = eofIdx + 5;
        if (end < totalBytes && (buffer[end] === 0x0d || buffer[end] === 0x0a)) end++;
        if (end < totalBytes && buffer[end] === 0x0a) end++;
        pushFile('pdf', 'documents', 'application/pdf', pos, end, 'intact');
        pos = mode === 'quick' ? Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE : end;
        continue;
      } else {
        const fallbackEnd = Math.min(totalBytes, pos + 512 * 1024);
        pushFile('pdf', 'documents', 'application/pdf', pos, fallbackEnd, 'partial');
        pos += step;
        continue;
      }
    }

    // 5. ZIP / DOCX / XLSX: 50 4B 03 04 -> EOCD 50 4B 05 06
    if (matchBytes(buffer, pos, [0x50, 0x4b, 0x03, 0x04])) {
      const eocdIdx = findSequence(
        buffer,
        pos + 30,
        pos + MAX_CARVE_SIZE,
        [0x50, 0x4b, 0x05, 0x06]
      );
      if (eocdIdx !== -1 && eocdIdx + 22 <= totalBytes) {
        const view = new DataView(buffer.buffer, buffer.byteOffset + eocdIdx, 22);
        const commentLen = view.getUint16(20, true);
        const end = Math.min(totalBytes, eocdIdx + 22 + commentLen);
        const info = classifyZipExtension(buffer.subarray(pos, end));
        pushFile(info.ext, info.category, info.mime, pos, end, 'intact');
        pos = mode === 'quick' ? Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE : end;
        continue;
      }
    }

    // 6. RIFF (WAV / AVI): "RIFF" + uint32 LE size + "WAVE"|"AVI "
    if (pos + 12 <= totalBytes && matchBytes(buffer, pos, [0x52, 0x49, 0x46, 0x46])) {
      const view = new DataView(buffer.buffer, buffer.byteOffset + pos, 12);
      const chunkSize = view.getUint32(4, true);
      const isWave = matchBytes(buffer, pos + 8, [0x57, 0x41, 0x56, 0x45]);
      const isAvi = matchBytes(buffer, pos + 8, [0x41, 0x56, 0x49, 0x20]);
      if ((isWave || isAvi) && chunkSize > 32 && chunkSize < MAX_CARVE_SIZE) {
        const end = Math.min(totalBytes, pos + 8 + chunkSize);
        const intact: IntegrityStatus = pos + 8 + chunkSize <= totalBytes ? 'intact' : 'partial';
        pushFile(
          isWave ? 'wav' : 'avi',
          'media',
          isWave ? 'audio/wav' : 'video/x-msvideo',
          pos,
          end,
          intact
        );
        pos = mode === 'quick' ? Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE : end;
        continue;
      }
    }

    // 7. SQLite 3 database
    if (
      matchBytes(buffer, pos, [
        0x53, 0x51, 0x4c, 0x69, 0x74, 0x65, 0x20, 0x66, 0x6f, 0x72, 0x6d, 0x61, 0x74, 0x20, 0x33, 0x00,
      ]) &&
      pos + 100 <= totalBytes
    ) {
      const view = new DataView(buffer.buffer, buffer.byteOffset + pos, 100);
      let pageSize = view.getUint16(16, false);
      if (pageSize === 1) pageSize = 65536;
      const pageCount = view.getUint32(28, false);
      const calcSize = pageSize * Math.max(1, pageCount);
      if (calcSize >= 512 && calcSize <= MAX_CARVE_SIZE) {
        const end = Math.min(totalBytes, pos + calcSize);
        pushFile(
          'sqlite',
          'documents',
          'application/vnd.sqlite3',
          pos,
          end,
          pos + calcSize <= totalBytes ? 'intact' : 'partial'
        );
        pos = mode === 'quick' ? Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE : end;
        continue;
      }
    }

    // 8. Sector-aligned SVG / JSON / Plain text blocks
    if (looksLikePrintableTextStart(buffer, pos)) {
      let end = pos;
      const maxText = Math.min(totalBytes, pos + 512 * 1024);
      while (end < maxText) {
        const b = buffer[end];
        if (b === 0x00) break;
        if (b === 0x09 || b === 0x0a || b === 0x0d || (b >= 0x20 && b <= 0x7e) || b >= 0x80) {
          end++;
        } else {
          break;
        }
      }
      if (end - pos >= 32) {
        const decoder = new TextDecoder('utf-8', { fatal: false });
        const txt = decoder.decode(buffer.subarray(pos, end)).trim();
        if (txt.startsWith('<svg') || (txt.startsWith('<?xml') && txt.includes('<svg'))) {
          pushFile('svg', 'images', 'image/svg+xml', pos, end, txt.includes('</svg>') ? 'intact' : 'partial');
          pos = Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE;
          continue;
        } else if (txt.startsWith('{') && txt.endsWith('}')) {
          let validJson = false;
          try {
            JSON.parse(txt);
            validJson = true;
          } catch {
            validJson = false;
          }
          if (validJson) {
            pushFile('json', 'text', 'application/json', pos, end, 'intact');
            pos = Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE;
            continue;
          }
        } else if (txt.length >= 48 && !txt.startsWith('BOOT') && !txt.includes('\ufffd')) {
          pushFile('txt', 'text', 'text/plain;charset=utf-8', pos, end, 'intact');
          pos = Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE;
          continue;
        }
      }
    }

    pos += step;
  }

  onProgress?.({
    scannedBytes: totalBytes,
    totalBytes,
    percent: 100,
    foundCount: files.length,
    currentSector: Math.floor(totalBytes / SECTOR_SIZE),
  });

  const intactCount = files.filter((f) => f.integrity === 'intact').length;
  const totalRecoverableBytes = files.reduce((acc, f) => acc + f.size, 0);

  return {
    files,
    summary: {
      totalFound: files.length,
      intactCount,
      partialCount: files.length - intactCount,
      totalRecoverableBytes,
      durationMs: Math.max(12, Math.round(performance.now() - startTime)),
      scannedBytes: totalBytes,
    },
  };
}

export interface MountedDriveFileEntry {
  name: string;
  relativePath: string;
  file: File;
}

function classifyByExtension(ext: string): { category: FileCategory; mime: string } {
  const e = ext.toLowerCase();
  if (['png', 'jpg', 'jpeg', 'gif', 'svg', 'webp', 'bmp'].includes(e)) {
    return { category: 'images', mime: e === 'svg' ? 'image/svg+xml' : `image/${e === 'jpg' ? 'jpeg' : e}` };
  }
  if (['pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'odt', 'sqlite'].includes(e)) {
    return {
      category: 'documents',
      mime: e === 'pdf' ? 'application/pdf' : 'application/octet-stream',
    };
  }
  if (['zip', 'rar', '7z', 'tar', 'gz'].includes(e)) {
    return { category: 'archives', mime: 'application/zip' };
  }
  if (['mp4', 'mov', 'avi', 'mkv', 'mp3', 'wav', 'flac'].includes(e)) {
    return { category: 'media', mime: 'application/octet-stream' };
  }
  return { category: 'text', mime: 'text/plain;charset=utf-8' };
}

function isTrashOrFragmentPath(relPath: string, fileName: string): boolean {
  const lower = relPath.toLowerCase();
  const fn = fileName.toLowerCase();
  return (
    lower.includes('$recycle.bin') ||
    lower.includes('.trashes') ||
    lower.includes('.trash') ||
    lower.includes('recycler') ||
    lower.includes('found.000') ||
    fn.endsWith('.chk') ||
    fn.endsWith('.tmp') ||
    fn.endsWith('.bak')
  );
}

/**
 * Scans files from a mounted USB flash drive or folder selected via browser picker.
 * Checks Trash / Recycle Bin / FOUND.000 fragments, carves inside raw/chk/img blobs,
 * and indexes recoverable files offline.
 */
export async function scanMountedDriveFiles(
  entries: MountedDriveFileEntry[],
  mode: ScanMode,
  onProgress?: (p: ScanProgress) => void,
  signal?: AbortSignal
): Promise<{ files: RecoveredFile[]; summary: ScanSummary }> {
  const startTime = performance.now();
  const totalBytes = entries.reduce((sum, e) => sum + e.file.size, 0) || 1;
  let scannedBytes = 0;
  const recovered: RecoveredFile[] = [];

  for (let i = 0; i < entries.length; i++) {
    if (signal?.aborted) {
      throw new DOMException('Scan aborted', 'AbortError');
    }

    const entry = entries[i];
    const lowerName = entry.name.toLowerCase();
    const isRawContainer =
      lowerName.endsWith('.img') ||
      lowerName.endsWith('.dd') ||
      lowerName.endsWith('.raw') ||
      lowerName.endsWith('.bin') ||
      lowerName.endsWith('.chk');
    const isTrash = isTrashOrFragmentPath(entry.relativePath, entry.name);

    // Cap single file read at 64 MB in browser memory
    if (entry.file.size > 0 && entry.file.size <= 64 * 1024 * 1024) {
      const buf = new Uint8Array(await entry.file.arrayBuffer());
      if (isRawContainer) {
        const carved = await scanBufferForDeletedFiles(buf, mode, undefined, signal);
        for (const cf of carved.files) {
          recovered.push({
            ...cf,
            id: `usb-${i}-${cf.id}`,
            relativePath: entry.relativePath,
          });
        }
      } else if (isTrash || mode === 'deep' || entries.length <= 500) {
        const dotIdx = entry.name.lastIndexOf('.');
        const ext = dotIdx > 0 ? entry.name.slice(dotIdx + 1).toLowerCase() : 'bin';
        const info = classifyByExtension(ext);
        recovered.push({
          id: `usb-file-${i}-${entry.name}`,
          name: entry.name,
          extension: ext,
          category: info.category,
          mimeType: info.mime,
          size: entry.file.size,
          offset: i * 512,
          sector: i,
          integrity: 'intact',
          sourceMethod: isTrash ? 'trash_dir' : 'mounted_file',
          relativePath: entry.relativePath,
          data: buf,
        });
      }
    }

    scannedBytes += entry.file.size;
    onProgress?.({
      scannedBytes,
      totalBytes,
      percent: Math.min(99, Math.round((scannedBytes / totalBytes) * 100)),
      foundCount: recovered.length,
      currentSector: i + 1,
    });
    if (i % 10 === 0) {
      await new Promise((r) => setTimeout(r, 0));
    }
  }

  onProgress?.({
    scannedBytes: totalBytes,
    totalBytes,
    percent: 100,
    foundCount: recovered.length,
    currentSector: entries.length,
  });

  // Sort trash & carved files first
  recovered.sort((a, b) => {
    const score = (m: RecoveredFile['sourceMethod']) =>
      m === 'trash_dir' ? 0 : m === 'fat_deleted' ? 1 : m === 'signature' ? 2 : 3;
    return score(a.sourceMethod) - score(b.sourceMethod);
  });

  const intactCount = recovered.filter((f) => f.integrity === 'intact').length;
  const totalRecoverableBytes = recovered.reduce((acc, f) => acc + f.size, 0);

  return {
    files: recovered,
    summary: {
      totalFound: recovered.length,
      intactCount,
      partialCount: recovered.length - intactCount,
      totalRecoverableBytes,
      durationMs: Math.max(12, Math.round(performance.now() - startTime)),
      scannedBytes: totalBytes,
    },
  };
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} МБ`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} ГБ`;
}
