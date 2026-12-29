import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Api } from '../api';
import { Readiness } from '../models';

@Component({
  selector: 'app-services',
  template: `
    <section class="panel" aria-labelledby="services">
      <h3 id="services">Services</h3>
      @if (readiness(); as r) {
        <table>
          <tbody>
            @for (d of r.dependencies; track d.name) {
              <tr>
                <td>{{ d.name }}</td>
                <td>
                  <span [class]="d.status">{{
                    d.status === 'up' ? 'Available' : 'Unavailable'
                  }}</span>
                </td>
              </tr>
            }
          </tbody>
        </table>
      } @else if (failed()) {
        <p>Service status could not be loaded.</p>
      } @else {
        <p>Checking services…</p>
      }
      <div class="actions"><button type="button" (click)="check()">Check again</button></div>
    </section>
  `,
})
export class Services {
  private readonly api = inject(Api);
  private readonly destroyed = inject(DestroyRef);
  protected readonly readiness = signal<Readiness | null>(null);
  protected readonly failed = signal(false);

  constructor() {
    this.check();
  }

  protected check(): void {
    this.failed.set(false);
    this.api
      .readiness()
      .pipe(takeUntilDestroyed(this.destroyed))
      .subscribe({
        next: (r) => this.readiness.set(r),
        error: () => {
          this.readiness.set(null);
          this.failed.set(true);
        },
      });
  }
}
