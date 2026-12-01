"""Этап 2: задача 1 — бонусный и основной карманы, ставка «сначала бонус», отыгрыш, возвраты;
задача 2 — депозиты, +5% к TON, рефералка 5% от депозитов, IP и отпечаток устройства;
задача 3 — отыгрыш 1x перед выводом и переводом, запрет ставок в раундах связанных аккаунтов, стоп-кран."""
import hashlib, hmac, json, os, sys, time
from urllib.parse import urlencode

os.environ.update(BOT_TOKEN="123456:TEST-TOKEN-not-real", SECRET_KEY="x" * 32, DEMO_MODE="",
                  RELAY_SECRET="relay-s", ADMIN_SECRET="admin-s", RATE_LIMIT="100000")
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from app import app                                            # noqa: E402
from models import db, User, LedgerTx, GiftItem, Pool, PoolEntry  # noqa: E402
from bot import vloody                                         # noqa: E402

IDS = {"unit": 990002001, "org": 990002010, "p1": 990002011, "p2": 990002012, "p3": 990002013}
ADMIN = {"X-Admin-Secret": "admin-s"}
FIELDS = ("stars_balance", "vdt_balance", "vld_bonus", "vdt_bonus",
          "vld_deposited", "vld_wagered", "vdt_deposited", "vdt_wagered")
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, detail if not cond or detail != "" else "")


def hdr(who):
    fields = {"auth_date": str(int(time.time())),
              "user": json.dumps({"id": IDS[who], "first_name": who.title(), "username": f"p2_{who}"})}
    chk = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", os.environ["BOT_TOKEN"].encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, chk.encode(), hashlib.sha256).hexdigest()
    return {"X-Telegram-Init-Data": urlencode(fields)}


def setu(who, **kw):
    with app.app_context():
        x = User.query.filter_by(telegram_id=IDS[who]).first()
        base = {f: 0 for f in FIELDS}
        base.update(kw)
        for k, v in base.items():
            setattr(x, k, v)
        db.session.commit()


def getu(who):
    with app.app_context():
        x = User.query.filter_by(telegram_id=IDS[who]).first()
        return {f: getattr(x, f) or 0 for f in FIELDS}


def uid(who):
    with app.app_context():
        return User.query.filter_by(telegram_id=IDS[who]).first().id


c = app.test_client()
for who in IDS:
    c.get("/api/profile", headers=hdr(who))

_n = [0]


def new_pool(mode="wheel", currency="VLD", min_stake=10, **extra):
    _n[0] += 1
    g = c.post("/api/relay/gift-deposit", headers={"X-Relay-Secret": "relay-s"},
               json={"telegram_id": IDS["org"], "name": "P2 Gift", "tg_gift_id": f"p2-{_n[0]}-{time.time()}"}
               ).get_json()["gift"]["id"]
    body = {"mode": mode, "gift_id": g, "min_stake": min_stake, "currency": currency, **extra}
    if mode != "vault":
        body.setdefault("duration_min", 15)
    r = c.post("/api/pools", headers=hdr("org"), json=body)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["id"]


setu("org", vdt_balance=10000)

# ================================================================== 1. _move с карманом
setu("unit", stars_balance=50, vdt_balance=0)
with app.app_context():
    u = User.query.filter_by(telegram_id=IDS["unit"]).first()
    vloody.move_vld(u, 25, "t", "t", bucket="bonus")
    vloody.move_vdt(u, 700, "t", "t", bucket="bonus")
    db.session.commit()
    rows = LedgerTx.query.filter_by(user_id=u.id).order_by(LedgerTx.id.desc()).limit(2).all()
    check("move_vld bucket=bonus меняет vld_bonus, а не основной", u.vld_bonus == 25 and u.stars_balance == 50,
          (u.vld_bonus, u.stars_balance))
    check("move_vdt bucket=bonus меняет vdt_bonus", u.vdt_bonus == 700 and (u.vdt_balance or 0) == 0,
          (u.vdt_bonus, u.vdt_balance))
    check("проводки бонуса помечены bucket=bonus", [r.bucket for r in rows] == ["bonus", "bonus"],
          [r.bucket for r in rows])
    vloody.move_vld(u, -5, "t", "t")
    db.session.commit()
    last = LedgerTx.query.filter_by(user_id=u.id).order_by(LedgerTx.id.desc()).first()
    check("по умолчанию карман main", last.bucket == "main" and u.stars_balance == 45 and u.vld_bonus == 25,
          (last.bucket, u.stars_balance, u.vld_bonus))
    try:
        vloody.move_vld(u, -26, "t", "t", bucket="bonus")
        refused = None
    except vloody.Refused as e:
        refused = str(e)
        db.session.rollback()
    check("бонус не уходит в минус: Refused «Недостаточно VLD»", refused == "Недостаточно VLD", refused)
    u = User.query.filter_by(telegram_id=IDS["unit"]).first()
    check("после отказа бонус цел", u.vld_bonus == 25, u.vld_bonus)
    try:
        vloody.move_vld(u, 1, "t", "t", bucket="gold")
        bad = False
    except ValueError:
        bad = True
        db.session.rollback()
    check("неизвестный карман — ValueError", bad)

# ================================================================== 2. debit_stake напрямую
setu("unit", stars_balance=10, vld_bonus=50, vdt_balance=500, vdt_bonus=0)
with app.app_context():
    u = User.query.filter_by(telegram_id=IDS["unit"]).first()
    parts = vloody.debit_stake(u, "VLD", 40, "stake", "t")
    check("debit_stake: всё из бонуса", parts == (40, 0), parts)
    parts = vloody.debit_stake(u, "VLD", 15, "stake", "t")
    check("debit_stake: остаток бонуса + основной", parts == (10, 5), parts)
    parts = vloody.debit_stake(u, "VDT", 300, "stake", "t")
    check("debit_stake VDT без бонуса — с основного", parts == (0, 300), parts)
    db.session.commit()
    check("debit_stake: wagered копит только основную часть",
          u.vld_wagered == 5 and u.vdt_wagered == 300 and u.stars_balance == 5 and u.vld_bonus == 0,
          (u.vld_wagered, u.vdt_wagered, u.stars_balance, u.vld_bonus))
    try:
        vloody.debit_stake(u, "VLD", 6, "stake", "t")
        refused = None
    except vloody.Refused as e:
        refused = str(e)
        db.session.rollback()
    check("debit_stake сверх bonus+main — Refused", refused == "Недостаточно VLD", refused)
    u = User.query.filter_by(telegram_id=IDS["unit"]).first()
    check("после отказа debit_stake ничего не изменилось",
          (u.stars_balance, u.vld_bonus, u.vld_wagered) == (5, 0, 5), (u.stars_balance, u.vld_bonus, u.vld_wagered))

# ================================================================== 3. ставка в колесе: бонус 30 / основной 200 → ставка 100
setu("p1", stars_balance=200, vld_bonus=30)
pid = new_pool("wheel", "VLD")
r = c.post(f"/api/pools/{pid}/stake", headers=hdr("p1"), json={"amount": 100})
check("ставка 100 при бонусе 30 и основном 200 — 200", r.status_code == 200, (r.status_code, r.get_json()))
s = getu("p1")
check("после ставки: бонус 0, основной 130, wagered 70",
      (s["vld_bonus"], s["stars_balance"], s["vld_wagered"]) == (0, 130, 70), s)
with app.app_context():
    e = PoolEntry.query.filter_by(pool_id=pid, user_id=uid("p1")).first()
    check("entry.amount 100, bonus_amount 30", e and (e.amount, e.bonus_amount) == (100, 30),
          e and (e.amount, e.bonus_amount))
    rows = LedgerTx.query.filter_by(user_id=uid("p1"), kind="stake").order_by(LedgerTx.id).all()
    check("две проводки ставки: бонус −30 и основной −70",
          sorted((x.bucket, x.amount) for x in rows) == [("bonus", -30), ("main", -70)],
          [(x.bucket, x.amount) for x in rows])
    check("банк раунда = 100", db.session.get(Pool, pid).bank == 100, db.session.get(Pool, pid).bank)
body = r.get_json() or {}
check("ответ ставки отдаёт bonus", body.get("bonus") == {"VLD": 0, "VDT": 0}, body.get("bonus"))

