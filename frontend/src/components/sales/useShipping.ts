import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchCustomerAddresses } from '../../api';
import type { ShippingSelection } from '../../types';
import type { CustomerSelection } from '../search';

export function useAddressBook(customerId: number | null) {
  return useQuery({
    queryKey: ['customer-addresses', customerId],
    queryFn: () => fetchCustomerAddresses(customerId!),
    enabled: customerId !== null,
    staleTime: 0, refetchOnMount: 'always', refetchOnWindowFocus: false, retry: false,
  });
}

// undefined follows the default only on new orders. null is an explicit choice.
export function useShipping(customerId: number | null, initial?: ShippingSelection, guestName = '') {
  const client = useQueryClient();
  const book = useAddressBook(customerId);
  const [choice, setChoice] = useState(initial);
  const [addressOwner, setAddressOwner] = useState('');
  function choose(next: ShippingSelection | undefined) {
    setChoice(next);
    setAddressOwner(guestName.trim());
  }
  const rows = book.data ?? [];
  const selected = choice === undefined ? rows.find(row => row.is_default)
    : choice && 'address_id' in choice ? rows.find(row => row.id === choice.address_id && row.updated_at === choice.updated_at)
    : undefined;
  const manual = choice && 'recipient_name' in choice ? choice : null;
  const pending = !!customerId && choice === undefined && (book.isPending || book.isFetching || book.isError);
  const stale = !!choice && 'address_id' in choice && !selected;
  const guestChanged = !!manual && addressOwner !== guestName.trim();
  const value = selected ? { address_id: selected.id, updated_at: selected.updated_at }
    : choice === undefined ? undefined : manual;
  function afterSave() {
    if (manual?.save_to_book) void client.invalidateQueries({ queryKey: ['customer-addresses', customerId] });
  }
  return { customerId, book, rows, choose, selected, manual, value, pending, stale, guestChanged,
    afterSave, blocked: pending || stale || guestChanged };
}

export function useDraftCustomer() {
  const [customer, setCustomer] = useState<CustomerSelection>({ customerId: null, name: '' });
  const shipping = useShipping(customer.customerId, undefined, customer.customerId ? '' : customer.name);
  function selectCustomer(next: CustomerSelection) {
    if (next.customerId !== customer.customerId || !next.name) shipping.choose(undefined);
    setCustomer(next);
  }
  return { customer, selectCustomer, shipping };
}
