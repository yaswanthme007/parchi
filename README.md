# Parchi

**An API guard that asks one question: how did you get this ID?**

A *parchi* is the paper slip you need at an Indian counter. No slip, no record.

Team Xyrus, AICUXORA 2027. Domain: Cybersecurity, problem 7, *Behavioural API Business-Logic Abuse and BOLA/IDOR Detection Engine*.

## The problem

Ravi signs in with his own password and opens his record at `/records/101`. He changes the number to `150` and gets a stranger's PAN, phone and bank account. The app checked *who he is*. It never checked *whether record 150 is his*.

This flaw is called BOLA or IDOR. It is first in the OWASP API Security Top 10. In 2025 it was [found in India's Income Tax e-filing portal](https://the420.in/income-tax-portal-data-leak-idor-vulnerability-fixed-cert-in/) and in an [India Post portal](https://www.biometricupdate.com/202502/indian-post-office-portal-vulnerabilities-expose-aadhaar-data-details). Login, firewalls and rate limits do not stop it, because every request looks normal.

The real fix is an ownership check on every endpoint. Parchi is for the one that somebody forgot. It stops the leak now, and shows the team which code to fix.

![A stranger's record is refused](docs/images/held.png)

## What it does

Parchi sits in front of an existing API. The app's code does not change.

| Situation | What Parchi does |
|---|---|
| The app gave this user this ID earlier | Lets it through. They hold a slip. |
| No slip, but the reply is about them | Lets it through and writes a slip. Old bookmarks keep working. |
| No slip, and the reply is about someone else | Holds it back and answers "Not found", like a record that does not exist |
| A change without a slip | Looks the record up first, as that user. If it is not theirs, the app never sees the change. |
| A step is missing, a one-time code is reused, or an OTP is being guessed | Stops it, using limits it learned from normal traffic |
| The same session keeps trying | Slows it down, then signs it out |

It covers the whole brief: OpenAPI ingestion, learned per-role sequences, object ownership tracking, coupon, OTP and checkout abuse, risk-based limits, session revocation, shadow mode, and a visual timeline.

![Architecture](docs/architecture.svg)

The [design deck](docs/Parchi-deck.pdf) covers the same ground in ten slides.

## Results

All numbers come from the scripts in [`bench/`](bench) and are saved in [`docs/results/`](docs/results).

### On our own demo portal

Simulated traffic: 450 honest sessions and 210 attacks of seven kinds, with random seeds that were not used for training or fixing bugs.

| Defence | Attacks stopped | Normal requests blocked |
|---|---|---|
| No guard | 0.0% | 0 of 3,710 (0.00%) |
| Rate limit only (60 a minute) | 0.0% | 0 of 3,710 (0.00%) |
| Parchi without the reply check | 100.0% | 27 of 3,710 (0.73%) |
| Parchi before it has learned anything | 57.1% | 206 of 3,707 (5.56%) |
| **Parchi** | 100.0% | 0 of 3,710 (0.00%) |

We wrote both the guard and the attacks, so read 100% as "it does what we designed it to do", not as a promise about real traffic.

### On two apps we did not write

VAmPI and OWASP Juice Shop, with no training and no settings: 6 of 6 attacks that work on the bare apps were stopped, and 17 of 17 normal actions went through. CI repeats this on every push.

### Speed

| Store | Added, typical request | Added, 95th percentile |
|---|---|---|
| In memory | 4.0 ms | 4.9 ms |
| Redis, through Docker on Windows | 16.3 ms | 36.9 ms |

Measured on a laptop over real sockets. The Redis row was taken on an earlier version and includes Docker Desktop's slow port forwarding. CI measures it on Linux.

### What the neural network adds

On its own, with every other check off, the GRU noticed all 50 sessions that guessed OTPs, reused codes, changed someone's record, skipped payment or swapped a PAN. It noticed none of the 20 sessions that only read other people's records, and it also flagged 8 of 150 honest sessions. That is why it may only add weight to other evidence and never blocks alone.

## Try it

You need Python 3.11 or newer and Node 20.19 or newer.

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cd web && npm ci && npm run build && cd ..
uvicorn demo.bundle:app --port 8000
```

Open <http://localhost:8000>. Every browser tab gets its own private copy of the made-up town. Open record 150 with the guard off, then on. Then visit the console.

Or with Docker: `docker build -t parchi . && docker run -p 7860:7860 parchi`

### In front of a real API

`docker compose up --build` starts the portal, the guard, Redis and PostgreSQL as separate services. The guard is on port 8080 and the console on 8090. For your own API:

```bash
export PARCHI_UPSTREAM=http://my-api:3000
export PARCHI_OPENAPI=http://my-api:3000/openapi.json    # optional, but better
export PARCHI_HASH_KEY=$(openssl rand -hex 32)
export PARCHI_MODE=observe PARCHI_TRACE_PATH=traces/mine.jsonl
python -m parchi
```

1. **Watch.** Leave it in `observe` mode for a few days. It stops nothing and writes hashed traces.
2. **Learn.** `python -m parchi.learn traces/mine.jsonl --out profile` (needs `requirements-dev.txt`). Read `profile/rules.json`. It is short and in plain words.
3. **Shadow.** Restart with `PARCHI_MODE=shadow`. The console shows what it would have stopped.
4. **Enforce.** Switch over in the console when you are happy.

Ownership checks work from the first request. Only the step and limit checks need training. All settings are in [`parchi/config.py`](parchi/config.py).

### Tests and measurements

```bash
pip install -r requirements-dev.txt
pytest                            # tests, including 17 that try to get around the guard
python -m bench.train             # watch normal traffic, then learn (a few minutes)
python -m bench.run               # compare five defences
python -m bench.latency           # added delay, over real sockets
python -m bench.model gru         # what the GRU sees on its own
python -m bench.external          # VAmPI and Juice Shop; see the top of that file
```

![The console](docs/images/console.png)

## How it works

| Part | File |
|---|---|
| Reverse proxy | [`parchi/proxy.py`](parchi/proxy.py) |
| Decisions, risk, slips | [`parchi/engine.py`](parchi/engine.py) |
| Whose data is in a reply | [`parchi/identity.py`](parchi/identity.py) |
| IDs in requests and replies | [`parchi/refs.py`](parchi/refs.py) |
| OpenAPI file, or guessing without one | [`parchi/openapi.py`](parchi/openapi.py) |
| Learning rules and training the GRU | [`parchi/learn.py`](parchi/learn.py) |
| Running the GRU in NumPy | [`parchi/sequence.py`](parchi/sequence.py) |
| Redis or in-memory state | [`parchi/store.py`](parchi/store.py) |
| Event log in PostgreSQL or SQLite | [`parchi/events.py`](parchi/events.py) |
| Demo portal with six planted flaws | [`demo/portal.py`](demo/portal.py) |
| Demo site and console | [`web/src`](web/src) |

**Two kinds of learning, two jobs.** Simple statistics find rules a person can read ("confirm only after pay, true in all 356 cases"). Those can block. A small GRU learns which step usually comes next. It only adds weight to other evidence, because on its own it also flags some honest people. We measured that instead of assuming it.

**Two pieces of evidence for a read.** A missing slip alone never blocks a read. The reply must also hold someone else's data. This is what keeps bookmarks and shared links working.

**Privacy.** Names, phone numbers, PANs and the like are kept only as keyed hashes. Event logs hold record numbers and field names, never the leaked values.

**Scaling.** The guard keeps its state in Redis, so several copies can run side by side. Work per request is a few Redis round trips, and does not grow with the number of users.

## What it cannot do

- If a reply does not say whose record it is, the guard cannot be sure. It notes the request, and `PARCHI_UNCLEAR_READS=block` makes it strict.
- Staff who may open anyone's record can still misuse that. The guard learns the role, not the reason.
- Steps and limits come from normal traffic. If attacks were in it, patterns that are "nearly always true" go to a person for review instead of being enforced. In our test with 5% attack sessions, that is what happened to the payment rule.
- Wrong OTP tries are counted per account, so signing in again does not reset them. The real owner of a misused account is locked out of that one step for a while too.
- An app that lists everyone's records to a few early users looks like sharing until at least three people have seen the same item.
- It reads JSON over HTTP. GraphQL, gRPC and file contents are not covered.
- Simulated people are tidier than real ones. Expect some false blocks in real life, and use shadow mode first.

## Earlier work

Learning access rules from traffic is not our invention. [Research from October 2026](https://arxiv.org/html/2611.00738) reports 100% recall with 33.65% false positives on synthetic data. The numbers are not directly comparable, because the traffic differs. [Intelligent API Security Gateway](https://github.com/Pranav-Hirawat/Intelligent_API_Security_Gateway/pull/47) compares a configured owner field on GET requests. Commercial API security products also exist. What we add: checking the reply before blocking, protecting changes with a look first, workflow abuse in the same guard, and pointing to the code to fix.

## Built with

FastAPI, Starlette, httpx, SQLAlchemy, Redis, NumPy, PyTorch, PyJWT, React, Vite and the Anek Latin typeface (SIL Open Font License). Tested against [VAmPI](https://github.com/erev0s/VAmPI) and [OWASP Juice Shop](https://github.com/juice-shop/juice-shop). Written with help from Claude Code.

Nilgaon and everyone in it are invented. Do not point the attack scripts at systems you do not own.

MIT licence.
