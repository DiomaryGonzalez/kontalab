"""KontaLab v2 - inventario y contabilidad para PYMES. Flask + SQLite, con login y roles."""
import sqlite3, os, re, secrets, time, io, hashlib, smtplib, threading
from datetime import date, timedelta, datetime
from email.message import EmailMessage
from functools import wraps
from flask import Flask, jsonify, request, send_from_directory, send_file, g, session, redirect
from werkzeug.security import generate_password_hash, check_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("KONTALAB_DB", os.path.join(BASE, "kontalab.db"))
app = Flask(__name__, static_folder=os.path.join(BASE, "static"))
if hasattr(time, "tzset"): os.environ.setdefault("TZ", "America/Bogota"); time.tzset()
KEYF = os.path.join(BASE, ".secret")
if not os.path.exists(KEYF): open(KEYF, "w").write(secrets.token_hex(32))
app.secret_key = os.environ.get("SECRET_KEY") or open(KEYF).read()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("HTTPS") == "1",
                  PERMANENT_SESSION_LIFETIME=60 * 60 * 12)

SCHEMA = """
CREATE TABLE IF NOT EXISTS usuarios(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL, pass_hash TEXT NOT NULL,
  rol TEXT NOT NULL CHECK(rol IN ('admin','vendedor','empresa')), negocio TEXT DEFAULT '', nit TEXT DEFAULT '',
  llave_breb TEXT DEFAULT '', activo INTEGER DEFAULT 1, creado TEXT);
CREATE TABLE IF NOT EXISTS productos(
  id INTEGER PRIMARY KEY, cuenta_id INTEGER NOT NULL REFERENCES usuarios(id), codigo TEXT NOT NULL, nombre TEXT NOT NULL,
  categoria TEXT DEFAULT '', costo REAL NOT NULL DEFAULT 0, precio REAL NOT NULL DEFAULT 0,
  stock REAL NOT NULL DEFAULT 0, stock_min REAL NOT NULL DEFAULT 0, activo INTEGER DEFAULT 1, UNIQUE(cuenta_id, codigo));
CREATE TABLE IF NOT EXISTS clientes(
  id INTEGER PRIMARY KEY, cuenta_id INTEGER NOT NULL REFERENCES usuarios(id), nombre TEXT NOT NULL, documento TEXT,
  telefono TEXT DEFAULT '', tipo TEXT NOT NULL DEFAULT 'cliente_recurrente', autoriza_datos INTEGER NOT NULL DEFAULT 0,
  UNIQUE(cuenta_id, documento));
CREATE TABLE IF NOT EXISTS ventas(
  id INTEGER PRIMARY KEY, cuenta_id INTEGER NOT NULL, fecha TEXT NOT NULL, cliente_id INTEGER REFERENCES clientes(id), total REAL NOT NULL);
CREATE TABLE IF NOT EXISTS venta_items(
  id INTEGER PRIMARY KEY, venta_id INTEGER NOT NULL REFERENCES ventas(id),
  producto_id INTEGER NOT NULL REFERENCES productos(id), cantidad REAL NOT NULL, precio REAL NOT NULL);
CREATE TABLE IF NOT EXISTS movimientos(
  id INTEGER PRIMARY KEY, cuenta_id INTEGER NOT NULL, fecha TEXT NOT NULL, producto_id INTEGER NOT NULL REFERENCES productos(id),
  tipo TEXT NOT NULL CHECK(tipo IN ('compra','venta','ajuste')), cantidad REAL NOT NULL, nota TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS transacciones(
  id INTEGER PRIMARY KEY, cuenta_id INTEGER NOT NULL, fecha TEXT NOT NULL, tipo TEXT NOT NULL CHECK(tipo IN ('ingreso','egreso')),
  concepto TEXT NOT NULL, monto REAL NOT NULL CHECK(monto>0), origen TEXT DEFAULT 'manual');
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY, cuenta_id INTEGER NOT NULL REFERENCES usuarios(id), asunto TEXT NOT NULL, mensaje TEXT NOT NULL,
  estado TEXT NOT NULL DEFAULT 'abierto', respuesta TEXT DEFAULT '', atendido_por TEXT DEFAULT '', atendido TEXT, creado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cierres(
  id INTEGER PRIMARY KEY, cuenta_id INTEGER NOT NULL REFERENCES usuarios(id), fecha TEXT NOT NULL, creado TEXT NOT NULL,
  ventas_n INTEGER, ventas_total REAL, efectivo REAL, bre_b REAL, nequi REAL, daviplata REAL, domicilios REAL, egresos REAL,
  fondo REAL, esperado REAL, contado REAL, diferencia REAL, nota TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS reset_tokens(
  id INTEGER PRIMARY KEY, usuario_id INTEGER NOT NULL REFERENCES usuarios(id), token_hash TEXT NOT NULL UNIQUE, expira REAL NOT NULL, usado INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS cobros(
  id INTEGER PRIMARY KEY, cuenta_id INTEGER NOT NULL, fecha TEXT NOT NULL, concepto TEXT NOT NULL,
  monto REAL NOT NULL CHECK(monto>0), estado TEXT NOT NULL DEFAULT 'pendiente');
"""

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB); g.db.row_factory = sqlite3.Row; g.db.execute("PRAGMA foreign_keys=ON")
    return g.db

