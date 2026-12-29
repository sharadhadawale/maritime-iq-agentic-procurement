import { DecimalPipe } from '@angular/common';
import { Component, computed, signal } from '@angular/core';
import { ComparisonTable, passed } from '../comparison';
import { Answer, Evidence, ReviewState, UsageReport } from '../models';
import { Messages, Screen, Status, words } from '../screen';

const EXAMPLES = [
  'Which approved supplier can supply a technically suitable marine water pump for the vessel Ocean Star before departure?',
  'What is the approval status of SUP-001?',
  'How often is the mechanical seal of the CWP-120 replaced?',
  'How reliable is Harbour Crest?',
];
const ROUTES: Record<string, string> = {
  DENIED: 'Refused by a fixed rule. No model was used.',
  LOOKUP: 'Read directly from the ERP records. No model was used.',
  CALCULATION: 'Calculated by fixed rules. No model was used.',
  DOCUMENTS: 'Found in accepted supplier documents.',
  AGENT: 'Combined from ERP records, fixed calculations and accepted documents.',
};

/** Asks one question. It shows where every statement comes from, and it changes nothing. */
@Component({
  selector: 'app-assistant',
  imports: [ComparisonTable, DecimalPipe, Messages, Status],
  template: `
    <h2>Procurement assistant</h2>
    <p class="hint">
      It reads and explains your own records and accepted documents. It cannot approve a supplier,
      change a score or create an order.
    </p>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    <form class="panel" (submit)="ask($event)">
      <label for="question">Your question</label>
      <textarea
        id="question"
        name="question"
        required
        minlength="3"
        maxlength="500"
        rows="2"
        #question
      ></textarea>
      <div class="actions">
        <button class="main" [disabled]="busy()">{{ busy() ? 'Working…' : 'Ask' }}</button>
      </div>
      <p class="hint">Examples:</p>
      <ul class="examples">
        @for (e of examples; track e) {
          <li>
            <button type="button" class="link" (click)="question.value = e">{{ e }}</button>
          </li>
        }
      </ul>
    </form>

    @if (answer(); as a) {
      <section class="panel" aria-live="polite">
        <h3>{{ a.question }}</h3>
        <p><app-status [value]="a.status" /> {{ how(a) }}</p>
        <p class="lead">{{ a.lead }}</p>
        @if (a.claims.length) {
          <ul class="claims">
            @for (c of a.claims; track $index) {
              <li>
                {{ c.text }}
                @for (s of c.citations; track $index) {
                  <button type="button" class="link" (click)="show(s.id, s.quote)">
                    [{{ label(a, s.id) }}]
                  </button>
                }
              </li>
            }
          </ul>
        }
        @if (a.missing.length) {
          <h4>Missing information</h4>
          <ul>
            @for (m of a.missing; track m) {
              <li>{{ m }}</li>
            }
          </ul>
        }
        @if (a.uncertainties.length) {
          <h4>Uncertain</h4>
          <ul>
            @for (u of a.uncertainties; track u) {
              <li>{{ u }}</li>
            }
          </ul>
        }
        @if (a.review.required) {
          <h4>Human review <app-status [value]="a.review.status" /></h4>
          <ul>
            @for (r of a.review.reasons; track r) {
              <li>{{ r }}</li>
            }
          </ul>
          @if (a.review.by) {
            <p>{{ text(a.review.status) }} by {{ a.review.by }}.</p>
          } @else if (has('buyer') || has('po_approver')) {
            <div class="actions">
              <button type="button" [disabled]="busy()" (click)="review(a, 'CONFIRM')">
                Confirm this answer
              </button>
              <button type="button" [disabled]="busy()" (click)="review(a, 'REJECT')">
                Reject this answer
              </button>
            </div>
            <p class="hint">This only records your opinion. It orders nothing.</p>
          }
        }
      </section>

      @if (a.recommendation; as r) {
        <section class="panel">
          <h3>Options for {{ r.vessel_name ?? r.vessel_id }}</h3>
          <p>
            {{ r.rfq_id }}. Needed by {{ r.needed_by }}, when {{ r.needed_by_reason }}. Fixed rules
            made these checks and scores before any model was asked.
          </p>
          <div class="scroll">
            <table>
              <thead>
                <tr>
                  <th>Supplier</th>
                  <th>Result</th>
                  <th class="number">Score</th>
                  <th class="number">Total</th>
                  <th>Arrives by</th>
                  <th>Checks</th>
                </tr>
              </thead>
              <tbody>
                @for (o of r.options; track o.supplier_id) {
                  <tr [class.chosen]="o.supplier_id === r.recommended_supplier_id">
                    <td>
                      <strong>{{ o.legal_name }}</strong><br /><small>{{ o.supplier_id }}</small>
                    </td>
                    <td><app-status [value]="o.status" /></td>
                    <td class="number">{{ o.score ?? 'None' }}</td>
                    <td class="number">
                      @if (o.total) {
                        {{ o.total | number: '1.2-2' }} {{ o.currency }}
                      }
                    </td>
                    <td class="date">{{ o.arrives_by ?? 'Not stated' }}</td>
                    <td>
                      @for (c of o.checks; track $index) {
                        <div>
                          <app-status [value]="passed(c.passed)" /> <small>{{ c.detail }}</small>
                        </div>
                      }
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        </section>
      }

      @if (a.scores; as s) {
        <section class="panel">
          <h3>Scores by fixed rules</h3>
          <p>Policy {{ s.policy_version }}. Nothing here comes from a model.</p>
          <div class="scroll">
            <table>
              <thead>
                <tr>
                  <th>Rank</th>
                  <th>Supplier</th>
                  @for (k of parts; track k) {
                    <th class="number">{{ text(k) }}</th>
                  }
                  <th class="number">Total</th>
                </tr>
              </thead>
              <tbody>
                @for (o of s.suppliers; track o.supplier_id) {
                  <tr>
                    <td>{{ o.rank ?? '' }}</td>
                    <td>{{ o.legal_name }}</td>
                    @for (k of parts; track k) {
                      <td class="number">{{ part(o, k) }}</td>
                    }
                    <td class="number">
                      <strong>{{ o.total ?? 'None' }}</strong>
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        </section>
      }

      @if (a.quotes; as q) {
        <section class="panel">
          <h3>Technical comparison</h3>
          <app-comparison [table]="q.comparison" />
        </section>
      }

      @if (a.evidence.length || a.facts.length) {
        <section class="panel">
          <h3>Sources</h3>
          @if (a.evidence.length) {
            <div class="columns">
              <ul>
                @for (e of a.evidence; track e.evidence_id) {
                  <li>
                    <button type="button" class="link" (click)="show(e.evidence_id, '')">
                      {{ e.evidence_id }}: {{ e.filename }}, page {{ e.page }}
                    </button>
                    <br /><small>
                      {{ e.kind_label }}, {{ e.legal_name }}, version {{ e.source_version }}
                    </small>
                  </li>
                }
              </ul>
              @if (preview(); as p) {
                <div id="evidence">
                  <h4>{{ p.evidence.filename }}, page {{ p.evidence.page }}</h4>
                  <p>
                    <small>{{ p.evidence.document_id }}. {{ p.evidence.section }}</small>
                  </p>
                  <pre class="source">{{ p.before }}<mark>{{ p.found }}</mark>{{ p.after }}</pre>
                </div>
              }
            </div>
          }
          @if (a.facts.length) {
            <h4>Facts from the ERP</h4>
            <ul>
              @for (f of a.facts; track $index) {
                <li [class.chosen]="!!f.fact_id && f.fact_id === shownId()">
                  @if (f.fact_id) {
                    {{ f.fact_id }}:
                  }
                  {{ f.text }} <small>{{ f.source }}</small>
                </li>
              }
            </ul>
          }
        </section>
      }

      @if (a.diagnostics; as d) {
        <section class="panel">
          <h3>Diagnostics (developers only)</h3>
          <dl class="facts">
            <dt>Route</dt>
            <dd>{{ text(a.route) }}, {{ text(a.intent) }}</dd>
            <dt>Time</dt>
            <dd>{{ d.milliseconds }} ms</dd>
            <dt>Model</dt>
            <dd>
              {{ d.model }}: {{ d.model_calls }} of {{ d.model_call_limit }} call(s),
              {{ d.input_tokens }} tokens in, {{ d.output_tokens }} out, about
              {{ d.estimated_cost_usd }} USD
              @if (d.stored_answer_used) {
                (a stored answer was used)
              }
            </dd>
            <dt>Tools</dt>
            <dd>
              {{ d.tool_calls.length }} of {{ d.tool_call_limit }}
              @for (t of d.tool_calls; track $index) {
                <br />{{ t.tool }}: {{ t.outcome }}, {{ t.milliseconds }} ms
              }
            </dd>
            @if (d.retrieval; as r) {
              <dt>Search</dt>
              <dd>
                {{ r.documents_in_scope }} document(s) allowed, {{ r.semantic_candidates }} semantic
                and {{ r.keyword_candidates }} keyword candidates, {{ r.below_similarity }} too
                different, {{ r.duplicates }} repeated, {{ r.context_tokens }} tokens used
              </dd>
            }
            @if (d.steps.length) {
              <dt>Steps</dt>
              <dd>
                @for (s of d.steps; track $index) {
                  {{ text(s.step) }} ({{ s.milliseconds }} ms){{ $last ? '' : ' → ' }}
                }
              </dd>
            }
          </dl>
        </section>
      }
    }

    @if (usage(); as u) {
      <section class="panel">
        <h3>Model usage of this client (developers only)</h3>
        <p>
          {{ u.mocked ? 'Offline demo model. Nothing is sent or paid.' : u.model }}
          Today: about {{ u.spent_today_usd }} of {{ u.daily_limit_usd }} USD.
        </p>
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Purpose</th>
                <th>Model</th>
                <th class="number">Calls</th>
                <th class="number">Failed</th>
                <th class="number">Tokens in</th>
                <th class="number">Tokens out</th>
                <th class="number">Estimated USD</th>
              </tr>
            </thead>
            <tbody>
              @for (r of u.last_30_days; track $index) {
                <tr>
                  <td>{{ text(r.purpose) }}</td>
                  <td>{{ r.model }}</td>
                  <td class="number">{{ r.calls }}</td>
                  <td class="number">{{ r.failed }}</td>
                  <td class="number">{{ r.input_tokens }}</td>
                  <td class="number">{{ r.output_tokens }}</td>
                  <td class="number">{{ r.estimated_cost_usd }}</td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="7">No model has been called in the last 30 days.</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <h4>Questions of the last 30 days</h4>
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Route</th>
                <th class="number">Questions</th>
                <th class="number">Answered</th>
                <th class="number">No answer</th>
                <th class="number">Refused</th>
                <th class="number">Written by rules after a problem</th>
                <th class="number">Confirmed / rejected</th>
                <th class="number">Median time</th>
                <th class="number">95% within</th>
              </tr>
            </thead>
            <tbody>
              @for (r of u.routes; track r.route) {
                <tr>
                  <td>{{ text(r.route) }}</td>
                  <td class="number">{{ r.questions }}</td>
                  <td class="number">{{ r.answered }}</td>
                  <td class="number">{{ r.abstained }}</td>
                  <td class="number">{{ r.denied }}</td>
                  <td class="number">{{ r.rules_instead_of_model }}</td>
                  <td class="number">{{ r.confirmed }} / {{ r.rejected }}</td>
                  <td class="number">{{ r.median_ms }} ms</td>
                  <td class="number">{{ r.p95_ms }} ms</td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="9">Nobody has asked anything in the last 30 days.</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      </section>
    }
  `,
})
export class Assistant extends Screen {
  protected readonly examples = EXAMPLES;
  protected readonly parts = ['technical', 'price', 'delivery', 'history', 'compliance'];
  protected readonly text = words;
  protected readonly passed = passed;
  protected readonly answer = signal<Answer | null>(null);
  protected readonly shownId = signal('');
  private readonly quote = signal('');
  protected readonly usage = this.live<UsageReport>(() =>
    this.has('ai_developer') ? '/assistant/usage' : null,
  );

