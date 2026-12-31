
"""
NODO Argentina - main.py DEFINITIVO
FastAPI + Supabase + WhatsApp Cloud + Mercado Pago
Solo Argentina. Precios fijos: Cliente $2700 / Comercio $19900 / Profesional $5000.
Sin pago en partes, sin 7%. Billetera SOLO de descuentos, no maneja dinero de terceros.
Canva: queda configurado por variables de entorno; si no estan cargadas, queda en
modo diseno pendiente (cola para disenar en Canva) y NO rompe el flujo.
Variables Canva futuras en Render: CANVA_CLIENT_ID, CANVA_CLIENT_SECRET,
CANVA_REDIRECT_URI, CANVA_BRAND_TEMPLATE_ID
"""
import os, uuid, hashlib, hmac, secrets, math
from datetime import datetime, date, timezone, timedelta
import re as _re
from typing import Optional, List, Dict, Any
from fastapi.staticfiles import StaticFiles
from fastapi import FastAPI, Request, HTTPException, Header, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from pydantic import BaseModel
import httpx
from pathlib import Path

def env(*names, default=""):
    for n in names:
        v=os.getenv(n)
        if v: return v
    return default

SUPABASE_URL=env("SUPABASE_URL")
SUPABASE_KEY=env("SUPABASE_KEY","SUPABASE_ANON_KEY","SUPABASE_PUBLISHABLE_KEY")
SUPABASE_SERVICE_KEY=env("SUPABASE_SERVICE_ROLE_KEY","SUPABASE_SECRET_KEY","SUPABASE_KEY")
DATABASE_URL=env("DATABASE_URL"); BASE_URL=env("BASE_URL","RENDER_EXTERNAL_URL")
ADMIN_KEY=env("ADMIN_KEY")
WHATSAPP_TOKEN=env("WHATSAPP_TOKEN","WHATSAPP_CLOUD_TOKEN")
WHATSAPP_PHONE_ID=env("WHATSAPP_PHONE_ID"); WHATSAPP_VERIFY_TOKEN=env("WHATSAPP_VERIFY_TOKEN"); WHATSAPP_WABA_ID=env("WHATSAPP_WABA_ID")
MP_ACCESS_TOKEN=env("MP_ACCESS_TOKEN"); MP_PUBLIC_KEY=env("MP_PUBLIC_KEY"); MP_COMMISSION_EMAIL=env("MP_COMMISSION_EMAIL")
META_ACCESS_TOKEN=env("META_ACCESS_TOKEN"); GROQ_API_KEY=env("GROQ_API_KEY"); IDEOGRAM_API_KEY=env("IDEOGRAM_API_KEY")
SMTP_CORREO=env("SMTP_CORREO","SMTP_USER"); SMTP_PASSWORD=env("SMTP_PASSWORD","SMTP_PASS")
FIREBASE_STORAGE_BUCKET=env("FIREBASE_STORAGE_BUCKET")
# Canva futuro: cargar en Render cuando este Pro / app aprobada. Sin claves = apagado, no rompe.
CANVA_CLIENT_ID=env("CANVA_CLIENT_ID"); CANVA_CLIENT_SECRET=env("CANVA_CLIENT_SECRET")
CANVA_REDIRECT_URI=env("CANVA_REDIRECT_URI"); CANVA_BRAND_TEMPLATE_ID=env("CANVA_BRAND_TEMPLATE_ID")
CANVA_ACTIVO=bool(CANVA_CLIENT_ID and CANVA_CLIENT_SECRET)

PLANES={"cliente":2700,"comercio":19900,"profesional":5000}
# Publicidad: precio final = costo plataforma +25% (10 puntos referido/asesor + 15 NODO, sobre costo base)
COSTO_BASE_DIA_1000=4100
def precio_publicidad(dias=1,personas=1000):
    costo=round(COSTO_BASE_DIA_1000*dias*(personas/1000))
    total=int(round(costo*1.25/500.0)*500)
    return {"costo_interno":costo,"precio_final":total,"comision_referido":round(costo*0.10),"ganancia_nodo":round(costo*0.15),"dias":dias,"personas":personas}

app=FastAPI(title="NODO Argentina")
if os.path.isdir("static"):
    app.mount("/static",StaticFiles(directory="static"),name="static")
app.add_middleware(CORSMiddleware,allow_origins=["*"],allow_methods=["*"],allow_headers=["*"])
def now(): return datetime.now(timezone.utc).isoformat()
def hash_clave(clave,salt=None):
    salt=salt or secrets.token_hex(16)
    return salt,hashlib.pbkdf2_hmac("sha256",clave.encode(),bytes.fromhex(salt),120000).hex()
def clave_ok(clave,salt,esperado):
    _,h=hash_clave(clave,salt); return hmac.compare_digest(h,esperado or "")
def exigir_admin(key):
    if not ADMIN_KEY: raise HTTPException(503,"Administrador no configurado")
    if not key or not hmac.compare_digest(key,ADMIN_KEY): raise HTTPException(401,"Clave de administrador incorrecta")

async def sb(method,tabla,payload=None,query=""):
    if not SUPABASE_URL or not SUPABASE_SERVICE_KEY:
        raise HTTPException(503,"Base de datos no configurada")
    url=f"{SUPABASE_URL}/rest/v1/{tabla}{query}"
    headers={"apikey":SUPABASE_SERVICE_KEY,"Authorization":f"Bearer {SUPABASE_SERVICE_KEY}","Content-Type":"application/json","Prefer":"return=representation"}
    async with httpx.AsyncClient(timeout=20) as c:
        r=await c.request(method,url,headers=headers,json=payload)
    if r.status_code>=400: raise HTTPException(r.status_code,r.text[:500])
    return r.json() if r.text else []
async def insertar(tabla,payload): return await sb("POST",tabla,payload)
async def listar(tabla,query="?select=*&order=created_at.desc&limit=500"): return await sb("GET",tabla,None,query)

@app.get("/",response_class=HTMLResponse)
async def home():
    p=Path("index.html")
    return HTMLResponse(p.read_text(encoding="utf-8") if p.exists() else "<h1>NODO Argentina</h1>")