# ================================================================== 4. перерасход: бонус + основной < ставки
setu("p2", stars_balance=50, vld_bonus=20)
r = c.post(f"/api/pools/{pid}/stake", headers=hdr("p2"), json={"amount": 100})
check("ставка сверх bonus+main — 400", r.status_code == 400, r.status_code)
check("ошибка «Недостаточно VLD»", (r.get_json() or {}).get("error") == "Недостаточно VLD", r.get_json())
s = getu("p2")
check("после отказа ничего не изменилось", (s["stars_balance"], s["vld_bonus"], s["vld_wagered"]) == (50, 20, 0), s)
with app.app_context():
    check("ставки p2 нет, банк по-прежнему 100",
          PoolEntry.query.filter_by(pool_id=pid, user_id=uid("p2")).count() == 0
          and db.session.get(Pool, pid).bank == 100)
    check("проводок p2 нет", LedgerTx.query.filter_by(user_id=uid("p2"), kind="stake").count() == 0)

# бонус + основной покрывают ровно: проходит (раньше отсекалось проверкой одного основного)
setu("p2", stars_balance=50, vld_bonus=50)
r = c.post(f"/api/pools/{pid}/stake", headers=hdr("p2"), json={"amount": 100})
check("бонус 50 + основной 50 = ставка 100 — проходит", r.status_code == 200, (r.status_code, r.get_json()))
s = getu("p2")
check("p2: всё по нулям, wagered 50", (s["stars_balance"], s["vld_bonus"], s["vld_wagered"]) == (0, 0, 50), s)

# ================================================================== 5. аварийная отмена: каждый карман — обратно
setu("p2", stars_balance=0, vld_bonus=0, vld_wagered=20)     # wagered < основной части ставки (50)
r = c.post(f"/api/admin/pools/{pid}/refund", headers=ADMIN)
check("аварийная отмена — 200", r.status_code == 200, r.status_code)
check("возвращено 200 всего", (r.get_json() or {}).get("refunded") == 200, r.get_json())
s = getu("p1")
check("p1 после отмены: бонус 30, основной 200, wagered 0",
      (s["vld_bonus"], s["stars_balance"], s["vld_wagered"]) == (30, 200, 0), s)
s = getu("p2")
check("p2 после отмены: бонус 50, основной 50, wagered не ниже 0",
      (s["vld_bonus"], s["stars_balance"], s["vld_wagered"]) == (50, 50, 0), s)
with app.app_context():
    rows = LedgerTx.query.filter_by(user_id=uid("p1"), kind="refund").all()
    check("возврат p1: бонус +30 и основной +70 отдельными проводками",
          sorted((x.bucket, x.amount) for x in rows) == [("bonus", 30), ("main", 70)],
          [(x.bucket, x.amount) for x in rows])
    check("у проводок возврата уникальные ref", all(x.ref for x in rows) and len({x.ref for x in rows}) == len(rows))

# ================================================================== 6. VDT-аукцион: бонус VDT и только VDT
setu("p3", stars_balance=1000, vld_bonus=1000, vdt_balance=500, vdt_bonus=200)
aid = new_pool("auction", "VDT", min_stake=100)
r = c.post(f"/api/pools/{aid}/bid", headers=hdr("p3"), json={"amount": 600})
check("VDT-ставка 600 (бонус 200 + основной 400) — 200", r.status_code == 200, (r.status_code, r.get_json()))
s = getu("p3")
check("VDT: бонус 0, основной 100, vdt_wagered 400; VLD не тронут",
      (s["vdt_bonus"], s["vdt_balance"], s["vdt_wagered"], s["stars_balance"], s["vld_bonus"], s["vld_wagered"])
      == (0, 100, 400, 1000, 1000, 0), s)
r = c.post(f"/api/pools/{aid}/bid", headers=hdr("p3"), json={"amount": 200})
check("VDT-ставка сверх VDT-карманов — 400 «Недостаточно VDT» (VLD-бонус не помогает)",
      r.status_code == 400 and (r.get_json() or {}).get("error") == "Недостаточно VDT", (r.status_code, r.get_json()))
r = c.post(f"/api/admin/pools/{aid}/refund", headers=ADMIN)
s = getu("p3")
check("VDT-отмена: бонус 200, основной 500, wagered 0",
      (s["vdt_bonus"], s["vdt_balance"], s["vdt_wagered"]) == (200, 500, 0), s)

# ================================================================== 7. сейф тоже через debit_stake
setu("p3", vld_bonus=10)
vid = new_pool("vault", "VLD", min_stake=10, vault_max=25)
with app.app_context():
    sec = json.loads(db.session.get(Pool, vid).cfg)["secret"]
r = c.post(f"/api/pools/{vid}/vault", headers=hdr("p3"), json={"number": 1 if sec != 1 else 2})
check("сейф: попытка на одном бонусе — 200", r.status_code == 200, (r.status_code, r.get_json()))
s = getu("p3")
check("сейф: бонус 0, основной 0, wagered 0", (s["vld_bonus"], s["stars_balance"], s["vld_wagered"]) == (0, 0, 0), s)
with app.app_context():
    e = PoolEntry.query.filter_by(pool_id=vid, user_id=uid("p3")).first()
    check("сейф: bonus_amount = 10", e and e.bonus_amount == 10, e and e.bonus_amount)
c.post(f"/api/admin/pools/{vid}/refund", headers=ADMIN)
check("сейф: возврат в бонус", getu("p3")["vld_bonus"] == 10, getu("p3"))

# ================================================================== 8. профиль
setu("p1", stars_balance=200, vld_bonus=30, vdt_balance=5000, vdt_bonus=250,
     vld_deposited=300, vld_wagered=120, vdt_deposited=2000, vdt_wagered=2500)
p = c.get("/api/profile", headers=hdr("p1")).get_json()
check("profile.balances — только основной", p.get("balances") == {"VLD": 200, "VDT": 5000}, p.get("balances"))
check("profile.bonus", p.get("bonus") == {"VLD": 30, "VDT": 250}, p.get("bonus"))
check("profile.wager", p.get("wager") == {"VLD": {"deposited": 300, "wagered": 120, "left": 180},
                                          "VDT": {"deposited": 2000, "wagered": 2500, "left": 0}}, p.get("wager"))

# ================================================================== ЗАДАЧА 2: депозиты, +5% TON, рефералка, IP/отпечаток
from models import TonDeposit                                  # noqa: E402
IDS.update({"r1": 990002101, "f1": 990002102, "s1": 990002103, "s2": 990002104, "x1": 990002105})
T2_REFS = []          # точные ref всех депозитных проводок задачи 2 — для уборки


def ip_hdr(who, ip=None, fp=None):
    h = hdr(who)
    if ip:
        h["X-Forwarded-For"] = ip
    if fp is not None:
        h["X-Device-Fp"] = fp
    return h


def ident(who):
    with app.app_context():
        x = User.query.filter_by(telegram_id=IDS[who]).first()
        return (x.reg_ip, x.last_ip, x.device_fp)


def fresh_ident():
    getattr(vloody, "_ident_seen", {}).clear()     # снимаем поминутный троттлинг между шагами теста


def stars_pay(who, stars, charge):
    T2_REFS.extend([charge, charge + ":bonus", charge + ":ref"])
    with app.app_context():
        return vloody.handle_payment_update({"message": {
            "from": {"id": IDS[who]}, "chat": {"id": IDS[who], "type": "private"},
            "successful_payment": {"currency": "XTR", "total_amount": stars,
                                   "telegram_payment_charge_id": charge}}})


def ton_pay(who, nano, tx_hash):
    T2_REFS.extend([f"ton:{tx_hash}", f"ton:{tx_hash}:bonus", f"ton:{tx_hash}:ref"])
    with app.app_context():
        dep = TonDeposit(user_id=uid(who), comment="p2t" + os.urandom(6).hex(), created_at=vloody.now())
        db.session.add(dep)
        db.session.flush()
        try:
            vloody._credit_ton(dep, nano, tx_hash)
            db.session.commit()
            return True
        except Exception as e:                     # noqa: BLE001 — повтор того же хеша
            db.session.rollback()
            return type(e).__name__


def rows(who, **flt):
    with app.app_context():
        return [(x.kind, x.bucket, x.amount, x.currency, x.ref)
                for x in LedgerTx.query.filter_by(user_id=uid(who), **flt).order_by(LedgerTx.id).all()]


RUN = str(time.time_ns())

