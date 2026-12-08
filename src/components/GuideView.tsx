import React from 'react';
import { HardDriveDownload, Layers, ShieldAlert, ArrowRight } from 'lucide-react';

interface GuideViewProps {
  onGoToRecovery: () => void;
  onGoToDesktop: () => void;
}

export const GuideView: React.FC<GuideViewProps> = ({
  onGoToRecovery,
  onGoToDesktop,
}) => {
  return (
    <div className="max-w-4xl mx-auto px-6 py-8">
      <div className="mb-8">
        <h1 className="text-2xl sm:text-3xl font-bold text-slate-900 tracking-tight text-balance">
          Как безопасно восстановить удалённые файлы
        </h1>
        <p className="text-sm sm:text-base text-slate-600 mt-2 leading-relaxed">
          Когда файл удаляется или очищается корзина, сами данные физически остаются в секторах накопителя, пока поверх них не запишется новая информация.
        </p>
      </div>

      <div className="bg-white border border-slate-200 rounded-xl divide-y divide-slate-200">
        <div className="p-6 sm:p-8 flex items-start gap-4">
          <div className="w-10 h-10 rounded-lg bg-slate-100 border border-slate-200 flex items-center justify-center shrink-0">
            <ShieldAlert className="w-5 h-5 text-amber-600" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              1. Прекратите запись на проблемный диск
            </h2>
            <p className="text-sm text-slate-600 mt-1.5 leading-relaxed">
              Не устанавливайте программы, не копируйте файлы и не скачивайте торренты на тот же раздел, где находились удалённые данные. Любая новая запись может затереть свободные кластеры.
            </p>
          </div>
        </div>

        <div className="p-6 sm:p-8 flex items-start gap-4">
          <div className="w-10 h-10 rounded-lg bg-slate-100 border border-slate-200 flex items-center justify-center shrink-0">
            <HardDriveDownload className="w-5 h-5 text-blue-600" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              2. Сохраняйте результат на другой накопитель
            </h2>
            <p className="text-sm text-slate-600 mt-1.5 leading-relaxed">
              Если вы восстанавливаете файлы с флешки или диска D:, всегда указывайте папку сохранения на другой диск (например, на рабочий стол диска C: или внешний SSD).
            </p>
          </div>
        </div>

        <div className="p-6 sm:p-8 flex items-start gap-4">
          <div className="w-10 h-10 rounded-lg bg-slate-100 border border-slate-200 flex items-center justify-center shrink-0">
            <Layers className="w-5 h-5 text-slate-700" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              3. Образ диска в браузере или настольная программа для ПК
            </h2>
            <p className="text-sm text-slate-600 mt-1.5 leading-relaxed">
              Во вкладке «Восстановление» вы можете проверить любой бинарный образ (<span className="font-mono">.img</span>, <span className="font-mono">.dd</span>, <span className="font-mono">.raw</span>) прямо здесь — все вычисления выполняются локально в вашей памяти без отправки в интернет. Для прямого сканирования физических дисков используйте отдельную сборку для Windows, macOS или Linux.
            </p>
          </div>
        </div>
      </div>

      <div className="mt-6 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={onGoToRecovery}
          className="inline-flex items-center gap-2 px-5 py-2.5 text-sm font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors whitespace-nowrap shrink-0"
        >
          Перейти к восстановлению
          <ArrowRight className="w-4 h-4" />
        </button>
        <button
          type="button"
          onClick={onGoToDesktop}
          className="inline-flex items-center gap-2 px-5 py-2.5 text-sm font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 rounded-lg transition-colors whitespace-nowrap shrink-0"
        >
          Скачать версию для ПК
        </button>
      </div>
    </div>
  );
};