@app.teardown_appcontext
def close(_):
    c = g.pop("db", None)
    if c: c.close()

def rows(sql, args=()): return [dict(r) for r in db().execute(sql, args).fetchall()]
def err(msg, code=400): return jsonify(error=msg), code
def num(v, default=0):
    try: return float(v) if v not in (None, "") else default
    except ValueError: raise ValueError("Número inválido")

def auth(*roles):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            u = db().execute("SELECT * FROM usuarios WHERE id=? AND activo=1", (session.get("uid"),)).fetchone()
            if not u: session.clear(); return err("No autenticado", 401)
            if roles and u["rol"] not in roles: return err("Sin permiso", 403)
            g.u = u; g.cid = u["id"]
            return f(*a, **k)
        return w
    return deco
NEG = ("vendedor", "empresa")

def init():
    c = sqlite3.connect(DB); c.executescript(SCHEMA)
    cols = {r[1] for r in c.execute("PRAGMA table_info(ventas)")}
    for n, ddl in (("entrega", "TEXT NOT NULL DEFAULT 'mostrador'"), ("domicilio", "REAL NOT NULL DEFAULT 0"),
                   ("direccion", "TEXT DEFAULT ''"), ("metodo_pago", "TEXT NOT NULL DEFAULT 'efectivo'")):
        if n not in cols: c.execute(f"ALTER TABLE ventas ADD COLUMN {n} {ddl}")
    pw = os.environ.get("ADMIN_PASSWORD", "admin")   # EN PRODUCCIÓN define ADMIN_PASSWORD o cámbiala desde el panel
    for em in ("dyogonzalezd@poligran.edu.co", "admin"):
        if not c.execute("SELECT 1 FROM usuarios WHERE email=?", (em,)).fetchone():
            c.execute("INSERT INTO usuarios(email,nombre,pass_hash,rol,creado) VALUES(?,?,?,?,?)",
                      (em, "Administrador", generate_password_hash(pw), "admin", date.today().isoformat()))
    if os.environ.get("KONTALAB_DEMO") == "1" and not c.execute("SELECT 1 FROM usuarios WHERE email='demo@kontalab.com'").fetchone():
        cur = c.execute("INSERT INTO usuarios(email,nombre,pass_hash,rol,negocio,creado) VALUES(?,?,?,?,?,?)",
                        ("demo@kontalab.com", "Cuenta demo", generate_password_hash("demo1234"), "empresa", "Muebles Demo S.A.S.", date.today().isoformat()))
        c.executemany("INSERT INTO productos(cuenta_id,codigo,nombre,categoria,costo,precio,stock,stock_min) VALUES(?,?,?,?,?,?,?,?)", [
            (cur.lastrowid, "MUE-001", "Silla en madera de pino", "Muebles", 85000, 140000, 12, 4),
            (cur.lastrowid, "MUE-002", "Mesa de centro", "Muebles", 120000, 210000, 3, 4)])
    c.commit(); c.close()

# ---------- Autenticación ----------
fails = {}
@app.post("/api/registro")
def registro():
    d = request.json or {}
    email = (d.get("email") or "").strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email): return err("Escribe un correo válido")
    if len(d.get("password") or "") < 8: return err("La contraseña debe tener mínimo 8 caracteres")
    if d.get("rol") not in NEG or not (d.get("nombre") or "").strip(): return err("Completa tu nombre y el tipo de cuenta")
    try:
        db().execute("INSERT INTO usuarios(email,nombre,pass_hash,rol,negocio,nit,creado) VALUES(?,?,?,?,?,?,?)",
                     (email, d["nombre"].strip(), generate_password_hash(d["password"]), d["rol"], d.get("negocio", "").strip(), d.get("nit", "").strip(), date.today().isoformat()))
        db().commit()
    except sqlite3.IntegrityError:
        return err("Ese correo ya está registrado")
    return jsonify(ok=True), 201

@app.post("/api/login")
def login():
    d = request.json or {}; email = (d.get("email") or "").strip().lower()
    f = [t for t in fails.get(email, []) if time.time() - t < 300]
    if len(f) >= 5: return err("Demasiados intentos. Espera 5 minutos.", 429)
    u = db().execute("SELECT * FROM usuarios WHERE email=? AND activo=1", (email,)).fetchone()
    if not u or not check_password_hash(u["pass_hash"], d.get("password") or ""):
        fails[email] = f + [time.time()]; return err("Correo o contraseña incorrectos", 401)
    fails.pop(email, None); session.clear(); session.permanent = True; session["uid"] = u["id"]
    return jsonify(rol=u["rol"])

