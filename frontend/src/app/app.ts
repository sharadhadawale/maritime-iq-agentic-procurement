import { NgComponentOutlet } from '@angular/common';
import { Component, computed, inject, Injector, signal, Type } from '@angular/core';
import { Api } from './api';
import { Screen } from './screen';
import { Accounting } from './screens/accounting';
import { Approvals } from './screens/approvals';
import { Assignments } from './screens/assignments';
import { Assistant } from './screens/assistant';
import { ContactCard } from './screens/contact-card';
import { Documents } from './screens/documents';
import { Duplicates } from './screens/duplicates';
import { Evaluations } from './screens/evaluation';
import { Orders } from './screens/orders';
import { Portal } from './screens/portal';
import { Procurement } from './screens/procurement';
import { Register } from './screens/register';
import { Registry } from './screens/registry';
import { Rfqs } from './screens/rfqs';
import { Services } from './screens/services';
import { Sync } from './screens/sync';

const CLIENT = ['client_staff', 'buyer', 'po_approver', 'finance'];
const JCDS = ['jcds_verifier', 'jcds_approver'];
/** `client` marks a JCDS screen that works on one client at a time. */
const VIEWS: {
  id: string;
  screen: Type<Screen>;
  label: string;
  roles: string[];
  client?: true;
}[] = [
  { id: 'registry', screen: Registry, label: 'Company Registry', roles: CLIENT },
  { id: 'assistant', screen: Assistant, label: 'Procurement assistant', roles: CLIENT },
  { id: 'register', screen: Register, label: 'Register supplier', roles: ['client_staff'] },
  { id: 'documents', screen: Documents, label: 'Documents', roles: CLIENT },
  { id: 'card', screen: ContactCard, label: 'Contact Card', roles: ['client_staff', 'finance'] },
  { id: 'assignments', screen: Assignments, label: 'Vessels', roles: ['client_staff'] },
  { id: 'accounting', screen: Accounting, label: 'Accounting', roles: ['finance'] },
  { id: 'procurement', screen: Procurement, label: 'Procurement', roles: CLIENT },
  { id: 'rfqs', screen: Rfqs, label: 'RFQs and quotations', roles: ['buyer', 'po_approver'] },
  { id: 'evaluation', screen: Evaluations, label: 'Supplier evaluation', roles: CLIENT },
  { id: 'orders', screen: Orders, label: 'Purchase orders', roles: ['buyer', 'po_approver'] },
  { id: 'sync', screen: Sync, label: 'Synchronisation', roles: CLIENT },
  {
    id: 'approvals',
    screen: Approvals,
    label: 'Supplier approval',
    roles: JCDS,
  },
  { id: 'duplicates', screen: Duplicates, label: 'Duplicate suppliers', roles: JCDS },
  {
    id: 'review',
    screen: Documents,
    label: 'Document review',
    roles: ['jcds_verifier'],
    client: true,
  },
  { id: 'portal', screen: Portal, label: 'Supplier Portal', roles: ['supplier'] },
];

@Component({
  selector: 'app-root',
  imports: [NgComponentOutlet, Services],
  templateUrl: './app.html',
})
export class App {
  protected readonly api = inject(Api);
  private readonly injector = inject(Injector);
  private readonly chosen = signal('');

  /** Client screens appear only when a client is active. The API enforces the same rules. */
  protected readonly views = computed(() => {
    const roles = this.api.roles();
    const forClient = (v: (typeof VIEWS)[number]) =>
      v.client || v.roles.some((r) => CLIENT.includes(r));
    return VIEWS.filter(
      (v) => v.roles.some((r) => roles.includes(r)) && (!forClient(v) || this.api.client()),
    );
  });
  protected readonly needsClient = computed(() =>
    this.api.roles().some((r) => CLIENT.includes(r) || r === 'jcds_verifier'),
  );
  protected readonly view = computed(() => {
    const views = this.views();
    return (views.find((v) => v.id === this.chosen()) ?? views[0])?.id ?? '';
  });
  /** A new injector rebuilds the screen, so nothing from another user or client stays behind. */
  protected readonly screen = computed(() => {
    this.api.session();
    this.api.client();
    const view = VIEWS.find((v) => v.id === this.view());
    return (
      view && {
        component: view.screen,
        injector: Injector.create({ providers: [], parent: this.injector }),
      }
    );
  });

  constructor() {
    this.api.loadUsers();
  }

  protected open(id: string): void {
    this.chosen.set(id);
  }

  protected signIn(userId: string): void {
    this.chosen.set('');
    this.api.signIn(userId);
  }
}
