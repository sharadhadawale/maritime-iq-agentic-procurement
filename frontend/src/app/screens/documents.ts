import { DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, signal } from '@angular/core';
import { messageOf } from '../api';
import {
  DocumentDetail,
  DocumentField,
  DocumentPage,
  DocumentRules,
  DocumentSummary,
  RegistrationRequest,
  Rfq,
  Supplier,
} from '../models';
import { Messages, Screen, Status, words } from '../screen';

/** Upload, processing status, page evidence and review. Each role sees its own part. */
@Component({
  selector: 'app-documents',
  imports: [DatePipe, Messages, Status],
  template: `
    <h2>Supplier documents</h2>
    <p class="hint">
      A person checks every draft. Accepting one never changes the approved supplier record.
    </p>
    <app-messages [error]="error() || loadError()" [notice]="notice()" />

    @if (has('client_staff') && rules(); as r) {
      <section class="panel">
        <h3>Upload a document</h3>
        <form (submit)="upload($event)">
          <div class="fields">
            <div>
              <label for="owner_id">Supplier or registration request</label>
              <select
                id="owner_id"
                name="owner_id"
                required
                #owner
                (change)="owner_.set(owner.value)"
              >
                <option value="">Choose one</option>
                @for (s of suppliers(); track s.supplier_id) {
                  <option [value]="s.supplier_id">{{ s.legal_name }} ({{ s.supplier_id }})</option>
                }
                @for (q of openRequests(); track q.request_id) {
                  <option [value]="q.request_id">
                    {{ q.legal_name ?? 'Unnamed' }} ({{ q.request_id }})
                  </option>
                }
              </select>
            </div>
            <div>
              <label for="kind">Kind of document</label>
              <select id="kind" name="kind" required #kind (change)="kind_.set(kind.value)">
                @for (k of r.kinds; track k.kind) {
                  <option [value]="k.kind">{{ k.label }}</option>
                }
              </select>
            </div>
            @if (linked()) {
              <div>
                <label for="rfq_id">For RFQ</label>
                <select id="rfq_id" name="rfq_id">
                  <option value="">None</option>
                  @for (q of rfqs(); track q.rfq_id) {
                    <option [value]="q.rfq_id">{{ q.title }} ({{ q.rfq_id }})</option>
                  }
                </select>
              </div>
            }
            <div>
              <label for="replaces">New version of</label>
              <select id="replaces" name="replaces">
                <option value="">Nothing, it is new</option>
                @for (d of replaceable(); track d.document_id) {
                  <option [value]="d.document_id">{{ d.filename }}, version {{ d.version }}</option>
                }
              </select>
            </div>
          </div>
          <label for="file">File (PDF, PNG or JPEG, up to {{ r.max_upload_mb }} MB)</label>
          <input id="file" name="file" type="file" required [accept]="r.file_types.join(',')" />
          <div class="actions"><button class="main" [disabled]="busy()">Upload</button></div>
        </form>
      </section>
    }

    <section class="panel">
      <h3>Documents</h3>
      <label class="check">
        <input type="checkbox" #open [checked]="onlyOpen()" (change)="onlyOpen.set(open.checked)" />
        Only those that need attention
      </label>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Document</th>
              <th>Supplier</th>
              <th>Version</th>
              <th>Uploaded</th>
              <th class="number">Issues</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            @for (d of shown(); track d.document_id) {
              <tr [class.chosen]="d.document_id === chosenId()">
                <td>
                  <button type="button" class="link" (click)="choose(d.document_id)">
                    {{ d.filename }}
                  </button>
                  <br /><small>{{ d.kind_label }}</small>
                </td>
                <td>{{ d.owner_id }}</td>
                <td>{{ d.version }}{{ d.superseded_by ? ' (replaced)' : '' }}</td>
                <td>{{ d.uploaded_at | date: 'd MMM, HH:mm' }}</td>
                <td class="number">{{ d.issue_count }}</td>
                <td><app-status [value]="d.status" /></td>
              </tr>
            } @empty {
              <tr>
                <td colspan="6">{{ documents() ? 'No documents to show.' : 'Loading…' }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>

    @if (chosen(); as d) {
      <section class="panel" aria-live="polite">
        <h3>{{ d.filename }}</h3>
        <p>
          <app-status [value]="d.status" /> {{ d.kind_label }} for {{ d.owner_id }}, version
          {{ d.version }}.
          @if (d.read_by) {
            Read by {{ readBy(d) }}, {{ d.page_count }} page(s).
          }
          @if (d.from_cache) {
            An earlier reading of the same file was reused.
          }
        </p>
        @if (d.failure) {
          <p class="message bad">{{ d.failure }}</p>
        }
        @if (d.bank_lines_removed) {
          <p class="hint">
            {{ d.bank_lines_removed }} line(s) with bank details are hidden. Finance can open the
            original.
          </p>
        }
        @for (i of d.issues; track $index) {
          <p>
            <strong>{{ i.field ? text(i.field) : text(i.code) }}:</strong> {{ i.message }}
          </p>
        }
        <div class="columns">
          <form (submit)="review($event, d)" id="review">
            @for (f of d.fields; track f.name) {
              @if (d.can_review || f.value || f.required) {
                <label [for]="f.name">
                  {{ text(f.name) }} <app-status [value]="f.status" />
                  <small>{{ source(f) }}</small>
                </label>
                @if (!d.can_review || f.name === 'quoted_lines') {
                  <div>{{ shownValue(f) || 'Not found' }}</div>
                } @else if (f.name === 'technical_specifications') {
                  <textarea [id]="f.name" [name]="f.name" [value]="shownValue(f)"></textarea>
                } @else {
                  <input [id]="f.name" [name]="f.name" [value]="shownValue(f)" maxlength="300" />
                }
                @if (f.page) {
                  <button type="button" class="link" (click)="evidence.set(f)">
                    Show on page {{ f.page }}
                  </button>
                }
              }
            }
            @if (d.can_review) {
              <label for="reason">Reason (needed to reject, or to accept with warnings)</label>
              <input id="reason" name="reason" maxlength="500" />
              <div class="actions">
                <button class="main" name="decision" value="ACCEPT" [disabled]="busy()">
                  Accept
                </button>
                <button name="decision" value="REJECT" [disabled]="busy()">Reject</button>
              </div>
            } @else if (d.status === 'NEEDS_REVIEW') {
              <p class="hint">
                {{
                  commercial(d) ? 'A purchase approver must review this.' : 'JCDS must review this.'
                }}
              </p>
            }
          </form>
          <div>
            @for (p of shownPages(); track p.page) {
              <h4>Page {{ p.page }}</h4>
              <pre class="source">{{ p.before }}<mark>{{ p.found }}</mark>{{ p.after }}</pre>
            }
          </div>
        </div>
        @if (d.review; as v) {
          <p>
            {{ text(v.decision) }}ed by {{ v.by }} on {{ v.at | date: 'd MMM y, HH:mm' }}.
            {{ v.reason }}
            @if (v.corrected.length) {
              Corrected: {{ v.corrected.map(text).join(', ') }}.
            }
          </p>
        }
        <div class="actions">
          @if (d.can_download) {
            <button type="button" (click)="download(d)">Download original</button>
          }
          @if (
            ['FAILED', 'NEEDS_REVIEW'].includes(d.status) && (has('client_staff') || d.can_review)
          ) {
            <button type="button" [disabled]="busy()" (click)="again(d)">Read again</button>
          }
        </div>
        @if (d.can_withdraw) {
          <form (submit)="withdraw($event, d)">
            <label for="withdraw_reason">
              Withdraw it, so that it no longer counts as evidence. Reason
            </label>
            <input id="withdraw_reason" name="reason" required minlength="3" maxlength="500" />
            <div class="actions"><button [disabled]="busy()">Withdraw</button></div>
          </form>
        }
      </section>
    }
  `,
})
export class Documents extends Screen {
  protected readonly rules = this.live<DocumentRules>(() => '/document-rules');
  protected readonly documents = this.live<DocumentSummary[]>(() => '/documents');
  private readonly staff = (path: string) => () => (this.has('client_staff') ? path : null);
  protected readonly suppliers = this.live<Supplier[]>(this.staff('/suppliers'));
  protected readonly requests = this.live<RegistrationRequest[]>(
    this.staff('/registration-requests'),
  );
  protected readonly rfqs = this.live<Rfq[]>(this.staff('/rfqs'));

