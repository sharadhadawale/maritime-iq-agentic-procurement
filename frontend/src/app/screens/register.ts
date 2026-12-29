import { Component, signal } from '@angular/core';
import { Details, DirectoryEntry, RegistrationRequest, Supplier } from '../models';
import { Messages, Screen, Status, words } from '../screen';

@Component({
  selector: 'app-register',
  imports: [Messages, Status],
  template: `
    <h2>Register supplier</h2>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    <section class="panel">
      <h3>
        {{ editing() ? 'Continue ' + editing()!.request_id : 'New registration or renewal' }}
      </h3>
      <ol class="steps">
        @for (name of ['Company', 'References', 'Check and send']; track name; let i = $index) {
          <li [attr.aria-current]="step() === i ? 'step' : null">{{ name }}</li>
        }
      </ol>

      @switch (step()) {
        @case (0) {
          <form (submit)="next($event)">
            @if (!editing()) {
              <label for="supplier">Is this a renewal?</label>
              <select id="supplier" #supplier (change)="renew(supplier.value)">
                <option value="">No, this is a new supplier</option>
                @for (s of suppliers(); track s.supplier_id) {
                  <option [value]="s.supplier_id" [selected]="s.supplier_id === renewing()">
                    Renew {{ s.legal_name }}
                  </option>
                }
              </select>
            }
            <div class="fields">
              <div>
                <label for="legal_name">Legal name</label>
                <input
                  id="legal_name"
                  name="legal_name"
                  required
                  minlength="2"
                  maxlength="200"
                  [value]="draft()['legal_name'] ?? ''"
                />
              </div>
              <div>
                <label for="country">Country</label>
                <input
                  id="country"
                  name="country"
                  required
                  minlength="2"
                  [value]="draft()['country'] ?? ''"
                />
              </div>
              <div>
                <label for="category">Category</label>
                <input
                  id="category"
                  name="category"
                  required
                  minlength="2"
                  [value]="draft()['category'] ?? ''"
                />
              </div>
            </div>
            <div class="actions">
              <button class="main">Next: references</button>
              @if (editing()) {
                <button type="button" (click)="start()">Stop editing</button>
              }
            </div>
          </form>
        }
        @case (1) {
          <form (submit)="next($event)">
            <p class="hint">
              JCDS compares these numbers with every registered company, ignoring spaces and dashes.
            </p>
            <div class="fields">
              <div>
                <label for="tax_reference">Tax reference</label>
                <input
                  id="tax_reference"
                  name="tax_reference"
                  required
                  pattern="[A-Za-z0-9][A-Za-z0-9 .\\/\\-]{2,39}"
                  title="3 to 40 letters, numbers, spaces, dots, slashes or dashes"
                  [value]="draft()['tax_reference'] ?? ''"
                />
              </div>
              <div>
                <label for="registration_number">Registration number</label>
                <input
                  id="registration_number"
                  name="registration_number"
                  required
                  pattern="[A-Za-z0-9][A-Za-z0-9 .\\/\\-]{2,39}"
                  title="3 to 40 letters, numbers, spaces, dots, slashes or dashes"
                  [value]="draft()['registration_number'] ?? ''"
                />
              </div>
              <div>
                <label for="certificate_expiry">Certificate valid until</label>
                <input
                  id="certificate_expiry"
                  name="certificate_expiry"
                  type="date"
                  required
                  [value]="draft()['certificate_expiry'] ?? ''"
                />
              </div>
            </div>
            <div class="actions">
              <button class="main">Next: check</button>
              <button type="button" (click)="step.set(0)">Back</button>
            </div>
          </form>
        }
        @default {
          <dl class="facts">
            @for (f of fields; track f) {
              <dt>{{ text(f) }}</dt>
              <dd>{{ draft()[f] }}</dd>
            }
          </dl>
          <div class="actions">
            <button class="main" type="button" [disabled]="busy()" (click)="save(true)">
              Send to JCDS
            </button>
            <button type="button" [disabled]="busy()" (click)="save(false)">Save as draft</button>
            <button type="button" (click)="step.set(1)">Back</button>
          </div>
        }
      }
    </section>

    <section class="panel">
      <h3>Drafts and returned requests</h3>
      <div class="scroll">
        <table>
          <tbody>
            @for (r of open(); track r.request_id) {
              <tr>
                <td>
                  {{ r.legal_name ?? 'Unnamed' }}<br /><small
                    >{{ text(r.type) }}, {{ r.request_id }}</small
                  >
                </td>
                <td>
                  <app-status [value]="r.status" />
                  <br /><small>{{ r.history[r.history.length - 1].note ?? '' }}</small>
                </td>
                <td>
                  <div class="actions">
                    @if (r.type === 'SUBSCRIPTION') {
                      <button type="button" [disabled]="busy()" (click)="submit(r.request_id)">
                        Send to JCDS
                      </button>
                    } @else {
                      <button type="button" (click)="edit(r)">Continue</button>
                    }
                    <button type="button" [disabled]="busy()" (click)="withdraw(r)">
                      Withdraw
                    </button>
                  </div>
                </td>
              </tr>
            } @empty {
              <tr>
                <td>Nothing is waiting for you.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h3>Subscribe to an approved supplier</h3>
      <p class="hint">
        These companies are already approved by JCDS. Your request still needs its approval.
      </p>
      <div class="scroll">
        <table>
          <tbody>
            @for (d of directory(); track d.supplier_id) {
              <tr>
                <td>
                  {{ d.legal_name }}<br /><small
                    >{{ d.supplier_id }}, {{ d.country }}, {{ d.category }}</small
                  >
                </td>
                <td>
                  @if (d.subscribed) {
                    <small>Already yours</small>
                  } @else {
                    <button type="button" [disabled]="busy()" (click)="subscribe(d)">
                      Request {{ d.supplier_id }}
                    </button>
                  }
                </td>
              </tr>
            } @empty {
              <tr>
                <td>No approved suppliers.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
  `,
})
export class Register extends Screen {
  protected readonly fields = [
    'legal_name',
    'country',
    'category',
    'tax_reference',
    'registration_number',
    'certificate_expiry',
  ];
  protected readonly suppliers = this.live<Supplier[]>(() => '/suppliers');
  protected readonly requests = this.live<RegistrationRequest[]>(() => '/registration-requests');
  protected readonly directory = this.live<DirectoryEntry[]>(() => '/directory');
  protected readonly step = signal(0);
  protected readonly draft = signal<Details>({});
  protected readonly renewing = signal('');
  protected readonly editing = signal<RegistrationRequest | null>(null);
  protected readonly text = words;

