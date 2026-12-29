// The API's shapes. Money and quantities stay strings, so no precision is lost.

export interface DemoUser {
  user_id: string;
  name: string;
}
export interface Client {
  id: string;
  name: string;
}
export interface Me {
  user_id: string;
  roles: string[];
  clients: Client[];
}
export interface Readiness {
  status: 'ready' | 'not_ready';
  dependencies: { name: string; status: 'up' | 'down'; check: 'login' }[];
}

export interface Supplier {
  supplier_id: string;
  legal_name: string;
  country: string | null;
  category: string;
  certificate_expiry: string | null;
  state: string;
  has_contact_card: boolean;
  vessel_ids: string[];
  eligibility: { eligible: boolean; reasons: string[] };
}
export interface DirectoryEntry {
  supplier_id: string;
  legal_name: string;
  country: string;
  category: string;
  subscribed: boolean;
}
export type Details = Record<string, string>;
export interface RegistrationRequest {
  request_id: string;
  type: 'NEW' | 'RENEWAL' | 'SUBSCRIPTION';
  status: string;
  supplier_id: string | null;
  legal_name: string | null;
  details: Details;
  version: number;
  created_by: string;
  history: { status: string; at: string; by: string; note: string | null }[];
}
export interface JcdsRequest extends RegistrationRequest {
  client_id: string;
  matched_supplier_id: string | null;
  similar_suppliers: { supplier_id: string; legal_name: string; similarity: number }[];
  supplier_state: string | null;
}
export interface JcdsSupplier {
  supplier_id: string;
  legal_name: string;
  country: string | null;
  state: string;
  certificate_expiry: string | null;
}

export interface Card {
  supplier_id: string;
  version: number;
  contact: { name: string; email: string; phone: string } | null;
  vessel_ids: string[];
  finance: {
    bank_code: string;
    account_reference: string;
    currency: string;
    entered_by: string;
  } | null;
  updated_by: string | null;
}
export interface Bank {
  bank_code: string;
  bank_name: string;
  country: string;
}
export interface Account {
  account_id: number;
  supplier_id: string;
  legal_name: string;
  bank_code: string;
  account_reference: string;
  currency: string;
  status: string;
  entered_by: string;
  decided_by: string | null;
  approved_for_payment: boolean;
}
export interface AuditEntry {
  at: string;
  actor: string;
  action: string;
  entity: string;
}

export interface Vessel {
  vessel_id: string;
  name: string;
  online: boolean;
}
export interface Delivery {
  vessel_id: string;
  supplier_id: string;
  status: string;
  attempts: number;
  next_attempt_at: string | null;
  delivered_at: string | null;
}

export interface Line {
  line_no: number;
  item: string;
  quantity: string;
  unit: string;
}
export interface Requirement {
  kind: 'TECHNICAL' | 'CERTIFICATE';
  name: string;
  operator: 'MIN' | 'MAX' | 'EQUALS' | null;
  value: string | null;
  unit: string | null;
  mandatory: boolean;
}
export interface Rfq {
  rfq_id: string;
  title: string;
  vessel_id: string;
  currency: string;
  quote_due: string;
  required_by: string;
  budget: string | null;
  status: string;
  invited: number;
  quoted: number;
}
export interface Quotation {
  rank: number;
  score: string;
  quotation_id: string;
  supplier_id: string;
  legal_name: string;
  revision: number;
  currency: string;
  total: string;
  lead_days: number;
  warranty_months: number;
  valid_until: string;
}
export interface RfqDetail extends Rfq {
  lines: Line[];
  delivery_terms: string | null;
  requirements: Requirement[];
  invited_suppliers: string[];
  quotations: Quotation[];
}
export interface OrderLine extends Line {
  unit_price: string;
  line_total: string;
}
export interface Order {
  po_id: string;
  rfq_id: string;
  supplier_id: string;
  legal_name: string;
  vessel_id: string;
  currency: string;
  total: string;
  status: string;
  created_by: string;
  created_at: string;
  decided_by: string | null;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  lines: OrderLine[];
}
export interface Purchase {
  transaction_id: string;
  supplier_id: string;
  vessel_id: string;
  order_date: string;
  item: string;
  quantity: number;
  unit_price: string;
  currency: string;
}

