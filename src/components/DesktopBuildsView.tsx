import React, { useState } from 'react';
import { Download, Copy, Check, Monitor, Terminal, ShieldCheck, CheckCircle2 } from 'lucide-react';
import {
  PackageVersion,
  TargetOS,
  V2_HIGHLIGHTS,
  V3_HIGHLIGHTS,
  buildOsPackageZip,
  getMainScriptSource,
  getOsSpec,
} from '../utils/nativePackages';

export const DesktopBuildsView: React.FC = () => {
  const [selectedOs, setSelectedOs] = useState<TargetOS>('windows');
  const [version, setVersion] = useState<PackageVersion>('v3');
  const [copiedCmd, setCopiedCmd] = useState(false);
  const [showSource, setShowSource] = useState(false);

  const spec = getOsSpec(selectedOs, version);
  const scriptSource = getMainScriptSource(version);
  const versionLabel = version === 'v3' ? 'Версия 3.0' : version === 'v2' ? 'Версия 2.0' : 'Версия 1.0';
  const activeHighlights = version === 'v3' ? V3_HIGHLIGHTS : version === 'v2' ? V2_HIGHLIGHTS : null;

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
        <h1 className="text-2xl sm:text-3xl font-bold text-slate-900 tracking-tight text-balance">
          Оффлайн-версии для Windows, macOS и Linux
        </h1>
        <p className="text-sm sm:text-base text-slate-600 mt-2 max-w-2xl leading-relaxed">
          Полностью автономные программы без доступа в сеть. Версия 3.0 объединяет чтение NTFS MFT и глубокое восстановление видео до 64 ГБ для любых флешек, HDD/SSD и телефонов.
        </p>
      </div>

      {/* OS + Version Selectors */}
      <div className="flex flex-wrap items-center justify-between gap-4 mb-7">
        <div className="inline-flex items-center gap-1 p-1 bg-slate-200/70 rounded-xl">
          {(['windows', 'macos', 'linux'] as TargetOS[]).map((osKey) => {
            const active = selectedOs === osKey;
            const label = osKey === 'windows' ? 'Windows' : osKey === 'macos' ? 'macOS' : 'Linux';
            return (
              <button
                key={osKey}
                type="button"
                onClick={() => setSelectedOs(osKey)}
                className={`px-5 py-2 text-sm font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-600 ${
                  active
                    ? 'bg-white text-slate-900 shadow-xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {label}
              </button>
            );
          })}
        </div>

        <div className="inline-flex items-center gap-1 p-1 bg-slate-200/70 rounded-xl">
          <button
            type="button"
            onClick={() => setVersion('v3')}
            className={`px-4 py-2 text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
              version === 'v3'
                ? 'bg-white text-slate-900 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Версия 3.0 (рекомендуется)
          </button>
          <button
            type="button"
            onClick={() => setVersion('v2')}
            className={`px-4 py-2 text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
              version === 'v2'
                ? 'bg-white text-slate-900 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Версия 2.0
          </button>
          <button
            type="button"
            onClick={() => setVersion('v1')}
            className={`px-4 py-2 text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${
              version === 'v1'
                ? 'bg-white text-slate-900 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Версия 1.0
          </button>
        </div>
      </div>

      {/* What's new summary */}
      {activeHighlights && (
        <div className="bg-white border border-slate-200 rounded-xl p-6 mb-6">
          <h2 className="text-sm font-semibold text-slate-900 mb-3">
            {version === 'v3'
              ? 'Главные возможности Версии 3.0'
              : 'Что исправлено и добавлено в Версии 2.0'}
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-2.5">
            {activeHighlights.map((item, idx) => (
              <div key={idx} className="flex items-start gap-2.5 text-xs sm:text-sm text-slate-700 leading-relaxed">
                <CheckCircle2 className="w-4 h-4 text-green-600 shrink-0 mt-0.5" />
                <span>{item}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Main OS Card */}
      <div className="bg-white border border-slate-200 rounded-xl overflow-hidden">
        <div className="p-6 sm:p-8 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-6">
          <div>
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500 mb-1.5">
              <span>{versionLabel}</span>
              <span aria-hidden="true">·</span>
              <span>{spec.arch}</span>
              <span aria-hidden="true">·</span>
              <span>Без интернета</span>
            </div>
            <h2 className="text-xl font-bold text-slate-900">
              ВерниФайл {version} для {spec.name}
            </h2>
            <p className="text-sm text-slate-600 mt-1">{spec.subtitle}</p>
          </div>

          <button
            type="button"
            onClick={() => handleDownloadPackage(selectedOs, version)}
            className="inline-flex items-center justify-center gap-2.5 px-6 py-3 text-sm font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-blue-600"
          >
            <Download className="w-4 h-4" />
            Скачать {version} для {spec.name} (.zip)
          </button>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-slate-200">
          {/* Steps */}
          <div className="lg:col-span-7 p-6 sm:p-8">
            <h3 className="text-sm font-semibold text-slate-900 mb-4">
              Как запустить оффлайн за 1 минуту
            </h3>
            <ol className="space-y-4">
              {spec.steps.map((step, index) => (
                <li key={index} className="flex items-start gap-3.5 text-sm text-slate-700 leading-relaxed">
                  <span className="w-6 h-6 rounded-md bg-slate-100 border border-slate-200 text-slate-800 font-mono text-xs font-semibold flex items-center justify-center shrink-0 mt-0.5 tabular-nums">
                    {index + 1}
                  </span>
                  <span>{step}</span>
                </li>
              ))}
            </ol>

            <div className="mt-6 pt-5 border-t border-slate-100">
              <button
                type="button"
                onClick={() => setShowSource((v) => !v)}
                className="text-xs font-semibold text-blue-600 hover:text-blue-700 transition-colors"
              >
                {showSource
                  ? 'Скрыть команды терминала и код'
                  : 'Для опытных пользователей: команда запуска и исходный код →'}
              </button>

              {showSource && (
                <div className="mt-4 space-y-3">
                  <div className="flex items-center justify-between gap-3 bg-slate-900 text-slate-100 rounded-lg px-4 py-2.5 font-mono text-xs">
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
                          <Check className="w-3.5 h-3.5 text-green-400" />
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
          <div className="lg:col-span-5 p-6 sm:p-8 bg-slate-50/60 flex flex-col justify-between gap-6">
            <div>
              <h3 className="text-sm font-semibold text-slate-900 mb-3">
                Что внутри и что нужно
              </h3>
              <div className="text-xs text-slate-600 space-y-1.5 font-mono mb-5">
                <div>• {spec.launcherFile}</div>
                <div>• {spec.mainScriptFile}</div>
                <div>• {spec.builderFile}</div>
                <div>• README_{spec.name}_{version}.txt</div>
              </div>

              <ul className="space-y-2 text-sm text-slate-600">
                {spec.requirements.map((req, idx) => (
                  <li key={idx} className="flex items-start gap-2">
                    <span className="text-slate-400 mt-0.5">—</span>
                    <span>{req}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="pt-4 border-t border-slate-200">
              <div className="flex items-start gap-2.5 text-xs text-slate-600 leading-relaxed">
                <ShieldCheck className="w-4 h-4 text-green-700 shrink-0 mt-0.5" />
                <span>{spec.safetyNote}</span>
              </div>
            </div>
          </div>
        </div>

        {showSource && (
          <div className="border-t border-slate-200 bg-slate-950 p-6 overflow-x-auto max-h-[420px]">
            <div className="flex items-center gap-2 text-xs text-slate-400 mb-3">
              <Monitor className="w-4 h-4" />
              <span>Исходный код: {spec.mainScriptFile}</span>
            </div>
            <pre className="font-mono text-xs text-slate-200 leading-relaxed">
              {scriptSource}
            </pre>
          </div>
        )}
      </div>

      {/* Quick download strip for all three platforms */}
      <div className="mt-8 grid grid-cols-1 md:grid-cols-3 gap-4">
        {(['windows', 'macos', 'linux'] as TargetOS[]).map((osKey) => {
          const item = getOsSpec(osKey, version);
          return (
            <div
              key={osKey}
              className="bg-white border border-slate-200 rounded-xl p-5 flex items-center justify-between gap-4"
            >
              <div className="min-w-0">
                <div className="text-sm font-semibold text-slate-900">
                  {item.name} ({version})
                </div>
                <div className="text-xs text-slate-500 truncate mt-0.5">{item.launcherFile}</div>
              </div>
              <button
                type="button"
                onClick={() => handleDownloadPackage(osKey, version)}
                className="px-3.5 py-2 text-xs font-semibold text-slate-700 hover:text-slate-900 bg-slate-100 hover:bg-slate-200 rounded-lg transition-colors whitespace-nowrap shrink-0"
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
