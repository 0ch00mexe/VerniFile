import { buildZipBlob } from './zipBuilder';

function writeFat32DeletedEntry(
  buf: Uint8Array,
  entryOffset: number,
  shortName8: string,
  ext3: string,
  fileSize: number
) {
  buf[entryOffset] = 0xe5;
  const namePadded = shortName8.toUpperCase().padEnd(8, ' ').slice(0, 8);
  const extPadded = ext3.toUpperCase().padEnd(3, ' ').slice(0, 3);
  for (let i = 1; i < 8; i++) {
    buf[entryOffset + i] = namePadded.charCodeAt(i);
  }
  for (let i = 0; i < 3; i++) {
    buf[entryOffset + 8 + i] = extPadded.charCodeAt(i);
  }
  buf[entryOffset + 11] = 0x20;
  const view = new DataView(buf.buffer, buf.byteOffset + entryOffset, 32);
  view.setUint32(28, fileSize, true);
}

async function renderCanvasImage(
  width: number,
  height: number,
  mime: 'image/png' | 'image/jpeg',
  draw: (ctx: CanvasRenderingContext2D) => void
): Promise<Uint8Array> {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    draw(ctx);
  }
  const blob = await new Promise<Blob>((resolve) => {
    canvas.toBlob((b) => resolve(b ?? new Blob()), mime, 0.92);
  });
  return new Uint8Array(await blob.arrayBuffer());
}

/**
 * Inject a clean EXIF APP1 DateTimeOriginal segment right after SOI (\xff\xd8)
 * so the folder-sorting engine groups this photo into Фото/2026-11/.
 */
function injectExifDateIntoJpeg(jpeg: Uint8Array, dateStr: string): Uint8Array {
  if (jpeg.length < 4 || jpeg[0] !== 0xff || jpeg[1] !== 0xd8) return jpeg;
  const payload = new TextEncoder().encode(`Exif\0\0${dateStr}\0`);
  const segLen = payload.length + 2;
  const app1 = new Uint8Array(2 + segLen);
  app1[0] = 0xff;
  app1[1] = 0xe1;
  app1[2] = (segLen >> 8) & 0xff;
  app1[3] = segLen & 0xff;
  app1.set(payload, 4);

  const out = new Uint8Array(jpeg.length + app1.length);
  out.set(jpeg.subarray(0, 2), 0);
  out.set(app1, 2);
  out.set(jpeg.subarray(2), 2 + app1.length);
  return out;
}

/**
 * Builds a structurally valid ISOBMFF MP4 box container (ftyp + moov/mvhd + mdat)
 * with a real Mac-epoch creation timestamp (2026-10) so v2 video carving & date sorting can be tested.
 */
function buildSampleMp4Container(): Uint8Array {
  const makeBox = (type: string, body: Uint8Array): Uint8Array => {
    const out = new Uint8Array(8 + body.length);
    const view = new DataView(out.buffer);
    view.setUint32(0, out.length, false);
    for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i);
    out.set(body, 8);
    return out;
  };

  // ftyp box: isom + minor(512) + isom + mp42
  const ftypBody = new Uint8Array(16);
  const ftypStr = 'isom\x00\x00\x02\x00isommp42';
  for (let i = 0; i < 16; i++) ftypBody[i] = ftypStr.charCodeAt(i);
  const ftyp = makeBox('ftyp', ftypBody);

  // mvhd box (version 0, 100 bytes body) with creation_time = 2026-10-15T12:00:00Z
  const mvhdBody = new Uint8Array(100);
  const mv = new DataView(mvhdBody.buffer);
  const unixTs = Math.floor(Date.UTC(2026, 9, 15, 12, 0, 0) / 1000);
  const macTs = unixTs + 2082844800;
  mv.setUint32(4, macTs, false); // creation_time
  mv.setUint32(8, macTs, false); // modification_time
  mv.setUint32(12, 1000, false); // timescale
  mv.setUint32(16, 5000, false); // duration (5 sec)
  const mvhd = makeBox('mvhd', mvhdBody);
  const moov = makeBox('moov', mvhd);

  // mdat box (24 KB payload including a decoy JPEG signature inside to prove v2 skips video internals!)
  const mdatBody = new Uint8Array(24 * 1024);
  mdatBody[1024] = 0xff;
  mdatBody[1025] = 0xd8;
  mdatBody[1026] = 0xff;
  mdatBody[1027] = 0xe0;
  const mdat = makeBox('mdat', mdatBody);

  const total = new Uint8Array(ftyp.length + moov.length + mdat.length);
  total.set(ftyp, 0);
  total.set(moov, ftyp.length);
  total.set(mdat, ftyp.length + moov.length);
  return total;
}