# ---- 9. client_ip: X-Forwarded-For только от локального прокси
with app.test_request_context("/api/profile", environ_base={"REMOTE_ADDR": "127.0.0.1"},
                              headers={"X-Forwarded-For": "203.0.113.7"}):
    check("XFF от 127.0.0.1: берём адрес, дописанный прокси", vloody.client_ip() == "203.0.113.7", vloody.client_ip())
with app.test_request_context("/api/profile", environ_base={"REMOTE_ADDR": "127.0.0.1"},
                              headers={"X-Forwarded-For": "6.6.6.6, 203.0.113.7"}):
    check("подставленный клиентом префикс XFF игнорируется — берём самый правый",
          vloody.client_ip() == "203.0.113.7", vloody.client_ip())
with app.test_request_context("/api/profile", environ_base={"REMOTE_ADDR": "127.0.0.1"},
                              headers={"X-Forwarded-For": "203.0.113.7, junk"}):
    check("мусор в самом правом XFF — адрес прокси, не левое значение",
          vloody.client_ip() == "127.0.0.1", vloody.client_ip())
with app.test_request_context("/api/profile", environ_base={"REMOTE_ADDR": "::1"},
                              headers={"X-Forwarded-For": "2001:db8::5"}):
    check("XFF от ::1: берём адрес из XFF", vloody.client_ip() == "2001:db8::5", vloody.client_ip())
with app.test_request_context("/api/profile", environ_base={"REMOTE_ADDR": "198.51.100.9"},
                              headers={"X-Forwarded-For": "203.0.113.7"}):
    check("XFF не от локального прокси игнорируется", vloody.client_ip() == "198.51.100.9", vloody.client_ip())
with app.test_request_context("/api/profile", environ_base={"REMOTE_ADDR": "127.0.0.1"},
                              headers={"X-Forwarded-For": "<script>"}):
    check("мусор в XFF — остаётся адрес прокси", vloody.client_ip() == "127.0.0.1", vloody.client_ip())
check("локальные/пустые адреса — «локальные»",
      all(vloody.is_local_ip(x) for x in ("127.0.0.1", "::1", "", None)) and not vloody.is_local_ip("203.0.113.7"))

# ---- 10. фиксация IP/отпечатка в before_request
fresh_ident()
c.get("/api/profile", headers=ip_hdr("r1", "81.2.69.10", "a" * 32))
check("новый игрок: reg_ip и last_ip — из XFF, отпечаток сохранён",
      ident("r1") == ("81.2.69.10", "81.2.69.10", "a" * 32), ident("r1"))
c.get("/api/profile", headers=ip_hdr("r1", "81.2.69.11", "b" * 32))
check("в течение минуты повторно не пишем", ident("r1") == ("81.2.69.10", "81.2.69.10", "a" * 32), ident("r1"))
fresh_ident()
c.get("/api/profile", headers=ip_hdr("r1", "81.2.69.11", "b" * 32))
check("через минуту: last_ip и отпечаток обновлены, reg_ip — первый",
      ident("r1") == ("81.2.69.10", "81.2.69.11", "b" * 32), ident("r1"))
fresh_ident()
c.get("/api/profile", headers=ip_hdr("r1", "81.2.69.11", "NOT-HEX!"))
check("невалидный отпечаток игнорируется", ident("r1")[2] == "b" * 32, ident("r1"))
fresh_ident()
c.get("/api/profile", headers=ip_hdr("r1", None, "c" * 70))
check("слишком длинный отпечаток игнорируется", ident("r1")[2] == "b" * 32, ident("r1"))
fresh_ident()
c.get("/api/profile", headers=ip_hdr("r1", None))
check("запрос без XFF (локальный адрес) не затирает last_ip", ident("r1")[1] == "81.2.69.11", ident("r1"))
c.get("/api/profile", headers=ip_hdr("r1", "81.2.69.12"))      # без fresh_ident: троттлинг не начинался
check("запрос без годного IP/отпечатка не запускает поминутный троттлинг",
      ident("r1")[1] == "81.2.69.12", ident("r1"))
fresh_ident()
c.get("/api/profile", headers=ip_hdr("r1", "81.2.69.11"))
fresh_ident()
c.get("/api/admin/payouts", headers={**ADMIN, **ip_hdr("r1", "81.2.69.99")})
check("служебные маршруты не трогают IP игроков", ident("r1")[1] == "81.2.69.11", ident("r1"))

for who, ip, fp in (("f1", "81.2.69.20", "d" * 32), ("s1", "81.2.69.30", "e" * 32),
                    ("s2", "81.2.69.11", "b" * 32),      # отпечаток и IP как у r1
                    ("x1", "81.2.69.50", "f" * 32)):
    fresh_ident()
    c.get("/api/profile", headers=ip_hdr(who, ip, fp))
check("игроки задачи 2 созданы с разными IP", ident("f1")[0] == "81.2.69.20" and ident("s2")[2] == "b" * 32,
      (ident("f1"), ident("s2")))


# ---- 11. linked / linked_by_device
def U(**kw):
    base = {"id": 1, "telegram_id": 1, "referred_by": None, "reg_ip": None, "last_ip": None, "device_fp": None}
    base.update(kw)
    return User(**base)


check("общий публичный reg_ip ↔ last_ip и общий отпечаток — связаны",
      vloody.linked(U(reg_ip="81.2.69.1", device_fp="ab" * 8),
                    U(id=2, telegram_id=2, last_ip="81.2.69.1", device_fp="ab" * 8)))
check("оба с 127.0.0.1/::1 — не связаны",
      not vloody.linked(U(reg_ip="127.0.0.1", last_ip="::1"),
                        U(id=2, telegram_id=2, reg_ip="127.0.0.1", last_ip="::1")))
check("общий отпечаток без общего IP — не связаны",
      not vloody.linked(U(device_fp="ab" * 8), U(id=2, telegram_id=2, device_fp="ab" * 8)))
check("пустые отпечатки и IP — не связаны",
      not vloody.linked(U(device_fp="", reg_ip=""), U(id=2, telegram_id=2, device_fp="", reg_ip="")))
a, b = U(telegram_id=11), U(id=2, telegram_id=22, referred_by=11)
check("реферальная связь — linked в обе стороны", vloody.linked(a, b) and vloody.linked(b, a))
check("реферальная связь — не linked_by_device", not vloody.linked_by_device(a, b))
check("разные IP и отпечатки без связи — не связаны",
      not vloody.linked(U(reg_ip="81.2.69.1", device_fp="ab" * 8),
                        U(id=2, telegram_id=2, reg_ip="81.2.69.2", device_fp="cd" * 8)))

# ---- 12. Stars: основной +N, без бонуса, deposited +N
setu("s1")
res = stars_pay("s1", 100, f"p2t2-s1-{RUN}")
s = getu("s1")
check("Stars 100: статус credited", res.get("status") == "credited", res)
check("Stars 100 → основной +100, бонус 0, deposited +100",
      (s["stars_balance"], s["vld_bonus"], s["vld_deposited"]) == (100, 0, 100), s)
res = stars_pay("s1", 100, f"p2t2-s1-{RUN}")
check("повтор того же платежа — duplicate, ничего не изменилось",
      res.get("status") == "duplicate" and getu("s1") == s, (res, getu("s1")))

# ---- 13. TON: 2 TON → основной +2000, бонус +100, deposited +2000
setu("s1")
h = f"p2t2hash-s1-{RUN}"
check("TON 2 зачислен", ton_pay("s1", 2 * 10**9, h) is True)
s = getu("s1")
check("TON 2 → основной +2000, бонус VDT +100, vdt_deposited +2000; VLD не тронут",
      (s["vdt_balance"], s["vdt_bonus"], s["vdt_deposited"], s["stars_balance"], s["vld_bonus"], s["vld_deposited"])
      == (2000, 100, 2000, 0, 0, 0), s)
check("проводки TON: deposit main +2000 и deposit_bonus bonus +100",
      [x for x in rows("s1") if x[4] and x[4].startswith(f"ton:{h}")]
      == [("deposit", "main", 2000, "VDT", f"ton:{h}"), ("deposit_bonus", "bonus", 100, "VDT", f"ton:{h}:bonus")],
      rows("s1"))
check("повтор того же хеша — отказ, ничего не изменилось",
      ton_pay("s1", 2 * 10**9, h) is not True and getu("s1") == s, getu("s1"))
