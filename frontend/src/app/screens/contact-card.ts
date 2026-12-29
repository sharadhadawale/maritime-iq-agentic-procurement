import { Component, computed, signal } from '@angular/core';
import { Bank, Card, Supplier, Vessel } from '../models';
import { Messages, Screen, Status } from '../screen';

@Component({
  selector: 'app-contact-card',
  imports: [Messages, Status],
  template: `
    <h2>Contact Card</h2>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />
    <label for="supplier">Supplier</label>
    <select id="supplier" #pick (change)="supplierId.set(pick.value)">
      <option value="">Choose a supplier</option>
      @for (s of suppliers(); track s.supplier_id) {
        <option [value]="s.supplier_id">{{ s.legal_name }} ({{ s.supplier_id }})</option>
      }
    </select>

    @if (supplier(); as s) {
      <section class="panel">
        <h3>Approved profile, from JCDS</h3>
        <dl class="facts">
          <dt>Legal name</dt>
          <dd>{{ s.legal_name }}</dd>
          <dt>Country</dt>
          <dd>{{ s.country ?? 'Missing' }}</dd>
          <dt>Category</dt>
          <dd>{{ s.category }}</dd>
          <dt>Certificate valid until</dt>
          <dd>{{ s.certificate_expiry ?? 'Missing' }}</dd>
          <dt>Status</dt>
          <dd><app-status [value]="s.state" /></dd>
        </dl>
      </section>

      @if (card(); as c) {
        <div class="columns">
          <section class="panel">
            <h3>
              Local contact {{ c.version ? '(version ' + c.version + ')' : '(not saved yet)' }}
            </h3>
            <form (submit)="saveContact($event, c)">
              <label for="name">Name</label>
              <input
                id="name"
                name="name"
                required
                minlength="2"
                [value]="c.contact?.name ?? ''"
                [disabled]="!has('client_staff')"
              />
              <label for="email">Email</label>
              <input
                id="email"
                name="email"
                type="email"
                required
                [value]="c.contact?.email ?? ''"
                [disabled]="!has('client_staff')"
              />
              <label for="phone">Phone (optional)</label>
              <input
                id="phone"
                name="phone"
                pattern="[0-9+\\(\\) \\-]{0,30}"
                title="Numbers, spaces, brackets, + and -"
                [value]="c.contact?.phone ?? ''"
                [disabled]="!has('client_staff')"
              />
              @if (has('client_staff')) {
                <fieldset>
                  <legend>Vessels this supplier may serve</legend>
                  @for (v of vessels(); track v.vessel_id) {
                    <label class="check">
                      <input
                        type="checkbox"
                        [name]="'vessel:' + v.vessel_id"
                        [checked]="c.vessel_ids.includes(v.vessel_id)"
                      />
                      {{ v.name }}
                    </label>
                  }
                </fieldset>
                <div class="actions">
                  <button class="main" [disabled]="busy()">Save Contact Card</button>
                </div>
              }
            </form>
          </section>

          <section class="panel">
            <h3>Bank details</h3>
            @if (c.finance; as f) {
              <dl class="facts">
                <dt>Bank</dt>
                <dd>{{ f.bank_code }}</dd>
                <dt>Account</dt>
                <dd>{{ f.account_reference }}</dd>
                <dt>Currency</dt>
                <dd>{{ f.currency }}</dd>
                <dt>Entered by</dt>
                <dd>{{ f.entered_by }}</dd>
              </dl>
            } @else {
              <p>None entered yet.</p>
            }
            @if (!has('finance')) {
              <p class="hint">Only finance users can enter bank details.</p>
            } @else if (!c.version) {
              <p class="hint">Staff must save the Contact Card first.</p>
            } @else {
              <form (submit)="saveFinance($event, c)">
                <label for="bank_code">Bank</label>
                <select id="bank_code" name="bank_code" required>
                  @for (b of banks(); track b.bank_code) {
                    <option [value]="b.bank_code">{{ b.bank_name }}</option>
                  }
                </select>
                <label for="account_reference">Account reference</label>
                <input
                  id="account_reference"
                  name="account_reference"
                  required
                  autocomplete="off"
                  placeholder="FICT-12345678"
                  pattern="FICT-[A-Z0-9\\-]{4,40}"
                  title="A made-up reference starting with FICT-, in capitals"
                />
                <label for="currency">Currency</label>
                <select id="currency" name="currency">
                  @for (x of ['USD', 'EUR', 'GBP', 'SGD']; track x) {
                    <option>{{ x }}</option>
                  }
                </select>
                <p class="hint">
                  Use made-up references only. A second finance user must verify them in Accounting.
                </p>
                <div class="actions">
                  <button class="main" [disabled]="busy()">Send for verification</button>
                </div>
              </form>
            }
          </section>
        </div>

        <section class="panel">
          <h3>History</h3>
          <div class="scroll">
            <table>
              <tbody>
                @for (h of history(); track h.version) {
                  <tr>
                    <td>Version {{ h.version }}</td>
                    <td>{{ h.contact?.name }}, {{ h.contact?.email }}</td>
                    <td>{{ h.vessel_ids.join(', ') || 'No vessels' }}</td>
                    <td>{{ h.finance?.account_reference ?? 'No bank details' }}</td>
                    <td>{{ h.updated_by }}</td>
                  </tr>
                } @empty {
                  <tr>
                    <td>No versions yet.</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        </section>
      } @else {
        <p>Loading…</p>
      }
    }
  `,
})
export class ContactCard extends Screen {
  protected readonly supplierId = signal('');
  protected readonly suppliers = this.live<Supplier[]>(() => '/suppliers');
  protected readonly vessels = this.live<Vessel[]>(() => '/vessels');
  protected readonly banks = this.live<Bank[]>(() => '/accounting/banks');
  protected readonly card = this.live<Card>(() => this.path('contact-card'));
  protected readonly history = this.live<Card[]>(() => this.path('contact-card/history'));
  protected readonly supplier = computed(() =>
    this.suppliers()?.find((s) => s.supplier_id === this.supplierId()),
  );

  protected saveContact(event: Event, card: Card): void {
    const values = this.read(event);
    const body = {
      expected_version: card.version,
      contact: { name: values['name'], email: values['email'], phone: values['phone'] },
      vessel_ids: Object.keys(values)
        .filter((k) => k.startsWith('vessel:'))
        .map((k) => k.slice(7)),
    };
    this.act('PUT', this.path('contact-card')!, body, 'Saved. Other systems are being updated.');
  }

  protected saveFinance(event: Event, card: Card): void {
    const values = this.read(event);
    const body = { expected_version: card.version, ...values };
    (event.target as HTMLFormElement).reset();
    this.act('PUT', this.path('finance')!, body, 'Saved. A second finance user must verify it.');
  }

  private path(end: string): string | null {
    return this.supplierId() ? `/suppliers/${this.supplierId()}/${end}` : null;
  }
}
