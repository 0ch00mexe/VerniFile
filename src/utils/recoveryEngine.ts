import { crc32 } from './zipBuilder';

export type FileCategory = 'images' | 'videos' | 'documents' | 'archives' | 'text' | 'audio';
export type IntegrityStatus = 'intact' | 'partial';
export type ScanMode = 'quick' | 'deep';

export interface RecoveredFile {
  id: string;
  name: string;
  extension: string;
  category: FileCategory;
  folderPath: string;
  dateFolder: string;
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
  skippedBroken: number;
  currentSector: number;
}

export interface ScanSummary {
  totalFound: number;
  intactCount: number;
  partialCount: number;
  skippedBroken: number;
  totalRecoverableBytes: number;
  durationMs: number;
  scannedBytes: number;
  completedCleanly: boolean;
}

const SECTOR_SIZE = 512;
const MAX_CARVE_SIZE = 64 * 1024 * 1024; // 64 MB cap per file in browser memory

const VALID_ISOBMFF_BOXES = new Set([
  'ftyp', 'moov', 'mdat', 'free', 'skip', 'wide', 'meta',
  'uuid', 'pdin', 'styp', 'sidx', 'moof', 'mfra', 'udta',
  'pnot', 'pict', 'meco', 'ssix', 'prft',
]);

const VIDEO_BRANDS = new Set([
  'isom', 'iso2', 'iso4', 'iso5', 'iso6', 'mp41', 'mp42',
  'M4V ', 'M4A ', 'qt  ', '3gp4', '3gp5', '3gp6', '3g2a',
  'avc1', 'MSNV', 'f4v ', 'mmp4', 'XAVC',
]);

const HEIC_BRANDS = new Set(['heic', 'heix', 'hevc', 'hevx', 'mif1', 'msf1', 'avif']);

function readAscii(buf: Uint8Array, pos: number, len: number): string {
  let out = '';
  for (let i = 0; i < len && pos + i < buf.length; i++) {
    out += String.fromCharCode(buf[pos + i]);
  }
  return out;
}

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

function extractExifYearMonth(buf: Uint8Array): string {
  const limit = Math.min(buf.length, 65536);
  const str = new TextDecoder('ascii', { fatal: false }).decode(buf.subarray(0, limit));
  const match = str.match(/(20\d{2}|19\d{2}):(0[1-9]|1[0-2]):(0[1-9]|[12]\d|3[01])/);
  if (match) return `${match[1]}-${match[2]}`;
  return 'Без_даты';
}

function extractMp4YearMonth(buf: Uint8Array): string {
  const mvhdIdx = findSequence(buf, 0, Math.min(buf.length, 512 * 1024), [0x6d, 0x76, 0x68, 0x64]);
  if (mvhdIdx === -1 || mvhdIdx + 20 > buf.length) return 'Без_даты';
  const version = buf[mvhdIdx + 4];
  const view = new DataView(buf.buffer, buf.byteOffset + mvhdIdx, 24);
  let ctime = 0;
  if (version === 0) {
    ctime = view.getUint32(8, false);
  } else if (version === 1) {
    // High 32 + low 32
    ctime = view.getUint32(8, false) * 4294967296 + view.getUint32(12, false);
  } else {
    return 'Без_даты';
  }
  const unixTs = ctime - 2082844800; // Mac epoch (1904) -> Unix (1970)
  if (unixTs >= 946684800 && unixTs <= 2208988800) {
    const dt = new Date(unixTs * 1000);
    const y = dt.getUTCFullYear();
    const m = String(dt.getUTCMonth() + 1).padStart(2, '0');
    return `${y}-${m}`;
  }
  return 'Без_даты';
}

