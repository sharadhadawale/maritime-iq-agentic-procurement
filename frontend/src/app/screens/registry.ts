import { Component, computed } from '@angular/core';
import { RegistrationRequest, Supplier } from '../models';
import { Messages, Screen, Status, words } from '../screen';

@Component({
  selector: 'app-registry',
  imports: [Messages, Status],
  template: `
    <h2>Company Registry</h2>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />
    <dl class="figures">
      @for (f of figures(); track f.label) {
        <div>
          <dt>{{ f.label }}</dt>
          <dd>{{ f.value }}</dd>
        </div>
      }
    </dl>

    <section class="panel">
      <h3>Suppliers</h3>
      @if (suppliers(); as list) {
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Supplier</th>
                <th>Category</th>
                <th>Certificate valid until</th>
                <th>Status</th>
                <th>Can receive orders</th>
              </tr>
            </thead>
            <tbody>
              @for (s of list; track s.supplier_id) {
                <tr>
                  <td>
                    {{ s.legal_name }}<br /><small>{{ s.supplier_id }}</small>
                  </td>
                  <td>{{ s.category }}</td>
                  <td>{{ s.certificate_expiry ?? 'Missing' }}</td>
                  <td><app-status [value]="s.state" /></td>
                  <td>
                    <app-status [value]="s.eligibility.eligible ? 'ELIGIBLE' : 'BLOCKED'" />
                    @if (s.eligibility.reasons.length) {
                      <br /><small>{{ reasons(s) }}</small>
                    }
                  </td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="5">No suppliers yet. Register one, or subscribe to one.</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      } @else {
        <p>Loading…</p>
      }
    </section>

    <section class="panel">
      <h3>Registration history</h3>
      @if (requests(); as list) {
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Request</th>
                <th>Company</th>
                <th>Type</th>
                <th>Status</th>
                <th>Last note</th>
              </tr>
            </thead>
            <tbody>
              @for (r of list; track r.request_id) {
                <tr>
                  <td>{{ r.request_id }}</td>
                  <td>{{ r.legal_name ?? 'Not entered' }}</td>
                  <td>{{ text(r.type) }}</td>
                  <td><app-status [value]="r.status" /></td>
                  <td>{{ r.history[r.history.length - 1].note ?? '' }}</td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="5">No requests yet.</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      } @else {
        <p>Loading…</p>
      }
    </section>
  `,
})
export class Registry extends Screen {
  protected readonly suppliers = this.live<Supplier[]>(() => '/suppliers');
  protected readonly requests = this.live<RegistrationRequest[]>(() => '/registration-requests');
  protected readonly text = words;

  protected readonly figures = computed(() => {
    const suppliers = this.suppliers() ?? [];
    const waiting = (this.requests() ?? []).filter((r) => r.status === 'SUBMITTED');
    return [
      { label: 'Suppliers', value: suppliers.length },
      {
        label: 'Can receive orders',
        value: suppliers.filter((s) => s.eligibility.eligible).length,
      },
      { label: 'Expired', value: suppliers.filter((s) => s.state === 'EXPIRED').length },
      { label: 'Blacklisted', value: suppliers.filter((s) => s.state === 'BLACKLISTED').length },
      { label: 'With JCDS', value: waiting.length },
    ];
  });

  protected reasons(s: Supplier): string {
    return s.eligibility.reasons.map(words).join(', ');
  }
}
