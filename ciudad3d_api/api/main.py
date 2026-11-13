"""
Ciudad 3D Tejido Urbano - API de consulta.

Es la unica pieza que conoce las credenciales de PostgreSQL. El plugin de
SketchUp solo habla con esta API por HTTPS y solo puede pedir una cosa:
las parcelas de una seccion-manzana.

  GET /v1/manzanas/{seccion_manzana}      ej. /v1/manzanas/083-148
  GET /salud

Configuracion por variables de entorno (ver README.md).
"""

import json
import os
import re
import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg import sql
from psycopg_pool import ConnectionPool

# ------------------------------------------------------------------ config --
DB_HOST = os.environ.get("DB_HOST", "127.0.0.1")   # o /cloudsql/PROYECTO:REGION:INSTANCIA
DB_PORT = int(os.environ.get("DB_PORT", "5432"))
DB_NAME = os.environ.get("DB_NAME", "geo-mdr")
DB_USER = os.environ.get("DB_USER", "sketckup")
DB_PASSWORD = os.environ["DB_PASSWORD"]            # siempre desde Secret Manager
DB_SSLMODE = os.environ.get("DB_SSLMODE", "prefer")

SCHEMA = os.environ.get("TABLA_SCHEMA", "public")
TABLE = os.environ.get("TABLA_NOMBRE", "tejido")
CAMPO_SMP = os.environ.get("CAMPO_SMP", "smp")
CAMPO_ALTURA = os.environ.get("CAMPO_ALTURA", "altura")
CAMPO_GEOM = os.environ.get("CAMPO_GEOM") or None      # None = autodetectar
SRID_SI_ES_CERO = int(os.environ.get("SRID_SI_ES_CERO", "97433"))

# Claves aceptadas en el header X-API-Key, separadas por coma. Vacio = sin clave.
API_KEYS = {k.strip() for k in os.environ.get("API_KEYS", "").split(",") if k.strip()}
LIMITE_POR_MINUTO = int(os.environ.get("LIMITE_POR_MINUTO", "60"))

RE_SM = re.compile(r"^(\d{1,3})-(\d{1,3})([A-Z]?)$")

pool = ConnectionPool(
    conninfo="",
    kwargs=dict(host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER,
                password=DB_PASSWORD, sslmode=DB_SSLMODE,
                application_name="ciudad3d-api", connect_timeout=10),
    min_size=0, max_size=int(os.environ.get("DB_POOL_MAX", "5")), open=False,
)

app = FastAPI(title="Ciudad 3D Tejido Urbano API", version="1.0.0",
              docs_url=None, redoc_url=None, openapi_url=None)

_geom_cache = {}


@app.on_event("startup")
def _abrir_pool():
    pool.open()


@app.on_event("shutdown")
def _cerrar_pool():
    pool.close()


# ------------------------------------------------------------- seguridad --
_hits = defaultdict(deque)
_hits_lock = Lock()


def _ip_cliente(req: Request) -> str:
    fwd = req.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (req.client.host if req.client else "?")


def _controlar_acceso(req: Request, api_key):
    if API_KEYS and api_key not in API_KEYS:
        raise HTTPException(status_code=401, detail="Clave de API invalida")
    ahora = time.monotonic()
    with _hits_lock:
        q = _hits[_ip_cliente(req)]
        while q and ahora - q[0] > 60:
            q.popleft()
        if len(q) >= LIMITE_POR_MINUTO:
            raise HTTPException(status_code=429, detail="Demasiadas consultas, espere un minuto")
        q.append(ahora)


# ----------------------------------------------------------------- datos --
def normalizar(sm: str):
    t = re.sub(r"\s+", "", sm or "").upper().replace("/", "-").replace(".", "-").replace("_", "-")
    m = RE_SM.match(t)
    if not m:
        return None
    return f"{int(m.group(1)):03d}-{int(m.group(2)):03d}{m.group(3)}"


def _columna_geom(cur):
    if "col" in _geom_cache:
        return _geom_cache["col"]
    if CAMPO_GEOM:
        col = CAMPO_GEOM
    else:
        cur.execute("SELECT f_geometry_column FROM geometry_columns "
                    "WHERE f_table_schema=%s AND f_table_name=%s ORDER BY 1 LIMIT 1",
                    (SCHEMA, TABLE))
        row = cur.fetchone()
        if not row:
            raise RuntimeError(f"No hay columna geometrica en {SCHEMA}.{TABLE}")
        col = row[0]
    _geom_cache["col"] = col
    return col


def consultar(sm: str):
    with pool.connection() as conn, conn.cursor() as cur:
        geom = _columna_geom(cur)
        g = sql.SQL("t.{}").format(sql.Identifier(geom))
        q = sql.SQL("""
            SELECT t.{smp}::text,
                   t.{alt}::text,
                   ST_AsGeoJSON(ST_Transform(ST_Force2D(
                       CASE WHEN ST_SRID({g}) = 0 THEN ST_SetSRID({g}, %(srid)s) ELSE {g} END
                   ), 4326), 9),
                   (to_jsonb(t) - %(geomcol)s::text)::text
              FROM {sch}.{tab} t
             WHERE t.{smp} LIKE %(patron)s AND {g} IS NOT NULL
             ORDER BY 1
        """).format(smp=sql.Identifier(CAMPO_SMP), alt=sql.Identifier(CAMPO_ALTURA),
                    g=g, sch=sql.Identifier(SCHEMA), tab=sql.Identifier(TABLE))
        cur.execute(q, {"srid": SRID_SI_ES_CERO, "geomcol": geom, "patron": sm + "-%"})
        filas = cur.fetchall()

    parcelas = {}
    for smp, altura, geojson, atributos in filas:
        try:
            alt = float(altura.replace(",", ".")) if altura else None
        except ValueError:
            alt = None
        if alt is not None and alt <= 0:
            alt = None
        parcelas.setdefault(smp, []).append({
            "altura": alt,
            "geometria": json.loads(geojson),
            "atributos": json.loads(atributos) if atributos else {},
        })
    return [{"smp": k, "registros": v} for k, v in parcelas.items()]


# ------------------------------------------------------------- endpoints --
@app.get("/salud")
def salud():
    return {"ok": True}


@app.get("/v1/manzanas/{seccion_manzana}")
def manzana(seccion_manzana: str, request: Request,
            x_api_key: str = Header(default=None)):
    _controlar_acceso(request, x_api_key)
    sm = normalizar(seccion_manzana)
    if not sm:
        raise HTTPException(status_code=400,
                            detail="Formato invalido. Use seccion-manzana, ej. 083-148")
    try:
        parcelas = consultar(sm)
    except Exception as exc:  # no se exponen detalles internos al cliente
        print(f"[ERROR] {sm}: {exc!r}", flush=True)
        raise HTTPException(status_code=503, detail="No se pudo consultar la base de datos")
    return JSONResponse(
        {"seccion_manzana": sm, "cantidad_parcelas": len(parcelas), "parcelas": parcelas},
        headers={"Cache-Control": "private, max-age=300"},
    )