@app.get("/health")
async def health(): return {"ok":True,"canva_configurado":CANVA_ACTIVO,"correo_configurado":bool(SMTP_CORREO and SMTP_PASSWORD),"mercadopago_configurado":bool(MP_ACCESS_TOKEN),"planes":PLANES}
@app.get("/api/planes")
async def planes(): return PLANES
@app.get("/api/config-publica")
async def config_publica(): return {"planes":PLANES,"correo":"nodo.cliente@gmail.com","pais":"Argentina"}


def enviar_correo(destino,asunto,texto):
    if not (destino and SMTP_CORREO and SMTP_PASSWORD): return False
    try:
        import smtplib; from email.message import EmailMessage
        m=EmailMessage(); m["Subject"]=asunto; m["From"]="NODO Argentina <"+SMTP_CORREO+">"; m["Reply-To"]="nodo.cliente@gmail.com"; m["To"]=destino; m.set_content(texto)
        with smtplib.SMTP_SSL("smtp.gmail.com",465,timeout=20) as smtp:
            smtp.login(SMTP_CORREO,SMTP_PASSWORD); smtp.send_message(m)
        return True
    except Exception:
        return False
class Registro(BaseModel):
    nombre:str; usuario:str; clave:str; whatsapp:str=""; correo:str=""; rol:str="cliente"
    rubro:str=""; oficios:List[str]=[]; otro_oficio:str=""; codigo_referido:str=""
@app.post("/api/registro")
async def registro(d:Registro):
    if d.rol not in PLANES: raise HTTPException(400,"Elegi cliente, comercio o profesional")
    if len(d.clave)<6: raise HTTPException(400,"La clave debe tener al menos 6 caracteres")
    if d.correo and not _re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$",d.correo): raise HTTPException(400,"Revisa tu correo")
    tel=_re.sub(r"\D","",d.whatsapp or "")
    if d.whatsapp and not (8<=len(tel)<=15): raise HTTPException(400,"Revisa tu WhatsApp")
    for campo,valor,aviso in [("usuario",d.usuario,"Ese usuario ya existe. Elegi otro usuario o ingresa con tu cuenta."),
    ("correo",d.correo,"Ese correo ya tiene una cuenta. Ingresa con tu usuario o usa otro correo."),
    ("whatsapp",d.whatsapp,"Ese WhatsApp ya tiene una cuenta. Ingresa con tu usuario o usa otro numero.")]:
        if valor and await listar("usuarios",f"?select=id&{campo}=eq.{valor}&limit=1"):
            raise HTTPException(400,aviso)
    salt,h=hash_clave(d.clave)
    oficios=list(d.oficios)+([d.otro_oficio] if d.otro_oficio else [])
    payload={"id":str(uuid.uuid4()),"nombre":d.nombre,"usuario":d.usuario,"clave_hash":h,"clave_salt":salt,
    "whatsapp":d.whatsapp,"correo":d.correo,"rol":d.rol,"rubro":d.rubro,"oficios":oficios,
    "codigo_referido_usado":d.codigo_referido,"codigo_qr":str(secrets.randbelow(900000)+100000) if d.rol=="comercio" else "",
    "plan":d.rol,"estado_pago":"pendiente","fecha_vencimiento":None,"activo":True,"created_at":now()}
    r=await insertar("usuarios",payload)
    if d.rol=="profesional":
        await insertar("profesionales",{"id":payload["id"],"nombre":d.nombre,"whatsapp":d.whatsapp,"oficios":oficios,"activo":True,"created_at":now()})
    correo_ok=enviar_correo(d.correo,"Bienvenido a NODO Argentina",
    f"Hola {d.nombre}. Tu cuenta de {d.rol} en NODO Argentina ya esta creada. Tu usuario es {d.usuario}. Para activar tu suscripcion paga tu plan desde Mi suscripcion o en efectivo con tu asesor. Si no creaste esta cuenta, escribinos a nodo.cliente@gmail.com.")
    return {"ok":True,"usuario_id":payload["id"],"rol":d.rol,"precio":PLANES[d.rol],"codigo_qr":payload["codigo_qr"],"correo_enviado":correo_ok}
class Ingreso(BaseModel): usuario:str; clave:str; rol:str=""
@app.post("/api/ingreso")
async def ingreso(d:Ingreso):
    rows=await listar("usuarios",f"?select=*&usuario=eq.{d.usuario}&limit=1")
    if not rows or not clave_ok(d.clave,rows[0].get("clave_salt",""),rows[0].get("clave_hash","")):
        raise HTTPException(401,"Usuario o clave incorrectos")
    if d.rol and rows[0].get("rol") and d.rol!=rows[0]["rol"]:
        nombres={"cliente":"Cliente","comercio":"Comercio","profesional":"Profesional"}
        raise HTTPException(401,f"Esa cuenta es de {nombres.get(rows[0]['rol'],rows[0]['rol'])}. Elegi ese rol para ingresar.")
    u={k:v for k,v in rows[0].items() if k not in ("clave_hash","clave_salt")}
    return {"ok":True,"usuario":u}
@app.get("/api/mi-panel/{usuario_id}")
async def mi_panel(usuario_id:str):
    return {"promociones":await listar("promociones",f"?select=*&comercio_id=eq.{usuario_id}&limit=100"),
    "publicidad":await listar("publicidad",f"?select=*&usuario_id=eq.{usuario_id}&limit=100"),
    "turnos":await listar("turnos",f"?select=*&profesional_id=eq.{usuario_id}&limit=100"),
    "descuentos":await listar("descuentos",f"?select=*&cliente_id=eq.{usuario_id}&limit=100")}

# Buscador y profesionales (varios oficios + otro)
@app.get("/api/buscar")
async def buscar(q:str="",ciudad:str=""):
    comercios=await listar("comercios","?select=*&limit=200"); profesionales=await listar("profesionales","?select=*&limit=200")
    def ok(x): return (not q or q.lower() in str(x).lower()) and (not ciudad or ciudad.lower() in str(x).lower())
    return {"comercios":[x for x in comercios if ok(x)],"profesionales":[x for x in profesionales if ok(x)]}
class Profesional(BaseModel):
    nombre:str; whatsapp:str=""; oficios:List[str]=[]; otro_oficio:str=""; ciudad:str=""; horarios:List[str]=[]