function buildFolderPath(
  category: FileCategory,
  ext: string,
  dateFolder: string,
  fileName = '',
  relPath = ''
): string {
  const pathLow = relPath.replace(/\\/g, '/').toLowerCase();
  const nameLow = fileName.toLowerCase();
  const extLow = ext.toLowerCase();
  const df = dateFolder || 'Без_даты';

  // Messengers (Telegram, WhatsApp, Viber, VK, Instagram)
  let messenger = '';
  if (pathLow.includes('org.telegram') || pathLow.includes('telegram') || /^(photo|video|doc)_\d{4}-\d{2}-\d{2}/.test(nameLow)) {
    messenger = 'Telegram';
  } else if (pathLow.includes('whatsapp') || /^(img|vid|ptt)-\d{8}-wa\d+/.test(nameLow)) {
    messenger = 'WhatsApp';
  } else if (pathLow.includes('viber')) {
    messenger = 'Viber';
  } else if (pathLow.includes('vkontakte') || pathLow.includes('/vk/')) {
    messenger = 'VK';
  } else if (pathLow.includes('instagram')) {
    messenger = 'Instagram';
  }

  if (messenger) {
    const kind = category === 'images' ? 'Фото' : category === 'videos' ? 'Видео' : 'Файлы';
    return `Мессенджеры/${messenger}/${kind}/${df}`;
  }

  switch (category) {
    case 'images': {
      if (
        pathLow.includes('screenshot') ||
        pathLow.includes('снимок') ||
        /^(screenshot|screen[_-]|snimok|снимок|скрин|scr_)/.test(nameLow)
      ) {
        return `Скриншоты/${df}`;
      }
      if (
        pathLow.includes('dcim/camera') ||
        /^(img_\d|pxl_\d|dsc\w?\d|huawei|mvimg_)/.test(nameLow) ||
        ['heic', 'heif', 'dng', 'cr2', 'nef'].includes(extLow)
      ) {
        return `Фото с камеры/${df}`;
      }
      if (['png', 'webp', 'gif', 'svg', 'bmp'].includes(extLow)) {
        return `Картинки/${df}`;
      }
      return `Фото с камеры/${df}`;
    }
    case 'videos': {
      if (
        pathLow.includes('screenrecord') ||
        pathLow.includes('screenshots') ||
        /^(svid_|screenrecorder|screen[_-]record|запись)/.test(nameLow)
      ) {
        return `Записи экрана/${df}`;
      }
      if (pathLow.includes('dcim/camera') || /^(vid_\d|mov_\d|pxl_\d|gopr|dji_)/.test(nameLow)) {
        return `Видео с камеры/${df}`;
      }
      return `Видео и ролики/${df}`;
    }
    case 'documents':
      return extLow === 'pdf' ? 'Документы/PDF' : 'Документы/Office';
    case 'archives':
      return 'Архивы';
    case 'audio':
      return 'Аудио';
    case 'text':
    default:
      return 'Текст';
  }
}

/**
 * Strict JPEG segment parser (SOI -> segments -> SOF -> SOS -> entropy scan -> EOI).
 * Never stops early at EXIF thumbnails and rejects corrupted binary noise.
 */
