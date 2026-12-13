from datetime import datetime
import json
import os
import random
import re
import sqlite3
from typing import Dict
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

app = FastAPI()
DB_NAME = os.getenv("DB_PATH", "pychat_prod.db")


def normalize_username(raw: str) -> str:
  return re.sub(r"[^a-z0-9_]", "", (raw or "").strip().lower().lstrip("@"))


def init_db():
  conn = sqlite3.connect(DB_NAME)
  c = conn.cursor()
  c.execute("""CREATE TABLE IF NOT EXISTS users (
                    email TEXT PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    about TEXT DEFAULT 'Merhaba! PyChat kullanıyorum.',
                    last_seen TEXT
                )""")
  c.execute("""CREATE TABLE IF NOT EXISTS contacts (
                    owner_email TEXT,
                    contact_email TEXT,
                    alias_name TEXT,
                    PRIMARY KEY (owner_email, contact_email)
                )""")
  c.execute("""CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT,
                    receiver TEXT,
                    content TEXT,
                    timestamp TEXT,
                    status TEXT DEFAULT 'sent',
                    deleted_for_everyone INTEGER DEFAULT 0
                )""")
  conn.commit()
  conn.close()


init_db()
active_connections: Dict[str, WebSocket] = {}


class RegisterLoginRequest(BaseModel):
  email: str
  name: str
  username: str = ""


class ContactRequest(BaseModel):
  owner_email: str
  identifier: str
  alias_name: str = ""


class ProfileRequest(BaseModel):
  email: str
  username: str
  about: str


@app.get("/manifest.json")
def pwa_manifest():
  return JSONResponse({
      "name": "PyChat",
      "short_name": "PyChat",
      "description": "Anlık mesajlaşma, sesli ve görüntülü görüşme uygulaması.",
      "start_url": "/",
      "display": "standalone",
      "background_color": "#111b21",
      "theme_color": "#00a884",
      "orientation": "portrait",
      "icons": [{
          "src": "/icon.svg",
          "sizes": "512x512",
          "type": "image/svg+xml",
          "purpose": "any maskable",
      }],
  })


