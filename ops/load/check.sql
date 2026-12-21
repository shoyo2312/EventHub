-- Every row must be 0, whatever the load test did.
SELECT 'seats with two tickets' AS problem, count(*) FROM
  (SELECT 1 FROM tickets GROUP BY show_id, seat_id HAVING count(*) > 1) t
-- Seats are sold with the payment, and the worker issues their tickets seconds later.
UNION ALL SELECT 'sold seats without a ticket', count(*) FROM show_seats ss
  WHERE status IN ('SOLD', 'INVITED') AND NOT EXISTS (SELECT 1 FROM tickets t WHERE t.show_id = ss.show_id AND t.seat_id = ss.seat_id)
  AND NOT EXISTS (SELECT 1 FROM orders o JOIN outbox e ON e.aggregate_id = o.id WHERE o.hold_id = ss.hold_id
    AND e.event_type = 'OrderPaid' AND e.processed_at IS NULL AND e.failed_at IS NULL)
UNION ALL SELECT 'tickets for seats not sold', count(*) FROM tickets t
  JOIN show_seats ss USING (show_id, seat_id)
  WHERE ss.status <> CASE WHEN t.order_id IS NULL THEN 'INVITED' ELSE 'SOLD' END
UNION ALL SELECT 'paid orders whose transfers are short', count(*) FROM orders o
  WHERE status = 'PAID' AND total > (SELECT coalesce(sum(amount), 0) FROM payment_events p WHERE p.order_id = o.id)
  AND NOT EXISTS (SELECT 1 FROM admin_actions a WHERE a.action = 'accept_order' AND a.target_id = o.id)
UNION ALL SELECT 'customers over 8 tickets for a show', count(*) FROM
  (SELECT 1 FROM holds WHERE status IN ('HELD', 'PAYING', 'CONFIRMED') GROUP BY user_id, show_id HAVING sum(qty) > 8) t
UNION ALL SELECT 'outbox events given up on', count(*) FROM outbox WHERE failed_at IS NOT NULL;
