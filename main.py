import os
import re
import math
import time
import uuid
import random
import asyncio
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, UploadFile, File, Form, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
from sqlalchemy.orm import Session
from database import SessionLocal, User, ChatMessage, pwd_context, init_admin

app = FastAPI()
init_admin()

os.makedirs("uploads_kyc", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/kyc_files", StaticFiles(directory="uploads_kyc"), name="kyc_files")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def norm_email(email: str) -> str:
    return (email or "").strip().lower()

def norm_cedula(raw: str) -> str:
    cleaned = re.sub(r"[^A-Z0-9]", "", (raw or "").upper())
    return re.sub(r"^[VEJG]", "", cleaned)

def find_cedula_owner(db: Session, clean_cedula: str, exclude_user_id=None):
    if not clean_cedula:
        return None
    for u in db.query(User).all():
        if exclude_user_id is not None and u.id == exclude_user_id:
            continue
        existing = u.kyc_cedula or u.pm_cedula or ""
        if existing and norm_cedula(existing) == clean_cedula:
            return u
    return None

GAME_MODES = {
    "1": {"cost": 1.00, "duration": 100},
    "5": {"cost": 5.00, "duration": 420},
    "10": {"cost": 10.00, "duration": 840},
    "20": {"cost": 20.00, "duration": 1680},
}
class GameRoom:
    def __init__(self, room_id: str, mode: str):
        self.room_id = room_id
        self.mode = mode
        self.max_players = 50
        self.map_radius = 2500
        self.players = {}
        self.orbs = []

    def spawn_orbs(self, x: float, y: float, total_value: float, scatter: bool = False):
        count = int(round(total_value / 0.01))
        for _ in range(count):
            if scatter:
                angle = uuid.uuid4().int % 360
                dist = uuid.uuid4().int % (self.map_radius - 100)
                ox = math.cos(math.radians(angle)) * dist
                oy = math.sin(math.radians(angle)) * dist
            else:
                ox = x + ((uuid.uuid4().int % 120) - 60)
                oy = y + ((uuid.uuid4().int % 120) - 60)
            self.orbs.append({
                "id": str(uuid.uuid4()),
                "x": ox,
                "y": oy,
                "val": 0.01,
                "created_at": time.time(),
            })

rooms = {
    "1": [GameRoom("Sala-1-A", "1")],
    "5": [GameRoom("Sala-5-A", "5")],
    "10": [GameRoom("Sala-10-A", "10")],
    "20": [GameRoom("Sala-20-A", "20")],
}

def get_or_create_room(mode: str, room_id: str = None):
    mode_rooms = rooms[mode]
    if room_id:
        for r in mode_rooms:
            if r.room_id == room_id and len(r.players) < r.max_players:
                return r
    for r in mode_rooms:
        if len(r.players) < r.max_players:
            return r
    new_id = f"Sala-{mode}-{len(mode_rooms) + 1}"
    new_room = GameRoom(new_id, mode)
    mode_rooms.append(new_room)
    return new_room

def find_safe_spawn(room: GameRoom, min_dist: float = 220.0):
    max_r = max(200, room.map_radius - 350)
    for _ in range(80):
        angle = random.uniform(0, 2 * math.pi)
        dist = math.sqrt(random.uniform(0, 1)) * max_r
        sx = math.cos(angle) * dist
        sy = math.sin(angle) * dist
        too_close = False
        for other in room.players.values():
            for seg in other["body"][::3]:
                if math.hypot(sx - seg["x"], sy - seg["y"]) < min_dist:
                    too_close = True
                    break
            if too_close:
                break
        if not too_close:
            return sx, sy, random.uniform(0, 2 * math.pi)
    return 0.0, 0.0, random.uniform(0, 2 * math.pi)
async def game_loop():
    dt = 1 / 30.0
    while True:
        now = time.time()
        for mode, mode_rooms in rooms.items():
            for room in mode_rooms:
                if not room.players:
                    continue

                dead_players = []
                escaped_players = []

                for pid, p in list(room.players.items()):
                    elapsed = now - p["start_time"]
                    remaining = p["duration"] - elapsed
                    if remaining <= 0:
                        total_val = p["entry_cost"] + p["earned"]
                        room.spawn_orbs(p["x"], p["y"], total_val * 0.90, scatter=True)
                        dead_players.append((pid, "Tiempo agotado"))
                        continue

                    turn_speed = 4.2
                    diff = (p["target_angle"] - p["angle"] + math.pi) % (2 * math.pi) - math.pi
                    if abs(diff) < turn_speed * dt:
                        p["angle"] = p["target_angle"]
                    else:
                        p["angle"] += math.copysign(turn_speed * dt, diff)

                    speed = 180.0
                    if p["boosting"] and p["earned"] >= 0.05 * dt:
                        speed = 340.0
                        cost = 0.05 * dt
                        p["earned"] = max(0.0, p["earned"] - cost)
                        p["turbo_acc"] = p.get("turbo_acc", 0.0) + cost
                        while p["turbo_acc"] >= 0.01:
                            p["turbo_acc"] -= 0.01
                            tail = p["body"][-1] if p["body"] else {"x": p["x"], "y": p["y"]}
                            room.orbs.append({
                                "id": str(uuid.uuid4()),
                                "x": tail["x"],
                                "y": tail["y"],
                                "val": 0.01,
                                "owner_id": pid,
                                "created_at": now,
                            })
                    else:
                        p["boosting"] = False

                    p["x"] += math.cos(p["angle"]) * speed * dt
                    p["y"] += math.sin(p["angle"]) * speed * dt

                    p["body"].insert(0, {"x": p["x"], "y": p["y"]})
                    max_len = int(20 + (p["earned"] * 100))
                    if len(p["body"]) > max_len:
                        p["body"].pop()

                    dist_center = math.hypot(p["x"], p["y"])
                    if dist_center >= room.map_radius:
                        payout = p["entry_cost"] + (p["earned"] * 0.90)
                        escaped_players.append((pid, payout))
                        continue

                    eaten_orbs = []
                    for orb in room.orbs:
                        if orb.get("owner_id") == pid and (now - orb.get("created_at", 0)) < 0.8:
                            continue
                        if math.hypot(p["x"] - orb["x"], p["y"] - orb["y"]) < 25:
                            p["earned"] += orb["val"]
                            eaten_orbs.append(orb)
                    for eo in eaten_orbs:
                        room.orbs.remove(eo)

                    if (now - p.get("spawn_time", 0)) < 3.0:
                        continue

                    for other_id, other in room.players.items():
                        if other_id == pid:
                            continue
                        if (now - other.get("spawn_time", 0)) < 3.0:
                            continue
                        for seg in other["body"][::3]:
                            if math.hypot(p["x"] - seg["x"], p["y"] - seg["y"]) < 16:
                                total_val = p["entry_cost"] + p["earned"]
                                room.spawn_orbs(p["x"], p["y"], total_val * 0.90, scatter=False)
                                room.spawn_orbs(p["x"], p["y"], total_val * 0.10, scatter=True)
                                dead_players.append((pid, "Chocaste con otra serpiente"))
                                break
                        if any(d[0] == pid for d in dead_players):
                            break

                for pid, reason in dead_players:
                    if pid in room.players:
                        ws = room.players[pid]["ws"]
                        try:
                            await ws.send_json({"type": "game_over", "reason": reason, "won": 0})
                        except Exception:
                            pass
                        del room.players[pid]

                for pid, payout in escaped_players:
                    if pid in room.players:
                        p = room.players[pid]
                        db = SessionLocal()
                        user = db.query(User).filter(User.email == norm_email(p["email"])).first()
                        if user:
                            user.balance = round(user.balance + payout, 2)
                            db.commit()
                        db.close()
                        try:
                            await p["ws"].send_json({"type": "escaped", "payout": round(payout, 2)})
                        except Exception:
                            pass
                        del room.players[pid]

                ranking = sorted(
                    [
                        {
                            "name": pl["name"],
                            "val": round(pl["entry_cost"] + pl["earned"], 2),
                            "x": pl["x"],
                            "y": pl["y"],
                        }
                        for pl in room.players.values()
                    ],
                    key=lambda x: x["val"],
                    reverse=True,
                )
                top1 = ranking[0] if ranking else None

                state_payload = {
                    "type": "state",
                    "players": {
                        k: {
                            "name": v["name"],
                            "color": v["color"],
                            "x": v["x"],
                            "y": v["y"],
                            "angle": v["angle"],
                            "body": v["body"],
                            "earned": round(v["earned"], 2),
                        }
                        for k, v in room.players.items()
                    },
                    "orbs": [
                        {"id": o["id"], "x": o["x"], "y": o["y"], "val": o["val"]}
                        for o in room.orbs
                    ],
                    "ranking": ranking[:10],
                    "top1": top1,
                }
                for pid, p in list(room.players.items()):
                    try:
                        rem = max(0, int(p["duration"] - (now - p["start_time"])))
                        await p["ws"].send_json({**state_payload, "you": pid, "time_left": rem})
                    except Exception:
                        pass

        await asyncio.sleep(dt)
@app.on_event("startup")
async def startup_event():
    asyncio.create_task(game_loop())

@app.post("/api/register")
def register(
    email: str = Form(...),
    password: str = Form(...),
    cedula: str = Form(...),
    db: Session = Depends(get_db),
):
    clean = norm_email(email)
    if db.query(User).filter(User.email == clean).first():
        raise HTTPException(status_code=400, detail="Correo ya registrado")
    clean_ci = norm_cedula(cedula)
    if len(clean_ci) < 5:
        raise HTTPException(status_code=400, detail="Escribe una cédula válida")
    if find_cedula_owner(db, clean_ci):
        raise HTTPException(status_code=400, detail="Esa cédula ya está registrada en otra cuenta")
    user = User(
        email=clean,
        hashed_password=pwd_context.hash(password),
        kyc_cedula=clean_ci,
        pm_cedula=cedula.strip(),
    )
    db.add(user)
    db.commit()
    return {"status": "ok", "message": "Registrado. Revisa el tutorial y completa tu KYC."}

@app.post("/api/login")
def login(email: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    clean = norm_email(email)
    user = db.query(User).filter(User.email == clean).first()
    if not user:
        user = db.query(User).filter(User.email == email.strip()).first()
    if not user or not pwd_context.verify(password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Credenciales incorrectas")
    if user.email != clean:
        user.email = clean
        db.commit()
    return {
        "email": user.email,
        "is_manager": user.is_manager,
        "balance": user.balance,
        "kyc_status": user.kyc_status,
        "snake_name": user.snake_name,
        "snake_color": user.snake_color,
        "kyc_cedula": user.kyc_cedula or "",
        "pm_cedula": user.pm_cedula or "",
        "pm_telefono": user.pm_telefono or "",
        "pm_banco": user.pm_banco or "",
    }

@app.get("/api/user/status/{email:path}")
def user_status(email: str, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == norm_email(email)).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return {
        "balance": user.balance,
        "kyc_status": user.kyc_status,
        "is_manager": user.is_manager,
        "snake_name": user.snake_name,
        "snake_color": user.snake_color,
        "kyc_cedula": user.kyc_cedula or "",
    }

@app.post("/api/snake")
def update_snake(
    email: str = Form(...),
    snake_name: str = Form(...),
    snake_color: str = Form(...),
    new_password: str = Form(""),
    db: Session = Depends(get_db),
):
    clean = norm_email(email)
    user = db.query(User).filter(User.email == clean).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    user.snake_name = snake_name.strip() or "Jugador"
    user.snake_color = snake_color.strip() or "#00ff88"
    if new_password.strip():
        if len(new_password.strip()) < 4:
            raise HTTPException(status_code=400, detail="La contraseña debe tener al menos 4 caracteres")
        user.hashed_password = pwd_context.hash(new_password.strip())
    db.commit()
    for mode_rooms in rooms.values():
        for room in mode_rooms:
            for p in room.players.values():
                if norm_email(p["email"]) == clean:
                    p["name"] = user.snake_name
                    p["color"] = user.snake_color
    return {
        "snake_name": user.snake_name,
        "snake_color": user.snake_color,
        "password_updated": bool(new_password.strip()),
    }

@app.post("/api/withdraw_profile")
def save_withdraw_profile(
    email: str = Form(...),
    cedula: str = Form(...),
    telefono: str = Form(...),
    banco: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.email == norm_email(email)).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    user.pm_cedula = cedula.strip()
    user.pm_telefono = telefono.strip()
    user.pm_banco = banco.strip()
    db.commit()
    return {"status": "ok"}

@app.post("/api/chat/send")
def send_chat(
    user_email: str = Form(...),
    category: str = Form(...),
    sender: str = Form(...),
    text: str = Form(...),
    db: Session = Depends(get_db),
):
    msg = ChatMessage(
        user_email=norm_email(user_email),
        category=category.strip(),
        sender=sender.strip(),
        text=text.strip(),
        is_resolved=(sender.strip() == "manager"),
    )
    db.add(msg)
    db.commit()
    return {"status": "ok", "id": msg.id}

@app.get("/api/chat/{category}/{user_email:path}")
def get_user_chat(category: str, user_email: str, db: Session = Depends(get_db)):
    clean = norm_email(user_email)
    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.category == category.strip(), ChatMessage.user_email == clean)
        .order_by(ChatMessage.timestamp.asc(), ChatMessage.id.asc())
        .all()
    )
    return [
        {
            "id": r.id,
            "sender": r.sender,
            "text": r.text,
            "is_resolved": r.is_resolved,
            "timestamp": r.timestamp.strftime("%Y-%m-%d %H:%M"),
        }
        for r in rows
    ]
def require_manager(email: str, db: Session):
    clean = norm_email(email)
    mgr = db.query(User).filter(User.email == clean, User.is_manager == True).first()
    if not mgr:
        raise HTTPException(status_code=403, detail="Solo gerentes")
    return mgr

@app.get("/api/manager/kyc")
def manager_list_kyc(manager_email: str, db: Session = Depends(get_db)):
    require_manager(manager_email, db)
    users = db.query(User).filter(User.kyc_status == "pending").all()
    return [
        {
            "email": u.email,
            "cedula": u.kyc_cedula or u.pm_cedula or "Sin cédula",
            "id_url": "/kyc_files/" + os.path.basename(u.kyc_id_photo.replace("\\", "/")) if u.kyc_id_photo else "",
            "selfie_url": "/kyc_files/" + os.path.basename(u.kyc_selfie_photo.replace("\\", "/")) if u.kyc_selfie_photo else "",
        }
        for u in users
    ]

@app.post("/api/manager/kyc/decision")
def manager_kyc_decision(
    manager_email: str = Form(...),
    user_email: str = Form(...),
    decision: str = Form(...),
    db: Session = Depends(get_db),
):
    require_manager(manager_email, db)
    user = db.query(User).filter(User.email == norm_email(user_email)).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    user.kyc_status = "verified" if decision == "verified" else "rejected"
    db.commit()
    return {"status": user.kyc_status}

@app.get("/api/manager/chats/{category}")
def manager_list_chats(category: str, manager_email: str, db: Session = Depends(get_db)):
    require_manager(manager_email, db)
    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.category == category.strip())
        .order_by(ChatMessage.timestamp.asc(), ChatMessage.id.asc())
        .all()
    )
    out = []
    for r in rows:
        u = db.query(User).filter(User.email == norm_email(r.user_email)).first()
        pm = f"CI: {u.pm_cedula} | Tel: {u.pm_telefono} | Banco: {u.pm_banco}" if (u and u.pm_cedula) else ""
        out.append({
            "id": r.id,
            "user_email": norm_email(r.user_email),
            "sender": r.sender,
            "text": r.text,
            "pm": pm,
            "is_resolved": r.is_resolved,
            "timestamp": r.timestamp.strftime("%Y-%m-%d %H:%M"),
        })
    return out

