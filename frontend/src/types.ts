export interface Source {
  id: number;
  name: string;
  slug: string;
  short_name?: string;
  url?: string;
}

export interface PriceSnapshot {
  id: number;
  cigar: number;
  cigar_name: string;
  cigar_english_name?: string;
  cigar_brand: string;
  cigar_brand_cn?: string;
  cigar_image_url?: string;
  scraped_name?: string;
  source: number;
  source_name: string;
  source_slug: string;
  source_short_name?: string;
  price: number | null;
  currency: string;
  box_size: number | null;
  in_stock: boolean;
  url?: string;
  snapshot_date: string;
  min_price?: number | null;
  max_price?: number | null;
  record_count?: number;
}

export type HistoryRange = number | 'all';

export interface PriceAnomaly {
  code: 'spike' | 'parse_error' | 'outlier' | 'invalid_box';
  label: string;
  reason: string;
  exclude_from_aggregate: boolean;
}

export interface HistoryPoint {
  snapshot_id?: number;
  currency?: string;
  delisted?: boolean;
  anomaly?: PriceAnomaly | null;
  date: string;
  price: number | null;
  original_price: number | null;
  price_cny: number | null;
  in_stock: boolean;
}

export interface Variant {
  snapshot_id?: number;
  product_name?: string;
  source_currency?: string;
  source_exchange_rate?: number | null;
  history_record_count?: number;
  anomaly?: PriceAnomaly | null;
  source_slug: string;
  source_name: string;
  source_short_name?: string;
  scraped_name?: string;
  box_size: number | null;
  box_label: string;
  currency: string;
  url?: string;
  points: HistoryPoint[];
  current_price?: number | null;
  original_price?: number | null;
  current_price_cny?: number | null;
  price_per_stick?: number | null;
  min_price?: number | null;
  max_price?: number | null;
  record_count?: number;
  in_stock?: boolean;
  stale?: boolean;
  delisted?: boolean;
  scraped_at?: string;
}

export interface PriceHistoryResponse {
  history_days?: number | null;
  cigar_id: number;
  cigar_name: string;
  cigar_name_en?: string;
  cigar_brand?: string;
  cigar_brand_cn?: string;
  release_type_cn?: string;
  variants: Variant[];
}

export interface CigarGroup {
  cigar_id: number;
  brand: string;
  brand_en?: string;
  brand_cn?: string;
  name: string;
  name_en?: string;
  image_url?: string;
  prices: PriceSnapshot[];
}

export interface BrandInfo {
  name: string;
  nameEn?: string;
  logoUrl: string;
}

export interface CigarListItem {
  cigar_id: number;
  cigar_name: string;
  cigar_name_en: string;
  cigar_brand: string;
  cigar_brand_cn: string;
  cigar_image_url: string;
  release_type_cn?: string;
  sources: {
    source_id: number;
    source_name: string;
    source_short_name?: string;
    source_slug: string;
    price: number | null;
    original_price: number | null;
    price_cny: number | null;
    currency: string;
    box_size: number | null;
    in_stock: boolean;
    stale?: boolean;
    delisted?: boolean;
    anomaly?: PriceAnomaly | null;
    url: string;
  }[];
  in_stock: boolean;
  avg_per_stick_cny: number | null;
}

export interface AggregatedSourceEntry {
  source_id: number;
  source_name: string;
  source_slug: string;
  price: number | null;
  original_price: number | null;
  currency: string;
  price_cny: number | null;
  box_size: number | null;
  box_price: number | null;
  in_stock: boolean;
  scraped_at: string | null;
  url: string | null;
  change_pct?: number | null;
  change_direction?: string | null;
}

export interface AggregatedCigar {
  cigar_id: number;
  cigar_name: string;
  cigar_english_name: string | null;
  cigar_brand: string;
  cigar_brand_cn: string | null;
  sources: AggregatedSourceEntry[];
  any_in_stock: boolean;
  best_price: number | null;
  best_price_source: string | null;
  change_pct?: number | null;
  change_direction?: string | null;
}

export interface AlertItem {
  id: number;
  cigar: number;
  cigar_name: string;
  source: number;
  source_name: string;
  condition: string;
  condition_label: string;
  target_price: number;
  enabled: boolean;
  last_triggered?: string;
}

// =================== NEW CATALOG TYPES ===================

export interface BrandItem {
  english_name: string;
  name: string;
  slug: string;
  logo_url: string | null;
  origin: string;
  category: string;
  cigar_count: number;
}

export interface BrandSection {
  key: string;
  label: string;
  brands: BrandItem[];
}

export interface BrandListResponse {
  sections: BrandSection[];
  total_brands: number;
}

export interface CigarChild {
  id: number;
  name: string;
  english_name: string;
  release_type: string;
  release_type_cn: string;
}

export interface CigarSummary {
  id: number;
  name: string;
  english_name: string;
  vitola: string;
  vitola_cn: string;
  length: number | null;
  ring_gauge: number | null;
  release_type: string;
  release_type_cn: string;
  status: string;
  thumb_url: string | null;
  image_url: string | null;
  children: CigarChild[];
}

export interface CigarSection {
  label: string;
  is_header?: boolean;
  cigars: CigarSummary[];
}

export interface BrandDetailResponse {
  brand: {
    english_name: string;
    name: string;
    slug: string;
    logo_url: string | null;
    origin: string;
    category: string;
    is_discontinued: boolean;
  };
  sections: CigarSection[];
  total: number;
}

export interface CigarImage {
  url: string;
  thumbnail_url: string | null;
  image_type: string;
  order: number;
  is_primary: boolean;
}

