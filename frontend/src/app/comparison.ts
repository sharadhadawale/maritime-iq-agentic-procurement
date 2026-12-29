import { DecimalPipe } from '@angular/common';
import { Component, computed, input } from '@angular/core';
import { Comparison, Source } from './models';
import { Status } from './screen';

export function origin(sources: Source[]): string {
  return sources.map((s) => (s.page ? `${s.id}, page ${s.page}` : s.id)).join('; ');
}

export function passed(value: boolean | null): string {
  return value === null ? 'NOT_PROVEN' : value ? 'PASSED' : 'FAILED';
}

/** Quotations side by side, with the document and page behind each value. */
@Component({
  selector: 'app-comparison',
  imports: [DecimalPipe, Status],
  template: `
    <p>
      Prices in {{ table().currency }}. Delivery terms:
      {{ table().delivery_terms ?? 'not stated' }}. Delivery time and warranty are the supplier's
      promises and are not scored.
    </p>
    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th>Supplier</th>
            <th class="number">Total</th>
            <th>Terms</th>
            <th class="number">Promised delivery</th>
            <th class="number">Warranty</th>
            @for (n of needs(); track n) {
              <th>{{ n }}</th>
            }
            <th>Source</th>
          </tr>
        </thead>
        <tbody>
          @for (o of table().offers; track o.supplier_id) {
            <tr>
              <td>
                {{ o.legal_name }}<br /><small>{{ o.supplier_id }}</small>
              </td>
              <td class="number">
                @if (o.total) {
                  {{ o.total | number: '1.2-2' }} {{ o.currency }}
                }
                @if (!o.comparable) {
                  <br /><small>{{ o.price_note }}</small>
                }
              </td>
              <td>{{ o.delivery_terms }}</td>
              <td class="number">{{ amount(o.promised.delivery_days, 'days') }}</td>
              <td class="number">{{ amount(o.promised.warranty_months, 'months') }}</td>
              @for (r of o.requirements; track $index) {
                <td>
                  {{ r.offered ?? 'Not stated' }}<br /><app-status [value]="passed(r.met)" />
                  <br /><small>{{ r.source ? origin([r.source]) : '' }}</small>
                </td>
              }
              <td>
                <small>{{ origin(o.sources) }}</small>
              </td>
            </tr>
          }
        </tbody>
      </table>
    </div>
  `,
})
export class ComparisonTable {
  readonly table = input.required<Comparison>();
  protected readonly origin = origin;
  protected readonly passed = passed;
  protected readonly needs = computed(
    () =>
      this.table().offers[0]?.requirements.map((r) => {
        const strength = r.mandatory ? 'mandatory' : 'desirable';
        return `${r.name}, ${r.wanted} (${strength})`;
      }) ?? [],
  );

  protected amount(n: number | null, unit: string): string {
    return n === null ? '' : `${n} ${unit}`;
  }
}
