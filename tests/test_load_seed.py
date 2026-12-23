"""ops/load/seed.py writes rows straight to the database, so a model change can break it
long before anyone runs a load test."""

import json

from ops.load import seed


async def test_load_test_customers_can_queue_for_the_seeded_show(client, capsys):
    await seed.main(customers=2, sections=1)
    data = json.loads(capsys.readouterr().out)

    assert (await client.get(f"/events/{data['event']}")).status_code == 200
    seats = (await client.get(f"/shows/{data['show']}/seats")).json()
    assert sum(len(row["seats"]) for s in seats["sections"] for row in s["rows"]) == 1000
    for token in data["tokens"]:
        auth = {"Authorization": f"Bearer {token}"}
        r = await client.post(f"/shows/{data['show']}/queue", headers=auth)
        assert r.status_code == 200, r.json()


async def test_customers_who_join_before_the_seeded_on_sale_time_wait_for_a_number(client, capsys):
    await seed.main(customers=1, sections=1, sale_in=600)
    data = json.loads(capsys.readouterr().out)

    auth = {"Authorization": f"Bearer {data['tokens'][0]}"}
    r = await client.post(f"/shows/{data['show']}/queue", headers=auth)
    assert r.status_code == 200 and r.json()["number"] is None, r.json()
    assert data["sale_at"] > 0
