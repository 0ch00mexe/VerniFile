import { buildZipBlob } from './zipBuilder';

function writeFat32DeletedEntry(
  buf: Uint8Array,
  entryOffset: number,
  shortName8: string,
  ext3: string,
  fileSize: number
) {
  // 0xE5 marks a deleted file in FAT12/FAT16/FAT32 directory tables
  buf[entryOffset] = 0xe5;
  const namePadded = shortName8.toUpperCase().padEnd(8, ' ').slice(0, 8);
  const extPadded = ext3.toUpperCase().padEnd(3, ' ').slice(0, 3);
  for (let i = 1; i < 8; i++) {
    buf[entryOffset + i] = namePadded.charCodeAt(i);
  }
  for (let i = 0; i < 3; i++) {
    buf[entryOffset + 8 + i] = extPadded.charCodeAt(i);
  }
  buf[entryOffset + 11] = 0x20; // Archive attribute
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
 * Generates a realistic 1.5 MB FAT32-formatted binary disk image (.img)
 * containing deleted PNG, JPEG, SVG, PDF, ZIP, JSON, and TXT files across raw sectors.
 */
export async function generateSampleDiskImage(): Promise<{
  bytes: Uint8Array;
  fileName: string;
}> {
  const totalSize = 1536 * 1024; // 1.5 MB (3072 sectors of 512 bytes)
  const disk = new Uint8Array(totalSize);
  const encoder = new TextEncoder();

  // Sector 0: FAT32 Boot Sector signature
  disk.set(encoder.encode('MSDOS5.0'), 3);
  disk[510] = 0x55;
  disk[511] = 0xaa;

  // Create real embedded binary payloads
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

    ctx.fillStyle = '#94a3b8';
    ctx.beginPath();
    ctx.moveTo(190, 260);
    ctx.lineTo(315, 150);
    ctx.lineTo(440, 260);
    ctx.closePath();
    ctx.fill();
  });

  const jpgBytes = await renderCanvasImage(480, 300, 'image/jpeg', (ctx) => {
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
    ctx.fillText('ARCHIVE PHOTO', 54, 155);
  });

  const svgBytes = encoder.encode(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" width="320" height="200">
  <rect width="320" height="200" rx="16" fill="#0f172a"/>
  <circle cx="160" cy="100" r="56" fill="none" stroke="#3b82f6" stroke-width="6"/>
  <path d="M135 100 L155 120 L190 80" fill="none" stroke="#22c55e" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>
</svg>`
  );

  const pdfBytes = buildMinimalValidPdf('VerniFile Recovery Verification Report', [
    'Document recovered successfully from unallocated sectors.',
    'Original filesystem: FAT32 / 512-byte sector alignment.',
    'Status: Intact header and %%EOF trailer verified.',
  ]);

  const innerNotes = encoder.encode(
    'Резервная копия заметок проекта\nДата: 2026-12-08\nВсе ключевые файлы сохранены.\n'
  );
  const zipBlob = buildZipBlob([{ name: 'notes_backup.txt', data: innerNotes }]);
  const zipBytes = new Uint8Array(await zipBlob.arrayBuffer());

  const jsonBytes = encoder.encode(
    JSON.stringify(
      {
        project: 'Studio Backup',
        createdAt: '2026-12-08T09:15:00Z',
        channels: ['raw-sectors', 'metadata-fat32'],
        checksumVerified: true,
      },
      null,
      2
    )
  );

  const txtBytes = encoder.encode(
    'Список важных дел и контактов:\n1. Проверить резервные копии внешнего SSD.\n2. Перенести фотографии из отпуска на основной диск.\n3. Сохранить отчёт за квартал в PDF.\n'
  );

  // Write FAT32 deleted directory table at Sector 32 (offset 16384)
  const fatDirOffset = 32 * 512;
  writeFat32DeletedEntry(disk, fatDirOffset + 0, 'PHOTO_01', 'PNG', pngBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 32, 'CAMERA02', 'JPG', jpgBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 64, 'REPORT26', 'PDF', pdfBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 96, 'BACKUP26', 'ZIP', zipBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 128, 'CONFIG26', 'JSN', jsonBytes.length);
  writeFat32DeletedEntry(disk, fatDirOffset + 160, 'NOTES_26', 'TXT', txtBytes.length);

  // Place files at clean sector offsets across the 1.5 MB image
  const writeAtSector = (sector: number, payload: Uint8Array) => {
    const byteOffset = sector * 512;
    if (byteOffset + payload.length < disk.length) {
      disk.set(payload, byteOffset);
    }
  };

  writeAtSector(64, pngBytes);
  writeAtSector(520, jpgBytes);
  writeAtSector(980, pdfBytes);
  writeAtSector(1120, zipBytes);
  writeAtSector(1300, svgBytes);
  writeAtSector(1420, jsonBytes);
  writeAtSector(1520, txtBytes);

  // Add one partially overwritten PNG near the end (missing IEND trailer)
  const brokenPngStart = new Uint8Array([
    0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52,
    0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x08, 0x02, 0x00, 0x00, 0x00,
  ]);
  writeAtSector(2400, brokenPngStart);

  return {
    bytes: disk,
    fileName: 'sample_flash_drive.img',
  };
}
