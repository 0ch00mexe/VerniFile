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
    <div className="max-w-[1040px] mx-auto px-4 sm:px-6 py-10">
      <div className="mb-8">
        <div className="inline-flex items-center gap-2 border border-[var(--text-heading)] px-2 py-1 text-[11px] font-bold uppercase tracking-wider mb-4">
          <span className="bg-[var(--text-heading)] text-[var(--bg-main)] px-1.5 py-0.5">MANUAL</span>
          <span className="text-[var(--text-heading)]">3 ПРАВИЛА БЕЗОПАСНОСТИ</span>
        </div>
        <h1 className="text-3xl sm:text-5xl font-extrabold text-[var(--text-heading)] tracking-[-0.07em] leading-[0.98]">
          Как безопасно вернуть файлы
        </h1>
        <p className="mt-4 pl-4 border-l-[3px] border-[var(--text-heading)] text-sm sm:text-base text-[var(--text-main)] max-w-2xl leading-relaxed">
          После удаления или очистки корзины сами данные физически остаются в секторах носителя или кэше мессенджеров, пока поверх них не запишется новая информация.
        </p>
      </div>

      <div className="c33-card divide-y divide-[var(--text-heading)]">
        <div className="p-6 sm:p-8 flex items-start gap-5">
          <div className="w-10 h-10 border border-[var(--text-heading)] bg-[var(--bg-surface-elevated)] flex items-center justify-center shrink-0">
            <ShieldAlert className="w-5 h-5 text-[var(--text-heading)]" />
          </div>
          <div>
            <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-muted)] mb-1">
              01 · READ-ONLY
            </div>
            <h2 className="text-base sm:text-lg font-bold text-[var(--text-heading)]">
              Прекратите запись на проблемный носитель
            </h2>
            <p className="text-xs sm:text-sm text-[var(--text-main)] mt-2 leading-relaxed">
              Не устанавливайте программы, не копируйте файлы и не снимайте новые видео на ту же флешку, диск или телефон. Любая новая запись может перезаписать удалённые кластеры.
            </p>
          </div>
        </div>

        <div className="p-6 sm:p-8 flex items-start gap-5">
          <div className="w-10 h-10 border border-[var(--text-heading)] bg-[var(--bg-surface-elevated)] flex items-center justify-center shrink-0">
            <HardDriveDownload className="w-5 h-5 text-[var(--text-heading)]" />
          </div>
          <div>
            <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-muted)] mb-1">
              02 · SEPARATE DRIVE
            </div>
            <h2 className="text-base sm:text-lg font-bold text-[var(--text-heading)]">
              Сохраняйте результат на другой накопитель
            </h2>
            <p className="text-xs sm:text-sm text-[var(--text-main)] mt-2 leading-relaxed">
              Всегда указывайте папку сохранения на другой диск. Лазарь v8.0 сам подбирает безопасный диск и раскладывает найденное по папкам: Фото с камеры, Скриншоты, Картинки, Мессенджеры и Видео.
            </p>
          </div>
        </div>

        <div className="p-6 sm:p-8 flex items-start gap-5">
          <div className="w-10 h-10 border border-[var(--text-heading)] bg-[var(--bg-surface-elevated)] flex items-center justify-center shrink-0">
            <Layers className="w-5 h-5 text-[var(--text-heading)]" />
          </div>
          <div>
            <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-muted)] mb-1">
              03 · WEB OR DESKTOP v8.0
            </div>
            <h2 className="text-base sm:text-lg font-bold text-[var(--text-heading)]">
              Образ диска в браузере или настольная Версия 8.0 для ПК
            </h2>
            <p className="text-xs sm:text-sm text-[var(--text-main)] mt-2 leading-relaxed">
              Во вкладке «./восстановление» можно проверить бинарный образ (.img, .dd, .raw) локально без интернета. Для дисков ПК (Корзина + NTFS), телефонов Android/Huawei (с авторотацией USB без зависаний) и видео до 64 ГБ используйте настольный Лазарь v8.0.
            </p>
          </div>
        </div>
      </div>

      <div className="mt-6 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={onGoToRecovery}
          className="c33-btn-primary inline-flex items-center gap-2 px-5 py-3 text-xs uppercase tracking-wider whitespace-nowrap shrink-0 cursor-pointer"
        >
          Перейти к восстановлению
          <ArrowRight className="w-4 h-4" />
        </button>
        <button
          type="button"
          onClick={onGoToDesktop}
          className="c33-btn-secondary inline-flex items-center gap-2 px-5 py-3 text-xs uppercase tracking-wider whitespace-nowrap shrink-0 cursor-pointer"
        >
          Скачать Лазарь v8.0
        </button>
      </div>
    </div>
  );
};