  protected open(): RegistrationRequest[] {
    return (this.requests() ?? []).filter((r) => ['DRAFT', 'RETURNED'].includes(r.status));
  }

  protected start(): void {
    this.step.set(0);
    this.draft.set({});
    this.renewing.set('');
    this.editing.set(null);
  }

  protected renew(supplierId: string): void {
    const s = this.suppliers()?.find((x) => x.supplier_id === supplierId);
    this.renewing.set(supplierId);
    this.draft.set(
      s ? { legal_name: s.legal_name, country: s.country ?? '', category: s.category } : {},
    );
  }

  protected edit(request: RegistrationRequest): void {
    this.start();
    this.editing.set(request);
    this.draft.set({ ...request.details });
  }

  protected next(event: Event): void {
    const values = this.read(event);
    delete values['supplier'];
    this.draft.update((d) => ({ ...d, ...values }));
    this.step.update((s) => s + 1);
  }

  protected save(send: boolean): void {
    const editing = this.editing();
    const details = this.draft();
    const saved = (r: RegistrationRequest) => {
      this.start();
      if (send) this.submit(r.request_id);
    };
    if (editing) {
      const body = { expected_version: editing.version, details };
      this.act('PUT', `/registration-requests/${editing.request_id}`, body, 'Draft saved.', saved);
    } else {
      const supplier_id = this.renewing() || null;
      const body = { type: supplier_id ? 'RENEWAL' : 'NEW', supplier_id, details };
      this.act('POST', '/registration-requests', body, 'Draft saved.', saved);
    }
  }

  protected submit(requestId: string): void {
    const path = `/registration-requests/${requestId}/submit`;
    this.act('POST', path, null, `${requestId} was sent to JCDS.`);
  }

  protected withdraw(r: RegistrationRequest): void {
    const path = `/registration-requests/${r.request_id}/withdraw`;
    this.act('POST', path, null, `${r.request_id} was withdrawn.`);
  }

  protected subscribe(d: DirectoryEntry): void {
    const body = { type: 'SUBSCRIPTION', supplier_id: d.supplier_id };
    this.act<RegistrationRequest>('POST', '/registration-requests', body, 'Draft saved.', (r) =>
      this.submit(r.request_id),
    );
  }
}