function parseStrictJpeg(buf: Uint8Array, start: number): { end: number; dateFolder: string } | null {
  const maxEnd = Math.min(buf.length, start + MAX_CARVE_SIZE);
  if (start + 64 > maxEnd) return null;
  if (buf[start] !== 0xff || buf[start + 1] !== 0xd8 || buf[start + 2] !== 0xff) return null;
  const m0 = buf[start + 3];
  if (![0xe0, 0xe1, 0xe2, 0xdb, 0xfe, 0xc0, 0xc2].includes(m0)) return null;

  let pos = start + 2;
  let hasSof = false;
  let hasSos = false;

  while (pos + 4 <= maxEnd) {
    if (buf[pos] !== 0xff) return null;
    while (pos < maxEnd && buf[pos] === 0xff) pos++;
    if (pos >= maxEnd) return null;
    const marker = buf[pos++];
    if (marker === 0xd9) return null; // Premature EOI
    if (marker === 0x01 || (marker >= 0xd0 && marker <= 0xd7)) continue;

    if (pos + 2 > maxEnd) return null;
    const segLen = (buf[pos] << 8) | buf[pos + 1];
    if (segLen < 2 || pos + segLen > maxEnd) return null;

    if ((marker === 0xc0 || marker === 0xc1 || marker === 0xc2) && segLen >= 7) {
      const h = (buf[pos + 3] << 8) | buf[pos + 4];
      const w = (buf[pos + 5] << 8) | buf[pos + 6];
      if (w < 32 || h < 32 || w > 30000 || h > 30000) return null;
      hasSof = true;
    }

    if (marker === 0xda) {
      hasSos = true;
      pos += segLen;
      break;
    }
    pos += segLen;
  }

  if (!hasSof || !hasSos) return null;

  // Walk entropy-coded scan until real EOI (\xff\xd9)
  while (pos + 1 < maxEnd) {
    if (buf[pos] === 0xff) {
      const nxt = buf[pos + 1];
      if (nxt === 0x00 || (nxt >= 0xd0 && nxt <= 0xd7) || nxt === 0xff) {
        pos += 2;
        continue;
      }
      if (nxt === 0xd9) {
        const end = pos + 2;
        if (end - start < 512) return null;
        return {
          end,
          dateFolder: extractExifYearMonth(buf.subarray(start, end)),
        };
      }
      if ([0xc4, 0xdb, 0xdd, 0xda, 0xe0, 0xe1, 0xfe].includes(nxt)) {
        if (pos + 4 > maxEnd) return null;
        const segLen = (buf[pos + 2] << 8) | buf[pos + 3];
        if (segLen < 2 || pos + 2 + segLen > maxEnd) return null;
        pos += 2 + segLen;
        continue;
      }
      return null;
    }
    pos++;
  }
  return null;
}

/**
 * Strict PNG chunk walker with IHDR dimension check & CRC32 verification.
 */
function parseStrictPng(buf: Uint8Array, start: number): { end: number } | null {
  const maxEnd = Math.min(buf.length, start + MAX_CARVE_SIZE);
  if (start + 33 > maxEnd) return null;
  let pos = start + 8;
  let seenIhdr = false;

  while (pos + 12 <= maxEnd) {
    const view = new DataView(buf.buffer, buf.byteOffset + pos, 8);
    const length = view.getUint32(0, false);
    const ctype = readAscii(buf, pos + 4, 4);
    if (length > 32 * 1024 * 1024 || pos + 12 + length > maxEnd) return null;
    if (!/^[A-Za-z]{4}$/.test(ctype)) return null;

    const crcActual = crc32(buf.subarray(pos + 4, pos + 8 + length));
    const crcView = new DataView(buf.buffer, buf.byteOffset + pos + 8 + length, 4);
    const crcExpected = crcView.getUint32(0, false);
    if (crcActual !== crcExpected) return null;

    if (!seenIhdr) {
      if (ctype !== 'IHDR' || length !== 13) return null;
      const iv = new DataView(buf.buffer, buf.byteOffset + pos + 8, 8);
      const w = iv.getUint32(0, false);
      const h = iv.getUint32(4, false);
      if (w < 16 || h < 16 || w > 30000 || h > 30000) return null;
      seenIhdr = true;
    }

    pos += 12 + length;
    if (ctype === 'IEND') {
      return { end: pos };
    }
  }
  return null;
}

/**
 * Real ISOBMFF box walker for MP4 / MOV / M4V / 3GP / HEIC.
 */
