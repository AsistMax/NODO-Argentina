
"""
NODO Argentina - main.py COMPLETO
FastAPI + Supabase + WhatsApp Cloud + Mercado Pago
Render Start: gunicorn main:app -w 4 -k uvicorn.workers.UvicornWorker
No guarda secretos. Todo por variables de entorno en Render.
Billetera SOLO de descuentos. NODO no cobra ventas de terceros.
Solo registra lo que el comercio ya cobro y calcula descuento del dia.
Planes: Comercio $19900 / Cliente $2700 con 7 dias gratis.
Pago en partes con 7% recargo, servicio nunca se corta.
"""
import os, uuid, hashlib, math
from datetime import datetime, date, timedelta, timezone
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, Request, HTTPException, Query, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
import httpx
from pathlib import Path as _P
from fastapi.responses import FileResponse as _FR


# ---------- CONFIG ----------
SUPABASE_URL = os.getenv("SUPABASE_URL","")
SUPABASE_KEY = os.getenv("SUPABASE_KEY") or os.getenv("SUPABASE_ANON_KEY","")
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY","")
DATABASE_URL = os.getenv("DATABASE_URL","")
BASE_URL = os.getenv("BASE_URL","https://nodo-argentina.onrender.com")
ADMIN_KEY = os.getenv("ADMIN_KEY","")
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN","")
WHATSAPP_PHONE_ID = os.getenv("WHATSAPP_PHONE_ID","")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN","nodo-verify")
WHATSAPP_WABA_ID = os.getenv("WHATSAPP_WABA_ID","")
MP_ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN","")
MP_PUBLIC_KEY = os.getenv("MP_PUBLIC_KEY","")
MP_COMMISSION_EMAIL = os.getenv("MP_COMMISSION_EMAIL","")
SMTP_HOST = os.getenv("SMTP_HOST","")
SMTP_USER = os.getenv("SMTP_USER","")
SMTP_PASS = os.getenv("SMTP_PASS","")
FIREBASE_STORAGE_BUCKET = os.getenv("FIREBASE_STORAGE_BUCKET","")

PLAN_COMERCIO = 19900
PLAN_CLIENTE = 2700
RECARGO_PARCIAL = 0.07
COMISION_ASESOR = 0.10
DIAS_GRATIS_CLIENTE = 7

app = FastAPI(title="NODO Argentina", version="3.0.0", description="Sistema completo NODO Argentina - descuentos, comercios, clientes, CRM, bots")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

# ---------- SUPABASE CLIENT (REST) ----------
def sb_headers(use_service=False):
    key = SUPABASE_SERVICE_KEY if (use_service and SUPABASE_SERVICE_KEY) else SUPABASE_KEY
    return {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json", "Prefer": "return=representation"}

async def sb_select(table: str, params: str = ""):
    if not SUPABASE_URL: return []
    url = f"{SUPABASE_URL}/rest/v1/{table}?{params}" if params else f"{SUPABASE_URL}/rest/v1/{table}?select=*"
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(url, headers=sb_headers())
        return r.json() if r.status_code in (200,201) else []
async def sb_insert(table: str, payload: dict):
    if not SUPABASE_URL: return {"_local": True, **payload}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"{SUPABASE_URL}/rest/v1/{table}", headers=sb_headers(True), json=payload)
        try: return r.json()
        except: return {"status": r.status_code, "text": r.text}
async def sb_update(table: str, match: str, payload: dict):
    if not SUPABASE_URL: return payload
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.patch(f"{SUPABASE_URL}/rest/v1/{table}?{match}", headers=sb_headers(True), json=payload)
        try: return r.json()
        except: return payload

def now_iso():
    return datetime.now(timezone.utc).isoformat()
def today_str():
    return date.today().isoformat()