export interface CigarDetailResponse {
  cigar: {
    id: number;
    brand: string;
    english_name: string;
    name: string;
    vitola: string;
    vitola_cn: string;
    length: number | null;
    ring_gauge: number | null;
    common_name: string;
    common_name_cn: string;
    origin: string;
    status: string;
    release_type: string;
    release_type_cn: string;
    release_name: string;
    production_method: string;
    /** Human-facing descriptions; accounting uses box_sizes below. */
    packagings: string[];
    box_sizes: number[];
  };
  brand: {
    english_name: string;
    name: string;
    slug: string;
    logo_url: string | null;
    cigar_count: number;
  } | null;
  images_by_type: Record<string, CigarImage[]>;
  total_images: number;
  related: {
    id: number;
    name: string;
    english_name: string;
    vitola: string;
    release_type_cn: string;
    thumb_url: string | null;
  }[];
  children: {
    id: number;
    name: string;
    english_name: string;
    release_type: string;
    release_type_cn: string;
    thumb_url: string | null;
  }[];
}

export interface InventoryItem {
  id: number;
  brand: string;
  brand_name: string;
  brand_logo_url: string | null;
  name: string;
  english_name: string;
  release_type_cn: string | null;
  release_type: string | null;
  total_stock: number;
  on_hand_quantity?: number;
  reserved_quantity?: number;
  preorder_waiting_quantity?: number;
  preorder_prepared_quantity?: number;
  total_cost: number;
  avg_cost: number;
  latest_date: string | null;
}

export interface InventoryResponse {
  cigars: InventoryItem[];
  brands: string[];
  brand_options: Array<{ key: string; name: string; logo_url: string | null }>;
  stats: {
    brand_count: number;
    cigar_count: number;
    total_qty: number;
    total_cost: number;
  };
}

export interface PrivnoteResponse {
  tracking_token?: string;
  title: string;
  note_type?: string;
  data?: InventoryViewData | PaymentData | MessageData | QuoteData;
  has_password?: boolean;
  requires_password?: boolean;
  burn_after_read?: boolean;
  is_destroyed?: boolean;
  created_at?: string;
  expires_at?: string;
  url?: string;
  token?: string;
  error?: string;
  reason?: string;
  sales_order_id?: number | null;
}

// =================== PRIVNOTE UPGRADE TYPES ===================

export interface PaymentMethod {
  id: number;
  method_type: 'bank_card' | 'wechat' | 'alipay';
  label?: string;
  bank_name?: string;
  card_number?: string;
  card_holder?: string;
  account?: string;
  qr_url?: string | null;
  remark?: string;
  fund_account_id?: number;
  fund_account_name?: string | null;
  is_active?: boolean;
  sort_order?: number;
  created_at?: string | null;
}

export interface SearchCigarResult {
  id: number;
  name: string;
  english_name: string;
  brand: string;
  brand_cn: string;
  release_type: string;
  release_type_cn: string;
  is_regular: boolean;
  vitola: string;
  length: number | null;
  ring_gauge: number | null;
  thumb_url: string | null;
  packaging_sizes: number[];
  stock_qty: number;
  box_options: {
    box_size: number;
    available_boxes: number;
  }[];
  available_sticks: number;
  batches: {
    batch_id: number;
    box_size: number;
    remaining: number;
    unit_cost_cny: number;
  }[];
}

export interface PaymentItem {
  cigar_id: number;
  batch_id?: number;
  name: string;
  english_name: string;
  brand: string;
  brand_cn: string;
  vitola: string;
  length: number | null;
  ring_gauge: number | null;
  thumb_url: string | null;
  quantity: number;
  unit_price: number;
  box_size: number;
}

export interface RemarkImage {
  url: string;
  name: string;
}

export interface PaymentData {
  mode: 'payment';
  items: {
    name: string;
    english_name: string;
    vitola: string;
    quantity: number;
    sale_unit?: string;
    sale_quantity?: number | null;
    box_size?: number | null;
    unit_price: number;
    subtotal: number;
    thumb_url: string;
  }[];
  total: number;
  extra_fees: { name: string; amount: number }[];
  extra_total: number;
  grand_total: number;
  received_amount_cny?: number;
  remaining_amount_cny?: number;
  payment_methods: PaymentMethod[];
  customer_name: string;
  remark: string;
  images?: RemarkImage[];
  payment_flow?: {
    status: 'active' | 'partial' | 'pending' | 'needs_more' | 'accepted' | 'closed';
    review_note: string;
    submitted_at: string | null;
  };
}

export interface PaymentSubmission {
  id: number;
  status: 'pending' | 'needs_more' | 'accepted' | 'closed';
  submitted_at: string | null;
  reviewed_at: string | null;
  review_note: string;
  closed_reason: string;
  amount_cny: number;
  fund_account_id: number;
  sales_receipt_id: number | null;
  attachments?: { id: number; name: string; content_type: string; size: number }[];
}

export interface MessageData {
  mode: 'message';
  text: string;
  attachments: { name: string; url: string }[];
  images?: RemarkImage[];
}

export interface CustomerResult {
  id: number;
  name: string;
  phone: string;
  remark?: string;
  created_at?: string;
  deleted_at?: string | null;
  order_count?: number;
  active_order_count?: number;
  total_amount_cny?: number;
  last_order_at?: string | null;
}

export interface SalesCustomerDirectory {
  results: CustomerResult[];
  stats: {
    customer_count: number;
    with_orders_count: number;
    recent_customer_count: number;
    total_amount_cny: number;
  };
}

