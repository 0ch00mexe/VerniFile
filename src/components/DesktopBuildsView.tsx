import React, { useState } from 'react';
import { Download, Copy, Check, Monitor, Terminal, ShieldCheck } from 'lucide-react';
import {
  PackageVersion,
  TargetOS,
  V2_HIGHLIGHTS,
  V3_HIGHLIGHTS,
  V4_HIGHLIGHTS,
  V8_HIGHLIGHTS,
  buildOsPackageZip,
  getMainScriptSource,
  getOsSpec,
} from '../utils/nativePackages';

export const DesktopBuildsView: React.FC = () => {
  const [selectedOs, setSelectedOs] = useState<TargetOS>('windows');
  const [version, setVersion] = useState<PackageVersion>('v8');
  const [copiedCmd, setCopiedCmd] = useState(false);
  const [showSource, setShowSource] = useState(false);

  const spec = getOsSpec(selectedOs, version);
  const scriptSource = getMainScriptSource(version);
  const versionLabel =
    version === 'v8'
      ? 'VERSION 8.0'
      : version === 'v4'
      ? 'VERSION 4.0'
      : version === 'v3'
      ? 'VERSION 3.0'
      : version === 'v2'
      ? 'VERSION 2.0'
      : 'VERSION 1.0';

  const activeHighlights =
    version === 'v8'
      ? V8_HIGHLIGHTS
      : version === 'v4'
      ? V4_HIGHLIGHTS
      : version === 'v3'
      ? V3_HIGHLIGHTS
      : version === 'v2'
      ? V2_HIGHLIGHTS
      : null;

  const handleDownloadPackage = (os: TargetOS, ver: PackageVersion = version) => {
    const { blob, filename } = buildOsPackageZip(os, ver);
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const handleCopyCommand = async () => {
    try {
      await navigator.clipboard.writeText(spec.quickCommand);
      setCopiedCmd(true);
      setTimeout(() => setCopiedCmd(false), 1800);
    } catch {
      // Ignore clipboard restriction
    }
  };

  return (
    <div className="max-w-[1240px] mx-auto px-4 sm:px-6 py-10">
      {/* Header */}
      <div className="mb-8">
        <div className="inline-flex items-center gap-2 border border-[var(--text-heading)] px-2 py-1 text-[11px] font-bold uppercase tracking-wider mb-4">
          <span className="bg-[var(--text-heading)] text-[var(--bg-main)] px-1.5 py-0.5">DESKTOP</span>
          <span className="text-[var(--text-heading)]">WIN / MACOS / LINUX · OFFLINE</span>
        </div>
        <h1 className="text-3xl sm:text-5xl font-extrabold text-[var(--text-heading)] tracking-[-0.07em] leading-[0.98]">
          Настольная программа
        </h1>
        <p className="mt-4 pl-4 border-l-[3px] border-[var(--text-heading)] text-sm sm:text-base text-[var(--text-main)] max-w-2xl leading-relaxed">
          Лазарь v8.0 — автономная утилита для дисков ПК, флешек, SD-карт и телефонов Android/Huawei. Авторотация USB-сеанса устраняет подвисания каждые 10–20 минут без передёргивания кабеля.
        </p>
      </div>

      {/* OS + Version Selectors (sharp joined terminal tabs) */}
      <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
        <div className="inline-flex border border-[var(--text-heading)] bg-[var(--bg-main)]">
          {(['windows', 'macos', 'linux'] as TargetOS[]).map((osKey, idx) => {
            const active = selectedOs === osKey;
            const label = osKey === 'windows' ? 'WINDOWS' : osKey === 'macos' ? 'MACOS' : 'LINUX';
            return (
              <button
                key={osKey}
                type="button"
                onClick={() => setSelectedOs(osKey)}
                className={`px-5 py-2.5 text-xs font-bold tracking-wider transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                  idx > 0 ? 'border-l border-[var(--text-heading)]' : ''
                } ${
                  active
                    ? 'bg-[var(--text-heading)] text-[var(--bg-main)]'
                    : 'bg-[var(--bg-main)] text-[var(--text-heading)] hover:bg-[var(--bg-surface-elevated)]'
                }`}
              >
                {label}
              </button>
            );
          })}
        </div>

        <div className="inline-flex border border-[var(--text-heading)] bg-[var(--bg-main)] overflow-x-auto">
          {(
            [
              { id: 'v8', label: 'v8.0 (CURRENT)' },
              { id: 'v4', label: 'v4.0' },
              { id: 'v3', label: 'v3.0' },
              { id: 'v2', label: 'v2.0' },
              { id: 'v1', label: 'v1.0' },
            ] as { id: PackageVersion; label: string }[]
          ).map((item, idx) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setVersion(item.id)}
              className={`px-3.5 py-2.5 text-xs font-bold tracking-wider transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                idx > 0 ? 'border-l border-[var(--border-light)]' : ''
              } ${
                version === item.id
                  ? 'bg-[var(--text-heading)] text-[var(--bg-main)]'
                  : 'bg-[var(--bg-main)] text-[var(--text-muted)] hover:text-[var(--text-heading)]'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {/* What's new dossier */}
      {activeHighlights && (
        <div className="c33-card p-6 mb-6">
          <h2 className="c33-heading-prefix text-xs font-bold uppercase tracking-wider text-[var(--text-heading)] mb-4">
            {version === 'v8'
              ? 'ЧТО НОВОГО В ЛАЗАРЬ v8.0'
              : version === 'v4'
              ? 'ВОЗМОЖНОСТИ ВЕРСИИ 4.0'
              : version === 'v3'
              ? 'ВОЗМОЖНОСТИ ВЕРСИИ 3.0'
              : 'ВОЗМОЖНОСТИ ВЕРСИИ 2.0'}
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-x-8 gap-y-3">
            {activeHighlights.map((item, idx) => (
              <div
                key={idx}
                className="flex items-start gap-3 text-xs sm:text-sm text-[var(--text-main)] leading-relaxed pt-2 border-t border-dashed border-[var(--border-light)]"
              >
                <span className="text-[11px] font-bold text-[var(--text-muted)] tabular-nums shrink-0 mt-0.5">
                  {String(idx + 1).padStart(2, '0')}
                </span>
                <span>{item}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Main OS Terminal Window */}
      <div className="c33-card">
        <div className="px-5 py-2.5 bg-[var(--text-heading)] text-[var(--bg-main)] flex items-center justify-between text-xs font-bold uppercase tracking-wider">
          <span>
            PACKAGE // LAZARUS_{version.toUpperCase()}_{spec.name.toUpperCase()}
          </span>
          <span>{spec.arch} · 0 BYTES NET</span>
        </div>

        <div className="p-6 sm:p-8 border-b border-[var(--text-heading)] flex flex-col sm:flex-row sm:items-center sm:justify-between gap-6">
          <div>
            <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)] uppercase mb-2">
              <span>{versionLabel}</span>
              <span aria-hidden="true">/</span>
              <span>{spec.arch}</span>
              <span aria-hidden="true">/</span>
              <span>OFFLINE</span>
            </div>
            <h2 className="text-2xl font-extrabold text-[var(--text-heading)] tracking-[-0.05em]">
              Лазарь {version} для {spec.name}
            </h2>
            <p className="text-xs sm:text-sm text-[var(--text-main)] mt-1.5 max-w-2xl leading-relaxed">
              {spec.subtitle}
            </p>
          </div>

          <button
            type="button"
            onClick={() => handleDownloadPackage(selectedOs, version)}
            className="c33-btn-primary inline-flex items-center justify-center gap-2.5 px-6 py-3.5 text-xs uppercase tracking-wider whitespace-nowrap shrink-0 cursor-pointer"
          >
            <Download className="w-4 h-4" />
            Скачать {version} · {spec.name} (.zip)
          </button>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-[var(--text-heading)]">
          {/* Steps */}
          <div className="lg:col-span-7 p-6 sm:p-8">
            <h3 className="c33-heading-prefix text-xs font-bold uppercase tracking-wider text-[var(--text-heading)] mb-5">
              БЫСТРЫЙ СТАРТ (ОФФЛАЙН)
            </h3>
            <ol className="space-y-4">
              {spec.steps.map((step, index) => (
                <li
                  key={index}
                  className="flex items-start gap-3.5 text-xs sm:text-sm text-[var(--text-main)] leading-relaxed"
                >
                  <span className="w-6 h-6 border border-[var(--text-heading)] text-[var(--text-heading)] text-xs font-bold flex items-center justify-center shrink-0 mt-0.5 tabular-nums">
                    {index + 1}
                  </span>
                  <span>{step}</span>
                </li>
              ))}
            </ol>

            <div className="mt-6 pt-5 border-t border-dashed border-[var(--border-light)]">
              <button
                type="button"
                onClick={() => setShowSource((v) => !v)}
                className="text-xs font-bold uppercase tracking-wider text-[var(--text-heading)] underline underline-offset-4 hover:opacity-75 transition-opacity cursor-pointer"
              >
                {showSource
                  ? 'Скрыть команду запуска и исходный код'
                  : 'Для разработчиков: команда CLI и исходный код →'}
              </button>

              {showSource && (
                <div className="mt-4">
                  <div className="flex items-center justify-between gap-3 bg-[var(--bg-surface-elevated)] border border-[var(--text-heading)] text-[var(--text-heading)] px-4 py-2.5 text-xs">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <Terminal className="w-3.5 h-3.5 text-[var(--text-muted)] shrink-0" />
                      <code className="truncate">{spec.quickCommand}</code>
                    </div>
                    <button
                      type="button"
                      onClick={handleCopyCommand}
                      className="c33-btn-secondary inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] uppercase whitespace-nowrap shrink-0 cursor-pointer"
                    >
                      {copiedCmd ? (
                        <>
                          <Check className="w-3.5 h-3.5" />
                          OK
                        </>
                      ) : (
                        <>
                          <Copy className="w-3.5 h-3.5" />
                          Копировать
                        </>
                      )}
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Requirements & Safety */}
          <div className="lg:col-span-5 p-6 sm:p-8 bg-[var(--bg-surface-elevated)] flex flex-col justify-between gap-6">
            <div>
              <h3 className="c33-heading-prefix text-xs font-bold uppercase tracking-wider text-[var(--text-heading)] mb-4">
                СОСТАВ АРХИВА И ТРЕБОВАНИЯ
              </h3>
              <div className="text-xs text-[var(--text-heading)] space-y-1.5 mb-5 p-3 border border-dashed border-[var(--border-light)] bg-[var(--bg-main)]">
                <div>./{spec.launcherFile}</div>
                <div>./{spec.mainScriptFile}</div>
                <div>./{spec.builderFile}</div>
                <div>./README_{spec.name}_{version}.txt</div>
              </div>

              <ul className="space-y-2.5 text-xs sm:text-sm text-[var(--text-main)]">
                {spec.requirements.map((req, idx) => (
                  <li key={idx} className="flex items-start gap-2">
                    <span className="text-[var(--text-muted)] mt-0.5">—</span>
                    <span>{req}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="pt-4 border-t border-dashed border-[var(--border-light)]">
              <div className="flex items-start gap-2.5 text-xs text-[var(--text-muted)] leading-relaxed">
                <ShieldCheck className="w-4 h-4 text-[var(--text-heading)] shrink-0 mt-0.5" />
                <span>{spec.safetyNote}</span>
              </div>
            </div>
          </div>
        </div>

        {showSource && (
          <div className="border-t border-[var(--text-heading)] bg-[var(--bg-main)] p-6 overflow-x-auto max-h-[420px]">
            <div className="flex items-center gap-2 text-xs text-[var(--text-muted)] uppercase mb-3">
              <Monitor className="w-4 h-4" />
              <span>SOURCE // {spec.mainScriptFile}</span>
            </div>
            <pre className="text-xs text-[var(--text-main)] leading-relaxed">
              {scriptSource}
            </pre>
          </div>
        )}
      </div>

      {/* Joined 3-column quick download strip (coren33.com grid anatomy) */}
      <div className="mt-6 grid grid-cols-1 md:grid-cols-3 border-t border-l border-[var(--text-heading)] bg-[var(--bg-main)]">
        {(['windows', 'macos', 'linux'] as TargetOS[]).map((osKey) => {
          const item = getOsSpec(osKey, version);
          return (
            <div
              key={osKey}
              className="border-r border-b border-[var(--text-heading)] p-5 flex items-center justify-between gap-4"
            >
              <div className="min-w-0">
                <div className="text-sm font-bold uppercase text-[var(--text-heading)]">
                  {item.name} · {version}
                </div>
                <div className="text-xs text-[var(--text-muted)] truncate mt-1">
                  ./{item.launcherFile}
                </div>
              </div>
              <button
                type="button"
                onClick={() => handleDownloadPackage(osKey, version)}
                className="c33-btn-secondary px-3.5 py-2 text-xs uppercase whitespace-nowrap shrink-0 cursor-pointer"
              >
                .ZIP ↓
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
};
