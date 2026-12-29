import { Component, computed, signal } from '@angular/core';
import { DuplicateCheck, DuplicatePair } from '../models';
import { Messages, Screen, Status } from '../screen';

@Component({
  selector: 'app-duplicates',
  imports: [Messages, Status],
  template: `
    <h2>Duplicate suppliers</h2>
    <p class="hint">
      A similar name is only a question. A verifier answers it, and profiles are never merged.
    </p>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    <section class="panel">
      <h3>Pairs to compare</h3>
      <label class="check">
        <input type="checkbox" #all [checked]="showAll()" (change)="showAll.set(all.checked)" />
        Include answered pairs
      </label>
      @for (p of shown(); track p.pair_id) {
        <article class="pair">
          <p>
            <app-status [value]="p.classification" /> <app-status [value]="p.status" />
            {{ p.reasons.join('. ') }}.
          </p>
          <div class="scroll">
            <table>
              <thead>
                <tr>
                  <th>Supplier</th>
                  <th>Country</th>
                  <th>Category</th>
                  <th>Registration number</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                @for (s of p.suppliers; track s.supplier_id) {
                  <tr>
                    <td>
                      {{ s.legal_name }}<br /><small>{{ s.supplier_id }}</small>
                    </td>
                    <td>{{ s.country ?? 'Not known' }}</td>
                    <td>{{ s.category ?? 'Not known' }}</td>
                    <td>{{ s.registration_number ?? 'Not known' }}</td>
                    <td><app-status [value]="s.status" /></td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          @if (p.decided_by) {
            <p>Answered by {{ p.decided_by }}: {{ p.reason }}</p>
          }
          @if (has('jcds_verifier')) {
            <label [for]="'why' + p.pair_id">Reason</label>
            <input [id]="'why' + p.pair_id" #why maxlength="200" />
            <div class="actions">
              <button
                type="button"
                class="main"
                [disabled]="busy()"
                (click)="decide(p, 'DIFFERENT_COMPANIES', why.value)"
              >
                Different companies
              </button>
              <button
                type="button"
                [disabled]="busy()"
                (click)="decide(p, 'SAME_COMPANY', why.value)"
              >
                Same company
              </button>
            </div>
          }
        </article>
      } @empty {
        <p>{{ pairs() ? 'No pairs are waiting.' : 'Loading…' }}</p>
      }
      @if (has('jcds_verifier')) {
        <div class="actions">
          <button type="button" [disabled]="busy()" (click)="scan()">Compare all suppliers</button>
        </div>
      }
    </section>

    <section class="panel">
      <h3>Check a company</h3>
      <form (submit)="check($event)">
        <div class="fields">
          <div>
            <label for="legal_name">Company name</label>
            <input id="legal_name" name="legal_name" required minlength="2" maxlength="200" />
          </div>
          <div>
            <label for="country">Country (optional)</label>
            <input id="country" name="country" maxlength="100" />
          </div>
          <div>
            <label for="registration_number">Registration number (optional)</label>
            <input id="registration_number" name="registration_number" maxlength="40" />
          </div>
        </div>
        <div class="actions"><button [disabled]="busy()">Check</button></div>
      </form>
      @for (r of results(); track r.supplier_id) {
        <p>
          <app-status [value]="r.classification" /> {{ r.legal_name }} ({{ r.supplier_id }}).
          {{ r.reasons.join('. ') }}.
        </p>
      }
    </section>
  `,
})
export class Duplicates extends Screen {
  protected readonly pairs = this.live<DuplicatePair[]>(() => '/jcds/duplicates');
  protected readonly showAll = signal(false);
  protected readonly results = signal<DuplicateCheck[]>([]);
  protected readonly shown = computed(() =>
    (this.pairs() ?? []).filter((p) => this.showAll() || p.status === 'PENDING'),
  );

  protected decide(p: DuplicatePair, decision: string, reason: string): void {
    if (reason.trim().length < 2) {
      this.error.set('Give a reason.');
      return;
    }
    const body = { decision, expected_version: p.version, reason };
    this.act('POST', `/jcds/duplicates/${p.pair_id}/decision`, body, 'Your answer was saved.');
  }

  protected scan(): void {
    this.act('POST', '/jcds/duplicates/scan', {}, 'All suppliers were compared.');
  }

  protected check(event: Event): void {
    const v = this.read(event);
    const body = Object.fromEntries(Object.entries(v).filter(([, value]) => value));
    this.act<DuplicateCheck[]>('POST', '/jcds/duplicates/check', body, 'Checked.', (r) =>
      this.results.set(r),
    );
  }
}