export interface SalesCustomer extends CustomerResult {
  created_at: string;
  deleted_at: string | null;
  order_count: number;
  active_order_count: number;
  total_amount_cny: number;
  recent_orders: SalesOrder[];
}

export interface ExtraFee {
  name: string;
  amount: number;
}

export interface InventoryViewData {
  mode: 'inventory';
  brand_groups: {
    brand: string;
    name: string;
    logo_url: string | null;
    items: {
      name: string;
      english_name: string;
      vitola: string;
      box_size: number;
      full_boxes: number;
      loose: number;
      total_sticks: number;
      box_price: number | null;
      stick_price: number | null;
      thumb_url: string;
    }[];
  }[];
  total_items: number;
  total_boxes: number;
  total_loose: number;
  empty: boolean;
}

// =================== QUOTE TYPES ===================

export interface QuoteProduct {
  cigar_id: number;
  brand: string;
  brand_cn: string;
  name: string;
  english_name: string;
  vitola: string;
  box_size: number;
  wholesale_price: number;
  per_stick_price: number;
  thumb_url: string | null;
  in_stock: boolean;
  available_boxes?: number;
  can_preorder: boolean;
}

export type DisplayQuoteProduct = QuoteProduct | (
  Omit<QuoteProduct, 'wholesale_price' | 'box_size' | 'per_stick_price'> & {
    box_price: number | null;
    box_size: number | null;
    per_stick_price: number | null;
    available_sticks: number;
  }
);

export interface QuoteBrandGroup {
  brand: string;
  brand_cn: string;
  logo_url: string | null;
  items: DisplayQuoteProduct[];
}

export type QuoteViewMode = 'simple' | 'detailed';

export interface QuoteData {
  price_type?: 'wholesale' | 'retail';
  mode: 'quote';
  quote_view?: QuoteViewMode;
  brand_groups: QuoteBrandGroup[];
  total_items: number;
  shipping_included: boolean;
  shipping_fee_per_stick?: number;
  customer_name?: string;
  custom_prices?: Record<number, number>;
}

export interface RecentPriceChange {
  cigar_id: number;
  cigar_name: string;
  cigar_brand: string;
  cigar_brand_cn: string;
  cigar_image_url: string;
  source_name: string;
  source_short_name: string;
  source_slug: string;
  box_size: number | null;
  old_price: number;
  new_price: number;
  old_price_cny: number | null;
  new_price_cny: number | null;
  currency: string;
  change_pct: number;
  change_direction: 'up' | 'down';
  changed_at: string;
}

export interface RecentRestock {
  cigar_id: number;
  cigar_name: string;
  cigar_brand: string;
  cigar_brand_cn: string;
  cigar_image_url: string;
  source_name: string;
  source_short_name: string;
  source_slug: string;
  box_size: number | null;
  price: number | null;
  price_cny: number | null;
  currency: string;
  restocked_at: string;
}

export interface RecentChangesResponse {
  price_changes: RecentPriceChange[];
  restocks: RecentRestock[];
}

// =================== SALES & ACCOUNTING WORKBENCH ===================

export interface AccessoryOrderLine {
  accessory_id?: number | null;
  name?: string;
  article?: string;
  sku?: string;
  unit_label?: string;
  thumb_url?: string | null;
  image_url?: string | null;
}

export interface PaymentOrderItem extends AccessoryOrderLine {
  id: number;
  cigar_name: string;
  quantity: number;
  sale_unit: 'stick' | 'box' | string;
  sale_quantity: number | null;
  unit_price: number;
}

export interface PaymentOrder {
  id: number;
  order_number: string;
  status: string;
  display_status: string;
  fulfillment_status: 'confirmed' | 'shipped' | string;
  payment_status: 'unpaid' | string;
  customer_name: string;
  customer?: { name: string } | null;
  amount_due_cny: number;
  received_amount_cny?: number;
  remaining_amount_cny?: number;
  items: PaymentOrderItem[];
}

export interface SalesOrderItem extends AccessoryOrderLine {
  dispatch_ready?: boolean;
  specification?: string;
  id: number;
  cigar_id: number | null;
  cigar_brand?: string;
  cigar_brand_cn?: string;
  cigar_name: string;
  quantity: number;
  sale_unit: 'stick' | 'box' | string;
  sale_quantity: number | null;
  box_size: number | null;
  unit_price: number;
  unit_cost: number;
  revenue: number;
  cost: number;
  profit: number;
  fulfillment_type: string;
  source_purchase_order_id?: number | null;
  source_purchase_order_number?: string | null;
  preorder_prepared?: boolean;
  preorder_reserved?: boolean;
  allocations: { id: number; batch_id: number; quantity: number; status: string; unit_cost_cny?: number | string; cost_cny?: number | string }[];
}

export interface DispatchExpense { actual_cost_cny: string; fund_account_id: number }
export interface SalesDispatch {
  single?: boolean;
  id: number; business_date: string; at: string; operator_name: string; goods: string; fee: string;
  lines: (AccessoryOrderLine & { id: number; name: string; brand?: string; specification?: string; quantity: number; unit: string; cost: string })[];
  expense: { amount: string; account_id: number; business_date: string } | null;
}

export interface ShippingAddress {
  recipient_name: string;
  phone: string;
  address: string;
}

export interface CustomerAddress extends ShippingAddress {
  id: number;
  is_default: boolean;
  updated_at: string;
}

export type ShippingSelection = null | { address_id: number; updated_at: string }
  | (ShippingAddress & { save_to_book?: boolean; is_default?: boolean });