@app.post("/api/manager/resolve")
def manager_resolve_chat(
    manager_email: str = Form(...),
    msg_id: int = Form(...),
    category: str = Form(...),
    amount: float = Form(0.0),
    reply_text: str = Form(""),
    db: Session = Depends(get_db),
):
    require_manager(manager_email, db)
    msg = db.query(ChatMessage).filter(ChatMessage.id == msg_id).first()
    if not msg:
        raise HTTPException(status_code=404, detail="Mensaje no encontrado")
    target_email = norm_email(msg.user_email)
    db.query(ChatMessage).filter(
        ChatMessage.user_email == msg.user_email,
        ChatMessage.category == category.strip(),
    ).update({"is_resolved": True})
    user = db.query(User).filter(User.email == target_email).first()
    if user and amount > 0:
        if category == "recarga":
            user.balance = round(user.balance + amount, 2)
        elif category == "retiro":
            user.balance = round(max(0.0, user.balance - amount), 2)
    if reply_text.strip():
        db.add(ChatMessage(
            user_email=target_email,
            category=category.strip(),
            sender="manager",
            text=reply_text.strip(),
            amount=amount,
            is_resolved=True,
        ))
    db.commit()
    return {"status": "ok"}

@app.post("/api/manager/add")
def manager_add(
    manager_email: str = Form(...),
    new_email: str = Form(...),
    new_password: str = Form(...),
    db: Session = Depends(get_db),
):
    require_manager(manager_email, db)
    clean = norm_email(new_email)
    existing = db.query(User).filter(User.email == clean).first()
    if existing:
        existing.hashed_password = pwd_context.hash(new_password)
        existing.is_manager = True
        existing.kyc_status = "verified"
    else:
        db.add(User(
            email=clean,
            hashed_password=pwd_context.hash(new_password),
            is_manager=True,
            kyc_status="verified",
        ))
    db.commit()
    return {"status": "ok"}

