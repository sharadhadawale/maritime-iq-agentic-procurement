import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { catchError, map, Observable, of, switchMap, throwError } from 'rxjs';

export interface DemoUser {
  user_id: string;
  name: string;
}
export interface Client {
  id: string;
  name: string;
}
export interface Me {
  user_id: string;
  roles: string[];
  clients: Client[];
}
export interface Session {
  token: string;
  me: Me;
}
export interface Readiness {
  status: 'ready' | 'not_ready';
  dependencies: { name: string; status: 'up' | 'down'; check: 'ping' | 'tcp' }[];
}

@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);

  demoUsers(): Observable<DemoUser[]> {
    return this.http.get<DemoUser[]>('/api/v1/demo/users');
  }

  signIn(userId: string): Observable<Session> {
    return this.http
      .post<{ access_token: string }>('/api/v1/demo/token', { user_id: userId })
      .pipe(
        switchMap(({ access_token: token }) =>
          this.http
            .get<Me>('/api/v1/me', { headers: { Authorization: `Bearer ${token}` } })
            .pipe(map((me) => ({ token, me }))),
        ),
      );
  }

  /** The server decides whether this user may act for the client. */
  selectClient(token: string, clientId: string): Observable<Client> {
    return this.http.get<Client>('/api/v1/client-context', {
      headers: { Authorization: `Bearer ${token}`, 'X-Client-ID': clientId },
    });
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
}