export interface SalesOrder {
  shipping_address?: ShippingAddress | null;
  can_edit_shipping_address?: boolean;
  can_dispatch?: boolean;
  dispatches?: SalesDispatch[];
  dispatch_adjustments?: { id: number; business_date: string; operator_name: string; summary: string }[];
  refund_due?: number;
  item_changes?: { at: string; before: string[]; removed_ids: number[]; removed: string[]; added: string[]; old_due: string; new_due: string }[];
  price_revision?: string | null;
  draft_revision?: number | null;
  id: number;
  order_number: string;
  status: string;
  display_status: string;
  fulfillment_status: 'draft' | 'confirmed' | 'shipped' | 'cancelled' | 'returned' | string;
  payment_status: 'unpaid' | 'partial' | 'paid' | 'refund_pending' | 'refunded' | string;
  customer_id: number | null;
  customer_name: string;
  customer?: { id: number; name: string; phone: string; remark?: string; deleted_at: string | null } | null;
  goods_amount_cny: number;
  customer_transport_fee_cny: number;
  transport_payer: 'customer' | 'company';
  amount_due_cny: number;
  received_amount_cny?: number;
  remaining_amount_cny?: number;
  total_revenue: number;
  total_cost: number;
  total_profit: number;
  fifo_cost: number;
  contribution_profit: number;
  actual_transport_cost_cny: number;
  locked: boolean;
  created_at: string | null;
  confirmed_at: string | null;
  cancelled_at: string | null;
  note: string;
  items: SalesOrderItem[];
  payment_notes?: {
    id: number;
    token: string;
    url: string;
    created_at: string;
    expires_at: string;
    view_count: number;
    burn_after_read: boolean;
    is_expired: boolean;
    is_destroyed: boolean;
    is_active: boolean;
  }[];
  payment_review?: {
    id: number;
    status: 'pending' | 'needs_more';
    submitted_at: string;
    review_note: string;
  } | null;
  sales_shipment: { id: number; business_date: string; fifo_cost_cny: number } | null;
  preorder_preparation?: { id: number; business_date: string; item_ids: number[] } | null;
  preorder_preparations?: { id: number; business_date: string; item_ids: number[] }[];
  preorder_reservations?: { id: number; business_date: string; item_ids: number[] }[];
  sales_receipt: { id: number; amount_cny: number; business_date: string; fund_account_id: number } | null;
  sales_receipts?: {
    id: number;
    amount_cny: number;
    business_date: string;
    fund_account_id: number;
    reversed_at: string | null;
    reversal_business_date: string | null;
    reversal_reason: string;
  }[];
  sales_refund: { id: number; amount_cny: number; business_date: string; fund_account_id: number | null; accounts?: { fund_account_id: number; amount_cny: number }[] } | null;
  sales_return?: { id: number; amount_cny: number; fifo_cost_cny: number; business_date: string; reason: string } | null;
  sales_transport_cost: { id: number; actual_cost_cny: number; business_date: string; fund_account_id: number } | null;
  available_actions: string[];
}

export interface PendingCollectionSummary {
  order_count: number;
  amount_cny: string;
}

export interface SalesOrderListResponse {
  stats: { order_count: number; amount_due_cny: string; contribution_profit_cny: string };
  count: number;
  page: number;
  pages: number;
  limit: number;
  review_count: number;
  results: SalesOrder[];
  pending_collection: PendingCollectionSummary;
}

type SalesProductInput = { cigar_id: number; accessory_id?: never; sale_unit: string; box_size?: number }
  | { accessory_id: number; cigar_id?: never; sale_unit: 'piece'; box_size?: never };

export interface SalesOrderPayload {
  shipping_address?: ShippingSelection;
  items_only?: boolean;
  expected_revision?: number;
  items: (SalesProductInput & {
    quantity: number;
    unit_price: string;
    sale_quantity?: number;
    fulfillment_type?: 'in_stock' | 'preorder';
    source_purchase_order_id?: number;
  })[];
  customer_id?: number | null;
  customer_name?: string;
  payment_method_id?: number | null;
  payment_manual?: Record<string, string>;
  customer_transport_fee_cny?: string;
  transport_payer?: 'customer' | 'company';
  note?: string;
}

export type ConfirmedOrderItemInput = { id: number; sale_quantity: number } | SalesOrderPayload['items'][number];

export interface PreorderSourceItem extends AccessoryOrderLine {
  cigar_id: number | null;
  cigar_name: string;
  cigar_brand: string;
  cigar_brand_cn: string;
  cigar_english_name: string;
  sale_unit: 'box' | 'stick' | 'piece';
  box_size: number | null;
  purchase_quantity: number;
  committed_quantity: number;
  remaining_quantity: number;
  wholesale_price?: number | string | null;
  retail_price?: number | string | null;
}

export interface PreorderSource {
  purchase_order_id: number;
  order_number: string;
  status: string;
  can_create: boolean;
  items: PreorderSourceItem[];
}

export interface FundAccount {
  last_reconciled_on?: string | null;
  id: number;
  name: string;
  currency: 'CNY' | 'RUB' | 'USDT' | string;
  custodian_id: number | null;
  is_active: boolean;
  original_balance?: string;
  cny_book_cost?: string;
  moving_average_cny?: string | null;
}

export interface OtherIncomeBreakdown {
  interest_cny: string;
  used_item_cny: string;
  other_cny: string;
}

export interface OtherIncomePayload {
  category: 'interest' | 'used_item' | 'other';
  // Optional only for replaying requests saved before two-level classification.
  subcategory?: string;
  recognition_confirmed?: boolean;
  fund_account_id: number;
  amount: string;
  business_date: string;
  note: string;
  exchange_rate?: string;
  rate_source?: string;
  reference?: string;
  zero_book_value_confirmed?: boolean;
}