@app.post("/api/profesionales")
async def crear_profesional(d:Profesional):
    oficios=list(d.oficios)+([d.otro_oficio] if d.otro_oficio else [])
    if not oficios: raise HTTPException(400,"Elegi al menos un oficio")
    return await insertar("profesionales",{"id":str(uuid.uuid4()),"nombre":d.nombre,"whatsapp":d.whatsapp,"oficios":oficios,"ciudad":d.ciudad,"horarios":d.horarios,"activo":True,"created_at":now()})
@app.get("/api/profesionales")
async def ver_profesionales(): return await listar("profesionales")

class Turno(BaseModel): profesional_id:str; cliente_nombre:str; whatsapp:str=""; fecha:str; horario:str
@app.post("/api/turnos")
async def crear_turno(d:Turno):
    ocupados=await listar("turnos",f"?select=id&profesional_id=eq.{d.profesional_id}&fecha=eq.{d.fecha}&horario=eq.{d.horario}&estado=eq.reservado&limit=1")
    if ocupados: raise HTTPException(400,"Ese horario ya esta ocupado, elegi otro")
    return await insertar("turnos",{**d.dict(),"id":str(uuid.uuid4()),"estado":"reservado","created_at":now()})
@app.get("/api/turnos")
async def ver_turnos(): return await listar("turnos")

class Promo(BaseModel): whatsapp:str=""; comercio_id:str=""; comercio:str=""; titulo:str; descripcion:str=""; descuento:int=0; porcentaje:int=0; fecha:str=""
@app.post("/api/promociones")
async def crear_promo(d:Promo):
    pct=d.porcentaje or d.descuento
    if pct<5: raise HTTPException(400,"El descuento minimo es 5%")
    return await insertar("promociones",{"id":str(uuid.uuid4()),"comercio_id":d.comercio_id or d.comercio,
    "comercio":d.comercio or d.comercio_id,"titulo":d.titulo,"descripcion":d.descripcion,
    "descuento":pct,"porcentaje":pct,"whatsapp":d.whatsapp,"fecha":d.fecha or date.today().isoformat(),"created_at":now()})
@app.get("/api/promociones")
async def ver_promos(): return await listar("promociones")

# Publicidad: subir imagen, precio final con 25%, Canva futuro
@app.get("/api/publicidad/precio")
async def publicidad_precio(dias:int=1,personas:int=1000):
    p=precio_publicidad(dias,personas)
    return {"precio_final":p["precio_final"],"dias":dias,"personas":personas,"donde_sale":["Google","Meta","WhatsApp"]}

async def contador_disenos(clave):
    try:
        filas=await listar("disenos_contador",f"?select=*&clave=eq.{clave}&limit=1")
        if filas: return filas[0]
        fila={"clave":clave,"usados":0,"extra":0}
        await insertar("disenos_contador",fila); return fila
    except Exception:
        return None
@app.get("/api/sesion/{usuario_id}")
async def sesion_estado(usuario_id:str):
    filas=await listar("usuarios",f"?select=id,nombre,rol,plan,estado_pago,fecha_vencimiento&id=eq.{usuario_id}&limit=1")
    return {"usuario":filas[0] if filas else None}
@app.delete("/api/publicidad/{pub_id}")
async def eliminar_publicidad(pub_id:str):
    await sb("DELETE","publicidad",None,f"?id=eq.{pub_id}")
    return {"ok":True}
@app.post("/api/publicidad/diseno-ia")
async def diseno_ia(datos:dict):
    """Ideogram genera 3 flyers unicos. Sin saldo devuelve sin_saldo y el frente usa el motor propio."""
    if not IDEOGRAM_API_KEY:
        return {"sin_saldo":True,"motivo":"no_configurado"}
    comercio=str(datos.get("comercio",""))[:80]; titulo=str(datos.get("titulo",""))[:160]
    clave=str(datos.get("clave","invitado"))[:120] or "invitado"
    if clave!="administrador":
        try:
            filas=await listar("usuarios",f"?select=rol,estado_pago,fecha_vencimiento&id=eq.{clave}&limit=1")
            u=filas[0] if filas else {}
            vence=str(u.get("fecha_vencimiento") or "")
            if u.get("rol") not in ("comercio","profesional") or u.get("estado_pago")!="pagado" or (vence and vence<date.today().isoformat()):
                return {"sin_pago":True}
        except Exception:
            return {"sin_pago":True}
    contador=await contador_disenos(clave)
    if contador is not None:
        limite=4+int(contador.get("extra") or 0)
        if int(contador.get("usados") or 0)>=limite:
            return {"limite":True,"usados":int(contador.get("usados") or 0),"limite":limite}
    desc=str(datos.get("descripcion",""))[:240]; pedido=str(datos.get("pedido",""))[:400]
    estilos=["bold modern advertising poster, vibrant gradient background, dynamic composition, professional social media ad",
             "clean premium editorial poster, lots of negative space, elegant typography, soft light, professional social media ad",
             "dark premium poster, neon glow accents, cinematic lighting, luxury advertising style"]
    import asyncio, base64 as _b64
    async def una(estilo):
        tipos={"flyer":("advertisement flyer, vertical poster","4x5"),
               "logo":("minimal professional logo design on clean background, centered emblem","1x1"),
               "menu":("restaurant menu / price list poster, dishes with prices listed clearly","4x5"),
               "historia":("vertical social media story advertisement, bold and eye-catching","9x16"),
               "cartel":("wide shop window sign poster, readable from far away","16x9")}
        que,aspecto=tipos.get(str(datos.get("tipo","flyer")),tipos["flyer"])
        prompt=(f'{estilo}. Argentine local business {que}. '
                f'Business name text exactly: "{comercio}". Headline text exactly: "{titulo}". '
                + (f'Secondary text exactly: "{desc}". ' if desc else "")
                + (f'Client request: {pedido}. ' if pedido else "")
                + 'All text in Spanish, perfectly spelled, large readable typography, '
                  'leave clean space at the bottom for contact info, no phone numbers, no logos, no watermarks.')
        async with httpx.AsyncClient(timeout=120) as cli:
            r=await cli.post("https://api.ideogram.ai/v2/image/generate/ideogram-3",
                headers={"Api-Key":IDEOGRAM_API_KEY},
                data={"prompt":prompt,"style_type":"design","aspect_ratio":aspecto,
                      "rendering_speed":"default","magic_prompt":"auto"})
            if r.status_code==402: raise ValueError("sin_saldo")
            r.raise_for_status()
            item=(r.json().get("data") or [{}])[0]
            url=item.get("url","")
            if not url: raise ValueError("sin_imagen")
            img=await cli.get(url,timeout=60); img.raise_for_status()
            return "data:image/png;base64,"+_b64.b64encode(img.content).decode()
    try:
        idx=max(0,min(2,int(datos.get("estilo",0)))); imagenes=[await una(estilos[idx])]
        restantes=None
        if contador is not None:
            usados=int(contador.get("usados") or 0)+1
            try: await sb("PATCH","disenos_contador",{"usados":usados},f"?clave=eq.{clave}")
            except Exception: pass
            restantes=max(0,4+int(contador.get("extra") or 0)-usados)
        return {"imagenes":imagenes,"restantes":restantes}
    except ValueError as e:
        if str(e)=="sin_saldo": return {"sin_saldo":True,"motivo":"sin_saldo"}
        raise HTTPException(502,"No se pudo generar el diseno")
    except Exception:
        raise HTTPException(502,"No se pudo generar el diseno")