  /** The passage as text, never as HTML, with the quoted words marked. */
  protected readonly preview = computed(() => {
    const evidence = this.answer()?.evidence.find((e) => e.evidence_id === this.shownId());
    if (!evidence) return null;
    const at = this.quote() ? evidence.text.indexOf(this.quote()) : -1;
    const start = Math.max(at, 0);
    const end = at < 0 ? 0 : at + this.quote().length;
    return {
      evidence,
      before: evidence.text.slice(0, start),
      found: evidence.text.slice(start, end),
      after: evidence.text.slice(end),
    };
  });

  protected ask(event: Event): void {
    const { question } = this.read(event);
    this.answer.set(null);
    this.act<Answer>('POST', '/assistant/questions', { question }, '', (a) => {
      const first = a.claims.flatMap((c) => c.citations).find((c) => c.id.startsWith('E'));
      this.show(first?.id ?? a.evidence[0]?.evidence_id ?? '', first?.quote ?? '');
      this.answer.set(a);
    });
  }

  protected review(a: Answer, decision: 'CONFIRM' | 'REJECT'): void {
    const path = `/assistant/runs/${a.run_id}/review`;
    this.act<ReviewState>('POST', path, { decision }, 'Your decision was recorded.', (review) =>
      this.answer.set({ ...a, review }),
    );
  }

  protected show(id: string, quote: string): void {
    this.shownId.set(id);
    this.quote.set(quote);
  }

  protected label(a: Answer, id: string): string {
    const found: Evidence | undefined = a.evidence.find((e) => e.evidence_id === id);
    return found ? `${found.filename}, page ${found.page}` : id;
  }

  protected how(a: Answer): string {
    const wrote = {
      rules: '',
      mock: 'Worded by the offline demo model, which is a set of fixed rules.',
    }[a.written_by];
    const model = `Worded by ${a.written_by} and checked against the sources.`;
    return `${ROUTES[a.route] ?? ''} ${wrote ?? model}`.trim();
  }

  protected part(o: { components: { component: string; score: string | null }[] }, k: string) {
    const found = o.components.find((c) => c.component === k);
    return found ? (found.score ?? 'No data') : '';
  }
}