export interface OtherIncomeReversal {
  id: number;
  income_id: number;
  business_date: string;
  note: string;
  operator_id: number;
  agent_source: string;
  ledger_transaction_id: number;
}

export interface OtherIncome extends OtherIncomePayload {
  id: number;
  category_label: string;
  income_group?: string;
  income_group_label?: string;
  subcategory_label?: string;
  fund_account_name: string;
  currency: 'CNY' | 'RUB';
  amount_cny: string;
  exchange_rate: string;
  rate_source: string;
  reference: string;
  operator_id: number;
  agent_source: string;
  ledger_transaction_id: number;
  status: 'posted' | 'reversed';
  reversal: OtherIncomeReversal | null;
}

export interface OtherIncomesResponse {
  income_offsets?: { business_date: string; recipient_name: string; amount_cny: string; round_id: number; ledger_transaction_id: number; note: string }[];
  incomes: OtherIncome[];
  reversals: (OtherIncomeReversal & Pick<OtherIncome, 'category_label' | 'income_group_label' | 'subcategory_label' | 'fund_account_name' | 'currency' | 'amount' | 'amount_cny'> & { income_business_date: string })[];
  count: number;
  reversal_count: number;
  page: number;
  next_page: number | null;
  summary: { received_cny: string; reversed_cny: string; net_cny: string };
}

export interface MonthlyProfitReport {
  other_income_cny?: string;
  other_income_breakdown?: OtherIncomeBreakdown;
  period_start: string;
  period_end: string;
  sales_revenue_cny: string;
  customer_transport_revenue_cny: string;
  cost_of_goods_sold_cny: string;
  transport_expense_cny: string;
  transport_settlement_expense_cny?: string;
  salary_expense_cny: string;
  rent_expense_cny: string;
  utilities_expense_cny: string;
  professional_expense_cny: string;
  interest_expense_cny: string;
  other_expense_cny: string;
  inventory_adjustment_gain_cny: string;
  inventory_adjustment_loss_cny: string;
  reconciliation_gain_cny: string;
  reconciliation_loss_cny: string;
  net_profit_cny: string;
  transaction_count: number;
}

export interface MonthlyBusinessComparisonMetric {
  current_cny: string;
  previous_cny: string;
  delta_cny: string;
  change_rate: string | null;
  status: 'available' | 'new' | 'not_available';
}

export interface MonthlyBusinessRankingRow {
  piece_quantity?: number;
  key: string | number;
  name: string;
  net_sales_revenue_cny: string;
  quantity: number;
  product_cost_cny: string;
  human_cost_cny: string;
  sales_profit_cny: string;
  sales_profit_rate: string | null;
}

export interface MonthlyReportPostingGroup {
  label: string;
  total_cny: string;
  entries: { posting_id: number; transaction_id: number; business_date: string; note: string; amount_cny: string }[];
}

export interface MonthlyBusinessReport {
  posting_groups: { expenses: MonthlyReportPostingGroup[]; other_income: MonthlyReportPostingGroup[] };
  dividends: { allocated_cny: string; settled_cny: string; income_offset_cny: string; outstanding_cny: string };
  period: {
    month: string;
    period_start: string;
    period_end: string;
    is_current_month: boolean;
    business_date_cutoff: string;
  };
  sales: {
    fulfilled_sales_revenue_cny: string;
    return_reduction_cny: string;
    net_sales_revenue_cny: string;
    fulfillment_order_count: number;
    return_order_count: number;
  };
  profit: {
    other_income_cny?: string;
    other_income_breakdown?: OtherIncomeBreakdown;
    sales_revenue_cny: string;
    product_cost_cny: string;
    human_cost_cny: string;
    sales_profit_cny: string;
    sales_profit_rate: string | null;
    operating_expenses_cny: string;
    operating_expense_breakdown: {
      salary_cny: string;
      rent_cny: string;
      transport_cny: string;
      professional_services_cny: string;
      financial_cny: string;
      other_cny: string;
    };
    core_operating_profit_cny: string;
    inventory_adjustment_cny: string;
    reconciliation_adjustment_cny: string;
    net_operating_profit_cny: string;
  };
  cash: {
    sales_receipts_cny: string;
    refunds_cny: string;
    net_receipts_cny: string;
    accounts_receivable_cny: string;
    customer_prepayments_cny: string;
  };
  inventory: {
    opening_cost_cny: string;
    received_cost_cny: string;
    product_cost_consumed_cny: string;
    adjustment_net_cny: string;
    closing_cost_cny: string;
    average_cost_cny: string;
    monthly_turnover_rate: string | null;
    warnings: {
      status: 'available' | 'unavailable';
      reason: string | null;
      items: Array<{
        cigar_id: number | null;
        accessory_id?: number;
        name: string;
        warning_type: 'no_movement_90d' | 'overstock_180d';
        inventory_cost_cny: string;
        quantity: number;
        fulfilled_quantity_90d: number;
        estimated_days_of_stock: string | null;
      }>;
    };
  };
  customers: {
    fulfilled_customer_count: number;
    new_customer_count: number;
    repeat_customer_count: number;
    new_customer_rate: string | null;
    repeat_customer_rate: string | null;
    fulfilled_order_count: number;
    average_order_revenue_cny: string | null;
    identified_customer_revenue_cny: string;
    guest_orders_excluded: boolean;
  };
  rankings: {
    default_sort: 'sales_profit_cny';
    allocation_rule: string;
    unallocated_human_cost_cny: string;
    brands: MonthlyBusinessRankingRow[];
    products: MonthlyBusinessRankingRow[];
    customers: MonthlyBusinessRankingRow[];
  };
  metrics: {
    sales_revenue_cny: string;
    sales_profit_cny: string;
    core_operating_profit_cny: string;
    net_operating_profit_cny: string;
  };
  comparison: {
    mode: 'same_days_previous_month' | 'full_previous_month';
    previous_period_start: string;
    previous_period_end: string;
    metrics: {
      sales_revenue_cny: MonthlyBusinessComparisonMetric;
      sales_profit_cny: MonthlyBusinessComparisonMetric;
      core_operating_profit_cny: MonthlyBusinessComparisonMetric;
      net_operating_profit_cny: MonthlyBusinessComparisonMetric;
    };
  };
  conclusions: Array<{
    code: string;
    status: string;
    metric_keys: string[];
    text: string;
  }>;
}