@app.post("/api/publicidad/interpretar")
async def interpretar_correccion(datos:dict):
    """IA que entiende la correccion escrita como habla el cliente, con errores incluidos."""
    if not GROQ_API_KEY:
        raise HTTPException(503,"IA no configurada")
    correccion=str(datos.get("correccion",""))[:500]
    prompt=("Sos el disenador de NODO Argentina. Un comercio pide una correccion de su flyer. "
      "Puede escribir con errores, sin mayusculas y abreviado: interpretalo igual.\n"
      f"Comercio: {datos.get('comercio','')}\nTitulo actual: {datos.get('titulo','')}\n"
      f"Descripcion actual: {datos.get('descripcion','')}\nPedido del cliente: {correccion}\n\n"
      "Respondé SOLO un JSON valido, sin texto extra, con estas claves:\n"
      '{"estilo":0,"paleta":0,"titulo":"","descripcion":"","respuesta":""}\n'
      "estilo: 0=impacto foto total, 1=editorial blanco limpio, 2=premium oscuro elegante. "
      "paleta: 0=naranja/rosa, 1=azul/celeste, 2=verde, 3=violeta, 4=rojo, 5=azul/verde. "
      "titulo y descripcion: solo si pide cambiarlos o mejorarlos, si no dejalos vacios. "
      "Si pide recomendacion, elegi vos lo mejor para su rubro y explicalo en respuesta. "
      "respuesta: una frase corta y amable en espanol rioplatense contando que cambiaste.")
    try:
        async with httpx.AsyncClient(timeout=30) as cli:
            r=await cli.post("https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization":f"Bearer {GROQ_API_KEY}"},
                json={"model":"llama-3.3-70b-versatile","temperature":0.4,
                      "messages":[{"role":"user","content":prompt}]})
            r.raise_for_status()
            texto=r.json()["choices"][0]["message"]["content"]
        import json as _json
        ini,fin=texto.find("{"),texto.rfind("}")
        salida=_json.loads(texto[ini:fin+1])
        salida["estilo"]=max(0,min(2,int(salida.get("estilo",0))))
        salida["paleta"]=max(0,min(5,int(salida.get("paleta",0))))
        return salida
    except Exception:
        raise HTTPException(502,"La IA no respondio, se usa el interprete de respaldo")
@app.post("/api/publicidad")
async def crear_publicidad(usuario_id:str=Form(...),titulo:str=Form(...),descripcion:str=Form(""),
    whatsapp_comercio:str=Form(...),dias:int=Form(1),personas:int=Form(1000),codigo_referido:str=Form(""),miniatura:str=Form(""),
    archivo:Optional[UploadFile]=File(None),logo:Optional[UploadFile]=File(None)):
    p=precio_publicidad(dias,personas); nombre_archivo=""
    try:
        filas=await listar("usuarios",f"?select=rol,estado_pago,fecha_vencimiento&id=eq.{usuario_id}&limit=1")
        u=filas[0] if filas else {}
        vence=str(u.get("fecha_vencimiento") or "")
        if u.get("rol")=="comercio" and u.get("estado_pago")=="pagado" and not (vence and vence<date.today().isoformat()):
            p={"precio_final":0,"costo_interno":0,"comision_referido":0,"ganancia_nodo":0}
    except Exception:
        pass
    if archivo and archivo.filename:
        datos=await archivo.read()
        if len(datos)>8*1024*1024: raise HTTPException(400,"La imagen es muy pesada, maximo 8 MB")
        nombre_archivo=f"{uuid.uuid4()}_{archivo.filename}"
        # Guardado definitivo: Supabase Storage. Aca queda registrado el nombre y estado.
    payload={"id":str(uuid.uuid4()),"usuario_id":usuario_id,"titulo":titulo,"descripcion":descripcion,
    "whatsapp_comercio":whatsapp_comercio,"dias":dias,"personas":personas,"precio_final":p["precio_final"],
    "costo_interno":p["costo_interno"],"comision_referido":p["comision_referido"],"ganancia_nodo":p["ganancia_nodo"],
    "codigo_referido":codigo_referido,"archivo":miniatura[:200000] if miniatura.startswith("data:image") else nombre_archivo,
    "estado":"pendiente_diseno" if not CANVA_ACTIVO else "en_diseno_canva","created_at":now()}
    return await insertar("publicidad",payload)
@app.get("/api/publicidad")
async def ver_publicidad(usuario_id:str=""):
    q=f"?select=*&usuario_id=eq.{usuario_id}&order=created_at.desc&limit=100" if usuario_id else "?select=*&order=created_at.desc&limit=100"
    return await listar("publicidad",q)