setu("s1")
ton_pay("s1", 999_999_999, f"p2t2hash-s1b-{RUN}")
s = getu("s1")
check("TON 0.999999999 → основной 999, бонус floor(5%) = 49", (s["vdt_balance"], s["vdt_bonus"]) == (999, 49), s)

# ---- 14. рефералка: 5% депозита друга — бонусом пригласившему, один раз
with app.app_context():
    for who in ("f1", "s2"):
        User.query.filter_by(telegram_id=IDS[who]).first().referred_by = IDS["r1"]
    db.session.commit()
setu("r1")
setu("f1")
ch = f"p2t2-f1-{RUN}"
stars_pay("f1", 200, ch)
s = getu("r1")
check("друг пополнил 200 Stars → пригласившему vld_bonus +10, основной не тронут",
      (s["vld_bonus"], s["stars_balance"], s["vld_deposited"]) == (10, 0, 0), s)
check("проводка referral: бонусный карман, ref <charge>:ref",
      rows("r1", kind="referral") == [("referral", "bonus", 10, "VLD", ch + ":ref")], rows("r1", kind="referral"))
check("сам друг получил 200 без бонуса (Stars)", (getu("f1")["stars_balance"], getu("f1")["vld_bonus"]) == (200, 0),
      getu("f1"))
res = stars_pay("f1", 200, ch)
check("повтор платежа друга — рефералка не начислена второй раз",
      res.get("status") == "duplicate" and getu("r1")["vld_bonus"] == 10, (res, getu("r1")))
with app.app_context():
    check("referral-проводка по этому платежу ровно одна", LedgerTx.query.filter_by(ref=ch + ":ref").count() == 1)
hf = f"p2t2hash-f1-{RUN}"
ton_pay("f1", 2 * 10**9, hf)
s = getu("r1")
check("друг пополнил 2 TON → пригласившему vdt_bonus +100", (s["vdt_bonus"], s["vdt_balance"]) == (100, 0), s)
check("друг сам получил свои +5% к TON", (getu("f1")["vdt_balance"], getu("f1")["vdt_bonus"]) == (2000, 100), getu("f1"))
check("повтор TON-хеша друга — рефералка не второй раз",
      ton_pay("f1", 2 * 10**9, hf) is not True and getu("r1")["vdt_bonus"] == 100, getu("r1"))

# связанные по отпечатку и общему публичному IP (s2 — с fp и IP r1) — рефералки нет
stars_pay("s2", 200, f"p2t2-s2-{RUN}")
check("тот же отпечаток и IP → рефералки нет", getu("r1")["vld_bonus"] == 10 and getu("s2")["stars_balance"] == 200,
      (getu("r1"), getu("s2")))
# связанные: f1 зашёл с IP и с устройства пригласившего
fresh_ident()
c.get("/api/profile", headers=ip_hdr("f1", "81.2.69.11", "b" * 32))
check("f1 теперь с IP и отпечатком r1", ident("f1")[1:] == ("81.2.69.11", "b" * 32), ident("f1"))
stars_pay("f1", 200, f"p2t2-f1b-{RUN}")
check("тот же IP и отпечаток → рефералки нет", getu("r1")["vld_bonus"] == 10, getu("r1"))
fresh_ident()
c.get("/api/profile", headers=ip_hdr("f1", "81.2.69.21", "d" * 32))   # last_ip сменился, reg_ip — свой
# забаненный пригласивший — рефералки нет
with app.app_context():
    User.query.filter_by(telegram_id=IDS["r1"]).first().is_banned = True
    db.session.commit()
stars_pay("f1", 200, f"p2t2-f1c-{RUN}")
check("пригласивший забанен → рефералки нет", getu("r1")["vld_bonus"] == 10, getu("r1"))
with app.app_context():
    User.query.filter_by(telegram_id=IDS["r1"]).first().is_banned = False
    db.session.commit()
stars_pay("f1", 300, f"p2t2-f1d-{RUN}")
check("связи нет, бан снят → снова +5% (300 → +15)", getu("r1")["vld_bonus"] == 25, getu("r1"))
# гонка доставки: параллельная доставка того же платежа записала ref=charge уже ПОСЛЕ нашей предпроверки;
# дубль всплывает на flush внутри credit_deposit (_add_deposited), ещё до commit — это duplicate, не 500
ch_race = f"p2t2-f1race-{RUN}"
x1_id = uid("x1")
_orig_lock = vloody.lock


def _racing_lock(user):
    vloody.lock = _orig_lock                                   # одна «параллельная» вставка
    with db.engine.begin() as conn:                            # отдельное соединение = другой воркер
        conn.execute(db.insert(LedgerTx).values(user_id=x1_id, kind="deposit", amount=1, currency="VLD",
                                                bucket="main", title="race", ref=ch_race))
    return _orig_lock(user)


f1_before = getu("f1")
vloody.lock = _racing_lock
try:
    res = stars_pay("f1", 100, ch_race)
except Exception as e:                                         # noqa: BLE001
    res = {"status": "raised " + type(e).__name__}
finally:
    vloody.lock = _orig_lock
check("IntegrityError посреди credit_deposit — статус duplicate", res.get("status") == "duplicate", res)
check("после такого дубля ничего не зачислено", getu("f1") == f1_before and getu("r1")["vld_bonus"] == 25,
      (getu("f1"), getu("r1")))

# ---- 15. профиль: rate 0.05, earned из бонусных referral-проводок
with app.app_context():                        # старая 1%-проводка (основной карман) в earned не входит
    db.session.add(LedgerTx(user_id=uid("r1"), kind="referral", amount=7, currency="VLD", bucket="main",
                            title="old", ref=f"p2t2-old-{RUN}"))
    db.session.commit()
T2_REFS.append(f"p2t2-old-{RUN}")
ref = c.get("/api/profile", headers=hdr("r1")).get_json()["referral"]
check("profile.referral.rate = 0.05", ref.get("rate") == 0.05, ref)
check("profile.referral.earned — бонусные referral по валютам", ref.get("earned") == {"VLD": 25, "VDT": 100}, ref)

# ---- 16. демо-пополнения не дают бонусов, рефералки и не копят deposited
setu("r1")
setu("f1")
vloody.DEMO_MODE = True
try:
    r = c.post("/api/wallet/topup", headers=hdr("f1"), json={"amount": 500})
    check("демо-пополнение Stars — 200", r.status_code == 200, (r.status_code, r.get_json()))
    r = c.post("/api/wallet/ton/intent", headers=hdr("f1"), json={"amount_ton": 2})
    dep_id = (r.get_json() or {}).get("deposit_id")
    r = c.post("/api/wallet/ton/demo-pay", headers=hdr("f1"), json={"deposit_id": dep_id, "amount_nano": 2 * 10**9})
    check("демо-оплата TON — 200", r.status_code == 200, (r.status_code, r.get_json()))
finally:
    vloody.DEMO_MODE = False
s = getu("f1")
check("демо: основной +500 VLD и +2000 VDT, без бонуса и без deposited",
      (s["stars_balance"], s["vdt_balance"], s["vld_bonus"], s["vdt_bonus"], s["vld_deposited"], s["vdt_deposited"])
      == (500, 2000, 0, 0, 0, 0), s)
check("демо: пригласившему ничего", (getu("r1")["vld_bonus"], getu("r1")["vdt_bonus"]) == (0, 0), getu("r1"))

# ---- 17. _finish больше не платит рефералку со ставок
setu("f1", stars_balance=1000)
setu("x1", stars_balance=1000)
before = len(rows("r1", kind="referral"))
wid = new_pool("wheel", "VLD")
c.post(f"/api/pools/{wid}/stake", headers=hdr("f1"), json={"amount": 300})
c.post(f"/api/pools/{wid}/stake", headers=hdr("x1"), json={"amount": 700})
with app.app_context():
    pl = db.session.get(Pool, wid)
    pl.ends_at = vloody.now() - vloody.timedelta(seconds=1)
    db.session.commit()
c.get(f"/api/pools/{wid}", headers=hdr("org"))
with app.app_context():
    pl = db.session.get(Pool, wid)
    com = LedgerTx.query.filter_by(ref=vloody.pool_ref(pl, "commission")).first()
    check("раунд завершён", pl.status == "finished", pl.status)
    check("комиссия платформы — полные 4.5% (45 из 1000)", com is not None and com.amount == 45 and pl.commission == 45,
          com and com.amount)
