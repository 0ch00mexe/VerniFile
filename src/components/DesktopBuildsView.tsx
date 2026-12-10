import React, { useState } from 'react';
import { Download, Copy, Check, Monitor, Terminal, ShieldCheck, CheckCircle2 } from 'lucide-react';
import {
  PackageVersion,
  TargetOS,
  V2_HIGHLIGHTS,
  V3_HIGHLIGHTS,
  V4_HIGHLIGHTS,
  V5_HIGHLIGHTS,
  buildOsPackageZip,
  getMainScriptSource,
  getOsSpec,
} from '../utils/nativePackages';

export const DesktopBuildsView: React.FC = () => {
  const [selectedOs, setSelectedOs] = useState<TargetOS>('windows');
  const [version, setVersion] = useState<PackageVersion>('v5');
  const [copiedCmd, setCopiedCmd] = useState(false);
  const [showSource, setShowSource] = useState(false);

  const spec = getOsSpec(selectedOs, version);
  const scriptSource = getMainScriptSource(version);
  const versionLabel =
    version === 'v5'
      ? 'Версия 5.0'
      : version === 'v4'
      ? 'Версия 4.0'
      : version === 'v3'
      ? 'Версия 3.0'
      : version === 'v2'
      ? 'Версия 2.0'
      : 'Версия 1.0';
  const activeHighlights =
    version === 'v5'
      ? V5_HIGHLIGHTS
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
    <div className="max-w-5xl mx-auto px-6 py-8">
      <div className="mb-7">
        <h1 className="text-2xl sm:text-3xl font-bold text-slate-100 tracking-tight text-balance">
          Оффлайн-версии для Windows, macOS и Linux
        </h1>
        <p className="text-sm sm:text-base text-slate-400 mt-2 max-w-2xl leading-relaxed">
          ВерниФайл 5.0 — полностью оффлайн-программа для восстановления фото, видео и любых файлов с компьютера, телефона, флешек и дисков. Простой интерфейс в 2 экрана, мгновенный запуск и умная сортировка по папкам.
        </p>
      </div>

      {/* OS + Version Selectors */}
      <div className="flex flex-wrap items-center justify-between gap-4 mb-7">
        <div className="inline-flex items-center gap-1 p-1 bg-slate-900 border border-slate-800 rounded-xl">
          {(['windows', 'macos', 'linux'] as TargetOS[]).map((osKey) => {
            const active = selectedOs === osKey;
            const label = osKey === 'windows' ? 'Windows' : osKey === 'macos' ? 'macOS' : 'Linux';
            return (
              <button
                key={osKey}
                type="button"
                onClick={() => setSelectedOs(osKey)}
                className={`px-5 py-2 text-sm font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-500 ${
                  active
                    ? 'bg-slate-800 text-slate-100'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {label}
              </button>
            );
          })}
        </div>

        <div className="inline-flex items-center gap-1 p-1 bg-slate-900 border border-slate-800 rounded-xl overflow-x-auto">
          {(
            [
              { id: 'v5', label: 'Версия 5.0 (новая)' },
              { id: 'v4', label: 'v4.0' },
              { id: 'v3', label: 'v3.0' },
              { id: 'v2', label: 'v2.0' },
              { id: 'v1', label: 'v1.0' },
            ] as { id: PackageVersion; label: string }[]
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setVersion(item.id)}
              className={`px-3.5 py-2 text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
                version === item.id
                  ? 'bg-blue-600 text-white'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {/* What's new summary */}
      {activeHighlights && (
        <div className="bg-[#111827] border border-slate-800 rounded-xl p-6 mb-6">
          <h2 className="text-sm font-semibold text-slate-100 mb-3.5">
            {version === 'v5'
              ? 'Что нового в ВерниФайл v5.0'
              : version === 'v4'
              ? 'Возможности Версии 4.0'
              : version === 'v3'
              ? 'Возможности Версии 3.0'
              : 'Возможности Версии 2.0'}
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-2.5">
            {activeHighlights.map((item, idx) => (
              <div key={idx} className="flex items-start gap-2.5 text-xs sm:text-sm text-slate-300 leading-relaxed">
                <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                <span>{item}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Main OS Card */}
      <div className="bg-[#111827] border border-slate-800 rounded-xl overflow-hidden">
        <div className="p-6 sm:p-8 border-b border-slate-800 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-6">
          <div>
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400 mb-1.5">
              <span>{versionLabel}</span>
              <span aria-hidden="true">·</span>
              <span>{spec.arch}</span>
              <span aria-hidden="true">·</span>
              <span>Без интернета</span>
            </div>
            <h2 className="text-xl font-bold text-slate-100">
              ВерниФайл {version} для {spec.name}
            </h2>
            <p className="text-sm text-slate-400 mt-1">{spec.subtitle}</p>
          </div>

          <button
            type="button"
            onClick={() => handleDownloadPackage(selectedOs, version)}
            className="inline-flex items-center justify-center gap-2.5 px-6 py-3 text-sm font-semibold text-white bg-blue-600 hover:bg-blue-500 rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-500"
          >
            <Download className="w-4 h-4" />
            Скачать {version} для {spec.name} (.zip)
          </button>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-slate-800">
          {/* Steps */}
          <div className="lg:col-span-7 p-6 sm:p-8">
            <h3 className="text-sm font-semibold text-slate-100 mb-4">
              Как запустить оффлайн за 1 минуту
            </h3>
            <ol className="space-y-4">
              {spec.steps.map((step, index) => (
                <li key={index} className="flex items-start gap-3.5 text-sm text-slate-300 leading-relaxed">
                  <span className="w-6 h-6 rounded-md bg-slate-800 border border-slate-700 text-slate-200 font-mono text-xs font-semibold flex items-center justify-center shrink-0 mt-0.5 tabular-nums">
                    {index + 1}
                  </span>
                  <span>{step}</span>
                </li>
              ))}
            </ol>

            <div className="mt-6 pt-5 border-t border-slate-800">
              <button
                type="button"
                onClick={() => setShowSource((v) => !v)}
                className="text-xs font-semibold text-blue-400 hover:text-blue-300 transition-colors"
              >
                {showSource
                  ? 'Скрыть команды терминала и код'
                  : 'Для опытных пользователей: команда запуска и исходный код →'}
              </button>

              {showSource && (
                <div className="mt-4 space-y-3">
                  <div className="flex items-center justify-between gap-3 bg-[#0B1120] border border-slate-800 text-slate-100 rounded-lg px-4 py-2.5 font-mono text-xs">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <Terminal className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                      <code className="truncate">{spec.quickCommand}</code>
                    </div>
                    <button
                      type="button"
                      onClick={handleCopyCommand}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-sans font-medium text-slate-200 hover:text-white bg-slate-800 hover:bg-slate-700 rounded transition-colors whitespace-nowrap shrink-0"
                    >
                      {copiedCmd ? (
                        <>
                          <Check className="w-3.5 h-3.5 text-emerald-400" />
                          Скопировано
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
          <div className="lg:col-span-5 p-6 sm:p-8 bg-slate-900/50 flex flex-col justify-between gap-6">
            <div>
              <h3 className="text-sm font-semibold text-slate-100 mb-3">
                Что внутри и что нужно
              </h3>
              <div className="text-xs text-slate-400 space-y-1.5 font-mono mb-5">
                <div>• {spec.launcherFile}</div>
                <div>• {spec.mainScriptFile}</div>
                <div>• {spec.builderFile}</div>
                <div>• README_{spec.name}_{version}.txt</div>
              </div>

              <ul className="space-y-2 text-sm text-slate-300">
                {spec.requirements.map((req, idx) => (
                  <li key={idx} className="flex items-start gap-2">
                    <span className="text-slate-500 mt-0.5">—</span>
                    <span>{req}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="pt-4 border-t border-slate-800">
              <div className="flex items-start gap-2.5 text-xs text-slate-400 leading-relaxed">
                <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                <span>{spec.safetyNote}</span>
              </div>
            </div>
          </div>
        </div>

        {showSource && (
          <div className="border-t border-slate-800 bg-[#070B14] p-6 overflow-x-auto max-h-[420px]">
            <div className="flex items-center gap-2 text-xs text-slate-400 mb-3">
              <Monitor className="w-4 h-4" />
              <span>Исходный код: {spec.mainScriptFile}</span>
            </div>
            <pre className="font-mono text-xs text-slate-300 leading-relaxed">
              {scriptSource}
            </pre>
          </div>
        )}
      </div>

      {/* Quick download strip for all three platforms */}
      <div className="mt-6 grid grid-cols-1 md:grid-cols-3 gap-4">
        {(['windows', 'macos', 'linux'] as TargetOS[]).map((osKey) => {
          const item = getOsSpec(osKey, version);
          return (
            <div
              key={osKey}
              className="bg-[#111827] border border-slate-800 rounded-xl p-5 flex items-center justify-between gap-4"
            >
              <div className="min-w-0">
                <div className="text-sm font-semibold text-slate-100">
                  {item.name} ({version})
                </div>
                <div className="text-xs text-slate-400 truncate mt-0.5 font-mono">{item.launcherFile}</div>
              </div>
              <button
                type="button"
                onClick={() => handleDownloadPackage(osKey, version)}
                className="px-3.5 py-2 text-xs font-semibold text-slate-200 hover:text-white bg-slate-800 hover:bg-slate-700 rounded-lg transition-colors whitespace-nowrap shrink-0"
              >
                Скачать .zip
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
};
