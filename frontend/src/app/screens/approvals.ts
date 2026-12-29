import { Component, computed, signal } from '@angular/core';
import { JcdsRequest, JcdsSupplier } from '../models';
import { Messages, Screen, Status, words } from '../screen';

@Component({
  selector: 'app-approvals',
  imports: [Messages, Status],
  template: `
    <h2>Supplier approval</h2>
    <p class="hint">
      One person verifies the documents and another approves. Nobody decides their own request.
    </p>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    <section class="panel">
      <h3>Requests</h3>
      <label class="check">
        <input type="checkbox" #all [checked]="showAll()" (change)="showAll.set(all.checked)" />
        Include decided requests
      </label>
      @if (requests()) {
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Company</th>
                <th>Client</th>
                <th>Type</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              @for (r of shown(); track r.request_id) {
                <tr [class.chosen]="r.request_id === chosenId()">
                  <td>
                    <button type="button" class="link" (click)="chosenId.set(r.request_id)">
                      {{ r.legal_name }}
                    </button>
                    <br /><small>{{ r.request_id }}</small>
                  </td>
                  <td>{{ r.client_id }}</td>
                  <td>{{ text(r.type) }}</td>
                  <td><app-status [value]="r.status" /></td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="4">No requests are waiting.</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      } @else {
        <p>Loading…</p>
      }
    </section>

    @if (chosen(); as r) {
      <section class="panel" aria-live="polite">
        <h3>{{ r.legal_name }}</h3>
        <div class="columns">
          <div>
            <dl class="facts">
              @for (f of facts(); track f[0]) {
                <dt>{{ text(f[0]) }}</dt>
                <dd>{{ f[1] }}</dd>
              }
              <dt>Requested by</dt>
              <dd>{{ r.created_by }}</dd>
              @if (r.supplier_state) {
                <dt>Supplier status</dt>
                <dd><app-status [value]="r.supplier_state" /></dd>
              }
            </dl>
          </div>
          <div>
            @if (r.matched_supplier_id) {
              <p class="message bad">
                Same tax or registration number as {{ r.matched_supplier_id }}. Approving links this
                client to that supplier and creates no new one.
              </p>
            }
            @for (s of r.similar_suppliers; track s.supplier_id) {
              <p>
                Similar name: {{ s.legal_name }} ({{ s.supplier_id }}), {{ s.similarity }}% alike.
              </p>
            }
            <ul>
              @for (h of r.history; track $index) {
                <li>{{ text(h.status) }} by {{ h.by }}{{ h.note ? ': ' + h.note : '' }}</li>
              }
            </ul>
          </div>
        </div>
        @if (action(); as a) {
          <label for="reason">Reason (needed to return or reject)</label>
          <input id="reason" #reason maxlength="500" />
          <div class="actions">
            <button
              class="main"
              type="button"
              [disabled]="busy()"
              (click)="decide(r, a, reason.value)"
            >
              {{ a === 'VERIFY' ? 'Verify' : 'Approve' }}
            </button>
            <button type="button" [disabled]="busy()" (click)="decide(r, 'RETURN', reason.value)">
              Return for correction
            </button>
            <button type="button" [disabled]="busy()" (click)="decide(r, 'REJECT', reason.value)">
              Reject
            </button>
          </div>
        }
      </section>
    }

    <section class="panel">
      <h3>All suppliers</h3>
      @if (has('jcds_approver')) {
        <label for="why">Reason for blacklisting or reinstating</label>
        <input id="why" #whyInput maxlength="200" (input)="why.set(whyInput.value)" />
      }
      <div class="scroll">
        <table>
          <tbody>
            @for (s of suppliers(); track s.supplier_id) {
              <tr>
                <td>
                  {{ s.legal_name }}<br /><small>{{ s.supplier_id }}</small>
                </td>
                <td>{{ s.certificate_expiry ?? 'No certificate' }}</td>
                <td><app-status [value]="s.state" /></td>
                <td>
                  @if (has('jcds_approver') && ['APPROVED', 'EXPIRED'].includes(s.state)) {
                    <button type="button" [disabled]="busy()" (click)="block(s, true, why())">
                      Blacklist
                    </button>
                  } @else if (has('jcds_approver') && s.state === 'BLACKLISTED') {
                    <button type="button" [disabled]="busy()" (click)="block(s, false, why())">
                      Reinstate
                    </button>
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
  `,
})
export class Approvals extends Screen {
  protected readonly requests = this.live<JcdsRequest[]>(() => '/jcds/registration-requests');
  protected readonly suppliers = this.live<JcdsSupplier[]>(() => '/jcds/suppliers');
  protected readonly showAll = signal(false);
  protected readonly chosenId = signal('');
  protected readonly why = signal('');
  protected readonly text = words;

  protected readonly shown = computed(() =>
    (this.requests() ?? []).filter(
      (r) => this.showAll() || ['SUBMITTED', 'VERIFIED'].includes(r.status),
    ),
  );
  protected readonly chosen = computed(() =>
    this.requests()?.find((r) => r.request_id === this.chosenId()),
  );
  protected readonly facts = computed(() => Object.entries(this.chosen()?.details ?? {}));
  protected readonly action = computed(() => {
    const status = this.chosen()?.status;
    if (status === 'SUBMITTED' && this.has('jcds_verifier')) return 'VERIFY';
    if (status === 'VERIFIED' && this.has('jcds_approver')) return 'APPROVE';
    return null;
  });

  protected decide(r: JcdsRequest, action: string, reason: string): void {
    const done = {
      VERIFY: 'verified',
      APPROVE: 'approved',
      RETURN: 'returned',
      REJECT: 'rejected',
    };
    this.act(
      'POST',
      `/jcds/registration-requests/${r.request_id}/decision`,
      { action, expected_version: r.version, reason },
      `${r.legal_name} was ${done[action as keyof typeof done]}.`,
    );
  }

  protected block(s: JcdsSupplier, block: boolean, reason: string): void {
    const path = `/jcds/suppliers/${s.supplier_id}/${block ? 'blacklist' : 'reinstate'}`;
    const done = `${s.legal_name} was ${block ? 'blacklisted' : 'reinstated'}.`;
    this.act('POST', path, { reason }, done);
  }
}