export interface PortalRfq {
  client_id: string;
  rfq_id: string;
  title: string;
  vessel_name: string;
  currency: string;
  quote_due: string;
  required_by: string;
  status: string;
  lines: Line[];
  delivery_terms: string | null;
  requirements: Requirement[];
  quotation: {
    revision: number;
    lines: { line_no: number; unit_price: string }[];
    lead_days: number;
    warranty_months: number;
    valid_until: string;
    total: string;
  } | null;
}
export interface PortalOrder {
  client_id: string;
  po_id: string;
  rfq_id: string;
  vessel_name: string;
  currency: string;
  total: string;
  status: string;
  lines: OrderLine[];
}

export interface SyncEvent {
  event_id: string;
  source: string;
  event_type: string;
  aggregate_id: string;
  aggregate_version: number;
  correlation_id: string;
  occurred_at: string;
  status: string;
  attempts: number;
  replays: number;
  error: string | null;
}
export interface Reconciliation {
  supplier_id: string;
  card_version: number | null;
  procurement_version: number | null;
  accounting_version: number | null;
  vessel_plan_version: number | null;
  vessels_waiting: number;
  result: string;
}

export interface DocumentRules {
  kinds: { kind: string; label: string; commercial: boolean; linked_to_rfq: boolean }[];
  file_types: string[];
  max_upload_mb: number;
  max_pages: number;
}
export interface DocumentSummary {
  document_id: string;
  owner_id: string;
  kind: string;
  kind_label: string;
  filename: string;
  version: number;
  status: string;
  uploaded_by: string;
  uploaded_at: string;
  rfq_id: string | null;
  superseded_by: string | null;
  issue_count: number;
}
export interface DocumentField {
  name: string;
  required: boolean;
  status: string;
  value: string | Record<string, string>[] | null;
  page: number | null;
  quote: string | null;
  method: 'RULE' | 'MODEL' | 'HUMAN' | null;
  note: string | null;
}
export interface DocumentDetail extends DocumentSummary {
  record_version: number;
  size: number;
  failure: string | null;
  read_by: 'TEXT' | 'OCR' | 'MIXED' | null;
  page_count: number | null;
  bank_lines_removed: number;
  from_cache: boolean;
  model: string | null;
  fields: DocumentField[];
  issues: { code: string; field: string | null; message: string }[];
  review: { decision: string; by: string; at: string; reason: string; corrected: string[] } | null;
  can_review: boolean;
  can_download: boolean;
}
export interface DocumentPage {
  page: number;
  method: string;
  text: string;
}

export interface DuplicatePair {
  pair_id: string;
  classification: string;
  name_similarity: number;
  reasons: string[];
  suppliers: {
    supplier_id: string;
    legal_name: string;
    country: string | null;
    category: string | null;
    registration_number: string | null;
    status: string;
  }[];
  status: string;
  version: number;
  decided_by: string | null;
  reason: string | null;
}
export interface DuplicateCheck {
  supplier_id: string;
  legal_name: string;
  classification: string;
  name_similarity: number;
  reasons: string[];
}

export interface Source {
  type: string;
  id: string;
  page: number | null;
}
export interface RequirementResult {
  name: string;
  kind: string;
  mandatory: boolean;
  wanted: string;
  offered: string | null;
  met: boolean | null;
  note: string;
  source: Source | null;
}
export interface EligibilityReport {
  supplier_id: string;
  legal_name: string;
  status: string;
  checks: { check: string; passed: boolean | null; detail: string; sources: Source[] }[];
  checked_on: string;
}
export interface Promised {
  delivery_days: number | null;
  warranty_months: number | null;
  valid_until: string | null;
}
export interface Comparison {
  rfq_id: string;
  currency: string;
  delivery_terms: string | null;
  offers: {
    supplier_id: string;
    legal_name: string;
    currency: string | null;
    total: string | null;
    delivery_terms: string | null;
    comparable: boolean;
    price_note: string;
    promised: Promised;
    requirements: RequirementResult[];
    sources: Source[];
  }[];
}
export interface Evaluation {
  evaluation_id: number;
  policy_version: string;
  created_by: string;
  created_at: string;
  suppliers: {
    supplier_id: string;
    legal_name: string;
    status: string;
    rank: number | null;
    total: string | null;
    missing: string[];
    eligibility: EligibilityReport;
    components: {
      component: string;
      weight: string;
      score: string | null;
      points: string | null;
      basis: string;
      explanation: string;
      sources: Source[];
    }[];
  }[];
}
export interface ScoringPolicy {
  version: string;
  weights: Record<string, string>;
  on_missing_data: string;
}