function parseIsoBmff(
  buf: Uint8Array,
  start: number
): { end: number; ext: string; category: FileCategory; mime: string; dateFolder: string } | null {
  if (start + 24 > buf.length) return null;
  if (readAscii(buf, start + 4, 4) !== 'ftyp') return null;

  const firstView = new DataView(buf.buffer, buf.byteOffset + start, 16);
  const ftypSize = firstView.getUint32(0, false);
  if (ftypSize < 16 || ftypSize > 256 || start + ftypSize > buf.length) return null;

  const majorBrand = readAscii(buf, start + 8, 4);
  let isHeic = HEIC_BRANDS.has(majorBrand);
  let isVideo = VIDEO_BRANDS.has(majorBrand);

  if (!isHeic && !isVideo) {
    for (let o = 16; o + 4 <= ftypSize; o += 4) {
      const b = readAscii(buf, start + o, 4);
      if (HEIC_BRANDS.has(b)) {
        isHeic = true;
        break;
      }
      if (VIDEO_BRANDS.has(b)) {
        isVideo = true;
        break;
      }
    }
  }
  if (!isHeic && !isVideo) return null;

  let cur = start;
  const maxEnd = Math.min(buf.length, start + MAX_CARVE_SIZE);
  const seenBoxes = new Set<string>();
  let dateFolder = 'Без_даты';
  let boxCount = 0;

  while (cur + 8 <= maxEnd && boxCount < 128) {
    const view = new DataView(buf.buffer, buf.byteOffset + cur, Math.min(16, maxEnd - cur));
    const size32 = view.getUint32(0, false);
    const btype = readAscii(buf, cur + 4, 4);
    if (!VALID_ISOBMFF_BOXES.has(btype)) break;

    let boxSize = size32;
    if (size32 === 1) {
      if (cur + 16 > maxEnd) break;
      boxSize = view.getUint32(8, false) * 4294967296 + view.getUint32(12, false);
    } else if (size32 === 0) {
      break;
    }

    if (boxSize < 8 || cur + boxSize > maxEnd) break;
    seenBoxes.add(btype);

    if (btype === 'moov' && dateFolder === 'Без_даты') {
      dateFolder = extractMp4YearMonth(buf.subarray(cur, cur + Math.min(boxSize, 512 * 1024)));
    }

    cur += boxSize;
    boxCount++;
  }

  const totalSize = cur - start;
  if (isHeic) {
    if (!seenBoxes.has('meta') || totalSize < 512) return null;
    return {
      end: cur,
      ext: 'heic',
      category: 'images',
      mime: 'image/heic',
      dateFolder,
    };
  }

  // Playable video requires mdat + (moov or moof)
  if (!seenBoxes.has('mdat') || (!seenBoxes.has('moov') && !seenBoxes.has('moof'))) {
    return null;
  }

  const isMov = majorBrand === 'qt  ';
  return {
    end: cur,
    ext: isMov ? 'mov' : 'mp4',
    category: 'videos',
    mime: isMov ? 'video/quicktime' : 'video/mp4',
    dateFolder,
  };
}

function readEbmlVint(buf: Uint8Array, pos: number): { value: number; len: number } | null {
  if (pos >= buf.length) return null;
  const first = buf[pos];
  if (first === 0) return null;
  let len = 1;
  let mask = 0x80;
  while ((first & mask) === 0 && len < 8) {
    mask >>= 1;
    len++;
  }
  if (pos + len > buf.length) return null;
  let val = first & (mask - 1);
  for (let i = 1; i < len; i++) {
    val = val * 256 + buf[pos + i];
  }
  return { value: val, len };
}

function parseEbmlMkvWebm(
  buf: Uint8Array,
  start: number
): { end: number; ext: string; mime: string } | null {
  if (start + 32 > buf.length) return null;
  const ebml = readEbmlVint(buf, start + 4);
  if (!ebml || ebml.value <= 0 || ebml.value > 128) return null;
  const ebmlEnd = start + 4 + ebml.len + ebml.value;
  if (ebmlEnd + 12 > buf.length) return null;
  const ebmlBody = readAscii(buf, start + 4 + ebml.len, ebml.value).toLowerCase();
  const ext = ebmlBody.includes('webm') ? 'webm' : ebmlBody.includes('matroska') ? 'mkv' : '';
  if (!ext) return null;
  if (!matchBytes(buf, ebmlEnd, [0x18, 0x53, 0x80, 0x67])) return null;
  const seg = readEbmlVint(buf, ebmlEnd + 4);
  if (!seg || seg.value < 1024 || seg.value > MAX_CARVE_SIZE) return null;
  const end = ebmlEnd + 4 + seg.len + seg.value;
  if (end > buf.length || end - start > MAX_CARVE_SIZE) return null;
  return {
    end,
    ext,
    mime: ext === 'webm' ? 'video/webm' : 'video/x-matroska',
  };
}

