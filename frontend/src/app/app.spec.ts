import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { App } from './app';

const NORTHSTAR = { id: 'northstar', name: 'Northstar Shipping' };
const BLUEWAKE = { id: 'bluewake', name: 'BlueWake Maritime' };

describe('App', () => {
  let fixture: ComponentFixture<App>;
  let http: HttpTestingController;
  let page: HTMLElement;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    fixture = TestBed.createComponent(App);
    http = TestBed.inject(HttpTestingController);
    page = fixture.nativeElement;
    http.expectOne('/api/v1/demo/users').flush([
      { user_id: 'nina', name: 'Nina' },
      { user_id: 'joan', name: 'Joan' },
      { user_id: 'fay', name: 'Fay' },
      { user_id: 'sam', name: 'Sam' },
    ]);
    await fixture.whenStable();
  });

  afterEach(() => http.verify({ ignoreCancelled: true }));

  function flushHealth(): void {
    http.expectOne('/health/ready').flush({ status: 'ready', dependencies: [] });
  }

  async function choose(selector: string, value: string): Promise<void> {
    const select = page.querySelector<HTMLSelectElement>(selector)!;
    select.value = value;
    select.dispatchEvent(new Event('change'));
    await fixture.whenStable();
  }

  async function signIn(
    user: string,
    clients: { id: string; name: string }[],
    roles = ['client_staff'],
  ): Promise<void> {
    await choose('#user', user);
    http.expectOne('/api/v1/demo/token').flush({ access_token: `token-${user}` });
    http.expectOne('/api/v1/me').flush({ user_id: user, roles, clients });
    await fixture.whenStable();
  }

  /** Answers one waiting request for a screen. */
  async function answer(path: string, body: unknown): Promise<void> {
    http.expectOne(`/api/v1${path}`).flush(body as object);
    await fixture.whenStable();
  }

  async function openAs(client: typeof NORTHSTAR): Promise<void> {
    await choose('#client', client.id);
    await answer('/client-context', client);
  }

  async function press(text: string): Promise<void> {
    const button = [...page.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
    expect(button, `button "${text}"`).toBeTruthy();
    button!.click();
    await fixture.whenStable();
  }

  async function submit(values: Record<string, string>): Promise<void> {
    for (const [name, value] of Object.entries(values)) {
      page.querySelector<HTMLInputElement>(`main [name="${name}"]`)!.value = value;
    }
    page.querySelector('main form')!.dispatchEvent(new Event('submit', { cancelable: true }));
    await fixture.whenStable();
  }

  const menu = () => [...page.querySelectorAll('nav button')].map((b) => b.textContent?.trim());

  it('lists only the clients the API authorises', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR]);
    const options = [...page.querySelectorAll('#client option')].map((o) => o.textContent);
    expect(options).toEqual(['Choose a client', 'Northstar Shipping']);
  });

  it('explains when a user has no client workspace', async () => {
    flushHealth();
    await signIn('joan', [], []);
    expect(page.querySelector('#client')).toBeNull();
    expect(page.querySelector('.hint')?.textContent).toContain('no client workspace');
  });

  it('sends the token and chosen client, then shows the confirmed client', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR]);
    await choose('#client', 'northstar');
    const request = http.expectOne('/api/v1/client-context');
    expect(request.request.headers.get('X-Client-ID')).toBe('northstar');
    expect(request.request.headers.get('Authorization')).toBe('Bearer token-nina');
    request.flush(NORTHSTAR);
    await fixture.whenStable();
    expect(page.querySelector('.active')?.textContent).toContain('Northstar Shipping');
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
  });

  it('cancels a slow request when the client changes', async () => {
    flushHealth();
    await signIn('joan', [BLUEWAKE, NORTHSTAR]);
    await choose('#client', 'northstar');
    const slow = http.expectOne('/api/v1/client-context');
    await choose('#client', 'bluewake');
    expect(slow.cancelled).toBe(true);
    http.expectOne('/api/v1/client-context').flush(BLUEWAKE);
    await fixture.whenStable();
    expect(page.querySelector('.active')?.textContent).toContain('BlueWake Maritime');
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
  });

  it('clears the active client when the user changes', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR]);
    await choose('#client', 'northstar');
    http.expectOne('/api/v1/client-context').flush(NORTHSTAR);
    await fixture.whenStable();
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    await choose('#user', '');
    flushHealth();
    expect(page.querySelector('.active')).toBeNull();
    expect(page.querySelector('#client')).toBeNull();
  });

  it('shows the API message when access is refused', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR]);
    await choose('#client', 'northstar');
    http
      .expectOne('/api/v1/client-context')
      .flush({ error: { message: 'No access.' } }, { status: 403, statusText: 'Forbidden' });
    await fixture.whenStable();
    expect(page.querySelector('[role=alert]')?.textContent).toContain('No access.');
    expect(page.querySelector('.active')).toBeNull();
  });

  it('shows the report that comes with a 503', async () => {
    http.expectOne('/health/ready').flush(
      {
        status: 'not_ready',
        dependencies: [{ name: 'mongodb', status: 'down', check: 'login' }],
      },
      { status: 503, statusText: 'Unavailable' },
    );
    await fixture.whenStable();
    expect(page.querySelector('.down')?.textContent).toBe('Unavailable');
  });

  // --- P1 screens

  it('shows each role only its own screens', async () => {
    flushHealth();
    await signIn('fay', [NORTHSTAR], ['finance']);
    expect(menu()).toEqual([]); // Nothing before a client is chosen.
    await openAs(NORTHSTAR);
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    expect(menu()).toEqual([
      'Company Registry',
      'Procurement assistant',
      'Documents',
      'Contact Card',
      'Accounting',
      'Procurement',
      'Supplier evaluation',
      'Synchronisation',
    ]);
    await signIn('sam', [], ['supplier']);
    expect(menu()).toEqual(['Supplier Portal']);
    await answer('/portal/clients', []);
    await answer('/portal/rfqs', []);
    await answer('/portal/orders', []);
  });

  it('removes one client from the screen before loading the next', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR, BLUEWAKE]);
    await openAs(NORTHSTAR);
    await answer('/suppliers', [
      {
        supplier_id: 'SUP-002',
        legal_name: 'North Only Ltd',
        category: 'Paint',
        certificate_expiry: '2027-01-01',
        state: 'APPROVED',
        vessel_ids: [],
        eligibility: { eligible: true, reasons: [] },
      },
    ]);
    await answer('/registration-requests', []);
    expect(page.textContent).toContain('North Only Ltd');
    await openAs(BLUEWAKE);
    expect(page.textContent).not.toContain('North Only Ltd');
    const request = http.expectOne('/api/v1/suppliers');
    expect(request.request.headers.get('X-Client-ID')).toBe('bluewake');
    request.flush([]);
    await answer('/registration-requests', []);
  });

  it('collects a registration in steps, then saves and sends it', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR]);
    await openAs(NORTHSTAR);
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    await press('Register supplier');
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    await answer('/directory', []);

    await submit({ legal_name: 'New Co', country: 'Norway', category: 'Paint' });
    await submit({
      tax_reference: 'NO-123',
      registration_number: 'R-9',
      certificate_expiry: '2028-01-01',
    });
    expect(page.querySelector('.facts')?.textContent).toContain('NO-123');
    await press('Send to JCDS');
    const created = http.expectOne((r) => r.method === 'POST');
    expect(created.request.body).toEqual({
      type: 'NEW',
      supplier_id: null,
      details: {
        legal_name: 'New Co',
        country: 'Norway',
        category: 'Paint',
        tax_reference: 'NO-123',
        registration_number: 'R-9',
        certificate_expiry: '2028-01-01',
      },
    });
    created.flush({ request_id: 'REG-1' });
    http
      .expectOne('/api/v1/registration-requests/REG-1/submit')
      .flush({ error: { message: 'Not complete.' } }, { status: 422, statusText: 'Invalid' });
    await fixture.whenStable();
    expect(page.querySelector('[role=alert]')?.textContent).toContain('Not complete.');
    // Saving refreshed the lists.
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    await answer('/directory', []);
  });

  it('does not offer verification to the person who entered the account', async () => {
    flushHealth();
    await signIn('fay', [NORTHSTAR], ['finance']);
    await openAs(NORTHSTAR);
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    await press('Accounting');
    const account = {
      supplier_id: 'SUP-001',
      legal_name: 'Demo',
      bank_code: 'FICTSGHB',
      account_reference: '••••1234',
      currency: 'USD',
      status: 'PENDING',
      approved_for_payment: false,
    };
    await answer('/accounting/accounts', [
      { ...account, account_id: 1, entered_by: 'fay' },
      { ...account, account_id: 2, entered_by: 'finn' },
    ]);
    await answer('/accounting/audit', []);
    const [own, other] = [...page.querySelectorAll('main tbody tr')];
    expect(own.querySelector('button')).toBeNull();
    expect(own.textContent).toContain('Someone else must verify this');
    expect(other.querySelector('button')?.textContent?.trim()).toBe('Verify');
  });

  it('sends a supplier quote with exact prices', async () => {
    flushHealth();
    await signIn('sam', [], ['supplier']);
    await answer('/portal/clients', [NORTHSTAR]);
    await answer('/portal/rfqs', [
      {
        client_id: 'northstar',
        rfq_id: 'RFQ-00001',
        title: 'Ropes',
        vessel_name: 'Demo Vessel',
        currency: 'USD',
        quote_due: '2027-01-01',
        required_by: '2027-02-01',
        status: 'OPEN',
        lines: [{ line_no: 1, item: 'Rope', quantity: '2.500', unit: 'M' }],
        quotation: null,
      },
    ]);
    await answer('/portal/orders', []);
    await press('Ropes');
    await submit({
      'price:1': '10.10',
      lead_days: '5',
      warranty_months: '12',
      valid_until: '2027-03-01',
    });
    const sent = http.expectOne('/api/v1/portal/rfqs/northstar/RFQ-00001/quotation');
    expect(sent.request.body).toEqual({
      lines: [{ line_no: 1, unit_price: '10.10' }],
      lead_days: 5,
      warranty_months: 12,
      valid_until: '2027-03-01',
    });
    expect(sent.request.headers.has('X-Client-ID')).toBe(false);
  });

  it('signs out when the session has ended', async () => {
    flushHealth();
    await signIn('sam', [], ['supplier']);
    http
      .match(() => true)
      .filter((r) => !r.cancelled)[0]
      .flush({ error: { message: 'x' } }, { status: 401, statusText: 'Unauthorized' });
    await fixture.whenStable();
    expect(page.querySelector('[role=alert]')?.textContent).toContain('session has ended');
    expect(menu()).toEqual([]);
    flushHealth();
  });

  const RULES = {
    kinds: [
      { kind: 'REGISTRATION', label: 'Registration', commercial: false, linked_to_rfq: false },
      { kind: 'QUOTATION', label: 'Quotation', commercial: true, linked_to_rfq: true },
    ],
    file_types: ['.pdf'],
    max_upload_mb: 10,
    max_pages: 40,
  };
  const DRAFT = {
    document_id: 'DOC-1',
    owner_id: 'SUP-001',
    kind: 'REGISTRATION',
    kind_label: 'Registration',
    filename: 'form.pdf',
    version: 1,
    status: 'NEEDS_REVIEW',
    uploaded_by: 'nina',
    uploaded_at: '2026-12-29T10:00:00Z',
    rfq_id: null,
    superseded_by: null,
    issue_count: 1,
    record_version: 2,
    size: 10,
    failure: null,
    read_by: 'OCR',
    page_count: 1,
    bank_lines_removed: 1,
    from_cache: false,
    model: null,
    fields: [
      {
        name: 'supplier_name',
        required: true,
        status: 'VALID',
        value: 'Any Co',
        page: 1,
        quote: 'Supplier: Any Co',
        method: 'RULE',
        note: null,
      },
      {
        name: 'country',
        required: true,
        status: 'MISSING',
        value: null,
        page: null,
        quote: null,
        method: null,
        note: null,
      },
    ],
    issues: [{ code: 'INCOMPLETE', field: 'country', message: 'Not stated.' }],
    review: null,
    can_review: true,
    can_withdraw: false,
    can_download: false,
  };

  it('lets a verifier choose a client, see the evidence and correct a draft', async () => {
    flushHealth();
    await signIn('joan', [NORTHSTAR], ['jcds_verifier']);
    await answer('/jcds/registration-requests', []);
    await answer('/jcds/suppliers', []);
    expect(menu()).toEqual(['Supplier approval', 'Duplicate suppliers']);
    await openAs(NORTHSTAR);
    await answer('/jcds/registration-requests', []);
    await answer('/jcds/suppliers', []);
    await press('Document review');
    await answer('/document-rules', RULES);
    await answer('/documents', [DRAFT]);
    expect(page.querySelector('[type="file"]')).toBeNull();
    await press('form.pdf');
    await answer('/documents/DOC-1', DRAFT);
    await answer('/documents/DOC-1/pages', [
      { page: 1, method: 'OCR', text: 'Title\nSupplier: Any Co\nEnd' },
    ]);
    expect(page.textContent).toContain('text recognition (OCR)');
    expect(page.textContent).not.toContain('Download original');
    await press('Show on page 1');
    expect(page.querySelector('mark')?.textContent).toBe('Supplier: Any Co');
    await submit({ country: 'Japan', reason: 'Seen on the form' });
    const sent = http.expectOne('/api/v1/documents/DOC-1/review').request;
    expect(sent.body).toEqual({
      expected_version: 2,
      decision: 'ACCEPT',
      reason: 'Seen on the form',
      corrections: { country: 'Japan' },
    });
  });

  it('shows no score for an excluded supplier and says why', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR], ['buyer']);
    await openAs(NORTHSTAR);
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    await press('Supplier evaluation');
    await answer('/rfqs', [{ rfq_id: 'RFQ-00001', title: 'Pumps' }]);
    await answer('/suppliers', []);
    await answer('/vessels', []);
    await answer('/scoring-policy', { version: '1', weights: { price: '25' } });
    await choose('#rfq', 'RFQ-00001');
    await answer('/rfqs/RFQ-00001/comparison', {
      rfq_id: 'RFQ-00001',
      currency: 'USD',
      delivery_terms: 'DAP',
      offers: [],
    });
    const failed = { check: 'TECHNICAL_REQUIREMENTS', passed: false, detail: 'Pressure: Not met.' };
    await answer('/rfqs/RFQ-00001/evaluations', [
      {
        evaluation_id: 1,
        policy_version: '2026.1',
        created_by: 'nina',
        created_at: '2026-12-29T10:00:00Z',
        suppliers: [
          {
            supplier_id: 'SUP-009',
            legal_name: 'Cheap Co',
            status: 'EXCLUDED',
            rank: null,
            total: null,
            missing: [],
            components: [],
            eligibility: { checks: [failed] },
          },
        ],
      },
    ]);
    expect(page.textContent).toContain('Excluded');
    await press('Cheap Co');
    expect(page.textContent).toContain('Pressure: Not met.');
  });

  // --- P3: the assistant

  const ANSWER = {
    run_id: 'RUN-1',
    question: 'Which pump?',
    route: 'AGENT',
    intent: 'RECOMMENDATION',
    status: 'ANSWERED',
    lead: 'Any Co passes every check.',
    claims: [
      { text: 'It gives 16 bar.', citations: [{ id: 'E1', quote: 'Pressure: 16 bar' }] },
      { text: 'It has 90 points.', citations: [{ id: 'F1', quote: '' }] },
    ],
    facts: [{ fact_id: 'F1', text: 'Any Co has 90 points.', source: 'Scores' }],
    evidence: [
      {
        evidence_id: 'E1',
        document_id: 'DOC-1',
        filename: 'pump.pdf',
        kind_label: 'Manual',
        supplier_id: 'SUP-001',
        legal_name: 'Any Co',
        product: null,
        source_version: 1,
        page: 3,
        section: 'Data',
        text: '<b>Data</b>\nPressure: 16 bar\nEnd',
      },
    ],
    recommendation: null,
    scores: null,
    quotes: null,
    missing: ['No insurance certificate.'],
    uncertainties: ['Delivery is a promise.'],
    review: { required: true, reasons: ['A person must decide.'], status: 'PENDING', by: null },
    written_by: 'mock',
    diagnostics: null,
  };

  it('answers a question with sources, and records what a person decides', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR], ['client_staff', 'buyer']);
    await openAs(NORTHSTAR);
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    await press('Procurement assistant');
    http.expectNone('/api/v1/assistant/usage');
    await submit({ question: 'Which pump?' });
    const asked = http.expectOne('/api/v1/assistant/questions');
    expect(asked.request.body).toEqual({ question: 'Which pump?' });
    asked.flush(ANSWER);
    await fixture.whenStable();
    const main = page.querySelector('main')!;
    expect(main.textContent).toContain('offline demo model');
    expect(main.textContent).toContain('No insurance certificate.');
    expect(main.textContent).not.toContain('Diagnostics');
    // The first quoted passage is open, and its text is never treated as HTML.
    expect(page.querySelector('mark')?.textContent).toBe('Pressure: 16 bar');
    expect(page.querySelector('pre.source')?.textContent).toContain('<b>Data</b>');
    expect(page.querySelector('pre.source b')).toBeNull();
    await press('[F1]');
    expect(page.querySelector('li.chosen')?.textContent).toContain('90 points');
    await press('Confirm this answer');
    const decided = http.expectOne('/api/v1/assistant/runs/RUN-1/review');
    expect(decided.request.body).toEqual({ decision: 'CONFIRM' });
    decided.flush({ ...ANSWER.review, status: 'CONFIRMED', by: 'nina' });
    await fixture.whenStable();
    expect(main.textContent).toContain('Confirmed by nina');
  });

  it('shows usage and diagnostics to a developer only', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR], ['client_staff', 'ai_developer']);
    await openAs(NORTHSTAR);
    await answer('/suppliers', []);
    await answer('/registration-requests', []);
    await press('Procurement assistant');
    await answer('/assistant/usage', {
      model: 'mock',
      mocked: true,
      daily_limit_usd: '2',
      spent_today_usd: '0',
      last_30_days: [],
      routes: [
        {
          route: 'AGENT',
          questions: 12,
          answered: 9,
          abstained: 3,
          denied: 0,
          rules_instead_of_model: 1,
          stored_answers: 2,
          confirmed: 4,
          rejected: 1,
          median_ms: 412,
          p95_ms: 987,
          estimated_cost_usd: '0',
        },
      ],
    });
    expect(page.textContent).toContain('Nothing is sent or paid');
    expect(page.textContent).toContain('987 ms');
    expect(page.textContent).toContain('4 / 1');
  });

  it('withdraws an accepted document with a reason', async () => {
    const accepted = { ...DRAFT, status: 'ACCEPTED', can_review: false, can_withdraw: true };
    flushHealth();
    await signIn('joan', [NORTHSTAR], ['jcds_verifier']);
    await openAs(NORTHSTAR);
    http.match(() => true).forEach((r) => !r.cancelled && r.flush([]));
    await press('Document review');
    await answer('/document-rules', RULES);
    await answer('/documents', [accepted]);
    await press('form.pdf');
    await answer('/documents/DOC-1', accepted);
    await answer('/documents/DOC-1/pages', []);
    const form = page.querySelector<HTMLInputElement>('#withdraw_reason')!;
    form.value = 'Recalled';
    form.form!.dispatchEvent(new Event('submit', { cancelable: true }));
    const sent = http.expectOne('/api/v1/documents/DOC-1/withdraw').request;
    expect(sent.body).toEqual({ expected_version: 2, reason: 'Recalled' });
  });
});
