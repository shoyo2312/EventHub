-- Money per day, to compare with the bank statement. psql -f ops/reports/daily_money.sql
SELECT (received_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day,
       count(*) AS transfers, sum(amount) AS received,
       coalesce(sum(amount) FILTER (WHERE outcome IN ('CONFIRMED', 'LATE_CONFIRMED', 'UNDERPAID', 'OVERPAID')), 0) AS for_orders,
       coalesce(sum(amount) FILTER (WHERE outcome IN ('UNMATCHED', 'DUPLICATE_PAYMENT', 'AMOUNT_MISMATCH', 'NEEDS_REFUND')), 0) AS to_look_at,
       count(*) FILTER (WHERE outcome IN ('UNMATCHED', 'DUPLICATE_PAYMENT', 'OVERPAID') AND resolved_at IS NULL) AS unresolved
FROM payment_events GROUP BY 1 ORDER BY 1 DESC LIMIT 31;
