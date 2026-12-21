import { useState } from 'react';
import type { CustomerAddress, ShippingAddress } from '../../types';
import { addCustomerAddress, apiErrorMessage, deleteCustomerAddress, editCustomerAddress } from '../../api';
import { AddressCard, AddressFields } from './ShippingAddress';
import { useAddressBook } from './useShipping';

const action = 'py-1 font-semibold hover:underline disabled:opacity-50';
const empty = { recipient_name: '', phone: '', address: '' };

export default function CustomerAddressBook({ customerId }: { customerId: number }) {
  const book = useAddressBook(customerId);
  const rows = book.data ?? [];
  const [editing, setEditing] = useState<CustomerAddress | 'new'>();
  const [fields, setFields] = useState<ShippingAddress>(empty);
  const [makeDefault, setDefault] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  function start(row?: CustomerAddress) {
    setEditing(row ?? 'new');
    setFields(row ? { recipient_name: row.recipient_name, phone: row.phone, address: row.address } : empty);
    setDefault(row?.is_default ?? !rows.length);
    setMessage('');
    setError('');
  }
  async function write(request: () => Promise<unknown>, success = '') {
    if (busy) return;
    setBusy(true);
    setMessage('');
    setError('');
    try {
      await request();
      setEditing(undefined);
      setMessage(success);
    } catch (e) {
      setError(apiErrorMessage(e, '地址保存失败'));
    } finally {
      await book.refetch();
      setBusy(false);
    }
  }
  function remove(row: CustomerAddress) {
    const choose = row.is_default && rows.length > 1;
    if (window.confirm(`删除 ${row.recipient_name} 的这条地址？已有订单不受影响。${choose ? '删除后将没有默认地址。' : ''}`)) {
      void write(() => deleteCustomerAddress(customerId, row), choose ? '请从下方选择新的默认地址，也可以暂不设置。' : '');
    }
  }

  return <section className="space-y-2 text-xs" aria-label="客户地址簿">
    <div className="flex items-center justify-between">
      <h3 className="font-bold uppercase tracking-wide">收货地址</h3>
      {!editing && <button type="button" disabled={busy || !book.data} onClick={() => start()} className={action + ' text-accent'}>＋ 新增地址</button>}
    </div>
    {book.isPending && <p className="text-muted">正在加载地址簿…</p>}
    {book.isError && <p role="alert">地址簿加载失败 <button type="button" className={action} onClick={() => book.refetch()}>重试</button></p>}
    {error && <p role="alert" className="text-accent">{error}</p>}
    {message && <p role="status" className="text-muted">{message}</p>}
    {editing ? <form onSubmit={e => {
      e.preventDefault();
      const payload = { ...fields, is_default: makeDefault };
      void write(() => editing === 'new' ? addCustomerAddress(customerId, payload) : editCustomerAddress(customerId, editing, payload));
    }}>
      <fieldset disabled={busy} className="min-w-0 space-y-3 rounded border border-border bg-[#FFFDFA] p-3">
        <AddressFields value={fields} onChange={setFields} />
        <label className="flex items-center gap-2"><input type="checkbox" checked={makeDefault}
          disabled={!rows.length || (editing !== 'new' && editing.is_default)} onChange={e => setDefault(e.target.checked)} />设为默认地址</label>
        <div className="flex justify-end gap-3">
          <button type="button" className={action} onClick={() => { setEditing(undefined); setError(''); }}>取消</button>
          <button className="rounded bg-accent px-3 py-2 font-semibold text-white">保存地址</button>
        </div>
      </fieldset>
    </form> : <>
      {book.isSuccess && !rows.length && <p className="rounded border border-dashed border-border p-3 text-muted">暂无收货地址</p>}
      {rows.map(row => <div key={row.id} className="rounded border border-border bg-[#FFFDFA] p-3">
        <AddressCard value={row} isDefault={row.is_default} />
        <div className="mt-2 flex flex-wrap justify-end gap-3">
          {!row.is_default && <button type="button" className={action} disabled={busy} onClick={() => write(() => editCustomerAddress(customerId, row, { is_default: true }))}>设为默认</button>}
          <button type="button" className={action} disabled={busy} onClick={() => start(row)}>编辑</button>
          <button type="button" className={action + ' text-accent'} disabled={busy} onClick={() => remove(row)}>删除</button>
        </div>
      </div>)}
    </>}
  </section>;
}
