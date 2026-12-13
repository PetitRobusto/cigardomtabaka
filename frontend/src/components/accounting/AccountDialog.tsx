import { createPortal } from 'react-dom';
import type { ReactNode } from 'react';
import { X } from 'lucide-react';
import { useDialogFocus } from '../../hooks/useDialogFocus';

export default function AccountDialog({ title, busy, onClose, children }: {
  title: string; busy: boolean; onClose: () => void; children: ReactNode;
}) {
  const ref = useDialogFocus(onClose, busy);
  const content = <div className="expense-modal-backdrop">
    <div className="expense-modal" ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title}>
      <header className="expense-modal-head">
        <h2 className="expense-modal-title">{title}</h2>
        <button type="button" className="expense-icon-button" aria-label="关闭" disabled={busy} onClick={onClose}><X size={18} /></button>
      </header>
      <div className="expense-modal-body">{children}</div>
    </div>
  </div>;
  return typeof document === 'undefined' ? content : createPortal(content, document.body);
}