@app.post("/api/publicidad/{pub_id}/aprobar")
async def aprobar_publicidad(pub_id:str,datos:dict=None):
    cambios={"estado":"aprobada_por_cliente"}
    if datos and str(datos.get("diseno","")).startswith("data:image"):
        cambios["archivo"]=datos["diseno"][:4000000]
    return await sb("PATCH","publicidad",cambios,f"?id=eq.{pub_id}")
@app.post("/api/publicidad/{pub_id}/corregir")
async def corregir_publicidad(pub_id:str,d:dict):
    return await sb("PATCH","publicidad",{"estado":"correccion_pedida","comentario":d.get("correccion","")},f"?id=eq.{pub_id}")
@app.get("/api/canva/estado")
async def canva_estado(): return {"configurado":CANVA_ACTIVO,"mensaje":"Canva activo" if CANVA_ACTIVO else "Diseno en preparacion"}

# Referidos: alias obligatorio, 50% primer pago y 10% desde el segundo mes, directos, cierre diario agregado
async def generar_comision_referido(cliente_id,monto):
    # 50% primer pago del referido directo, 10% desde el segundo mes si sigue activo y pagando
    try:
        u=await listar("usuarios",f"?select=*&id=eq.{cliente_id}&limit=1")
        if not u: return None
        codigo=(u[0].get("codigo_referido_usado") or "").strip()
        if not codigo: return None
        refs=await listar("referidos",f"?select=*&codigo=eq.{codigo}&activo=eq.true&limit=1")
        if not refs: return None
        previas=await listar("comisiones",f"?select=id&cliente_id=eq.{cliente_id}&tipo=like.referido*&limit=100")
        tasa=0.50 if not previas else 0.10
        comision=round(monto*tasa,2)
        reg={"id":str(uuid.uuid4()),"beneficiario_id":refs[0].get("usuario_id"),"cliente_id":cliente_id,
        "tipo":"referido_50_primer_mes" if tasa==0.50 else "referido_10_cartera_activa",
        "monto":comision,"estado":"pendiente","fecha":date.today().isoformat(),"created_at":now()}
        await insertar("comisiones",reg)
        try:
            await insertar("comisiones_referidos",{"id":str(uuid.uuid4()),"referidor_id":refs[0].get("usuario_id"),
            "referido_id":cliente_id,"monto":comision,"alias_cobro":refs[0].get("alias_cobro",""),
            "estado":"pendiente","fecha":date.today().isoformat(),"created_at":now()})
        except Exception: pass
        return reg
    except Exception:
        return None

class Referido(BaseModel): usuario_id:str=""; nombre:str=""; whatsapp:str=""; alias_cobro:str=""; alias:str=""; titular:str; cuit:str=""; cuil:str=""; acepta:bool=True
@app.post("/api/referidos/participar")
async def participar(d:Referido):
    if not d.acepta: raise HTTPException(400,"Acepta las condiciones del programa")
    alias=d.alias_cobro or d.alias; cuit=d.cuit or d.cuil
    if not alias or not d.titular or len(_re.sub(r"\D","",cuit)) not in (11,): raise HTTPException(400,"Completa alias, titular y CUIT/CUIL de 11 digitos")
    codigo="NODO-"+secrets.token_hex(3).upper()
    await insertar("referidos",{"id":str(uuid.uuid4()),"usuario_id":d.usuario_id or d.whatsapp,"nombre":d.nombre,
    "whatsapp":d.whatsapp,"codigo":codigo,"alias_cobro":alias,"titular":d.titular,"cuit":cuit,"activo":True,"created_at":now()})
    return {"ok":True,"codigo":codigo,"link":f"/r/{codigo}"}
@app.post("/api/referidos/cierre-diario")
async def cierre_diario(x_admin_key:Optional[str]=Header(None)):
    exigir_admin(x_admin_key)
    hoy=date.today().isoformat()
    rows=await listar("comisiones_referidos",f"?select=*&fecha=eq.{hoy}&estado=eq.pendiente&limit=1000")
    por={}
    for x in rows:
        r=por.setdefault(str(x["referidor_id"]),{"total":0,"cantidad":0,"alias":x.get("alias_cobro","")})
        r["total"]+=float(x.get("monto",0) or 0); r["cantidad"]+=1
    cierres=[]
    for rid,v in por.items():
        c={"id":str(uuid.uuid4()),"referidor_id":rid,"fecha_cierre":hoy,"monto_total":round(v["total"],2),
        "cantidad_referidos":v["cantidad"],"alias":v["alias"],"estado":"en_cola","created_at":now()}
        await insertar("cierres_referidos",c); cierres.append(c)
    return {"ok":True,"fecha":hoy,"transferencias":len(cierres),"cierres":cierres}

# Pago Mercado Pago: link real, nunca registro manual del cliente
class Pago(BaseModel): usuario_id:str; concepto:str=""; monto:float=0; plan:str=""
@app.post("/api/mercadopago/crear-preferencia")
async def crear_preferencia(d:Pago):
    if not MP_ACCESS_TOKEN: raise HTTPException(503,"Pagos no configurados")
    monto=PLANES.get(d.plan,d.monto)
    if not monto: raise HTTPException(400,"Plan no valido")
    payload={"items":[{"title":d.concepto or ("NODO "+d.plan),"quantity":1,"unit_price":monto,"currency_id":"ARS"}],
    "external_reference":d.usuario_id,"notification_url":f"{BASE_URL}/webhook/mercadopago" if BASE_URL else None}
    async with httpx.AsyncClient(timeout=20) as c:
        r=await c.post("https://api.mercadopago.com/checkout/preferences",
        headers={"Authorization":f"Bearer {MP_ACCESS_TOKEN}"},json=payload)
    if r.status_code>=400: raise HTTPException(r.status_code,r.text[:500])
    data=r.json(); return {"ok":True,"link_pago":data.get("init_point"),"id":data.get("id")}