def enviar_correo(para, asunto, texto):
    host = os.environ.get("SMTP_HOST")
    if not host:
        print(f"\n[CORREO SIN CONFIGURAR] Para: {para}\nAsunto: {asunto}\n{texto}\n"); return
    m = EmailMessage(); m["From"] = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER", ""); m["To"] = para; m["Subject"] = asunto; m.set_content(texto)
    def go():
        try:
            ssl = os.environ.get("SMTP_SSL") == "1"
            with (smtplib.SMTP_SSL if ssl else smtplib.SMTP)(host, int(os.environ.get("SMTP_PORT", 465 if ssl else 587)), timeout=20) as s:
                if not ssl: s.starttls()
                if os.environ.get("SMTP_USER"): s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASS", ""))
                s.send_message(m)
        except Exception as e: print("Error enviando correo:", e)
    threading.Thread(target=go, daemon=True).start()

@app.post("/api/olvide")
def olvide():
    email = ((request.json or {}).get("email") or "").strip().lower()
    key = "reset:" + email; f = [t for t in fails.get(key, []) if time.time() - t < 900]
    if len(f) >= 3: return err("Demasiadas solicitudes. Intenta de nuevo en unos minutos.", 429)
    fails[key] = f + [time.time()]
    u = db().execute("SELECT * FROM usuarios WHERE email=? AND activo=1", (email,)).fetchone()
    if u and "@" in email:
        tok = secrets.token_urlsafe(32)
        db().execute("INSERT INTO reset_tokens(usuario_id,token_hash,expira) VALUES(?,?,?)", (u["id"], hashlib.sha256(tok.encode()).hexdigest(), time.time() + 3600)); db().commit()
        base = (os.environ.get("BASE_URL") or request.host_url).rstrip("/")
        enviar_correo(email, "Restablece tu contraseña de KontaLab", f"Hola {u['nombre']},\n\nPara crear una nueva contraseña abre este enlace (vence en 1 hora):\n{base}/restablecer?token={tok}\n\nSi no fuiste tú, ignora este correo.\n\nKontaLab")
    return jsonify(ok=True, mensaje="Si el correo está registrado, te enviamos un enlace para restablecer la contraseña. Revisa también la carpeta de spam.")

@app.post("/api/restablecer")
def restablecer():
    d = request.json or {}
    if len(d.get("password") or "") < 8: return err("La contraseña debe tener mínimo 8 caracteres")
    h = hashlib.sha256((d.get("token") or "").encode()).hexdigest()
    t = db().execute("SELECT * FROM reset_tokens WHERE token_hash=? AND usado=0 AND expira>?", (h, time.time())).fetchone()
    if not t: return err("El enlace no es válido o ya venció. Solicita uno nuevo.")
    db().execute("UPDATE usuarios SET pass_hash=? WHERE id=?", (generate_password_hash(d["password"]), t["usuario_id"]))
    db().execute("UPDATE reset_tokens SET usado=1 WHERE usuario_id=?", (t["usuario_id"],)); db().commit()
    return jsonify(ok=True)

@app.post("/api/logout")
def logout(): session.clear(); return jsonify(ok=True)

@app.get("/api/yo")
@auth()
def yo():
    u = g.u; return jsonify(id=u["id"], nombre=u["nombre"], email=u["email"], rol=u["rol"], negocio=u["negocio"], llave_breb=u["llave_breb"])

@app.post("/api/perfil")
@auth(*NEG)
def perfil():
    d = request.json or {}
    db().execute("UPDATE usuarios SET llave_breb=?, negocio=? WHERE id=?", ((d.get("llave_breb") or "").strip(), (d.get("negocio") or "").strip(), g.cid))
    db().commit(); return jsonify(ok=True)

# ---------- Administrador ----------
@app.get("/api/admin/usuarios")
@auth("admin")
def admin_usuarios():
    return jsonify(rows("""SELECT id,email,nombre,rol,negocio,activo,creado,
      (SELECT COUNT(*) FROM productos p WHERE p.cuenta_id=usuarios.id) productos,
      (SELECT COUNT(*) FROM ventas v WHERE v.cuenta_id=usuarios.id) ventas FROM usuarios ORDER BY id DESC"""))

