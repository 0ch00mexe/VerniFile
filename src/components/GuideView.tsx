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
        <h1 className="text-2xl sm:text-3xl font-bold text-slate-100 tracking-tight text-balance">
          Как безопасно восстановить удалённые файлы
        </h1>
        <p className="text-sm sm:text-base text-slate-400 mt-2 leading-relaxed">
          Когда файл удаляется или очищается корзина, сами данные физически остаются в секторах накопителя или кэше мессенджеров, пока поверх них не запишется новая информация.
        </p>
      </div>

      <div className="bg-[#111827] border border-slate-800 rounded-xl divide-y divide-slate-800">
        <div className="p-6 sm:p-8 flex items-start gap-4">
          <div className="w-10 h-10 rounded-lg bg-slate-800/80 border border-slate-700 flex items-center justify-center shrink-0">
            <ShieldAlert className="w-5 h-5 text-amber-400" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-slate-100">
              1. Прекратите запись на проблемный носитель
            </h2>
            <p className="text-sm text-slate-400 mt-1.5 leading-relaxed">
              Не устанавливайте программы, не копируйте файлы и не снимайте новые видео на ту же флешку, диск или телефон. Любая новая запись может перезаписать удалённые кластеры.
            </p>
          </div>
        </div>

        <div className="p-6 sm:p-8 flex items-start gap-4">
          <div className="w-10 h-10 rounded-lg bg-slate-800/80 border border-slate-700 flex items-center justify-center shrink-0">
            <HardDriveDownload className="w-5 h-5 text-blue-400" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-slate-100">
              2. Сохраняйте результат на другой накопитель
            </h2>
            <p className="text-sm text-slate-400 mt-1.5 leading-relaxed">
              Если вы восстанавливаете файлы с телефона, флешки или диска компьютера, всегда указывайте папку сохранения на другой диск. ВерниФайл v5.0 сам подберёт безопасный диск и разложит всё по папкам: Фото с камеры, Скриншоты, Картинки, Мессенджеры и Видео.
            </p>
          </div>
        </div>

        <div className="p-6 sm:p-8 flex items-start gap-4">
          <div className="w-10 h-10 rounded-lg bg-slate-800/80 border border-slate-700 flex items-center justify-center shrink-0">
            <Layers className="w-5 h-5 text-slate-300" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-slate-100">
              3. Образ диска в браузере или настольная Версия 4.0 для ПК
            </h2>
            <p className="text-sm text-slate-400 mt-1.5 leading-relaxed">
              Во вкладке «Восстановление» вы можете проверить любой бинарный образ (<span className="font-mono text-slate-300">.img</span>, <span className="font-mono text-slate-300">.dd</span>, <span className="font-mono text-slate-300">.raw</span>) локально без интернета. Для дисков ПК (Корзина + NTFS), телефонов Android (кэш Telegram/WhatsApp/VK) и видео до 64 ГБ используйте настольную версию v5.0 для Windows, macOS или Linux.
            </p>
          </div>
        </div>
      </div>

      <div className="mt-6 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={onGoToRecovery}
          className="inline-flex items-center gap-2 px-5 py-2.5 text-sm font-semibold text-white bg-blue-600 hover:bg-blue-500 rounded-lg transition-colors whitespace-nowrap shrink-0"
        >
          Перейти к восстановлению
          <ArrowRight className="w-4 h-4" />
        </button>
        <button
          type="button"
          onClick={onGoToDesktop}
          className="inline-flex items-center gap-2 px-5 py-2.5 text-sm font-semibold text-slate-200 bg-slate-800 border border-slate-700 hover:bg-slate-700 rounded-lg transition-colors whitespace-nowrap shrink-0"
        >
          Скачать ВерниФайл v5.0
        </button>
      </div>
    </div>
  );
};