@app.get("/icon.svg")
def pwa_icon():
  svg = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 512 512'>
      <rect width='512' height='512' rx='110' fill='#00a884'/>
      <path d='M256 104c-92.8 0-168 68.1-168 152 0 38.4 15.8 73.5 41.8 100.3L108 416l67.4-22.5c24.7 9.4 52 14.5 80.6 14.5 92.8 0 168-68.1 168-152s-75.2-152-168-152z' fill='#111b21'/>
    </svg>"""
  return Response(content=svg, media_type="image/svg+xml")


@app.get("/sw.js")
def pwa_sw():
  js = """
    self.addEventListener('install', (e) => { self.skipWaiting(); });
    self.addEventListener('activate', (e) => { return self.clients.claim(); });
    self.addEventListener('fetch', (e) => { e.respondWith(fetch(e.request)); });
    """
  return Response(content=js, media_type="application/javascript")


@app.get("/privacy", response_class=HTMLResponse)
def privacy_policy():
  return """
    <!DOCTYPE html>
    <html lang="tr">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"><title>PyChat Gizlilik Politikası</title>
    <style>body{font-family:sans-serif;max-width:720px;margin:40px auto;padding:0 16px;line-height:1.6;color:#222;}</style></head>
    <body>
      <h1>PyChat Gizlilik Politikası</h1>
      <p><strong>Son Güncelleme:</strong> 2026</p>
      <p>PyChat, kullanıcıların anlık mesajlaşma, sesli arama ve görüntülü görüşme yapabilmesi için yalnızca hizmetin çalışması adına gerekli temel verileri (ad, kullanıcı adı, e-posta adresi ve mesaj kayıtları) işler.</p>
      <h3>Toplanan Veriler ve İzinler</h3>
      <ul>
        <li><strong>Hesap Bilgileri:</strong> Kullanıcı eşleşmesi ve oturum yönetimi için ad, kullanıcı adı ve e-posta adresi saklanır.</li>
        <li><strong>Mikrofon ve Kamera:</strong> Yalnızca kullanıcı sesli veya görüntülü arama başlattığında ya da aramayı kabul ettiğinde anlık iletişim amacıyla kullanılır; sunucuda kaydedilmez.</li>
        <li><strong>Veri Paylaşımı:</strong> Kullanıcı verileri üçüncü taraflara satılmaz veya reklam amacıyla paylaşılmaz.</li>
      </ul>
      <p>Hesap ve veri silme talepleriniz için uygulama yöneticisi ile iletişime geçebilirsiniz.</p>
    </body>
    </html>
    """


@app.post("/api/auth")
def auth_user(req: RegisterLoginRequest):
  email = req.email.strip().lower()
  name = req.name.strip()
  if not email or "@" not in email or "." not in email:
    raise HTTPException(
        status_code=400, detail="Geçerli bir e-posta adresi girin."
    )

  conn = sqlite3.connect(DB_NAME)
  c = conn.cursor()
  now = datetime.now().strftime("%H:%M")

  c.execute(
      "SELECT email, username, name, about FROM users WHERE email = ?", (email,)
  )
  user = c.fetchone()
  desired_uname = normalize_username(req.username)

  if not user:
    if not name:
      conn.close()
      raise HTTPException(
          status_code=400, detail="Yeni kayıt için adınızı girin."
      )
    if not desired_uname:
      base = re.sub(r"[^a-z0-9_]", "", email.split("@")[0].lower()) or "uye"
      desired_uname = f"{base}_{random.randint(10, 99)}"
    if len(desired_uname) < 3:
      conn.close()
      raise HTTPException(
          status_code=400, detail="Kullanıcı adı en az 3 karakter olmalı."
      )

    c.execute("SELECT email FROM users WHERE username = ?", (desired_uname,))
    if c.fetchone():
      desired_uname = f"{desired_uname}_{random.randint(10, 99)}"

    c.execute(
        "INSERT INTO users (email, username, name, last_seen) VALUES (?, ?,"
        " ?, ?)",
        (email, desired_uname, name, now),
    )
    conn.commit()
    user_data = {
        "email": email,
        "username": desired_uname,
        "name": name,
        "about": "Merhaba! PyChat kullanıyorum.",
    }
  else:
    current_uname = user[1]
    current_name = name or user[2]
    if desired_uname and desired_uname != current_uname:
      if len(desired_uname) < 3:
        conn.close()
        raise HTTPException(
            status_code=400, detail="Kullanıcı adı en az 3 karakter olmalı."
        )
      c.execute(
          "SELECT email FROM users WHERE username = ? AND email != ?",
          (desired_uname, email),
      )
      if c.fetchone():
        conn.close()
        raise HTTPException(
            status_code=409, detail="Bu kullanıcı adı zaten alınmış."
        )
      current_uname = desired_uname

    c.execute(
        "UPDATE users SET username = ?, name = ? WHERE email = ?",
        (current_uname, current_name, email),
    )
    conn.commit()
    user_data = {
        "email": email,
        "username": current_uname,
        "name": current_name,
        "about": user[3],
    }

  conn.close()
  return user_data


@app.post("/api/profile")
def update_profile(req: ProfileRequest):
  email = req.email.strip().lower()
  about_text = req.about.strip() or "Merhaba! PyChat kullanıyorum."
  uname = normalize_username(req.username)

  if len(uname) < 3:
    raise HTTPException(
        status_code=400, detail="Kullanıcı adı en az 3 karakter olmalıdır."
    )

  conn = sqlite3.connect(DB_NAME)
  c = conn.cursor()
  c.execute(
      "SELECT email FROM users WHERE username = ? AND email != ?",
      (uname, email),
  )
  if c.fetchone():
    conn.close()
    raise HTTPException(
        status_code=409, detail="Bu kullanıcı adı başka bir kullanıcıda kayıtlı."
    )

  c.execute(
      "UPDATE users SET username = ?, about = ? WHERE email = ?",
      (uname, about_text, email),
  )
  conn.commit()
  conn.close()
  return {"status": "ok", "username": uname, "about": about_text}


@app.post("/api/contacts")
def add_contact(req: ContactRequest):
  owner = req.owner_email.strip().lower()
  ident = req.identifier.strip().lower()
  if not ident:
    raise HTTPException(
        status_code=400, detail="Kullanıcı adı veya e-posta girin."
    )

  conn = sqlite3.connect(DB_NAME)
  c = conn.cursor()

  if ident.startswith("@") or "@" not in ident:
    uname = normalize_username(ident)
    c.execute(
        "SELECT email, username, name FROM users WHERE username = ?", (uname,)
    )
  else:
    c.execute(
        "SELECT email, username, name FROM users WHERE email = ?", (ident,)
    )

  target = c.fetchone()
  if not target:
    conn.close()
    raise HTTPException(
        status_code=404,
        detail="Bu kullanıcı adı veya e-posta sistemde bulunamadı.",
    )

  contact_email = target[0]
  default_label = req.alias_name.strip() or (
      f"@{target[1]}" if target[1] else target[2]
  )

  c.execute(
      "INSERT OR REPLACE INTO contacts (owner_email, contact_email, alias_name)"
      " VALUES (?, ?, ?)",
      (owner, contact_email, default_label),
  )
  conn.commit()
  conn.close()
  return {"status": "ok", "contact_email": contact_email}


@app.get("/api/chats/{email}")
def get_chats(email: str):
  email = email.strip().lower()
  conn = sqlite3.connect(DB_NAME)
  c = conn.cursor()
  c.execute(
      """
        SELECT DISTINCT u.email, u.username, COALESCE(ct.alias_name, u.name), u.about, u.last_seen
        FROM users u
        LEFT JOIN contacts ct ON ct.contact_email = u.email AND ct.owner_email = ?
        WHERE u.email != ? AND (
            ct.owner_email = ?
            OR u.email IN (SELECT sender FROM messages WHERE receiver = ?)
            OR u.email IN (SELECT receiver FROM messages WHERE sender = ?)
        )
    """,
      (email, email, email, email, email),
  )

  rows = c.fetchall()
  chats = []
  for r in rows:
    other = r[0]
    c.execute(
        """
            SELECT content, timestamp, sender, status, deleted_for_everyone FROM messages
            WHERE (sender = ? AND receiver = ?) OR (sender = ? AND receiver = ?)
            ORDER BY id DESC LIMIT 1
        """,
        (email, other, other, email),
    )
    last_msg = c.fetchone()
    last_text = ""
    if last_msg:
      last_text = (
          "🚫 Bu mesaj silindi" if last_msg[4] == 1 else (last_msg[0] or "")
      )
    chats.append({
        "email": other,
        "username": r[1] or "",
        "name": r[2],
        "about": r[3],
        "last_seen": r[4],
        "online": other in active_connections,
        "last_message": last_text,
        "last_time": last_msg[1] if last_msg else "",
    })
  conn.close()
  return chats


@app.get("/api/messages/{user_email}/{other_email}")
def get_messages(user_email: str, other_email: str):
  u = user_email.strip().lower()
  o = other_email.strip().lower()
  conn = sqlite3.connect(DB_NAME)
  c = conn.cursor()
  c.execute(
      """
        SELECT id, sender, receiver, content, timestamp, status, deleted_for_everyone
        FROM messages
        WHERE (sender = ? AND receiver = ?) OR (sender = ? AND receiver = ?)
        ORDER BY id ASC
    """,
      (u, o, o, u),
  )
  msgs = [
      {
          "id": r[0],
          "sender": r[1],
          "receiver": r[2],
          "content": "🚫 Bu mesaj silindi" if r[6] == 1 else r[3],
          "timestamp": r[4],
          "status": r[5],
          "deleted": bool(r[6]),
      }
      for r in c.fetchall()
  ]
  conn.close()
  return msgs


async def broadcast_presence(email: str, online: bool):
  now = datetime.now().strftime("%H:%M")
  if not online:
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE users SET last_seen = ? WHERE email = ?", (now, email))
    conn.commit()
    conn.close()

  payload = json.dumps(
      {"type": "presence", "email": email, "online": online, "last_seen": now}
  )
  for p, ws in list(active_connections.items()):
    if p != email:
      try:
        await ws.send_text(payload)
      except Exception:
        pass


@app.websocket("/ws/{email}")
async def websocket_endpoint(websocket: WebSocket, email: str):
  email = email.strip().lower()
  await websocket.accept()
  active_connections[email] = websocket
  await broadcast_presence(email, True)

  try:
    while True:
      raw = await websocket.receive_text()
      data = json.loads(raw)
      msg_type = data.get("type")

      if msg_type == "message":
        receiver = data["receiver"].strip().lower()
        content = data["content"]
        timestamp = datetime.now().strftime("%H:%M")
        status = "delivered" if receiver in active_connections else "sent"

        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        c.execute(
            "INSERT INTO messages (sender, receiver, content, timestamp, status)"
            " VALUES (?, ?, ?, ?, ?)",
            (email, receiver, content, timestamp, status),
        )
        msg_id = c.lastrowid
        conn.commit()
        conn.close()

        msg_payload = {
            "type": "message",
            "id": msg_id,
            "sender": email,
            "receiver": receiver,
            "content": content,
            "timestamp": timestamp,
            "status": status,
            "deleted": False,
        }
        await websocket.send_text(json.dumps(msg_payload))
        if receiver in active_connections:
          await active_connections[receiver].send_text(json.dumps(msg_payload))

      elif msg_type == "delete_message":
        msg_id = int(data["msg_id"])
        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        c.execute(
            "SELECT sender, receiver FROM messages WHERE id = ?", (msg_id,)
        )
        row = c.fetchone()
        if row and row[0] == email:
          c.execute(
              "UPDATE messages SET deleted_for_everyone = 1 WHERE id = ?",
              (msg_id,),
          )
          conn.commit()
          payload = json.dumps({
              "type": "message_deleted",
              "id": msg_id,
              "sender": row[0],
              "receiver": row[1],
          })
          await websocket.send_text(payload)
          if row[1] in active_connections:
            await active_connections[row[1]].send_text(payload)
        conn.close()

      elif msg_type == "typing":
        receiver = data["receiver"].strip().lower()
        if receiver in active_connections:
          await active_connections[receiver].send_text(
              json.dumps({
                  "type": "typing",
                  "sender": email,
                  "is_typing": data["is_typing"],
              })
          )

      elif msg_type == "read":
        sender = data["sender"].strip().lower()
        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        c.execute(
            "UPDATE messages SET status = 'read' WHERE sender = ? AND receiver ="
            " ? AND status != 'read'",
            (sender, email),
        )
        conn.commit()
        conn.close()
        if sender in active_connections:
          await active_connections[sender].send_text(
              json.dumps({"type": "read_receipt", "reader": email})
          )

      elif msg_type in (
          "call_offer",
          "call_answer",
          "ice_candidate",
          "call_reject",
          "call_end",
      ):
        target = data.get("target", "").strip().lower()
        if target in active_connections:
          forward_data = dict(data)
          forward_data["from"] = email
          await active_connections[target].send_text(json.dumps(forward_data))
        elif msg_type == "call_offer":
          await websocket.send_text(
              json.dumps({"type": "call_unavailable", "target": target})
          )

  except WebSocketDisconnect:
    active_connections.pop(email, None)
    await broadcast_presence(email, False)


HTML_PAGE = """
<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<meta name="theme-color" content="#00a884">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<link rel="manifest" href="/manifest.json">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<title>PyChat</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; -webkit-tap-highlight-color: transparent; }
  body { background: #111b21; color: #e9edef; height: 100dvh; display: flex; justify-content: center; align-items: center; overflow: hidden; }

  #login-screen { background: #202c33; padding: 28px 22px; border-radius: 16px; width: 92%; max-width: 400px; box-shadow: 0 8px 24px rgba(0,0,0,0.4); }
  #login-screen h2 { color: #00a884; margin-bottom: 6px; font-size: 24px; }
  #login-screen p { color: #8696a0; font-size: 13.5px; margin-bottom: 18px; }
  input { width: 100%; padding: 13px; margin-bottom: 10px; border-radius: 10px; border: 1px solid #2a3942; background: #2a3942; color: #fff; outline: none; font-size: 15px; }
  button { width: 100%; padding: 13px; border: none; border-radius: 10px; background: #00a884; color: #111b21; font-weight: bold; cursor: pointer; font-size: 15px; }
  button:hover { background: #06cf9c; }
  .privacy-link { display: block; text-align: center; margin-top: 14px; font-size: 12px; color: #8696a0; text-decoration: none; }

  #app-screen { display: none; width: 100vw; height: 100dvh; max-width: 1320px; background: #222e35; overflow: hidden; }
  @media (min-width: 769px) {
    #app-screen { width: 95vw; height: 92vh; border-radius: 10px; box-shadow: 0 10px 30px rgba(0,0,0,0.5); }
  }

  .sidebar { width: 35%; max-width: 420px; background: #111b21; border-right: 1px solid #2a3942; display: flex; flex-direction: column; height: 100%; }
  .sidebar-header { background: #202c33; padding: 14px 16px; display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .user-badge { font-weight: bold; color: #e9edef; font-size: 16px; }
  .user-sub { font-size: 12px; color: #00a884; }
  .user-email { font-size: 11.5px; color: #8696a0; }
  .header-actions { display: flex; gap: 6px; }
  .small-btn { width: auto; padding: 8px 11px; font-size: 12.5px; border-radius: 8px; }

  .panel-box { background: #202c33; padding: 12px; border-bottom: 1px solid #2a3942; display: none; }
  .panel-box input { margin-bottom: 8px; padding: 10px; }
  .panel-label { font-size: 12px; color: #8696a0; margin-bottom: 4px; display: block; }

  .chat-list { flex: 1; overflow-y: auto; }
  .chat-item { padding: 15px 16px; border-bottom: 1px solid #202c33; cursor: pointer; display: flex; justify-content: space-between; align-items: center; }
  .chat-item:hover, .chat-item.active { background: #2a3942; }
  .chat-name { font-weight: 600; font-size: 15px; }
  .chat-last { font-size: 13px; color: #8696a0; margin-top: 3px; max-width: 230px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .chat-meta { text-align: right; font-size: 11.5px; color: #8696a0; }
  .online-dot { display: inline-block; width: 8px; height: 8px; background: #00a884; border-radius: 50%; margin-right: 6px; }

  .chat-area { flex: 1; display: flex; flex-direction: column; background: #0b141a; position: relative; height: 100%; }
  .chat-header { background: #202c33; padding: 10px 14px; border-bottom: 1px solid #2a3942; display: flex; justify-content: space-between; align-items: center; min-height: 62px; gap: 8px; }
  .header-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .back-btn { display: none; width: auto; padding: 8px 10px; background: #2a3942; color: #e9edef; font-size: 16px; border-radius: 8px; }
  .header-info { display: flex; flex-direction: column; justify-content: center; overflow: hidden; }
  .header-status { font-size: 12px; color: #00a884; margin-top: 1px; }
  .header-about { font-size: 11px; color: #8696a0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .call-actions { display: flex; gap: 6px; flex-shrink: 0; }
  .call-btn { width: auto; padding: 8px 11px; font-size: 13px; background: #2a3942; color: #e9edef; border-radius: 8px; }

  .messages-box { flex: 1; padding: 14px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
  .msg { max-width: 78%; padding: 9px 12px; border-radius: 10px; font-size: 15px; line-height: 1.4; word-wrap: break-word; }
  .msg.me { align-self: flex-end; background: #005c4b; color: #e9edef; border-top-right-radius: 2px; }
  .msg.other { align-self: flex-start; background: #202c33; color: #e9edef; border-top-left-radius: 2px; }
  .msg.deleted-msg { font-style: italic; color: #a3b3bd; }
  .msg-info { font-size: 11px; color: #8696a0; text-align: right; margin-top: 4px; display: flex; justify-content: flex-end; align-items: center; gap: 6px; }
  .del-btn { background: none; border: none; color: #ff8a80; font-size: 11px; cursor: pointer; padding: 0; width: auto; font-weight: normal; }
  .tick-read { color: #53bdeb; font-weight: bold; }

  .emoji-bar { background: #182229; padding: 8px 12px; display: none; gap: 12px; border-top: 1px solid #2a3942; flex-wrap: wrap; }
  .emoji-item { cursor: pointer; font-size: 22px; user-select: none; }

  .input-area { background: #202c33; padding: 10px 12px; display: flex; gap: 8px; align-items: center; }
  .emoji-toggle { width: auto; padding: 10px 12px; background: #2a3942; color: #fff; font-size: 18px; }
  .input-area input { margin: 0; flex: 1; padding: 11px 14px; border-radius: 20px; }
  .input-area button.send-btn { width: auto; padding: 11px 16px; border-radius: 20px; }
  .empty-state { flex: 1; display: flex; justify-content: center; align-items: center; color: #8696a0; flex-direction: column; gap: 8px; padding: 20px; text-align: center; }

  @media (max-width: 768px) {
    .sidebar { width: 100%; max-width: 100%; }
    .chat-area { display: none; width: 100%; }
    #app-screen.mobile-chat-open .sidebar { display: none; }
    #app-screen.mobile-chat-open .chat-area { display: flex; }
    .back-btn { display: inline-block; }
    .msg { max-width: 82%; }
  }

  #call-modal { display: none; position: fixed; inset: 0; background: rgba(11, 20, 26, 0.94); z-index: 999; justify-content: center; align-items: center; flex-direction: column; padding: 16px; }
  .call-card { background: #202c33; border: 1px solid #2a3942; border-radius: 16px; padding: 20px; width: 100%; max-width: 680px; display: flex; flex-direction: column; align-items: center; gap: 14px; }
  .call-title { font-size: 18px; font-weight: bold; color: #e9edef; }
  .call-sub { font-size: 13px; color: #8696a0; }
  .video-grid { display: flex; gap: 10px; width: 100%; justify-content: center; flex-wrap: wrap; }
  video { width: 300px; max-width: 100%; height: 200px; background: #111b21; border-radius: 10px; object-fit: cover; border: 1px solid #2a3942; }
  .call-controls { display: flex; gap: 10px; flex-wrap: wrap; justify-content: center; }
  .ctrl-btn { width: auto; padding: 11px 16px; font-size: 13.5px; border-radius: 10px; background: #2a3942; color: #e9edef; }
  .accept-btn { background: #00a884; color: #111b21; }
  .hangup-btn { background: #e53935; color: #fff; }
</style>
</head>
<body>

<div id="login-screen">
  <h2>PyChat</h2>
  <p>Hesabınızı oluşturun veya giriş yapın.</p>
  <input type="text" id="login-name" placeholder="Adınız Soyadınız">
  <input type="text" id="login-username" placeholder="Kullanıcı adınız (örn: omer_dev)">
  <input type="email" id="login-email" placeholder="E-posta adresiniz">
  <button onclick="loginOrRegister()">Kayıt Ol / Giriş Yap</button>
  <a class="privacy-link" href="/privacy" target="_blank">Gizlilik Politikası</a>
</div>

<div id="app-screen">
  <div class="sidebar">
    <div class="sidebar-header">
      <div>
        <div class="user-badge" id="my-name"></div>
        <div class="user-sub" id="my-username"></div>
        <div class="user-email" id="my-email"></div>
      </div>
      <div class="header-actions">
        <button class="small-btn" onclick="togglePanel('profile-box')">Profil</button>
        <button class="small-btn" onclick="togglePanel('add-contact-box')">+ Kişi</button>
      </div>
    </div>

    <div class="panel-box" id="profile-box">
      <span class="panel-label">Kullanıcı Adı (@ olmadan)</span>
      <input type="text" id="profile-username-input" placeholder="yeni_kullanici_adi">
      <span class="panel-label">Hakkımda</span>
      <input type="text" id="profile-about-input" placeholder="Hakkımda yazını güncelle...">
      <button onclick="saveProfile()">Profili Kaydet</button>
    </div>

    <div class="panel-box" id="add-contact-box">
      <span class="panel-label">@kullanıcı adı veya e-posta</span>
      <input type="text" id="new-contact-ident" placeholder="örn: @ayse veya ayse@mail.com">
      <input type="text" id="new-contact-name" placeholder="Rehberdeki Adı (İsteğe bağlı)">
      <button onclick="addContact()">Kaydet ve Sohbet Başlat</button>
    </div>

    <div class="chat-list" id="chat-list"></div>
  </div>

  <div class="chat-area" id="chat-area">
    <div class="empty-state" id="empty-state">
      <h3>PyChat</h3>
      <p>Sohbet başlatmak için bir kişi seçin veya "+ Kişi" ile @kullanıcıadı ekleyin.</p>
    </div>

    <div id="active-chat-container" style="display:none; flex-direction:column; height:100%;">
      <div class="chat-header">
        <div class="header-left">
          <button class="back-btn" onclick="closeMobileChat()">←</button>
          <div class="header-info">
            <div class="chat-name" id="chat-header-name"></div>
            <div class="header-status" id="chat-header-status"></div>
            <div class="header-about" id="chat-header-about"></div>
          </div>
        </div>
        <div class="call-actions">
          <button class="call-btn" onclick="startCall('audio')" title="Sesli Arama">📞</button>
          <button class="call-btn" onclick="startCall('video')" title="Görüntülü Arama">📹</button>
        </div>
      </div>
      <div class="messages-box" id="messages-box"></div>
      <div class="emoji-bar" id="emoji-bar">
        <span class="emoji-item" onclick="addEmoji('😀')">😀</span>
        <span class="emoji-item" onclick="addEmoji('😂')">😂</span>
        <span class="emoji-item" onclick="addEmoji('😍')">😍</span>
        <span class="emoji-item" onclick="addEmoji('👍')">👍</span>
        <span class="emoji-item" onclick="addEmoji('🔥')">🔥</span>
        <span class="emoji-item" onclick="addEmoji('❤️')">❤️</span>
        <span class="emoji-item" onclick="addEmoji('🎉')">🎉</span>
        <span class="emoji-item" onclick="addEmoji('🙏')">🙏</span>
      </div>
      <div class="input-area">
        <button class="emoji-toggle" onclick="toggleEmojiBar()" title="Emoji">😊</button>
        <input type="text" id="msg-input" placeholder="Mesaj yazın..." oninput="handleTyping()" onkeypress="if(event.key==='Enter') sendMessage()">
        <button class="send-btn" onclick="sendMessage()">Gönder</button>
      </div>
    </div>
  </div>
</div>

<div id="call-modal">
  <div class="call-card">
    <div class="call-title" id="call-title">Arama</div>
    <div class="call-sub" id="call-status">Bağlanıyor...</div>
    <div class="video-grid" id="video-grid">
      <video id="remote-video" autoplay playsinline></video>
      <video id="local-video" autoplay playsinline muted></video>
    </div>
    <div class="call-controls" id="incoming-controls" style="display:none;">
      <button class="ctrl-btn accept-btn" onclick="acceptCall()">Kabul Et</button>
      <button class="ctrl-btn hangup-btn" onclick="rejectCall()">Reddet</button>
    </div>
    <div class="call-controls" id="active-controls" style="display:none;">
      <button class="ctrl-btn" id="mute-btn" onclick="toggleMute()">🎤 Sustur</button>
      <button class="ctrl-btn" id="cam-btn" onclick="toggleCamera()" style="display:none;">📷 Kamera</button>
      <button class="ctrl-btn hangup-btn" onclick="endCall()">Kapat</button>
    </div>
  </div>
</div>

<script>
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }

  let currentUser = null;
  let ws = null;
  let activeChat = null;
  let chats = [];
  let typingTimeout = null;

  let peerConnection = null;
  let localStream = null;
  let callPeer = null;
  let callType = 'audio';
  let pendingOffer = null;
  let isMuted = false;
  let isCamOff = false;

  const rtcConfig = { iceServers: [{ urls: 'stun:stun.l.google.com:19302' }] };

  window.addEventListener('DOMContentLoaded', () => {
    const saved = localStorage.getItem('pychat_user');
    if (saved) {
      try {
        currentUser = JSON.parse(saved);
        document.getElementById('login-screen').style.display = 'none';
        document.getElementById('app-screen').style.display = 'flex';
        renderUserHeader();
        connectWebSocket();
        loadChats();
      } catch (e) {}
    }
  });

  async function loginOrRegister() {
    const name = document.getElementById('login-name').value;
    const username = document.getElementById('login-username').value;
    const email = document.getElementById('login-email').value;

    const res = await fetch('/api/auth', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name, username, email})
    });
    const data = await res.json();
    if (res.ok) {
      currentUser = data;
      localStorage.setItem('pychat_user', JSON.stringify(currentUser));
      document.getElementById('login-screen').style.display = 'none';
      document.getElementById('app-screen').style.display = 'flex';
      renderUserHeader();
      connectWebSocket();
      loadChats();
    } else {
      alert(data.detail);
    }
  }

  function renderUserHeader() {
    document.getElementById('my-name').innerText = currentUser.name;
    document.getElementById('my-username').innerText = currentUser.username ? `@${currentUser.username}` : '';
    document.getElementById('my-email').innerText = currentUser.email;
    document.getElementById('profile-username-input').value = currentUser.username || '';
    document.getElementById('profile-about-input').value = currentUser.about || '';
  }

  function togglePanel(id) {
    ['profile-box', 'add-contact-box'].forEach(boxId => {
      const el = document.getElementById(boxId);
      el.style.display = (boxId === id && el.style.display !== 'block') ? 'block' : 'none';
    });
  }

  async function saveProfile() {
    const username = document.getElementById('profile-username-input').value;
    const about = document.getElementById('profile-about-input').value;
    const res = await fetch('/api/profile', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({email: currentUser.email, username, about})
    });
    const data = await res.json();
    if (res.ok) {
      currentUser.username = data.username;
      currentUser.about = data.about;
      localStorage.setItem('pychat_user', JSON.stringify(currentUser));
      renderUserHeader();
      document.getElementById('profile-box').style.display = 'none';
    } else {
      alert(data.detail);
    }
  }

  function connectWebSocket() {
    const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
    ws = new WebSocket(`${protocol}://${location.host}/ws/${encodeURIComponent(currentUser.email)}`);
    ws.onclose = () => {
      setTimeout(() => { if (currentUser) connectWebSocket(); }, 3000);
    };
    ws.onmessage = async (event) => {
      const data = JSON.parse(event.data);
      if (data.type === 'message') {
        loadChats();
        if (activeChat && (data.sender === activeChat.email || data.receiver === activeChat.email)) {
          appendMessage(data);
          if (data.sender === activeChat.email) {
            ws.send(JSON.stringify({type: 'read', sender: activeChat.email}));
          }
        }
      } else if (data.type === 'message_deleted') {
        loadChats();
        if (activeChat && (data.sender === activeChat.email || data.receiver === activeChat.email)) {
          openChat(activeChat);
        }
      } else if (data.type === 'presence') {
        loadChats();
        if (activeChat && activeChat.email === data.email) {
          document.getElementById('chat-header-status').innerText = data.online ? 'çevrimiçi' : `son görülme: ${data.last_seen}`;
        }
      } else if (data.type === 'typing') {
        if (activeChat && activeChat.email === data.sender) {
          document.getElementById('chat-header-status').innerText = data.is_typing ? 'yazıyor...' : 'çevrimiçi';
        }
      } else if (data.type === 'read_receipt') {
        if (activeChat && activeChat.email === data.reader) {
          document.querySelectorAll('.tick').forEach(el => {
            el.innerText = '✓✓';
            el.classList.add('tick-read');
          });
        }
      } else if (data.type === 'call_offer') {
        handleIncomingCall(data);
      } else if (data.type === 'call_answer') {
        if (peerConnection) {
          await peerConnection.setRemoteDescription(new RTCSessionDescription(data.answer));
          document.getElementById('call-status').innerText = 'Görüşme bağlandı';
        }
      } else if (data.type === 'ice_candidate') {
        if (peerConnection && data.candidate) {
          try { await peerConnection.addIceCandidate(new RTCIceCandidate(data.candidate)); } catch (e) {}
        }
      } else if (data.type === 'call_reject') {
        alert('Arama reddedildi.');
        cleanupCall();
      } else if (data.type === 'call_end') {
        cleanupCall();
      } else if (data.type === 'call_unavailable') {
        alert('Karşı taraf şu an çevrimiçi değil.');
        cleanupCall();
      }
    };
  }

  async function initMedia(type) {
    localStream = await navigator.mediaDevices.getUserMedia({
      audio: true,
      video: type === 'video' ? { width: 640, height: 480 } : false
    });
    document.getElementById('local-video').srcObject = localStream;
    document.getElementById('video-grid').style.display = type === 'video' ? 'flex' : 'none';
    document.getElementById('cam-btn').style.display = type === 'video' ? 'inline-block' : 'none';
  }

  function createPeerConnection(targetEmail) {
    peerConnection = new RTCPeerConnection(rtcConfig);
    if (localStream) localStream.getTracks().forEach(t => peerConnection.addTrack(t, localStream));
    peerConnection.ontrack = (e) => { document.getElementById('remote-video').srcObject = e.streams[0]; };
    peerConnection.onicecandidate = (e) => {
      if (e.candidate && ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'ice_candidate', target: targetEmail, candidate: e.candidate }));
      }
    };
  }

  async function startCall(type) {
    if (!activeChat) return;
    callPeer = activeChat.email;
    callType = type;
    isMuted = false; isCamOff = false;
    try {
      await initMedia(type);
      createPeerConnection(callPeer);
      const offer = await peerConnection.createOffer();
      await peerConnection.setLocalDescription(offer);
      document.getElementById('call-modal').style.display = 'flex';
      document.getElementById('call-title').innerText = `${type === 'video' ? '📹 Görüntülü' : '📞 Sesli'} Arama: ${activeChat.name}`;
      document.getElementById('call-status').innerText = 'Çalıyor...';
      document.getElementById('incoming-controls').style.display = 'none';
      document.getElementById('active-controls').style.display = 'flex';
      ws.send(JSON.stringify({ type: 'call_offer', target: callPeer, callType: type, callerName: currentUser.name, offer }));
    } catch (err) {
      alert('Mikrofon/kamera erişimi reddedildi.');
      cleanupCall();
    }
  }

  function handleIncomingCall(data) {
    if (peerConnection || pendingOffer) {
      ws.send(JSON.stringify({ type: 'call_reject', target: data.from }));
      return;
    }
    callPeer = data.from;
    callType = data.callType || 'audio';
    pendingOffer = data.offer;
    document.getElementById('call-modal').style.display = 'flex';
    document.getElementById('call-title').innerText = `${callType === 'video' ? '📹 Görüntülü' : '📞 Sesli'} Arama`;
    document.getElementById('call-status').innerText = `${data.callerName || callPeer} arıyor...`;
    document.getElementById('video-grid').style.display = 'none';
    document.getElementById('incoming-controls').style.display = 'flex';
    document.getElementById('active-controls').style.display = 'none';
  }

  async function acceptCall() {
    try {
      await initMedia(callType);
      createPeerConnection(callPeer);
      await peerConnection.setRemoteDescription(new RTCSessionDescription(pendingOffer));
      const answer = await peerConnection.createAnswer();
      await peerConnection.setLocalDescription(answer);
      ws.send(JSON.stringify({ type: 'call_answer', target: callPeer, answer }));
      pendingOffer = null;
      document.getElementById('incoming-controls').style.display = 'none';
      document.getElementById('active-controls').style.display = 'flex';
      document.getElementById('call-status').innerText = 'Görüşme bağlandı';
    } catch (err) {
      alert('Mikrofon veya kamera açılamadı.');
      rejectCall();
    }
  }

  function rejectCall() {
    if (callPeer && ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'call_reject', target: callPeer }));
    cleanupCall();
  }

  function endCall() {
    if (callPeer && ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'call_end', target: callPeer }));
    cleanupCall();
  }

  function toggleMute() {
    if (!localStream) return;
    isMuted = !isMuted;
    localStream.getAudioTracks().forEach(t => t.enabled = !isMuted);
    document.getElementById('mute-btn').innerText = isMuted ? '🔇 Aç' : '🎤 Sustur';
  }

  function toggleCamera() {
    if (!localStream) return;
    isCamOff = !isCamOff;
    localStream.getVideoTracks().forEach(t => t.enabled = !isCamOff);
    document.getElementById('cam-btn').innerText = isCamOff ? '📷 Aç' : '📷 Kapat';
  }

  function cleanupCall() {
    if (peerConnection) { peerConnection.close(); peerConnection = null; }
    if (localStream) { localStream.getTracks().forEach(t => t.stop()); localStream = null; }
    document.getElementById('local-video').srcObject = null;
    document.getElementById('remote-video').srcObject = null;
    document.getElementById('call-modal').style.display = 'none';
    callPeer = null; pendingOffer = null;
  }

  async function addContact() {
    const identifier = document.getElementById('new-contact-ident').value;
    const alias_name = document.getElementById('new-contact-name').value;
    const res = await fetch('/api/contacts', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({owner_email: currentUser.email, identifier, alias_name})
    });
    const data = await res.json();
    if (res.ok) {
      document.getElementById('new-contact-ident').value = '';
      document.getElementById('new-contact-name').value = '';
      document.getElementById('add-contact-box').style.display = 'none';
      await loadChats();
    } else {
      alert(data.detail);
    }
  }

  async function loadChats() {
    const res = await fetch(`/api/chats/${encodeURIComponent(currentUser.email)}`);
    chats = await res.json();
    const list = document.getElementById('chat-list');
    list.innerHTML = '';
    chats.forEach(c => {
      const div = document.createElement('div');
      div.className = 'chat-item' + (activeChat && activeChat.email === c.email ? ' active' : '');
      div.onclick = () => openChat(c);
      const unameLabel = c.username ? `@${c.username}` : c.email;
      div.innerHTML = `
        <div>
          <div class="chat-name">${c.online ? '<span class="online-dot"></span>' : ''}${c.name} <span style="font-size:11.5px;color:#00a884;font-weight:normal;">${unameLabel}</span></div>
          <div class="chat-last">${c.last_message || c.email}</div>
        </div>
        <div class="chat-meta">${c.last_time}</div>
      `;
      list.appendChild(div);
    });
  }

  async function openChat(chat) {
    activeChat = chat;
    document.getElementById('app-screen').classList.add('mobile-chat-open');
    document.getElementById('empty-state').style.display = 'none';
    document.getElementById('active-chat-container').style.display = 'flex';
    const unameText = chat.username ? `@${chat.username}` : chat.email;
    document.getElementById('chat-header-name').innerText = `${chat.name} (${unameText})`;
    document.getElementById('chat-header-status').innerText = chat.online ? 'çevrimiçi' : `son görülme: ${chat.last_seen || 'bilinmiyor'}`;
    document.getElementById('chat-header-about').innerText = chat.about || '';

    const res = await fetch(`/api/messages/${encodeURIComponent(currentUser.email)}/${encodeURIComponent(chat.email)}`);
    const msgs = await res.json();
    const box = document.getElementById('messages-box');
    box.innerHTML = '';
    msgs.forEach(appendMessage);
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({type: 'read', sender: chat.email}));
    }
    loadChats();
  }

  function closeMobileChat() {
    activeChat = null;
    document.getElementById('app-screen').classList.remove('mobile-chat-open');
  }

  function appendMessage(msg) {
    const box = document.getElementById('messages-box');
    const isMe = msg.sender === currentUser.email;
    const div = document.createElement('div');
    div.className = 'msg ' + (isMe ? 'me' : 'other') + (msg.deleted ? ' deleted-msg' : '');

    let ticks = '';
    if (isMe && !msg.deleted) {
      if (msg.status === 'read') ticks = '<span class="tick tick-read">✓✓</span>';
      else if (msg.status === 'delivered') ticks = '<span class="tick">✓✓</span>';
      else ticks = '<span class="tick">✓</span>';
    }

    const delBtn = (isMe && !msg.deleted && msg.id)
      ? `<button class="del-btn" onclick="deleteMessage(${msg.id})">Sil</button>`
      : '';

    div.innerHTML = `
      <div>${msg.content}</div>
      <div class="msg-info">${delBtn}<span>${msg.timestamp}</span> ${ticks}</div>
    `;
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
  }

  function deleteMessage(msgId) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({type: 'delete_message', msg_id: msgId}));
  }

  function toggleEmojiBar() {
    const bar = document.getElementById('emoji-bar');
    bar.style.display = bar.style.display === 'flex' ? 'none' : 'flex';
  }

  function addEmoji(emoji) {
    const input = document.getElementById('msg-input');
    input.value += emoji;
    input.focus();
  }

  function sendMessage() {
    const input = document.getElementById('msg-input');
    const content = input.value.trim();
    if (!content || !activeChat) return;
    ws.send(JSON.stringify({type: 'message', receiver: activeChat.email, content}));
    ws.send(JSON.stringify({type: 'typing', receiver: activeChat.email, is_typing: false}));
    input.value = '';
  }

  function handleTyping() {
    if (!activeChat) return;
    ws.send(JSON.stringify({type: 'typing', receiver: activeChat.email, is_typing: true}));
    clearTimeout(typingTimeout);
    typingTimeout = setTimeout(() => {
      ws.send(JSON.stringify({type: 'typing', receiver: activeChat.email, is_typing: false}));
    }, 1500);
  }
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def get_ui():
  return HTML_PAGE


if __name__ == "__main__":
    import os
    import uvicorn

    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
