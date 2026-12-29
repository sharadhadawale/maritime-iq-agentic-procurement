import { DatePipe, DecimalPipe } from '@angular/common';
import { Component, signal } from '@angular/core';
import { Order } from '../models';
import { Messages, Screen, Status } from '../screen';

@Component({
  selector: 'app-orders',
  imports: [DatePipe, DecimalPipe, Messages, Status],
  template: `
    <h2>Purchase orders</h2>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />
    <section class="panel">
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Order</th>
              <th>Supplier</th>
              <th>Vessel</th>
              <th class="number">Total</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            @for (o of orders(); track o.po_id) {
              <tr [class.chosen]="o.po_id === chosenId()">
                <td>
                  <button type="button" class="link" (click)="chosenId.set(o.po_id)">
                    {{ o.po_id }}
                  </button>
                </td>
                <td>{{ o.legal_name }}</td>
                <td>{{ o.vessel_id }}</td>
                <td class="number">{{ o.total | number: '1.2-2' }} {{ o.currency }}</td>
                <td><app-status [value]="o.status" /></td>
              </tr>
            } @empty {
              <tr>
                <td colspan="5">No orders yet. Create one from an RFQ's quotations.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>

    @if (order(); as o) {
      <section class="panel">
        <h3>{{ o.po_id }}, from {{ o.rfq_id }}</h3>
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Item</th>
                <th class="number">Quantity</th>
                <th class="number">Unit price</th>
                <th class="number">Total</th>
              </tr>
            </thead>
            <tbody>
              @for (l of o.lines; track l.line_no) {
                <tr>
                  <td>{{ l.item }}</td>
                  <td class="number">{{ l.quantity | number: '1.0-3' }} {{ l.unit }}</td>
                  <td class="number">{{ l.unit_price | number: '1.2-2' }}</td>
                  <td class="number">{{ l.line_total | number: '1.2-2' }} {{ o.currency }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p>
          Created by {{ o.created_by }}.
          @if (o.decided_by) {
            Decided by {{ o.decided_by }}.
          }
          @if (o.acknowledged_by) {
            Acknowledged by {{ o.acknowledged_by }} on {{ o.acknowledged_at | date: 'medium' }}.
          }
        </p>
        @if (o.status === 'PENDING_APPROVAL') {
          @if (has('po_approver')) {
            <div class="actions">
              <button class="main" type="button" [disabled]="busy()" (click)="decide(o, 'APPROVE')">
                Approve and send
              </button>
              <button type="button" [disabled]="busy()" (click)="decide(o, 'REJECT')">
                Reject
              </button>
            </div>
          } @else {
            <p class="hint">An authorised approver must approve this order.</p>
          }
        }
      </section>
    }
  `,
})
export class Orders extends Screen {
  protected readonly orders = this.live<Order[]>(() => '/purchase-orders');
  protected readonly chosenId = signal('');
  protected readonly order = this.live<Order>(() =>
    this.chosenId() ? `/purchase-orders/${this.chosenId()}` : null,
  );

  protected decide(o: Order, decision: string): void {
    const path = `/purchase-orders/${o.po_id}/decision`;
    const done =
      decision === 'APPROVE' ? 'Approved and sent to the supplier.' : 'Rejected. The RFQ is open.';
    this.act('POST', path, { decision }, done);
  }
}