export interface AccountingDashboardStats {
  total_funds_cny: string | null;
  customer_prepayments_cny: string | null;
  dividend_payable_cny: string | null;
  net_assets_cny: string | null;
  operating_assets_cny: string | null;
  cny_funds_total: string | null;
  rub_exchange_rate: string | null;
  inventory_book_cost_cny: string | null;
  purchase_in_transit_cny: string | null;
  accounts_receivable_cny: string | null;
  pending_collection_cny: string | null;
  pending_collection_order_count: number | null;
  month_net_profit_cny: string | null;
}

export interface DashboardMonthSnapshot {
  as_of: string;
  stats: Pick<AccountingDashboardStats, 'operating_assets_cny' | 'inventory_book_cost_cny' |
    'cny_funds_total' | 'rub_exchange_rate' | 'pending_collection_cny' |
    'pending_collection_order_count' | 'month_net_profit_cny'> & {
      accessory_valuation: {
        cost_cny: string;
        excluded_cny: string;
        at_30_percent_cny: string;
      } | null;
    } | null;
}

export interface AccountingDashboard {
  requires_day1: boolean;
  day1_status: 'not_started' | 'draft' | 'completed' | string;
  stats: AccountingDashboardStats;
  accounts: (FundAccount & { original_balance: string; cny_book_cost: string })[];
  monthly_profit: MonthlyProfitReport | null;
  reconciliation: {
    pending_count: number;
    latest: { id: number; account_id: number; account_name: string; business_date: string; system_amount: string; actual_amount: string; difference: string; status: string }[];
  };
}

export interface Day1AccountDraft {
  slot: 'owner_cny' | 'partner_cny' | 'rub' | 'usdt';
  name: string;
  currency: 'CNY' | 'RUB' | 'USDT';
  original_amount: string;
  cny_book_cost: string;
}

export interface Day1InventoryDraft {
  cigar_id: number;
  box_size: number;
  box_quantity: number;
  loose_sticks: number;
  unit_cost_cny: string;
}

export interface Day1CompletionSummary {
  initialization_id: number;
  idempotency_key: string;
  request_hash: string;
  operator_id: number;
  business_date: string;
  retained_earnings_cny: string;
  opening_capital_cny: string;
  total_net_assets_cny: string;
  accounts_total_cny: string;
  inventory_total_cny: string;
  account_count: number;
  inventory_count: number;
  ledger_transaction_id: number;
  accounts: Array<{
    slot: 'owner_cny' | 'partner_cny' | 'rub' | 'usdt';
    name: string;
    currency: 'CNY' | 'RUB' | 'USDT';
    original_amount: string;
    cny_book_cost: string;
    account_id: number;
  }>;
  inventory: Array<{
    cigar_id: number;
    /** Compatible with newer frozen summaries that include the catalog display name. */
    cigar_name?: string;
    box_size: number;
    box_quantity: number;
    loose_sticks: number;
    unit_cost_cny: string;
    quantity: number;
    total_cost_cny: string;
    batch_id: number;
  }>;
}

export interface Day1State {
  status: 'not_started' | 'draft' | 'completed' | string;
  version: number;
  business_date: string | null;
  draft: { accounts: Day1AccountDraft[]; inventory: Day1InventoryDraft[] } | null;
  completion_summary: Day1CompletionSummary | null;
}

/** Read-only account row returned by the accounting summary endpoint. */
export interface AccountingSummaryFundAccount {
  account_id: number;
  name: string;
  currency: string;
  original_balance: string;
  cny_book_cost: string;
}

export interface AccountingSummary {
  as_of: string;
  fund_accounts: AccountingSummaryFundAccount[];
  accounts_receivable_cny: string;
  customer_prepayments_cny: string;
  inventory_remaining_cost_cny: string;
  purchase_in_transit_cny: string;
}

export interface Reconciliation {
  confirmed_balance?: string | null;
  id: number;
  account_id: number;
  business_date: string;
  system_amount: string;
  actual_amount: string;
  difference: string;
  status: 'pending' | 'confirmed' | string;
  operator_id: number;
  confirmer_id: number | null;
  note: string;
  created_at: string;
  updated_at: string;
}

// 账务动作金额始终以字符串承载，避免浏览器浮点数改变资金事实。
export interface AccountingApiError {
  code: string;
  message: string;
  details?: Record<string, unknown>;
  status?: number;
}

