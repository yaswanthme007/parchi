"""Small pieces on their own."""

import json

import numpy as np

from parchi.identity import caller_from_token, facts_in
from parchi.learn import learn_failures, learn_once, learn_order
from parchi.names import hard_to_guess, snake
from parchi.openapi import ApiMap
from parchi.refs import in_request, issued_by
from parchi.sequence import SequenceModel

SPEC = {
    "paths": {
        "/v1/users/me": {"get": {}},
        "/v1/users/{userId}": {"get": {}},
        "/v1/books/{book_title}": {"get": {}},
        "/v1/shops/{shopId}/orders/{id}": {"get": {}, "delete": {}},
    }
}


def test_paths_match_and_literals_win():
    api = ApiMap.from_spec(SPEC)
    assert api.match("GET", "/v1/users/me")[0].template == "/v1/users/me"
    endpoint, params = api.match("GET", "/v1/shops/7/orders/22")
    refs = in_request(api, endpoint, params, [], None)
    assert [(r.type, r.value) for r in refs] == [("shop", "7"), ("order", "22")]


def test_paths_are_guessed_without_a_spec():
    endpoint, params = ApiMap().match("GET", "/rest/basket/6")
    assert endpoint.template == "/rest/basket/{basket_id}" and params == {"basket_id": "6"}


def test_ids_are_found_in_nested_replies():
    api = ApiMap.from_spec(SPEC)
    endpoint, _ = api.match("GET", "/v1/users/me")
    reply = {"data": {"id": 4, "orders": [{"id": 22, "shopId": 7}]}, "books": [{"book_title": "abc"}]}
    found = {pair for _, ids in issued_by(api, endpoint, reply) for pair in ids}
    assert {("order", "22"), ("shop", "7"), ("book", "abc")} <= found


def test_ids_are_found_deep_inside_a_request_body():
    api = ApiMap.from_spec(SPEC)
    endpoint, _ = api.match("GET", "/v1/users/me")
    body = {"filter": {"order_ids": [4, 5]}, "items": [{"shopId": "7"}], "note": "hi"}
    refs = in_request(api, endpoint, {}, [], body)
    assert [(r.type, r.value) for r in refs] == [("order", "4"), ("order", "5"), ("shop", "7")]


def test_nested_id_takes_its_type_from_its_parent():
    endpoint, _ = ApiMap().match("POST", "/api/Users")
    refs = in_request(ApiMap(), endpoint, {}, [], {"email": "a@example.com", "securityQuestion": {"id": 1}})
    assert [(r.type, r.value) for r in refs] == [("security_question", "1")]


def test_masked_values_identify_nobody():
    assert facts_in({"phone": "******1234", "pan": "XXXXX1234X"}) == []


def test_names_and_values():
    assert snake("accountHolderID") == "account_holder_id"
    assert hard_to_guess("3f2504e0-4f89-11d3-9a0c-0305e82c3301") and not hard_to_guess("1042")


def test_token_that_is_not_a_jwt_still_gives_a_stable_caller():
    a, b = caller_from_token("opaque-token"), caller_from_token("opaque-token")
    assert a == b and a.subject.startswith("session:")


def rows(*steps, who="a"):
    out = []
    for i, (endpoint, item, status, body) in enumerate(steps):
        out.append(
            {
                "t": i,
                "who": who,
                "session": who,
                "role": "user",
                "endpoint": endpoint,
                "write": True,
                "status": status,
                "refs": [{"spot": "path.id", "type": "order", "id": item, "slip": "own"}],
                "reply": None,
                "issued": [],
                "body": body,
            }
        )
    return out


def test_order_rule_needs_a_step_that_always_came_first():
    good = [r for i in range(30) for r in rows(("pay", f"o{i}", 200, {}), ("ship", f"o{i}", 200, {}))]
    assert learn_order(good) == [{"endpoint": "ship", "object": "order", "needs": ["pay"], "seen": 30}]
    mixed = good + [r for i in range(3) for r in rows(("ship", f"x{i}", 200, {}))]
    assert learn_order(mixed) == []


def test_once_rule_disappears_when_people_do_repeat():
    fresh = rows(*[("apply", "o", 200, {"code": f"c{i}"}) for i in range(30)])
    assert learn_once(fresh, set())[0]["field"] == "body.code"
    assert learn_once(fresh + rows(("apply", "o", 200, {"code": "c1"})), set()) == []


def test_attacks_in_the_training_traffic_are_shown_to_a_person_not_learned():
    good = [r for i in range(60) for r in rows(("pay", f"o{i}", 200, {}), ("ship", f"o{i}", 200, {}))]
    review = []
    assert learn_order(good + [r for i in range(3) for r in rows(("ship", f"x{i}", 200, {}))], review) == []
    assert review == [{"kind": "order", "endpoint": "ship", "needs": "pay", "share": 0.952, "seen": 63}]
    guesses = rows(*[("otp", "o", 422, {})] * 40)
    assert learn_failures(guesses, review)[0]["limit"] == 10
    assert review[-1]["kind"] == "failures"


def test_failure_limit_leaves_room_above_the_worst_normal_streak():
    tries = rows(*[("otp", "o", 422, {})] * 3, ("otp", "o", 200, {}), *[("otp", "o", 422, {})] * 3)
    assert learn_failures(tries) == [{"endpoint": "otp", "limit": 7, "seen": 6}]


def test_numpy_model_matches_pytorch():
    torch = __import__("pytest").importorskip("torch")
    model = SequenceModel.load("profile/shop")
    names = list(model.vocab)
    gru = torch.nn.GRU(model._e.shape[1], model._size, batch_first=True)
    gru.load_state_dict(
        {
            k: torch.tensor(v)
            for k, v in zip(
                ("weight_ih_l0", "weight_hh_l0", "bias_ih_l0", "bias_hh_l0"),
                (model._wi, model._wh, model._bi, model._bh),
            )
        }
    )
    steps = [i for i, n in enumerate(names) if n.startswith("role:")][:1] + [1, 2, 3, 4]
    with torch.no_grad():
        hidden = gru(torch.tensor(model._e[steps])[None])[0][0].numpy()
    h = np.zeros(model._size)
    for token in steps:
        h = model._step(token, h)
    assert np.allclose(h, hidden[-1], atol=1e-5)


def test_profile_is_plain_json():
    with open("profile/shop/rules.json", encoding="utf-8") as f:
        assert json.load(f)["order"]