@app.post("/api/admin/usuarios/<int:uid>")
@auth("admin")
def admin_editar(uid):
    d = request.json or {}
    if uid == g.cid and ("activo" in d or "rol" in d): return err("No puedes cambiar tu propio rol o estado")
    if "activo" in d: db().execute("UPDATE usuarios SET activo=? WHERE id=?", (1 if d["activo"] else 0, uid))
    if d.get("rol") in ("admin",) + NEG: db().execute("UPDATE usuarios SET rol=? WHERE id=?", (d["rol"], uid))
    if d.get("password"):
        if len(d["password"]) < 8: return err("La contraseña debe tener mínimo 8 caracteres")
        db().execute("UPDATE usuarios SET pass_hash=? WHERE id=?", (generate_password_hash(d["password"]), uid))
    db().commit(); return jsonify(ok=True)

@app.delete("/api/admin/usuarios/<int:uid>")
@auth("admin")
def admin_borrar(uid):
    if uid == g.cid: return err("No puedes eliminar tu propia cuenta")
    c = db()
    c.execute("DELETE FROM venta_items WHERE venta_id IN (SELECT id FROM ventas WHERE cuenta_id=?)", (uid,))
    for t in ("ventas", "movimientos", "transacciones", "cobros", "tickets", "cierres", "clientes", "productos"):
        c.execute(f"DELETE FROM {t} WHERE cuenta_id=?", (uid,))
    c.execute("DELETE FROM reset_tokens WHERE usuario_id=?", (uid,)); c.execute("DELETE FROM usuarios WHERE id=?", (uid,)); c.commit()
    return jsonify(ok=True)

@app.get("/api/admin/stats")
@auth("admin")
def admin_stats():
    return jsonify(hoy=date.today().isoformat(),
        por_rol=rows("SELECT rol, COUNT(*) n FROM usuarios WHERE rol IN ('vendedor','empresa') GROUP BY rol"),
        por_mes=rows("SELECT substr(creado,1,7) mes, rol, COUNT(*) n FROM usuarios WHERE rol IN ('vendedor','empresa') GROUP BY mes, rol"),
        recientes=rows("SELECT nombre, email, rol, negocio, creado, activo FROM usuarios WHERE rol IN ('vendedor','empresa') ORDER BY id DESC LIMIT 15"),
        tickets=rows("SELECT estado, COUNT(*) n FROM tickets GROUP BY estado"))

@app.get("/api/admin/tickets")
@auth("admin")
def admin_tickets():
    return jsonify(rows("""SELECT t.*, u.nombre, u.email, u.rol, u.negocio FROM tickets t JOIN usuarios u ON u.id=t.cuenta_id
        ORDER BY CASE t.estado WHEN 'abierto' THEN 0 WHEN 'en_proceso' THEN 1 ELSE 2 END, t.id DESC LIMIT 200"""))

@app.post("/api/admin/tickets/<int:tid>")
@auth("admin")
def admin_ticket(tid):
    d = request.json or {}
    est = d.get("estado") if d.get("estado") in ("abierto", "en_proceso", "cerrado") else "en_proceso"
    db().execute("UPDATE tickets SET estado=?, respuesta=?, atendido_por=?, atendido=? WHERE id=?",
                 (est, (d.get("respuesta") or "").strip()[:2000], g.u["email"], date.today().isoformat(), tid))
    db().commit(); return jsonify(ok=True)

@app.post("/api/tickets")
@auth(*NEG)
def crear_ticket():
    d = request.json or {}
    if not (d.get("asunto") or "").strip() or not (d.get("mensaje") or "").strip(): return err("Escribe el asunto y el mensaje")
    db().execute("INSERT INTO tickets(cuenta_id,asunto,mensaje,creado) VALUES(?,?,?,?)", (g.cid, d["asunto"].strip()[:120], d["mensaje"].strip()[:2000], date.today().isoformat()))
    db().commit(); return jsonify(ok=True), 201

@app.get("/api/tickets")
@auth(*NEG)
def mis_tickets(): return jsonify(rows("SELECT id,asunto,mensaje,estado,respuesta,creado FROM tickets WHERE cuenta_id=? ORDER BY id DESC LIMIT 50", (g.cid,)))

@app.get("/api/backup")
@auth("admin")
def backup(): return send_file(DB, as_attachment=True, download_name=f"kontalab-{date.today()}.db")

# ---------- Productos ----------
@app.get("/api/productos")
@auth(*NEG)
def productos(): return jsonify(rows("SELECT * FROM productos WHERE activo=1 AND cuenta_id=? ORDER BY nombre", (g.cid,)))

@app.post("/api/productos")
@auth(*NEG)
def crear_producto():
    d = request.json or {}
    if not d.get("codigo") or not d.get("nombre"): return err("Código y nombre son obligatorios")
    try:
        cur = db().execute("INSERT INTO productos(cuenta_id,codigo,nombre,categoria,costo,precio,stock_min) VALUES(?,?,?,?,?,?,?)",
            (g.cid, d["codigo"].strip().upper(), d["nombre"].strip(), d.get("categoria", ""), num(d.get("costo")), num(d.get("precio")), num(d.get("stock_min"))))
        db().commit()
    except sqlite3.IntegrityError: return err("Ya existe un producto con ese código")
    except ValueError as e: return err(str(e))
    return jsonify(id=cur.lastrowid), 201