@app.post("/webhook/mercadopago")
async def webhook_mp(request:Request):
    datos=await request.json()
    pago_id=str((datos.get("data") or {}).get("id") or datos.get("id") or "")
    if not pago_id: return {"ok":True}
    if await listar("pagos",f"?select=id&pago_mp_id=eq.{pago_id}&limit=1"):
        return {"ok":True,"duplicado":True}
    estado="notificado"; monto=0; usuario_id=""
    if MP_ACCESS_TOKEN:
        async with httpx.AsyncClient(timeout=20) as c:
            r=await c.get(f"https://api.mercadopago.com/v1/payments/{pago_id}",headers={"Authorization":f"Bearer {MP_ACCESS_TOKEN}"})
        if r.status_code<400:
            p=r.json(); estado=p.get("status","notificado"); monto=float(p.get("transaction_amount") or 0); usuario_id=str(p.get("external_reference") or "")
    await insertar("pagos",{"id":str(uuid.uuid4()),"pago_mp_id":pago_id,"usuario_id":usuario_id,"monto":monto,"datos":datos,"estado":estado,"created_at":now()})
    if estado=="approved" and usuario_id.endswith("|disenos_extra"):
        clave=usuario_id.split("|")[0]; fila=await contador_disenos(clave)
        if fila is not None:
            try: await sb("PATCH","disenos_contador",{"extra":int(fila.get("extra") or 0)+6},f"?clave=eq.{clave}")
            except Exception: pass
    elif estado=="approved" and usuario_id:
        vence=(date.today()+timedelta(days=30)).isoformat()
        await sb("PATCH","usuarios",{"estado_pago":"pagado","fecha_vencimiento":vence,"activo":True},f"?id=eq.{usuario_id}")
        if monto: await generar_comision_referido(usuario_id,monto)
        await comprobante(usuario_id,"pago_mercadopago",monto,f"Suscripcion pagada. Vence {vence}")
    return {"ok":True,"estado":estado}

# Admin: clave unica, acceso a todo. Si ADMIN_KEY falta, nadie entra.
@app.get("/api/admin/todo")
async def admin_todo(x_admin_key:Optional[str]=Header(None)):
    exigir_admin(x_admin_key)
    tablas=["usuarios","comercios","profesionales","promociones","publicidad","turnos","pagos","referidos","cierres_referidos","descuentos","comisiones","rendiciones","comprobantes","crm_clientes","crm_rutas","crm_productos","crm_ventas","disenos_contador"]
    salida={}
    for t in tablas:
        try: salida[t]=await listar(t,"?select=*&limit=200")
        except Exception as e: salida[t]=[]; salida.setdefault("tablas_pendientes",[]).append(t)
    salida["configuracion"]={"canva_configurado":CANVA_ACTIVO,"mercadopago":bool(MP_ACCESS_TOKEN),
    "whatsapp":bool(WHATSAPP_TOKEN),"supabase":bool(SUPABASE_URL)}
    return salida

@app.get("/webhook/whatsapp")
async def whatsapp_verificar(request:Request):
    p=request.query_params
    if p.get("hub.verify_token")==WHATSAPP_VERIFY_TOKEN: return int(p.get("hub.challenge",0))
    raise HTTPException(403,"No autorizado")
@app.post("/webhook/whatsapp")
async def whatsapp_recibir(request:Request):
    # Consultas sobre NODO. La respuesta automatica se capacita despues; no se anuncia al publico.
    return {"ok":True}

# ---------- Etapa definitiva: efectivo, rendiciones, billetera, comisiones ----------
async def comprobante(usuario_id,tipo,monto,detalle):
    c={"id":str(uuid.uuid4()),"usuario_id":usuario_id,"tipo":tipo,"monto":monto,"detalle":detalle,"created_at":now()}
    try: await insertar("comprobantes",c)
    except Exception: pass
    return c
class Efectivo(BaseModel): asesor_id:str; cliente_id:str; plan:str
@app.post("/api/pago-efectivo")
async def pago_efectivo(d:Efectivo):
    if d.plan not in PLANES: raise HTTPException(400,"Plan no valido")
    monto=PLANES[d.plan]; comision=round(monto*0.50); a_rendir=monto-comision
    vence=(date.today()+timedelta(days=30)).isoformat()
    await sb("PATCH","usuarios",{"estado_pago":"pagado","fecha_vencimiento":vence,"activo":True},f"?id=eq.{d.cliente_id}")
    rend={"id":str(uuid.uuid4()),"asesor_id":d.asesor_id,"cliente_id":d.cliente_id,"plan":d.plan,
    "monto_cobrado":monto,"comision_asesor":comision,"monto_a_rendir":a_rendir,"estado":"pendiente","created_at":now()}
    await insertar("rendiciones",rend)
    await insertar("comisiones",{"id":str(uuid.uuid4()),"beneficiario_id":d.asesor_id,"cliente_id":d.cliente_id,
    "tipo":"asesor_50_inicial","monto":comision,"estado":"cobrada_en_efectivo","fecha":date.today().isoformat(),"created_at":now()})
    await generar_comision_referido(d.cliente_id,monto)
    comp=await comprobante(d.cliente_id,"pago_efectivo",monto,f"Plan {d.plan} pagado en efectivo a tu asesor. Vence {vence}")
    return {"ok":True,"monto":monto,"comision_asesor":comision,"monto_a_rendir":a_rendir,"fecha_vencimiento":vence,"comprobante":comp}
@app.get("/api/rendiciones")
async def ver_rendiciones(asesor_id:str=""):
    q=f"?select=*&asesor_id=eq.{asesor_id}&order=created_at.desc&limit=200" if asesor_id else "?select=*&order=created_at.desc&limit=200"
    return await listar("rendiciones",q)
class Descuento(BaseModel): cliente_id:str; comercio_id:str; monto:float; porcentaje:int
@app.post("/api/descuentos")
async def guardar_descuento(d:Descuento):
    if d.porcentaje<5: raise HTTPException(400,"El descuento minimo es 5%")
    r=await insertar("descuentos",{"id":str(uuid.uuid4()),"cliente_id":d.cliente_id,"comercio_id":d.comercio_id,
    "monto":d.monto,"porcentaje":d.porcentaje,"created_at":now()})
    await comprobante(d.cliente_id,"descuento",round(d.monto*d.porcentaje/100,2),f"Descuento {d.porcentaje}% aplicado")
    return r
@app.get("/api/descuentos")
async def ver_descuentos(cliente_id:str=""):
    return await listar("descuentos",f"?select=*&cliente_id=eq.{cliente_id}&order=created_at.desc&limit=500")