  protected readonly owner_ = signal('');
  protected readonly kind_ = signal('REGISTRATION');
  protected readonly onlyOpen = signal(false);
  protected readonly chosenId = signal('');
  protected readonly evidence = signal<DocumentField | null>(null);
  protected readonly text = words;

  protected readonly chosen = this.live<DocumentDetail>(() =>
    this.chosenId() ? `/documents/${this.chosenId()}` : null,
  );
  /** The text exists only after reading, so ask for it then. */
  private readonly pagesPath = computed(() => {
    const d = this.chosen();
    return d?.read_by ? `/documents/${d.document_id}/pages` : null;
  });
  protected readonly pages = this.live<DocumentPage[]>(() => this.pagesPath());

  protected readonly openRequests = computed(() =>
    (this.requests() ?? []).filter((r) =>
      ['DRAFT', 'SUBMITTED', 'RETURNED', 'VERIFIED'].includes(r.status),
    ),
  );
  protected readonly linked = computed(
    () => this.rules()?.kinds.find((k) => k.kind === this.kind_())?.linked_to_rfq,
  );
  protected readonly replaceable = computed(() =>
    (this.documents() ?? []).filter(
      (d) => d.owner_id === this.owner_() && d.kind === this.kind_() && !d.superseded_by,
    ),
  );
  protected readonly shown = computed(() =>
    (this.documents() ?? []).filter(
      (d) => !this.onlyOpen() || !['ACCEPTED', 'REJECTED', 'WITHDRAWN'].includes(d.status),
    ),
  );
  /** All pages, or only the one that holds the chosen field, with its line marked. */
  protected readonly shownPages = computed(() => {
    const field = this.evidence();
    return (this.pages() ?? [])
      .filter((p) => !field || p.page === field.page)
      .map((p) => {
        const at = field?.quote ? p.text.indexOf(field.quote) : -1;
        const end = at < 0 ? 0 : at + field!.quote!.length;
        return {
          page: p.page,
          before: p.text.slice(0, Math.max(at, 0)),
          found: p.text.slice(Math.max(at, 0), end),
          after: p.text.slice(end),
        };
      });
  });

