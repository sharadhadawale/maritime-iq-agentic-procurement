# Deployment

**Only a local installation with Docker Compose has been done and tested.** The part about
production is a plan. Nothing in it has been carried out.

## On one Windows computer

You need Windows PowerShell, Python 3.13, Node.js 24.15 or later, and Docker Desktop with about
8 GB of memory.

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1                       # passwords in .env, Python and web packages
docker compose up -d --build --wait       # nine services; the first build takes longest
docker compose ps                         # every service should be healthy
.\scripts\validate.ps1                    # checks, including outages and recovery
```

| Service | Address | Memory limit |
|---|---|---|
| Web app | <http://localhost:4200> | 128 MB |
| API | <http://localhost:8000/docs> | 1 GB |
| MCP server | `http://localhost:8100/mcp` | 1 GB |
| Worker | None | 1.5 GB |
| MongoDB, SQL Server, PostgreSQL | Ports 27017, 1433, 5432 | 1 GB, 3 GB, 512 MB |
| RabbitMQ | Ports 5672 and 15672 | 512 MB |
| Jaeger (optional) | <http://localhost:16686> | 256 MB |

All ports are open to this computer only. A short-lived `bootstrap` container creates databases
and accounts, and is the only one with administrator passwords.

### Update, go back, stop

| Task | Command |
|---|---|
| Update after a change | `docker compose up -d --build --wait` |
| Go back | `git checkout` the earlier commit, then the same command |
| Stop and keep the data | `docker compose stop` |
| **Delete all data** | `docker compose down -v` |

Going back does not undo a change of the database structure. There is no tested backup.

### When something is wrong

| Sign | What to do |
|---|---|
| A service is not healthy | `docker compose logs <service>` |
| Which database is unreachable? | <http://localhost:8000/health/ready> |
| A change does not reach another system | Synchronisation screen, as Nina North; replay it there |
| An assistant answer is slow or odd | Procurement assistant as Dana Developer, or Jaeger |
| A port is in use | Stop the other program, such as a local SQL Server |
| Everything is slow | Free memory. All services together may use about 9 GB |

## What production would need

| Area | Now | Needed first |
|---|---|---|
| Sign-in | Demo users | An identity provider (OpenID Connect) that states the user's clients and roles |
| Network | Plain HTTP on one computer | TLS everywhere; databases in a private network |
| Secrets | `.env` | A secret store, rotation, separate RabbitMQ accounts |
| Databases | One container each | Managed services with replicas, backups and a tested restore |
| API, MCP server, worker | One of each | Two or more of each behind a load balancer. More than one worker has never been run |
| Files | Inside MongoDB | Object storage, virus scanning and deletion rules |
| Watching | Jaeger in memory | A lasting store for logs and traces, and alerts for failed events |
| Release | By hand | Automatic tests, image scans and structure changes in each release |
| Load | One computer, up to 20 at once | A test on the real hardware with the real mix of requests |

Set `ERP_ENVIRONMENT=production` there. It removes the demo sign-in, so real sign-in must
exist first.
