"""What is wrong with an endpoint, how sure we are, and code that would fix it."""

from __future__ import annotations

import re

TITLES = {
    "foreign_read": "Sends records to people who do not own them",
    "unproven_write": "May act on records people do not own",
    "skipped_step": "Lets a required step be skipped",
    "repeat_use": "Accepts a one-time value twice",
    "too_many_failures": "Has no limit on wrong guesses",
    "wrong_role": "Does not check the kind of account",
}


def suggest(endpoint: str, kind: str, evidence: dict | None = None) -> dict:
    method, _, path = endpoint.partition(" ")
    params = re.findall(r"\{(\w+)\}", path)
    param = params[0] if params else "item_id"
    noun = re.sub(r"_id$", "", param) or "item"
    evidence = evidence or {}

    if kind in ("foreign_read", "unproven_write"):
        python = (
            f"{noun} = db.get({noun.title().replace('_', '')}, {param})\n"
            f"if {noun} is None or {noun}.owner_id != current_user.id:\n"
            f"    raise HTTPException(status_code=404)"
        )
        node = (
            f"const {noun} = await {noun.title().replace('_', '')}.findOne({{\n"
            f"  where: {{ id: {param}, ownerId: req.user.id }},\n}});\n"
            f"if (!{noun}) return res.sendStatus(404);"
        )
        advice = "Check the owner in the same query that loads the record."
    elif kind == "skipped_step":
        step = (evidence.get("missing") or ["the earlier step"])[0]
        python = (
            f"# {step} must have succeeded first\n"
            f"if not {noun}.is_ready_for_this_step:\n    raise HTTPException(status_code=409)"
        )
        node = f"// {step} must have succeeded first\nif (!{noun}.isReadyForThisStep) return res.sendStatus(409);"
        advice = f"Check on the server that this happened first: {step}."
    elif kind == "repeat_use":
        spot = str(evidence.get("field", "code")).split(".")[-1]
        python = (
            f"# UNIQUE ({spot}, user_id) in the database makes this safe under load\n"
            f"db.add(Used({spot}={spot}, user_id=current_user.id))\ndb.commit()"
        )
        node = (
            f"// UNIQUE ({spot}, userId) in the database makes this safe under load\n"
            f"await Used.create({{ {spot}, userId: req.user.id }});"
        )
        advice = "Record each use, with a unique constraint in the database."
    elif kind == "wrong_role":
        role = (evidence.get("usual_roles") or ["staff"])[0]
        python = f'if current_user.role != "{role}":\n    raise HTTPException(status_code=403)'
        node = f'if (req.user.role !== "{role}") return res.sendStatus(403);'
        advice = f"Check on the server that the account is a {role} account."
    else:
        python = "if attempts_in_last_10_minutes(current_user.id) >= 5:\n    raise HTTPException(status_code=429)"
        node = "if (await attemptsInLast10Minutes(req.user.id) >= 5) return res.sendStatus(429);"
        advice = "Count wrong tries on the server and pause after a few."

    # We saw the app send the data ourselves; for the rest we stopped it first, so we only suspect.
    certainty = "confirmed" if kind == "foreign_read" else "likely"
    return {"title": TITLES[kind], "certainty": certainty, "advice": advice, "python": python, "node": node}
