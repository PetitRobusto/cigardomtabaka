import axios from 'axios';
import { API_CLIENT_CONFIG } from '../../api';
import type { Accessory } from '../../components/AccessoryPicker';

export const accessoriesKey = ['accessories'];

export const accessoryCategories = {
  cutter: '雪茄剪',
  lighter: '打火机',
  ashtray: '烟灰缸',
  humidor: '保湿盒',
  packaging: '包装',
  set: '套装',
  other: '其他',
};

export type AccessoryDetail = {
  item: Accessory;
  movements: { date: string; type: string; quantity: number; batch_id: number | null }[];
};

export async function fetchAccessories() {
  const response = await axios.get<{ items: Accessory[] }>('/accessories/', API_CLIENT_CONFIG);
  return response.data.items;
}

export async function fetchAccessory(id: number) {
  const response = await axios.get<AccessoryDetail>(`/accessories/${id}/`, API_CLIENT_CONFIG);
  return response.data;
}

export async function saveAccessory(form: FormData, id?: number) {
  const path = id === undefined ? '/accessories/' : `/accessories/${id}/`;
  const response = await axios.post<{ item: Accessory }>(path, form, API_CLIENT_CONFIG);
  return response.data.item;
}

export function matchesAccessory(item: Accessory, search: string) {
  const query = search.trim().toLocaleLowerCase();
  return !query || [item.name, item.name_ru, item.category_name, item.article, item.sku]
    .some(value => value?.toLocaleLowerCase().includes(query));
}