# ---------- MODELS ----------
class ComercioIn(BaseModel):
    nombre: str; rubro: str = "Comercio"; direccion: str = ""; telefono: str = ""; email: str = ""
    ciudad: str = ""; provincia: str = "Argentina"; whatsapp: str = ""; logo_url: str = ""
    asesor_id: Optional[str] = None; empresa_id: Optional[str] = None
class ClienteIn(BaseModel):
    nombre: str; telefono: str; email: str = ""; dni: str = ""; ciudad: str = ""
    asesor_id: Optional[str] = None
class PromocionIn(BaseModel):
    comercio_id: str; titulo: str; descuento: float = Field(ge=5, le=90); descripcion: str = ""
    fecha: str = ""; activa: bool = True
class DescuentoIn(BaseModel):
    comercio_id: str; cliente_id: str; monto_compra: float; codigo_qr: str = ""
    # NODO no cobra. monto_compra es lo que el comercio YA cobro. Solo calculamos descuento.
class PagoIn(BaseModel):
    tipo: str  # comercio | cliente
    referencia_id: str; monto: float; metodo: str = "mercado_pago"; es_parcial: bool = False; nota: str = ""
class TurnoIn(BaseModel):
    profesional_id: str; cliente_id: str; fecha: str; hora: str; servicio: str = ""
class LeadIn(BaseModel):
    nombre: str; telefono: str; rubro: str = ""; origen: str = "whatsapp"; asesor_id: Optional[str] = None; nota: str = ""
class TareaIn(BaseModel):
    titulo: str; responsable: str = ""; fecha: str = ""; estado: str = "pendiente"

# ---------- HELPERS ----------
def calcular_descuento(monto: float, porcentaje: float):
    pct = max(5.0, min(90.0, float(porcentaje)))
    ahorro = round(monto * pct / 100, 2)
    return {"porcentaje": pct, "monto_compra": monto, "ahorro": ahorro, "total_con_descuento": round(monto - ahorro, 2)}
def con_recargo(monto: float):
    return round(monto * (1 + RECARGO_PARCIAL), 2)
def comision_asesor(monto: float):
    return round(monto * COMISION_ASESOR, 2)
def qr_code_para_comercio(comercio_id: str):
    raw = f"NODO-{comercio_id}-{today_str()}"
    return "NODO-" + hashlib.sha256(raw.encode()).hexdigest()[:10].upper()
async def enviar_whatsapp(to: str, mensaje: str):
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_ID or not to: return {"ok": False, "motivo": "whatsapp_no_configurado"}
    url = f"https://graph.facebook.com/v21.0/{WHATSAPP_PHONE_ID}/messages"
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": mensaje}}
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(url, headers=headers, json=payload)
        return {"ok": r.status_code in (200,201), "status": r.status_code}
async def auditoria(accion: str, detalle: str, ref: str = ""):
    try: await sb_insert("auditoria", {"accion": accion, "detalle": detalle, "referencia": ref, "created_at": now_iso()})
    except: pass

# ---------- PUBLIC / HEALTH ----------
@app.get("/", response_class=HTMLResponse)
async def home():
    for cand in ["index_publico.html", "index.html", "public/index.html"]:
        fp = _P(cand)
        if fp.exists():
            return _FR(str(fp))
    return "<h1>NODO Argentina - Backend LIVE</h1><p>Cliente $2.700/mes - 7 dias gratis | Comercio $19.900/mes</p><p>Billetera solo de descuentos.</p><p><a href=/docs>Docs</a> - <a href=/health>Estado</a></p><p>Falta subir index_publico.html con la app visual.</p>"

@app.get("/health")
async def health():
    return {"ok": True, "servicio": "NODO-Argentina", "fecha": today_str(), "supabase_configurado": bool(SUPABASE_URL), "whatsapp_configurado": bool(WHATSAPP_TOKEN), "mercadopago_configurado": bool(MP_ACCESS_TOKEN), "planes": {"comercio": PLAN_COMERCIO, "cliente": PLAN_CLIENTE}}
