import { DatePipe } from '@angular/common';
import { Component } from '@angular/core';
import { Account, AuditEntry } from '../models';
import { Messages, Screen, Status, words } from '../screen';

@Component({
  selector: 'app-accounting',
  imports: [DatePipe, Messages, Status],
  template: `
    <h2>Accounting</h2>
    <p class="hint">
      An account becomes a payment destination only after a second finance user verifies it. No
      payments are made in this system.
    </p>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />
    <section class="panel">
      <h3>Supplier bank accounts</h3>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Supplier</th>
              <th>Bank</th>
              <th>Account</th>
              <th>Status</th>
              <th>Entered by</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            @for (a of accounts(); track a.account_id) {
              <tr>
                <td>
                  {{ a.legal_name }}<br /><small>{{ a.supplier_id }}</small>
                </td>
                <td>{{ a.bank_code }}</td>
                <td>{{ a.account_reference }} {{ a.currency }}</td>
                <td>
                  <app-status [value]="a.status" />
                  @if (a.approved_for_payment) {
                    <br /><small>Approved for payment</small>
                  }
                </td>
                <td>{{ a.entered_by }}</td>
                <td>
                  @if (a.status === 'PENDING') {
                    @if (a.entered_by === api.session()?.me?.user_id) {
                      <small>Someone else must verify this</small>
                    } @else {
                      <div class="actions">
                        <button
                          class="main"
                          type="button"
                          [disabled]="busy()"
                          (click)="decide(a, 'VERIFY')"
                        >
                          Verify
                        </button>
                        <button type="button" [disabled]="busy()" (click)="decide(a, 'REJECT')">
                          Reject
                        </button>
                      </div>
                    }
                  }
                </td>
              </tr>
            } @empty {
              <tr>
                <td colspan="6">No bank accounts yet.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
    <section class="panel">
      <h3>Audit history</h3>
      <div class="scroll">
        <table>
          <tbody>
            @for (e of audit(); track $index) {
              <tr>
                <td>{{ e.at | date: 'medium' }}</td>
                <td>{{ text(e.action) }}</td>
                <td>{{ e.entity }}</td>
                <td>{{ e.actor }}</td>
              </tr>
            } @empty {
              <tr>
                <td>Nothing recorded yet.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
  `,
})
export class Accounting extends Screen {
  protected readonly accounts = this.live<Account[]>(() => '/accounting/accounts');
  protected readonly audit = this.live<AuditEntry[]>(() => '/accounting/audit');
  protected readonly text = words;

  protected decide(a: Account, decision: string): void {
    const path = `/accounting/accounts/${a.account_id}/decision`;
    const done = `The account was ${decision === 'VERIFY' ? 'verified' : 'rejected'}.`;
    this.act('POST', path, { decision }, done);
  }
}
