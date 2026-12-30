CREATE OR REPLACE VIEW pl.tenant_usage AS
SELECT tenant_id, processing_version, currency, billing_period,
       COUNT(*) AS operations,
       SUM(CASE WHEN outcome = 'SUCCESS' THEN pages_processed ELSE 0 END) AS billable_pages,
       SUM(estimated_charge) AS estimated_total
FROM pl.usage_fact
GROUP BY 1, 2, 3, 4;

CREATE OR REPLACE VIEW pl.daily_usage AS
SELECT tenant_id, processing_version, currency, CAST(event_time AT TIME ZONE 'UTC' AS DATE)
       AS usage_date,
       COUNT(*) AS operations,
       SUM(CASE WHEN outcome = 'SUCCESS' THEN pages_processed ELSE 0 END) AS billable_pages,
       SUM(estimated_charge) AS estimated_total
FROM pl.usage_fact
GROUP BY 1, 2, 3, 4;
