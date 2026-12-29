import { HttpErrorResponse } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';
import { Subscription } from 'rxjs';
import { Api, Client, DemoUser, Readiness, Session } from './api';

@Component({
  selector: 'app-root',
  styleUrl: './app.css',
  templateUrl: './app.html',
})
export class App {
  private readonly api = inject(Api);
  private pending?: Subscription;

  protected readonly users = signal<DemoUser[]>([]);
  protected readonly session = signal<Session | null>(null);
  protected readonly client = signal<Client | null>(null);
  protected readonly readiness = signal<Readiness | null>(null);
  protected readonly readinessFailed = signal(false);
  protected readonly error = signal('');

  constructor() {
    this.api.demoUsers().subscribe({
      next: (users) => this.users.set(users),
      error: (e) => this.fail(e),
    });
    this.checkServices();
  }

  protected signIn(userId: string): void {
    this.reset();
    this.session.set(null);
    if (!userId) return;
    this.pending = this.api.signIn(userId).subscribe({
      next: (session) => this.session.set(session),
      error: (e) => this.fail(e),
    });
  }

  protected selectClient(clientId: string): void {
    this.reset();
    const session = this.session();
    if (!session || !clientId) return;
    this.pending = this.api.selectClient(session.token, clientId).subscribe({
      next: (client) => this.client.set(client),
      error: (e) => this.fail(e),
    });
  }

  protected checkServices(): void {
    this.readinessFailed.set(false);
    this.api.readiness().subscribe({
      next: (r) => this.readiness.set(r),
      error: () => {
        this.readiness.set(null);
        this.readinessFailed.set(true);
      },
    });
  }

  /** Drops any slower earlier request, so one client's data never shows under another. */
  private reset(): void {
    this.pending?.unsubscribe();
    this.client.set(null);
    this.error.set('');
  }

  private fail(error: HttpErrorResponse): void {
    this.error.set(
      error.error?.error?.message ?? 'The API is not responding. Is it running on port 8000?',
    );
  }
}