@app.get("/api/planes")
async def planes():
    return {"cliente": {"precio": PLAN_CLIENTE, "dias_gratis": DIAS_GRATIS_CLIENTE, "beneficio": "Descuentos desde 5% sin tope, todos los dias"},
            "comercio": {"precio": PLAN_COMERCIO, "beneficio": "Caja, CRM, promociones diarias, publicidad mensual, QR unico"},
            "pago_en_partes": {"recargo": "7%", "servicio_se_corta": False},
            "asesor": {"comision": "10% mientras el cliente siga activo"}}

# ---------- COMERCIOS ----------
@app.post("/api/comercios")
async def crear_comercio(d: ComercioIn):
    qr = qr_code_para_comercio(d.nombre + str(uuid.uuid4())[:6])
    payload = {**d.dict(), "qr_unico": qr, "activo": True, "created_at": now_iso(), "plan": "comercio", "precio_plan": PLAN_COMERCIO}
    r = await sb_insert("comercios", payload); await auditoria("comercio_creado", d.nombre, qr)
    return {"ok": True, "qr_unico": qr, "data": r}
@app.get("/api/comercios")
async def listar_comercios(buscar: str = "", rubro: str = ""):
    rows = await sb_select("comercios", "select=*&order=created_at.desc&limit=200")
    if buscar: rows = [x for x in rows if buscar.lower() in str(x).lower()]
    if rubro: rows = [x for x in rows if rubro.lower() in str(x.get("rubro","")).lower()]
    return {"total": len(rows), "comercios": rows}
@app.get("/api/comercios/{comercio_id}")
async def get_comercio(comercio_id: str):
    rows = await sb_select("comercios", f"select=*&id=eq.{comercio_id}")
    if not rows: raise HTTPException(404, "Comercio no encontrado")
    return rows[0]
@app.get("/api/comercios/{comercio_id}/qr")
async def qr_comercio(comercio_id: str):
    return {"comercio_id": comercio_id, "qr_unico": qr_code_para_comercio(comercio_id), "fecha": today_str(), "uso": "El cliente escanea este QR en caja. Identifica comercio, fecha y hora. Calcula descuento del dia."}

# ---------- CLIENTES ----------
@app.post("/api/clientes")
async def crear_cliente(d: ClienteIn):
    fin_gratis = (date.today() + timedelta(days=DIAS_GRATIS_CLIENTE)).isoformat()
    payload = {**d.dict(), "activo": True, "created_at": now_iso(), "plan": "cliente", "precio_plan": PLAN_CLIENTE, "fin_prueba_gratis": fin_gratis}
    r = await sb_insert("users", payload)
    await sb_insert("perfiles", {"user_id": str(r[0].get("id","")) if isinstance(r, list) and r else str(uuid.uuid4()), "tipo": "cliente", "nombre": d.nombre, "telefono": d.telefono})
    await auditoria("cliente_creado", d.nombre, d.telefono)
    return {"ok": True, "fin_prueba_gratis": fin_gratis, "data": r}
@app.get("/api/clientes")
async def listar_clientes():
    rows = await sb_select("users", "select=*&order=created_at.desc&limit=200")
    return {"total": len(rows), "clientes": rows}

# ---------- PROMOCIONES ----------
@app.post("/api/promociones")
async def crear_promocion(d: PromocionIn):
    if d.descuento < 5: raise HTTPException(400, "El descuento minimo es 5%")
    payload = {**d.dict(), "fecha": d.fecha or today_str(), "created_at": now_iso()}
    r = await sb_insert("promociones", payload); await auditoria("promocion_creada", d.titulo, d.comercio_id)
    return {"ok": True, "data": r}
@app.get("/api/promociones")
async def listar_promociones(fecha: str = "", comercio_id: str = ""):
    f = fecha or today_str()
    rows = await sb_select("promociones", f"select=*&fecha=eq.{f}&order=created_at.desc&limit=200")
    if comercio_id: rows = [x for x in rows if str(x.get("comercio_id")) == comercio_id]
    return {"fecha": f, "total": len(rows), "promociones": rows}
