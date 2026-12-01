# Vloody Phase 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bonus balances per currency, deposit bonus and deposit-based referral, separate 1x wagering, linked-account anti-fraud, payout stop-crane, UI and admin for all of it.

**Architecture:** Extend the phase-1 money core in `bot/vloody.py`: `_move` gains a `bucket` ("main"|"bonus") and keeps the atomic conditional UPDATE; a single `debit_stake(user, cur, amount)` splits bonus-first and returns `(bonus_part, main_part)`; deposit crediting goes through one `credit_deposit(user, cur, amount, ref, title)` that applies counters, the TON bonus and the referral. Identity signals (IP, device fingerprint) are captured in a before_request hook.

**Tech Stack:** Python 3.12, Flask, SQLAlchemy 2.0.45 (SQLite; PostgreSQL-safe SQL), vanilla JS; tests are scripts under `tests/` run by `PYTHONIOENCODING=utf-8 .venv/Scripts/python tests/run_all.py`.

**Spec:** `docs/superpowers/specs/2026-11-21-vloody-phase2-design.md`

## Global Constraints

- VLD integer; VDT integer milli (1 VDT = 1000). No VLD↔VDT conversion anywhere.
- New columns: `users.vld_bonus, vdt_bonus, vld_deposited, vld_wagered, vdt_deposited, vdt_wagered` (INTEGER DEFAULT 0), `users.reg_ip, last_ip` (VARCHAR(64)), `users.device_fp` (VARCHAR(64)), `users.payout_flagged_at` (DATETIME); `ledger.bucket` (VARCHAR(5) DEFAULT 'main'); `pool_entries.bonus_amount` (INTEGER DEFAULT 0). All via `ensure_columns`.
- Bonus: TON deposit +5% floor to `vdt_bonus`; Stars no bonus. Referral 5% floor of each friend deposit to referrer's bonus of that currency. Old 1%-of-stakes referral removed (`REF_RATE` gone from `_finish`).
- Bonus spendable only on stakes in its currency; never withdrawn, never transferred.
- Stake debits bonus first. `wagered += main_part`; refund restores each part to its bucket and `wagered -= main_part`.
- Withdraw/transfer of currency C allowed only when `C_wagered >= C_deposited`; error text: "Сначала отыграй депозит: поставь ещё {fmt_cur(rest)} в раундах".
- Linked accounts (controller ruling after the final review): same non-empty `device_id` (random 32-hex id the Mini App keeps in Telegram CloudStorage/localStorage, header `X-Device-Id`), OR same non-empty `device_fp` AND a shared linkable IP (`reg_ip`/`last_ip`, public global only: `ipaddress.is_global`, minus CGNAT 100.64.0.0/10), OR a referral link either way. IP alone or fp alone never links. Refused stakes are logged (log.info, both ids + matched signal). Stake in a round whose organizer is you or linked → 400 "Нельзя ставить в раунде связанного аккаунта".
- Referral bonus skipped when the friend and referrer are the same device (`linked_by_device`: same `device_id`, or same fp + shared linkable IP; referral link itself obviously excluded from that check). `/api/referral/bind` only within 24 h of registration and before any deposit (deposited counters 0, no `deposit` ledger rows), never as a cycle.
- Stop-crane: 4th payout request within 60 minutes → 429 "Слишком много заявок на вывод — попробуй через час", set `payout_flagged_at`.
- IP: use the rightmost `X-Forwarded-For` value (the one appended by our single local proxy hop; everything left of it is client-controlled) only when `request.remote_addr` is 127.0.0.1/::1, validated as an IP, else `remote_addr`; fingerprint header `X-Device-Fp` (hex, ≤64 chars, else ignored).
- Every ledger write keeps a unique ref where the operation can repeat (deposits, referral: `ref:<deposit_ref>`).
- Russian UI text; both themes; phone + desktop. Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; stage only changed files.
- A live dev server shares the SQLite DB: never restart it from a task, never delete non-test data.

## Review Focus

1. A bonus unit must never reach a withdrawal, a transfer, or the other currency — including via cancel/refund, organizer cancel, admin refund.
2. Refund after a mixed bonus/main stake restores exactly the same split and rolls `wagered` back.
3. Referral bonus credited once per deposit (Stars charge replay, TON hash replay) and never for linked accounts.
4. Two concurrent stakes or withdrawals still cannot overspend main or bonus (atomic UPDATE per bucket).
5. Wager gate cannot be bypassed via transfer to an alt, organizer cancel, or admin refund.

---

### Task 1: Buckets, counters, stake split, refunds

**Files:** `models.py`, `bot/vloody.py` (`_move`, `move_vld`, `move_vdt`, `_place`, `_refund_all`, `profile_dict`), `tests/phase2test.py` (new; add to `SUITES`), adapt existing suites where stakes/refunds are asserted.