@app.get("/api/billetera/{usuario_id}")
async def billetera(usuario_id:str):
    desc=await listar("descuentos",f"?select=*&cliente_id=eq.{usuario_id}&order=created_at.desc&limit=500")
    coms=await listar("comisiones",f"?select=*&beneficiario_id=eq.{usuario_id}&order=created_at.desc&limit=500")
    refs=await listar("referidos",f"?select=*&usuario_id=eq.{usuario_id}&limit=10")
    ahorro=sum(float(x.get("monto",0) or 0)*float(x.get("porcentaje",0) or 0)/100 for x in desc)
    codigo=refs[0].get("codigo","") if refs else ""
    activos=0
    if codigo:
        invitados=await listar("usuarios",f"?select=id,estado_pago&codigo_referido_usado=eq.{codigo}&limit=1000")
        activos=sum(1 for x in invitados if x.get("estado_pago")=="pagado")
    mes=date.today().isoformat()[:7]
    return {"ahorro_total":round(ahorro,2),"descuentos":desc,"referidos":refs,"codigo_referido":codigo,
    "referidos_activos":activos,"comisiones":coms,
    "comisiones_total":round(sum(float(x.get("monto",0) or 0) for x in coms),2),
    "comisiones_mes":round(sum(float(x.get("monto",0) or 0) for x in coms if str(x.get("fecha") or x.get("created_at") or "")[:7]==mes),2),
    "pendiente_cobro":round(sum(float(x.get("monto",0) or 0) for x in coms if x.get("estado")=="pendiente"),2),
    "cobrado":round(sum(float(x.get("monto",0) or 0) for x in coms if x.get("estado")!="pendiente"),2)}

class VentaCaja(BaseModel): usuario_id:str; fecha:str=""; concepto:str="Venta"; monto:float; medio:str="Efectivo"; estado:str="Pagado"
@app.post("/api/caja")
async def guardar_venta_caja(d:VentaCaja): return await insertar("ventas_caja",{"id":str(uuid.uuid4()),**d.dict(),"created_at":now()})
@app.get("/api/caja")
async def ver_caja(usuario_id:str=""):
    q=f"?select=*&usuario_id=eq.{usuario_id}&order=created_at.desc&limit=500" if usuario_id else "?select=*&order=created_at.desc&limit=500"
    return {"ventas":await listar("ventas_caja",q)}