export interface PurchaseActionItem extends AccessoryOrderLine {
  id?: number;
  cigar_id: number | null;
  cigar_name?: string | null;
  cigar_english_name?: string | null;
  brand?: string | null;
  brand_cn?: string | null;
  release_type_cn?: string | null;
  is_regular?: boolean;
  packaging_sizes?: number[];
  purchase_unit?: 'box' | 'stick' | string;
  box_size: number | null;
  box_quantity: number | null;
  quantity?: number | null;
  quantity_sticks?: number | null;
  unit_price_rub_per_box: string | null;
  unit_price_rub_per_stick?: string | null;
  unit_price_rub_per_piece?: string | null;
  packaging_status?: string;
  review_required?: boolean;
  batches?: Array<{
    id: number;
    quantity: number;
    original_cost_cny: string;
    purchased_at: string;
  }>;
}

export interface PurchaseAction {
  id: number;
  order_number?: string;
  supplier_id?: number | null;
  supplier_name?: string | null;
  supplier_phone?: string | null;
  status: 'draft' | 'in_transit' | 'received' | 'cancelled' | string;
  version: number;
  business_date?: string | null;
  rub_total?: string;
  included_vat_rub?: string | number | null;
  paid_cny_cost?: string;
  paid_at?: string | null;
  received_at?: string | null;
  note?: string;
  created_at?: string;
  operator_id?: number;
  draft_complete?: boolean;
  items: PurchaseActionItem[];
}

export interface PurchaseSupplier {
  id: number;
  name: string;
  phone: string;
}

export interface InventoryPurchaseDirectory {
  stats: {
    total: number;
    draft: number;
    in_transit: number;
    received: number;
    cancelled: number;
    in_transit_rub: string;
    month_received_sticks: number;
    month_received_pieces?: number;
    month_paid_rub: string;
  };
  results: PurchaseAction[];
}

export interface DividendAction {
  id: number;
  status: 'draft' | 'confirmed' | string;
  version: number;
  total_cny: string;
  partner_a_amount_cny?: string | null;
  partner_b_amount_cny?: string | null;
  partner_a_account_id?: number | null;
  partner_b_account_id?: number | null;
  business_date?: string | null;
  warning_code?: string | null;
  warning_ack?: boolean;
}

export interface DividendPreview {
  retained_earnings_cny: string;
  requested_cny: string;
  warning: {
    code: 'retained_earnings_exceeded';
    retained_earnings_cny: string;
    requested_cny: string;
    fingerprint: string;
  } | null;
  warning_fingerprint: string;
}

export interface DividendRoundPayload {
  total_cny: string;
  partner_a_id: number;
  partner_b_id: number;
  business_date: string;
  note?: string;
  agent_source?: string;
}

export interface DividendRoundConfirmPayload extends DividendRoundPayload {
  warning_fingerprint: string;
  warning_ack: boolean;
}

export interface PaidDividendPayload extends DividendRoundPayload {
  fund_account_id: number;
  partner_a_paid_cny?: string;
  partner_b_paid_cny?: string;
  warning_fingerprint?: string;
  warning_ack?: boolean;
}

export interface DividendPayoutPayload {
  recipient_id: number;
  fund_account_id: number;
  amount_cny: string;
  business_date: string;
  note?: string;
  agent_source?: string;
}

export interface DividendPayout extends Omit<DividendPayoutPayload, 'fund_account_id'> {
  fund_account_id: number | null;
  id: number;
  recipient_name: string;
  fund_account_name: string;
  operator_id: number;
  ledger_transaction_id: number;
}

export interface DividendRound {
  id: number;
  status: 'posted';
  total_cny: string;
  business_date: string;
  note: string;
  operator_id: number;
  agent_source: string;
  ledger_transaction_id: number;
  partners: { id: number; name: string; allocated_cny: string; paid_cny: string; pending_cny: string }[];
  pending_cny: string;
  payouts: DividendPayout[];
}

export interface DividendSummary {
  partners: DividendRound['partners'];
  allocated_cny: string;
  paid_cny: string;
  pending_cny: string;
}

export interface DividendRoundsResponse {
  summary?: DividendSummary;
  rounds: DividendRound[];
  recipients: { id: number; name: string }[];
  count: number;
  next_page: number | null;
  legacy_dividends: DividendAction[];
  defaults?: { partner_a_id: number | null; partner_b_id: number | null; fund_account_id: number | null };
}

export interface AccountingActionsResponse {
  purchases: PurchaseAction[];
  dividends: DividendAction[];
}

export interface ExpenseRefundPayload {
  amount: string;
  fund_account_id: number;
  business_date: string;
  note: string;
}

export interface AccountingExpenseRefund {
  id: number;
  expense_id: number;
  fund_account_id: number;
  fund_account_name: string;
  currency: string;
  original_amount: string;
  amount_cny: string;
  business_date: string;
  note: string;
  expense_business_date?: string;
  expense_note?: string;
  expense_label?: string;
}

export interface ExpensePeriodSummary {
  spent_cny: string;
  refunded_cny: string;
  reversed_cny: string;
  net_cny: string;
}

export interface AccountingExpense {
  id: number;
  category: string;
  category_label: string;
  subcategory: string;
  subcategory_label: string;
  fund_account_id: number;
  fund_account_name: string;
  currency: string;
  original_amount: string;
  amount_cny: string;
  business_date: string;
  operator_id: number;
  status: string;
  note: string;
  reversed: boolean;
  reversal_transaction_id: number | null;
  reversal_business_date: string | null;
  refunded_amount?: string;
  refunded_cny?: string;
  remaining_refundable_amount?: string;
  net_amount_cny?: string;
  refunds?: AccountingExpenseRefund[];
}

export interface AccountingExpensesResponse {
  loan_interest?: { ledger_id: number; date: string; amount: string; creditor: string; payer: string }[];
  expenses: AccountingExpense[];
  refunds?: AccountingExpenseRefund[];
  summary?: ExpensePeriodSummary;
  count?: number;
  refund_count?: number;
  page?: number;
  next_page?: number | null;
}


