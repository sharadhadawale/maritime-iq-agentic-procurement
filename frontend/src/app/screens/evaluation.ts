import { DatePipe } from '@angular/common';
import { Component, computed, signal } from '@angular/core';
import { ComparisonTable, origin, passed } from '../comparison';
import {
  Comparison,
  EligibilityReport,
  Evaluation,
  Rfq,
  ScoringPolicy,
  Supplier,
  Vessel,
} from '../models';
import { Messages, Screen, Status, words } from '../screen';

const COMPONENTS = ['technical', 'price', 'delivery', 'history', 'compliance'];

@Component({
  selector: 'app-evaluation',
  imports: [ComparisonTable, DatePipe, Messages, Status],
  template: `
    <h2>Supplier evaluation</h2>
    <p class="hint">
      Mandatory checks come first. A supplier that fails one gets no score, whatever its price.
    </p>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    <label for="rfq">RFQ</label>
    <select id="rfq" #rfq (change)="rfqId.set(rfq.value)">
      <option value="">Choose an RFQ</option>
      @for (r of rfqs(); track r.rfq_id) {
        <option [value]="r.rfq_id">{{ r.title }} ({{ r.rfq_id }})</option>
      }
    </select>

    @if (comparison(); as c) {
      <section class="panel">
        <h3>Technical quotation comparison</h3>
        <app-comparison [table]="c" />
      </section>

      <section class="panel">
        <h3>Scores</h3>
        @if (has('buyer')) {
          <div class="actions">
            <button type="button" class="main" [disabled]="busy()" (click)="calculate()">
              Calculate scores
            </button>
          </div>
        }
        @if (latest(); as e) {
          <p>
            Calculated {{ e.created_at | date: 'd MMM y, HH:mm' }} by {{ e.created_by }} with policy
            {{ e.policy_version }}.
          </p>
          <div class="scroll">
            <table>
              <thead>
                <tr>
                  <th>Rank</th>
                  <th>Supplier</th>
                  @for (k of components; track k) {
                    <th class="number">
                      {{ text(k) }}<br /><small>{{ policy()?.weights?.[k] }}%</small>
                    </th>
                  }
                  <th class="number">Total</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                @for (s of e.suppliers; track s.supplier_id) {
                  <tr [class.chosen]="s.supplier_id === scoredId()">
                    <td>{{ s.rank ?? '' }}</td>
                    <td>
                      <button type="button" class="link" (click)="scoredId.set(s.supplier_id)">
                        {{ s.legal_name }}
                      </button>
                      <br /><small>{{ s.supplier_id }}</small>
                    </td>
                    @for (k of components; track k) {
                      <td class="number">{{ score(s, k) }}</td>
                    }
                    <td class="number">
                      <strong>{{ s.total ?? 'None' }}</strong>
                    </td>
                    <td><app-status [value]="s.status" /></td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          <p class="hint">
            Each part is 0 to 100. "No data" is never replaced by a guess, and then there is no
            total.
          </p>
          @if (scored(); as s) {
            <h4>{{ s.legal_name }}</h4>
            <ul>
              @for (k of s.components; track k.component) {
                <li>
                  <strong>{{ text(k.component) }}</strong> ({{ text(k.basis) }}):
                  {{ k.explanation }}
                  @if (k.points) {
                    {{ k.points }} of {{ k.weight }} points.
                  }
                  <small>{{ origin(k.sources) }}</small>
                </li>
              } @empty {
                @for (k of problems(s.eligibility); track k.check) {
                  <li>
                    <strong>{{ text(k.check) }}</strong>: {{ k.detail }}
                  </li>
                }
              }
            </ul>
          }
        } @else {
          <p>No scores have been calculated for this RFQ.</p>
        }
      </section>
    }

    <section class="panel">
      <h3>Eligibility report</h3>
      <div class="fields">
        <div>
          <label for="supplier">Supplier</label>
          <select id="supplier" #supplier (change)="supplierId.set(supplier.value)">
            <option value="">Choose a supplier</option>
            @for (s of suppliers(); track s.supplier_id) {
              <option [value]="s.supplier_id">{{ s.legal_name }} ({{ s.supplier_id }})</option>
            }
          </select>
        </div>
        <div>
          <label for="vessel">Vessel (optional)</label>
          <select id="vessel" #vessel (change)="vesselId.set(vessel.value)">
            <option value="">Any</option>
            @for (v of vessels(); track v.vessel_id) {
              <option [value]="v.vessel_id">{{ v.name }}</option>
            }
          </select>
        </div>
      </div>
      @if (report(); as r) {
        <p><app-status [value]="r.status" /> {{ r.legal_name }}, checked {{ r.checked_on }}.</p>
        <div class="scroll">
          <table>
            <tbody>
              @for (k of r.checks; track k.check) {
                <tr>
                  <td>{{ text(k.check) }}</td>
                  <td><app-status [value]="passed(k.passed)" /></td>
                  <td>{{ k.detail }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
    </section>
  `,
})
export class Evaluations extends Screen {
  protected readonly rfqs = this.live<Rfq[]>(() => '/rfqs');
  protected readonly suppliers = this.live<Supplier[]>(() => '/suppliers');
  protected readonly vessels = this.live<Vessel[]>(() => '/vessels');
  protected readonly policy = this.live<ScoringPolicy>(() => '/scoring-policy');
  protected readonly rfqId = signal('');
  protected readonly supplierId = signal('');
  protected readonly vesselId = signal('');
  protected readonly scoredId = signal('');
  protected readonly components = COMPONENTS;
  protected readonly text = words;
  protected readonly origin = origin;
  protected readonly passed = passed;

  private readonly forRfq = (end: string) => () =>
    this.rfqId() ? `/rfqs/${this.rfqId()}/${end}` : null;
  protected readonly comparison = this.live<Comparison>(this.forRfq('comparison'));
  protected readonly evaluations = this.live<Evaluation[]>(this.forRfq('evaluations'));
  protected readonly report = this.live<EligibilityReport>(() => {
    const vessel = this.vesselId() ? `?vessel_id=${this.vesselId()}` : '';
    return this.supplierId() ? `/suppliers/${this.supplierId()}/eligibility-report${vessel}` : null;
  });
  protected readonly latest = computed(() => this.evaluations()?.[0]);
  protected readonly scored = computed(() =>
    this.latest()?.suppliers.find((s) => s.supplier_id === this.scoredId()),
  );

  protected score(s: Evaluation['suppliers'][number], component: string): string {
    const part = s.components.find((c) => c.component === component);
    return part ? (part.score ?? 'No data') : '';
  }

  protected problems(report: EligibilityReport) {
    return report.checks.filter((c) => !c.passed);
  }

  protected calculate(): void {
    this.act('POST', `/rfqs/${this.rfqId()}/evaluations`, {}, 'Scores calculated and saved.');
  }
}
