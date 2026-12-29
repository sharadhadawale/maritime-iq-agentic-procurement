import { DatePipe } from '@angular/common';
import { Component, computed, signal } from '@angular/core';
import { Reconciliation, SyncEvent } from '../models';
import { Messages, Screen, Status, words } from '../screen';

@Component({
  selector: 'app-sync',
  imports: [DatePipe, Messages, Status],
  template: `
    <h2>Synchronisation</h2>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    <section class="panel">
      <h3>Contact Cards in each system</h3>
      <p class="hint">Compares version numbers. Each system should hold the card's version.</p>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Supplier</th>
              <th class="number">Card</th>
              <th class="number">Procurement</th>
              <th class="number">Accounting</th>
              <th class="number">Vessel plan</th>
              <th class="number">Vessels waiting</th>
              <th>Result</th>
            </tr>
          </thead>
          <tbody>
            @for (r of rows(); track r.supplier_id) {
              <tr>
                <td>{{ r.supplier_id }}</td>
                <td class="number">{{ r.card_version ?? 'None' }}</td>
                <td class="number">{{ r.procurement_version ?? 'None' }}</td>
                <td class="number">{{ r.accounting_version ?? 'None' }}</td>
                <td class="number">{{ r.vessel_plan_version ?? 'None' }}</td>
                <td class="number">{{ r.vessels_waiting }}</td>
                <td><app-status [value]="r.result" /></td>
              </tr>
            }
          </tbody>
        </table>
      </div>
      @if (has('client_staff')) {
        <div class="actions">
          <button type="button" [disabled]="busy() || !behind()" (click)="repair()">
            Send missing versions again
          </button>
        </div>
      }
    </section>

    <section class="panel">
      <h3>Events</h3>
      <label for="status">Status</label>
      <select id="status" #pick (change)="status.set(pick.value)">
        <option value="">All</option>
        @for (s of statuses; track s) {
          <option [value]="s">{{ text(s) }}</option>
        }
      </select>
      @if (events(); as list) {
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Time</th>
                <th>Event</th>
                <th>Record</th>
                <th>Status</th>
                <th class="number">Tries</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              @for (e of list; track e.event_id) {
                <tr>
                  <td>{{ e.occurred_at | date: 'medium' }}</td>
                  <td>
                    {{ e.event_type }}<br /><small>Trace {{ e.correlation_id }}</small>
                  </td>
                  <td>{{ e.aggregate_id }}, version {{ e.aggregate_version }}</td>
                  <td>
                    <app-status [value]="e.status" />
                    @if (e.error) {
                      <br /><small>{{ e.error }}</small>
                    }
                  </td>
                  <td class="number">{{ e.attempts }}</td>
                  <td>
                    @if (e.status === 'FAILED' && has('client_staff')) {
                      <button type="button" [disabled]="busy()" (click)="replay(e)">Replay</button>
                    }
                  </td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="6">No events with this status.</td>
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
export class Sync extends Screen {
  protected readonly statuses = ['PENDING', 'PUBLISHED', 'RETRYING', 'PROCESSED', 'FAILED'];
  protected readonly status = signal('');
  protected readonly rows = this.live<Reconciliation[]>(() => '/sync/reconciliation');
  protected readonly events = this.live<SyncEvent[]>(() =>
    this.status() ? `/sync/events?status=${this.status()}` : '/sync/events',
  );
  protected readonly behind = computed(() => this.rows()?.some((r) => r.result === 'BEHIND'));
  protected readonly text = words;

  protected repair(): void {
    this.act('POST', '/sync/reconciliation', null, 'The missing versions are being sent again.');
  }

  protected replay(e: SyncEvent): void {
    const path = `/sync/events/${e.source}/${e.event_id}/replay`;
    this.act('POST', path, null, 'The event will be processed again.');
  }
}
