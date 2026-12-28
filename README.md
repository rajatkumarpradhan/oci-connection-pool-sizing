# oci-connection-pool-sizing

Checks whether the connection pools your applications hold can actually fit inside the sessions a database allows, and works out what each pool should be instead.

A database with 1,200 sessions sounds generous until you count the pools: twelve instances of one service at fifty connections each is 600 sessions on its own, and four more services bring the total past what the database will hand out. The last application to start is the one that cannot connect. This tool reads an inventory of databases and application pools, reports the peak demand against the usable sessions, and flags the timeouts that make a pool hold dead connections. It does not call the Database API.

## What it reports

```
$ python -m poolsize.cli samples/pools.json --fail-on high
orders-db: 1080 usable sessions (1200 max, 120 reserved)
  checkout-api          12 x 50  =   600 peak, idle 600s, checkout 0s
  catalog-api            8 x 40  =   320 peak, idle 240s, checkout 10s
  search-api             6 x 30  =   180 peak, idle 180s, checkout 5s
  reporting-batch        4 x 25  =   100 peak, idle 120s, checkout 30s
  admin-portal           2 x 10  =    20 peak, idle 60s, checkout 5s
  demand 1220, utilization 113%, headroom -140
catalog-db: 720 usable sessions (800 max, 80 reserved)
  no application points at it
  demand 0, utilization 0%, headroom 720

1 application(s) point at a database that is not in the inventory: legacy-crm -> crm-db

rightsizing for a 70% target:
  checkout-api         max_pool 50 -> 30  (peak 600 -> 360)
  catalog-api          max_pool 40 -> 24  (peak 320 -> 192)
  search-api           max_pool 30 -> 18  (peak 180 -> 108)
  reporting-batch      max_pool 25 -> 15  (peak 100 -> 60)
  admin-portal         max_pool 10 -> 6  (peak 20 -> 12)

6 finding(s):
  high   CPS001  orders-db: peak demand of 1220 connections against 1080 usable sessions, 140 short, so the last application to start cannot connect
  high   CPS002  legacy-crm: points at crm-db, which is not in the inventory, so nothing checks it against a session limit
  medium CPS003  checkout-api: keeps a connection idle for 600s while orders-db closes it at 300s, so the pool hands out dead handles
  medium CPS004  checkout-api: waits forever for a free connection, so one slow query turns into a thread pile-up
  medium CPS007  checkout-api: holds 55% of orders-db's usable sessions on its own (600 of 1080), so its pool is the first thing to trim
  low    CPS006  reporting-batch: starts with no connections, so a cold start opens the whole pool at once
```

Exit codes: `0` nothing at or above `--fail-on`, `2` something is, `1` the inventory could not be read.

## The arithmetic

```
usable_sessions = max_sessions - reserved_sessions
peak_demand     = sum(instances * max_pool) over the applications on that database
utilization     = peak_demand / usable_sessions
allowed         = floor(usable_sessions * target)
suggested_pool  = max(1, floor(max_pool * allowed / peak_demand))
```

Rightsizing scales every pool on an over-committed database by the same factor, so the pool that asked for the most gives up the most, and no pool goes below one connection per instance. Because every suggestion is floored, the suggested peaks always sum to the allowance or below it.

## Rules

| Code | Severity | What it catches |
| --- | --- | --- |
| CPS001 | high | Peak demand above the usable sessions, so some application cannot connect |
| CPS002 | high | An application pointing at a database the inventory does not describe |
| CPS003 | medium | A pool idle timeout at or beyond the database's, so the pool holds connections the server already closed |
| CPS004 | medium | A checkout timeout of zero, or one long enough to hide a leak behind a queue |
| CPS005 | medium | Peak utilization above the target, but still inside the limit |
| CPS006 | low | A minimum pool of zero on a pool that can grow, so a cold start opens everything at once |
| CPS007 | medium | One application holding more than half of a database's usable sessions |

## The input

```json
{
  "databases": [
    {"name": "orders-db", "max_sessions": 1200, "reserved_sessions": 120, "idle_timeout_seconds": 300}
  ],
  "applications": [
    {
      "name": "checkout-api",
      "database": "orders-db",
      "instances": 12,
      "max_pool": 50,
      "min_pool": 5,
      "idle_timeout_seconds": 600,
      "checkout_timeout_seconds": 0
    }
  ]
}
```

`--target` changes the utilization the pools are sized for and `--json` prints the whole result as JSON. An application naming a database the inventory does not describe is a finding, not a load error, because that is exactly the case nobody checks. A reservation that leaves nothing, a pool above 1,000, more than 1,000 instances, a floor above the ceiling, or a checkout timeout above 300 seconds stops the run.

## Terraform

`terraform/` creates the database the pools point at, the notification topic and the alarm, with the session budget carried through as variables so the alarm fires at the same utilization the sizing run targets.

```
cd terraform
terraform init -backend=false
terraform validate
terraform test
```

`terraform test` runs nine cases against a mocked provider: two plans (the default budget of 1,080 usable sessions with an alarm at 864, and a zero reservation that moves both numbers), and seven refusals (a database name with a dash, zero compute, storage under 20 GB, fewer than 100 sessions, a reservation that uses every session, an alarm fraction above one, and a compartment that is not an OCID).

## Deployment status

**Not deployed.** Nothing in `terraform/` has been applied to a tenancy. CI plans against a mocked provider only, so there are no credentials and no OCI account involved. The ADMIN password in the variables is a placeholder that no database ever received. The inventory in `samples/` describes a fictional estate.

## Limits

- Peak demand is instances times the pool ceiling. That is the worst case, and it is the right number for "can this fit", not for what the database sees on a normal afternoon.
- Every instance is assumed to be able to reach the ceiling at once. A pool that opens lazily under a slow ramp needs a distribution, not this sum.
- Sessions are counted, not memory. A database can run out of memory on a hundred sessions long before it runs out of session slots.
- Rightsizing assumes the pools can all be cut at once. A rolling change with two versions of an application running needs the sum of both.
- The tool never reads the database. `max_sessions` is whatever the inventory says, and a database with a resource manager plan may allow less.
