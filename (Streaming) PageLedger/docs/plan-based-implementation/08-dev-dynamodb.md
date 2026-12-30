# Dev DynamoDB reference data

These tables supply immutable pricing and contract snapshots for Phase 2.

## 1. Create the tables

In **DynamoDB → Tables → Create table** in **ap-south-1**, create both tables:

| Table | Partition key | Sort key | Capacity |
|---|---|---|---|
| `pl-dev-rates` | `rate_id` (String) | None | On-demand |
| `pl-dev-contracts` | `tenant_id` (String) | `contract_version` (String) | On-demand |

Use default encryption and leave TTL, streams, and secondary indexes disabled.
After each table is **Active**, enable point-in-time recovery from its backup
settings. The seed identity needs `dynamodb:PutItem` and `dynamodb:GetItem` on
both tables.

## 2. Seed and verify

```bash
uv run python infra/seed/seed_reference.py --profile YOUR_DEV_SEED_PROFILE
```

The [seed catalog](../../infra/seed/reference-items.json) contains two rates
and six contracts from the plan. The script converts amounts to DynamoDB
numbers and uses conditional writes. Repeating it verifies identical rows.
If an existing row differs, stop and reconcile that version before seeding
again. To change a published contract or rate, add a new version.

Under **Explore table items**, verify the two `meridian-legal` contracts and
their rate IDs. The versions meet at 12:00 UTC on October 18, 2026. A start
timestamp is inclusive and an end timestamp is exclusive.

Next: [Billing context API](09-dev-billing-context-api.md).
