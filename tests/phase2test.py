"""Этап 2, задача 1: бонусный и основной карманы, ставка «сначала бонус», счётчики отыгрыша, возвраты."""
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
