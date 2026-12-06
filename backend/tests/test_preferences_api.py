import pytest


def test_request_style_round_trip(client):
    assert client.get("/api/preferences/request-style").json() == {"value": None}
    client.put("/api/preferences/request-style", json={"value": "ask_first"})
    assert client.get("/api/preferences/request-style").json() == {"value": "ask_first"}
    client.put("/api/preferences/request-style", json={"value": "plan_then_adjust"})
    assert client.get("/api/preferences/request-style").json() == {"value": "plan_then_adjust"}
    client.put("/api/preferences/request-style", json={"value": None})
    assert client.get("/api/preferences/request-style").json() == {"value": None}


def test_default_counts_round_trip(client):
    first = client.get("/api/preferences/default-counts").json()
    assert first["rows"] == first["builtin"]
    assert len(first["builtin"]) == 6
    assert first["builtin"][2] == {"dishes": 2, "soups": 1}
    rows = [{"dishes": d, "soups": s} for d, s in ((1, 0), (2, 0), (2, 0), (3, 1), (3, 1), (4, 2))]
    saved = client.put("/api/preferences/default-counts", json={"rows": rows})
    assert saved.status_code == 200
    assert saved.json() == {"rows": rows, "builtin": first["builtin"]}
    assert client.get("/api/preferences/default-counts").json()["rows"] == rows


@pytest.mark.parametrize(
    "pairs",
    [
        [(1, 0)] * 5,
        [(0, 0)] + [(1, 0)] * 5,
        [(1, -1)] + [(1, 0)] * 5,
        [(12, 1)] + [(1, 0)] * 5,
        [(13, 0)] + [(1, 0)] * 5,
    ],
)
def test_default_counts_reject_bad_rows(client, pairs):
    rows = [{"dishes": d, "soups": s} for d, s in pairs]
    assert client.put("/api/preferences/default-counts", json={"rows": rows}).status_code == 422


@pytest.mark.parametrize("body", [{"value": "sometimes"}, {}, {"value": 3}])
def test_request_style_rejects_unknown_values(client, body):
    assert client.put("/api/preferences/request-style", json=body).status_code == 422
