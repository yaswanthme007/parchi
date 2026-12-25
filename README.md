# Parchi

**An API guard that asks one question: how did you get this ID?**

A *parchi* is the paper slip you need at an Indian counter. No slip, no record.

Team Xyrus, AICUXORA 2027. Domain: Cybersecurity, problem 7, *Behavioural API Business-Logic Abuse and BOLA/IDOR Detection Engine*.

## The problem

Ravi signs in to an online shop with his own password and opens his order at `/orders/1001`. He changes the number to `1150` and sees a stranger's name, phone and home address. The app checked *who he is*. It never checked *whether order 1150 is his*.

This flaw is called BOLA or IDOR. It is [first in the OWASP API Security Top 10](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/). In 2025 it was [found in India's Income Tax e-filing portal](https://the420.in/income-tax-portal-data-leak-idor-vulnerability-fixed-cert-in/) and in an [India Post portal](https://www.biometricupdate.com/202502/indian-post-office-portal-vulnerabilities-expose-aadhaar-data-details). Login, firewalls and rate limits do not stop it, because every request looks normal.

The real fix is an ownership check on every endpoint. Parchi is for the one that somebody forgot. It stops the leak now, and shows the team which code to fix.

![A stranger's order is refused](docs/images/held.png)

## What it does

Parchi sits in front of an existing API. The app's code does not change.

| Situation | What Parchi does |
|---|---|
| The app showed that this ID is theirs, or they created it | Lets it through |
| The app listed it for them, but it belongs to someone else (a shared parcel) | They may look, not change. The list is asked again each time, so withdrawn sharing stops at once. |
| The ID was only mentioned somewhere, such as a public "just bought" list | Counts as a hint, not as permission. The reply decides. |
| No slip, but the reply is about them | Lets it through and writes a slip. Old bookmarks keep working. |
| No slip, and the reply is about someone else | Holds it back and answers "Not found", like an order that does not exist |
| A change without proof | Looks the order up first, as that user. If it is not theirs, the app never sees the change. |
| A step is skipped, a coupon is reused, an OTP is being guessed, or a customer calls a staff-only action | Stops it, using rules it learned from normal traffic |
| The same session keeps trying | Slows it down, then signs it out |

It covers the whole brief: OpenAPI ingestion, learned per-role sequences, object ownership tracking, coupon, OTP, checkout and staff-action abuse, risk-based limits, session revocation, shadow mode, and a visual timeline.

![Architecture](docs/architecture.svg)

The [design deck](docs/Parchi-deck.pdf) covers the same ground in ten slides.

## Results

All numbers come from the scripts in [`bench/`](bench) and are saved in [`docs/results/`](docs/results).

### On our own demo apps

Simulated traffic: 450 honest sessions for each app. The guard learned from 32 customers and 4 staff, and was tested on 18 other people, who also did things nobody did while it was learning. All defences got the same scripted sessions.

| Defence | Shop: attacks stopped | Shop: honest requests blocked | Town: attacks stopped | Town: honest requests blocked |
|---|---|---|---|---|
| No guard | 0% | 0 of 4,913 | 0% | 0 of 3,610 |
| Rate limit only (60 a minute) | 0% | 0 of 4,913 | 0% | 0 of 3,610 |
| Learned steps only | 44.4% | 0 of 4,913 | 42.9% | 0 of 3,610 |
| Ownership only, before any learning | 55.6% | 205 of 4,912 (4.17%) | 57.1% | 108 of 3,606 (3.00%) |
| Everything except the reply check | 88.9% | 14 of 4,913 (0.28%) | 100% | 9 of 3,610 (0.25%) |
| **Parchi, everything together** | **100%** | **0 of 4,913** | **100%** | **0 of 3,610** |

**What counts as an attack.** One attack session is one login that tries one kind of attack. The shop has 9 kinds and the town has 7, with 30 sessions of each, so 270 and 210. A session counts as stopped if the attacker got nothing. OTP guessing counts as stopped if at most 10 of 40 guesses were answered.

We wrote both the guard and the attacks, so read 100% as "it does what we designed it to do", not as a promise about real traffic.

### On two apps we did not write

VAmPI and OWASP Juice Shop, with no training and no settings: 6 of 6 attacks that work on the bare apps were stopped, and 17 of 17 normal actions went through. The CI job repeats this on every push, and fails if a single check goes wrong. It passed on the final code.

### Speed

| Request | Added, typical | Added, 95th percentile |
|---|---|---|
| Reading an order | 1.8 ms | 2.0 ms |
| Changing an order | 1.7 ms | 1.9 ms |

Measured on a laptop over real sockets, with the in-memory store. With 16 requests at once, the guarded shop answered 556 requests a second, against 788 without the guard. One guard process was used. CI measures the delay with Redis on Linux.

### What the neural network adds

We switched every other check off and only watched what the GRU noticed in the shop.

| What the model sees | Attack sessions noticed | Of the 30 that only read other people's orders | Honest sessions flagged |
|---|---|---|---|
| Endpoint names only | 60 of 90 | 0 | 40 of 150 |
| Endpoint names, plus how each ID was obtained | 90 of 90 | 30 | 38 of 150 |

Telling the model about the relationship between the user and the ID is what lets it see BOLA. But it also flags honest people, mostly those doing something new. That is why it may only add weight to other evidence and never blocks alone.

## Try it

You need Python 3.11 or newer and Node 20.19 or newer.

```bash
git clone https://github.com/yaswanthme007/parchi.git && cd parchi
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cd web && npm ci && npm run build && cd ..
uvicorn demo.bundle:app --port 8000
```

Open <http://localhost:8000>. Every browser tab gets its own private copy of a made-up shop. Open order 1150 with the guard off, then on. Run the attack scripts. Press **Forget everything**, see an attack get through, then let the guard learn from 400 honest visits and try again. The town portal is a second app behind the same guard.

Or with Docker: `docker build -t parchi . && docker run -p 7860:7860 parchi`

### In front of a real API

`docker compose up --build` starts the shop, the guard, Redis and PostgreSQL as separate services. The guard is on port 8080 and the console on 8090. For your own API:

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

Ownership checks work from the first request. Order, role and limit checks need training. All settings are in [`parchi/config.py`](parchi/config.py).

**What is learned and what is set by hand.** Learned: step order, one-time codes, the wrong-try limit, staff-only actions and usual next steps. Set by hand: the risk points and the two limits, 60 to slow a session down and 100 to end it. One try at a stranger's order adds 45 points, so the second slows a session and the third ends it. Points halve over time.

### Tests and measurements

```bash
pip install -r requirements-dev.txt
pytest                            # 80 tests
python -m bench.train shop        # watch normal traffic, then learn (a few minutes)
python -m bench.run               # compare six defences on both apps, about a minute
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
| Online shop with six planted flaws | [`demo/shop.py`](demo/shop.py) |
| Town portal, the second example | [`demo/portal.py`](demo/portal.py) |
| Demo site and console | [`web/src`](web/src) |

**Two kinds of learning, two jobs.** Simple statistics find rules a person can read ("confirm only after pay", "only support accounts give refunds"). Those can block. A small GRU learns which step usually comes next. It only adds weight to other evidence, because on its own it also flags some honest people. We measured that instead of assuming it.

**Two pieces of evidence for a read.** A missing slip alone never blocks a read. The reply must also hold someone else's data. This is what keeps bookmarks and shared links working.

**Privacy.** Names, phone numbers, PANs and the like are kept only as keyed hashes. Two equal values give the same hash, so the guard can compare them without storing or decrypting anything. Event logs hold record numbers and field names, never the leaked values.

**Scaling.** The guard keeps its state in Redis, so several copies can run side by side. Work per request is a few Redis round trips, and does not grow with the number of users.

## What it cannot do

- If a reply does not say whose record it is, the guard cannot be sure. It notes the request, and `PARCHI_UNCLEAR_READS=block` makes it strict.
- Staff who may open anyone's record can still misuse that. The guard learns the role, not the reason.
- Steps and limits come from normal traffic. If attacks were in it, patterns that are "nearly always true" go to a person for review instead of being enforced. In our test with 6% attack sessions, that is what happened to the payment and refund rules. The coupon rule was not learned at all.
- A 4-digit OTP can be guessed by luck. The guard leaves about 7 tries out of 10,000 codes in ten minutes.
- Roles come from the login token, so the app must sign its tokens. Give the guard the key with `PARCHI_JWT_KEY` to let it check them.
- Wrong OTP tries are counted per account, so signing in again does not reset them. The real owner of a misused account is locked out of that one step for a while too.
- If the app mentions an ID and its record names no owner, the guard cannot tell a careless mention from a real one.
- It reads JSON over HTTP. GraphQL, gRPC and file contents are not covered.
- Simulated people are tidier than real ones. Expect some false blocks in real life, and use shadow mode first.

## Earlier work

Learning access rules from traffic is not our invention. [Research from October 2026](https://arxiv.org/html/2611.00738) reports 100% recall with 33.65% false positives on synthetic data. The numbers are not directly comparable, because the traffic differs. [Intelligent API Security Gateway](https://github.com/Pranav-Hirawat/Intelligent_API_Security_Gateway/pull/47) compares a configured owner field on GET requests. Commercial API security products also exist. What we add: checking the reply before blocking, protecting changes with a look first, workflow abuse in the same guard, and pointing to the code to fix.

## Built with

FastAPI, Starlette, httpx, SQLAlchemy, Redis, NumPy, PyTorch, PyJWT, React, Vite and the Anek Latin typeface (SIL Open Font License). Tested against [VAmPI](https://github.com/erev0s/VAmPI) and [OWASP Juice Shop](https://github.com/juice-shop/juice-shop). Written with help from Claude Code.

Nilgaon, its shop and everyone in them are invented. Do not point the attack scripts at systems you do not own.

MIT licence.
