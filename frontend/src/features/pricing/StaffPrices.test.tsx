// @vitest-environment jsdom
import { QueryClient, QueryClientProvider, onlineManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { fetchPriceBook } from '../../api';
import { StaffPrices } from './StaffPrices';

vi.mock('../../api', () => ({ fetchPriceBook: vi.fn() }));
afterEach(() => { cleanup(); onlineManager.setOnline(true); vi.resetAllMocks(); });

it.each([true, false])('离线填写后重新加载价格保留草稿，等待初载=%s', async waitForPrices => {
  onlineManager.setOnline(false);
  const client = new QueryClient();
  let finish!: () => void;
  vi.mocked(fetchPriceBook).mockImplementation(() => new Promise(resolve => {
    finish = () => resolve({});
  }));
  const view = render(<QueryClientProvider client={client}>
    <StaffPrices waitForPrices={waitForPrices}><input aria-label="草稿" /></StaffPrices>
  </QueryClientProvider>);
  const draft = view.getByLabelText('草稿') as HTMLInputElement;
  fireEvent.change(draft, { target: { value: '未保存的价格' } });
  act(() => onlineManager.setOnline(true));
  await waitFor(() => expect(fetchPriceBook).toHaveBeenCalledOnce());
  await act(async () => { finish(); });
  await waitFor(() => expect(client.isFetching()).toBe(0));
  expect(view.getByLabelText('草稿')).toBe(draft);
  expect(draft.value).toBe('未保存的价格');
});
