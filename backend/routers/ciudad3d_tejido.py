"""
Ciudad 3D Tejido Urbano - Router integrado para consulta de tejido por manzana.
Compatible con el plugin de SketchUp y endpoints del tablero.
"""

import json
import logging
import os
import re
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

try:
    from database import geo_engine
except ImportError:
    from backend.database import geo_engine

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Ciudad 3D Tejido"])

# --- Configuración ---
SCHEMA = os.environ.get("TEJIDO_SCHEMA", "public")
TABLE = os.environ.get("TEJIDO_TABLE", "tejido")
CAMPO_SMP = os.environ.get("TEJIDO_CAMPO_SMP", "smp")
CAMPO_ALTURA = os.environ.get("TEJIDO_CAMPO_ALTURA", "altura")
CAMPO_GEOM = os.environ.get("TEJIDO_CAMPO_GEOM", "geom")
SRID_SI_ES_CERO = int(os.environ.get("TEJIDO_SRID_SI_ES_CERO", "97433"))

# Claves aceptadas en el header X-API-Key, separadas por coma. Vacío = sin restricción de clave.
API_KEYS = {
    k.strip()
    for k in (
        os.environ.get("CIUDAD3D_API_KEYS") or os.environ.get("API_KEYS", "")
    ).split(",")
    if k.strip()
}
LIMITE_POR_MINUTO = int(os.environ.get("TEJIDO_LIMITE_POR_MINUTO", "60"))

RE_SM = re.compile(r"^(\d{1,3})-(\d{1,3})([A-Z]?)$")

# --- Control de Rate Limit ---
_hits = defaultdict(deque)
_hits_lock = Lock()


def _ip_cliente(req: Request) -> str:
    fwd = req.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (req.client.host if req.client else "?")


def _controlar_acceso(req: Request, api_key: Optional[str]):
    if API_KEYS and api_key not in API_KEYS:
        raise HTTPException(status_code=401, detail="Clave de API inválida")
    ahora = time.monotonic()
    with _hits_lock:
        q = _hits[_ip_cliente(req)]
        while q and ahora - q[0] > 60:
            q.popleft()
        if len(q) >= LIMITE_POR_MINUTO:
            raise HTTPException(
                status_code=429, detail="Demasiadas consultas, espere un minuto"
            )
        q.append(ahora)


def normalizar_sm(sm: str) -> Optional[str]:
    t = re.sub(r"\s+", "", sm or "").upper().replace("/", "-").replace(".", "-").replace("_", "-")
    m = RE_SM.match(t)
    if not m:
        return None
    return f"{int(m.group(1)):03d}-{int(m.group(2)):03d}{m.group(3)}"


def consultar_tejido_manzana(sm: str):
    sql_query = text(f"""
        SELECT t.{CAMPO_SMP}::text,
               t.{CAMPO_ALTURA}::text,
               ST_AsGeoJSON(ST_Transform(ST_Force2D(
                   CASE WHEN ST_SRID(t.{CAMPO_GEOM}) = 0 THEN ST_SetSRID(t.{CAMPO_GEOM}, :srid) ELSE t.{CAMPO_GEOM} END
               ), 4326), 9),
               (to_jsonb(t) - '{CAMPO_GEOM}')::text
          FROM {SCHEMA}.{TABLE} t
         WHERE t.{CAMPO_SMP} LIKE :patron AND t.{CAMPO_GEOM} IS NOT NULL
         ORDER BY 1
    """)

    with geo_engine.connect() as conn:
        filas = conn.execute(
            sql_query,
            {"srid": SRID_SI_ES_CERO, "patron": sm + "-%"},
        ).fetchall()

    parcelas = {}
    for smp, altura, geojson, atributos in filas:
        try:
            alt = float(str(altura).replace(",", ".")) if altura else None
        except ValueError:
            alt = None
        if alt is not None and alt <= 0:
            alt = None

        parcelas.setdefault(smp, []).append({
            "altura": alt,
            "geometria": json.loads(geojson) if geojson else None,
            "atributos": json.loads(atributos) if atributos else {},
        })

    return [{"smp": k, "registros": v} for k, v in parcelas.items()]


# --- Endpoints de compatibilidad con SketchUp Plugin (/v1/...) y API general ---

@router.get("/v1/salud")
@router.get("/salud")
def salud():
    return {"ok": True}


@router.get("/v1/manzanas/{seccion_manzana}")
@router.get("/api/ciudad3d/tejido/manzanas/{seccion_manzana}")
def obtener_tejido_manzana(
    seccion_manzana: str,
    request: Request,
    x_api_key: Optional[str] = Header(default=None),
):
    _controlar_acceso(request, x_api_key)
    sm = normalizar_sm(seccion_manzana)
    if not sm:
        raise HTTPException(
            status_code=400,
            detail="Formato inválido. Use seccion-manzana, ej. 083-148",
        )
    try:
        parcelas = consultar_tejido_manzana(sm)
    except Exception as exc:
        logger.error(f"[ERROR Tejido] {sm}: {exc}", exc_info=True)
        raise HTTPException(
            status_code=503, detail="No se pudo consultar la base de datos geoespacial"
        )

    return JSONResponse(
        {
            "seccion_manzana": sm,
            "cantidad_parcelas": len(parcelas),
            "parcelas": parcelas,
        },
        headers={"Cache-Control": "private, max-age=300"},
    )