class Recupero(BaseModel): usuario:str
@app.post("/api/recuperar-clave")
async def recuperar_clave(d:Recupero):
    try:
        rows=await listar("usuarios",f"?select=*&usuario=eq.{d.usuario}&limit=1")
        if rows and rows[0].get("correo") and SMTP_CORREO and SMTP_PASSWORD:
            token=secrets.token_urlsafe(32)
            await sb("PATCH","usuarios",{"recupero_token":hashlib.sha256(token.encode()).hexdigest(),"recupero_vence":(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()},f"?id=eq.{rows[0]['id']}")
            link=f"{BASE_URL}/?recupero={token}" if BASE_URL else token
            import smtplib; from email.message import EmailMessage
            msg=EmailMessage(); msg["Subject"]="NODO Argentina: restablece tu clave"; msg["From"]=SMTP_CORREO; msg["To"]=rows[0]["correo"]
            msg.set_content(f"Hola {rows[0].get('nombre','')}. Para crear una clave nueva entra a: {link}\nEl enlace vence en 2 horas. Si no lo pediste, ignora este correo.")
            with smtplib.SMTP_SSL("smtp.gmail.com",465,timeout=20) as smtp:
                smtp.login(SMTP_CORREO,SMTP_PASSWORD); smtp.send_message(msg)
    except Exception: pass
    return {"ok":True,"mensaje":"Si tu usuario existe, te enviamos el recupero a tu correo registrado."}
class Restablecer(BaseModel): token:str; clave:str
@app.post("/api/restablecer-clave")
async def restablecer_clave(d:Restablecer):
    if len(d.clave)<6: raise HTTPException(400,"La clave debe tener al menos 6 caracteres")
    h=hashlib.sha256(d.token.encode()).hexdigest()
    rows=await listar("usuarios",f"?select=*&recupero_token=eq.{h}&limit=1")
    if not rows: raise HTTPException(400,"El enlace no es valido o ya vencio. Pedi uno nuevo.")
    vence=rows[0].get("recupero_vence") or ""
    if vence and vence<datetime.now(timezone.utc).isoformat(): raise HTTPException(400,"El enlace vencio. Pedi uno nuevo.")
    salt,clave_hash=hash_clave(d.clave)
    await sb("PATCH","usuarios",{"clave_hash":clave_hash,"clave_salt":salt,"recupero_token":None,"recupero_vence":None},f"?id=eq.{rows[0]['id']}")
    return {"ok":True,"mensaje":"Clave actualizada. Ya podes iniciar sesion."}

# CRM: cartera del comercio/profesional y CRM de equipos de venta (rutas)
class ClienteCRM(BaseModel): propietario_id:str; nombre:str; whatsapp:str=""; correo:str=""; cumpleanos:str=""; estado:str="cliente"; nota:str=""
@app.post("/api/crm/clientes")
async def guardar_cliente_crm(d:ClienteCRM): return await insertar("crm_clientes",{"id":str(uuid.uuid4()),**d.dict(),"created_at":now()})
@app.get("/api/crm/clientes")
async def ver_clientes_crm(propietario_id:str=""):
    q=f"?select=*&propietario_id=eq.{propietario_id}&order=created_at.desc&limit=1000" if propietario_id else "?select=*&order=created_at.desc&limit=1000"
    return {"clientes":await listar("crm_clientes",q)}
class TareaCRM(BaseModel): propietario_id:str; texto:str; fecha:str=""
@app.post("/api/crm/tareas")
async def guardar_tarea_crm(d:TareaCRM): return await insertar("crm_tareas",{"id":str(uuid.uuid4()),**d.dict(),"created_at":now()})
@app.get("/api/crm/equipo-tareas")
async def ver_tareas_crm(propietario_id:str=""):
    q=f"?select=*&propietario_id=eq.{propietario_id}&order=fecha.asc&limit=500" if propietario_id else "?select=*&order=fecha.asc&limit=500"
    return {"tareas":await listar("crm_tareas",q)}
class RutaCRM(BaseModel): empresa:str; vendedor:str=""; cobrador:str=""; supervisora:str=""; zona:str=""; fecha:str=""; cliente:str; direccion:str=""; whatsapp:str=""; objetivo:int=0; estado:str="pendiente"; dia_cobro:str="lunes"; dia_original:str=""; orden:int=0; deuda_estado:str=""; historial:str=""
@app.post("/api/crm/rutas")
async def guardar_ruta_crm(d:RutaCRM): return await insertar("crm_rutas",{"id":str(uuid.uuid4()),**d.dict(),"resultado":"","monto_cobrado":0,"rendido":False,"created_at":now()})
@app.get("/api/crm/rutas")
async def ver_rutas_crm(empresa:str=""):
    q=f"?select=*&empresa=eq.{empresa}&order=fecha.asc,created_at.asc&limit=1000" if empresa else "?select=*&order=fecha.asc&limit=1000"
    return {"rutas":await listar("crm_rutas",q)}
class ActualizarRutaCRM(BaseModel): id:str; estado:str=""; resultado:str=""; monto_cobrado:float=0; rendido:bool=False; dia_cobro:str=""; orden:int=0; deuda_estado:str=""; cobrador:str=""; dia_original:str=""; historial:str=""; whatsapp:str=""; direccion:str=""; promesa_fecha:str=""; promesa_monto:float=0; proxima_accion:str=""
@app.post("/api/crm/rutas/actualizar")
async def actualizar_ruta_crm(d:ActualizarRutaCRM):
    cambios={}
    if d.estado: cambios["estado"]=d.estado
    if d.resultado: cambios["resultado"]=d.resultado
    if d.monto_cobrado: cambios["monto_cobrado"]=d.monto_cobrado
    if d.rendido: cambios["rendido"]=True
    if d.dia_cobro: cambios["dia_cobro"]=d.dia_cobro
    if d.orden: cambios["orden"]=d.orden
    if d.deuda_estado: cambios["deuda_estado"]=d.deuda_estado
    if d.cobrador: cambios["cobrador"]=d.cobrador
    if d.dia_original: cambios["dia_original"]=d.dia_original
    if d.historial: cambios["historial"]=d.historial
    if d.whatsapp: cambios["whatsapp"]=d.whatsapp
    if d.direccion: cambios["direccion"]=d.direccion
    if d.promesa_fecha: cambios["promesa_fecha"]=d.promesa_fecha
    if d.promesa_monto: cambios["promesa_monto"]=d.promesa_monto
    if d.proxima_accion: cambios["proxima_accion"]=d.proxima_accion
    if cambios: await sb("PATCH","crm_rutas",cambios,f"?id=eq.{d.id}")
    return {"ok":True}

class ProductoCRM(BaseModel): empresa:str; codigo:str=""; nombre:str; precio:float=0; costo:float=0; stock:int=0; imagen:str=""
@app.post("/api/crm/productos")
async def guardar_producto_crm(d:ProductoCRM): return await insertar("crm_productos",{"id":str(uuid.uuid4()),**d.dict(),"created_at":now()})
@app.get("/api/crm/productos")
async def ver_productos_crm(empresa:str=""):
    q=f"?select=*&empresa=eq.{empresa}&order=nombre.asc&limit=2000" if empresa else "?select=*&limit=2000"
    return {"productos":await listar("crm_productos",q)}
class VentaCRM(BaseModel): empresa:str; cliente:str; producto:str; codigo:str=""; cantidad:int=1; total:float=0; anticipo:float=0; saldo:float=0; cuotas:str="[]"; dia_cobro:str="lunes"; asesor:str=""; zona:str=""; cobrador:str=""
@app.post("/api/crm/ventas")
async def guardar_venta_crm(d:VentaCRM): return await insertar("crm_ventas",{"id":str(uuid.uuid4()),**d.dict(),"created_at":now()})
class ActualizarVentaCRM(BaseModel): id:str; cuotas:str=""; saldo:float=-1
@app.post("/api/crm/ventas/actualizar")
async def actualizar_venta_crm(d:ActualizarVentaCRM):
    cambios={}
    if d.cuotas: cambios["cuotas"]=d.cuotas
    if d.saldo>=0: cambios["saldo"]=d.saldo
    if cambios: await sb("PATCH","crm_ventas",cambios,f"?id=eq.{d.id}")
    return {"ok":True}
class TareaCRM(BaseModel): empresa:str; cliente:str; tipo:str="Visitar"; fecha:str=""; responsable:str=""; nota:str=""
@app.post("/api/crm/equipo-tareas")
async def crear_tarea_crm(d:TareaCRM): return await insertar("crm_tareas_equipo",{"id":str(uuid.uuid4()),**d.dict(),"estado":"pendiente","created_at":now()})
@app.get("/api/crm/tareas")
async def ver_tareas_crm(empresa:str=""):
    q=f"?select=*&empresa=eq.{empresa}&order=fecha.asc&limit=1000" if empresa else "?select=*&order=fecha.asc&limit=1000"
    return {"tareas":await listar("crm_tareas",q)}
class ActualizarTareaCRM(BaseModel): id:str; estado:str="hecha"
@app.post("/api/crm/equipo-tareas/actualizar")
async def actualizar_tarea_crm(d:ActualizarTareaCRM):
    await sb("PATCH","crm_tareas_equipo",{"estado":d.estado},f"?id=eq.{d.id}"); return {"ok":True}
class SolicitudCRM(BaseModel): empresa:str; rubro:str=""; vendedores:int=0; whatsapp:str=""; ciudad:str=""; plan:str=""
@app.post("/api/crm/solicitudes")
async def crear_solicitud_crm(d:SolicitudCRM): return await insertar("crm_solicitudes",{"id":str(uuid.uuid4()),**d.dict(),"estado":"nueva","created_at":now()})
@app.get("/api/crm/ventas")
async def ver_ventas_crm(empresa:str=""):
    q=f"?select=*&empresa=eq.{empresa}&order=created_at.desc&limit=1000" if empresa else "?select=*&limit=1000"
    return {"ventas":await listar("crm_ventas",q)}