check("рефералка со ставок друга не начислена",
      len(rows("r1", kind="referral")) == before and getu("r1")["stars_balance"] == 0, rows("r1", kind="referral"))
check("REF_RATE 1% со ставок убран", getattr(vloody, "REF_RATE", None) != 0.01)

with app.app_context():
    LedgerTx.query.filter(LedgerTx.ref.in_(T2_REFS)).delete(synchronize_session=False)
    TonDeposit.query.filter(TonDeposit.user_id.in_(
        [x.id for x in User.query.filter(User.telegram_id.in_(list(IDS.values()))).all()])).delete(
        synchronize_session=False)
    db.session.commit()

# ================================================================== ЗАДАЧА 3: отыгрыш 1x, связанные аккаунты, стоп-кран
from models import PayoutRequest                               # noqa: E402
IDS.update({"w1": 990002201, "t1": 990002202, "o1": 990002203, "q1": 990002204, "q2": 990002205,
            "lo": 990002210, "lf": 990002211, "li": 990002212, "lr": 990002213, "lr2": 990002214, "lc": 990002215,
            "k1": 990002220, "k2": 990002221})
for who in ("w1", "t1", "o1", "q1", "q2", "lo", "lf", "li", "lr", "lr2", "lc", "k1", "k2"):
    c.get("/api/profile", headers=hdr(who))
T3_REFS = []          # точные ref проводок без user_id (комиссии переводов) — для уборки
WAGER = "Сначала отыграй депозит: поставь ещё {} в раундах"


def bump(who, **kw):
    """Меняет только указанные поля игрока (setu обнуляет остальные)."""
    with app.app_context():
        x = User.query.filter_by(telegram_id=IDS[who]).first()
        for k, v in kw.items():
            setattr(x, k, v)
        db.session.commit()


def payout(who, amount, cur="VLD"):
    dest = "@p2_" + who if cur == "VLD" else "UQ" + "A" * 46
    return c.post("/api/payout", headers=hdr(who), json={"currency": cur, "amount": amount, "destination": dest})


def send(who, to, amount, cur="VLD"):
    r = c.post("/api/transfer", headers=hdr(who), json={"to_username": f"p2_{to}", "amount": amount, "currency": cur})
    if r.status_code == 200:
        with app.app_context():
            out = LedgerTx.query.filter_by(user_id=uid(who), kind="transfer_out").order_by(LedgerTx.id.desc()).first()
            T3_REFS.append(out.ref[:-len(":out")] + ":fee")
    return r


def n_payouts(who):
    with app.app_context():
        return PayoutRequest.query.filter_by(user_id=uid(who)).count()


def org_pool(org, mode="wheel", currency="VLD", min_stake=10, **extra):
    bump(org, vdt_balance=10000)
    _n[0] += 1
    g = c.post("/api/relay/gift-deposit", headers={"X-Relay-Secret": "relay-s"},
               json={"telegram_id": IDS[org], "name": "P2 Gift", "tg_gift_id": f"p2t3-{_n[0]}-{time.time()}"}
               ).get_json()["gift"]["id"]
    body = {"mode": mode, "gift_id": g, "min_stake": min_stake, "currency": currency, **extra}
    if mode != "vault":
        body.setdefault("duration_min", 15)
    r = c.post("/api/pools", headers=hdr(org), json=body)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["id"]


# ---- 18. депозит 300 VLD без отыгрыша → вывод 400
setu("w1")
stars_pay("w1", 300, f"p2t3-w1-{RUN}")
s = getu("w1")
check("w1: депозит 300 — основной 300, deposited 300", (s["stars_balance"], s["vld_deposited"]) == (300, 300), s)
vloody.DEMO_MODE = True
try:
    r = payout("w1", 275)
    check("демо: вывод — сначала 403, даже без отыгрыша", r.status_code == 403, (r.status_code, r.get_json()))
finally:
    vloody.DEMO_MODE = False
r = payout("w1", 275)
check("вывод 275 без отыгрыша — 400", r.status_code == 400, (r.status_code, r.get_json()))
check("текст: поставь ещё 300 VLD", (r.get_json() or {}).get("error") == WAGER.format("300 VLD"), r.get_json())
check("заявки нет, баланс цел", n_payouts("w1") == 0 and getu("w1")["stars_balance"] == 300, getu("w1"))
pw = new_pool("wheel", "VLD")
r = c.post(f"/api/pools/{pw}/stake", headers=hdr("w1"), json={"amount": 100})
check("w1 ставит 100 с основного", r.status_code == 200 and getu("w1")["vld_wagered"] == 100, getu("w1"))
r = payout("w1", 275)
check("после 100 из 300 — «поставь ещё 200 VLD»",
      r.status_code == 400 and (r.get_json() or {}).get("error") == WAGER.format("200 VLD"), (r.status_code, r.get_json()))
# валюты независимы: VLD не отыгран, а VDT-депозита не было — VDT выводится
bump("w1", vdt_balance=3000)
r = payout("w1", 2500, "VDT")
check("VDT-вывод не зависит от VLD-отыгрыша — 200", r.status_code == 200, (r.status_code, r.get_json()))
bump("w1", vdt_deposited=5000, vdt_wagered=1500, vdt_balance=3000)
r = payout("w1", 2500, "VDT")
check("VDT без отыгрыша — «поставь ещё 3.5 VDT»",
      r.status_code == 400 and (r.get_json() or {}).get("error") == WAGER.format("3.5 VDT"), (r.status_code, r.get_json()))
r = c.post(f"/api/pools/{pw}/stake", headers=hdr("w1"), json={"amount": 200})
s = getu("w1")
check("w1 доставил 200 — wagered 300, основной 0", (s["vld_wagered"], s["stars_balance"]) == (300, 0), s)
bump("w1", stars_balance=500, vld_bonus=50)
r = payout("w1", 520)
check("вывод больше основного (бонус не в счёт) — 400 «Недостаточно VLD»",
      r.status_code == 400 and (r.get_json() or {}).get("error") == "Недостаточно VLD", (r.status_code, r.get_json()))
r = payout("w1", 500)
s = getu("w1")
check("отыграно 1x — вывод 500 проходит", r.status_code == 200, (r.status_code, r.get_json()))
check("вывод съел только основной: основной 0, бонус 50", (s["stars_balance"], s["vld_bonus"]) == (0, 50), s)
check("проводки вывода — только основной карман",
      all(x[1] == "main" for x in rows("w1", kind="payout")) and len(rows("w1", kind="payout")) == 2,
      rows("w1", kind="payout"))

# ---- 19. организатор: доля раунда выводится без отыгрыша
setu("o1")
setu("k1", stars_balance=1000)
setu("k2", stars_balance=1000)
po = org_pool("o1")
c.post(f"/api/pools/{po}/stake", headers=hdr("k1"), json={"amount": 300})
c.post(f"/api/pools/{po}/stake", headers=hdr("k2"), json={"amount": 300})
with app.app_context():
    pl = db.session.get(Pool, po)
    pl.ends_at = vloody.now() - vloody.timedelta(seconds=1)
    db.session.commit()
c.get(f"/api/pools/{po}", headers=hdr("o1"))
s = getu("o1")
check("организатор получил долю раунда (573)", s["stars_balance"] == 573, s)
r = payout("o1", 573)
check("доля организатора выводится без отыгрыша — 200", r.status_code == 200, (r.status_code, r.get_json()))

# ---- 20. перевод: заблокирован до отыгрыша, бонус не переводится
setu("t1", stars_balance=500, vld_bonus=100, vld_deposited=200)
setu("q1")
r = send("t1", "q1", 150)
check("перевод без отыгрыша — 400 «поставь ещё 200 VLD»",
      r.status_code == 400 and (r.get_json() or {}).get("error") == WAGER.format("200 VLD"), (r.status_code, r.get_json()))
check("после отказа перевода ничего не сдвинулось",
      getu("t1")["stars_balance"] == 500 and getu("q1")["stars_balance"] == 0)
bump("t1", vld_wagered=200)
r = send("t1", "q1", 550)
check("перевод сверх основного (с бонусом хватало бы) — 400 «Недостаточно VLD»",
      r.status_code == 400 and (r.get_json() or {}).get("error") == "Недостаточно VLD", (r.status_code, r.get_json()))