@app.delete("/api/productos/<int:pid>")
@auth(*NEG)
def borrar_producto(pid):
    db().execute("UPDATE productos SET activo=0 WHERE id=? AND cuenta_id=?", (pid, g.cid)); db().commit(); return jsonify(ok=True)

# ---------- Contactos (clientes recurrentes, proveedores, particulares, otros) ----------
TIPOS = ("cliente_recurrente", "proveedor", "particular", "otro")
@app.get("/api/clientes")
@auth(*NEG)
def clientes(): return jsonify(rows("SELECT * FROM clientes WHERE cuenta_id=? ORDER BY nombre", (g.cid,)))

@app.post("/api/clientes")
@auth(*NEG)
def crear_cliente():
    d = request.json or {}
    if not d.get("nombre"): return err("El nombre es obligatorio")
    try:
        cur = db().execute("INSERT INTO clientes(cuenta_id,nombre,documento,telefono,tipo,autoriza_datos) VALUES(?,?,?,?,?,?)",
            (g.cid, d["nombre"].strip(), d.get("documento") or None, d.get("telefono", ""), d.get("tipo") if d.get("tipo") in TIPOS else "otro", 1 if d.get("autoriza_datos") else 0))
        db().commit()
    except sqlite3.IntegrityError: return err("Ya existe un contacto con ese documento")
    return jsonify(id=cur.lastrowid), 201

# ---------- Inventario ----------
@app.post("/api/movimientos")
@auth(*NEG)
def movimiento():
    d = request.json or {}
    p = db().execute("SELECT * FROM productos WHERE id=? AND cuenta_id=?", (d.get("producto_id"), g.cid)).fetchone()
    if not p: return err("Producto no encontrado", 404)
    try: cant = num(d.get("cantidad"), None); costo = num(d.get("costo"), p["costo"])
    except ValueError: return err("Cantidad inválida")
    if cant is None: return err("Cantidad inválida")
    hoy = date.today().isoformat(); c = db()
    if d.get("tipo") == "compra":
        if cant <= 0: return err("La cantidad debe ser mayor que 0")
        c.execute("UPDATE productos SET stock=stock+?, costo=? WHERE id=?", (cant, costo, p["id"]))
        c.execute("INSERT INTO movimientos(cuenta_id,fecha,producto_id,tipo,cantidad,nota) VALUES(?,?,?,?,?,?)", (g.cid, hoy, p["id"], "compra", cant, d.get("nota", "")))
        if cant * costo > 0:
            c.execute("INSERT INTO transacciones(cuenta_id,fecha,tipo,concepto,monto,origen) VALUES(?,?,?,?,?,?)", (g.cid, hoy, "egreso", f"Compra: {p['nombre']} x{cant:g}", cant * costo, "compra"))
    elif d.get("tipo") == "ajuste":
        if cant < 0: return err("El conteo no puede ser negativo")
        c.execute("INSERT INTO movimientos(cuenta_id,fecha,producto_id,tipo,cantidad,nota) VALUES(?,?,?,?,?,?)", (g.cid, hoy, p["id"], "ajuste", cant - p["stock"], "Conteo físico"))
        c.execute("UPDATE productos SET stock=? WHERE id=?", (cant, p["id"]))
    else: return err("Tipo de movimiento inválido")
    c.commit(); return jsonify(ok=True)