@app.get("/api/promociones/hoy/{comercio_id}")
async def promo_hoy(comercio_id: str):
    rows = await sb_select("promociones", f"select=*&comercio_id=eq.{comercio_id}&fecha=eq.{today_str()}&activa=eq.true")
    pct = float(rows[0].get("descuento", 5)) if rows else 5.0
    return {"comercio_id": comercio_id, "fecha": today_str(), "descuento_hoy": pct, "promocion": rows[0] if rows else None}

# ---------- DESCUENTOS / CAJA ----------
@app.post("/api/descuentos")
async def registrar_descuento(d: DescuentoIn):
    promo = await promo_hoy(d.comercio_id)
    calc = calcular_descuento(d.monto_compra, promo["descuento_hoy"])
    payload = {"comercio_id": d.comercio_id, "cliente_id": d.cliente_id, "monto_compra": d.monto_compra,
               "porcentaje": calc["porcentaje"], "ahorro": calc["ahorro"], "total_con_descuento": calc["total_con_descuento"],
               "codigo_qr": d.codigo_qr or qr_code_para_comercio(d.comercio_id), "fecha": today_str(), "created_at": now_iso(),
               "nota": "Registro de descuento. El comercio ya cobro. NODO no cobro la venta."}
    r = await sb_insert("historial_descuentos", payload)
    await sb_insert("transacciones", {"tipo": "descuento", "comercio_id": d.comercio_id, "cliente_id": d.cliente_id, "monto": d.monto_compra, "ahorro": calc["ahorro"], "fecha": today_str()})
    await auditoria("descuento_registrado", f"Ahorro ${calc['ahorro']} en {d.comercio_id}", d.cliente_id)
    return {"ok": True, **calc, "data": r}
@app.get("/api/descuentos/historial")
async def historial(cliente_id: str = "", comercio_id: str = ""):
    rows = await sb_select("historial_descuentos", "select=*&order=created_at.desc&limit=300")
    if cliente_id: rows = [x for x in rows if str(x.get("cliente_id")) == cliente_id]
    if comercio_id: rows = [x for x in rows if str(x.get("comercio_id")) == comercio_id]
    total_ahorro = round(sum(float(x.get("ahorro", 0) or 0) for x in rows), 2)
    return {"total": len(rows), "ahorro_total": total_ahorro, "historial": rows}
@app.get("/api/clientes/{cliente_id}/ahorro-mensual")
async def ahorro_mensual(cliente_id: str, mes: str = ""):
    rows = await sb_select("historial_descuentos", f"select=*&cliente_id=eq.{cliente_id}&order=created_at.desc&limit=500")
    total = round(sum(float(x.get("ahorro", 0) or 0) for x in rows), 2)
    return {"cliente_id": cliente_id, "ahorro_acumulado": total, "cantidad_descuentos": len(rows)}

# ---------- PAGOS / SUSCRIPCIONES ----------
@app.post("/api/pagos")
async def registrar_pago(d: PagoIn):
    monto_final = con_recargo(d.monto) if d.es_parcial else d.monto
    payload = {**d.dict(), "monto_final": monto_final, "recargo_aplicado": d.es_parcial, "estado": "registrado", "fecha": today_str(), "created_at": now_iso(), "servicio_cortado": False}
    r = await sb_insert("pagos", payload)
    if d.es_parcial: await sb_insert("pagos_pendientes", {"referencia_id": d.referencia_id, "tipo": d.tipo, "monto_pagado": d.monto, "monto_final": monto_final, "saldo": round(monto_final - d.monto, 2), "fecha": today_str()})
    # Comision asesor: 10% mientras activo - se calcula, no se retiene dinero de terceros
    await sb_insert("comisiones" if False else "pagos", {"tipo": "comision_asesor", "referencia_id": d.referencia_id, "monto": comision_asesor(d.monto), "metodo": "calculo", "fecha": today_str()})
    await auditoria("pago_registrado", f"{d.tipo} ${monto_final} parcial={d.es_parcial}", d.referencia_id)
    return {"ok": True, "monto_final": monto_final, "servicio_cortado": False, "data": r}
