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
    ]);
    await fixture.whenStable();
  });

  afterEach(() => http.verify());

  function flushHealth(): void {
    http.expectOne('/health/ready').flush({ status: 'ready', dependencies: [] });
  }

  async function choose(selector: string, value: string): Promise<void> {
    const select = page.querySelector<HTMLSelectElement>(selector)!;
    select.value = value;
    select.dispatchEvent(new Event('change'));
    await fixture.whenStable();
  }

  async function signIn(user: string, clients: { id: string; name: string }[]): Promise<void> {
    await choose('#user', user);
    http.expectOne('/api/v1/demo/token').flush({ access_token: `token-${user}` });
    http.expectOne('/api/v1/me').flush({ user_id: user, roles: [], clients });
    await fixture.whenStable();
  }

  it('lists only the clients the API authorises', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR]);
    const options = [...page.querySelectorAll('#client option')].map((o) => o.textContent);
    expect(options).toEqual(['Choose a client', 'Northstar Shipping']);
  });

  it('explains when a user has no client workspace', async () => {
    flushHealth();
    await signIn('joan', []);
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
  });

  it('clears the active client when the user changes', async () => {
    flushHealth();
    await signIn('nina', [NORTHSTAR]);
    await choose('#client', 'northstar');
    http.expectOne('/api/v1/client-context').flush(NORTHSTAR);
    await fixture.whenStable();
    await choose('#user', '');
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
});