# ---------- Ventas ----------
@app.post("/api/ventas")
@auth(*NEG)
def crear_venta():
    d = request.json or {}; items = d.get("items") or []
    if not items: return err("Agrega al menos un producto")
    c = db(); hoy = date.today().isoformat(); total = 0; lineas = []
    cli = d.get("cliente_id") or None
    if cli and not c.execute("SELECT 1 FROM clientes WHERE id=? AND cuenta_id=?", (cli, g.cid)).fetchone(): return err("Contacto no válido")
    for it in items:
        p = c.execute("SELECT * FROM productos WHERE id=? AND cuenta_id=?", (it.get("producto_id"), g.cid)).fetchone()
        try: cant = num(it.get("cantidad"))
        except ValueError: return err("Cantidad inválida")
        if not p or cant <= 0: return err("Producto o cantidad inválidos")
        if p["stock"] < cant: return err(f"Stock insuficiente de «{p['nombre']}» (disponible: {p['stock']:g})")
        lineas.append((p, cant)); total += cant * p["precio"]
    ent = "domicilio" if d.get("entrega") == "domicilio" else "mostrador"
    try: fee = max(0.0, num(d.get("domicilio"))) if ent == "domicilio" else 0.0
    except ValueError: return err("Valor de domicilio inválido")
    if ent == "domicilio" and not (d.get("direccion") or "").strip(): return err("Escribe la dirección de entrega")
    pago = d.get("metodo_pago") if d.get("metodo_pago") in ("efectivo", "bre-b", "nequi", "daviplata") else "efectivo"
    total += fee
    cur = c.execute("INSERT INTO ventas(cuenta_id,fecha,cliente_id,total,entrega,domicilio,direccion,metodo_pago) VALUES(?,?,?,?,?,?,?,?)",
                    (g.cid, hoy, cli, total, ent, fee, (d.get("direccion") or "").strip()[:200], pago))
    for p, cant in lineas:
        c.execute("INSERT INTO venta_items(venta_id,producto_id,cantidad,precio) VALUES(?,?,?,?)", (cur.lastrowid, p["id"], cant, p["precio"]))
        c.execute("UPDATE productos SET stock=stock-? WHERE id=?", (cant, p["id"]))
        c.execute("INSERT INTO movimientos(cuenta_id,fecha,producto_id,tipo,cantidad,nota) VALUES(?,?,?,?,?,?)", (g.cid, hoy, p["id"], "venta", -cant, f"Venta #{cur.lastrowid}"))
    c.execute("INSERT INTO transacciones(cuenta_id,fecha,tipo,concepto,monto,origen) VALUES(?,?,?,?,?,?)", (g.cid, hoy, "ingreso", f"Venta #{cur.lastrowid}", total, "venta"))
    c.commit(); return jsonify(id=cur.lastrowid, total=total), 201

@app.get("/api/ventas")
@auth(*NEG)
def ventas():
    return jsonify(rows("""SELECT v.id, v.fecha, v.total, v.entrega, v.metodo_pago, v.domicilio, COALESCE(c.nombre,'Consumidor final') cliente, c.telefono ctel,
      (SELECT COUNT(*) FROM ventas x WHERE x.cuenta_id=v.cuenta_id AND x.id<=v.id) n
      FROM ventas v LEFT JOIN clientes c ON c.id=v.cliente_id WHERE v.cuenta_id=? ORDER BY v.id DESC LIMIT 100""", (g.cid,)))

@app.get("/api/ventas/<int:vid>/factura")
@auth(*NEG)
def factura(vid):
    v = db().execute("SELECT * FROM ventas WHERE id=? AND cuenta_id=?", (vid, g.cid)).fetchone()
    if not v: return err("Venta no encontrada", 404)
    n = db().execute("SELECT COUNT(*) FROM ventas WHERE cuenta_id=? AND id<=?", (g.cid, vid)).fetchone()[0]
    cli = db().execute("SELECT nombre,documento,telefono FROM clientes WHERE id=?", (v["cliente_id"],)).fetchone() if v["cliente_id"] else None
    return jsonify(numero=f"KL-{n:05d}", fecha=v["fecha"], total=v["total"], entrega=v["entrega"], domicilio=v["domicilio"], direccion=v["direccion"], metodo_pago=v["metodo_pago"], cliente=dict(cli) if cli else None,
        emisor=dict(nombre=g.u["nombre"], negocio=g.u["negocio"], nit=g.u["nit"], email=g.u["email"]),
        items=rows("SELECT p.codigo,p.nombre,i.cantidad,i.precio FROM venta_items i JOIN productos p ON p.id=i.producto_id WHERE i.venta_id=?", (vid,)))

# ---------- Contabilidad ----------
@app.get("/api/transacciones")
@auth(*NEG)
def transacciones(): return jsonify(rows("SELECT * FROM transacciones WHERE cuenta_id=? ORDER BY fecha DESC, id DESC LIMIT 200", (g.cid,)))

@app.post("/api/transacciones")
@auth(*NEG)
def crear_transaccion():
    d = request.json or {}
    try: monto = num(d.get("monto"))
    except ValueError: return err("Monto inválido")
    if d.get("tipo") not in ("ingreso", "egreso") or monto <= 0 or not d.get("concepto"): return err("Completa tipo, concepto y un monto mayor que 0")
    db().execute("INSERT INTO transacciones(cuenta_id,fecha,tipo,concepto,monto) VALUES(?,?,?,?,?)", (g.cid, date.today().isoformat(), d["tipo"], d["concepto"].strip(), monto))
    db().commit(); return jsonify(ok=True), 201

# ---------- Cobros con QR ----------
@app.get("/api/cobros")
@auth(*NEG)
def cobros(): return jsonify(rows("SELECT * FROM cobros WHERE cuenta_id=? ORDER BY id DESC LIMIT 100", (g.cid,)))

@app.post("/api/cobros")
@auth(*NEG)
def crear_cobro():
    d = request.json or {}
    try: monto = num(d.get("monto"))
    except ValueError: return err("Monto inválido")
    if monto <= 0 or not (d.get("concepto") or "").strip(): return err("Escribe el concepto y un monto mayor que 0")
    cur = db().execute("INSERT INTO cobros(cuenta_id,fecha,concepto,monto) VALUES(?,?,?,?)", (g.cid, date.today().isoformat(), d["concepto"].strip(), monto))
    db().commit(); return jsonify(id=cur.lastrowid), 201

