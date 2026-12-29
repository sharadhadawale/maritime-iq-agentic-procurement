import { DatePipe } from '@angular/common';
import { Component, computed } from '@angular/core';
import { Card, Delivery, Supplier, Vessel } from '../models';
import { Messages, Screen, Status } from '../screen';

@Component({
  selector: 'app-assignments',
  imports: [DatePipe, Messages, Status],
  template: `
    <h2>Suppliers and vessels</h2>
    <p class="hint">
      The vessel connection is simulated. Switch a vessel offline to see deliveries wait.
    </p>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    <section class="panel">
      <h3>Vessels</h3>
      <table>
        <tbody>
          @for (v of vessels(); track v.vessel_id) {
            <tr>
              <td>
                {{ v.name }}<br /><small>{{ v.vessel_id }}</small>
              </td>
              <td>
                <label [for]="'sails-' + v.vessel_id">Next planned departure</label>
                <input
                  type="date"
                  #sails
                  [id]="'sails-' + v.vessel_id"
                  [value]="v.next_departure ?? ''"
                  [disabled]="busy()"
                  (change)="plan(v, sails.value)"
                />
              </td>
              <td><app-status [value]="v.online ? 'ONLINE' : 'OFFLINE'" /></td>
              <td>
                <button type="button" [disabled]="busy()" (click)="connect(v)">
                  Take {{ v.online ? 'offline' : 'online' }}
                </button>
              </td>
            </tr>
          }
        </tbody>
      </table>
    </section>

    <section class="panel">
      <h3>Assignments</h3>
      <p class="hint">Only suppliers with a Contact Card can be assigned.</p>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Supplier</th>
              @for (v of vessels(); track v.vessel_id) {
                <th>{{ v.name }}</th>
              }
            </tr>
          </thead>
          <tbody>
            @for (s of withCard(); track s.supplier_id) {
              <tr>
                <td>{{ s.legal_name }}</td>
                @for (v of vessels(); track v.vessel_id) {
                  <td>
                    <button
                      type="button"
                      [attr.aria-pressed]="s.vessel_ids.includes(v.vessel_id)"
                      [attr.aria-label]="s.legal_name + ' on ' + v.name"
                      [disabled]="busy() || s.state !== 'APPROVED'"
                      (click)="toggle(s, v)"
                    >
                      {{ s.vessel_ids.includes(v.vessel_id) ? 'Assigned' : 'Assign' }}
                    </button>
                  </td>
                }
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h3>Deliveries to vessels</h3>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Vessel</th>
              <th>Supplier</th>
              <th>Status</th>
              <th class="number">Tries</th>
              <th>Next try or delivered</th>
            </tr>
          </thead>
          <tbody>
            @for (d of deliveries(); track d.vessel_id + d.supplier_id) {
              <tr>
                <td>{{ d.vessel_id }}</td>
                <td>{{ d.supplier_id }}</td>
                <td><app-status [value]="d.status" /></td>
                <td class="number">{{ d.attempts }}</td>
                <td>{{ d.next_attempt_at ?? d.delivered_at | date: 'medium' }}</td>
              </tr>
            } @empty {
              <tr>
                <td colspan="5">Nothing has been sent yet.</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
  `,
})
export class Assignments extends Screen {
  protected readonly suppliers = this.live<Supplier[]>(() => '/suppliers');
  protected readonly vessels = this.live<Vessel[]>(() => '/vessels');
  protected readonly deliveries = this.live<Delivery[]>(() => '/vessel-deliveries');
  protected readonly withCard = computed(() =>
    (this.suppliers() ?? []).filter((s) => s.has_contact_card),
  );

  protected plan(v: Vessel, date: string): void {
    const done = `${v.name} ${date ? `departs on ${date}` : 'has no planned departure'}.`;
    const path = `/vessels/${v.vessel_id}/departure`;
    this.act('PUT', path, { next_departure: date || null }, done);
  }

  protected connect(v: Vessel): void {
    const path = `/vessels/${v.vessel_id}/connectivity`;
    const done = `${v.name} is ${v.online ? 'offline' : 'online'}.`;
    this.act('POST', path, { online: !v.online }, done);
  }

  protected toggle(s: Supplier, v: Vessel): void {
    const path = `/suppliers/${s.supplier_id}/contact-card`;
    this.act<Card>('GET', path, undefined, '', (card) => {
      const assigned = card.vessel_ids.includes(v.vessel_id);
      const vessel_ids = assigned
        ? card.vessel_ids.filter((id) => id !== v.vessel_id)
        : [...card.vessel_ids, v.vessel_id];
      const body = { expected_version: card.version, contact: card.contact, vessel_ids };
      const done = `${s.legal_name} ${assigned ? 'no longer serves' : 'now serves'} ${v.name}.`;
      this.act('PUT', path, body, done);
    });
  }
}
