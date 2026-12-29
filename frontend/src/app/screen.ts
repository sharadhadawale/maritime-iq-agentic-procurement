import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, Directive, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, EMPTY, exhaustMap, interval, merge, of, Subject, switchMap } from 'rxjs';
import { Api, messageOf, Method } from './api';
import { Requirement } from './models';

/** The worker finishes changes in the background, so open screens refresh themselves. */
const REFRESH_MS = 4000;

@Directive()
export abstract class Screen {
  protected readonly api = inject(Api);
  private readonly destroyed = inject(DestroyRef);
  private readonly reload = new Subject<void>();

  protected readonly error = signal('');
  protected readonly notice = signal('');
  protected readonly loadError = signal('');
  protected readonly busy = signal(false);

  /** Loads a path and keeps it fresh. `undefined` means "still loading"; a null path loads nothing. */
  protected live<T>(path: () => string | null) {
    const value = signal<T | undefined>(undefined);
    toObservable(computed(path))
      .pipe(
        switchMap((p) => {
          value.set(undefined);
          if (p === null) return EMPTY;
          return merge(of(0), interval(REFRESH_MS), this.reload).pipe(
            exhaustMap(() =>
              this.api.request<T>('GET', p).pipe(
                catchError((e: HttpErrorResponse) => {
                  this.loadError.set(messageOf(e));
                  return EMPTY;
                }),
              ),
            ),
          );
        }),
        takeUntilDestroyed(this.destroyed),
      )
      .subscribe((loaded) => {
        this.loadError.set('');
        value.set(loaded);
      });
    return value.asReadonly();
  }

  protected act<T>(
    method: Method,
    path: string,
    body: unknown,
    done: string,
    then?: (result: T) => void,
  ): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    this.notice.set('');
    this.api
      .request<T>(method, path, body)
      .pipe(takeUntilDestroyed(this.destroyed))
      .subscribe({
        next: (result) => {
          this.busy.set(false);
          this.notice.set(done);
          this.reload.next();
          then?.(result);
        },
        error: (e: HttpErrorResponse) => {
          this.busy.set(false);
          this.error.set(messageOf(e));
        },
      });
  }

  protected has(role: string): boolean {
    return this.api.roles().includes(role);
  }

  /** Reads a native form. The browser has already checked required fields and patterns. */
  protected read(event: Event): Record<string, string> {
    event.preventDefault();
    const data = new FormData(event.target as HTMLFormElement);
    return Object.fromEntries([...data].map(([k, v]) => [k, String(v).trim()]));
  }
}

@Component({
  selector: 'app-messages',
  template: `
    @if (error()) {
      <p class="message bad" role="alert">{{ error() }}</p>
    }
    @if (notice()) {
      <p class="message good" role="status">{{ notice() }}</p>
    }
  `,
})
export class Messages {
  readonly error = input('');
  readonly notice = input('');
}

const GOOD = [
  'APPROVED',
  'ELIGIBLE',
  'VERIFIED',
  'DELIVERED',
  'PROCESSED',
  'IN_SYNC',
  'ACKNOWLEDGED',
  'ACTIVE',
  'ONLINE',
  'ACCEPTED',
  'VALID',
  'COMPLETE',
  'DIFFERENT_COMPANIES',
  'PASSED',
  'SUITABLE',
  'ANSWERED',
  'CONFIRMED',
];
const BAD = [
  'REJECTED',
  'BLACKLISTED',
  'FAILED',
  'EXPIRED',
  'BEHIND',
  'INELIGIBLE',
  'EXCLUDED',
  'EXACT_MATCH',
  'SAME_COMPANY',
  'CONFLICT',
  'INVALID',
  'UNSUITABLE',
  'DENIED',
];
const WAITING = [
  'SUBMITTED',
  'RETURNED',
  'PENDING',
  'PENDING_VERIFICATION',
  'PENDING_APPROVAL',
  'RETRYING',
  'OFFLINE',
  'BLOCKED',
  'NO_CARD',
  'RECEIVED',
  'PROCESSING',
  'NEEDS_REVIEW',
  'HUMAN_REVIEW',
  'INCOMPLETE',
  'MISSING',
  'AMBIGUOUS',
  'POTENTIAL_DUPLICATE',
  'NOT_PROVEN',
  'ABSTAINED',
];

export function words(value: string): string {
  const text = value.toLowerCase().replaceAll('_', ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function requirementText(r: Requirement): string {
  const strength = r.mandatory ? 'mandatory' : 'desirable';
  if (r.kind === 'CERTIFICATE') return `Certificate: ${r.name} (${strength})`;
  const sign = { MIN: 'at least', MAX: 'at most', EQUALS: 'exactly' }[r.operator ?? 'EQUALS'];
  return `${r.name}: ${sign} ${r.value} ${r.unit ?? ''}`.trim() + ` (${strength})`;
}

@Component({
  selector: 'app-status',
  template: `<span class="pill {{ tone() }}">{{ label() }}</span>`,
})
export class Status {
  readonly value = input.required<string>();
  protected readonly label = computed(() => words(this.value()));
  protected readonly tone = computed(() => {
    const value = this.value();
    return GOOD.includes(value)
      ? 'good'
      : BAD.includes(value)
        ? 'bad'
        : WAITING.includes(value)
          ? 'waiting'
          : '';
  });
}