@app.post("/api/kyc")
async def upload_kyc(
    email: str = Form(...),
    cedula: str = Form(...),
    id_photo: UploadFile = File(...),
    selfie_photo: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.email == norm_email(email)).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    clean_ci = norm_cedula(cedula)
    if len(clean_ci) < 5:
        raise HTTPException(status_code=400, detail="Escribe un número de cédula válido")
    if find_cedula_owner(db, clean_ci, exclude_user_id=user.id):
        raise HTTPException(status_code=400, detail="Esta cédula ya está registrada por otro jugador")

    ext_id = os.path.splitext(id_photo.filename or "cedula.jpg")[1] or ".jpg"
    ext_selfie = os.path.splitext(selfie_photo.filename or "selfie.jpg")[1] or ".jpg"
    id_name = f"{user.id}_cedula_{int(time.time())}{ext_id}"
    selfie_name = f"{user.id}_selfie_{int(time.time())}{ext_selfie}"
    id_path = os.path.join("uploads_kyc", id_name)
    selfie_path = os.path.join("uploads_kyc", selfie_name)

    with open(id_path, "wb") as f:
        f.write(await id_photo.read())
    with open(selfie_path, "wb") as f:
        f.write(await selfie_photo.read())

    user.kyc_cedula = clean_ci
    if not user.pm_cedula:
        user.pm_cedula = cedula.strip()
    user.kyc_id_photo = id_name
    user.kyc_selfie_photo = selfie_name
    user.kyc_status = "pending"
    db.commit()
    return {"status": "pending", "cedula": clean_ci}

