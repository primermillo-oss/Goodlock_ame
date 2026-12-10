import asyncio, json, math, os, random, time, uuid
from aiohttp import web

PORT = int(os.environ.get("PORT", 8765))
MAX_PLAYERS = 50
MAP_RADIUS = 2000
TICK_RATE = 30
BASE_SPEED = 220.0
BOOST_SPEED = 330.0  # 1.5x velocidad al acelerar
INITIAL_TIME = 100.0  # 1.40 minutos = 100 segundos = $1.00

players = {}
orbs = {}


def spawn_orb(x=None, y=None, val=0.01):
  oid = str(uuid.uuid4())[:8]
  if x is None:
    a = random.uniform(0, 2 * math.pi)
    d = random.uniform(0, MAP_RADIUS - 100)
    x, y = math.cos(a) * d, math.sin(a) * d
  orbs[oid] = {"id": oid, "x": x, "y": y, "val": val}


for _ in range(150):
  spawn_orb()


async def game_loop():
  last = time.time()
  while True:
    now = time.time()
    dt, last = now - last, now
    rem = []

    for pid, p in list(players.items()):
      if not p["alive"]:
        continue

      p["time_left"] -= dt
      speed = BASE_SPEED

      # Aceleración: gasta $0.01/seg solo de lo ganado en partida
      if p["boosting"] and p["earned"] >= 0.01:
        speed = BOOST_SPEED
        p["b_acc"] += dt
        if p["b_acc"] >= 1.0:
          p["b_acc"] -= 1.0
          p["earned"] = round(p["earned"] - 0.01, 2)
          spawn_orb(p["segments"][-1][0], p["segments"][-1][1], 0.01)
      else:
        p["boosting"] = False

      # Si se acaba el tiempo de 1:40m muere
      if p["time_left"] <= 0:
        p["alive"], p["status"] = False, "expired"
        for i in range(int(p["earned"] * 100)):
          s = p["segments"][i % len(p["segments"])]
          spawn_orb(
              s[0] + random.uniform(-15, 15), s[1] + random.uniform(-15, 15)
          )
        rem.append(pid)
        continue

      hx, hy = p["segments"][0]
      nx = hx + math.cos(p["angle"]) * speed * dt
      ny = hy + math.sin(p["angle"]) * speed * dt

      # Si toca el borde cerrado sale con lo ganado
      if math.hypot(nx, ny) >= MAP_RADIUS:
        p["alive"], p["status"] = False, "cashed_out"
        rem.append(pid)
        continue

      p["segments"].insert(0, [nx, ny])
      t_len = int(20 + (1.00 + p["earned"]) * 35)
      while len(p["segments"]) > t_len:
        p["segments"].pop()

      # Comer botoncitos ($0.01)
      eaten = [
          oid
          for oid, o in orbs.items()
          if math.hypot(nx - o["x"], ny - o["y"]) < 24
      ]
      for oid in eaten:
        p["earned"] = round(p["earned"] + orbs[oid]["val"], 2)
        del orbs[oid]
        if len(orbs) < 120:
          spawn_orb()

    # Choque contra cuerpo de otra serpiente (no muere con su propio cuerpo)
    alive = [pid for pid, p in players.items() if p["alive"]]
    for pid in alive:
      p = players[pid]
      hx, hy = p["segments"][0]
      for oid in alive:
        if pid == oid:
          continue
        for seg in players[oid]["segments"][2:]:
          if math.hypot(hx - seg[0], hy - seg[1]) < 18:
            p["alive"], p["status"] = False, "died"
            for i in range(int(round((1.00 + p["earned"]) * 100))):
              s = p["segments"][i % len(p["segments"])]
              spawn_orb(
                  s[0] + random.uniform(-25, 25), s[1] + random.uniform(-25, 25)
              )
            rem.append(pid)
            break
        if not p["alive"]:
          break

    # Ranking Top 10
    rank = sorted(
        [
            {
                "id": i,
                "name": p["name"],
                "score": round(1.0 + p["earned"], 2),
                "x": p["segments"][0][0],
                "y": p["segments"][0][1],
            }
            for i, p in players.items()
            if p["alive"]
        ],
        key=lambda x: x["score"],
        reverse=True,
    )[:10]

    payload = json.dumps({
        "type": "state",
        "orbs": list(orbs.values()),
        "ranking": rank,
        "players": {
            i: {
                "name": p["name"],
                "color": p["color"],
                "segments": p["segments"],
                "time_left": round(p["time_left"], 1),
                "earned": p["earned"],
                "alive": p["alive"],
                "status": p["status"],
            }
            for i, p in players.items()
        },
    })

    for pid, p in list(players.items()):
      try:
        await p["ws"].send_str(payload)
      except Exception:
        rem.append(pid)
    for pid in set(rem):
      players.pop(pid, None)
    await asyncio.sleep(1 / TICK_RATE)


async def index(request):
  base_dir = os.path.dirname(os.path.abspath(__file__))
  return web.FileResponse(os.path.join(base_dir, "index.html"))


async def ws_handler(request):
  ws = web.WebSocketResponse()
  await ws.prepare(request)
  pid = str(uuid.uuid4())[:8]
  try:
    async for msg in ws:
      if msg.type == web.WSMsgType.TEXT:
        d = json.loads(msg.data)
        if d["type"] == "join":
          if len(players) >= MAX_PLAYERS:
            await ws.send_str(
                json.dumps({"type": "error", "msg": "Sala llena (50/50)"})
            )
            continue
          a = random.uniform(0, 2 * math.pi)
          dist = random.uniform(0, MAP_RADIUS * 0.6)
          sx, sy = math.cos(a) * dist, math.sin(a) * dist
          players[pid] = {
              "ws": ws,
              "name": d.get("name", "Player")[:14],
              "color": d.get("color", "#32ff64"),
              "segments": [[sx, sy] for _ in range(30)],
              "angle": random.uniform(0, 2 * math.pi),
              "boosting": False,
              "b_acc": 0.0,
              "time_left": INITIAL_TIME,
              "earned": 0.0,
              "alive": True,
              "status": "playing",
          }
          await ws.send_str(json.dumps({"type": "joined", "id": pid}))
        elif d["type"] == "input" and pid in players:
          players[pid]["angle"] = d["angle"]
          players[pid]["boosting"] = d["boosting"]
  finally:
    players.pop(pid, None)
  return ws


async def on_startup(app):
  asyncio.create_task(game_loop())


app = web.Application()
app.on_startup.append(on_startup)
app.router.add_get("/", index)
app.router.add_get("/ws", ws_handler)

if __name__ == "__main__":
  print(f"Servidor listo en http://localhost:{PORT}")
  web.run_app(app, host="0.0.0.0", port=PORT)
