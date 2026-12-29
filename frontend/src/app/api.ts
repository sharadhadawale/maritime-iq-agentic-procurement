import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { computed, inject, Injectable, signal } from '@angular/core';
import { catchError, map, Observable, of, Subscription, switchMap, throwError } from 'rxjs';
import { Client, DemoUser, Me, Readiness } from './models';

export type Method = 'GET' | 'POST' | 'PUT';

export function messageOf(error: HttpErrorResponse): string {
  return error.error?.error?.message ?? 'The API is not responding. Is it running on port 8000?';
}

/** Who is signed in, which client is active, and every request made on their behalf. */
@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);
  private pending?: Subscription;

  readonly users = signal<DemoUser[]>([]);
  readonly session = signal<{ token: string; me: Me } | null>(null);
  readonly client = signal<Client | null>(null);
  readonly error = signal('');
  readonly roles = computed(() => this.session()?.me.roles ?? []);

  loadUsers(): void {
    this.http.get<DemoUser[]>('/api/v1/demo/users').subscribe({
      next: (users) => this.users.set(users),
      error: (e) => this.error.set(messageOf(e)),
    });
  }

  signIn(userId: string): void {
    this.signOut();
    if (!userId) return;
    this.pending = this.http
      .post<{ access_token: string }>('/api/v1/demo/token', { user_id: userId })
      .pipe(
        switchMap(({ access_token: token }) =>
          this.http
            .get<Me>('/api/v1/me', { headers: { Authorization: `Bearer ${token}` } })
            .pipe(map((me) => ({ token, me }))),
        ),
      )
      .subscribe({
        next: (session) => this.session.set(session),
        error: (e) => this.error.set(messageOf(e)),
      });
  }

  signOut(reason = ''): void {
    this.reset();
    this.session.set(null);
    this.error.set(reason);
  }

  /** The server decides whether this user may act for the client. */
  selectClient(clientId: string): void {
    this.reset();
    const session = this.session();
    if (!session || !clientId) return;
    this.pending = this.http
      .get<Client>('/api/v1/client-context', {
        headers: { Authorization: `Bearer ${session.token}`, 'X-Client-ID': clientId },
      })
      .subscribe({
        next: (client) => this.client.set(client),
        error: (e) => this.error.set(messageOf(e)),
      });
  }

  request<T>(method: Method, path: string, body?: unknown): Observable<T> {
    const headers: Record<string, string> = { Authorization: `Bearer ${this.session()?.token}` };
    const client = this.client();
    if (client) headers['X-Client-ID'] = client.id;
    return this.http.request<T>(method, `/api/v1${path}`, { headers, body }).pipe(
      catchError((error: HttpErrorResponse) => {
        if (error.status === 401) this.signOut('Your session has ended. Choose a user again.');
        return throwError(() => error);
      }),
    );
  }

  /** The original file. The API decides whether this user may have it. */
  file(path: string): Observable<Blob> {
    const headers: Record<string, string> = { Authorization: `Bearer ${this.session()?.token}` };
    const client = this.client();
    if (client) headers['X-Client-ID'] = client.id;
    return this.http.get(`/api/v1${path}`, { headers, responseType: 'blob' });
  }

  readiness(): Observable<Readiness> {
    return this.http.get<Readiness>('/health/ready').pipe(
      // "Not ready" arrives as a 503 that still carries the full report.
      catchError((error: HttpErrorResponse) =>
        error.status === 503 && error.error?.dependencies
          ? of(error.error as Readiness)
          : throwError(() => error),
      ),
    );
  }

  /** Drops any slower earlier request, so one client's data never shows under another. */
  private reset(): void {
    this.pending?.unsubscribe();
    this.client.set(null);
    this.error.set('');
  }
}