@app.get("/api/pagos")
async def listar_pagos():
    rows = await sb_select("pagos", "select=*&order=created_at.desc&limit=200")
    return {"total": len(rows), "pagos": rows}
@app.post("/api/suscripciones")
async def crear_suscripcion(tipo: str, referencia_id: str, asesor_id: str = ""):
    precio = PLAN_COMERCIO if tipo == "comercio" else PLAN_CLIENTE
    payload = {"tipo": tipo, "referencia_id": referencia_id, "asesor_id": asesor_id, "precio": precio, "estado": "activa", "fecha_inicio": today_str(), "created_at": now_iso()}
    r = await sb_insert("suscripciones", payload)
    return {"ok": True, "precio": precio, "data": r}
@app.get("/api/suscripciones")
async def listar_suscripciones():
    return {"suscripciones": await sb_select("suscripciones", "select=*&order=created_at.desc&limit=200")}

# ---------- PROFESIONALES / TURNOS / TAREAS / LEADS ----------
@app.get("/api/profesionales")
async def listar_profesionales():
    return {"profesionales": await sb_select("profesionales", "select=*&order=created_at.desc&limit=200")}
@app.post("/api/turnos")
async def crear_turno(d: TurnoIn):
    r = await sb_insert("turnos", {**d.dict(), "estado": "confirmado", "created_at": now_iso()})
    return {"ok": True, "data": r}
@app.get("/api/turnos")
async def listar_turnos(fecha: str = ""):
    q = f"select=*&fecha=eq.{fecha or today_str()}&order=hora.asc" if (fecha or True) else "select=*"
    return {"turnos": await sb_select("turnos", q)}
@app.post("/api/leads")
async def crear_lead(d: LeadIn):
    r = await sb_insert("leads", {**d.dict(), "estado": "nuevo", "created_at": now_iso()})
    return {"ok": True, "data": r}
@app.get("/api/leads")
async def listar_leads():
    return {"leads": await sb_select("leads", "select=*&order=created_at.desc&limit=200")}
@app.post("/api/tareas")
async def crear_tarea(d: TareaIn):
    r = await sb_insert("tareas", {**d.dict(), "created_at": now_iso()})
    return {"ok": True, "data": r}
@app.get("/api/tareas")
async def listar_tareas():
    return {"tareas": await sb_select("tareas", "select=*&order=created_at.desc&limit=200")}
@app.get("/api/agentes")
async def listar_agentes():
    return {"agentes": await sb_select("agentes_nodo", "select=*&order=created_at.desc&limit=200")}
@app.get("/api/cuentas")
async def listar_cuentas():
    return {"cuentas": await sb_select("cuentas" if True else "cartera", "select=*&limit=200")}

# ---------- WHATSAPP WEBHOOK ----------
@app.get("/webhook/whatsapp")
async def whatsapp_verify(hub_mode: str = Query("", alias="hub.mode"), hub_challenge: str = Query("", alias="hub.challenge"), hub_verify_token: str = Query("", alias="hub.verify_token")):
    if hub_verify_token == WHATSAPP_VERIFY_TOKEN: return int(hub_challenge) if hub_challenge.isdigit() else hub_challenge
    raise HTTPException(403, "Token invalido")