export interface AccountingTransactionPosting {
  account_id: number | null;
  category: string;
  currency: string;
  amount: string;
  cny_amount: string;
}

export interface AccountingTransaction {
  partial_payment?: { exchange_rate: string; handler: string; creditor: string; principal: string };
  partial_receipt?: { exchange_rate: string; handler: string; counterparty: string; total_rub: string; due_rub: string; rub_account_id: number };
  id: number;
  transaction_type: string;
  status: string;
  business_date: string;
  effective_sequence: number | null;
  description: string;
  operator_id: number;
  source_type?: string;
  source_id?: string;
  reversed_by_id?: number | null;
  reversal_business_date?: string | null;
  postings: AccountingTransactionPosting[];
}

export interface AccountingTransactionsResponse {
  next_page: number | null;
  transactions: AccountingTransaction[];
}

export interface OperatingLoan {
  origin?: 'loan' | 'exchange';
  id: number; handler_id: number; handler: string; creditor: string; registration_date: string;
  borrowed: string; outstanding: string; advanced: string;
  events: { id: number; label: string; date: string; principal: string; interest: string; note: string;
    ledger_id: number; original_ledger_id: number | null; refundable: string }[];
}

export interface ExchangeReceivable {
  id: number; handler_id: number; handler: string; counterparty: string; registration_date: string;
  total_rub: string; outstanding_rub: string; account_id: number;
  events: { id: number; label: string; date: string; rub_amount: string; ledger_id: number; note: string }[];
}

export interface LoanRegister {
  receivables?: ExchangeReceivable[];
  initialized: boolean;
  loans: OperatingLoan[];
  handlers: { id: number; name: string }[];
  receipts: { id: number; contributor_id: number; business_date: string; amount_cny: string; ledger_transaction_id: number }[];
}


export interface ExchangeActionPayload {
  partial_payment?: { total_cny: string; total_rub: string; handler_id: number; counterparty: string };
  rate_confirmation?: string;
  source_account_id: number;
  rub_account_id: number;
  source_amount: string;
  rub_amount: string;
  business_date: string;
}

export interface PurchaseAccessoryItemInput {
  accessory_id: number;
  purchase_unit: 'piece';
  quantity: number | null;
  unit_price_rub_per_piece: string | null;
}

export type PurchaseDraftItemInput = PurchaseActionItem | PurchaseAccessoryItemInput;

export interface PurchaseActionCreatePayload {
  supplier_id: number | null;
  business_date: string | null;
  items: PurchaseDraftItemInput[];
  note: string;
}

export interface PurchaseActionUpdatePayload {
  supplier_id?: number | null;
  business_date?: string | null;
  expected_version: number;
  items: PurchaseDraftItemInput[];
  note: string;
}

export type ExpenseSubcategory =
  | 'personnel_salary' | 'personnel_bonus' | 'personnel_benefits' | 'personnel_recruiting'
  | 'rent' | 'property' | 'venue_service'
  | 'electricity' | 'water' | 'gas_heating' | 'other_energy'
  | 'transport_taxi' | 'transport_public' | 'transport_travel' | 'transport_delivery' | 'transport_parking' | 'transport_fuel' | 'transport_human'
  | 'office_supplies' | 'office_printing' | 'office_phone' | 'office_internet' | 'office_software' | 'office_postage'
  | 'facility_equipment' | 'facility_tools' | 'facility_repair' | 'facility_cleaning'
  | 'marketing_advertising' | 'marketing_platform' | 'marketing_creative' | 'marketing_gift' | 'marketing_promotion'
  | 'professional_accounting' | 'professional_legal' | 'professional_consulting' | 'professional_design' | 'professional_translation'
  | 'financial_interest' | 'financial_bank_fee' | 'financial_payment_fee' | 'financial_account_fee'
  | 'tax' | 'registration' | 'license' | 'notary' | 'other';

export interface ExpenseActionPayload {
  category: 'salary' | 'rent' | 'utilities' | 'professional' | 'interest' | 'transport' | 'other';
  subcategory?: ExpenseSubcategory;
  amount: string;
  fund_account_id: number;
  business_date: string;
  note: string;
}

export interface ExpenseReversalPayload {
  business_date: string;
  note: string;
}

export interface DividendCreatePayload {
  total_cny: string;
  business_date: string;
  note: string;
}

export interface DividendUpdatePayload {
  total_cny: string;
  partner_a_amount_cny: string;
  partner_b_amount_cny: string;
  partner_a_account_id: number;
  partner_b_account_id: number;
  expected_version: number;
  note: string;
}

export interface PurchasePayPayload {
  rub_account_id: number;
  business_date: string;
}

export interface PurchaseReceivePayload {
  business_date: string;
  note: string;
}

export interface PurchaseCancelPayload {
  expected_version: number;
  note: string;
}

export interface DividendConfirmPayload {
  expected_version: number;
  warning_fingerprint: string;
  warning_ack: boolean;
}
export interface FundReceiptPayload {
  contributor_id: number;
  fund_account_id: number;
  amount_cny: string;
  business_date: string;
  note: string;
}

export interface FundReceipt extends FundReceiptPayload {
  reversed_by_id: number | null;
  id: number;
  contributor_name: string;
  fund_account_name: string;
  operator_id: number;
  agent_source: string;
  ledger_transaction_id: number;
}

export interface FundReceiptsResponse {
  receipts: FundReceipt[];
  contributors: { id: number; name: string }[];
  page: number;
  next_page: number | null;
}