r = send("t1", "q1", 500)
s, q = getu("t1"), getu("q1")
check("после отыгрыша перевод 500 — 200", r.status_code == 200, (r.status_code, r.get_json()))
check("перевод взял только основной: основной 0, бонус 100", (s["stars_balance"], s["vld_bonus"]) == (0, 100), s)
check("получатель: основной +450, бонус 0", (q["stars_balance"], q["vld_bonus"]) == (450, 0), q)
check("проводки перевода — основной карман",
      [x[1] for x in rows("t1", kind="transfer_out")] == ["main"]
      and [x[1] for x in rows("q1", kind="transfer_in")] == ["main"])
setu("t1", vdt_balance=3000, vdt_deposited=1000)
r = send("t1", "q1", 1500, "VDT")
check("VDT-перевод без VDT-отыгрыша — «поставь ещё 1 VDT»",
      r.status_code == 400 and (r.get_json() or {}).get("error") == WAGER.format("1 VDT"), (r.status_code, r.get_json()))

# ---- 21. ставка в раунде связанного аккаунта — 400
LINKED = "Нельзя ставить в раунде связанного аккаунта"
IDENT = {"lo": ("81.2.70.70", "81.2.70.71", "7" * 32, "c" * 32),
         "lf": ("81.2.70.80", "81.2.70.71", "7" * 32, None),     # тот же отпечаток + общий IP (last ↔ last)
         "li": ("81.2.70.90", "81.2.70.91", "9" * 32, "c" * 32),  # тот же device_id
         "lr": (None, None, None, None), "lr2": (None, None, None, None),
         "lc": ("81.2.70.99", "81.2.70.71", "8" * 32, None)}     # общий IP без отпечатка — не связан
with app.app_context():
    for who, (rip, lip, fp, dev) in IDENT.items():
        x = User.query.filter_by(telegram_id=IDS[who]).first()
        x.reg_ip, x.last_ip, x.device_fp, x.device_id = rip, lip, fp, dev
    User.query.filter_by(telegram_id=IDS["lr"]).first().referred_by = IDS["lo"]    # приглашён организатором
    User.query.filter_by(telegram_id=IDS["lo"]).first().referred_by = IDS["lr2"]   # организатора пригласил lr2
    db.session.commit()
for who in ("lf", "li", "lr", "lr2", "lc"):
    setu(who, stars_balance=1000)
lw = org_pool("lo", "wheel")
la = org_pool("lo", "auction")
lv = org_pool("lo", "vault", min_stake=10, vault_max=25)
with app.app_context():
    lsec = json.loads(db.session.get(Pool, lv).cfg)["secret"]
miss = 1 if lsec != 1 else 2
for who, why in (("lf", "тот же отпечаток и IP"), ("li", "тот же device_id"), ("lr", "приглашён организатором"),
                 ("lr2", "пригласил организатора")):
    r1 = c.post(f"/api/pools/{lw}/stake", headers=hdr(who), json={"amount": 100})
    r2 = c.post(f"/api/pools/{la}/bid", headers=hdr(who), json={"amount": 100})
    r3 = c.post(f"/api/pools/{lv}/vault", headers=hdr(who), json={"number": miss})
    got = [(x.status_code, (x.get_json() or {}).get("error")) for x in (r1, r2, r3)]
    check(f"связанный ({why}): колесо, аукцион и сейф — 400 «{LINKED}»", got == [(400, LINKED)] * 3, got)
    check(f"связанный ({why}): баланс цел", getu(who)["stars_balance"] == 1000, getu(who))
r = c.post(f"/api/pools/{lw}/stake", headers=hdr("lc"), json={"amount": 100})
check("несвязанный игрок (только общий IP) ставит в том же раунде — 200", r.status_code == 200, (r.status_code, r.get_json()))
r = c.post(f"/api/pools/{lw}/stake", headers=hdr("lo"), json={"amount": 100})
check("организатор в своём раунде — по-прежнему 400", r.status_code == 400, (r.status_code, r.get_json()))
with app.app_context():
    check("в раундах связанного организатора ставок от связанных нет",
          PoolEntry.query.filter(PoolEntry.pool_id.in_([lw, la, lv])).count() == 1)

# ---- 22. стоп-кран: 4-я заявка за час — 429 и пометка
setu("q2", stars_balance=5000)
codes = [payout("q2", 275).status_code for _ in range(3)]
check("три заявки за час — 200", codes == [200, 200, 200], codes)
r = payout("q2", 275)
check("четвёртая за час — 429", r.status_code == 429, (r.status_code, r.get_json()))
check("текст стоп-крана", (r.get_json() or {}).get("error") == "Слишком много заявок на вывод — попробуй через час",
      r.get_json())
with app.app_context():
    flag = User.query.filter_by(telegram_id=IDS["q2"]).first().payout_flagged_at
check("аккаунт помечен payout_flagged_at", flag is not None, flag)
check("заявок по-прежнему три, списано 3×275", n_payouts("q2") == 3 and getu("q2")["stars_balance"] == 5000 - 825,
      (n_payouts("q2"), getu("q2")))
# заявки старше часа не считаются
with app.app_context():
    for pr in PayoutRequest.query.filter_by(user_id=uid("q2")).all():
        pr.created_at = pr.created_at - vloody.timedelta(minutes=61)
    db.session.commit()
r = payout("q2", 275)
check("старые (>60 мин) заявки не в счёт — снова 200", r.status_code == 200, (r.status_code, r.get_json()))

# ---- 23. админка: payout_flagged_at и linked_ids
items = c.get("/api/admin/payouts?status=all", headers=ADMIN).get_json()["items"]
mine = [x for x in items if x.get("telegram_id") == IDS["q2"]]
check("админ-заявки: payout_flagged_at у помеченного", mine and all(x.get("payout_flagged_at") for x in mine),
      mine[:1])
check("админ-заявки: есть linked_ids", mine and all(isinstance(x.get("linked_ids"), list) for x in mine), mine[:1])
card = c.get(f"/api/admin/users/{IDS['lo']}", headers=ADMIN).get_json()
lids = {x.get("telegram_id") for x in card.get("linked_ids") or []}
check("карточка: linked_ids — по device_id, отпечатку+IP и рефералке в обе стороны",
      {IDS["lf"], IDS["li"], IDS["lr"], IDS["lr2"]} <= lids and IDS["lc"] not in lids and IDS["lo"] not in lids, lids)
check("карточка: не больше 10 связанных", len(card.get("linked_ids") or []) <= 10)
check("карточка: payout_flagged_at пуст у непомеченного", card.get("payout_flagged_at") is None,
      card.get("payout_flagged_at"))
check("карточка: бонусы, отыгрыш и IP", all(k in card for k in ("bonus", "wager", "reg_ip", "last_ip")),
      sorted(card))
lst = c.get(f"/api/admin/users?q={IDS['q2']}", headers=ADMIN).get_json()["items"]
check("список игроков: payout_flagged_at и linked_ids",
      lst and lst[0].get("payout_flagged_at") and isinstance(lst[0].get("linked_ids"), list), lst[:1])

with app.app_context():
    LedgerTx.query.filter(LedgerTx.user_id == None, LedgerTx.ref.in_(T3_REFS)).delete(  # noqa: E711
        synchronize_session=False)
    PayoutRequest.query.filter(PayoutRequest.user_id.in_(
        [x.id for x in User.query.filter(User.telegram_id.in_(list(IDS.values()))).all()])).delete(
        synchronize_session=False)
    db.session.commit()

# ================================================================== ВОЛНА ИСПРАВЛЕНИЙ: надёжная связка, рефералка, миграция
import logging                                                  # noqa: E402
import models                                                   # noqa: E402
IDS.update({"nb_new": 990002300, "nb_old": 990002301, "nb_dep": 990002302, "nb_led": 990002303,
            "nb_a": 990002304, "nb_b": 990002305, "nb_ref": 990002306, "nb_vdt": 990002307,
            "d_org": 990002310, "d_fp": 990002311, "d_ip": 990002312, "d_id": 990002313, "d_fpip": 990002314,
            "d_priv": 990002315,
            "rr": 990002320, "rf_fp": 990002321, "rf_id": 990002322, "rf_ip": 990002323,
            "cap": 990002330})