@app.post("/api/cobros/<int:cid>/pagar")
@auth(*NEG)
def pagar_cobro(cid):
    c = db().execute("SELECT * FROM cobros WHERE id=? AND cuenta_id=? AND estado='pendiente'", (cid, g.cid)).fetchone()
    if not c: return err("Cobro no encontrado", 404)
    db().execute("UPDATE cobros SET estado='pagado' WHERE id=?", (cid,))
    db().execute("INSERT INTO transacciones(cuenta_id,fecha,tipo,concepto,monto,origen) VALUES(?,?,?,?,?,?)", (g.cid, date.today().isoformat(), "ingreso", f"Cobro QR #{cid}: {c['concepto']}", c["monto"], "cobro"))
    db().commit(); return jsonify(ok=True)

# ---------- Caja ----------
def resumen_dia(cid, dia):
    q = lambda sql: db().execute(sql, (cid, dia)).fetchone()[0]
    m = {r["metodo_pago"]: r["t"] for r in db().execute("SELECT metodo_pago, SUM(total) t FROM ventas WHERE cuenta_id=? AND fecha=? GROUP BY metodo_pago", (cid, dia))}
    return dict(fecha=dia, ventas_n=q("SELECT COUNT(*) FROM ventas WHERE cuenta_id=? AND fecha=?"),
        ventas_total=q("SELECT COALESCE(SUM(total),0) FROM ventas WHERE cuenta_id=? AND fecha=?"),
        domicilios=q("SELECT COALESCE(SUM(domicilio),0) FROM ventas WHERE cuenta_id=? AND fecha=?"),
        efectivo=m.get("efectivo", 0), bre_b=m.get("bre-b", 0), nequi=m.get("nequi", 0), daviplata=m.get("daviplata", 0),
        egresos=q("SELECT COALESCE(SUM(monto),0) FROM transacciones WHERE cuenta_id=? AND fecha=? AND tipo='egreso'"))

@app.get("/api/caja")
@auth(*NEG)
def caja():
    r = resumen_dia(g.cid, date.today().isoformat())
    r["cierres"] = rows("SELECT * FROM cierres WHERE cuenta_id=? ORDER BY id DESC LIMIT 30", (g.cid,))
    return jsonify(r)

