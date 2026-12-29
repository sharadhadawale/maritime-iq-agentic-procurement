import { DecimalPipe } from '@angular/common';
import { Component, computed, signal } from '@angular/core';
import { Order, Quotation, Rfq, RfqDetail, Supplier, Vessel } from '../models';
import { Messages, requirementText, Screen, Status } from '../screen';

@Component({
  selector: 'app-rfqs',
  imports: [DecimalPipe, Messages, Status],
  template: `
    <h2>RFQs and quotations</h2>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    @if (has('buyer')) {
      <section class="panel">
        <h3>New RFQ</h3>
        <form (submit)="create($event)">
          <div class="fields">
            <div>
              <label for="title">Title</label>
              <input id="title" name="title" required minlength="2" maxlength="200" />
            </div>
            <div>
              <label for="vessel_id">Vessel</label>
              <select
                id="vessel_id"
                name="vessel_id"
                required
                #vessel
                (change)="vesselId.set(vessel.value)"
              >
                <option value="">Choose a vessel</option>
                @for (v of vessels(); track v.vessel_id) {
                  <option [value]="v.vessel_id">{{ v.name }}</option>
                }
              </select>
            </div>
            <div>
              <label for="currency">Currency</label>
              <select id="currency" name="currency">
                @for (x of ['USD', 'EUR', 'GBP', 'SGD']; track x) {
                  <option>{{ x }}</option>
                }
              </select>
            </div>
            <div>
              <label for="quote_due">Quotes due</label>
              <input id="quote_due" name="quote_due" type="date" required />
            </div>
            <div>
              <label for="required_by">Delivery needed by</label>
              <input id="required_by" name="required_by" type="date" required />
            </div>
            <div>
              <label for="budget">Budget (internal, optional)</label>
              <input id="budget" name="budget" type="number" min="0.01" step="0.01" />
            </div>
          </div>
          <fieldset>
            <legend>Items</legend>
            @for (n of lines(); track n; let i = $index) {
              <div class="line">
                <input
                  [name]="'item:' + n"
                  required
                  minlength="2"
                  placeholder="Item"
                  [attr.aria-label]="'Item ' + (i + 1)"
                />
                <input
                  [name]="'quantity:' + n"
                  type="number"
                  required
                  min="0.001"
                  step="0.001"
                  placeholder="Quantity"
                  [attr.aria-label]="'Quantity ' + (i + 1)"
                />
                <select [name]="'unit:' + n" [attr.aria-label]="'Unit ' + (i + 1)">
                  @for (u of ['EA', 'SET', 'KG', 'L', 'M']; track u) {
                    <option>{{ u }}</option>
                  }
                </select>
                @if (lines().length > 1) {
                  <button type="button" (click)="removeLine(n)">Remove</button>
                }
              </div>
            }
            <button type="button" (click)="addLine()">Add item</button>
          </fieldset>
          <fieldset>
            <legend>Requirements (optional)</legend>
            <p class="hint">
              A supplier that misses a mandatory requirement cannot be scored or ordered from.
            </p>
            <label for="delivery_terms">Delivery terms</label>
            <select id="delivery_terms" name="delivery_terms">
              <option value="">Not stated</option>
              @for (t of ['DAP', 'DDP', 'CIF', 'CFR', 'FOB', 'FCA', 'EXW']; track t) {
                <option>{{ t }}</option>
              }
            </select>
            @for (n of needs(); track n; let i = $index) {
              <div class="need">
                <input
                  [name]="'need:' + n"
                  required
                  minlength="2"
                  maxlength="100"
                  placeholder="Such as Maximum pressure"
                  [attr.aria-label]="'Requirement ' + (i + 1)"
                />
                <select [name]="'operator:' + n" [attr.aria-label]="'Rule ' + (i + 1)">
                  <option value="MIN">at least</option>
                  <option value="MAX">at most</option>
                  <option value="EQUALS">exactly</option>
                </select>
                <input
                  [name]="'value:' + n"
                  required
                  maxlength="100"
                  placeholder="Value"
                  [attr.aria-label]="'Value ' + (i + 1)"
                />
                <input
                  [name]="'needunit:' + n"
                  maxlength="20"
                  placeholder="Unit"
                  [attr.aria-label]="'Unit of requirement ' + (i + 1)"
                />
                <label class="check">
                  <input type="checkbox" [name]="'mandatory:' + n" checked /> Mandatory
                </label>
                <button type="button" (click)="removeNeed(n)">Remove</button>
              </div>
            }
            <button type="button" (click)="addNeed()">Add technical requirement</button>
            <label for="certificate">Required certificate type</label>
            <input
              id="certificate"
              name="certificate"
              maxlength="100"
              placeholder="Such as Environmental management"
            />
          </fieldset>
          <fieldset>
            <legend>Invite suppliers</legend>
            @for (s of invitable(); track s.supplier_id) {
              <label class="check">
                <input type="checkbox" [name]="'supplier:' + s.supplier_id" />
                {{ s.legal_name }} ({{ s.supplier_id }})
              </label>
            } @empty {
              <p class="hint">
                {{
                  vesselId()
                    ? 'No eligible supplier is assigned to this vessel.'
                    : 'Choose a vessel to see its eligible suppliers.'
                }}
              </p>
            }
          </fieldset>
          <div class="actions">
            <button class="main" [disabled]="busy()">Send RFQ</button>
          </div>
        </form>
      </section>
    }

    <section class="panel">
      <h3>RFQs</h3>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>RFQ</th>
              <th>Vessel</th>
              <th>Quotes due</th>
              <th class="number">Quotes</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            @for (r of rfqs(); track r.rfq_id) {
              <tr [class.chosen]="r.rfq_id === chosenId()">
                <td>
                  <button type="button" class="link" (click)="chosenId.set(r.rfq_id)">
                    {{ r.title }}
                  </button>
                  <br /><small>{{ r.rfq_id }}</small>
                </td>
                <td>{{ r.vessel_id }}</td>
                <td>{{ r.quote_due }}</td>
                <td class="number">{{ r.quoted }} of {{ r.invited }}</td>
                <td><app-status [value]="r.status" /></td>
              </tr>
            } @empty {
              <tr>
                <td colspan="5">No RFQs yet.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>

    @if (rfq(); as r) {
      <section class="panel">
        <h3>{{ r.title }} ({{ r.rfq_id }})</h3>
        <ul>
          @for (l of r.lines; track l.line_no) {
            <li>{{ l.quantity | number: '1.0-3' }} {{ l.unit }} {{ l.item }}</li>
          }
        </ul>
        @if (r.delivery_terms) {
          <p>Delivery terms: {{ r.delivery_terms }}</p>
        }
        @for (q of r.requirements; track $index) {
          <p>{{ requirement(q) }}</p>
        }
        @if (r.budget) {
          <p>Internal budget: {{ r.budget | number: '1.2-2' }} {{ r.currency }}</p>
        }
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Rank</th>
                <th>Supplier</th>
                <th class="number">Total</th>
                <th class="number">Delivery</th>
                <th class="number">Warranty</th>
                <th>Valid until</th>
                <th class="number">Score</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              @for (q of r.quotations; track q.quotation_id) {
                <tr>
                  <td>{{ q.rank }}</td>
                  <td>
                    {{ q.legal_name }}<br /><small>Revision {{ q.revision }}</small>
                  </td>
                  <td class="number">{{ q.total | number: '1.2-2' }} {{ q.currency }}</td>
                  <td class="number">{{ q.lead_days }} days</td>
                  <td class="number">{{ q.warranty_months }} months</td>
                  <td>{{ q.valid_until }}</td>
                  <td class="number">{{ q.score }}</td>
                  <td>
                    @if (r.status === 'OPEN' && has('buyer')) {
                      <button type="button" [disabled]="busy()" (click)="order(q)">
                        Create order
                      </button>
                    }
                  </td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="8">No quotations yet.</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="hint">
          Score out of 100: price 60, delivery time 30, warranty 10, each against the best offer. It
          is a guide; the buyer decides. Supplier evaluation has the full score, with technical
          evidence and delivery history.
        </p>
      </section>
    }
  `,
})
export class Rfqs extends Screen {
  protected readonly rfqs = this.live<Rfq[]>(() => '/rfqs');
  protected readonly vessels = this.live<Vessel[]>(() => '/vessels');
  protected readonly suppliers = this.live<Supplier[]>(() => '/suppliers');
  protected readonly chosenId = signal('');
  protected readonly rfq = this.live<RfqDetail>(() =>
    this.chosenId() ? `/rfqs/${this.chosenId()}` : null,
  );
  protected readonly vesselId = signal('');
  protected readonly lines = signal([1]);
  protected readonly invitable = computed(() =>
    (this.suppliers() ?? []).filter(
      (s) => s.eligibility.eligible && s.vessel_ids.includes(this.vesselId()),
    ),
  );