for who in ("nb_new", "nb_old", "nb_dep", "nb_led", "nb_a", "nb_b", "nb_ref", "nb_vdt", "d_org", "d_fp", "d_ip",
            "d_id", "d_fpip", "d_priv", "rr", "rf_fp", "rf_id", "rf_ip", "cap"):
    c.get("/api/profile", headers=hdr(who))
GIP, GIP2 = "81.2.69.160", "81.2.69.161"            # публичные глобальные адреса
DEV = "0123456789abcdef0123456789abcdef"


def V(**kw):
    """Несохранённый игрок для юнит-проверок linked(); device_id — атрибутом (колонка может ещё отсутствовать)."""
    dev = kw.pop("device_id", None)
    x = U(**kw)
    x.device_id = dev
    return x


def B2(**kw):
    kw.setdefault("id", 2)
    kw.setdefault("telegram_id", 2)
    return V(**kw)


# ---- 24. какие IP вообще годятся для связки
lk = getattr(vloody, "is_linkable_ip", None)
check("is_linkable_ip: публичные IPv4/IPv6 — да",
      lk is not None and lk("81.2.69.160") and lk("2a00:1450:4001::1"))
check("is_linkable_ip: loopback, частные, CGNAT, документационные, мусор — нет",
      lk is not None and not any(lk(x) for x in ("127.0.0.1", "::1", "10.1.2.3", "192.168.0.5", "172.16.4.4",
                                                 "100.64.1.1", "100.127.255.254", "fc00::1", "fe80::1",
                                                 "203.0.113.7", "", None, "junk")))

# ---- 25. linked(): IP или отпечаток по отдельности не связывают
check("только общий отпечаток — НЕ связаны",
      not vloody.linked(V(device_fp="ab" * 8, reg_ip=GIP), B2(device_fp="ab" * 8, reg_ip=GIP2)))
check("только общий глобальный IP — НЕ связаны",
      not vloody.linked(V(device_fp="ab" * 8, reg_ip=GIP), B2(device_fp="cd" * 8, last_ip=GIP)))
check("отпечаток + общий глобальный IP — связаны",
      vloody.linked(V(device_fp="ab" * 8, reg_ip=GIP), B2(device_fp="ab" * 8, last_ip=GIP)))
check("отпечаток + общий частный IP — НЕ связаны",
      not vloody.linked(V(device_fp="ab" * 8, reg_ip="192.168.1.5"), B2(device_fp="ab" * 8, reg_ip="192.168.1.5")))
check("отпечаток + общий CGNAT-адрес — НЕ связаны",
      not vloody.linked(V(device_fp="ab" * 8, last_ip="100.64.3.3"), B2(device_fp="ab" * 8, last_ip="100.64.3.3")))
check("отпечаток + общий loopback — НЕ связаны",
      not vloody.linked(V(device_fp="ab" * 8, last_ip="127.0.0.1"), B2(device_fp="ab" * 8, last_ip="127.0.0.1")))
check("общий device_id — связаны (без IP и отпечатка)", vloody.linked(V(device_id=DEV), B2(device_id=DEV)))
check("пустые device_id — НЕ связаны", not vloody.linked(V(device_id=""), B2(device_id="")))
check("linked_by_device: device_id — да, отпечаток+IP — да, одна рефералка — нет",
      vloody.linked_by_device(V(device_id=DEV), B2(device_id=DEV))
      and vloody.linked_by_device(V(device_fp="ab" * 8, reg_ip=GIP), B2(device_fp="ab" * 8, reg_ip=GIP))
      and not vloody.linked_by_device(V(telegram_id=11), B2(telegram_id=22, referred_by=11)))
check("link_signal называет совпавший признак",
      getattr(vloody, "link_signal", None) is not None
      and vloody.link_signal(V(device_id=DEV), B2(device_id=DEV)) == "device_id"
      and vloody.link_signal(V(device_fp="ab" * 8, reg_ip=GIP), B2(device_fp="ab" * 8, reg_ip=GIP)) == "device_fp+ip"
      and vloody.link_signal(V(telegram_id=11), B2(telegram_id=22, referred_by=11)) == "referral"
      and vloody.link_signal(V(device_fp="ab" * 8), B2(device_fp="ab" * 8)) is None)

# ---- 26. фиксация X-Device-Id
fresh_ident()
c.get("/api/profile", headers={**ip_hdr("cap", GIP, "a1" * 16), "X-Device-Id": DEV})


def devid(who):
    with app.app_context():
        return getattr(User.query.filter_by(telegram_id=IDS[who]).first(), "device_id", "NO-COLUMN")


check("X-Device-Id сохраняется в users.device_id", devid("cap") == DEV, devid("cap"))
for bad in ("0123456789ABCDEF0123456789ABCDEF", "abc", "0123456789abcdef0123456789abcde", DEV + "0"):
    fresh_ident()
    c.get("/api/profile", headers={**hdr("cap"), "X-Device-Id": bad})
check("невалидный X-Device-Id игнорируется", devid("cap") == DEV, devid("cap"))
fresh_ident()
c.get("/api/profile", headers={**hdr("cap"), "X-Device-Id": "f" * 32})
check("только X-Device-Id (без IP/отпечатка) тоже фиксируется", devid("cap") == "f" * 32, devid("cap"))


def set_ident(who, reg_ip=None, last_ip=None, fp=None, dev=None):
    with app.app_context():
        x = User.query.filter_by(telegram_id=IDS[who]).first()
        x.reg_ip, x.last_ip, x.device_fp = reg_ip, last_ip, fp
        if hasattr(x, "device_id"):
            x.device_id = dev
        db.session.commit()


# ---- 27. ставки в раунде организатора: связка только по надёжным признакам + лог
set_ident("d_org", GIP, "192.168.1.5", "1" * 32, "2" * 32)
set_ident("d_fp", "81.2.69.180", "81.2.69.181", "1" * 32, None)         # только отпечаток
set_ident("d_ip", "81.2.69.190", GIP, "3" * 32, None)                   # только общий глобальный IP
set_ident("d_id", "81.2.69.200", "81.2.69.200", "4" * 32, "2" * 32)     # тот же device_id
set_ident("d_fpip", "81.2.69.210", GIP, "1" * 32, None)                 # отпечаток + общий глобальный IP
set_ident("d_priv", "192.168.1.5", "10.0.0.7", "1" * 32, None)          # отпечаток + общий частный IP
for who in ("d_fp", "d_ip", "d_id", "d_fpip", "d_priv"):
    setu(who, stars_balance=1000)
_recs = []


class _H(logging.Handler):
    def emit(self, record):
        _recs.append(record.getMessage())


_h = _H(level=logging.INFO)
vloody.log.addHandler(_h)
_lvl = vloody.log.level
vloody.log.setLevel(logging.INFO)
dw = org_pool("d_org", "wheel")
got = {}
for who in ("d_fp", "d_ip", "d_id", "d_fpip", "d_priv"):
    r = c.post(f"/api/pools/{dw}/stake", headers=hdr(who), json={"amount": 100})
    got[who] = (r.status_code, (r.get_json() or {}).get("error"))
vloody.log.removeHandler(_h)
vloody.log.setLevel(_lvl)
check("только отпечаток — ставка в раунде организатора проходит", got["d_fp"][0] == 200, got["d_fp"])
check("только общий IP — ставка проходит", got["d_ip"][0] == 200, got["d_ip"])
check("тот же отпечаток + общий частный IP — ставка проходит", got["d_priv"][0] == 200, got["d_priv"])
check("тот же device_id — 400", got["d_id"] == (400, LINKED), got["d_id"])
check("отпечаток + общий глобальный IP — 400", got["d_fpip"] == (400, LINKED), got["d_fpip"])
log_id = [m for m in _recs if str(IDS["d_id"]) in m and str(IDS["d_org"]) in m]
log_fp = [m for m in _recs if str(IDS["d_fpip"]) in m and str(IDS["d_org"]) in m]
check("отказ записан в лог: оба id и признак device_id", log_id and "device_id" in log_id[0], _recs)
check("отказ записан в лог: оба id и признак device_fp+ip", log_fp and "device_fp+ip" in log_fp[0], _recs)

# ---- 28. админка: linked_ids по тем же правилам
card = c.get(f"/api/admin/users/{IDS['d_org']}", headers=ADMIN).get_json()
lids = {x.get("telegram_id") for x in card.get("linked_ids") or []}
check("админка: linked_ids — device_id и отпечаток+IP",
      {IDS["d_id"], IDS["d_fpip"]} <= lids, lids)