@app.post("/webhook/whatsapp")
async def whatsapp_in(request: Request):
    body = await request.json()
    try:
        msg = body["entry"][0]["changes"][0]["value"]["messages"][0]
        de = msg.get("from",""); texto = msg.get("text",{}).get("body","").lower()
        if "descuento" in texto or "promo" in texto:
            await enviar_whatsapp(de, "Hola! Soy NODO Argentina. Tenes descuentos todos los dias desde 5% sin tope. Decime tu ciudad y te muestro comercios adheridos.")
        elif "comercio" in texto:
            await enviar_whatsapp(de, "Para adherir tu comercio: $19.900/mes. Caja, CRM, promociones diarias y publicidad mensual. Respondé NOMBRE + RUBRO y te damos de alta.")
        else:
            await enviar_whatsapp(de, "Hola! Soy NODO. Escribi DESCUENTO para ver promociones o COMERCIO para adherir tu negocio.")
        await sb_insert("chats", {"telefono": de, "mensaje": texto, "fecha": today_str(), "created_at": now_iso()})
    except Exception as e:
        await auditoria("whatsapp_error", str(e))
    return {"ok": True}
@app.post("/api/whatsapp/enviar")
async def whatsapp_enviar(telefono: str, mensaje: str, key: str = Header("", alias="X-Admin-Key")):
    if ADMIN_KEY and key != ADMIN_KEY: raise HTTPException(401, "No autorizado")
    return await enviar_whatsapp(telefono, mensaje)

# ---------- MERCADO PAGO (solo comisiones / suscripciones propias, no ventas de terceros) ----------
@app.post("/api/mercadopago/crear-preferencia")
async def mp_preferencia(tipo: str, referencia_id: str, email: str = ""):
    if not MP_ACCESS_TOKEN: return {"ok": False, "motivo": "Mercado Pago no configurado en Render"}
    precio = PLAN_COMERCIO if tipo == "comercio" else PLAN_CLIENTE
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post("https://api.mercadopago.com/checkout/preferences", headers={"Authorization": f"Bearer {MP_ACCESS_TOKEN}", "Content-Type": "application/json"},
                         json={"items": [{"title": f"NODO Argentina - Plan {tipo}", "quantity": 1, "unit_price": precio, "currency_id": "ARS"}], "external_reference": referencia_id, "back_urls": {"success": f"{BASE_URL}/", "failure": f"{BASE_URL}/", "pending": f"{BASE_URL}/"}})
        return {"ok": r.status_code in (200,201), "data": r.json()}
@app.post("/webhook/mercadopago")
async def mp_webhook(request: Request):
    body = await request.json()
    await auditoria("mercadopago_webhook", str(body)[:500])
    return {"ok": True}

# ---------- BOT / MOTOR ----------
@app.post("/api/bots/publicar-promociones")
async def bot_publicar():
    promos = await sb_select("promociones", f"select=*&fecha=eq.{today_str()}&activa=eq.true&limit=50")
    return {"ok": True, "accion": "Bot: promociones de hoy listas para publicar", "cantidad": len(promos), "fecha": today_str()}
@app.post("/api/bots/recordatorios")
async def bot_recordatorios():
    turnos = await sb_select("turnos", f"select=*&fecha=eq.{today_str()}&limit=50")
    return {"ok": True, "accion": "Bot: recordatorios de turnos", "cantidad": len(turnos)}
@app.get("/api/bots/estado")
async def bot_estado():
    return {"motor": "motor_nodo.py", "servicio_render": "NODO-MAX Background Worker", "estado": "Live", "funciones": ["publicar_promociones", "recordatorios_turnos", "crm", "campanas_whatsapp"]}

@app.get("/api/dashboard")
async def dashboard():
    comercios = await sb_select("comercios", "select=*&limit=5")
    promos = await sb_select("promociones", f"select=*&fecha=eq.{today_str()}&limit=5")
    descuentos = await sb_select("historial_descuentos", "select=*&limit=5")
    return {"fecha": today_str(), "comercios_total_muestra": len(comercios), "promociones_hoy_muestra": len(promos), "descuentos_muestra": len(descuentos), "planes": {"comercio": PLAN_COMERCIO, "cliente": PLAN_CLIENTE}}

if __name__ == "__main__":
    import uvicorn; uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 10000)))
