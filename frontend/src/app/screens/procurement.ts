import { DecimalPipe } from '@angular/common';
import { Component, computed } from '@angular/core';
import { Order, Purchase, Rfq } from '../models';
import { Messages, Screen, Status } from '../screen';

@Component({
  selector: 'app-procurement',
  imports: [DecimalPipe, Messages, Status],
  template: `
    <h2>Procurement</h2>
    <app-messages [error]="loadError()" />
    <dl class="figures">
      @for (f of figures(); track f.label) {
        <div>
          <dt>{{ f.label }}</dt>
          <dd>{{ f.value }}</dd>
        </div>
      }
    </dl>
    <section class="panel">
      <h3>Recent orders</h3>
      <div class="scroll">
        <table>
          <tbody>
            @for (o of recent(); track o.po_id) {
              <tr>
                <td>{{ o.po_id }}</td>
                <td>{{ o.legal_name }}</td>
                <td>{{ o.vessel_id }}</td>
                <td class="number">{{ o.total | number: '1.2-2' }} {{ o.currency }}</td>
                <td><app-status [value]="o.status" /></td>
              </tr>
            } @empty {
              <tr>
                <td>No orders yet. They start from an RFQ.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
    <section class="panel">
      <h3>Earlier purchases</h3>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Date</th>
              <th>Item</th>
              <th>Supplier</th>
              <th>Vessel</th>
              <th class="number">Quantity</th>
              <th class="number">Unit price</th>
            </tr>
          </thead>
          <tbody>
            @for (p of purchases(); track p.transaction_id) {
              <tr>
                <td>{{ p.order_date }}</td>
                <td>{{ p.item }}</td>
                <td>{{ p.supplier_id }}</td>
                <td>{{ p.vessel_id }}</td>
                <td class="number">{{ p.quantity }}</td>
                <td class="number">{{ p.unit_price | number: '1.2-2' }} {{ p.currency }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
  `,
})
export class Procurement extends Screen {
  private readonly rfqs = this.live<Rfq[]>(() => '/rfqs');
  private readonly orders = this.live<Order[]>(() => '/purchase-orders');
  protected readonly purchases = this.live<Purchase[]>(() => '/purchase-transactions?limit=10');
  protected readonly recent = computed(() => (this.orders() ?? []).slice(0, 8));

  protected readonly figures = computed(() => {
    const open = (this.rfqs() ?? []).filter((r) => r.status === 'OPEN');
    const count = (status: string) =>
      (this.orders() ?? []).filter((o) => o.status === status).length;
    return [
      { label: 'Open RFQs', value: open.length },
      { label: 'Ready to compare', value: open.filter((r) => r.quoted > 0).length },
      { label: 'Awaiting approval', value: count('PENDING_APPROVAL') },
      { label: 'With suppliers', value: count('ISSUED') },
      { label: 'Acknowledged', value: count('ACKNOWLEDGED') },
    ];
  });
}
