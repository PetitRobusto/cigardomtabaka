import type { QuoteViewMode } from '../../types';

interface Props {
  label: string;
  value: QuoteViewMode;
  onChange: (value: QuoteViewMode) => void;
}

export default function QuoteViewToggle({ label, value, onChange }: Props) {
  return (
    <div role="group" aria-label={label} className="inline-flex shrink-0 gap-1 rounded-lg border border-border bg-cream p-1">
      {(['simple', 'detailed'] as const).map(mode => (
        <button
          key={mode}
          type="button"
          aria-pressed={value === mode}
          className={`min-h-9 rounded px-3 text-xs font-semibold focus-visible:outline-gold sm:px-4 ${
            value === mode ? 'bg-white text-accent shadow-sm' : 'text-fg/70 hover:text-fg'
          }`}
          onClick={() => onChange(mode)}
        >
          {mode === 'simple' ? '简约' : '图文'}
        </button>
      ))}
    </div>
  );
}
