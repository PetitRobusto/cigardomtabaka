import { useState } from 'react';
import { Check, Copy, MapPin } from 'lucide-react';
import type { ShippingAddress } from '../../types';
import { copyText } from '../../utils/copyText';

const input = 'mt-1 block min-w-0 w-full rounded border border-border bg-white px-3 py-2 text-sm text-fg outline-none focus:border-gold';

export function AddressFields({ value, onChange }: {
  value: ShippingAddress;
  onChange: (value: ShippingAddress) => void;
}) {
  return <div className="grid gap-3 text-xs text-muted sm:grid-cols-2">
    <label>收件人<input className={input} required maxLength={200} autoComplete="off" value={value.recipient_name}
      onChange={e => onChange({ ...value, recipient_name: e.target.value })} /></label>
    <label>联系电话<input type="tel" className={input} required maxLength={50} autoComplete="off" value={value.phone}
      onChange={e => onChange({ ...value, phone: e.target.value })} /></label>
    <label className="sm:col-span-2">详细地址<textarea className={input} required rows={2} maxLength={1000} autoComplete="off" value={value.address}
      onChange={e => onChange({ ...value, address: e.target.value })} /></label>
  </div>;
}

export function AddressCard({ value, isDefault, copy = true }: {
  value?: ShippingAddress | null; isDefault?: boolean; copy?: boolean;
}) {
  const [copied, setCopied] = useState<boolean>();
  if (!value) return <p className="text-xs text-muted">未填写收货地址</p>;
  const text = [value.recipient_name, value.phone, value.address].join('\n');
  async function copyAddress() {
    setCopied(await copyText(text));
    window.setTimeout(() => setCopied(undefined), 2000);
  }
  return <div className="flex min-w-0 items-start gap-2 text-sm">
    <MapPin className="mt-0.5 shrink-0 text-gold" size={15} aria-hidden />
    <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <strong>{value.recipient_name}</strong>
        <span className="font-mono text-xs">{value.phone}</span>
        {isDefault && <span className="rounded-full bg-[#F5E8D8] px-2 py-0.5 text-[10px] font-semibold text-gold">默认</span>}
      </div>
      <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed">{value.address}</p>
      {copied === false && <p role="alert" className="mt-1 text-xs text-accent">复制失败，请手动选择并复制</p>}
    </div>
    {copy && <button type="button" onClick={copyAddress} className="inline-flex shrink-0 items-center gap-1 py-0.5 text-xs font-medium hover:text-accent">
      {copied ? <Check size={13} /> : <Copy size={13} />}{copied ? '已复制' : '复制地址'}
    </button>}
  </div>;
}