function parseStrict7z(buf: Uint8Array, start: number): { end: number } | null {
  if (start + 32 > buf.length) return null;
  const view = new DataView(buf.buffer, buf.byteOffset + start, 32);
  const nextOff = view.getUint32(12, true) + view.getUint32(16, true) * 4294967296;
  const nextSize = view.getUint32(20, true) + view.getUint32(24, true) * 4294967296;
  const total = 32 + nextOff + nextSize;
  if (total < 64 || total > MAX_CARVE_SIZE || start + total > buf.length) return null;
  return { end: start + total };
}

function findFatDeletedHints(buf: Uint8Array): Map<number, string> {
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
  if (pos % SECTOR_SIZE !== 0) return false;
  const b0 = buf[pos];
  if (b0 !== 0x7b && b0 !== 0x3c && !(b0 >= 0x41 && b0 <= 0x5a) && !(b0 >= 0xd0 && b0 <= 0xd1)) {
    return false;
  }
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
  let skippedBroken = 0;
  const seenFingerprints = new Set<string>();

  const pushFile = (
    ext: string,
    category: FileCategory,
    mimeType: string,
    offset: number,
    endOffset: number,
    integrity: IntegrityStatus,
    dateFolder = 'Без_даты'
  ) => {
    const data = buffer.slice(offset, endOffset);
    const size = data.length;
    const headCrc = crc32(data.subarray(0, Math.min(size, 64)));
    const fp = `${ext}:${size}:${headCrc}`;
    if (seenFingerprints.has(fp)) return;
    seenFingerprints.add(fp);

    const hintName = fatHints.get(size);
    const prefix = category === 'videos' ? 'video' : category === 'images' ? 'photo' : 'file';
    const name = hintName
      ? hintName
      : `${prefix}_${String(fileIndex).padStart(3, '0')}.${ext}`;
    fileIndex++;
    files.push({
      id: `${offset}-${ext}-${fileIndex}`,
      name,
      extension: ext,
      category,
      folderPath: buildFolderPath(category, ext, dateFolder),
      dateFolder,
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
        skippedBroken,
        currentSector: Math.floor(pos / SECTOR_SIZE),
      });
      await new Promise((r) => setTimeout(r, 0));
    }

    // 1. MP4 / MOV / 3GP / HEIC — parsed FIRST and jumped over so video frames are never carved as JPGs!
    if (
      pos + 12 <= totalBytes &&
      buffer[pos + 4] === 0x66 &&
      buffer[pos + 5] === 0x74 &&
      buffer[pos + 6] === 0x79 &&
      buffer[pos + 7] === 0x70
    ) {
      const parsed = parseIsoBmff(buffer, pos);
      if (parsed) {
        pushFile(
          parsed.ext,
          parsed.category,
          parsed.mime,
          pos,
          parsed.end,
          'intact',
          parsed.dateFolder
        );
        pos = mode === 'quick' ? Math.ceil(parsed.end / SECTOR_SIZE) * SECTOR_SIZE : parsed.end;
        continue;
      } else {
        skippedBroken++;
      }
    }

    // 1b. MKV / WebM (EBML)
    if (pos + 32 <= totalBytes && matchBytes(buffer, pos, [0x1a, 0x45, 0xdf, 0xa3])) {
      const parsed = parseEbmlMkvWebm(buffer, pos);
      if (parsed) {
        pushFile(parsed.ext, 'videos', parsed.mime, pos, parsed.end, 'intact');
        pos = mode === 'quick' ? Math.ceil(parsed.end / SECTOR_SIZE) * SECTOR_SIZE : parsed.end;
        continue;
      } else {
        skippedBroken++;
      }
    }

    // 2. RIFF (AVI video / WAV audio / WebP image)
    if (pos + 12 <= totalBytes && matchBytes(buffer, pos, [0x52, 0x49, 0x46, 0x46])) {
      const view = new DataView(buffer.buffer, buffer.byteOffset + pos, 12);
      const chunkSize = view.getUint32(4, true);
      const isWave = matchBytes(buffer, pos + 8, [0x57, 0x41, 0x56, 0x45]);
      const isAvi = matchBytes(buffer, pos + 8, [0x41, 0x56, 0x49, 0x20]);
      const isWebp = matchBytes(buffer, pos + 8, [0x57, 0x45, 0x42, 0x50]);
      if ((isWave || isAvi || isWebp) && chunkSize > 32 && chunkSize < MAX_CARVE_SIZE) {
        const end = Math.min(totalBytes, pos + 8 + chunkSize);
        if (pos + 8 + chunkSize <= totalBytes) {
          pushFile(
            isWave ? 'wav' : isWebp ? 'webp' : 'avi',
            isWave ? 'audio' : isWebp ? 'images' : 'videos',
            isWave ? 'audio/wav' : isWebp ? 'image/webp' : 'video/x-msvideo',
            pos,
            end,
            'intact'
          );
          pos = mode === 'quick' ? Math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE : end;
          continue;
        } else {
          skippedBroken++;
        }
      }
    }

    // 3. Strict PNG (with CRC32 chunk verification)
    if (matchBytes(buffer, pos, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) {
      const parsed = parseStrictPng(buffer, pos);
      if (parsed) {
        pushFile('png', 'images', 'image/png', pos, parsed.end, 'intact');
        pos = mode === 'quick' ? Math.ceil(parsed.end / SECTOR_SIZE) * SECTOR_SIZE : parsed.end;
        continue;
      } else {
        skippedBroken++;
      }
    }

    // 4. Strict JPEG (real segment walker + EXIF date)
    if (
      pos + 4 <= totalBytes &&
      buffer[pos] === 0xff &&
      buffer[pos + 1] === 0xd8 &&
      buffer[pos + 2] === 0xff
    ) {
      const parsed = parseStrictJpeg(buffer, pos);
      if (parsed) {
        pushFile('jpg', 'images', 'image/jpeg', pos, parsed.end, 'intact', parsed.dateFolder);
        pos = mode === 'quick' ? Math.ceil(parsed.end / SECTOR_SIZE) * SECTOR_SIZE : parsed.end;
        continue;
      } else {
        skippedBroken++;
      }
    }

    // 5. GIF: GIF89a or GIF87a -> 00 3B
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
      } else {
        skippedBroken++;
      }
    }

    // 6. Strict PDF: %PDF- -> %%EOF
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
        skippedBroken++;
      }
    }

    // 7. Strict ZIP / DOCX / XLSX: 50 4B 03 04 -> EOCD 50 4B 05 06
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
      } else {
        skippedBroken++;
      }
    }

    // 7b. Strict 7-Zip archive
    if (pos + 32 <= totalBytes && matchBytes(buffer, pos, [0x37, 0x7a, 0xbc, 0xaf, 0x27, 0x1c])) {
      const parsed = parseStrict7z(buffer, pos);
      if (parsed) {
        pushFile('7z', 'archives', 'application/x-7z-compressed', pos, parsed.end, 'intact');
        pos = mode === 'quick' ? Math.ceil(parsed.end / SECTOR_SIZE) * SECTOR_SIZE : parsed.end;
        continue;
      } else {
        skippedBroken++;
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
        if (txt.startsWith('<svg') && txt.includes('</svg>')) {
          pushFile('svg', 'images', 'image/svg+xml', pos, end, 'intact');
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
    skippedBroken,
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
      skippedBroken,
      totalRecoverableBytes,
      durationMs: Math.max(12, Math.round(performance.now() - startTime)),
      scannedBytes: totalBytes,
      completedCleanly: true,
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
  if (['png', 'jpg', 'jpeg', 'gif', 'svg', 'webp', 'bmp', 'heic'].includes(e)) {
    return {
      category: 'images',
      mime: e === 'svg' ? 'image/svg+xml' : `image/${e === 'jpg' ? 'jpeg' : e}`,
    };
  }
  if (['mp4', 'mov', 'm4v', 'avi', 'mkv', '3gp', 'webm'].includes(e)) {
    return {
      category: 'videos',
      mime: e === 'mov' ? 'video/quicktime' : 'video/mp4',
    };
  }
  if (['pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'odt'].includes(e)) {
    return {
      category: 'documents',
      mime: e === 'pdf' ? 'application/pdf' : 'application/octet-stream',
    };
  }
  if (['zip', 'rar', '7z', 'tar', 'gz'].includes(e)) {
    return { category: 'archives', mime: 'application/zip' };
  }
  if (['mp3', 'wav', 'flac', 'm4a', 'ogg'].includes(e)) {
    return { category: 'audio', mime: 'audio/wav' };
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
    lower.includes('.thumbnails') ||
    lower.includes('lost.dir') ||
    lower.includes('found.000') ||
    fn.startsWith('.trashed-') ||
    fn.endsWith('.chk') ||
    fn.endsWith('.tmp') ||
    fn.endsWith('.bak')
  );
}

function yearMonthFromTimestamp(ms: number): string {
  if (!ms || ms < 946684800000) return 'Без_даты';
  const dt = new Date(ms);
  const y = dt.getFullYear();
  if (y < 2000 || y > 2040) return 'Без_даты';
  return `${y}-${String(dt.getMonth() + 1).padStart(2, '0')}`;
}

/**
 * Scans files from a connected USB flash drive or Android/Phone folder offline,
 * sorting recovered photos/videos into Фото/ГГГГ-ММ and Видео/ГГГГ-ММ.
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
  let skippedBroken = 0;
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

    if (entry.file.size > 0 && entry.file.size <= 64 * 1024 * 1024) {
      const buf = new Uint8Array(await entry.file.arrayBuffer());
      if (isRawContainer) {
        const carved = await scanBufferForDeletedFiles(buf, mode, undefined, signal);
        skippedBroken += carved.summary.skippedBroken;
        for (const cf of carved.files) {
          recovered.push({
            ...cf,
            id: `usb-${i}-${cf.id}`,
            relativePath: entry.relativePath,
          });
        }
      } else if (isTrash || mode === 'deep' || entries.length <= 500) {
        const cleanName = entry.name.replace(/^\.trashed-\d+-/, '');
        const dotIdx = cleanName.lastIndexOf('.');
        const ext = dotIdx > 0 ? cleanName.slice(dotIdx + 1).toLowerCase() : 'bin';
        const info = classifyByExtension(ext);
        const dateFolder =
          ext === 'jpg' || ext === 'jpeg'
            ? extractExifYearMonth(buf) !== 'Без_даты'
              ? extractExifYearMonth(buf)
              : yearMonthFromTimestamp(entry.file.lastModified)
            : yearMonthFromTimestamp(entry.file.lastModified);

        recovered.push({
          id: `usb-file-${i}-${cleanName}`,
          name: cleanName,
          extension: ext,
          category: info.category,
          folderPath: buildFolderPath(info.category, ext, dateFolder, cleanName, entry.relativePath),
          dateFolder,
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
      skippedBroken,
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
    skippedBroken,
    currentSector: entries.length,
  });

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
      skippedBroken,
      totalRecoverableBytes,
      durationMs: Math.max(12, Math.round(performance.now() - startTime)),
      scannedBytes: totalBytes,
      completedCleanly: true,
    },
  };
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} МБ`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} ГБ`;
}
