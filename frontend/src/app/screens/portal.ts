import { DecimalPipe } from '@angular/common';
import { Component, computed, signal } from '@angular/core';
import { Client, PortalOrder, PortalRfq } from '../models';
import { Messages, requirementText, Screen, Status } from '../screen';

@Component({
  selector: 'app-portal',
  imports: [DecimalPipe, Messages, Status],
  template: `
    <h2>Supplier Portal</h2>
    <p class="hint">Requests and orders from every client you supply. Only yours are shown.</p>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />
    <label for="from">Client</label>
    <select id="from" #from (change)="clientId.set(from.value)">
      <option value="">All clients</option>
      @for (c of clients(); track c.id) {
        <option [value]="c.id">{{ c.name }}</option>
      }
    </select>

    <section class="panel">
      <h3>Requests for quotation</h3>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>RFQ</th>
              <th>Client</th>
              <th>Quote due</th>
              <th class="number">Your quote</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            @for (r of rfqs(); track key(r)) {
              <tr [class.chosen]="key(r) === chosenKey()">
                <td>
                  <button type="button" class="link" (click)="chosenKey.set(key(r))">
                    {{ r.title }}
                  </button>
                  <br /><small>{{ r.rfq_id }}, {{ r.vessel_name }}</small>
                </td>
                <td>{{ name(r.client_id) }}</td>
                <td>{{ r.quote_due }}</td>
                <td class="number">
                  @if (r.quotation; as q) {
                    {{ q.total | number: '1.2-2' }} {{ r.currency }}
                  } @else {
                    None
                  }
                </td>
                <td><app-status [value]="r.status" /></td>
              </tr>
            } @empty {
              <tr>
                <td colspan="5">No requests yet.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>

    @if (chosen(); as r) {
      <section class="panel">
        <h3>{{ r.title }}, for {{ name(r.client_id) }}</h3>
        <p>Delivery needed by {{ r.required_by }}. Prices in {{ r.currency }}.</p>
        @if (r.delivery_terms) {
          <p>Delivery terms: {{ r.delivery_terms }}</p>
        }
        @for (q of r.requirements; track $index) {
          <p>{{ requirement(q) }}</p>
        }
        <form (submit)="quote($event, r)">
          @for (l of r.lines; track l.line_no) {
            <label [for]="'price' + l.line_no">
              {{ l.quantity | number: '1.0-3' }} {{ l.unit }} {{ l.item }}: price per {{ l.unit }}
            </label>
            <input
              [id]="'price' + l.line_no"
              [name]="'price:' + l.line_no"
              type="number"
              min="0.01"
              step="0.01"
              required
              [value]="price(r, l.line_no)"
              [disabled]="r.status !== 'OPEN'"
            />
          }
          @if (r.status === 'OPEN') {
            <div class="fields">
              <div>
                <label for="lead_days">Delivery time in days</label>
                <input
                  id="lead_days"
                  name="lead_days"
                  type="number"
                  min="0"
                  max="365"
                  required
                  [value]="r.quotation?.lead_days ?? ''"
                />
              </div>
              <div>
                <label for="warranty_months">Warranty in months</label>
                <input
                  id="warranty_months"
                  name="warranty_months"
                  type="number"
                  min="0"
                  max="120"
                  required
                  [value]="r.quotation?.warranty_months ?? ''"
                />
              </div>
              <div>
                <label for="valid_until">Quote valid until</label>
                <input
                  id="valid_until"
                  name="valid_until"
                  type="date"
                  required
                  [value]="r.quotation?.valid_until ?? ''"
                />
              </div>
            </div>
            <div class="actions">
              <button class="main" [disabled]="busy()">
                {{ r.quotation ? 'Send revised quote' : 'Send quote' }}
              </button>
            </div>
          } @else {
            <p class="hint">This request is closed.</p>
          }
        </form>
      </section>
    }

    <section class="panel">
      <h3>Purchase orders</h3>
      <div class="scroll">
        <table>
          <tbody>
            @for (o of orders(); track o.client_id + o.po_id) {
              <tr>
                <td>
                  {{ o.po_id }}<br /><small>{{ name(o.client_id) }}, {{ o.vessel_name }}</small>
                </td>
                <td>
                  @for (l of o.lines; track l.line_no) {
                    {{ l.quantity | number: '1.0-3' }} {{ l.unit }} {{ l.item }}<br />
                  }
                </td>
                <td class="number">{{ o.total | number: '1.2-2' }} {{ o.currency }}</td>
                <td><app-status [value]="o.status" /></td>
                <td>
                  @if (o.status === 'ISSUED') {
                    <button class="main" type="button" [disabled]="busy()" (click)="accept(o)">
                      Acknowledge
                    </button>
                  }
                </td>
              </tr>
            } @empty {
              <tr>
                <td>No orders yet.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
  `,
})
export class Portal extends Screen {
  protected readonly requirement = requirementText;
  protected readonly clientId = signal('');
  protected readonly chosenKey = signal('');
  private readonly filter = computed(() =>
    this.clientId() ? `?client_id=${this.clientId()}` : '',
  );
  protected readonly clients = this.live<Client[]>(() => '/portal/clients');
  protected readonly rfqs = this.live<PortalRfq[]>(() => `/portal/rfqs${this.filter()}`);
  protected readonly orders = this.live<PortalOrder[]>(() => `/portal/orders${this.filter()}`);
  protected readonly chosen = computed(() =>
    this.rfqs()?.find((r) => this.key(r) === this.chosenKey()),
  );

  protected key(r: PortalRfq): string {
    return `${r.client_id}/${r.rfq_id}`;
  }

  protected name(clientId: string): string {
    return this.clients()?.find((c) => c.id === clientId)?.name ?? clientId;
  }

  protected price(r: PortalRfq, line: number): string {
    return r.quotation?.lines.find((l) => l.line_no === line)?.unit_price ?? '';
  }

  protected quote(event: Event, r: PortalRfq): void {
    const v = this.read(event);
    const body = {
      lines: r.lines.map((l) => ({ line_no: l.line_no, unit_price: v[`price:${l.line_no}`] })),
      lead_days: Number(v['lead_days']),
      warranty_months: Number(v['warranty_months']),
      valid_until: v['valid_until'],
    };
    this.act('POST', `/portal/rfqs/${this.key(r)}/quotation`, body, 'Your quote was sent.');
  }

  protected accept(o: PortalOrder): void {
    const path = `/portal/orders/${o.client_id}/${o.po_id}/acknowledge`;
    this.act('POST', path, null, `${o.po_id} was acknowledged.`);
  }
}