@app.post("/api/caja/cerrar")
@auth(*NEG)
def cerrar_caja():
    d = request.json or {}
    try: fondo = max(0.0, num(d.get("fondo"))); contado = num(d.get("contado"), None)
    except ValueError: return err("Valores inválidos")
    if contado is None or contado < 0: return err("Escribe el efectivo contado")
    r = resumen_dia(g.cid, date.today().isoformat()); esperado = fondo + r["efectivo"]
    db().execute("INSERT INTO cierres(cuenta_id,fecha,creado,ventas_n,ventas_total,efectivo,bre_b,nequi,daviplata,domicilios,egresos,fondo,esperado,contado,diferencia,nota) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (g.cid, r["fecha"], datetime.now().strftime("%Y-%m-%d %H:%M"), r["ventas_n"], r["ventas_total"], r["efectivo"], r["bre_b"], r["nequi"], r["daviplata"], r["domicilios"], r["egresos"], fondo, esperado, contado, contado - esperado, (d.get("nota") or "").strip()[:300]))
    db().commit(); return jsonify(ok=True, esperado=esperado, diferencia=contado - esperado)

# ---------- Consolidado (Excel) ----------
@app.get("/api/consolidado")
@auth(*NEG)
def consolidado():
    from openpyxl import Workbook
    from openpyxl.styles import Font
    safe = lambda v: "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v
    H = {
     "Productos": ("SELECT codigo,nombre,categoria,costo,precio,stock,stock_min FROM productos WHERE activo=1 AND cuenta_id=?", ["Código", "Nombre", "Categoría", "Costo", "Precio", "Stock", "Stock mínimo"]),
     "Contactos": ("SELECT nombre,documento,telefono,tipo,CASE autoriza_datos WHEN 1 THEN 'Sí' ELSE 'No' END FROM clientes WHERE cuenta_id=?", ["Nombre", "Documento", "Teléfono", "Tipo", "Autoriza datos"]),
     "Ventas": ("SELECT v.id,v.fecha,COALESCE(c.nombre,'Consumidor final'),v.entrega,v.direccion,v.domicilio,v.metodo_pago,v.total FROM ventas v LEFT JOIN clientes c ON c.id=v.cliente_id WHERE v.cuenta_id=? ORDER BY v.id", ["N.º venta", "Fecha", "Cliente", "Entrega", "Dirección", "Domicilio", "Método de pago", "Total"]),
     "Detalle de ventas": ("SELECT i.venta_id,p.codigo,p.nombre,i.cantidad,i.precio,i.cantidad*i.precio FROM venta_items i JOIN productos p ON p.id=i.producto_id JOIN ventas v ON v.id=i.venta_id WHERE v.cuenta_id=? ORDER BY i.venta_id", ["N.º venta", "Código", "Producto", "Cantidad", "Precio", "Subtotal"]),
     "Movimientos": ("SELECT m.fecha,p.codigo,p.nombre,m.tipo,m.cantidad,m.nota FROM movimientos m JOIN productos p ON p.id=m.producto_id WHERE m.cuenta_id=? ORDER BY m.id", ["Fecha", "Código", "Producto", "Tipo", "Cantidad", "Nota"]),
     "Contabilidad": ("SELECT fecha,tipo,concepto,monto,origen FROM transacciones WHERE cuenta_id=? ORDER BY fecha,id", ["Fecha", "Tipo", "Concepto", "Monto", "Origen"]),
     "Cobros QR": ("SELECT fecha,concepto,monto,estado FROM cobros WHERE cuenta_id=? ORDER BY id", ["Fecha", "Concepto", "Monto", "Estado"]),
     "Cierres de caja": ("SELECT fecha,creado,ventas_n,ventas_total,efectivo,bre_b,nequi,daviplata,domicilios,egresos,fondo,esperado,contado,diferencia,nota FROM cierres WHERE cuenta_id=? ORDER BY id", ["Fecha", "Cerrado", "N.º ventas", "Total ventas", "Efectivo", "Bre-B", "Nequi", "Daviplata", "Domicilios", "Egresos", "Fondo", "Esperado", "Contado", "Diferencia", "Nota"])}
    wb = Workbook(); wb.remove(wb.active)
    for nombre, (sql, cab) in H.items():
        ws = wb.create_sheet(nombre); ws.append(cab)
        for cell in ws[1]: cell.font = Font(bold=True)
        for r in db().execute(sql, (g.cid,)): ws.append([safe(x) for x in r])
        for col in ws.columns: ws.column_dimensions[col[0].column_letter].width = min(40, max(10, max(len(str(x.value or "")) for x in col) + 2))
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"consolidado-kontalab-{date.today()}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

# ---------- Tablero ----------
@app.get("/api/dashboard")
@auth(*NEG)
def dashboard():
    mes = date.today().strftime("%Y-%m"); cid = g.cid
    q = lambda t: db().execute("SELECT COALESCE(SUM(monto),0) FROM transacciones WHERE cuenta_id=? AND tipo=? AND fecha LIKE ?", (cid, t, mes + "%")).fetchone()[0]
    ing, egr = q("ingreso"), q("egreso")
    desde = (date.today() - timedelta(days=13)).isoformat()
    cob = lambda e: db().execute("SELECT COALESCE(SUM(monto),0) FROM cobros WHERE cuenta_id=? AND estado=?", (cid, e)).fetchone()[0]
    return jsonify(hoy=date.today().isoformat(), por_cobrar=cob("pendiente"), cobrado=cob("pagado"),
        serie=rows("SELECT fecha, tipo, SUM(monto) m FROM transacciones WHERE cuenta_id=? AND fecha>=? GROUP BY fecha, tipo", (cid, desde)),
        ingresos=ing, egresos=egr, utilidad=ing - egr,
        valor_inventario=db().execute("SELECT COALESCE(SUM(stock*costo),0) FROM productos WHERE activo=1 AND cuenta_id=?", (cid,)).fetchone()[0],
        stock_bajo=rows("SELECT id,codigo,nombre,stock,stock_min FROM productos WHERE activo=1 AND cuenta_id=? AND stock<=stock_min ORDER BY stock", (cid,)),
        sin_autorizacion=db().execute("SELECT COUNT(*) FROM clientes WHERE cuenta_id=? AND autoriza_datos=0", (cid,)).fetchone()[0],
        top=rows("""SELECT p.nombre, SUM(i.cantidad) unidades FROM venta_items i JOIN productos p ON p.id=i.producto_id
                    WHERE p.cuenta_id=? GROUP BY p.id ORDER BY unidades DESC LIMIT 5""", (cid,)))

# ---------- Páginas ----------
@app.get("/")
def home(): return send_from_directory(app.static_folder, "home.html")

@app.get("/favicon.ico")
def favicon(): return send_from_directory(app.static_folder, "favicon.svg", mimetype="image/svg+xml")

@app.get("/restablecer")
def pagina_restablecer(): return send_from_directory(app.static_folder, "reset.html")

@app.get("/app")
def panel():
    if not session.get("uid"): return redirect("/")
    return send_from_directory(app.static_folder, "index.html")

init()
if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)))