  protected choose(id: string): void {
    this.evidence.set(null);
    this.chosenId.set(id);
  }

  protected commercial(d: DocumentSummary): boolean {
    return !!this.rules()?.kinds.find((k) => k.kind === d.kind)?.commercial;
  }

  protected readBy(d: DocumentDetail): string {
    const how = { TEXT: 'text extraction', OCR: 'text recognition (OCR)', MIXED: 'text and OCR' };
    return d.read_by ? how[d.read_by] : '';
  }

  protected source(f: DocumentField): string {
    const how = { RULE: 'found by rule', MODEL: 'suggested by the model', HUMAN: 'corrected' };
    return f.method ? how[f.method] : '';
  }

  protected shownValue(f: DocumentField): string {
    if (!Array.isArray(f.value)) return f.value ?? '';
    return f.value
      .map((row) =>
        'name' in row
          ? `${row['name']}: ${row['value']}`
          : `${row['quantity']} ${row['unit']} ${row['item']} at ${row['unit_price']}`,
      )
      .join('\n');
  }

  protected upload(event: Event): void {
    const v = this.read(event);
    const form = event.target as HTMLFormElement;
    const file = form.querySelector<HTMLInputElement>('[name="file"]')?.files?.[0];
    if (!file) return;
    const limit = this.rules()!.max_upload_mb;
    if (file.size > limit * 1024 * 1024) {
      this.error.set(`The file is larger than ${limit} MB.`);
      return;
    }
    const query = new URLSearchParams({
      owner_id: v['owner_id'],
      kind: v['kind'],
      filename: file.name.slice(-120),
    });
    for (const name of ['rfq_id', 'replaces']) if (v[name]) query.set(name, v[name]);
    const done = 'Uploaded. Reading it takes a few seconds.';
    this.act<DocumentDetail>('POST', `/documents?${query}`, file, done, (d) => {
      form.reset();
      this.owner_.set('');
      this.kind_.set('REGISTRATION');
      this.choose(d.document_id);
    });
  }

  protected review(event: Event, d: DocumentDetail): void {
    const v = this.read(event);
    const button = (event as SubmitEvent).submitter as HTMLButtonElement | null;
    const decision = button?.value ?? 'ACCEPT';
    // Only what the reviewer really changed counts as a correction.
    const changed = d.fields.filter((f) => v[f.name] && v[f.name] !== this.shownValue(f).trim());
    const corrections = Object.fromEntries(changed.map((f) => [f.name, v[f.name]]));
    this.act(
      'POST',
      `/documents/${d.document_id}/review`,
      {
        expected_version: d.record_version,
        decision,
        reason: v['reason'],
        corrections: decision === 'ACCEPT' ? corrections : {},
      },
      `${d.filename} was ${decision === 'ACCEPT' ? 'accepted' : 'rejected'}.`,
    );
  }

  protected withdraw(event: Event, d: DocumentDetail): void {
    const { reason } = this.read(event);
    const body = { expected_version: d.record_version, reason };
    const done = `${d.filename} no longer counts as evidence.`;
    this.act('POST', `/documents/${d.document_id}/withdraw`, body, done);
  }

  protected again(d: DocumentDetail): void {
    this.act('POST', `/documents/${d.document_id}/process-again`, {}, 'Reading it again.');
  }

  protected download(d: DocumentDetail): void {
    this.api.file(`/documents/${d.document_id}/file`).subscribe({
      next: (blob) => {
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = d.filename;
        link.click();
        URL.revokeObjectURL(link.href);
      },
      error: (e: HttpErrorResponse) => this.error.set(messageOf(e)),
    });
  }
}