function buildMinimalValidPdf(title: string, lines: string[]): Uint8Array {
  const encoder = new TextEncoder();
  const streamBody = [
    'BT',
    '/F1 18 Tf',
    '54 740 Td',
    `(${title}) Tj`,
    '/F1 12 Tf',
    ...lines.map((l, idx) => `0 ${idx === 0 ? -32 : -20} Td (${l}) Tj`),
    'ET',
  ].join('\n');

  const objects = [
    '1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n',
    '2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n',
    '3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n',
    `4 0 obj\n<< /Length ${streamBody.length} >>\nstream\n${streamBody}\nendstream\nendobj\n`,
    '5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n',
  ];

  let pdf = '%PDF-1.4\n';
  const offsets: number[] = [0];
  for (const obj of objects) {
    offsets.push(pdf.length);
    pdf += obj;
  }
  const xrefStart = pdf.length;
  pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (let i = 1; i <= objects.length; i++) {
    pdf += `${String(offsets[i]).padStart(10, '0')} 00000 n \n`;
  }
  pdf += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefStart}\n%%EOF\n`;
  return encoder.encode(pdf);
}

/**
 * Generates a realistic 1.5 MB FAT32 binary disk image containing:
 * - Dated JPEG photo (2026-11), PNG photo, SVG graphic
 * - Dated MP4 video (2026-10) with internal decoy frame signature
 * - PDF document, ZIP archive, JSON, TXT
 * - Two broken/corrupted fragments (to prove v2 filters out unopenable files automatically)
 */
export async function generateSampleDiskImage(): Promise<{
  bytes: Uint8Array;
  fileName: string;
}> {
  const totalSize = 1536 * 1024;
  const disk = new Uint8Array(totalSize);
  const encoder = new TextEncoder();

  disk.set(encoder.encode('MSDOS5.0'), 3);
  disk[510] = 0x55;
  disk[511] = 0xaa;

  const pngBytes = await renderCanvasImage(480, 300, 'image/png', (ctx) => {
    const grad = ctx.createLinearGradient(0, 0, 480, 300);
    grad.addColorStop(0, '#0f172a');
    grad.addColorStop(1, '#1e3a8a');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 480, 300);
    ctx.fillStyle = '#38bdf8';
    ctx.beginPath();
    ctx.arc(360, 95, 42, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#e2e8f0';
    ctx.beginPath();
    ctx.moveTo(40, 260);
    ctx.lineTo(175, 130);
    ctx.lineTo(290, 260);
    ctx.closePath();
    ctx.fill();
  });

  const rawJpgBytes = await renderCanvasImage(480, 300, 'image/jpeg', (ctx) => {
    ctx.fillStyle = '#f8fafc';
    ctx.fillRect(0, 0, 480, 300);
    ctx.fillStyle = '#2563eb';
    ctx.fillRect(40, 44, 180, 212);
    ctx.fillStyle = '#0f172a';
    ctx.fillRect(240, 44, 200, 96);
    ctx.fillStyle = '#e2e8f0';
    ctx.fillRect(240, 156, 200, 100);
    ctx.fillStyle = '#ffffff';
    ctx.font = 'bold 20px sans-serif';
    ctx.fillText('VACATION 2026', 54, 155);
  });
  const jpgBytes = injectExifDateIntoJpeg(rawJpgBytes, '2026:11:18 14:22:05');

  const mp4Bytes = buildSampleMp4Container();

  const pdfBytes = buildMinimalValidPdf('VerniFile v2 Recovery Report', [
    'Document recovered and verified strictly offline.',
    'All files are sorted automatically into dated folders.',
    'Broken fragments were automatically filtered out.',
  ]);

  const innerNotes = encoder.encode(
    'Резервная копия заметок проекта\nДата: 2026-12-08\nВсе ключевые файлы сохранены.\n'
  );
  const zipBlob = buildZipBlob([{ name: 'notes_backup.txt', data: innerNotes }]);
  const zipBytes = new Uint8Array(await zipBlob.arrayBuffer());

  const txtBytes = encoder.encode(
    'Список важных дел и контактов:\n1. Проверить резервные копии внешнего SSD.\n2. Перенести фотографии из отпуска на основной диск.\n3. Сохранить отчёт за квартал в PDF.\n'
  );

  // FAT32 deleted entries
  const fatDirOffset = 32 * 512;
  writeFat32DeletedEntry(disk, fatDirOffset + 0, 'PHOTO_01', 'PNG', pngBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 32, 'CAMERA02', 'JPG', jpgBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 64, 'VIDEO_01', 'MP4', mp4Bytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 96, 'REPORT26', 'PDF', pdfBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 128, 'BACKUP26', 'ZIP', zipBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 160, 'NOTES_26', 'TXT', txtBytes.length);

  const writeAtSector = (sector: number, payload: Uint8Array) => {
    const byteOffset = sector * 512;
    if (byteOffset + payload.length < disk.length) {
      disk.set(payload, byteOffset);
    }
  };

  writeAtSector(64, pngBytes);
  writeAtSector(520, jpgBytes);
  writeAtSector(900, mp4Bytes);
  writeAtSector(1120, pdfBytes);
  writeAtSector(1200, zipBytes);
  writeAtSector(1420, txtBytes);

  // Two intentionally broken fragments (missing IEND / corrupted JPEG) that v2 must filter out
  const brokenPngStart = new Uint8Array([
    0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52,
    0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x08, 0x02, 0x00, 0x00, 0x00,
  ]);
  writeAtSector(2400, brokenPngStart);
  writeAtSector(2500, new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0x00, 0x99, 0x88]));

  return {
    bytes: disk,
    fileName: 'sample_flash_drive.img',
  };
}