@app.get("/api/rooms/{mode}")
def list_rooms(mode: str):
    if mode not in rooms:
        return []
    get_or_create_room(mode)
    return [
        {"room_id": r.room_id, "players": len(r.players), "max": r.max_players}
        for r in rooms[mode]
    ]

@app.websocket("/ws/play/{mode}/{room_id}/{email:path}")
async def websocket_game(websocket: WebSocket, mode: str, room_id: str, email: str):
    await websocket.accept()
    clean = norm_email(email)
    db = SessionLocal()
    user = db.query(User).filter(User.email == clean).first()

    cfg = GAME_MODES.get(mode)
    if not user or user.kyc_status != "verified" or not cfg or user.balance < cfg["cost"]:
        await websocket.send_json({"type": "error", "msg": "Saldo insuficiente o KYC no aprobado"})
        await websocket.close()
        db.close()
        return

    user.balance = round(user.balance - cfg["cost"], 2)
    db.commit()

    snake_name = user.snake_name or "Jugador"
    snake_color = user.snake_color or "#00ff88"
    db.close()

    room = get_or_create_room(mode, room_id)
    pid = str(uuid.uuid4())
    sx, sy, start_angle = find_safe_spawn(room)
    now_ts = time.time()

    room.players[pid] = {
        "ws": websocket,
        "email": clean,
        "name": snake_name,
        "color": snake_color,
        "x": sx,
        "y": sy,
        "angle": start_angle,
        "target_angle": start_angle,
        "boosting": False,
        "turbo_acc": 0.0,
        "entry_cost": cfg["cost"],
        "earned": 0.0,
        "duration": cfg["duration"],
        "start_time": now_ts,
        "spawn_time": now_ts,
        "body": [{"x": sx, "y": sy} for _ in range(20)],
    }

    try:
        while True:
            data = await websocket.receive_json()
            if pid in room.players:
                if "angle" in data:
                    room.players[pid]["target_angle"] = float(data["angle"])
                if "boost" in data:
                    room.players[pid]["boosting"] = bool(data["boost"])
    except WebSocketDisconnect:
        if pid in room.players:
            p = room.players[pid]
            total_val = p["entry_cost"] + p["earned"]
            room.spawn_orbs(p["x"], p["y"], total_val * 0.90, scatter=False)
            room.spawn_orbs(p["x"], p["y"], total_val * 0.10, scatter=True)
            del room.players[pid]

@app.get("/manifest.json")
def manifest():
    return FileResponse("static/manifest.json", media_type="application/manifest+json")

@app.get("/sw.js")
def service_worker():
    return FileResponse("static/sw.js", media_type="application/javascript")

@app.get("/")
def index():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())