  protected readonly needs = signal<number[]>([]);
  protected readonly requirement = requirementText;

  protected addNeed(): void {
    this.needs.update((n) => [...n, Math.max(0, ...n) + 1]);
  }

  protected removeNeed(need: number): void {
    this.needs.update((n) => n.filter((x) => x !== need));
  }

  protected addLine(): void {
    this.lines.update((n) => [...n, Math.max(...n) + 1]);
  }

  protected removeLine(line: number): void {
    this.lines.update((n) => n.filter((x) => x !== line));
  }

  protected create(event: Event): void {
    const v = this.read(event);
    const form = event.target as HTMLFormElement;
    const supplier_ids = Object.keys(v)
      .filter((k) => k.startsWith('supplier:'))
      .map((k) => k.slice(9));
    if (!supplier_ids.length) {
      this.error.set('Invite at least one supplier.');
      return;
    }
    const body = {
      title: v['title'],
      vessel_id: v['vessel_id'],
      currency: v['currency'],
      quote_due: v['quote_due'],
      required_by: v['required_by'],
      budget: v['budget'] || null,
      lines: this.lines().map((n) => ({
        item: v[`item:${n}`],
        quantity: v[`quantity:${n}`],
        unit: v[`unit:${n}`],
      })),
      supplier_ids,
      delivery_terms: v['delivery_terms'] || null,
      requirements: [
        ...this.needs().map((n) => ({
          kind: 'TECHNICAL',
          name: v[`need:${n}`],
          operator: v[`operator:${n}`],
          value: v[`value:${n}`],
          unit: v[`needunit:${n}`] || null,
          mandatory: `mandatory:${n}` in v,
        })),
        ...(v['certificate'] ? [{ kind: 'CERTIFICATE', name: v['certificate'] }] : []),
      ],
    };
    this.act<RfqDetail>('POST', '/rfqs', body, 'RFQ sent to the Supplier Portal.', (r) => {
      form.reset();
      this.vesselId.set('');
      this.lines.set([1]);
      this.needs.set([]);
      this.chosenId.set(r.rfq_id);
    });
  }

  protected order(q: Quotation): void {
    const body = { quotation_id: q.quotation_id };
    this.act<Order>('POST', '/purchase-orders', body, 'Order created. It now needs approval.');
  }
}
