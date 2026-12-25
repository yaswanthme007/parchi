# Team Xyrus: Problem and Solution

**Event:** AICUXORA 2027
**Domain:** Cybersecurity
**Official problem (#7):** Behavioural API Business-Logic Abuse and BOLA/IDOR Detection Engine

> Status: built and measured. The product is called **Parchi**. See [README.md](README.md) to run it.

---

## 1. The problem

**Many apps check who you are, but forget to check whether the record you asked for is yours.**

### Example

1. Ravi logs in with his own correct password.
2. He opens his own record: `GET /records/101`.
3. He changes the ID and asks for `GET /records/102`, which belongs to Priya.
4. The server checks "Is Ravi logged in?" He is. It never checks "Does record 102 belong to Ravi?"
5. Ravi sees Priya's private details.

The request can come from the browser, a mobile app or a tool like Postman. The ID can be in the URL or hidden inside the request. The browser is not the problem; the missing check on the server is.

This flaw is called **BOLA** (Broken Object Level Authorization) or **IDOR** (Insecure Direct Object Reference). OWASP ranks BOLA first in its API Security Top 10.

### Related abuse in the same brief

- Skipping a step, such as confirming an order without paying
- Guessing OTPs again and again
- Reusing a one-time coupon

These requests also look valid one at a time. The abuse shows only in the sequence.

---

## 2. Why it matters

| Case | What happened |
|---|---|
| Income Tax e-Filing portal, 2025 | A logged-in user could swap one PAN for another and see other people's Aadhaar and bank details. The portal had over 135 million registered users. The flaw was later fixed. |
| India Post portal, 2025 | Changing an ID exposed other people's Aadhaar and KYC details. The flaw was later fixed. |

**Who is hurt:** citizens and customers whose private data leaks.
**Who needs help:** small teams and public portals with old, vendor-built or fast-changing APIs, where nobody is sure every endpoint has the right check.

---

## 3. Why common protection is not enough

| Protection | What it checks | Gap |
|---|---|---|
| Login, JWT, API key | Who are you? | The attacker is a genuine logged-in user |
| Basic firewall (WAF) | Does the request look malicious? | The request looks normal |
| Rate limiting | Too many requests? | One stolen record still gets through |
| Ownership check in code | Is this record yours? | **The correct fix**, but it must be right on every endpoint |
| Paid API security products | Unusual behaviour | Some detect this, but they are commercial products |

**We do not claim that nobody has solved this.** Our claim: when a developer misses a check, we aim to catch it, block the leak and show where to fix it.

---

## 4. Our solution

A guard that sits between users and an existing API. The app's own code does not change.

**Core question:** *"How did this user get this ID?"*

```text
User  --->  Our guard  --->  Existing API  --->  Database
                |
                +-- ID memory (who was given which ID)
                +-- Response check (whose data is in the reply?)
                +-- Workflow model (are the steps normal?)
                +-- Dashboard (what happened, and how to fix it)
```

### How it works

1. **Remember IDs.** When the server gives a user a list or creates a record for them, the guard notes those IDs for that user.
2. **Question unknown IDs.** If a user asks for an ID they were never given, the request becomes suspicious. It is not blocked on this alone.
3. **Check the reply.** The guard holds the response and looks for another person's identity details. If found, the reply is blocked.
4. **Protect changes.** For edit and delete requests, damage happens before a reply exists. So the guard first looks the record up as that same user. If it is not theirs, the change never reaches the API.
5. **Learn normal steps.** Readable rules are learned from normal traffic per role: which step comes first, which codes are used once, how many wrong tries are normal. A small neural network adds weight when a sequence looks odd.
6. **Respond in proportion.** Alert only, slow down, block, or end the session, depending on risk.
7. **Help fix the cause.** The dashboard names the endpoint that leaked and suggests the missing ownership check.

### Decision table

| Situation | Action |
|---|---|
| ID was given to this user | Allow |
| Unknown ID, reply contains the user's own data | Allow and remember |
| Unknown ID, reply contains another person's data | Block and alert |
| Unknown ID, reply is unclear | Note it and allow, or block if the owner chose the strict setting |
| Unknown ID on edit or delete | Look the record up first, as that user. If it is not theirs, the change never reaches the API |
| Many unknown IDs in a short time | Slow down, then end the session |

### Example alert

> Blocked: this user asked for record 102, which the server never gave them. The reply contained another person's details. `GET /records/{id}` appears to be missing an ownership check.

---

## 5. What is different

- **Two pieces of evidence before blocking a read:** an unknown ID *and* another person's data in the reply. This is meant to reduce false alarms.
- **ID abuse and step-skipping in one tool.**
- **It leads to a fix**, not only an alert.

### Closest existing work

- **arXiv 2611.00738 (October 2026)** also learns access rights from traffic. It reports 100% recall with 33.65% false positives, on simulated data only. It did not measure end-to-end proxy delay or test on OWASP crAPI or VAmPI.
- **Intelligent API Security Gateway (GitHub, PR #47)** compares a configured owner field with the logged-in user. It does not cover edit or delete requests.

We credit both. We measured false alarms and delay, and tested on two open-source vulnerable apps.

---

## 6. Demo (3 minutes)

1. Show a mock citizen portal with fake data.
2. Log in as Ravi and change one ID. Priya's record leaks.
3. Turn the guard on and repeat. The leak is blocked.
4. Run a script that tries many IDs. The session is ended.
5. Try to skip the payment step. It is flagged.
6. Show a normal user working without interruption.
7. Open the dashboard: reason, timeline and suggested fix.

---

## 7. What we measured

| Metric | Result |
|---|---|
| Attacks stopped | 100% of 210 simulated attacks |
| Normal requests blocked | 0 of 3,710 |
| Same guard without the reply check | 27 of 3,710 normal requests blocked |
| Added delay, in-memory store | 4.0 ms typical, 4.9 ms at the 95th percentile |
| VAmPI and Juice Shop, no training | 6 of 6 attacks stopped, 17 of 17 normal actions allowed |

We wrote both the guard and the simulated attacks. Real traffic is messier, so some false blocks should be expected there.

---

## 8. Tech stack

| Part | Tool |
|---|---|
| Guard and demo API | Python, FastAPI |
| ID memory and rate limits | Redis |
| Records and audit log | PostgreSQL |
| Workflow model | PyTorch |
| Dashboard | React |
| Running it all | Docker |

---

## 9. Scope

**Built**
- Mock portal with six planted flaws
- Guard with ID memory, reply check, and protection for changes
- OpenAPI reading, learned rules per role, and a small sequence model
- Slow-down, session ending, shadow mode
- Console with timeline, reasons and suggested code fix
- Automated tests, benchmark, tests on two outside apps

**Not included**
- GraphQL, gRPC and file contents
- Testing real websites
- Real personal data or real government branding

---

## 10. Limits

- Shared records and bookmarked links can look suspicious. Shadow mode and "allow and remember" reduce this.
- The guard needs some normal traffic before it knows users well.
- If a reply has no identity details, the response check cannot decide alone.
- If the app itself lists other people's IDs, the guard may treat them as legitimately given.
- It is a safety net, not a replacement for ownership checks in the code.

---

## 11. Answers for judges

**Isn't login enough?**
No. Login proves who you are. It does not prove the record is yours. A hotel key for room 101 should not open room 102, even for a genuine guest.

**Can't developers just add a check?**
Yes, and they should. But one missed endpoint can expose everyone. We catch the missed one and show where to fix it.

**Don't tools already exist?**
Yes, including paid ones. We focus on small teams and public portals, on fewer false alarms, and on pointing to the fix.

**Is this really new?**
Learning access from traffic is not new, and we cite earlier work. Our contribution is checking the reply before blocking, joined with workflow detection and fix guidance.

---

## 12. Scoring fit

| Criterion | Weight | How we address it |
|---|---|---|
| Innovation and novelty | 30% | Two-evidence blocking plus workflow model |
| Technical execution | 25% | Working proxy, clean code, tests, measured results |
| Feasibility and impact | 25% | Real Indian cases, no change to the app's code |
| UX and presentation | 20% | Clear before-and-after demo, plain-language alerts |

---

## 13. Sources

- Official brief: https://aicuxora.incuxai.com/explore/cybersecurity/problems/7
- Official rubric: https://aicuxora.incuxai.com/guidelines#evaluation
- Income Tax portal flaw: https://the420.in/income-tax-portal-data-leak-idor-vulnerability-fixed-cert-in/
- India Post portal flaw: https://www.biometricupdate.com/202502/indian-post-office-portal-vulnerabilities-expose-aadhaar-data-details
- Closest paper: https://arxiv.org/html/2611.00738
- Closest open-source work: https://github.com/Pranav-Hirawat/Intelligent_API_Security_Gateway/pull/47