**Interfaces — Produces:**
- `_move(..., bucket="main")`; `move_vld/move_vdt(user, amount, kind, title, ref=None, bucket="main")`.
- `debit_stake(user, cur, amount, kind, title) -> (bonus_part, main_part)` — atomic per bucket; raises `Refused("Недостаточно VLD/VDT")` if bonus+main < amount; increments `<cur>_wagered` by `main_part` atomically.
- `PoolEntry.bonus_amount`; `_refund_all` returns bonus to bonus bucket, main to main, `wagered -= main_part`.
- `profile_dict["balances"]` unchanged (main); new `"bonus": {"VLD","VDT"}`, `"wager": {"VLD": {"deposited","wagered","left"}, "VDT": {...}}`.
- [ ] Failing tests: stake 100 with bonus 30/main 200 → bonus 0, main 130, wagered 70, entry.bonus_amount 30; cancel → bonus 30, main 200, wagered 0; overspend (bonus+main < amount) → 400, nothing changed; LedgerTx rows carry bucket; profile exposes bonus and wager.
- [ ] Implement; phase2test + run_all pass; commit `feat: бонусные балансы и счётчики отыгрыша`.

### Task 2: Deposits, +5% TON bonus, deposit referral, identity capture

**Files:** `bot/vloody.py` (Stars successful_payment, demo topup, `_credit_ton`, ton demo-pay, remove REF_RATE use in `_finish`, referral texts/`profile_dict.referral`), `bot/auth.py` or vloody before_request (IP/fp capture), `bot/cases.py` (`reg_ip` on creation), tests.

**Interfaces — Produces:**
- `client_ip() -> str|None`, `capture_identity(user)` (sets reg_ip once, last_ip, device_fp; writes at most once per minute per user).
- `linked(a: User, b: User) -> bool` (device_id / fp+linkable IP / referral, as in Global Constraints) — Task 3 uses it; `link_signal(a, b)` names the matched signal.
- `credit_deposit(user, cur, amount, ref, title)`: main += amount (kind "deposit"), `<cur>_deposited += amount`, TON bonus 5% (kind "deposit_bonus", bucket bonus, ref `<ref>:bonus`), referral 5% to referrer bonus (kind "referral", bucket bonus, ref `<ref>:ref`) unless same device (`linked_by_device`) or referrer banned; friend and referrer locked in id order.
- `profile_dict.referral`: `rate` 0.05, `earned` per currency from ledger kind referral (bonus bucket).
- [ ] Failing tests: TON 2 TON → main +2000, bonus +100, deposited +2000; Stars 100 → main +100, bonus 0; referral friend Stars 200 → referrer vld_bonus +10 once (replay same charge → no second credit); same IP or same fp → no referral; `_finish` no longer pays any referral; XFF honoured only from 127.0.0.1.
- [ ] Implement; tests pass; commit `feat: бонус +5% к TON и рефералка 5% от депозитов`.

### Task 3: Wager gate, transfers, linked-account stake ban, stop-crane

**Files:** `bot/vloody.py` (`payout_request`, `transfer`, `_stake_guard`/stake paths, admin payouts list shows flag), tests including `tests/concurrencytest.py` additions.

**Interfaces — Consumes:** Task 1 counters, Task 2 `linked()`. **Produces:** error texts per Global Constraints; `admin` user/payout rows expose `payout_flagged_at`, `linked_ids` (up to 10).
- [ ] Failing tests: deposit 300 VLD then payout 275 → 400 wager error; after staking 300 (main) → payout allowed; organizer payout received counts as withdrawable without wager; transfer blocked until wagered; bonus never moves on transfer/payout; stake into linked organizer's round (same device_id; same fp + shared public IP; referral link) → 400, while fp-only / IP-only / private-IP matches may stake; 4th payout within an hour → 429 and flag set; concurrent two stakes with bonus+main exactly covering one → one succeeds.
- [ ] Implement; tests pass; commit `feat: отыгрыш 1x, связанные аккаунты, стоп-кран выводов`.

### Task 4: Frontend and admin

**Files:** `templates/vloody.html`, `static/js/vloody.js`, CSS files as needed, `templates/admin.html`, README economy section.
- [ ] JS computes the device fingerprint once (SHA-256 via `crypto.subtle` of platform|screen|dpr|tz|lang|ua, hex) and sends `X-Device-Fp` on every API call.
- [ ] Balance chips/profile show bonus under each currency ("+N бонус"); profile wager card: progress bar per currency and "Отыграй ещё N, чтобы вывести" / "Вывод доступен".
- [ ] Payout and transfer modals: disabled with the wager hint when not wagered; amounts use main balance only.
- [ ] Stake/bid/vault confirm shows "из бонуса X · с баланса Y" split preview.
- [ ] TON top-up shows "+5% бонусом"; referral card text "5% от каждого пополнения друга — бонусом на ставки".
- [ ] Admin: user card shows bonuses, deposited/wagered, reg/last IP, linked accounts, stop-crane flag; payouts list marks flagged users.
- [ ] `node --check`, run_all pass; controller checks UI visually; commit `feat: интерфейс бонусов и отыгрыша`.