check("админка: только отпечаток / только IP / отпечаток + частный IP — не связаны",
      not ({IDS["d_fp"], IDS["d_ip"], IDS["d_priv"]} & lids), lids)
check("админка: карточка показывает device_id", card.get("device_id") == "2" * 32, card.get("device_id"))

# ---- 29. рефералка с депозита: пропуск только при надёжной связке
for who in ("rr", "rf_fp", "rf_id", "rf_ip"):
    setu(who)
bump("rf_fp", referred_by=IDS["rr"])
bump("rf_id", referred_by=IDS["rr"])
bump("rf_ip", referred_by=IDS["rr"])
set_ident("rr", GIP2, GIP2, "7" * 32, "8" * 32)
set_ident("rf_fp", "81.2.69.220", "81.2.69.220", "7" * 32, None)       # только отпечаток
set_ident("rf_id", "81.2.69.221", "81.2.69.221", "9" * 32, "8" * 32)   # тот же device_id
set_ident("rf_ip", GIP2, GIP2, "a" * 32, None)                          # только IP
stars_pay("rf_fp", 200, f"p2t4-rffp-{RUN}")
check("друг с тем же отпечатком (без IP) — рефералка начислена", getu("rr")["vld_bonus"] == 10, getu("rr"))
stars_pay("rf_ip", 200, f"p2t4-rfip-{RUN}")
check("друг с тем же IP (без отпечатка) — рефералка начислена", getu("rr")["vld_bonus"] == 20, getu("rr"))
stars_pay("rf_id", 200, f"p2t4-rfid-{RUN}")
check("друг с тем же device_id — рефералки нет", getu("rr")["vld_bonus"] == 20 and getu("rf_id")["stars_balance"] == 200,
      (getu("rr"), getu("rf_id")))

# ---- 30. M5: друга и пригласившего блокируем в порядке id
_locked = []
_orig_lock2 = vloody.lock


def _spy_lock(user):
    _locked.append(user.id)
    return _orig_lock2(user)


vloody.lock = _spy_lock
try:
    stars_pay("rf_fp", 100, f"p2t4-rffp2-{RUN}")
finally:
    vloody.lock = _orig_lock2
pair = [x for x in _locked if x in (uid("rr"), uid("rf_fp"))]
check("credit_deposit: блокировки друга и пригласившего — по возрастанию id",
      len(pair) >= 2 and pair[:2] == sorted([uid("rr"), uid("rf_fp")]), (pair, uid("rr"), uid("rf_fp")))

# ---- 31. referral_bind: только новый игрок, без депозитов, без цикла
BIND_LATE = "Пригласившего можно указать только в первые 24 часа и до первого пополнения"
BIND_CYCLE = "Нельзя пригласить друг друга"


def code_of(who):
    return c.get("/api/profile", headers=hdr(who)).get_json()["referral"]["code"]


def bind(who, code):
    r = c.post("/api/referral/bind", headers=hdr(who), json={"code": code})
    return r.status_code, r.get_json() or {}


rc = code_of("nb_ref")
check("новый игрок без депозитов — привязка проходит", bind("nb_new", rc) == (200, {"bound": True}), bind("nb_new", rc))
with app.app_context():
    x = User.query.filter_by(telegram_id=IDS["nb_old"]).first()
    x.registered_at = vloody.now() - vloody.timedelta(hours=25)
    db.session.commit()
check("зарегистрирован 25 ч назад — 400", bind("nb_old", rc) == (400, {"error": BIND_LATE}), bind("nb_old", rc))
bump("nb_dep", vld_deposited=100)
check("после пополнения Stars (vld_deposited) — 400", bind("nb_dep", rc) == (400, {"error": BIND_LATE}),
      bind("nb_dep", rc))
bump("nb_vdt", vdt_deposited=500)
check("после пополнения TON (vdt_deposited) — 400", bind("nb_vdt", rc) == (400, {"error": BIND_LATE}),
      bind("nb_vdt", rc))
with app.app_context():
    db.session.add(LedgerTx(user_id=uid("nb_led"), kind="deposit", amount=50, currency="VLD", bucket="main",
                            title="old deposit", ref=f"p2t4-led-{RUN}"))
    db.session.commit()
check("есть проводка deposit (счётчики нулевые) — 400", bind("nb_led", rc) == (400, {"error": BIND_LATE}),
      bind("nb_led", rc))
with app.app_context():
    refs_ = [User.query.filter_by(telegram_id=IDS[w]).first().referred_by for w in ("nb_old", "nb_dep", "nb_vdt", "nb_led")]
check("отказанные привязки ничего не записали", refs_ == [None] * 4, refs_)
check("nb_a приглашён nb_b — проходит", bind("nb_a", code_of("nb_b"))[0] == 200)
check("встречная привязка nb_b → nb_a — 400 «Нельзя пригласить друг друга»",
      bind("nb_b", code_of("nb_a")) == (400, {"error": BIND_CYCLE}), bind("nb_b", code_of("nb_a")))
with app.app_context():
    check("цикл не записан", User.query.filter_by(telegram_id=IDS["nb_b"]).first().referred_by is None)
    LedgerTx.query.filter_by(ref=f"p2t4-led-{RUN}").delete(synchronize_session=False)
    db.session.commit()

# ---- 32. M6: без TON-кошелька бонус к TON не обещаем
_tw = vloody.TON_WALLET
try:
    vloody.TON_WALLET = ""
    r0 = c.get("/api/profile", headers=hdr("nb_new")).get_json()["rates"]["ton_bonus"]
    vloody.TON_WALLET = "UQ" + "A" * 46
    r1 = c.get("/api/profile", headers=hdr("nb_new")).get_json()["rates"]["ton_bonus"]
finally:
    vloody.TON_WALLET = _tw
check("rates.ton_bonus = 0 без TON-кошелька (демо-оплата бонуса не даёт)", r0 == 0, r0)
check("rates.ton_bonus = 0.05 при настоящем кошельке", r1 == 0.05, r1)

# ---- 33. I1: миграция совместима с PostgreSQL, индексы связки
cols = getattr(models, "ADDED_COLUMNS", {})
ddl = dict(cols.get("users", []))
check("миграция: payout_flagged_at — TIMESTAMP (DATETIME нет в PostgreSQL)",
      ddl.get("payout_flagged_at") == "TIMESTAMP"
      and not any("DATETIME" in d for t in cols.values() for _, d in t), ddl.get("payout_flagged_at"))
check("миграция: users.device_id VARCHAR(64)", ddl.get("device_id") == "VARCHAR(64)", ddl.get("device_id"))
idx_sql = " ".join(sql for _, sql in getattr(models, "EXTRA_INDEXES", []))
check("миграция: CREATE INDEX IF NOT EXISTS для reg_ip, last_ip, device_fp, device_id, referred_by",
      all(f"ix_users_{c_} ON users ({c_})" in idx_sql for c_ in ("reg_ip", "last_ip", "device_fp", "device_id",
                                                                   "referred_by"))
      and idx_sql.count("CREATE INDEX IF NOT EXISTS") >= 6, idx_sql)
with app.app_context():
    have = {i["name"] for i in db.inspect(db.engine).get_indexes("users")}
check("индексы созданы в базе", {"ix_users_reg_ip", "ix_users_last_ip", "ix_users_device_fp", "ix_users_device_id",
                                 "ix_users_referred_by"} <= have, have)

# ================================================================== уборка
with app.app_context():
    users = User.query.filter(User.telegram_id.in_(list(IDS.values()))).all()
    uids = [x.id for x in users]
    for pl in Pool.query.filter(Pool.organizer_id.in_(uids)).all():
        LedgerTx.query.filter(LedgerTx.user_id == None,                         # noqa: E711
                              LedgerTx.ref.like(vloody.pool_ref(pl, "") + "%")).delete(synchronize_session=False)
        PoolEntry.query.filter_by(pool_id=pl.id).delete(synchronize_session=False)
        db.session.delete(pl)
    GiftItem.query.filter(GiftItem.owner_id.in_(uids)).delete(synchronize_session=False)
    LedgerTx.query.filter(LedgerTx.user_id.in_(uids)).delete(synchronize_session=False)
    User.query.filter(User.id.in_(uids)).delete(synchronize_session=False)
    db.session.commit()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
