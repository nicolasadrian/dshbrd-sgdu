import os
import time
import logging
import warnings
import tempfile
import io
import csv
from typing import Optional, List, Dict, Any
from datetime import datetime, date
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import text

try:
    from database import engine, geo_engine
    from config import TRAMITES_CONFIG
    from schemas import User
    from auth_utils import get_current_user, get_current_user_from_param_or_header, get_current_user_optional
except ImportError:
    from backend.database import engine, geo_engine
    from backend.config import TRAMITES_CONFIG
    from backend.schemas import User
    from backend.auth_utils import get_current_user, get_current_user_from_param_or_header, get_current_user_optional

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Ciudad 3D & LFI"])


def normalize_expediente(exp_str: str) -> str:
    if not exp_str:
        return exp_str
    from urllib.parse import unquote
    clean_exp = unquote(exp_str).strip()
    parts = clean_exp.split('-')
    if len(parts) == 5:
        parts.insert(3, '   ')
    elif len(parts) >= 6:
        if parts[3].strip() == '':
            parts[3] = '   '
    return '-'.join(parts)


# --- Models ---

class SearchRule(BaseModel):
    field: str
    operator: str
    value: Any

class AdvancedSearchRequest(BaseModel):
    conjunction: str
    rules: List[SearchRule]

class FavoriteRequest(BaseModel):
    expediente: str
    folder_id: Optional[int] = None

class FolderCreateRequest(BaseModel):
    name: str

class MoveFavoriteRequest(BaseModel):
    expediente: str
    folder_id: Optional[int] = None

class FavoriteNoteRequest(BaseModel):
    note_text: str

class FichaEditRequest(BaseModel):
    direccion: Optional[str] = None
    notas_internas: Optional[str] = None
    responsable: Optional[str] = None
    estado: Optional[str] = None
    prioridad: Optional[str] = None
    proxima_reunion: Optional[bool] = False

class FichaInternalNoteEditRequest(BaseModel):
    note_text: str

class LFIAssignRequest(BaseModel):
    seccion: str
    manzana: str
    analista: Optional[str] = None

class LFIAssignSeccionRequest(BaseModel):
    seccion: str

class LFINoteRequest(BaseModel):
    seccion: str
    manzana: str
    nota: str

class AssignRequest(BaseModel):
    seccion: str
    manzana: str
    analista: Optional[str] = None

class NoteRequest(BaseModel):
    seccion: str
    manzana: str
    nota: str

class ReviewRequest(BaseModel):
    seccion: str
    manzana: str
    decision: str
    comentario: Optional[str] = None
    disposicion: Optional[str] = None

class DisposicionRequest(BaseModel):
    seccion: str
    manzana: str
    disposicion: str

class LFIDisposicionRequest(BaseModel):
    seccion: str
    manzana: str
    disposicion: str


# --- Endpoints de Expediente y Búsqueda ---

@router.get("/api/expediente/detalle")
async def get_expediente_detalle(
    expediente: str,
    current_user: User = Depends(get_current_user)
):
    try:
        clean_exp = normalize_expediente(expediente)
        with engine.connect() as conn:
            sql = """
                SELECT id_expediente, expediente, trata, descripcion_trata, estado, fecha_creacion,
                       COALESCE((
                           SELECT 
                               CASE 
                                   WHEN COUNT(*) > 20 THEN 0
                                   ELSE SUM(
                                       CASE 
                                           WHEN fecha_alta IS NULL OR fecha_alta < '2015-01-01'::date THEN 0
                                           WHEN fecha_cierre IS NOT NULL THEN (fecha_cierre::date - fecha_alta::date)
                                           ELSE (CURRENT_DATE - fecha_alta::date)
                                       END
                                   )
                               END
                           FROM (
                               SELECT DISTINCT fecha_alta, fecha_cierre
                               FROM mvw_ee_actividades_secgdu
                               WHERE id_expediente = vw_expedientes_maestro.id_expediente
                                 AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                           ) t
                       ), 0) AS dias_subsanacion,
                       COALESCE((
                           SELECT 
                               CASE 
                                   WHEN COUNT(*) > 20 THEN 0
                                   ELSE COUNT(*)
                               END
                           FROM (
                               SELECT DISTINCT fecha_alta, fecha_cierre
                               FROM mvw_ee_actividades_secgdu
                               WHERE id_expediente = vw_expedientes_maestro.id_expediente
                                 AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                           ) t
                       ), 0) AS cant_subsanaciones,
                       COALESCE((
                           SELECT dias_stock 
                           FROM mvw_stock_actual_detalle 
                           WHERE id_expediente = vw_expedientes_maestro.id_expediente 
                           LIMIT 1
                       ), 0) AS dias_stock
                FROM vw_expedientes_maestro
                WHERE expediente = :exp
            """
            res = conn.execute(text(sql), {"exp": clean_exp}).fetchone()
            
            if not res:
                raise HTTPException(status_code=404, detail="Expediente no encontrado.")
                
            r = res._mapping
            id_exp = r.get("id_expediente")
            trata = r.get("trata")
            expediente_nro = r.get("expediente")
            estado = r.get("estado")
            
            parts = expediente_nro.split('-')
            reparticion = parts[-1] if parts else ""
            
            gerencia = None
            trata_upper = trata.strip().upper() if trata else ""
            trata_overrides = {
                "MDUG3001A": "etapa_proyecto",
                "MDUG0104A": "etapa_proyecto",
                "MDUG1501J": "etapa_proyecto",
                "MDUG0142A": "etapa_proyecto",
                "MDUG4003A": "etapa_proyecto"
            }
            
            if trata_upper in trata_overrides:
                gerencia = trata_overrides[trata_upper]
            else:
                for g, config in TRAMITES_CONFIG.items():
                    if trata_upper in config:
                        gerencia = g
                        break
            
            ubicacion = "EN FLUJO"
            analista = None
            fecha_movimiento = None
            
            if gerencia:
                try:
                    sp = conn.execute(text(f"SELECT analista, fecha_recepcion_analista FROM mv_{gerencia}_stock_propio WHERE id_expediente = :id LIMIT 1"), {"id": id_exp}).fetchone()
                    if sp:
                        ubicacion = "STOCK PROPIO"
                        analista = sp[0]
                        fecha_movimiento = sp[1]
                except Exception:
                    pass
                    
                if ubicacion == "EN FLUJO":
                    try:
                        sub = conn.execute(text(f"SELECT analista, fecha_recepcion_analista FROM mv_{gerencia}_subsanaciones WHERE id_expediente = :id LIMIT 1"), {"id": id_exp}).fetchone()
                        if sub:
                            ubicacion = "SUBSANACION"
                            analista = sub[0]
                            fecha_movimiento = sub[1]
                    except Exception:
                        pass
                        
                if ubicacion == "EN FLUJO":
                    try:
                        sp_int = conn.execute(text(f"SELECT analista FROM mv_{gerencia}_intervenciones_stock WHERE id_expediente = :id LIMIT 1"), {"id": id_exp}).fetchone()
                        if sp_int:
                            ubicacion = "STOCK PROPIO (INTERVENCION)"
                            analista = sp_int[0]
                    except Exception:
                        pass
                        
                if ubicacion == "EN FLUJO":
                    try:
                        sub_int = conn.execute(text(f"SELECT analista FROM mv_{gerencia}_intervenciones_subs WHERE id_expediente = :id LIMIT 1"), {"id": id_exp}).fetchone()
                        if sub_int:
                            ubicacion = "SUBSANACION (INTERVENCION)"
                            analista = sub_int[0]
                    except Exception:
                        pass
                        
                if ubicacion == "EN FLUJO":
                    try:
                        egr_ef = conn.execute(text(f"SELECT usuario_egreso, fecha_egreso FROM mv_{gerencia}_gedos_egreso WHERE id_expediente = :id LIMIT 1"), {"id": id_exp}).fetchone()
                        if egr_ef:
                            ubicacion = "EGRESADO"
                            analista = egr_ef[0]
                            fecha_movimiento = egr_ef[1]
                    except Exception:
                        pass
                        
                if ubicacion == "EN FLUJO":
                    try:
                        egr_ne = conn.execute(text(f"SELECT poseedor_actual, fecha_ultimo_movimiento FROM mv_{gerencia}_egresos_no_efectivos WHERE id_expediente = :id LIMIT 1"), {"id": id_exp}).fetchone()
                        if egr_ne:
                            ubicacion = "EGRESADO (NO EFECTIVO)"
                            analista = egr_ne[0]
                            fecha_movimiento = egr_ne[1]
                    except Exception:
                        pass
            
            if ubicacion == "EN FLUJO":
                try:
                    sql_up = "SELECT destinatario_actual, fecha_ultimo_pase FROM mv_ultimo_pase WHERE id_expediente = :id LIMIT 1"
                    up_row = conn.execute(text(sql_up), {"id": id_exp}).fetchone()
                    if up_row and up_row[0] in [
                        'ARCHIVODGTAL', 'DGIUR-PREARCHIVO', 'DGIUR-SGUI', 'DGROC-ANTECEDENTESRLM', 'DGROC-APTOSGRYCO', 
                        'DGROC-ARCHIVO', 'DGROC-ARI', 'DGROC-CIC', 'DGROC-CONTABLE', 'DGROC-COPIAPLANO', 
                        'DGROC-DCATAT', 'DGROC-DCATDES', 'DGROC-DCATPOL', 'DGROC-DCATRUD', 'DGROC-DCATTIT', 
                        'DGROC-DCG', 'DGROC-DCIDITI', 'DGROC-DCOBAAYFO', 'DGROC-DCOBLEG', 'DGROC-DCOBREG', 
                        'DGROC-DCOBREGD', 'DGROC-DESCARGOS', 'DGROC-DGROCARI', 'DGROC-DGROCDES', 'DGROC-DGROCRRHH', 
                        'DGROC-DTACONT', 'DGROC-DTADES', 'DGROC-DTARPS', 'DGROC-ELEVADORES', 'DGROC-ESPERAINSTALACIONES', 
                        'DGROC-FICHA_PARCELARIA', 'DGROC-GO', 'DGROC-LEGAJOS', 'DGROC-LEGAJOSAUTOMAT', 'DGROC-LEY104', 
                        'DGROC-MESADES', 'DGROC-MESAMIDI', 'DGROC-MESAMIDINST', 'DGROC-MESAMIDINSTINCENDIO', 
                        'DGROC-MESAMIPVO', 'DGROC-OBRASADMIN', 'DGROC-OBRASENCURSO', 'DGROC-OBRASTECNICA', 'DGROC-OBSINCENDIO', 
                        'DGROC-OBSOBRAPREARCHIVO', 'DGROC-OBSPREARCHAYFO', 'DGROC-OBSREGISTRO', 'DGROC-PENDIENTESDEPAGO', 
                        'DGROC-RECHAZADOSLEGAJOS', 'DGROC-REVISIONCONTABLE', 'DGROC-SEDR', 'DGROC-SEDRI', 'DGROC-SGUI', 
                        'DGROC-TERMICAS', 'DGSOCAI-ARCHIVO', 'MGEYA-ARCHIVO', 'MGEYA-DCG', 'PG-ARCHIVO', 
                        'SECGDU-ARCHIVODESPACHO', 'SECLYT-ARCHIVO', 'SSGDU-ARCHIVODESPACHO', 'SSGU-ARCHIVODESPACHO'
                    ]:
                        ubicacion = "EGRESADO"
                        analista = up_row[0]
                        fecha_movimiento = up_row[1]
                except Exception:
                    pass
            if ubicacion == "EN FLUJO" and not gerencia:
                ubicacion = "FUERA DE TABLERO"

            d_tramitacion = 0
            f_creacion = r.get("fecha_creacion")
            if f_creacion:
                if hasattr(f_creacion, "date"):
                    f_creacion_date = f_creacion.date()
                else:
                    f_creacion_date = datetime.strptime(str(f_creacion)[:10], "%Y-%m-%d").date()
                
                if ubicacion.startswith("EGRESADO") and fecha_movimiento:
                    if hasattr(fecha_movimiento, "date"):
                        f_mov_date = fecha_movimiento.date()
                    else:
                        f_mov_date = datetime.strptime(str(fecha_movimiento)[:10], "%Y-%m-%d").date()
                    d_tramitacion = (f_mov_date - f_creacion_date).days
                else:
                    d_tramitacion = (date.today() - f_creacion_date).days
            
            ficha_estado = ""
            ficha_prioridad = ""
            ficha_row = conn.execute(text("SELECT estado, prioridad FROM expediente_fichas WHERE expediente = :exp"), {"exp": expediente_nro}).fetchone()
            if ficha_row:
                ficha_estado = ficha_row[0] or ""
                ficha_prioridad = ficha_row[1] or ""

            motivo_pase = "Sin Motivo"
            try:
                mot_row = conn.execute(text("SELECT motivo FROM mvw_ee_pases_secgdu WHERE id_expediente = :id ORDER BY fecha DESC LIMIT 1"), {"id": id_exp}).fetchone()
                if mot_row and mot_row[0]:
                    motivo_pase = mot_row[0]
            except Exception:
                pass

            return {
                "id_expediente": id_exp,
                "expediente": expediente_nro,
                "trata": trata,
                "descripcion_trata": r.get("descripcion_trata"),
                "gerencia": gerencia.upper() if gerencia else reparticion,
                "estado": estado,
                "ubicacion": ubicacion,
                "analista": analista or "SIN ASIGNAR",
                "fecha_ultimo_pase": fecha_movimiento.strftime("%Y-%m-%d %H:%M:%S") if fecha_movimiento and hasattr(fecha_movimiento, "strftime") else (str(fecha_movimiento)[:19] if fecha_movimiento else None),
                "fecha_creacion": r.get("fecha_creacion").strftime("%Y-%m-%d %H:%M:%S") if r.get("fecha_creacion") and hasattr(r.get("fecha_creacion"), "strftime") else (str(r.get("fecha_creacion"))[:19] if r.get("fecha_creacion") else None),
                "dias_tramitacion": max(0, d_tramitacion),
                "dias_subsanacion": int(r.get("dias_subsanacion") or 0),
                "cant_subsanaciones": int(r.get("cant_subsanaciones") or 0),
                "dias_stock": int(r.get("dias_stock") or 0),
                "ficha_estado": ficha_estado,
                "ficha_prioridad": ficha_prioridad,
                "motivo_pase": motivo_pase,
                "trata_en_tablero": (ubicacion != "FUERA DE TABLERO")
            }
    except Exception as e:
        logger.error(f"Error in get_expediente_detalle: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/expediente/buscar")
async def buscar_expediente(
    anio: str,
    numero: str,
    reparticion: str,
    current_user: User = Depends(get_current_user)
):
    try:
        clean_num = numero.lstrip('0') or '0'
        pattern1 = f"EX-{anio}-{numero}-%-{reparticion}"
        pattern2 = f"EX-{anio}-{clean_num}-%-{reparticion}"
        
        with engine.connect() as conn:
            sql = """
                SELECT id_expediente, expediente, trata, descripcion_trata, estado, fecha_creacion,
                       COALESCE((
                           SELECT 
                               CASE 
                                   WHEN COUNT(*) > 20 THEN 0
                                   ELSE SUM(
                                       CASE 
                                           WHEN fecha_alta IS NULL OR fecha_alta < '2015-01-01'::date THEN 0
                                           WHEN fecha_cierre IS NOT NULL THEN (fecha_cierre::date - fecha_alta::date)
                                           ELSE (CURRENT_DATE - fecha_alta::date)
                                       END
                                   )
                               END
                           FROM (
                               SELECT DISTINCT fecha_alta, fecha_cierre
                               FROM mvw_ee_actividades_secgdu
                               WHERE id_expediente = vw_expedientes_maestro.id_expediente
                                 AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                           ) t
                       ), 0) AS dias_subsanacion,
                       COALESCE((
                           SELECT 
                               CASE 
                                   WHEN COUNT(*) > 20 THEN 0
                                   ELSE COUNT(*)
                               END
                           FROM (
                               SELECT DISTINCT fecha_alta, fecha_cierre
                               FROM mvw_ee_actividades_secgdu
                               WHERE id_expediente = vw_expedientes_maestro.id_expediente
                                 AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                           ) t
                       ), 0) AS cant_subsanaciones,
                       COALESCE((
                           SELECT dias_stock 
                           FROM mvw_stock_actual_detalle 
                           WHERE id_expediente = vw_expedientes_maestro.id_expediente 
                           LIMIT 1
                       ), 0) AS dias_stock
                FROM vw_expedientes_maestro
                WHERE expediente LIKE :pattern1 OR expediente LIKE :pattern2
            """
            res = conn.execute(text(sql), {
                "pattern1": pattern1,
                "pattern2": pattern2
            }).fetchall()
            if not res:
                return []
            
            expedientes = []
            for row in res:
                r = row._mapping
                id_exp = r.get("id_expediente")
                trata = r.get("trata")
                expediente_nro = r.get("expediente")
                estado = r.get("estado")
                
                gerencia = None
                trata_upper = trata.strip().upper() if trata else ""
                trata_overrides = {
                    "MDUG3001A": "etapa_proyecto",
                    "MDUG0104A": "etapa_proyecto",
                    "MDUG1501J": "etapa_proyecto",
                    "MDUG0142A": "etapa_proyecto",
                    "MDUG4003A": "etapa_proyecto"
                }
                
                if trata_upper in trata_overrides:
                    gerencia = trata_overrides[trata_upper]
                else:
                    for g, config in TRAMITES_CONFIG.items():
                        if trata_upper in config:
                            gerencia = g
                            break
                
                ubicacion = "EN FLUJO"
                analista = None
                fecha_movimiento = None
                
                if gerencia:
                    try:
                        sp = conn.execute(text(f"""
                            SELECT analista, fecha_recepcion_analista 
                            FROM mv_{gerencia}_stock_propio 
                            WHERE id_expediente = :id LIMIT 1
                        """), {"id": id_exp}).fetchone()
                        if sp:
                            ubicacion = "STOCK PROPIO"
                            analista = sp[0]
                            fecha_movimiento = sp[1]
                    except Exception:
                        pass
                        
                    if ubicacion == "EN FLUJO":
                        try:
                            sub = conn.execute(text(f"""
                                SELECT analista, fecha_recepcion_analista 
                                FROM mv_{gerencia}_subsanaciones 
                                WHERE id_expediente = :id LIMIT 1
                            """), {"id": id_exp}).fetchone()
                            if sub:
                                ubicacion = "SUBSANACION"
                                analista = sub[0]
                                fecha_movimiento = sub[1]
                        except Exception:
                            pass
                            
                    if ubicacion == "EN FLUJO":
                        try:
                            sp_int = conn.execute(text(f"""
                                SELECT analista 
                                FROM mv_{gerencia}_intervenciones_stock 
                                WHERE id_expediente = :id LIMIT 1
                            """), {"id": id_exp}).fetchone()
                            if sp_int:
                                ubicacion = "STOCK PROPIO (INTERVENCION)"
                                analista = sp_int[0]
                        except Exception:
                            pass
                            
                    if ubicacion == "EN FLUJO":
                        try:
                            sub_int = conn.execute(text(f"""
                                SELECT analista 
                                FROM mv_{gerencia}_intervenciones_subs 
                                WHERE id_expediente = :id LIMIT 1
                            """), {"id": id_exp}).fetchone()
                            if sub_int:
                                ubicacion = "SUBSANACION (INTERVENCION)"
                                analista = sub_int[0]
                        except Exception:
                            pass
                            
                    if ubicacion == "EN FLUJO":
                        try:
                            egr_ef = conn.execute(text(f"""
                                SELECT usuario_egreso, fecha_egreso 
                                FROM mv_{gerencia}_gedos_egreso 
                                WHERE id_expediente = :id LIMIT 1
                            """), {"id": id_exp}).fetchone()
                            if egr_ef:
                                ubicacion = "EGRESADO"
                                analista = egr_ef[0]
                                fecha_movimiento = egr_ef[1]
                        except Exception:
                            pass
                            
                    if ubicacion == "EN FLUJO":
                        try:
                            egr_ne = conn.execute(text(f"""
                                SELECT poseedor_actual, fecha_ultimo_movimiento 
                                FROM mv_{gerencia}_egresos_no_efectivos 
                                WHERE id_expediente = :id LIMIT 1
                            """), {"id": id_exp}).fetchone()
                            if egr_ne:
                                ubicacion = "EGRESADO (NO EFECTIVO)"
                                analista = egr_ne[0]
                                fecha_movimiento = egr_ne[1]
                        except Exception:
                            pass
                
                d_tramitacion = 0
                f_creacion = r.get("fecha_creacion")
                if f_creacion:
                    if hasattr(f_creacion, "date"):
                        f_creacion_date = f_creacion.date()
                    else:
                        f_creacion_date = datetime.strptime(str(f_creacion)[:10], "%Y-%m-%d").date()
                    
                    if ubicacion.startswith("EGRESADO") and fecha_movimiento:
                        if hasattr(fecha_movimiento, "date"):
                            f_mov_date = fecha_movimiento.date()
                        else:
                            f_mov_date = datetime.strptime(str(fecha_movimiento)[:10], "%Y-%m-%d").date()
                        d_tramitacion = (f_mov_date - f_creacion_date).days
                    else:
                        d_tramitacion = (date.today() - f_creacion_date).days

                expedientes.append({
                    "id_expediente": id_exp,
                    "expediente": expediente_nro,
                    "trata": trata,
                    "descripcion_trata": r.get("descripcion_trata"),
                    "gerencia": gerencia.upper() if gerencia else reparticion,
                    "estado": estado,
                    "ubicacion": ubicacion,
                    "analista": analista or "SIN ASIGNAR",
                    "fecha_ultimo_pase": fecha_movimiento.strftime("%Y-%m-%d %H:%M:%S") if fecha_movimiento and hasattr(fecha_movimiento, "strftime") else (str(fecha_movimiento)[:19] if fecha_movimiento else None),
                    "fecha_creacion": r.get("fecha_creacion").strftime("%Y-%m-%d %H:%M:%S") if r.get("fecha_creacion") and hasattr(r.get("fecha_creacion"), "strftime") else (str(r.get("fecha_creacion"))[:19] if r.get("fecha_creacion") else None),
                    "dias_tramitacion": max(0, d_tramitacion),
                    "dias_subsanacion": int(r.get("dias_subsanacion") or 0),
                    "cant_subsanaciones": int(r.get("cant_subsanaciones") or 0),
                    "dias_stock": int(r.get("dias_stock") or 0)
                })
            return expedientes
    except Exception as e:
        logger.error(f"Error en buscar_expediente: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/expediente/buscar_avanzado")
async def buscar_expediente_avanzado(
    data: AdvancedSearchRequest,
    current_user: User = Depends(get_current_user)
):
    try:
        conjunction = data.conjunction.upper()
        if conjunction not in ["AND", "OR"]:
            raise HTTPException(status_code=400, detail="Conjunción inválida. Debe ser AND u OR.")
            
        field_mapping = {
            "analista": "analista_actual",
            "dias_stock": "dias_stock",
            "gerencia": "gerencia",
            "trata": "trata",
            "is_subs": "is_subs"
        }
        
        op_mapping = {
            "eq": "=",
            "ne": "!=",
            "gt": ">",
            "gte": ">=",
            "lt": "<",
            "lte": "<=",
            "like": "LIKE"
        }

        where_clauses = []
        params = {}
        
        for i, rule in enumerate(data.rules):
            field = rule.field.lower()
            operator = rule.operator.lower()
            val = rule.value
            
            if field not in field_mapping:
                raise HTTPException(status_code=400, detail=f"Campo de búsqueda no permitido: {field}")
            if operator not in op_mapping:
                raise HTTPException(status_code=400, detail=f"Operador no permitido: {operator}")
                
            db_field = field_mapping[field]
            db_op = op_mapping[operator]
            param_name = f"val_{i}"
            
            if operator == "like":
                val = f"%{val}%"
                
            if field == "dias_stock":
                try:
                    val = int(val)
                except ValueError:
                    raise HTTPException(status_code=400, detail="El valor para dias_stock debe ser un número entero.")
            elif field == "is_subs":
                try:
                    val = int(val)
                except ValueError:
                    raise HTTPException(status_code=400, detail="El valor para is_subs debe ser 0 o 1.")
            else:
                val = str(val)
                
            where_clauses.append(f"{db_field} {db_op} :{param_name}")
            params[param_name] = val
            
        if not where_clauses:
            return []
            
        where_sql = f" {conjunction} ".join(where_clauses)
        
        sql = f"""
            SELECT id_expediente, expediente, trata, gerencia, is_subs, analista_actual as analista, dias_stock,
                   fecha_ing, fecha_ultimo_pase,
                    descripcion_trata,
                    estado,
                    fecha_creacion,
                   COALESCE((
                       SELECT 
                           CASE 
                               WHEN COUNT(*) > 20 THEN 0
                               ELSE SUM(
                                   CASE 
                                       WHEN fecha_alta IS NULL OR fecha_alta < '2015-01-01'::date THEN 0
                                       WHEN fecha_cierre IS NOT NULL THEN (fecha_cierre::date - fecha_alta::date)
                                       ELSE (CURRENT_DATE - fecha_alta::date)
                                   END
                               )
                           END
                       FROM (
                           SELECT DISTINCT fecha_alta, fecha_cierre
                           FROM mvw_ee_actividades_secgdu
                           WHERE id_expediente = mvw_stock_actual_detalle.id_expediente
                             AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                       ) t
                   ), 0) AS dias_subsanacion,
                   COALESCE((
                       SELECT 
                           CASE 
                               WHEN COUNT(*) > 20 THEN 0
                               ELSE COUNT(*)
                           END
                       FROM (
                           SELECT DISTINCT fecha_alta, fecha_cierre
                           FROM mvw_ee_actividades_secgdu
                           WHERE id_expediente = mvw_stock_actual_detalle.id_expediente
                             AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                       ) t
                   ), 0) AS cant_subsanaciones
            FROM mvw_stock_actual_detalle
            WHERE {where_sql}
        """
        
        with engine.connect() as conn:
            res = conn.execute(text(sql), params).fetchall()
            expedientes = []
            for row in res:
                r = row._mapping
                id_exp = r.get("id_expediente")
                expediente_nro = r.get("expediente")
                trata = r.get("trata")
                gerencia = r.get("gerencia")
                is_subs = r.get("is_subs")
                analista = r.get("analista")
                dias_stock = r.get("dias_stock")
                fecha_ing = r.get("fecha_ing")
                fecha_ultimo_pase = r.get("fecha_ultimo_pase")
                descripcion_trata = r.get("descripcion_trata")
                estado = r.get("estado")
                fecha_creacion = r.get("fecha_creacion")
                
                if is_subs == 1:
                    ubicacion = "SUBSANACION"
                else:
                    ubicacion = "STOCK PROPIO"
                    
                if gerencia:
                    trata_codes = list(TRAMITES_CONFIG.get(gerencia, {}).keys())
                    is_official = trata in [t for t in trata_codes if t != 'INTERVENCIONES']
                    if not is_official:
                        ubicacion += " (INTERVENCION)"
                
                d_tramitacion = 0
                f_creacion = r.get("fecha_creacion")
                if f_creacion:
                    if hasattr(f_creacion, "date"):
                        f_creacion_date = f_creacion.date()
                    else:
                        f_creacion_date = datetime.strptime(str(f_creacion)[:10], "%Y-%m-%d").date()
                    d_tramitacion = (date.today() - f_creacion_date).days

                expedientes.append({
                    "id_expediente": id_exp,
                    "expediente": expediente_nro,
                    "trata": trata,
                    "descripcion_trata": descripcion_trata,
                    "gerencia": gerencia.upper() if gerencia else "-",
                    "estado": estado,
                    "ubicacion": ubicacion,
                    "analista": analista or "SIN ASIGNAR",
                    "fecha_ultimo_pase": fecha_ultimo_pase.strftime("%Y-%m-%d %H:%M:%S") if fecha_ultimo_pase and hasattr(fecha_ultimo_pase, "strftime") else (str(fecha_ultimo_pase)[:19] if fecha_ultimo_pase else None),
                    "fecha_creacion": fecha_creacion.strftime("%Y-%m-%d %H:%M:%S") if fecha_creacion and hasattr(fecha_creacion, "strftime") else (str(fecha_creacion)[:19] if fecha_creacion else None),
                    "dias_tramitacion": max(0, d_tramitacion),
                    "dias_subsanacion": int(r.get("dias_subsanacion") or 0),
                    "cant_subsanaciones": int(r.get("cant_subsanaciones") or 0),
                    "dias_stock": int(r.get("dias_stock") or 0)
                })
            return expedientes
    except Exception as e:
        logger.error(f"Error en buscar_expediente_avanzado: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- Endpoints de Favoritos ---

@router.post("/api/expediente/favorito")
async def add_favorito(data: FavoriteRequest, current_user: User = Depends(get_current_user)):
    try:
        clean_exp = normalize_expediente(data.expediente)
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO user_favorites (username, expediente, folder_id)
                VALUES (:u, :exp, :f_id)
                ON CONFLICT (username, expediente) DO UPDATE SET folder_id = EXCLUDED.folder_id
            """), {"u": current_user.username, "exp": clean_exp, "f_id": data.folder_id})
        return {"status": "ok", "message": "Expediente agregado a favoritos"}
    except Exception as e:
        logger.error(f"Error agregando favorito: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/api/expediente/favorito/{expediente}")
async def remove_favorito(expediente: str, current_user: User = Depends(get_current_user)):
    try:
        clean_exp = normalize_expediente(expediente)
        with engine.begin() as conn:
            conn.execute(text("""
                DELETE FROM user_favorites 
                WHERE username = :u AND expediente = :exp
            """), {"u": current_user.username, "exp": clean_exp})
        return {"status": "ok", "message": "Expediente removido de favoritos"}
    except Exception as e:
        logger.error(f"Error eliminando favorito: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/expediente/favoritos")
async def get_favoritos(current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            sql = """
                SELECT 
                    f.expediente,
                    f.folder_id,
                    et.id_expediente,
                    et.trata,
                    et.descripcion_trata,
                    et.estado,
                    et.fecha_creacion,
                    sad.analista_actual as analista,
                    sad.dias_stock,
                    sad.gerencia,
                    sad.is_subs,
                    sad.fecha_ultimo_pase,
                    0 AS dias_subsanacion,
                    0 AS cant_subsanaciones,
                    (SELECT COUNT(*) FROM user_favorite_notes WHERE username = f.username AND expediente = f.expediente) AS cant_notes,
                    (SELECT note_text FROM user_favorite_notes WHERE username = f.username AND expediente = f.expediente ORDER BY created_at DESC LIMIT 1) AS ultima_nota_favorito,
                    ef.direccion AS ficha_direccion,
                    ef.responsable AS ficha_responsable,
                    u_resp.full_name AS ficha_responsable_name,
                    ef.estado AS ficha_estado,
                    ef.prioridad AS ficha_prioridad,
                    ef.proxima_reunion AS ficha_proxima_reunion,
                    (SELECT note_text FROM expediente_ficha_internal_notes WHERE expediente = f.expediente ORDER BY created_at DESC LIMIT 1) AS ficha_notes_internas,
                    (SELECT u.full_name FROM expediente_ficha_internal_notes n LEFT JOIN auth_users u ON n.username = u.username WHERE n.expediente = f.expediente ORDER BY n.created_at DESC LIMIT 1) AS ficha_notes_internas_author,
                    (SELECT n.created_at FROM expediente_ficha_internal_notes n WHERE n.expediente = f.expediente ORDER BY n.created_at DESC LIMIT 1) AS ficha_notes_internas_date
                FROM user_favorites f
                LEFT JOIN vw_expedientes_maestro et ON et.expediente = f.expediente
                LEFT JOIN mvw_stock_actual_detalle sad ON sad.id_expediente = et.id_expediente
                LEFT JOIN expediente_fichas ef ON ef.expediente = f.expediente
                LEFT JOIN auth_users u_resp ON u_resp.username = ef.responsable
                WHERE f.username = :username
                ORDER BY f.created_at DESC
            """
            
            res = conn.execute(text(sql), {"username": current_user.username}).fetchall()
            expedientes = []
            for row in res:
                r = row._mapping
                id_exp = r.get("id_expediente")
                expediente_nro = r.get("expediente")
                trata = r.get("trata")
                estado = r.get("estado")
                is_subs = r.get("is_subs")
                analista = r.get("analista")
                fecha_ultimo_pase = r.get("fecha_ultimo_pase")
                fecha_creacion = r.get("fecha_creacion")
                gerencia = r.get("gerencia")
                
                ubicacion = "EN FLUJO"
                if is_subs == 1:
                    ubicacion = "SUBSANACION"
                elif analista:
                    ubicacion = "STOCK PROPIO"
                
                if id_exp and gerencia:
                    try:
                        sp = conn.execute(text(f"SELECT analista FROM mv_{gerencia.lower()}_stock_propio WHERE id_expediente = :id LIMIT 1"), {"id": id_exp}).fetchone()
                        if sp:
                            ubicacion = "STOCK PROPIO"
                            analista = sp[0]
                    except Exception:
                        pass
                        
                    if ubicacion == "EN FLUJO":
                        try:
                            sub = conn.execute(text(f"SELECT analista FROM mv_{gerencia.lower()}_subsanaciones WHERE id_expediente = :id LIMIT 1"), {"id": id_exp}).fetchone()
                            if sub:
                                ubicacion = "SUBSANACION"
                                analista = sub[0]
                        except Exception:
                            pass
                
                d_tramitacion = 0
                if fecha_creacion:
                    if hasattr(fecha_creacion, "date"):
                        f_creacion_date = fecha_creacion.date()
                    else:
                        f_creacion_date = datetime.strptime(str(fecha_creacion)[:10], "%Y-%m-%d").date()
                    d_tramitacion = (date.today() - f_creacion_date).days
                
                expedientes.append({
                    "id_expediente": id_exp,
                    "expediente": expediente_nro,
                    "folder_id": r.get("folder_id"),
                    "trata": trata,
                    "descripcion_trata": r.get("descripcion_trata") or "S/D",
                    "gerencia": gerencia.upper() if gerencia else "-",
                    "estado": estado or "DESCONOCIDO",
                    "ubicacion": ubicacion,
                    "analista": analista or "SIN ASIGNAR",
                    "fecha_ultimo_pase": fecha_ultimo_pase.strftime("%Y-%m-%d %H:%M:%S") if fecha_ultimo_pase and hasattr(fecha_ultimo_pase, "strftime") else (str(fecha_ultimo_pase)[:19] if fecha_ultimo_pase else None),
                    "fecha_creacion": fecha_creacion.strftime("%Y-%m-%d %H:%M:%S") if fecha_creacion and hasattr(fecha_creacion, "strftime") else (str(fecha_creacion))[:19] if fecha_creacion else None,
                    "dias_tramitacion": max(0, d_tramitacion),
                    "dias_subsanacion": int(r.get("dias_subsanacion") or 0),
                    "cant_subsanaciones": int(r.get("cant_subsanaciones") or 0),
                    "dias_stock": int(r.get("dias_stock") or 0),
                    "cant_notas": int(r.get("cant_notas") or 0),
                    "ficha_direccion": r.get("ficha_direccion") or "",
                    "ficha_responsable": r.get("ficha_responsable") or "",
                    "ficha_responsable_name": r.get("ficha_responsable_name") or r.get("ficha_responsable") or "",
                    "ficha_estado": r.get("ficha_estado") or "",
                    "ficha_prioridad": r.get("ficha_prioridad") or "",
                    "ficha_proxima_reunion": bool(r.get("ficha_proxima_reunion")),
                    "ficha_notas_internas": r.get("ficha_notas_internas") or "",
                    "ficha_notas_internas_author": r.get("ficha_notas_internas_author") or "",
                    "ficha_notas_internas_date": r.get("ficha_notas_internas_date").strftime("%Y-%m-%d %H:%M:%S") if r.get("ficha_notas_internas_date") and hasattr(r.get("ficha_notas_internas_date"), "strftime") else (str(r.get("ficha_notas_internas_date"))[:19] if r.get("ficha_notas_internas_date") else ""),
                    "ultima_nota_favorito": r.get("ultima_nota_favorito") or ""
                })
            return expedientes
    except Exception as e:
        logger.error(f"Error listando favoritos: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/expediente/favoritos/carpetas")
async def get_favoritos_carpetas(current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            sql = """
                SELECT 
                    uf.id, 
                    uf.name,
                    (SELECT COUNT(*) FROM user_favorites WHERE folder_id = uf.id AND username = :u) as count
                FROM user_favorite_folders uf
                WHERE uf.username = :u
                ORDER BY uf.name ASC
            """
            res = conn.execute(text(sql), {"u": current_user.username}).fetchall()
            return [dict(r._mapping) for r in res]
    except Exception as e:
        logger.error(f"Error listando carpetas: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/expediente/favoritos/carpetas")
async def create_favorito_carpeta(data: FolderCreateRequest, current_user: User = Depends(get_current_user)):
    try:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO user_favorite_folders (username, name)
                VALUES (:u, :name)
                ON CONFLICT (username, name) DO NOTHING
            """), {"u": current_user.username, "name": data.name})
        return {"status": "ok", "message": "Carpeta creada exitosamente"}
    except Exception as e:
        logger.error(f"Error creando carpeta: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/api/expediente/favoritos/carpetas/{folder_id}")
async def delete_favorito_carpeta(folder_id: int, current_user: User = Depends(get_current_user)):
    try:
        with engine.begin() as conn:
            conn.execute(text("""
                DELETE FROM user_favorite_folders
                WHERE id = :fid AND username = :u
            """), {"fid": folder_id, "u": current_user.username})
        return {"status": "ok", "message": "Carpeta de favoritos eliminada"}
    except Exception as e:
        logger.error(f"Error eliminando carpeta: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/api/expediente/favorito/mover")
async def move_favorito(data: MoveFavoriteRequest, current_user: User = Depends(get_current_user)):
    try:
        clean_exp = normalize_expediente(data.expediente)
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE user_favorites
                SET folder_id = :fid
                WHERE username = :u AND expediente = :exp
            """), {"fid": data.folder_id, "u": current_user.username, "exp": clean_exp})
        return {"status": "ok", "message": "Favorito movido exitosamente"}
    except Exception as e:
        logger.error(f"Error moviendo favorito: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/expediente/favorito/{expediente}/notas")
async def get_favorito_notes(expediente: str, current_user: User = Depends(get_current_user)):
    try:
        clean_exp = normalize_expediente(expediente)
        with engine.connect() as conn:
            sql = """
                SELECT 
                    n.id, 
                    n.note_text, 
                    n.created_at,
                    n.username,
                    u.full_name as author_name,
                    u.sector as author_sector
                FROM user_favorite_notes n
                LEFT JOIN auth_users u ON n.username = u.username
                WHERE n.expediente = :exp
                ORDER BY n.created_at DESC
            """
            res = conn.execute(text(sql), {"exp": clean_exp}).fetchall()
            return [{
                "id": r[0],
                "note_text": r[1],
                "created_at": r[2].strftime("%Y-%m-%d %H:%M:%S") if r[2] and hasattr(r[2], "strftime") else str(r[2])[:19],
                "username": r[3],
                "author_name": r[4] or r[3],
                "author_sector": r[5] or "-",
                "is_owner": r[3] == current_user.username
            } for r in res]
    except Exception as e:
        logger.error(f"Error listando notas: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/expediente/favorito/{expediente}/notas")
async def create_favorito_nota(expediente: str, data: FavoriteNoteRequest, current_user: User = Depends(get_current_user)):
    try:
        clean_exp = normalize_expediente(expediente)
        with engine.begin() as conn:
            fav = conn.execute(text("""
                SELECT 1 FROM user_favorites WHERE username = :u AND expediente = :exp
            """), {"u": current_user.username, "exp": clean_exp}).fetchone()
            if not fav:
                raise HTTPException(status_code=400, detail="El expediente debe estar agregado a favoritos para poder añadirle notas.")
            
            conn.execute(text("""
                INSERT INTO user_favorite_notes (username, expediente, note_text)
                VALUES (:u, :exp, :note)
            """), {"u": current_user.username, "exp": clean_exp, "note": data.note_text})
        return {"status": "ok", "message": "Nota guardada exitosamente"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creando nota: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/api/expediente/favorito/notas/{note_id}")
async def delete_favorito_nota(note_id: int, current_user: User = Depends(get_current_user)):
    try:
        with engine.begin() as conn:
            conn.execute(text("""
                DELETE FROM user_favorite_notes
                WHERE id = :nid AND username = :u
            """), {"nid": note_id, "u": current_user.username})
        return {"status": "ok", "message": "Nota eliminada exitosamente"}
    except Exception as e:
        logger.error(f"Error eliminando nota: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- Endpoints de Ficha de Expediente ---

@router.get("/api/usuarios-tablero")
async def list_usuarios_tablero(current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            result = conn.execute(text("SELECT username, full_name FROM auth_users ORDER BY full_name"))
            return [{"username": r.username, "full_name": r.full_name or r.username} for r in result]
    except Exception as e:
        logger.error(f"Error listando usuarios tablero: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/expediente/ficha/{expediente}")
async def get_expediente_ficha(expediente: str, current_user: User = Depends(get_current_user)):
    try:
        clean_exp = normalize_expediente(expediente)
        with engine.connect() as conn:
            row = conn.execute(text("""
                SELECT direccion, notas_internas, responsable, estado, prioridad, proxima_reunion
                FROM expediente_fichas
                WHERE expediente = :exp
            """), {"exp": clean_exp}).fetchone()
            
            if row:
                return {
                    "direccion": row[0] or "",
                    "notes_internas": row[1] or "",
                    "responsable": row[2] or "",
                    "estado": row[3] or "",
                    "prioridad": row[4] or "",
                    "proxima_reunion": bool(row[5])
                }
            else:
                return {
                    "direccion": "",
                    "notas_internas": "",
                    "responsable": "",
                    "estado": "",
                    "prioridad": "",
                    "proxima_reunion": False
                }
    except Exception as e:
        logger.error(f"Error obteniendo ficha: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/expediente/ficha/{expediente}/notas_internas")
async def get_ficha_notas_internas(expediente: str, current_user: User = Depends(get_current_user)):
    try:
        clean_exp = normalize_expediente(expediente)
        with engine.connect() as conn:
            sql = """
                SELECT 
                    n.id, 
                    n.note_text, 
                    n.created_at,
                    n.username,
                    u.full_name as author_name
                FROM expediente_ficha_internal_notes n
                LEFT JOIN auth_users u ON n.username = u.username
                WHERE n.expediente = :exp
                ORDER BY n.created_at DESC
            """
            res = conn.execute(text(sql), {"exp": clean_exp}).fetchall()
            return [{
                "id": r[0],
                "note_text": r[1],
                "created_at": r[2].strftime("%Y-%m-%d %H:%M:%S") if r[2] and hasattr(r[2], "strftime") else str(r[2])[:19],
                "username": r[3],
                "author_name": r[4] or r[3],
                "is_owner": r[3] == current_user.username or current_user.role.lower() in ['admin', 'administrador']
            } for r in res]
    except Exception as e:
        logger.error(f"Error listando notas internas: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/api/expediente/ficha/nota/{note_id}")
async def edit_ficha_internal_note(note_id: int, data: FichaInternalNoteEditRequest, current_user: User = Depends(get_current_user)):
    try:
        with engine.begin() as conn:
            note = conn.execute(text("SELECT username FROM expediente_ficha_internal_notes WHERE id = :nid"), {"nid": note_id}).fetchone()
            if not note:
                raise HTTPException(status_code=404, detail="Nota no encontrada")
            if note[0] != current_user.username and current_user.role.lower() not in ['admin', 'administrador']:
                raise HTTPException(status_code=403, detail="No tienes permisos para editar esta nota")
                
            conn.execute(text("""
                UPDATE expediente_ficha_internal_notes
                SET note_text = :note
                WHERE id = :nid
            """), {"nid": note_id, "note": data.note_text})
        return {"status": "ok", "message": "Nota actualizada exitosamente"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error editando nota de ficha: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/api/expediente/ficha/nota/{note_id}")
async def delete_ficha_internal_note(note_id: int, current_user: User = Depends(get_current_user)):
    try:
        with engine.begin() as conn:
            note = conn.execute(text("SELECT username FROM expediente_ficha_internal_notes WHERE id = :nid"), {"nid": note_id}).fetchone()
            if not note:
                raise HTTPException(status_code=404, detail="Nota no encontrada")
            if note[0] != current_user.username and current_user.role.lower() not in ['admin', 'administrador']:
                raise HTTPException(status_code=403, detail="No tienes permisos para eliminar esta nota")
                
            conn.execute(text("""
                DELETE FROM expediente_ficha_internal_notes
                WHERE id = :nid
            """), {"nid": note_id})
        return {"status": "ok", "message": "Nota eliminada exitosamente"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error eliminando nota de ficha: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/expediente/ficha/{expediente}")
async def save_expediente_ficha(expediente: str, data: FichaEditRequest, current_user: User = Depends(get_current_user)):
    try:
        clean_exp = normalize_expediente(expediente)
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO expediente_fichas (expediente, direccion, responsable, estado, prioridad, proxima_reunion, updated_at)
                VALUES (:exp, :dir, :resp, :est, :prio, :prox, CURRENT_TIMESTAMP)
                ON CONFLICT (expediente) DO UPDATE SET
                    direccion = EXCLUDED.direccion,
                    responsable = EXCLUDED.responsable,
                    estado = EXCLUDED.estado,
                    prioridad = EXCLUDED.prioridad,
                    proxima_reunion = EXCLUDED.proxima_reunion,
                    updated_at = CURRENT_TIMESTAMP
            """), {
                "exp": clean_exp,
                "dir": data.direccion,
                "resp": data.responsable,
                "est": data.estado,
                "prio": data.prioridad,
                "prox": data.proxima_reunion
            })
            
            if data.notas_internas and data.notas_internas.strip():
                conn.execute(text("""
                    INSERT INTO expediente_ficha_internal_notes (expediente, username, note_text)
                    VALUES (:exp, :username, :notes)
                """), {
                    "exp": clean_exp,
                    "username": current_user.username,
                    "notes": data.notas_internas.strip()
                })
        return {"status": "ok", "message": "Ficha de expediente guardada"}
    except Exception as e:
        logger.error(f"Error guardando ficha: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- Endpoints de Reportes y Subsanaciones Especiales ---

@router.get("/api/reporte/subsanaciones")
async def get_subsanaciones_report(
    gerencia: Optional[str] = 'ALL',
    current_user: User = Depends(get_current_user)
):
    from cache_utils import cached_response, set_cache

    g_param = gerencia.lower() if gerencia else 'all'
    if g_param == 'conforme':
        g_param = 'regularizacion'

    _ck = f"subsanaciones_{g_param}"
    hit, data = cached_response(_ck, ttl_seconds=120)
    if hit:
        return data

    gerencias_to_query = []
    if g_param != 'all':
        if g_param not in TRAMITES_CONFIG:
            raise HTTPException(status_code=404, detail=f"Gerencia {gerencia} no encontrada.")
        gerencias_to_query = [g_param]
    else:
        gerencias_to_query = list(TRAMITES_CONFIG.keys())

    records = []
    try:
        with engine.connect() as conn:
            for g in gerencias_to_query:
                sql_trata = f"""
                    WITH exp_total_subs AS (
                        SELECT 
                            u.trata,
                            u.id_expediente,
                            COUNT(*) as cant_subs,
                            SUM(
                                CASE 
                                    WHEN a.fecha_alta IS NULL OR a.fecha_alta < '2015-01-01'::date THEN 0
                                    WHEN a.fecha_cierre IS NOT NULL THEN (a.fecha_cierre::date - a.fecha_alta::date)
                                    ELSE (CURRENT_DATE - a.fecha_alta::date)
                                END
                            ) as dias_subs
                        FROM mv_{g}_universo u
                        INNER JOIN mvw_ee_actividades_secgdu a ON u.id_expediente = a.id_expediente
                        WHERE u.es_trata_propia = TRUE
                          AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                        GROUP BY u.trata, u.id_expediente
                    )
                    SELECT 
                        trata,
                        COUNT(*) as total_expedientes,
                        PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY cant_subs)::numeric as mediana_cant,
                        PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY dias_subs)::numeric as mediana_dias
                    FROM exp_total_subs
                    GROUP BY trata
                """
                sql_analyst = f"""
                    WITH exp_subs AS (
                        SELECT 
                            u.trata,
                            a.usuario_alta as analista,
                            a.id_expediente,
                            COUNT(*) as cant_subs,
                            SUM(
                                CASE 
                                    WHEN a.fecha_alta IS NULL OR a.fecha_alta < '2015-01-01'::date THEN 0
                                    WHEN a.fecha_cierre IS NOT NULL THEN (a.fecha_cierre::date - a.fecha_alta::date)
                                    ELSE (CURRENT_DATE - a.fecha_alta::date)
                                END
                            ) as dias_subs
                        FROM mv_{g}_universo u
                        INNER JOIN mvw_ee_actividades_secgdu a ON u.id_expediente = a.id_expediente
                        WHERE u.es_trata_propia = TRUE
                          AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                        GROUP BY u.trata, a.usuario_alta, a.id_expediente
                    )
                    SELECT 
                        t.trata,
                        t.analista,
                        COALESCE(du.apellido_nombre, t.analista) as analista_nombre,
                        COALESCE(du.codigo_sector_interno, '-') as analista_sector,
                        COUNT(*) as total_expedientes,
                        PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY t.cant_subs)::numeric as mediana_cant,
                        PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY t.dias_subs)::numeric as mediana_dias
                    FROM exp_subs t
                    LEFT JOIN datos_usuario du ON t.analista = du.usuario
                    GROUP BY t.trata, t.analista, du.apellido_nombre, du.codigo_sector_interno
                """
                
                try:
                    trata_rows = conn.execute(text(sql_trata)).fetchall()
                    analyst_rows = conn.execute(text(sql_analyst)).fetchall()
                except Exception as query_err:
                    logger.warning(f"Error querying subsanaciones for gerencia {g}: {query_err}")
                    continue
                
                trata_analysts = {}
                for ar in analyst_rows:
                    ar_dict = ar._mapping
                    t_code = ar_dict["trata"]
                    if t_code not in trata_analysts:
                        trata_analysts[t_code] = []
                    trata_analysts[t_code].append({
                        "analista": ar_dict["analista"],
                        "nombre": ar_dict["analista_nombre"],
                        "sector": ar_dict["analista_sector"],
                        "total_expedientes": int(ar_dict["total_expedientes"] or 0),
                        "mediana_cant": float(ar_dict["mediana_cant"] or 0.0),
                        "mediana_dias": float(ar_dict["mediana_dias"] or 0.0)
                    })
                    
                g_cfg = TRAMITES_CONFIG.get(g, {})
                for tr in trata_rows:
                    tr_dict = tr._mapping
                    t_code = tr_dict["trata"]
                    t_cfg = g_cfg.get(t_code, {})
                    
                    records.append({
                        "gerencia": g,
                        "trata": t_code,
                        "descripcion_trata": t_cfg.get("nombre") or "S/D",
                        "total_expedientes": int(tr_dict["total_expedientes"] or 0),
                        "mediana_cant": float(tr_dict["mediana_cant"] or 0.0),
                        "mediana_dias": float(tr_dict["mediana_dias"] or 0.0),
                        "analistas": trata_analysts.get(t_code, [])
                    })
        set_cache(_ck, records)
        return records
    except Exception as e:
        logger.error(f"Error en reporte/subsanaciones: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/subsanaciones/expedientes")
async def get_subsanaciones_expedientes(
    gerencia: str,
    trata: str,
    analista: Optional[str] = None,
    current_user: User = Depends(get_current_user)
):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
        
    if gerencia_clean not in TRAMITES_CONFIG:
        raise HTTPException(status_code=404, detail=f"Gerencia {gerencia} no encontrada.")
        
    try:
        with engine.connect() as conn:
            sql = f"""
                SELECT 
                    u.expediente AS "EXPEDIENTE",
                    u.trata AS "TRAMITE",
                    u.descripcion_trata AS "DETALLE TRATA",
                    to_char(u.fecha_creacion_ee, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA CREACION",
                    a.usuario_alta as "ANALISTA",
                    COALESCE(du.apellido_nombre, a.usuario_alta) as "ANALISTA_NOMBRE",
                    COUNT(DISTINCT a.fecha_alta) as "CANT SUBSANACIONES",
                    SUM(
                        CASE 
                            WHEN a.fecha_alta IS NULL OR a.fecha_alta < '2015-01-01'::date THEN 0
                            WHEN a.fecha_cierre IS NOT NULL THEN (a.fecha_cierre::date - a.fecha_alta::date)
                            ELSE (CURRENT_DATE - a.fecha_alta::date)
                        END
                    ) as "DIAS SUBSANACION"
                FROM mv_{gerencia_clean}_universo u
                INNER JOIN mvw_ee_actividades_secgdu a ON u.id_expediente = a.id_expediente
                LEFT JOIN datos_usuario du ON a.usuario_alta = du.usuario
                WHERE u.es_trata_propia = TRUE
                  AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                  AND u.trata = :trata
                  AND (:analista IS NULL OR a.usuario_alta = :analista)
                GROUP BY u.expediente, u.trata, u.descripcion_trata, u.fecha_creacion_ee, a.usuario_alta, du.apellido_nombre
                ORDER BY u.expediente
            """
            result = conn.execute(text(sql), {"trata": trata, "analista": analista})
            rows = [dict(row._mapping) for row in result.fetchall()]
            
            mapped_rows = []
            for r in rows:
                mapped_rows.append({
                    "expediente": r["EXPEDIENTE"],
                    "trata": r["TRAMITE"],
                    "descripcion_trata": r["DETALLE TRATA"] or "S/D",
                    "fecha_creacion": r["FECHA CREACION"],
                    "analista": r["ANALISTA_NOMBRE"],
                    "usuario_sade": r["ANALISTA"],
                    "cant_subsanaciones": int(r["CANT SUBSANACIONES"] or 0),
                    "dias_subsanacion": int(r["DIAS SUBSANACION"] or 0)
                })
            return mapped_rows
    except Exception as e:
        logger.error(f"Error en reporte/subsanaciones/expedientes: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- Endpoints de Analytics ---

@router.get("/api/analytics/permisos-obra")
async def get_analytics_permisos_obra(current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            result_monthly = conn.execute(text("""
                SELECT 
                    EXTRACT(YEAR FROM e.fecha_egreso)::int as anio,
                    EXTRACT(MONTH FROM e.fecha_egreso)::int as mes,
                    e.trata,
                    cfg.descripcion_trata,
                    e.usuario_egreso as usuario,
                    COUNT(*) as cant
                FROM public.mv_contable_egresos_efectivos e
                LEFT JOIN public.cfg_gestion_metas cfg 
                  ON cfg.trata_reporte = e.trata 
                 AND cfg.gerencia = 'contable'
                WHERE e.acronimo_egreso = 'IFPDO'
                  AND e.trata IN ('MDUG3001A', 'MDUG1501J', 'MDUG3402A')
                  AND e.fecha_egreso >= '2022-01-01'
                GROUP BY anio, mes, e.trata, cfg.descripcion_trata, e.usuario_egreso
                ORDER BY anio, mes, e.trata;
            """))
            monthly_data = [dict(r._mapping) for r in result_monthly]
            
            result_yearly = conn.execute(text("""
                SELECT 
                    EXTRACT(YEAR FROM fecha_egreso)::int as anio,
                    COUNT(*) as cant
                FROM public.mv_contable_egresos_efectivos
                WHERE acronimo_egreso = 'IFPDO'
                  AND trata IN ('MDUG3001A', 'MDUG1501J', 'MDUG3402A')
                  AND fecha_egreso >= '2022-01-01'
                GROUP BY anio
                ORDER BY anio;
            """))
            yearly_data = [dict(r._mapping) for r in result_yearly]
            
            return {
                "monthly_data": monthly_data,
                "yearly_data": yearly_data
            }
    except Exception as e:
        logger.error(f"Error fetching permisos obra analytics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/analytics/m2-permisados")
async def get_analytics_m2_permisados(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    search: Optional[str] = Query(None),
    comuna: Optional[str] = Query(None),
    barrio: Optional[str] = Query(None),
    tipo_obra: Optional[str] = Query(None),
    tipo_tarea: Optional[str] = Query(None),
    anio: Optional[int] = Query(None),
    categoria: Optional[str] = Query(None), # "construir", "ampliar", "modificar"
    current_user: Optional[User] = Depends(get_current_user_optional)
):
    try:
        page_val = int(page.default) if hasattr(page, 'default') else int(page)
        limit_val = int(limit.default) if hasattr(limit, 'default') else int(limit)
        search_str = str(search).strip() if search and isinstance(search, str) else None
        comuna_str = str(comuna).strip() if comuna and isinstance(comuna, str) else None
        barrio_str = str(barrio).strip() if barrio and isinstance(barrio, str) else None
        tipo_obra_str = str(tipo_obra).strip() if tipo_obra and isinstance(tipo_obra, str) else None
        tipo_tarea_str = str(tipo_tarea).strip() if tipo_tarea and isinstance(tipo_tarea, str) else None
        categoria_str = str(categoria).strip() if categoria and isinstance(categoria, str) else None
        anio_val = anio if isinstance(anio, int) else (int(anio.default) if hasattr(anio, 'default') and isinstance(anio.default, int) else None)

        where_clauses = ["1=1"]
        params = {}
        
        if search_str:
            search_clean = f"%{search_str}%"
            where_clauses.append("(expediente ILIKE :search OR direccion ILIKE :search OR smp ILIKE :search OR matricula_profesional ILIKE :search OR apellido_profesional ILIKE :search)")
            params["search"] = search_clean
            
        if comuna_str:
            where_clauses.append("comuna = :comuna")
            params["comuna"] = comuna_str
            
        if barrio_str:
            where_clauses.append("barrio = :barrio")
            params["barrio"] = barrio_str
            
        if tipo_obra_str:
            where_clauses.append("tipo_obra = :tipo_obra")
            params["tipo_obra"] = tipo_obra_str
            
        if tipo_tarea_str:
            where_clauses.append("tipo_tarea = :tipo_tarea")
            params["tipo_tarea"] = tipo_tarea_str
            
        if isinstance(anio, int) and anio > 0:
            where_clauses.append("EXTRACT(YEAR FROM fecha_creacion_pdo)::int = :anio")
            params["anio"] = anio

        if categoria_str:
            cat_val = categoria_str.lower()
            if cat_val == "construir":
                where_clauses.append("sup_construir > 0")
            elif cat_val == "ampliar":
                where_clauses.append("sup_ampliar > 0")
            elif cat_val == "modificar":
                where_clauses.append("sup_modificar > 0")
            
        where_str = " AND ".join(where_clauses)
        offset = (page_val - 1) * limit_val
        
        with engine.connect() as conn:
            # 1. Total records count
            total_count = conn.execute(text(f"SELECT COUNT(*) FROM public.mvw_m2_permisados WHERE {where_str}"), params).scalar() or 0
            
            # 2. Summary stats
            stats = conn.execute(text(f"""
                SELECT 
                    COALESCE(SUM(sup_construir), 0) as total_construir,
                    COALESCE(SUM(sup_ampliar), 0) as total_ampliar,
                    COALESCE(SUM(sup_modificar), 0) as total_modificar,
                    COALESCE(SUM(sup_demoler), 0) as total_demoler,
                    COALESCE(SUM(sup_terreno), 0) as total_terreno
                FROM public.mvw_m2_permisados
                WHERE {where_str}
            """), params).mappings().fetchone()
            
            # 3. Paginated records
            records_res = conn.execute(text(f"""
                SELECT * FROM public.mvw_m2_permisados
                WHERE {where_str}
                ORDER BY fecha_creacion_pdo DESC, id_expediente DESC
                LIMIT :limit OFFSET :offset
            """), {**params, "limit": limit_val, "offset": offset})
            records = [dict(r._mapping) for r in records_res]
            
            # 4. Barrio chart data (Todos los barrios, ordenados por m2 desc)
            barrio_res = conn.execute(text(f"""
                SELECT 
                    COALESCE(barrio, 'SIN ESPECIFICAR') as barrio,
                    COUNT(DISTINCT id_expediente) as cantidad_expedientes,
                    ROUND(SUM(sup_construir)::numeric, 2) as total_construir,
                    ROUND(SUM(sup_ampliar)::numeric, 2) as total_ampliar,
                    ROUND(SUM(sup_modificar)::numeric, 2) as total_modificar,
                    ROUND((SUM(sup_construir) + SUM(sup_ampliar) + SUM(sup_modificar))::numeric, 2) as total_m2
                FROM public.mvw_m2_permisados
                WHERE {where_str} AND (sup_construir > 0 OR sup_ampliar > 0 OR sup_modificar > 0)
                GROUP BY 1
                ORDER BY total_m2 DESC
            """), params)
            barrio_data = [dict(r._mapping) for r in barrio_res]
            
            # 5. Comuna chart data
            comuna_res = conn.execute(text(f"""
                SELECT 
                    COALESCE(comuna, 'SIN ESPECIFICAR') as comuna,
                    COUNT(DISTINCT id_expediente) as cantidad_expedientes,
                    ROUND(SUM(sup_construir)::numeric, 2) as total_construir,
                    ROUND(SUM(sup_ampliar)::numeric, 2) as total_ampliar,
                    ROUND(SUM(sup_modificar)::numeric, 2) as total_modificar,
                    ROUND((SUM(sup_construir) + SUM(sup_ampliar) + SUM(sup_modificar))::numeric, 2) as total_m2
                FROM public.mvw_m2_permisados
                WHERE {where_str} AND (sup_construir > 0 OR sup_ampliar > 0 OR sup_modificar > 0)
                GROUP BY 1
                ORDER BY total_m2 DESC
            """), params)
            comuna_data = [dict(r._mapping) for r in comuna_res]
            
            # 5b. Evolución mensual de m2 construidos
            if isinstance(anio_val, int) and anio_val > 0:
                monthly_res = conn.execute(text(f"""
                    SELECT 
                        EXTRACT(MONTH FROM fecha_creacion_pdo)::int as mes,
                        ROUND((SUM(sup_construir) + SUM(sup_ampliar) + SUM(sup_modificar))::numeric, 2) as total_m2
                    FROM public.mvw_m2_permisados
                    WHERE {where_str} AND (sup_construir > 0 OR sup_ampliar > 0 OR sup_modificar > 0) AND fecha_creacion_pdo IS NOT NULL
                    GROUP BY 1
                    ORDER BY 1
                """), params)
                monthly_data = [dict(r._mapping) for r in monthly_res]
            else:
                monthly_res = conn.execute(text(f"""
                    SELECT 
                        EXTRACT(YEAR FROM fecha_creacion_pdo)::int as anio,
                        EXTRACT(MONTH FROM fecha_creacion_pdo)::int as mes,
                        ROUND((SUM(sup_construir) + SUM(sup_ampliar) + SUM(sup_modificar))::numeric, 2) as total_m2
                    FROM public.mvw_m2_permisados
                    WHERE {where_str} AND (sup_construir > 0 OR sup_ampliar > 0 OR sup_modificar > 0) AND fecha_creacion_pdo IS NOT NULL
                    GROUP BY 1, 2
                    ORDER BY 1, 2
                """), params)
                monthly_data = [dict(r._mapping) for r in monthly_res]
            
            # 5c. Map points (Todos los puntos que cumplan los filtros para mostrarlos en el mapa)
            map_points_res = conn.execute(text(f"""
                SELECT x, y, expediente, direccion, smp, sup_construir, sup_ampliar, sup_modificar, tipo_obra, tipo_tarea, apellido_profesional, nombre_profesional
                FROM public.mvw_m2_permisados
                WHERE {where_str} AND x IS NOT NULL AND y IS NOT NULL
            """), params)
            map_points = [dict(r._mapping) for r in map_points_res]

            # 5d. Lightweight list of all filtered records to count unique expedientes dynamically
            all_summary_res = conn.execute(text(f"""
                SELECT id_expediente, sup_construir, sup_ampliar, sup_modificar
                FROM public.mvw_m2_permisados
                WHERE {where_str}
            """), params)
            summary_records = [{"id": r[0], "c": float(r[1] or 0), "a": float(r[2] or 0), "m": float(r[3] or 0)} for r in all_summary_res.fetchall()]
            
            # 6. Filters
            filter_comunas = [r[0] for r in conn.execute(text("SELECT DISTINCT comuna FROM public.mvw_m2_permisados WHERE comuna IS NOT NULL AND comuna <> '' ORDER BY 1")).fetchall()]
            filter_barrios = [r[0] for r in conn.execute(text("SELECT DISTINCT barrio FROM public.mvw_m2_permisados WHERE barrio IS NOT NULL AND barrio <> '' ORDER BY 1")).fetchall()]
            filter_obras = [r[0] for r in conn.execute(text("SELECT DISTINCT tipo_obra FROM public.mvw_m2_permisados WHERE tipo_obra IS NOT NULL AND tipo_obra <> '' ORDER BY 1")).fetchall()]
            filter_tareas = [r[0] for r in conn.execute(text("SELECT DISTINCT tipo_tarea FROM public.mvw_m2_permisados WHERE tipo_tarea IS NOT NULL AND tipo_tarea <> '' ORDER BY 1")).fetchall()]
            filter_anios = [int(r[0]) for r in conn.execute(text("SELECT DISTINCT EXTRACT(YEAR FROM fecha_creacion_pdo)::int as anio FROM public.mvw_m2_permisados WHERE fecha_creacion_pdo IS NOT NULL ORDER BY 1 DESC")).fetchall()]
            
            return {
                "total_records": total_count,
                "page": page,
                "limit": limit,
                "summary": {
                    "total_construir": stats["total_construir"],
                    "total_ampliar": stats["total_ampliar"],
                    "total_modificar": stats["total_modificar"],
                    "total_demoler": stats["total_demoler"],
                    "total_terreno": stats["total_terreno"]
                },
                "summary_records": summary_records,
                "records": records,
                "map_points": map_points,
                "charts": {
                    "barrio": barrio_data,
                    "comuna": comuna_data,
                    "evolucion_mensual": monthly_data
                },
                "filters": {
                    "comunas": filter_comunas,
                    "barrios": filter_barrios,
                    "tipos_obra": filter_obras,
                    "tipos_tarea": filter_tareas,
                    "anios": filter_anios
                }
            }
    except Exception as e:
        logger.error(f"Error in m2-permisados analytics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/analytics/m2-permisados/download")
async def download_analytics_m2_permisados(
    search: Optional[str] = Query(None),
    comuna: Optional[str] = Query(None),
    barrio: Optional[str] = Query(None),
    tipo_obra: Optional[str] = Query(None),
    tipo_tarea: Optional[str] = Query(None),
    anio: Optional[int] = Query(None),
    categoria: Optional[str] = Query(None),
    current_user: Optional[User] = Depends(get_current_user_optional)
):
    try:
        where_clauses = ["1=1"]
        params = {}
        
        if search:
            search_clean = f"%{search.strip()}%"
            where_clauses.append("(expediente ILIKE :search OR direccion ILIKE :search OR smp ILIKE :search OR matricula_profesional ILIKE :search OR apellido_profesional ILIKE :search)")
            params["search"] = search_clean
            
        if comuna:
            where_clauses.append("comuna = :comuna")
            params["comuna"] = comuna.strip()
            
        if barrio:
            where_clauses.append("barrio = :barrio")
            params["barrio"] = barrio.strip()
            
        if tipo_obra:
            where_clauses.append("tipo_obra = :tipo_obra")
            params["tipo_obra"] = tipo_obra.strip()

        if tipo_tarea:
            where_clauses.append("tipo_tarea = :tipo_tarea")
            params["tipo_tarea"] = tipo_tarea.strip()

        if anio is not None and anio > 0:
            where_clauses.append("EXTRACT(YEAR FROM fecha_creacion_pdo)::int = :anio")
            params["anio"] = anio

        if categoria:
            cat_val = categoria.strip().lower()
            if cat_val == "construir":
                where_clauses.append("sup_construir > 0")
            elif cat_val == "ampliar":
                where_clauses.append("sup_ampliar > 0")
            elif cat_val == "modificar":
                where_clauses.append("sup_modificar > 0")

        where_str = " AND ".join(where_clauses)



        
        from fastapi.responses import StreamingResponse
        import csv
        import io
        
        def generate_csv():
            output = io.StringIO()
            # Agregar UTF-8 BOM para Excel
            output.write('\ufeff')
            writer = csv.writer(output, delimiter=';')
            # Escribir cabeceras
            writer.writerow([
                "Expediente", "Direccion", "Seccion", "Manzana", "Parcela", "Comuna", "Barrio", "Es UF", "SMP",
                "Uso Particularizado", "Tipo Tarea", "Tipo Obra", "Superficie Terreno", "Superficie Libre",
                "Superficie Existente", "Superficie Demoler", "Superficie Construir", "Superficie Modificar",
                "Superficie Ampliar", "Superficie Plusvalia", "Superficie Anti Reglamentaria", "Profundidad Subsuelos",
                "Cantidad Subsuelos", "Cantidad Pisos", "Altura Metros", "Uso CUR", "Apellido Profesional",
                "Nombre Profesional", "Matricula Profesional", "Plano", "Encomienda Profesional",
                "Comprobante Pagos Derechos", "Informe Dominio", "Fecha Creacion OCD", "Fecha Creacion PDO"
            ])
            yield output.getvalue()
            output.seek(0)
            output.truncate(0)
            
            with engine.connect() as conn:
                res = conn.execute(text(f"""
                    SELECT * FROM public.mvw_m2_permisados
                    WHERE {where_str}
                    ORDER BY fecha_creacion_pdo DESC, id_expediente DESC
                """), params)
                
                for row in res:
                    r = row._mapping
                    writer.writerow([
                        r["expediente"], r["direccion"], r["seccion"], r["manzana"], r["parcela"], r["comuna"], r["barrio"],
                        "SI" if r["es_uf"] else "NO", r["smp"], r["uso_particularizado"], r["tipo_tarea"], r["tipo_obra"],
                        r["sup_terreno"], r["sup_libre"], r["sup_existente"], r["sup_demoler"], r["sup_construir"],
                        r["sup_modificar"], r["sup_ampliar"], r["sup_plusvalia"], r["sup_anti_reglamentaria"],
                        r["profundidad_subsuelos"], r["cantidad_subsuelos"], r["cantidad_pisos"], r["altura_metros"],
                        r["uso_cur"], r["apellido_profesional"], r["nombre_profesional"], r["matricula_profesional"],
                        r["plano"], r["encomienda_profesional"], r["comprobante_pagos_derechos"], r["informe_dominio"],
                        r["fecha_creacion_ocd"], r["fecha_creacion_pdo"]
                    ])
                    yield output.getvalue()
                    output.seek(0)
                    output.truncate(0)
                    
        return StreamingResponse(
            generate_csv(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=m2_permisados.csv"}
        )
    except Exception as e:
        logger.error(f"Error in download m2-permisados: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/analytics/avisos-obra")
async def get_analytics_avisos_obra(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    search: Optional[str] = Query(None),
    comuna: Optional[str] = Query(None),
    barrio: Optional[str] = Query(None),
    acronimo: Optional[str] = Query(None),
    anio: Optional[int] = Query(None),
    current_user: User = Depends(get_current_user)
):
    try:
        page_val = int(page.default) if hasattr(page, 'default') else int(page)
        limit_val = int(limit.default) if hasattr(limit, 'default') else int(limit)
        search_str = str(search).strip() if search and isinstance(search, str) else None
        comuna_str = str(comuna).strip() if comuna and isinstance(comuna, str) else None
        barrio_str = str(barrio).strip() if barrio and isinstance(barrio, str) else None
        acronimo_str = str(acronimo).strip() if acronimo and isinstance(acronimo, str) else None
        anio_val = anio if isinstance(anio, int) else (int(anio.default) if hasattr(anio, 'default') and isinstance(anio.default, int) else None)

        where_clauses = ["1=1"]
        params = {}
        
        if search_str:
            search_clean = f"%{search_str}%"
            where_clauses.append("(expediente ILIKE :search OR documento ILIKE :search OR direccion ILIKE :search OR motivo ILIKE :search)")
            params["search"] = search_clean
            
        if comuna_str:
            where_clauses.append("comuna = :comuna")
            params["comuna"] = comuna_str
            
        if barrio_str:
            where_clauses.append("barrio = :barrio")
            params["barrio"] = barrio_str
            
        if acronimo_str:
            where_clauses.append("acronimo = :acronimo")
            params["acronimo"] = acronimo_str.upper()
            
        if isinstance(anio_val, int) and anio_val > 0:
            where_clauses.append("anio = :anio")
            params["anio"] = anio_val

        where_str = " AND ".join(where_clauses)
        offset = (page_val - 1) * limit_val
        
        with engine.connect() as conn:
            # 1. Total records count
            total_count = conn.execute(text(f"SELECT COUNT(*) FROM public.mvw_avisos_obra WHERE {where_str}"), params).scalar() or 0
            
            # 2. Count by acronym (IFCAO, IFCFP, IFCAC)
            acro_res = conn.execute(text(f"""
                SELECT acronimo, COUNT(*) as cant
                FROM public.mvw_avisos_obra
                WHERE {where_str}
                GROUP BY acronimo
            """), params).fetchall()
            acro_counts = {r[0]: int(r[1]) for r in acro_res}
            
            # 3. Paginated table records
            records_res = conn.execute(text(f"""
                SELECT id_expediente, expediente, documento, acronimo, direccion, barrio, comuna, fecha_asociacion, x, y
                FROM public.mvw_avisos_obra
                WHERE {where_str}
                ORDER BY fecha_asociacion DESC NULLS LAST, id_expediente DESC
                LIMIT :limit OFFSET :offset
            """), {**params, "limit": limit_val, "offset": offset})
            records = [dict(r._mapping) for r in records_res]
            for r in records:
                if r.get("fecha_asociacion"):
                    r["fecha_asociacion"] = str(r["fecha_asociacion"])

            # 4. Chart: Ranking Barrios (Top 15 + summary)
            barrio_res = conn.execute(text(f"""
                SELECT COALESCE(NULLIF(barrio, ''), 'SIN ESPECIFICAR') as b, COUNT(*) as cant
                FROM public.mvw_avisos_obra
                WHERE {where_str}
                GROUP BY 1
                ORDER BY cant DESC
            """), params).fetchall()
            barrio_data = [{"barrio": r[0], "total": int(r[1])} for r in barrio_res]

            # 5. Chart: Comunas
            comuna_res = conn.execute(text(f"""
                SELECT COALESCE(NULLIF(comuna, ''), 'SIN ESPECIFICAR') as c, COUNT(*) as cant
                FROM public.mvw_avisos_obra
                WHERE {where_str}
                GROUP BY 1
                ORDER BY cant DESC
            """), params).fetchall()
            comuna_data = [{"comuna": r[0], "total": int(r[1])} for r in comuna_res]

            # 6. Chart: Evolución mensual
            monthly_res = conn.execute(text(f"""
                SELECT TO_CHAR(fecha_asociacion, 'YYYY-MM') as mes, COUNT(*) as cant
                FROM public.mvw_avisos_obra
                WHERE {where_str} AND fecha_asociacion IS NOT NULL
                GROUP BY mes
                ORDER BY mes ASC
            """), params).fetchall()
            monthly_data = [{"mes": r[0], "total": int(r[1])} for r in monthly_res]

            # 7. Map points (all points with coords)
            map_points_res = conn.execute(text(f"""
                SELECT id_expediente, expediente, documento, acronimo, direccion, barrio, comuna, x, y
                FROM public.mvw_avisos_obra
                WHERE {where_str} AND x IS NOT NULL AND y IS NOT NULL
            """), params)
            map_points = [dict(r._mapping) for r in map_points_res]

            # 8. Available Filters dropdown values
            filter_comunas = [r[0] for r in conn.execute(text("SELECT DISTINCT comuna FROM public.mvw_avisos_obra WHERE comuna IS NOT NULL AND comuna <> '' ORDER BY 1")).fetchall()]
            filter_barrios = [r[0] for r in conn.execute(text("SELECT DISTINCT barrio FROM public.mvw_avisos_obra WHERE barrio IS NOT NULL AND barrio <> '' ORDER BY 1")).fetchall()]
            filter_anios = [int(r[0]) for r in conn.execute(text("SELECT DISTINCT anio FROM public.mvw_avisos_obra WHERE anio IS NOT NULL ORDER BY 1 DESC")).fetchall()]

            return {
                "total_records": total_count,
                "page": page,
                "limit": limit,
                "acronyms": {
                    "IFCAO": acro_counts.get("IFCAO", 0),
                    "IFCFP": acro_counts.get("IFCFP", 0),
                    "IFCAC": acro_counts.get("IFCAC", 0)
                },
                "records": records,
                "map_points": map_points,
                "charts": {
                    "barrio": barrio_data,
                    "comuna": comuna_data,
                    "evolucion_mensual": monthly_data
                },
                "filters": {
                    "comunas": filter_comunas,
                    "barrios": filter_barrios,
                    "anios": filter_anios
                }
            }
    except Exception as e:
        logger.error(f"Error in avisos-obra analytics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/analytics/avisos-obra/download")
async def download_analytics_avisos_obra(
    search: Optional[str] = Query(None),
    comuna: Optional[str] = Query(None),
    barrio: Optional[str] = Query(None),
    acronimo: Optional[str] = Query(None),
    anio: Optional[int] = Query(None),
    current_user: User = Depends(get_current_user)
):
    try:
        where_clauses = ["1=1"]
        params = {}
        
        if search:
            search_clean = f"%{search.strip()}%"
            where_clauses.append("(expediente ILIKE :search OR documento ILIKE :search OR direccion ILIKE :search OR motivo ILIKE :search)")
            params["search"] = search_clean
            
        if comuna:
            where_clauses.append("comuna = :comuna")
            params["comuna"] = comuna.strip()
            
        if barrio:
            where_clauses.append("barrio = :barrio")
            params["barrio"] = barrio.strip()
            
        if acronimo:
            where_clauses.append("acronimo = :acronimo")
            params["acronimo"] = acronimo.strip().upper()
            
        if anio is not None and anio > 0:
            where_clauses.append("anio = :anio")
            params["anio"] = anio

        where_str = " AND ".join(where_clauses)

        def generate_csv():
            output = io.StringIO()
            output.write('\ufeff')
            writer = csv.writer(output, delimiter=';')
            
            writer.writerow([
                "ID Expediente", "Acrónimo", "Expediente", "Documento", "Usuario Creador", "Motivo",
                "Fecha Creación", "Fecha Asociación", "Dirección", "Barrio", "Comuna",
                "Sección", "Manzana", "Parcela", "Coordenada X", "Coordenada Y"
            ])
            yield output.getvalue()
            output.seek(0)
            output.truncate(0)
            
            with engine.connect() as conn:
                res = conn.execute(text(f"""
                    SELECT id_expediente, acronimo, expediente, documento, usuario_creador, motivo,
                           fecha_creacion, fecha_asociacion, direccion, barrio, comuna,
                           seccion, manzana, parcela, x, y
                    FROM public.mvw_avisos_obra
                    WHERE {where_str}
                    ORDER BY fecha_asociacion DESC NULLS LAST, id_expediente DESC
                """), params)
                
                for row in res:
                    r = row._mapping
                    writer.writerow([
                        r["id_expediente"], r["acronimo"], r["expediente"], r["documento"], r["usuario_creador"], r["motivo"],
                        str(r["fecha_creacion"]) if r["fecha_creacion"] else "",
                        str(r["fecha_asociacion"]) if r["fecha_asociacion"] else "",
                        r["direccion"], r["barrio"], r["comuna"], r["seccion"], r["manzana"], r["parcela"],
                        r["x"], r["y"]
                    ])
                    yield output.getvalue()
                    output.seek(0)
                    output.truncate(0)
                    
        return StreamingResponse(
            generate_csv(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=avisos_de_obra.csv"}
        )
    except Exception as e:
        logger.error(f"Error in download avisos-obra: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/analytics/conformes-obra")
async def get_analytics_conformes_obra(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    search: Optional[str] = Query(None),
    comuna: Optional[str] = Query(None),
    barrio: Optional[str] = Query(None),
    acronimo: Optional[str] = Query(None),
    tipo_obra: Optional[str] = Query(None),
    tipo_tarea: Optional[str] = Query(None),
    anio: Optional[int] = Query(None),
    current_user: User = Depends(get_current_user)
):
    try:
        page_val = int(page.default) if hasattr(page, 'default') else int(page)
        limit_val = int(limit.default) if hasattr(limit, 'default') else int(limit)
        search_str = str(search).strip() if search and isinstance(search, str) else None
        comuna_str = str(comuna).strip() if comuna and isinstance(comuna, str) else None
        barrio_str = str(barrio).strip() if barrio and isinstance(barrio, str) else None
        acronimo_str = str(acronimo).strip() if acronimo and isinstance(acronimo, str) else None
        tipo_obra_str = str(tipo_obra).strip() if tipo_obra and isinstance(tipo_obra, str) else None
        tipo_tarea_str = str(tipo_tarea).strip() if tipo_tarea and isinstance(tipo_tarea, str) else None
        anio_val = anio if isinstance(anio, int) else (int(anio.default) if hasattr(anio, 'default') and isinstance(anio.default, int) else None)

        where_clauses = ["1=1"]
        params = {}
        
        if search_str:
            search_clean = f"%{search_str}%"
            where_clauses.append("(expediente ILIKE :search OR documento ILIKE :search OR direccion ILIKE :search OR smp ILIKE :search OR matricula_profesional ILIKE :search OR apellido_profesional ILIKE :search)")
            params["search"] = search_clean
            
        if comuna_str:
            where_clauses.append("comuna = :comuna")
            params["comuna"] = comuna_str
            
        if barrio_str:
            where_clauses.append("barrio = :barrio")
            params["barrio"] = barrio_str

        if acronimo_str:
            where_clauses.append("acronimo = :acronimo")
            params["acronimo"] = acronimo_str.upper()
            
        if tipo_obra_str:
            where_clauses.append("tipo_obra = :tipo_obra")
            params["tipo_obra"] = tipo_obra_str
            
        if tipo_tarea_str:
            where_clauses.append("tipo_tarea = :tipo_tarea")
            params["tipo_tarea"] = tipo_tarea_str
            
        if isinstance(anio_val, int) and anio_val > 0:
            where_clauses.append("EXTRACT(YEAR FROM fecha_creacion)::int = :anio")
            params["anio"] = anio_val

        where_str = " AND ".join(where_clauses)
        offset = (page_val - 1) * limit_val
        
        with engine.connect() as conn:
            # 1. Total records count
            total_count = conn.execute(text(f"SELECT COUNT(*) FROM public.mvw_conformes_obra WHERE {where_str}"), params).scalar() or 0
            
            # 2. Count by acronym (IFPCO, IFROC, IFSMI)
            acro_res = conn.execute(text(f"""
                SELECT acronimo, COUNT(*) as cant
                FROM public.mvw_conformes_obra
                WHERE {where_str}
                GROUP BY acronimo
            """), params).fetchall()
            acro_counts = {r[0]: int(r[1]) for r in acro_res}

            # 3. Summary stats
            stats = conn.execute(text(f"""
                SELECT 
                    COALESCE(SUM(sup_construida), 0) as total_construida,
                    COALESCE(SUM(sup_modificada), 0) as total_modificada,
                    COALESCE(SUM(sup_existente), 0) as total_existente,
                    COALESCE(SUM(sup_total_afectada), 0) as total_afectada,
                    COALESCE(SUM(sup_terreno), 0) as total_terreno
                FROM public.mvw_conformes_obra
                WHERE {where_str}
            """), params).mappings().fetchone()
            
            # 4. Paginated records
            records_res = conn.execute(text(f"""
                SELECT * FROM public.mvw_conformes_obra
                WHERE {where_str}
                ORDER BY fecha_creacion DESC NULLS LAST, id_expediente DESC
                LIMIT :limit OFFSET :offset
            """), {**params, "limit": limit_val, "offset": offset})
            records = [dict(r._mapping) for r in records_res]
            for r in records:
                if r.get("fecha_creacion"):
                    r["fecha_creacion"] = str(r["fecha_creacion"])
            
            # 5. Barrio chart data (ranking por cantidad de trámites y m2)
            barrio_res = conn.execute(text(f"""
                SELECT 
                    COALESCE(barrio, 'SIN ESPECIFICAR') as barrio,
                    COUNT(DISTINCT id_expediente) as cantidad_expedientes,
                    ROUND(SUM(sup_construida)::numeric, 2) as total_construida,
                    ROUND(SUM(sup_modificada)::numeric, 2) as total_modificada,
                    ROUND(SUM(sup_total_afectada)::numeric, 2) as total_m2
                FROM public.mvw_conformes_obra
                WHERE {where_str}
                GROUP BY 1
                ORDER BY cantidad_expedientes DESC, total_m2 DESC
            """), params)
            barrio_data = [dict(r._mapping) for r in barrio_res]
            
            # 6. Comuna chart data
            comuna_res = conn.execute(text(f"""
                SELECT 
                    COALESCE(comuna, 'SIN ESPECIFICAR') as comuna,
                    COUNT(DISTINCT id_expediente) as cantidad_expedientes,
                    ROUND(SUM(sup_construida)::numeric, 2) as total_construida,
                    ROUND(SUM(sup_modificada)::numeric, 2) as total_modificada,
                    ROUND(SUM(sup_total_afectada)::numeric, 2) as total_m2
                FROM public.mvw_conformes_obra
                WHERE {where_str}
                GROUP BY 1
                ORDER BY cantidad_expedientes DESC, total_m2 DESC
            """), params)
            comuna_data = [dict(r._mapping) for r in comuna_res]
            
            # 7. Evolución mensual / anual
            if isinstance(anio_val, int) and anio_val > 0:
                monthly_res = conn.execute(text(f"""
                    SELECT 
                        EXTRACT(MONTH FROM fecha_creacion)::int as mes,
                        COUNT(DISTINCT id_expediente) as cantidad_expedientes,
                        ROUND(SUM(sup_total_afectada)::numeric, 2) as total_m2
                    FROM public.mvw_conformes_obra
                    WHERE {where_str} AND fecha_creacion IS NOT NULL
                    GROUP BY 1
                    ORDER BY 1
                """), params)
                monthly_data = [dict(r._mapping) for r in monthly_res]
            else:
                monthly_res = conn.execute(text(f"""
                    SELECT 
                        EXTRACT(YEAR FROM fecha_creacion)::int as anio,
                        EXTRACT(MONTH FROM fecha_creacion)::int as mes,
                        COUNT(DISTINCT id_expediente) as cantidad_expedientes,
                        ROUND(SUM(sup_total_afectada)::numeric, 2) as total_m2
                    FROM public.mvw_conformes_obra
                    WHERE {where_str} AND fecha_creacion IS NOT NULL
                    GROUP BY 1, 2
                    ORDER BY 1, 2
                """), params)
                monthly_data = [dict(r._mapping) for r in monthly_res]
            
            # 8. Map points (con coordenadas x, y válidas)
            map_points_res = conn.execute(text(f"""
                SELECT x, y, acronimo, expediente, documento, direccion, smp, barrio, comuna, sup_construida, sup_modificada, sup_total_afectada, tipo_obra, tipo_tarea, apellido_profesional, nombre_profesional
                FROM public.mvw_conformes_obra
                WHERE {where_str} AND x IS NOT NULL AND y IS NOT NULL
            """), params)
            map_points = [dict(r._mapping) for r in map_points_res]

            # 9. Summary records lightweight list
            all_summary_res = conn.execute(text(f"""
                SELECT id_expediente, acronimo, sup_construida, sup_modificada, sup_total_afectada
                FROM public.mvw_conformes_obra
                WHERE {where_str}
            """), params)
            summary_records = [{"id": r[0], "acro": r[1], "c": float(r[2] or 0), "m": float(r[3] or 0), "t": float(r[4] or 0)} for r in all_summary_res.fetchall()]
            
            # 10. Filters metadata
            filter_comunas = [r[0] for r in conn.execute(text("SELECT DISTINCT comuna FROM public.mvw_conformes_obra WHERE comuna IS NOT NULL AND comuna <> '' ORDER BY 1")).fetchall()]
            filter_barrios = [r[0] for r in conn.execute(text("SELECT DISTINCT barrio FROM public.mvw_conformes_obra WHERE barrio IS NOT NULL AND barrio <> '' ORDER BY 1")).fetchall()]
            filter_acronimos = [r[0] for r in conn.execute(text("SELECT DISTINCT acronimo FROM public.mvw_conformes_obra WHERE acronimo IS NOT NULL AND acronimo <> '' ORDER BY 1")).fetchall()]
            filter_obras = [r[0] for r in conn.execute(text("SELECT DISTINCT tipo_obra FROM public.mvw_conformes_obra WHERE tipo_obra IS NOT NULL AND tipo_obra <> '' ORDER BY 1")).fetchall()]
            filter_tareas = [r[0] for r in conn.execute(text("SELECT DISTINCT tipo_tarea FROM public.mvw_conformes_obra WHERE tipo_tarea IS NOT NULL AND tipo_tarea <> '' ORDER BY 1")).fetchall()]
            filter_anios = [int(r[0]) for r in conn.execute(text("SELECT DISTINCT EXTRACT(YEAR FROM fecha_creacion)::int as anio FROM public.mvw_conformes_obra WHERE fecha_creacion IS NOT NULL ORDER BY 1 DESC")).fetchall()]
            
            return {
                "total_records": total_count,
                "page": page_val,
                "limit": limit_val,
                "acronimo_counts": acro_counts,
                "summary": {
                    "total_construida": float(stats["total_construida"] or 0),
                    "total_modificada": float(stats["total_modificada"] or 0),
                    "total_existente": float(stats["total_existente"] or 0),
                    "total_afectada": float(stats["total_afectada"] or 0),
                    "total_terreno": float(stats["total_terreno"] or 0)
                },
                "summary_records": summary_records,
                "records": records,
                "map_points": map_points,
                "charts": {
                    "barrio": barrio_data,
                    "comuna": comuna_data,
                    "evolucion_mensual": monthly_data
                },
                "filters": {
                    "acronimos": filter_acronimos,
                    "comunas": filter_comunas,
                    "barrios": filter_barrios,
                    "tipos_obra": filter_obras,
                    "tipos_tarea": filter_tareas,
                    "anios": filter_anios
                }
            }
    except Exception as e:
        logger.error(f"Error in conformes-obra analytics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/analytics/conformes-obra/download")
async def download_analytics_conformes_obra(
    search: Optional[str] = Query(None),
    comuna: Optional[str] = Query(None),
    barrio: Optional[str] = Query(None),
    acronimo: Optional[str] = Query(None),
    tipo_obra: Optional[str] = Query(None),
    tipo_tarea: Optional[str] = Query(None),
    anio: Optional[int] = Query(None),
    current_user: User = Depends(get_current_user)
):
    try:
        where_clauses = ["1=1"]
        params = {}
        
        if search:
            search_clean = f"%{search.strip()}%"
            where_clauses.append("(expediente ILIKE :search OR documento ILIKE :search OR direccion ILIKE :search OR smp ILIKE :search OR matricula_profesional ILIKE :search OR apellido_profesional ILIKE :search)")
            params["search"] = search_clean
            
        if comuna:
            where_clauses.append("comuna = :comuna")
            params["comuna"] = comuna.strip()
            
        if barrio:
            where_clauses.append("barrio = :barrio")
            params["barrio"] = barrio.strip()

        if acronimo:
            where_clauses.append("acronimo = :acronimo")
            params["acronimo"] = acronimo.strip().upper()
            
        if tipo_obra:
            where_clauses.append("tipo_obra = :tipo_obra")
            params["tipo_obra"] = tipo_obra.strip()

        if tipo_tarea:
            where_clauses.append("tipo_tarea = :tipo_tarea")
            params["tipo_tarea"] = tipo_tarea.strip()

        if anio is not None and anio > 0:
            where_clauses.append("EXTRACT(YEAR FROM fecha_creacion)::int = :anio")
            params["anio"] = anio

        where_str = " AND ".join(where_clauses)

        from fastapi.responses import StreamingResponse
        import csv
        import io
        
        def generate_csv():
            output = io.StringIO()
            output.write('\ufeff')
            writer = csv.writer(output, delimiter=';')
            
            writer.writerow([
                "Acrónimo", "ID Expediente", "Expediente", "Documento", "Fecha Creación",
                "Dirección", "SMP", "Sección", "Manzana", "Parcela", "Comuna", "Barrio",
                "Tipo de Obra", "Tipo de Tarea", "Código Edificación",
                "Apellido Profesional", "Nombre Profesional", "Matrícula Profesional",
                "Superficie Terreno", "Superficie Existente", "Superficie Construida",
                "Superficie Modificada", "Superficie Permiso Previo", "Superficie Total Afectada",
                "Coordenada X", "Coordenada Y"
            ])
            yield output.getvalue()
            output.seek(0)
            output.truncate(0)
            
            with engine.connect() as conn:
                res = conn.execute(text(f"""
                    SELECT * FROM public.mvw_conformes_obra
                    WHERE {where_str}
                    ORDER BY fecha_creacion DESC NULLS LAST, id_expediente DESC
                """), params)
                
                for row in res:
                    r = row._mapping
                    writer.writerow([
                        r["acronimo"], r["id_expediente"], r["expediente"], r["documento"],
                        str(r["fecha_creacion"]) if r["fecha_creacion"] else "",
                        r["direccion"], r["smp"], r["seccion"], r["manzana"], r["parcela"],
                        r["comuna"], r["barrio"], r["tipo_obra"], r["tipo_tarea"], r["codigo_edificacion"],
                        r["apellido_profesional"], r["nombre_profesional"], r["matricula_profesional"],
                        r["sup_terreno"], r["sup_existente"], r["sup_construida"],
                        r["sup_modificada"], r["sup_permiso_previo"], r["sup_total_afectada"],
                        r["x"], r["y"]
                    ])
                    yield output.getvalue()
                    output.seek(0)
                    output.truncate(0)
                    
        return StreamingResponse(
            generate_csv(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=conformes_de_obra.csv"}
        )
    except Exception as e:
        logger.error(f"Error in download conformes-obra: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/analytics/ley-blanqueo")
async def get_analytics_ley_blanqueo(current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            check_view = conn.execute(text("""
                SELECT EXISTS (
                    SELECT FROM pg_matviews 
                    WHERE matviewname = 'parcelas_leydeblanqueo'
                );
            """)).fetchone()
            
            if not check_view or not check_view[0]:
                logger.info("La vista public.parcelas_leydeblanqueo no existe. Intentando crearla...")
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS public.df_form_comp_value (
                        id_transaction BIGINT,
                        input_name VARCHAR(255),
                        value_str TEXT,
                        value_double DOUBLE PRECISION,
                        value_int INTEGER,
                        value_boolean BOOLEAN
                    );
                    CREATE INDEX IF NOT EXISTS idx_df_form_comp_value_id_tx ON public.df_form_comp_value (id_transaction);
                """))
                
                sql_path = os.path.join(os.path.dirname(__file__), "..", "vistas", "regularizacion", "16_parcelas_leydeblanqueo.sql")
                if os.path.exists(sql_path):
                    with open(sql_path, "r", encoding="utf-8") as f:
                        sql_content = f.read()
                    
                    raw_conn = conn.connection
                    with raw_conn.cursor() as cur:
                        cur.execute(sql_content)
                    logger.info("Vista materializada parcelas_leydeblanqueo creada con éxito.")
                else:
                    logger.error(f"No se encontró el archivo SQL en la ruta: {sql_path}")
            
            result_barrio = conn.execute(text("""
                SELECT 
                    COALESCE(NULLIF(barrio, ''), 'S/D') as barrio,
                    COUNT(*) as cant
                FROM public.parcelas_leydeblanqueo
                GROUP BY barrio
                ORDER BY cant DESC;
            """))
            barrio_data = [dict(r._mapping) for r in result_barrio]
            
            result_comuna = conn.execute(text("""
                SELECT 
                    COALESCE(NULLIF(comuna, ''), 'S/D') as comuna,
                    COUNT(*) as cant
                FROM public.parcelas_leydeblanqueo
                GROUP BY comuna
                ORDER BY cant DESC;
            """))
            comuna_data = [dict(r._mapping) for r in result_comuna]
            
            result_sums = conn.execute(text("""
                SELECT 
                    COALESCE(SUM(sup_contra_no_reg_ce), 0) as sup_contra_no_reg_ce,
                    COALESCE(SUM(sup_contra_reg_ce), 0) as sup_contra_reg_ce,
                    COALESCE(SUM(sup_contra_reg_cur), 0) as sup_contra_reg_cur,
                    COALESCE(SUM(sup_contra_no_reg_cur), 0) as sup_contra_no_reg_cur
                FROM public.parcelas_leydeblanqueo;
            """)).fetchone()
            
            sums_data = dict(result_sums._mapping) if result_sums else {
                "sup_contra_no_reg_ce": 0,
                "sup_contra_reg_ce": 0,
                "sup_contra_reg_cur": 0,
                "sup_contra_no_reg_cur": 0
            }
            
            result_barrio_surfaces = conn.execute(text("""
                SELECT 
                    COALESCE(NULLIF(barrio, ''), 'S/D') as barrio,
                    COALESCE(SUM(sup_contra_no_reg_ce), 0) as sup_contra_no_reg_ce,
                    COALESCE(SUM(sup_contra_reg_ce), 0) as sup_contra_reg_ce,
                    COALESCE(SUM(sup_contra_reg_cur), 0) as sup_contra_reg_cur,
                    COALESCE(SUM(sup_contra_no_reg_cur), 0) as sup_contra_no_reg_cur
                FROM public.parcelas_leydeblanqueo
                GROUP BY barrio
                ORDER BY (
                    COALESCE(SUM(sup_contra_no_reg_ce), 0) + 
                    COALESCE(SUM(sup_contra_reg_ce), 0) + 
                    COALESCE(SUM(sup_contra_reg_cur), 0) + 
                    COALESCE(SUM(sup_contra_no_reg_cur), 0)
                ) DESC;
            """))
            barrio_surfaces_data = [dict(r._mapping) for r in result_barrio_surfaces]
            
            result_timeline = conn.execute(text("""
                SELECT 
                    TO_CHAR(d.fecha_asociacion, 'YYYY-MM') as mes,
                    COALESCE(SUM(p.sup_contra_no_reg_ce), 0) as sup_contra_no_reg_ce,
                    COALESCE(SUM(p.sup_contra_reg_ce), 0) as sup_contra_reg_ce,
                    COALESCE(SUM(p.sup_contra_reg_cur), 0) as sup_contra_reg_cur,
                    COALESCE(SUM(p.sup_contra_no_reg_cur), 0) as sup_contra_no_reg_cur
                FROM public.parcelas_leydeblanqueo p
                JOIN public.mvw_datos_gedo_secgdu d ON p.id_transaction = d.trx_gedo
                WHERE d.fecha_asociacion IS NOT NULL
                GROUP BY TO_CHAR(d.fecha_asociacion, 'YYYY-MM')
                ORDER BY mes ASC;
            """))
            timeline_data = [dict(r._mapping) for r in result_timeline]
            
            return {
                "barrio_data": barrio_data,
                "comuna_data": comuna_data,
                "sums_data": sums_data,
                "barrio_surfaces_data": barrio_surfaces_data,
                "timeline_data": timeline_data
            }
    except Exception as e:
        logger.error(f"Error fetching ley blanqueo analytics: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/analytics/ley-blanqueo/excel")
async def get_analytics_ley_blanqueo_excel(current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            result = conn.execute(text("""
                SELECT 
                    p.documento_egreso,
                    p.id_transaction,
                    p.uso_cur,
                    p.id_plano,
                    p.tramite_gobierno,
                    p.prof_nombre,
                    p.prof_apellido,
                    p.prof_matricula,
                    p.direccion,
                    p.barrio,
                    p.comuna,
                    p.sup_contra_no_reg_ce,
                    p.sup_contra_reg_ce,
                    p.sup_contra_reg_cur,
                    p.sup_contra_no_reg_cur,
                    TO_CHAR(d.fecha_asociacion, 'YYYY-MM-DD') as fecha_asociacion
                FROM public.parcelas_leydeblanqueo p
                LEFT JOIN public.mvw_datos_gedo_secgdu d ON p.id_transaction = d.trx_gedo
                ORDER BY p.documento_egreso;
            """))
            rows = [dict(r._mapping) for r in result]
            return rows
    except Exception as e:
        logger.error(f"Error fetching ley blanqueo excel data: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/analytics/pdl-blanqueo")
async def get_analytics_pdl_blanqueo(
    ue: Optional[str] = Query(None),
    area: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user)
):
    try:
        # 1. Query geo-mdr database for parcelas statistics (public.cur_parcelas_ok)
        with geo_engine.connect() as geo_conn:
            # Check existing columns in geo-mdr public.cur_parcelas_ok or public.parcelas
            has_cur = geo_conn.execute(text("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables 
                    WHERE table_schema = 'public' AND table_name = 'cur_parcelas_ok'
                );
            """)).scalar()

            tbl_parcelas = "public.cur_parcelas_ok" if has_cur else "public.parcelas"

            cols_res = geo_conn.execute(text(f"""
                SELECT column_name FROM information_schema.columns 
                WHERE table_schema = 'public' AND table_name = '{tbl_parcelas.replace('public.', '')}';
            """)).fetchall()
            existing_cols = {r[0].lower() for r in cols_res}

            col_sup = "superficie" if "superficie" in existing_cols else ("sup_total" if "sup_total" in existing_cols else ("sup_parcela" if "sup_parcela" in existing_cols else ("ST_Area(geom)" if "geom" in existing_cols else "NULL")))
            col_barrio = "barrio" if "barrio" in existing_cols else "NULL"
            col_comuna = "comuna" if "comuna" in existing_cols else "NULL"
            col_ue = "cur_1" if "cur_1" in existing_cols else ("uni_edif_1" if "uni_edif_1" in existing_cols else ("unidad_edificabilidad" if "unidad_edificabilidad" in existing_cols else ("edificabilidad" if "edificabilidad" in existing_cols else ("distrito" if "distrito" in existing_cols else ("usos_cur" if "usos_cur" in existing_cols else "uso_cur")))))
            col_area = "dist_1_grp" if "dist_1_grp" in existing_cols else ("area_especial" if "area_especial" in existing_cols else ("area_especial_distrito" if "area_especial_distrito" in existing_cols else ("aph" if "aph" in existing_cols else "NULL")))

            ue_field_str = f"CAST({col_ue} AS TEXT)"
            area_field_str = f"CAST({col_area} AS TEXT)"

            # Construct dynamic WHERE clause for parcel filters (supporting multi-select comma separated values)
            where_clauses = []
            params = {}
            if ue and ue.strip():
                ue_items = [x.strip() for x in ue.split(',') if x.strip()]
                has_sin_ue = any(x.lower() in ['sin ue', 'sin_ue'] for x in ue_items)
                reg_ue = [x for x in ue_items if x.lower() not in ['sin ue', 'sin_ue']]
                
                ue_sub_clauses = []
                if reg_ue:
                    in_vars = []
                    for idx, item in enumerate(reg_ue):
                        param_key = f"ue_{idx}"
                        in_vars.append(f":{param_key}")
                        params[param_key] = item
                    ue_sub_clauses.append(f"{ue_field_str} IN ({', '.join(in_vars)})")
                if has_sin_ue:
                    ue_sub_clauses.append(f"({col_ue} IS NULL OR TRIM({ue_field_str}) = '' OR TRIM({ue_field_str}) = '0')")
                
                if ue_sub_clauses:
                    where_clauses.append(f"({' OR '.join(ue_sub_clauses)})")

            if area and area.strip():
                area_items = [x.strip() for x in area.split(',') if x.strip()]
                has_sin_area = any(x.lower() in ['sin área especial', 'sin area especial', 'sin_area'] for x in area_items)
                reg_area = [x for x in area_items if x.lower() not in ['sin área especial', 'sin area especial', 'sin_area']]
                
                area_sub_clauses = []
                if reg_area:
                    in_vars = []
                    for idx, item in enumerate(reg_area):
                        param_key = f"area_{idx}"
                        in_vars.append(f":{param_key}")
                        params[param_key] = item
                    area_sub_clauses.append(f"{area_field_str} IN ({', '.join(in_vars)})")
                if has_sin_area:
                    area_sub_clauses.append(f"({col_area} IS NULL OR TRIM({area_field_str}) = '' OR TRIM({area_field_str}) = '0' OR UPPER(TRIM({area_field_str})) = 'SIN DATO' OR UPPER(TRIM({area_field_str})) = 'SIN ÁREA ESPECIAL' OR UPPER(TRIM({area_field_str})) = 'SIN AREA ESPECIAL')")
                
                if area_sub_clauses:
                    where_clauses.append(f"({' OR '.join(area_sub_clauses)})")

            where_str = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
            where_str_and = (" AND " + " AND ".join(where_clauses)) if where_clauses else ""

            # Rangos de Superficie
            sup_expr = f"CAST({col_sup} AS NUMERIC)" if col_sup not in ["NULL", "ST_Area(geom)"] else (col_sup if col_sup != "NULL" else "0")
            result_superficie = geo_conn.execute(text(f"""
                SELECT 
                    CASE 
                        WHEN {sup_expr} <= 0 OR {sup_expr} IS NULL THEN 'S/D'
                        WHEN {sup_expr} < 150 THEN '<150 m²'
                        WHEN {sup_expr} BETWEEN 150 AND 250 THEN '150-250 m²'
                        WHEN {sup_expr} BETWEEN 251 AND 400 THEN '250-400 m²'
                        WHEN {sup_expr} BETWEEN 401 AND 500 THEN '400-500 m²'
                        WHEN {sup_expr} BETWEEN 501 AND 700 THEN '500-700 m²'
                        ELSE '>700 m²'
                    END as rango,
                    COUNT(*) as cant,
                    COALESCE(SUM({sup_expr}), 0) as total_sup
                FROM {tbl_parcelas}
                {where_str}
                GROUP BY 1
                ORDER BY cant DESC;
            """), params)
            superficie_dist = [dict(r._mapping) for r in result_superficie]

            # Segmentación por Barrio y Rangos de Superficie (Barras apiladas)
            barrio_expr = f"COALESCE(NULLIF(CAST({col_barrio} AS TEXT), ''), 'S/D')" if col_barrio != "NULL" else "'S/D'"
            result_barrio_sup = geo_conn.execute(text(f"""
                SELECT 
                    {barrio_expr} as barrio,
                    CASE 
                        WHEN {sup_expr} <= 0 OR {sup_expr} IS NULL THEN 'S/D'
                        WHEN {sup_expr} < 150 THEN '<150 m²'
                        WHEN {sup_expr} BETWEEN 150 AND 250 THEN '150-250 m²'
                        WHEN {sup_expr} BETWEEN 251 AND 400 THEN '250-400 m²'
                        WHEN {sup_expr} BETWEEN 401 AND 500 THEN '400-500 m²'
                        WHEN {sup_expr} BETWEEN 501 AND 700 THEN '500-700 m²'
                        ELSE '>700 m²'
                    END as rango,
                    COUNT(*) as cant
                FROM {tbl_parcelas}
                {where_str}
                GROUP BY 1, 2;
            """), params)
            barrio_sup_dist = [dict(r._mapping) for r in result_barrio_sup]

            # Segmentación por Comuna y Rangos de Superficie (Barras apiladas)
            comuna_expr = f"COALESCE(NULLIF(CAST({col_comuna} AS TEXT), ''), 'S/D')" if col_comuna != "NULL" else "'S/D'"
            result_comuna_sup = geo_conn.execute(text(f"""
                SELECT 
                    {comuna_expr} as comuna,
                    CASE 
                        WHEN {sup_expr} <= 0 OR {sup_expr} IS NULL THEN 'S/D'
                        WHEN {sup_expr} < 150 THEN '<150 m²'
                        WHEN {sup_expr} BETWEEN 150 AND 250 THEN '150-250 m²'
                        WHEN {sup_expr} BETWEEN 251 AND 400 THEN '250-400 m²'
                        WHEN {sup_expr} BETWEEN 401 AND 500 THEN '400-500 m²'
                        WHEN {sup_expr} BETWEEN 501 AND 700 THEN '500-700 m²'
                        ELSE '>700 m²'
                    END as rango,
                    COUNT(*) as cant
                FROM {tbl_parcelas}
                {where_str}
                GROUP BY 1, 2;
            """), params)
            comuna_sup_dist = [dict(r._mapping) for r in result_comuna_sup]

            # Segmentación por Barrio
            result_barrio = geo_conn.execute(text(f"""
                SELECT 
                    {barrio_expr} as barrio,
                    COUNT(*) as cant,
                    COALESCE(SUM({sup_expr}), 0) as total_sup
                FROM {tbl_parcelas}
                {where_str}
                GROUP BY 1
                ORDER BY cant DESC;
            """), params)
            barrio_dist = [dict(r._mapping) for r in result_barrio]

            # Segmentación por Comuna
            result_comuna = geo_conn.execute(text(f"""
                SELECT 
                    {comuna_expr} as comuna,
                    COUNT(*) as cant,
                    COALESCE(SUM({sup_expr}), 0) as total_sup
                FROM {tbl_parcelas}
                {where_str}
                GROUP BY 1
                ORDER BY cant DESC;
            """), params)
            comuna_dist = [dict(r._mapping) for r in result_comuna]

            # Segmentación por Unidades de Edificabilidad
            result_ue = geo_conn.execute(text(f"""
                SELECT 
                    {ue_field_str} as edificabilidad,
                    COUNT(*) as cant,
                    COALESCE(SUM({sup_expr}), 0) as total_sup
                FROM {tbl_parcelas}
                WHERE {col_ue} IS NOT NULL 
                  AND {ue_field_str} <> '' 
                  AND {ue_field_str} <> '0' 
                  AND TRIM({ue_field_str}) <> '0'
                  {where_str_and}
                GROUP BY 1
                ORDER BY cant DESC
                LIMIT 20;
            """), params)
            ue_dist = [dict(r._mapping) for r in result_ue]

            # Segmentación por Áreas Especiales
            result_area = geo_conn.execute(text(f"""
                SELECT 
                    {area_field_str} as area_especial,
                    COUNT(*) as cant,
                    COALESCE(SUM({sup_expr}), 0) as total_sup
                FROM {tbl_parcelas}
                WHERE {col_area} IS NOT NULL 
                  AND {area_field_str} <> '' 
                  AND UPPER(TRIM({area_field_str})) <> 'SIN ÁREA ESPECIAL'
                  AND UPPER(TRIM({area_field_str})) <> 'SIN AREA ESPECIAL'
                  AND {area_field_str} <> '0'
                  {where_str_and}
                GROUP BY 1
                ORDER BY cant DESC
                LIMIT 20;
            """), params)
            area_dist = [dict(r._mapping) for r in result_area]

            # Opciones completas de UE y Área Especial (para el frontend selector)
            result_all_ue = geo_conn.execute(text(f"""
                SELECT DISTINCT {ue_field_str} as val
                FROM {tbl_parcelas}
                WHERE {col_ue} IS NOT NULL AND {ue_field_str} <> '' AND {ue_field_str} <> '0' AND TRIM({ue_field_str}) <> '0'
                ORDER BY 1;
            """))
            all_ue_options = [r[0] for r in result_all_ue if r[0]]
            all_ue_options.append("Sin UE")

            result_all_area = geo_conn.execute(text(f"""
                SELECT DISTINCT {area_field_str} as val
                FROM {tbl_parcelas}
                WHERE {col_area} IS NOT NULL AND {area_field_str} <> '' 
                  AND UPPER(TRIM({area_field_str})) <> 'SIN ÁREA ESPECIAL'
                  AND UPPER(TRIM({area_field_str})) <> 'SIN AREA ESPECIAL'
                  AND UPPER(TRIM({area_field_str})) <> 'SIN DATO'
                  AND TRIM({area_field_str}) <> '0'
                ORDER BY 1;
            """))
            all_area_options = [r[0] for r in result_all_area if r[0]]
            all_area_options.append("Sin Área Especial")

            # Median surface calculation (Mediana de Superficie)
            mediana_res = geo_conn.execute(text(f"""
                SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY {sup_expr}) as mediana
                FROM {tbl_parcelas}
                WHERE {sup_expr} > 0 AND {sup_expr} IS NOT NULL
                {where_str_and};
            """), params).scalar()
            mediana_sup = float(mediana_res) if mediana_res is not None else 0.0

        # 2 & 3. Query sade_db for Ley de Blanqueo contravenciones (parcelas_leydeblanqueo)
        with engine.connect() as conn:
            # 2. Antireglamentario CE (parcelas_leydeblanqueo.sup_contra_no_reg_ce)
            result_ce_summary = conn.execute(text("""
                SELECT 
                    COUNT(*) FILTER (WHERE COALESCE(sup_contra_no_reg_ce, 0) > 0) as cant_parcelas_ce,
                    COALESCE(SUM(sup_contra_no_reg_ce), 0) as total_sup_ce,
                    COALESCE(AVG(sup_contra_no_reg_ce) FILTER (WHERE COALESCE(sup_contra_no_reg_ce, 0) > 0), 0) as avg_sup_ce
                FROM public.parcelas_leydeblanqueo;
            """)).fetchone()
            ce_summary = dict(result_ce_summary._mapping) if result_ce_summary else {"cant_parcelas_ce": 0, "total_sup_ce": 0, "avg_sup_ce": 0}

            result_ce_barrio = conn.execute(text("""
                SELECT 
                    COALESCE(NULLIF(barrio, ''), 'S/D') as barrio,
                    COUNT(*) FILTER (WHERE COALESCE(sup_contra_no_reg_ce, 0) > 0) as cant,
                    COALESCE(SUM(sup_contra_no_reg_ce), 0) as total_sup
                FROM public.parcelas_leydeblanqueo
                GROUP BY barrio
                HAVING COALESCE(SUM(sup_contra_no_reg_ce), 0) > 0
                ORDER BY total_sup DESC;
            """))
            ce_barrio = [dict(r._mapping) for r in result_ce_barrio]

            result_ce_comuna = conn.execute(text("""
                SELECT 
                    COALESCE(NULLIF(comuna, ''), 'S/D') as comuna,
                    COUNT(*) FILTER (WHERE COALESCE(sup_contra_no_reg_ce, 0) > 0) as cant,
                    COALESCE(SUM(sup_contra_no_reg_ce), 0) as total_sup
                FROM public.parcelas_leydeblanqueo
                GROUP BY comuna
                HAVING COALESCE(SUM(sup_contra_no_reg_ce), 0) > 0
                ORDER BY total_sup DESC;
            """))
            ce_comuna = [dict(r._mapping) for r in result_ce_comuna]

            # 3. Antireglamentario CUR (parcelas_leydeblanqueo.sup_contra_no_reg_cur)
            result_cur_summary = conn.execute(text("""
                SELECT 
                    COUNT(*) FILTER (WHERE COALESCE(sup_contra_no_reg_cur, 0) > 0) as cant_parcelas_cur,
                    COALESCE(SUM(sup_contra_no_reg_cur), 0) as total_sup_cur,
                    COALESCE(AVG(sup_contra_no_reg_cur) FILTER (WHERE COALESCE(sup_contra_no_reg_cur, 0) > 0), 0) as avg_sup_cur
                FROM public.parcelas_leydeblanqueo;
            """)).fetchone()
            cur_summary = dict(result_cur_summary._mapping) if result_cur_summary else {"cant_parcelas_cur": 0, "total_sup_cur": 0, "avg_sup_cur": 0}

            result_cur_barrio = conn.execute(text("""
                SELECT 
                    COALESCE(NULLIF(barrio, ''), 'S/D') as barrio,
                    COUNT(*) FILTER (WHERE COALESCE(sup_contra_no_reg_cur, 0) > 0) as cant,
                    COALESCE(SUM(sup_contra_no_reg_cur), 0) as total_sup
                FROM public.parcelas_leydeblanqueo
                GROUP BY barrio
                HAVING COALESCE(SUM(sup_contra_no_reg_cur), 0) > 0
                ORDER BY total_sup DESC;
            """))
            cur_barrio = [dict(r._mapping) for r in result_cur_barrio]

            result_cur_comuna = conn.execute(text("""
                SELECT 
                    COALESCE(NULLIF(comuna, ''), 'S/D') as comuna,
                    COUNT(*) FILTER (WHERE COALESCE(sup_contra_no_reg_cur, 0) > 0) as cant,
                    COALESCE(SUM(sup_contra_no_reg_cur), 0) as total_sup
                FROM public.parcelas_leydeblanqueo
                GROUP BY comuna
                HAVING COALESCE(SUM(sup_contra_no_reg_cur), 0) > 0
                ORDER BY total_sup DESC;
            """))
            cur_comuna = [dict(r._mapping) for r in result_cur_comuna]

            # 2b. Antireglamentario CE por Escala de Superficie de Parcela (sup_terreno)
            result_ce_escala = conn.execute(text("""
                WITH categorizadas AS (
                    SELECT 
                        sup_contra_no_reg_ce as m2_reg,
                        CASE 
                            WHEN COALESCE(sup_terreno, 0) < 150 THEN '< 150 m²'
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 150 AND 250 THEN '150 - 250 m²'
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 250.0001 AND 400 THEN '250 - 400 m²'
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 400.0001 AND 500 THEN '400 - 500 m²'
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 500.0001 AND 700 THEN '500 - 700 m²'
                            ELSE '> 700 m²'
                        END as escala,
                        CASE 
                            WHEN COALESCE(sup_terreno, 0) < 150 THEN 1
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 150 AND 250 THEN 2
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 250.0001 AND 400 THEN 3
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 400.0001 AND 500 THEN 4
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 500.0001 AND 700 THEN 5
                            ELSE 6
                        END as orden
                    FROM public.parcelas_leydeblanqueo
                    WHERE COALESCE(sup_contra_no_reg_ce, 0) > 0
                )
                SELECT 
                    escala,
                    orden,
                    COUNT(*) as cant,
                    COALESCE(AVG(m2_reg), 0) as promedio,
                    COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY m2_reg), 0) as mediana
                FROM categorizadas
                GROUP BY escala, orden
                ORDER BY orden ASC;
            """))
            ce_escala = [dict(r._mapping) for r in result_ce_escala]

            # 3b. Antireglamentario CUR por Escala de Superficie de Parcela (sup_terreno)
            result_cur_escala = conn.execute(text("""
                WITH categorizadas AS (
                    SELECT 
                        sup_contra_no_reg_cur as m2_reg,
                        CASE 
                            WHEN COALESCE(sup_terreno, 0) < 150 THEN '< 150 m²'
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 150 AND 250 THEN '150 - 250 m²'
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 250.0001 AND 400 THEN '250 - 400 m²'
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 400.0001 AND 500 THEN '400 - 500 m²'
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 500.0001 AND 700 THEN '500 - 700 m²'
                            ELSE '> 700 m²'
                        END as escala,
                        CASE 
                            WHEN COALESCE(sup_terreno, 0) < 150 THEN 1
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 150 AND 250 THEN 2
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 250.0001 AND 400 THEN 3
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 400.0001 AND 500 THEN 4
                            WHEN COALESCE(sup_terreno, 0) BETWEEN 500.0001 AND 700 THEN 5
                            ELSE 6
                        END as orden
                    FROM public.parcelas_leydeblanqueo
                    WHERE COALESCE(sup_contra_no_reg_cur, 0) > 0
                )
                SELECT 
                    escala,
                    orden,
                    COUNT(*) as cant,
                    COALESCE(AVG(m2_reg), 0) as promedio,
                    COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY m2_reg), 0) as mediana
                FROM categorizadas
                GROUP BY escala, orden
                ORDER BY orden ASC;
            """))
            cur_escala = [dict(r._mapping) for r in result_cur_escala]

            # 4. Registros individuales para el Simulador de Coeficientes
            result_ce_records = conn.execute(text("""
                SELECT 
                    COALESCE(seccion, 'S/D') as seccion,
                    COALESCE(manzana, 'S/D') as manzana,
                    COALESCE(parcela, 'S/D') as parcela,
                    COALESCE(barrio, 'S/D') as barrio,
                    COALESCE(comuna, 'S/D') as comuna,
                    COALESCE(ley_6478, 'S/D') as ley_6478,
                    COALESCE(sup_terreno, 0) as sup_terreno,
                    COALESCE(sup_contra_no_reg_ce, 0) as sup_contra_no_reg_ce
                FROM public.parcelas_leydeblanqueo
                WHERE COALESCE(sup_contra_no_reg_ce, 0) > 0
                ORDER BY sup_terreno DESC;
            """))
            ce_records = [dict(r._mapping) for r in result_ce_records]

            result_cur_records = conn.execute(text("""
                SELECT 
                    COALESCE(seccion, 'S/D') as seccion,
                    COALESCE(manzana, 'S/D') as manzana,
                    COALESCE(parcela, 'S/D') as parcela,
                    COALESCE(barrio, 'S/D') as barrio,
                    COALESCE(comuna, 'S/D') as comuna,
                    COALESCE(ley_6478, 'S/D') as ley_6478,
                    COALESCE(sup_terreno, 0) as sup_terreno,
                    COALESCE(sup_contra_no_reg_cur, 0) as sup_contra_no_reg_cur
                FROM public.parcelas_leydeblanqueo
                WHERE COALESCE(sup_contra_no_reg_cur, 0) > 0
                ORDER BY sup_terreno DESC;
            """))
            cur_records = [dict(r._mapping) for r in result_cur_records]

            return {
                "superficie_dist": superficie_dist,
                "barrio_sup_dist": barrio_sup_dist,
                "comuna_sup_dist": comuna_sup_dist,
                "mediana_sup": mediana_sup,
                "barrio_dist": barrio_dist,
                "comuna_dist": comuna_dist,
                "ue_dist": ue_dist,
                "area_dist": area_dist,
                "all_ue_options": all_ue_options,
                "all_area_options": all_area_options,
                "ce_summary": ce_summary,
                "ce_barrio": ce_barrio,
                "ce_comuna": ce_comuna,
                "ce_escala": ce_escala,
                "ce_records": ce_records,
                "cur_summary": cur_summary,
                "cur_barrio": cur_barrio,
                "cur_comuna": cur_comuna,
                "cur_escala": cur_escala,
                "cur_records": cur_records
            }
    except Exception as e:
        logger.error(f"Error fetching pdl-blanqueo analytics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- Endpoints de Productividad Analistas ---

@router.get("/api/productividad/sectores-analistas")
async def get_sectores_analistas(current_user: User = Depends(get_current_user)):
    perms = current_user.permissions or {}
    is_admin = current_user.role.lower() in ['admin', 'administrador']
    has_global = is_admin or bool(perms.get("productividad_analistas"))
    
    # Check if user has at least one productivity or gerencia permission
    has_any_access = has_global or any(perms.get(f"productividad_{k}") for k in [
        'catastro', 'instalaciones', 'conforme', 'contable', 'etapa_proyecto',
        'morfologia', 'aph', 'usos', 'publico_privado', 'copua', 'privada', 'otros'
    ])
    if not has_any_access:
        raise HTTPException(status_code=403, detail="No tienes permisos para esta sección")
    try:
        with engine.connect() as conn:
            query = text("""
                SELECT ca.gerencia, ca.usuario_sade, 
                       COALESCE(NULLIF(TRIM(du.apellido_nombre), ''), NULLIF(TRIM(ca.nombre_completo), ''), ca.usuario_sade) as nombre
                FROM cfg_analistas_areas ca
                LEFT JOIN datos_usuario du ON TRIM(UPPER(ca.usuario_sade)) = TRIM(UPPER(du.usuario))
                WHERE ca.activo = true
                ORDER BY ca.gerencia, nombre
            """)
            result = conn.execute(query)
            rows = result.fetchall()
            
            alias_map = {
                'regularizacion': 'conforme',
                'morfologia_urbana': 'morfologia',
                'auditoria': 'otros'
            }
            
            sectores = {}
            for r in rows:
                raw_sec = (r[0] or '').lower().strip()
                sec = alias_map.get(raw_sec, raw_sec)
                user = r[1]
                name = r[2] or user
                
                # Filter by permissions if not global
                if not has_global:
                    if not (perms.get(f"productividad_{sec}") or (sec == 'conforme' and (perms.get('productividad_conforme') or perms.get('productividad_regularizacion'))) or (sec == 'otros' and perms.get('productividad_otros'))):
                        continue

                if sec not in sectores:
                    sectores[sec] = []
                if not any(x["usuario"] == user for x in sectores[sec]):
                    sectores[sec].append({"usuario": user, "nombre": name})
            
            return sectores
    except Exception as e:
        logger.error(f"Error fetching sectores analistas: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/productividad/analista/{username}")
async def get_analista_productividad(username: str, date_from: Optional[str] = None, date_to: Optional[str] = None, current_user: User = Depends(get_current_user)):
    perms = current_user.permissions or {}
    is_admin = current_user.role.lower() in ['admin', 'administrador']
    has_global = is_admin or bool(perms.get("productividad_analistas"))
    
    has_any = has_global or any(perms.get(k) for k in perms if k.startswith('productividad_'))
    if not has_any:
        raise HTTPException(status_code=403, detail="No tienes permisos para esta sección")
    try:
        try:
            from backend.productivity_engine import get_analyst_productivity_data
        except ModuleNotFoundError:
            from productivity_engine import get_analyst_productivity_data
        with engine.connect() as conn:
            data = get_analyst_productivity_data(conn, username, date_from, date_to)
            return data
    except Exception as e:
        logger.error(f"Error fetching analista productivity: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/productividad/pdf/individual")
async def get_pdf_individual(username: str, date_from: Optional[str] = None, date_to: Optional[str] = None, token: Optional[str] = Query(None), current_user: User = Depends(get_current_user_from_param_or_header)):
    perms = current_user.permissions or {}
    is_admin = current_user.role.lower() in ['admin', 'administrador']
    has_global = is_admin or bool(perms.get("productividad_analistas"))
    has_any = has_global or any(perms.get(k) for k in perms if k.startswith('productividad_'))
    if not has_any:
        raise HTTPException(status_code=403, detail="No tienes permisos para esta sección")
    try:
        try:
            from backend.pdf_generator import generate_individual_pdf
        except ModuleNotFoundError:
            from pdf_generator import generate_individual_pdf
        from fastapi.responses import Response
        with engine.connect() as conn:
            pdf_bytes = generate_individual_pdf(conn, username, date_from, date_to)
            return Response(content=pdf_bytes, media_type="application/pdf", headers={
                "Content-Disposition": f"attachment; filename=productividad_{username}.pdf"
            })
    except Exception as e:
        logger.error(f"Error generating individual PDF: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/productividad/pdf/comparativo")
async def get_pdf_comparativo(sector: str, date_from: Optional[str] = None, date_to: Optional[str] = None, token: Optional[str] = Query(None), current_user: User = Depends(get_current_user_from_param_or_header)):
    perms = current_user.permissions or {}
    is_admin = current_user.role.lower() in ['admin', 'administrador']
    has_global = is_admin or bool(perms.get("productividad_analistas"))
    sec_clean = sector.lower().strip()
    if sec_clean == 'conforme':
        sec_clean = 'regularizacion'
    has_perm = has_global or bool(perms.get(f"productividad_{sector.lower()}")) or bool(perms.get(f"productividad_{sec_clean}"))
    if not has_perm:
        raise HTTPException(status_code=403, detail="No tienes permisos para esta sección")
    try:
        try:
            from backend.pdf_generator import generate_comparative_pdf
        except ModuleNotFoundError:
            from pdf_generator import generate_comparative_pdf
        from fastapi.responses import Response
        with engine.connect() as conn:
            pdf_bytes = generate_comparative_pdf(conn, sector, date_from, date_to)
            return Response(content=pdf_bytes, media_type="application/pdf", headers={
                "Content-Disposition": f"attachment; filename=comparativo_{sector}.pdf"
            })
    except Exception as e:
        logger.error(f"Error generating comparative PDF: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- Endpoints de Ciudad 3D ---

@router.get("/api/ciudad3d/stats")
def get_ciudad3d_stats(current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a Ciudad 3D")
    
    try:
        with geo_engine.connect() as conn:
            total_parcelas = conn.execute(text("SELECT COUNT(*) FROM public.cur_parcelas_ok")).scalar()
            total_manzanas = conn.execute(text("SELECT COUNT(*) FROM public.manzanas")).scalar()
            return {
                "total_parcelas": total_parcelas,
                "total_manzanas": total_manzanas
            }
    except Exception as e:
        logger.error(f"Error fetching Ciudad 3D stats: {e}")
        raise HTTPException(status_code=500, detail=f"Error en la base de datos geo-mdr: {e}")

@router.get("/api/ciudad3d/troneras")
def get_ciudad3d_troneras(current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a Ciudad 3D")
    
    query = """
    WITH troneras_agg AS (
        SELECT TRIM(seccion) AS seccion,
               TRIM(manzana) AS manzana,
               SUM(CASE WHEN TRIM(UPPER(irregular)) = 'SI' THEN 1 ELSE 0 END) AS irregular_si,
               SUM(CASE WHEN TRIM(UPPER(irregular)) = 'NO' THEN 1 ELSE 0 END) AS irregular_no
        FROM public.mdr_troneras
        WHERE seccion IS NOT NULL AND manzana IS NOT NULL
        GROUP BY TRIM(seccion), TRIM(manzana)
    ),
    barrio_manzana AS (
        SELECT DISTINCT ON (TRIM(seccion), TRIM(manzana))
               TRIM(seccion) AS seccion,
               TRIM(manzana) AS manzana,
               TRIM(barrio) AS barrio
        FROM public.cur_parcelas_ok
        WHERE seccion IS NOT NULL AND manzana IS NOT NULL AND barrio IS NOT NULL AND TRIM(barrio) <> ''
    )
    SELECT bm.barrio,
           bm.seccion,
           bm.manzana,
           COALESCE(t.irregular_si, 0) AS irregular_si,
           COALESCE(t.irregular_no, 0) AS irregular_no
    FROM barrio_manzana bm
    JOIN public.manzanas m ON TRIM(m.seccion) = bm.seccion AND TRIM(m.manzana) = bm.manzana
    JOIN troneras_agg t ON t.seccion = bm.seccion AND t.manzana = bm.manzana
    ORDER BY bm.barrio, bm.seccion, bm.manzana
    """
    try:
        workflow_map = {}
        try:
            with engine.connect() as conn:
                wf_res = conn.execute(text("""
                    SELECT w.seccion, w.manzana, w.estado, w.analista_asignado, w.disposicion, w.archivo_trazado, w.archivo_finalizado, u.full_name
                    FROM public.manzanas_lfi_workflow w
                    LEFT JOIN public.auth_users u ON w.analista_asignado = u.username
                """)).fetchall()
                for r in wf_res:
                    key = (r[0].strip(), r[1].strip())
                    workflow_map[key] = {
                        "estado": r[2],
                        "analista_asignado": r[3] if r[3] else "",
                        "disposicion": r[4] if r[4] else "",
                        "archivo_trazado": r[5] if r[5] else "",
                        "archivo_finalizado": r[6] if r[6] else "",
                        "analista_nombre": r[7] if r[7] else (r[3] if r[3] else "")
                    }
        except Exception as wf_e:
            logger.error(f"Error fetching LFI workflow maps: {wf_e}")

        with geo_engine.connect() as conn:
            res = conn.execute(text(query)).fetchall()
            return [
                {
                    "barrio": r[0],
                    "seccion": r[1],
                    "manzana": r[2],
                    "irregular_si": r[3],
                    "irregular_no": r[4],
                    "estado": workflow_map.get((r[1].strip(), r[2].strip()), {}).get("estado", "Pendiente"),
                    "analista_asignado": workflow_map.get((r[1].strip(), r[2].strip()), {}).get("analista_asignado", ""),
                    "disposicion": workflow_map.get((r[1].strip(), r[2].strip()), {}).get("disposicion", ""),
                    "archivo_trazado": workflow_map.get((r[1].strip(), r[2].strip()), {}).get("archivo_trazado", ""),
                    "archivo_finalizado": workflow_map.get((r[1].strip(), r[2].strip()), {}).get("archivo_finalizado", ""),
                    "analista_nombre": workflow_map.get((r[1].strip(), r[2].strip()), {}).get("analista_nombre", "")
                }
                for r in res
            ]
    except Exception as e:
        logger.error(f"Error fetching Ciudad 3D troneras: {e}")
        raise HTTPException(status_code=500, detail=f"Error en la base de datos geo-mdr: {e}")

@router.get("/api/ciudad3d/analistas_trazados")
def list_analistas_trazados(current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT username, full_name, role, permissions
                FROM public.auth_users
                ORDER BY full_name, username
            """)).fetchall()
            
            analistas = []
            for r in rows:
                u_name = r[0]
                f_name = r[1] or u_name
                role = (r[2] or "").lower()
                perms = r[3] or {}
                
                # Filtrar usuarios que tienen permiso de dibujar LFI, revisar LFI o rol trazados/admin
                if perms.get("lfi_dibujar") or perms.get("lfi_revisar") or role in ['admin', 'administrador', 'trazados', 'trazador']:
                    analistas.append({
                        "username": u_name,
                        "full_name": f_name
                    })
                    
            return analistas
    except Exception as e:
        logger.error(f"Error listing analistas trazados: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/ciudad3d/manzanas_lfi/assign")
def assign_manzana_lfi(req: LFIAssignRequest, current_user: User = Depends(get_current_user)):
    try:
        analista_val = getattr(req, 'analista', None)
        target_analyst = (analista_val or "").strip() if analista_val else current_user.username
        is_reassign = analista_val is not None and analista_val.strip() != current_user.username
        
        user_role = (current_user.role or "").lower()
        can_review = bool(current_user.permissions.get("lfi_revisar")) or user_role in ['admin', 'administrador']
        can_draw = bool(current_user.permissions.get("lfi_dibujar")) or bool(current_user.permissions.get("ciudad_3d")) or user_role in ['trazados', 'trazador', 'admin', 'administrador']
        
        if not (can_draw or can_review):
            raise HTTPException(status_code=403, detail="No tiene permisos para asignar o reasignar manzanas de LFI.")
            
        with engine.begin() as conn:
            existing = conn.execute(text("""
                SELECT estado, analista_asignado FROM public.manzanas_lfi_workflow
                WHERE seccion = :s AND manzana = :m
            """), {"s": req.seccion.strip(), "m": req.manzana.strip()}).fetchone()
            
            if existing and existing[0] != 'Pendiente':
                # Si ya está asignada / en curso, solo alguien con permiso de revisión o admin puede reasignar
                if not can_review and existing[1] != current_user.username:
                    raise HTTPException(status_code=400, detail=f"Esta manzana ya está asignada a '{existing[1]}' en estado '{existing[0]}'. Solo un revisor o administrador puede reasignarla.")
                
            conn.execute(text("""
                INSERT INTO public.manzanas_lfi_workflow (seccion, manzana, estado, analista_asignado, updated_at)
                VALUES (:s, :m, 'En curso', :a, CURRENT_TIMESTAMP)
                ON CONFLICT (seccion, manzana) 
                DO UPDATE SET estado = 'En curso', analista_asignado = :a, updated_at = CURRENT_TIMESTAMP
            """), {"s": req.seccion.strip(), "m": req.manzana.strip(), "a": target_analyst})
            
            if existing and existing[1] != target_analyst:
                note_text = f"*** REASIGNACIÓN DE RESPONSABLE ***: Reasignado de '{existing[1] or 'N/A'}' a '{target_analyst}' por {current_user.username}"
                conn.execute(text("""
                    INSERT INTO public.manzanas_lfi_notes (seccion, manzana, username, nota, created_at)
                    VALUES (:s, :m, :u, :n, CURRENT_TIMESTAMP)
                """), {"s": req.seccion.strip(), "m": req.manzana.strip(), "u": current_user.username, "n": note_text})
            
        return {"status": "ok", "estado": "En curso", "analista_asignado": target_analyst}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error en assign_manzana_lfi: {e}")
        raise HTTPException(status_code=500, detail=f"Error procesando la asignación: {str(e)}")

@router.post("/api/ciudad3d/manzanas_lfi/assign_seccion")
def assign_seccion_lfi(req: LFIAssignSeccionRequest, current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("lfi_dibujar"):
        raise HTTPException(status_code=403, detail="No tiene permisos de dibujo de LFI ('lfi_dibujar') para asignarse manzanas.")
    
    seccion_clean = req.seccion.strip()
    
    # Obtener todas las manzanas de esa sección desde mdr_troneras
    with geo_engine.connect() as geo_conn:
        m_rows = geo_conn.execute(text("""
            SELECT DISTINCT TRIM(manzana) 
            FROM public.mdr_troneras 
            WHERE TRIM(seccion) = :s AND manzana IS NOT NULL AND TRIM(manzana) <> ''
        """), {"s": seccion_clean}).fetchall()
        manzanas = [r[0] for r in m_rows]
        
    if not manzanas:
        raise HTTPException(status_code=404, detail=f"No se encontraron manzanas para la Sección {seccion_clean}.")
        
    assigned_count = 0
    with engine.begin() as conn:
        for m in manzanas:
            existing = conn.execute(text("""
                SELECT estado FROM public.manzanas_lfi_workflow
                WHERE seccion = :s AND manzana = :m
            """), {"s": seccion_clean, "m": m}).fetchone()
            
            # Asignar solo las manzanas que están pendientes o no asignadas previamente
            if not existing or existing[0] == 'Pendiente':
                conn.execute(text("""
                    INSERT INTO public.manzanas_lfi_workflow (seccion, manzana, estado, analista_asignado, updated_at)
                    VALUES (:s, :m, 'En curso', :a, CURRENT_TIMESTAMP)
                    ON CONFLICT (seccion, manzana) 
                    DO UPDATE SET estado = 'En curso', analista_asignado = :a, updated_at = CURRENT_TIMESTAMP
                """), {"s": seccion_clean, "m": m, "a": current_user.username})
                assigned_count += 1
                
    return {
        "status": "ok", 
        "seccion": seccion_clean, 
        "assigned_count": assigned_count, 
        "total_manzanas": len(manzanas),
        "analista_asignado": current_user.username
    }

@router.post("/api/ciudad3d/manzanas_lfi/unassign")
def unassign_manzana_lfi(req: LFIAssignRequest, current_user: User = Depends(get_current_user)):
    if current_user.role.lower() not in ['admin', 'administrador']:
        raise HTTPException(status_code=403, detail="Solo los administradores pueden liberar asignaciones.")
        
    s_clean = req.seccion.strip()
    m_clean = req.manzana.strip()
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO public.manzanas_lfi_workflow (seccion, manzana, estado, analista_asignado, updated_at)
            VALUES (:s, :m, 'Pendiente', NULL, CURRENT_TIMESTAMP)
            ON CONFLICT (seccion, manzana) 
            DO UPDATE SET estado = 'Pendiente', analista_asignado = NULL, updated_at = CURRENT_TIMESTAMP
        """), {"s": s_clean, "m": m_clean})
        
    return {"status": "ok", "estado": "Pendiente", "analista_asignado": None}

@router.get("/api/ciudad3d/manzana_by_coords")
def get_manzana_by_coords(lng: float, lat: float, current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="Sin permisos para Ciudad 3D")
    
    query = """
        SELECT seccion, manzana FROM public.mdr_troneras
        WHERE ST_Contains(geom, ST_Transform(ST_SetSRID(ST_Point(:lng, :lat), 4326), 22186))
        LIMIT 1
    """
    try:
        with geo_engine.connect() as conn:
            row = conn.execute(text(query), {"lng": lng, "lat": lat}).fetchone()
            if row:
                return {"seccion": row[0].strip(), "manzana": row[1].strip()}
            
            row_p = conn.execute(text("""
                SELECT seccion, manzana FROM public.cur_parcelas_ok
                WHERE ST_Contains(geom, ST_Transform(ST_SetSRID(ST_Point(:lng, :lat), 4326), 22186))
                LIMIT 1
            """), {"lng": lng, "lat": lat}).fetchone()
            if row_p:
                return {"seccion": row_p[0].strip(), "manzana": row_p[1].strip()}
                
            return {"seccion": None, "manzana": None}
    except Exception as e:
        logger.error(f"Error querying manzana by coords: {e}")
        raise HTTPException(status_code=500, detail=str(e))

LFI_MAP_LAYERS = {
    "parcelas":     ("cur_parcelas_ok",           "geom", 22186),
    "lfi":          ("mdr_lineadefrenteinterno",  "geom", 22186),
    "basamento":    ("mdr_lineadebasamento",      "geom", 22186),
    "troneras":     ("mdr_troneras",              "geom", 22186),
    "banda_minima": ("mdr_banda_minima",          "geom", 22186),
}

_lfi_tile_cache: dict = {}
_LFI_TILE_CACHE_MAX = 500

def _lfi_tile_cache_key(layer, z, x, y):
    return f"{layer}/{z}/{x}/{y}"

@router.get("/api/lfi/tiles/{layer}/{z}/{x}/{y}")
def get_lfi_map_tile(layer: str, z: int, x: int, y: int, current_user: User = Depends(get_current_user_from_param_or_header)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="Sin permisos para Ciudad 3D")
    
    if z < 14:
        return Response(content=b"", media_type="application/x-protobuf",
                        headers={"Cache-Control": "public, max-age=86400", "Access-Control-Allow-Origin": "*"})

    if layer not in LFI_MAP_LAYERS:
        raise HTTPException(status_code=404, detail=f"Capa '{layer}' no encontrada.")

    cache_key = _lfi_tile_cache_key(layer, z, x, y)
    if cache_key in _lfi_tile_cache:
        mvt_bytes = _lfi_tile_cache[cache_key]
        return Response(content=bytes(mvt_bytes), media_type="application/x-protobuf",
                        headers={"Cache-Control": "public, max-age=21600", "X-Cache": "HIT",
                                 "Access-Control-Allow-Origin": "*"})
    table, col, srid = LFI_MAP_LAYERS[layer]
    
    if z >= 17:
        simplify_tol = 0.0
    elif z >= 15:
        simplify_tol = 1.0
    elif z >= 13:
        simplify_tol = 3.0
    else:
        simplify_tol = 8.0

    bbox_filter = f"ST_Transform(ST_TileEnvelope({z}, {x}, {y}), {srid})" if srid != 3857 else f"ST_TileEnvelope({z}, {x}, {y})"
    
    if simplify_tol > 0:
        geom_to_3857 = f"ST_Simplify(ST_Transform(ST_SetSRID({col}, {srid}), 3857), {simplify_tol})"
    else:
        geom_to_3857 = f"ST_Transform(ST_SetSRID({col}, {srid}), 3857)"

    extra_cols = ""
    extra_join = ""
    if layer == "troneras":
        extra_cols = ", t.seccion, t.manzana, COALESCE(UPPER(TRIM(t.irregular)), '') AS irregular"
    elif layer in ("lfi", "basamento", "parcelas"):
        extra_cols = ", t.seccion, t.manzana"
    elif layer == "banda_minima":
        extra_cols = ", p.seccion, p.manzana"
        extra_join = f"LEFT JOIN public.cur_parcelas_ok p ON p.smp = {table}.smp"

    table_alias = "t" if layer != "banda_minima" else table
    from_clause = f"public.{table} t {extra_join}" if layer != "banda_minima" else f"public.{table} {extra_join}"
    geom_col_ref = f"t.{col}" if layer != "banda_minima" else f"{table}.{col}"
    geom_to_3857_aliased = geom_to_3857.replace(f"{col}", geom_col_ref)
    bbox_filter_aliased = bbox_filter

    query = text(f"""
        SELECT ST_AsMVT(q, :layer_name, 4096, 'geom') AS mvt
        FROM (
            SELECT ST_AsMVTGeom(
                {geom_to_3857_aliased},
                ST_TileEnvelope({z}, {x}, {y}),
                 4096,
                256,
                true
            ) AS geom{extra_cols}
            FROM {from_clause}
            WHERE {geom_col_ref} IS NOT NULL
              AND ST_SetSRID({geom_col_ref}, {srid}) && {bbox_filter_aliased}
        ) q
        WHERE q.geom IS NOT NULL
    """)
    
    try:
        with geo_engine.connect() as conn:
            result = conn.execute(query, {"layer_name": layer}).fetchone()
            mvt_bytes = result[0] if result else b""
            if mvt_bytes is None:
                mvt_bytes = b""
            if len(_lfi_tile_cache) >= _LFI_TILE_CACHE_MAX:
                oldest = next(iter(_lfi_tile_cache))
                del _lfi_tile_cache[oldest]
            _lfi_tile_cache[cache_key] = bytes(mvt_bytes)

        return Response(
            content=bytes(mvt_bytes),
            media_type="application/x-protobuf",
            headers={
                "Cache-Control": "public, max-age=21600",
                "Access-Control-Allow-Origin": "*",
            }
        )
    except Exception as e:
        logger.error(f"Error generando tile MVT para capa {layer} ({z}/{x}/{y}): {e}")
        raise HTTPException(status_code=500, detail=f"Error generando tile: {e}")

@router.get("/api/ciudad3d/manzanas_lfi/notes")
def get_manzana_lfi_notes(seccion: str, manzana: str, current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a esta sección")
    
    s_clean = seccion.strip()
    m_clean = manzana.strip()
    with engine.connect() as conn:
        res = conn.execute(text("""
            SELECT n.id, n.username, n.nota, n.created_at, u.full_name
            FROM public.manzanas_lfi_notes n
            LEFT JOIN public.auth_users u ON n.username = u.username
            WHERE TRIM(n.seccion) = :s AND TRIM(n.manzana) = :m
            ORDER BY n.created_at DESC
        """), {"s": s_clean, "m": m_clean}).fetchall()
        
        return [
            {
                "id": r[0],
                "username": r[1],
                "nota": r[2],
                "created_at": str(r[3]),
                "full_name": r[4] if r[4] else r[1]
            }
            for r in res
        ]

@router.post("/api/ciudad3d/manzanas_lfi/notes")
def add_manzana_lfi_note(req: LFINoteRequest, current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a esta sección")
    
    s_clean = req.seccion.strip()
    m_clean = req.manzana.strip()
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO public.manzanas_lfi_notes (seccion, manzana, username, nota, created_at)
            VALUES (:s, :m, :u, :n, CURRENT_TIMESTAMP)
        """), {"s": s_clean, "m": m_clean, "u": current_user.username, "n": req.nota})
        
    return {"status": "ok"}

@router.post("/api/ciudad3d/manzanas_lfi/upload")
async def upload_trazado_lfi(
    seccion: str = Form(...),
    manzana: str = Form(...),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user)
):
    try:
        if not current_user.permissions.get("lfi_dibujar"):
            raise HTTPException(status_code=403, detail="No tiene permisos de dibujo de LFI ('lfi_dibujar') para subir trazados.")
            
        sec_clean = seccion.strip()
        man_clean = manzana.strip()
        
        sec_unpadded = sec_clean.lstrip('0') or '0'
        sec_padded = sec_clean.zfill(3)
        man_unpadded = man_clean.lstrip('0') or '0'
        man_padded = man_clean.zfill(3)

        file_filename = file.filename or "trazado.dxf"
        file_ext = os.path.splitext(file_filename)[1]
        if not file_ext or file_ext.lower() not in ['.dxf', '.dwg']:
            raise HTTPException(status_code=400, detail="Solo se permiten archivos con extensión .dxf o .dwg")

        with engine.connect() as conn:
            existing = conn.execute(text("""
                SELECT analista_asignado, estado, seccion, manzana 
                FROM public.manzanas_lfi_workflow
                WHERE (TRIM(seccion) IN (:s, :s_unpadded, :s_padded))
                  AND (TRIM(manzana) IN (:m, :m_unpadded, :m_padded))
            """), {
                "s": sec_clean, "s_unpadded": sec_unpadded, "s_padded": sec_padded,
                "m": man_clean, "m_unpadded": man_unpadded, "m_padded": man_padded
            }).fetchone()
            
            if not existing:
                raise HTTPException(status_code=400, detail=f"La manzana {sec_clean}-{man_clean} no ha sido asignada ni iniciada.")
            
            assigned_user = (existing[0] or "").strip().lower()
            current_username = (current_user.username or "").strip().lower()
            
            if assigned_user and assigned_user != current_username and current_user.role.lower() not in ['admin', 'administrador']:
                raise HTTPException(status_code=403, detail=f"Esta manzana está asignada a {existing[0]}, no puede subir el archivo.")
                
            real_sec = existing[2]
            real_man = existing[3]

        upload_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "uploads", "trazados_lfi"))
        try:
            os.makedirs(upload_dir, mode=0o777, exist_ok=True)
            try:
                os.chmod(upload_dir, 0o777)
            except Exception:
                pass
        except Exception as dir_err:
            logger.error(f"Error creando directorio uploads ({upload_dir}): {dir_err}")

        safe_filename = f"lfi-{real_sec}-{real_man}-{int(time.time())}{file_ext}"
        file_path = os.path.join(upload_dir, safe_filename)
        
        try:
            content = await file.read()
            with open(file_path, "wb") as f:
                f.write(content)
            try:
                os.chmod(file_path, 0o666)
            except Exception:
                pass
        except PermissionError as p_err:
            logger.error(f"Permission error saving LFI file: {p_err}")
            base_up = os.path.abspath(os.path.join(upload_dir, ".."))
            raise HTTPException(
                status_code=500,
                detail=f"Permiso denegado en el servidor al escribir en '{upload_dir}'. Ejecute 'sudo chmod -R 777 {base_up}' en el servidor."
            )
        except Exception as e:
            logger.error(f"Error saving LFI file: {e}")
            raise HTTPException(status_code=500, detail=f"Error al guardar archivo en el servidor: {str(e)}")
            
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE public.manzanas_lfi_workflow
                SET estado = 'En curso', archivo_trazado = :f, updated_at = CURRENT_TIMESTAMP
                WHERE seccion = :s AND manzana = :m
            """), {"s": real_sec, "m": real_man, "f": safe_filename})
            
        return {"status": "ok", "estado": "En curso", "archivo_trazado": safe_filename}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error inesperado en upload_trazado_lfi: {exc}")
        raise HTTPException(status_code=500, detail=f"Error inesperado en el servidor: {str(exc)}")

@router.post("/api/ciudad3d/manzanas_lfi/send_to_review")
async def send_to_review_lfi(
    seccion: str = Form(...),
    manzana: str = Form(...),
    current_user: User = Depends(get_current_user)
):
    if not current_user.permissions.get("lfi_dibujar"):
        raise HTTPException(status_code=403, detail="No tiene permisos de dibujo de LFI ('lfi_dibujar') para enviar trazados a revisión.")
        
    sec_clean = seccion.strip()
    man_clean = manzana.strip()
    
    with engine.begin() as conn:
        existing = conn.execute(text("""
            SELECT estado, analista_asignado, archivo_trazado 
            FROM public.manzanas_lfi_workflow
            WHERE (TRIM(seccion) IN (:s, :s_unpadded, :s_padded))
              AND (TRIM(manzana) IN (:m, :m_unpadded, :m_padded))
        """), {
            "s": sec_clean, "s_unpadded": sec_clean.lstrip('0') or '0', "s_padded": sec_clean.zfill(3),
            "m": man_clean, "m_unpadded": man_clean.lstrip('0') or '0', "m_padded": man_clean.zfill(3)
        }).fetchone()
        
        if not existing:
            raise HTTPException(status_code=400, detail="La manzana no fue encontrada en el flujo de trabajo.")
            
        assigned_user = (existing[1] or "").strip().lower()
        current_username = (current_user.username or "").strip().lower()
        user_role = (current_user.role or "").lower()
        
        if assigned_user and assigned_user != current_username and user_role not in ['admin', 'administrador']:
            raise HTTPException(status_code=403, detail=f"Esta manzana está asignada a {existing[1]}, no puede enviarla a revisión.")
            
        if not existing[2]:
            raise HTTPException(status_code=400, detail="Debe subir un archivo de borrador (.dxf / .dwg) antes de enviar a revisión.")
            
        conn.execute(text("""
            UPDATE public.manzanas_lfi_workflow
            SET estado = 'Para revisión', updated_at = CURRENT_TIMESTAMP
            WHERE (TRIM(seccion) IN (:s, :s_unpadded, :s_padded))
              AND (TRIM(manzana) IN (:m, :m_unpadded, :m_padded))
        """), {
            "s": sec_clean, "s_unpadded": sec_clean.lstrip('0') or '0', "s_padded": sec_clean.zfill(3),
            "m": man_clean, "m_unpadded": man_clean.lstrip('0') or '0', "m_padded": man_clean.zfill(3)
        })
        
        note_text = f"*** ENVIADO A REVISIÓN ***: Trazado borrador enviado para revisión por {current_user.username}"
        conn.execute(text("""
            INSERT INTO public.manzanas_lfi_notes (seccion, manzana, username, nota, created_at)
            VALUES (:s, :m, :u, :n, CURRENT_TIMESTAMP)
        """), {"s": sec_clean, "m": man_clean, "u": current_user.username, "n": note_text})
        
    return {"status": "ok", "estado": "Para revisión"}

@router.post("/api/ciudad3d/manzanas_lfi/review")
async def review_manzana_lfi(
    seccion: str = Form(...),
    manzana: str = Form(...),
    decision: str = Form(...),
    comentario: Optional[str] = Form(None),
    disposicion: Optional[str] = Form(None),
    file_final: Optional[UploadFile] = File(None),
    current_user: User = Depends(get_current_user)
):
    if not current_user.permissions.get("lfi_revisar"):
        raise HTTPException(status_code=403, detail="No tiene permisos de revisión de LFI ('lfi_revisar') para revisar manzanas.")
        
    with engine.begin() as conn:
        existing = conn.execute(text("""
            SELECT estado FROM public.manzanas_lfi_workflow
            WHERE seccion = :s AND manzana = :m
        """), {"s": seccion, "m": manzana}).fetchone()
        
        if not existing or existing[0] != 'Para revisión':
            raise HTTPException(status_code=400, detail="Esta manzana no está en estado 'Para revisión'")
            
        new_state = 'Subir a Ciudad 3D' if decision.upper() == 'OK' else 'En curso'
        
        safe_filename = None
        if decision.upper() == 'OK' and file_final:
            upload_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "uploads", "trazados_lfi"))
            os.makedirs(upload_dir, exist_ok=True)
            file_ext = os.path.splitext(file_final.filename)[1]
            safe_filename = f"lfi-final-{seccion}-{manzana}-{int(time.time())}{file_ext}"
            file_path = os.path.join(upload_dir, safe_filename)
            try:
                with open(file_path, "wb") as f:
                    content = await file_final.read()
                    f.write(content)
            except Exception as e:
                logger.error(f"Error saving LFI final file: {e}")
                raise HTTPException(status_code=500, detail="Error al guardar el archivo finalizado.")
        
        update_query = """
            UPDATE public.manzanas_lfi_workflow
            SET estado = :state, updated_at = CURRENT_TIMESTAMP
        """
        params = {"state": new_state, "s": seccion, "m": manzana}
        if disposicion:
            update_query += ", disposicion = :disp"
            params["disp"] = disposicion
        if safe_filename:
            update_query += ", archivo_finalizado = :file_fin"
            params["file_fin"] = safe_filename
            
        update_query += " WHERE seccion = :s AND manzana = :m"
        conn.execute(text(update_query), params)
            
        if comentario:
            note_text = f"*** REVISIÓN [{decision.upper()}]: {comentario} ***"
            conn.execute(text("""
                INSERT INTO public.manzanas_lfi_notes (seccion, manzana, username, nota, created_at)
                VALUES (:s, :m, :u, :n, CURRENT_TIMESTAMP)
            """), {"s": seccion, "m": manzana, "u": current_user.username, "n": note_text})
            
    return {"status": "ok", "estado": new_state, "archivo_finalizado": safe_filename}

@router.post("/api/ciudad3d/manzanas_lfi/reopen")
async def reopen_manzana_lfi(
    seccion: str = Form(...),
    manzana: str = Form(...),
    motivo: Optional[str] = Form(None),
    current_user: User = Depends(get_current_user)
):
    if not (current_user.permissions.get("lfi_revisar") or current_user.role in ['admin', 'administrador']):
        raise HTTPException(status_code=403, detail="No tiene permisos de revisión de LFI para reabrir manzanas.")
        
    with engine.begin() as conn:
        existing = conn.execute(text("""
            SELECT estado, analista_asignado FROM public.manzanas_lfi_workflow
            WHERE seccion = :s AND manzana = :m
        """), {"s": seccion, "m": manzana}).fetchone()
        
        if not existing:
            raise HTTPException(status_code=404, detail="No se encontró el flujo de la manzana especificada.")
            
        if existing[0] not in ['Subir a Ciudad 3D', 'Para revisión']:
            raise HTTPException(status_code=400, detail=f"No se puede reabrir una manzana en estado '{existing[0]}'. Debe estar en 'Subir a Ciudad 3D' o 'Para revisión'.")
            
        conn.execute(text("""
            UPDATE public.manzanas_lfi_workflow
            SET estado = 'En curso', updated_at = CURRENT_TIMESTAMP
            WHERE seccion = :s AND manzana = :m
        """), {"s": seccion, "m": manzana})
        
        note_text = f"*** REAPERTURA DE MANZANA (Volver a revisión / 'En curso') ***"
        if motivo:
            note_text += f": {motivo}"
            
        conn.execute(text("""
            INSERT INTO public.manzanas_lfi_notes (seccion, manzana, username, nota, created_at)
            VALUES (:s, :m, :u, :n, CURRENT_TIMESTAMP)
        """), {"s": seccion, "m": manzana, "u": current_user.username, "n": note_text})
        
    return {"status": "ok", "estado": "En curso", "analista_asignado": existing[1]}

@router.get("/api/ciudad3d/manzanas_lfi/download_trazado")
def download_trazado_lfi_file(
    seccion: str,
    manzana: str,
    file_type: str = Query("draft"),
    token: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user_from_param_or_header)
):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a esta sección")
        
    with engine.connect() as conn:
        col = "archivo_finalizado" if file_type == "final" else "archivo_trazado"
        row = conn.execute(text(f"""
            SELECT {col} FROM public.manzanas_lfi_workflow
            WHERE seccion = :s AND manzana = :m
        """), {"s": seccion, "m": manzana}).fetchone()
        
        if not row or not row[0]:
            raise HTTPException(status_code=404, detail="No hay archivo subido de ese tipo para esta manzana.")
            
        file_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "uploads", "trazados_lfi", row[0]))
        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="El archivo físico no fue encontrado en el servidor.")
            
        return FileResponse(file_path, filename=row[0])

def _generate_single_lfi_pdf_bytes(s_clean: str, m_clean: str) -> bytes:
    barrio = "CABA"
    comuna = ""
    disposicion = ""
    estado = "Pendiente"
    analista = "Sin asignar"
    file_path = None
    
    with engine.connect() as conn:
        wf_row = conn.execute(text("""
            SELECT estado, analista_asignado, disposicion, archivo_trazado, archivo_finalizado
            FROM public.manzanas_lfi_workflow
            WHERE seccion = :s AND manzana = :m
        """), {"s": s_clean, "m": m_clean}).fetchone()
        
        if wf_row:
            estado = wf_row[0] or "Pendiente"
            analista = wf_row[1] or "Sin asignar"
            disposicion = wf_row[2] or ""
            
            fname = wf_row[4] or wf_row[3]
            if fname:
                cand_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "uploads", "trazados_lfi", fname))
                if os.path.exists(cand_path):
                    file_path = cand_path
                
    # Si no hay archivo borrador/final subido para la manzana, generamos on-demand el DXF base con todas las capas
    temp_generated_dxf = None
    if not file_path:
        try:
            from backend.routers.exportar_dwg import exportar_single_manzana_dxf
        except ImportError:
            from routers.exportar_dwg import exportar_single_manzana_dxf
        try:
            temp_generated_dxf = exportar_single_manzana_dxf(geo_engine, s_clean, m_clean)
            file_path = temp_generated_dxf
        except Exception as e_gen:
            logger.warning(f"No se pudo generar DXF automático para PDF ({e_gen}). Usará renderizado vectorial directo.")

    with geo_engine.connect() as geo_conn:
        bm_row = geo_conn.execute(text("""
            SELECT barrio, comuna FROM public.cur_parcelas_ok
            WHERE TRIM(seccion) = :s AND TRIM(manzana) = :m AND barrio IS NOT NULL AND TRIM(barrio) <> ''
            LIMIT 1
        """), {"s": s_clean, "m": m_clean}).fetchone()
        if bm_row:
            barrio = bm_row[0] or "CABA"
            comuna = str(bm_row[1]) if bm_row[1] else ""

    from pdf_generator import generate_lfi_a3_pdf
    try:
        pdf_bytes = generate_lfi_a3_pdf(
            seccion=s_clean,
            manzana=m_clean,
            barrio=barrio,
            comuna=comuna,
            disposicion=disposicion,
            estado=estado,
            analista=analista,
            file_path=file_path
        )
    finally:
        if temp_generated_dxf and os.path.exists(temp_generated_dxf):
            try:
                os.remove(temp_generated_dxf)
            except Exception:
                pass
                
    return pdf_bytes

@router.get("/api/ciudad3d/manzanas_lfi/download_pdf")
def download_lfi_pdf(
    seccion: str,
    manzana: str,
    token: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user_from_param_or_header)
):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a esta sección")
        
    s_clean = seccion.strip()
    m_clean = manzana.strip()
    pdf_bytes = _generate_single_lfi_pdf_bytes(s_clean, m_clean)
    
    filename = f"Ficha_A3_LFI_{s_clean}_{m_clean}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

@router.post("/api/ciudad3d/manzanas_lfi/download_barrio_pdf")
def download_barrio_lfi_pdf(
    barrio: str = Form(...),
    manzanas_json: str = Form(...),
    token: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user_from_param_or_header)
):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a esta sección")

    import json
    import io
    from pypdf import PdfWriter, PdfReader

    try:
        manzanas_list = json.loads(manzanas_json)
    except Exception:
        raise HTTPException(status_code=400, detail="Formato JSON de manzanas inválido")

    if not manzanas_list or not isinstance(manzanas_list, list):
        raise HTTPException(status_code=400, detail="No se proporcionaron manzanas para generar el PDF")

    writer = PdfWriter()
    processed_count = 0

    for item in manzanas_list:
        sec = str(item.get("seccion", "")).strip()
        mza = str(item.get("manzana", "")).strip()
        if not sec or not mza:
            continue
        try:
            single_bytes = _generate_single_lfi_pdf_bytes(sec, mza)
            reader = PdfReader(io.BytesIO(single_bytes))
            for page in reader.pages:
                writer.add_page(page)
            processed_count += 1
        except Exception as e_mza:
            logger.error(f"Error procesando manzana {sec}-{mza} para PDF consolidado de barrio: {e_mza}")

    if processed_count == 0:
        raise HTTPException(status_code=500, detail="No se pudo compilar ninguna ficha técnica para el barrio especificado")

    out_stream = io.BytesIO()
    writer.write(out_stream)
    merged_bytes = out_stream.getvalue()

    safe_barrio = "".join(c for c in barrio if c.isalnum() or c in (' ', '_', '-')).strip().replace(' ', '_')
    filename = f"Fichas_LFI_Aprobadas_Sin_Dispo_{safe_barrio}.pdf"

    return Response(
        content=merged_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

@router.post("/api/ciudad3d/manzanas_lfi/disposicion")
def update_manzana_lfi_disposicion(req: LFIDisposicionRequest, current_user: User = Depends(get_current_user)):
    if not (current_user.permissions.get("lfi_dibujar") or current_user.permissions.get("lfi_revisar")):
        raise HTTPException(status_code=403, detail="No tiene permisos de dibujo o revisión de LFI ('lfi_dibujar'/'lfi_revisar') para actualizar la disposición.")
        
    s_clean = req.seccion.strip()
    m_clean = req.manzana.strip()
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO public.manzanas_lfi_workflow (seccion, manzana, disposicion, updated_at)
            VALUES (:s, :m, :d, CURRENT_TIMESTAMP)
            ON CONFLICT (seccion, manzana)
            DO UPDATE SET disposicion = :d, updated_at = CURRENT_TIMESTAMP
        """), {"s": s_clean, "m": m_clean, "d": req.disposicion})
        
    return {"status": "ok"}

@router.get("/api/ciudad3d/cronograma_avance")
def get_ciudad3d_cronograma_avance(current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a Ciudad 3D")
    
    try:
        with engine.connect() as conn:
            # 1. Usuarios / Analistas
            users_res = conn.execute(text("SELECT username, full_name FROM public.auth_users")).fetchall()
            user_map = {r[0].strip().lower(): (r[1] or r[0]) for r in users_res if r[0]}

            # 2. Aprobadas desde manzanas_lfi_workflow (SOLO las realizadas por analistas, excluyendo carga masiva sin analista)
            wf_aprob = conn.execute(text("""
                SELECT w.seccion, w.manzana, w.estado, w.analista_asignado, w.disposicion, w.updated_at
                FROM public.manzanas_lfi_workflow w
                WHERE w.estado IN ('Subir a Ciudad 3D', 'Aprobado', 'Aprobada')
                  AND w.analista_asignado IS NOT NULL 
                  AND TRIM(w.analista_asignado) <> ''
                  AND w.updated_at IS NOT NULL
                ORDER BY w.updated_at ASC
            """)).fetchall()

            # 3. Correcciones, Reversiones y Envíos a Revisión desde manzanas_lfi_notes
            notes_events = conn.execute(text("""
                SELECT 
                    n.id,
                    n.seccion,
                    n.manzana,
                    n.username,
                    n.nota,
                    n.created_at,
                    COALESCE(
                        (SELECT username FROM public.manzanas_lfi_notes n2 
                         WHERE TRIM(n2.seccion) = TRIM(n.seccion) AND TRIM(n2.manzana) = TRIM(n.manzana)
                           AND n2.nota LIKE '%ENVIADO A REVISI%' 
                           AND n2.created_at <= n.created_at 
                         ORDER BY n2.created_at DESC LIMIT 1),
                        w.analista_asignado,
                        n.username,
                        ''
                    ) as analista_trazador
                FROM public.manzanas_lfi_notes n
                LEFT JOIN public.manzanas_lfi_workflow w ON TRIM(w.seccion) = TRIM(n.seccion) AND TRIM(w.manzana) = TRIM(n.manzana)
                WHERE n.nota LIKE '%REVISI%[REJECT]%' 
                   OR n.nota LIKE '%REAPERTURA%'
                   OR n.nota LIKE '%ENVIADO A REVISI%'
                ORDER BY n.created_at ASC
            """)).fetchall()

            events = []

            for r in wf_aprob:
                u_analista = (r[3] or "").strip().lower()
                events.append({
                    "seccion": r[0].strip() if r[0] else "",
                    "manzana": r[1].strip() if r[1] else "",
                    "tipo": "aprobada",
                    "analista_usuario": u_analista,
                    "analista_nombre": user_map.get(u_analista, r[3] if r[3] else "Sin asignar"),
                    "fecha": r[5].isoformat() if r[5] else "",
                    "detalle": r[4] or "Aprobada para Ciudad 3D"
                })

            for n in notes_events:
                nota_text = n[4] or ""
                if "REVISI" in nota_text and "[REJECT]" in nota_text or "REAPERTURA" in nota_text:
                    tipo_ev = "correccion"
                elif "ENVIADO A REVISI" in nota_text:
                    tipo_ev = "enviada_revision"
                else:
                    tipo_ev = "otra_nota"

                u_trazador = (n[6] or "").strip().lower()
                events.append({
                    "seccion": n[1].strip() if n[1] else "",
                    "manzana": n[2].strip() if n[2] else "",
                    "tipo": tipo_ev,
                    "analista_usuario": u_trazador,
                    "analista_nombre": user_map.get(u_trazador, n[6] if n[6] else (n[3] or "Sin asignar")),
                    "fecha": n[5].isoformat() if n[5] else "",
                    "detalle": nota_text
                })

            return events
    except Exception as e:
        logger.error(f"Error fetching Cronograma Avance: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/ciudad3d/manzanas_atipicas")
def get_ciudad3d_manzanas_atipicas(current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a Ciudad 3D")
    
    query = """
    SELECT m.seccion, m.manzana, m.barrio, m.comuna, m.gedo_documento, m.id_expediente, m.expediente, m.fecha_egreso,
           COALESCE(w.estado, 'Pendiente') AS estado,
           w.analista_asignado,
           w.disposicion,
           w.archivo_trazado
    FROM public.mv_morfologia_frente_interno_disposiciones m
    LEFT JOIN public.manzanas_atipicas_workflow w ON m.seccion = w.seccion AND m.manzana = w.manzana
    ORDER BY m.barrio, m.seccion, m.manzana
    """
    try:
        with engine.connect() as conn:
            res = conn.execute(text(query)).fetchall()
            return [
                {
                    "seccion": r[0],
                    "manzana": r[1],
                    "barrio": r[2] if r[2] else "SIN BARRIO",
                    "comuna": r[3] if r[3] else "SIN COMUNA",
                    "gedo_documento": r[4] if r[4] else "",
                    "id_expediente": r[5] if r[5] else "",
                    "expediente": r[6] if r[6] else "",
                    "fecha_egreso": str(r[7]) if r[7] else "",
                    "estado": r[8],
                    "analista_asignado": r[9] if r[9] else "",
                    "disposicion": r[10] if r[10] else "",
                    "archivo_trazado": r[11] if r[11] else ""
                }
                for r in res
            ]
    except Exception as e:
        logger.error(f"Error fetching atypical blocks: {e}")
        raise HTTPException(status_code=500, detail=f"Error en la base de datos: {e}")

@router.post("/api/ciudad3d/manzanas_atipicas/assign")
def assign_manzana_atipica(req: AssignRequest, current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("lfi_dibujar"):
        raise HTTPException(status_code=403, detail="No tiene permisos de dibujo de LFI ('lfi_dibujar') para asignarse manzanas.")
    
    with engine.begin() as conn:
        existing = conn.execute(text("""
            SELECT estado, analista_asignado FROM public.manzanas_atipicas_workflow
            WHERE seccion = :s AND manzana = :m
        """), {"s": req.seccion, "m": req.manzana}).fetchone()
        
        if existing:
            if existing[0] != 'Pendiente':
                raise HTTPException(status_code=400, detail=f"Esta manzana ya está en estado '{existing[0]}'")
            
        conn.execute(text("""
            INSERT INTO public.manzanas_atipicas_workflow (seccion, manzana, estado, analista_asignado, updated_at)
            VALUES (:s, :m, 'En curso', :a, CURRENT_TIMESTAMP)
            ON CONFLICT (seccion, manzana) 
            DO UPDATE SET estado = 'En curso', analista_asignado = :a, updated_at = CURRENT_TIMESTAMP
        """), {"s": req.seccion, "m": req.manzana, "a": current_user.username})
        
    return {"status": "ok", "estado": "En curso", "analista_asignado": current_user.username}

@router.get("/api/ciudad3d/manzanas_atipicas/notes")
def get_manzana_atipica_notes(seccion: str, manzana: str, current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a Ciudad 3D")
    
    with engine.connect() as conn:
        res = conn.execute(text("""
            SELECT n.id, n.username, n.nota, n.created_at, u.full_name
            FROM public.manzanas_atipicas_notes n
            LEFT JOIN public.auth_users u ON n.username = u.username
            WHERE n.seccion = :s AND n.manzana = :m
            ORDER BY n.created_at DESC
        """), {"s": seccion, "m": manzana}).fetchall()
        
        return [
            {
                "id": r[0],
                "username": r[1],
                "nota": r[2],
                "created_at": str(r[3]),
                "full_name": r[4] if r[4] else r[1]
            }
            for r in res
        ]

@router.post("/api/ciudad3d/manzanas_atipicas/notes")
def add_manzana_atipica_note(req: NoteRequest, current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a Ciudad 3D")
    
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO public.manzanas_atipicas_notes (seccion, manzana, username, nota, created_at)
            VALUES (:s, :m, :u, :n, CURRENT_TIMESTAMP)
        """), {"s": req.seccion, "m": req.manzana, "u": current_user.username, "n": req.nota})
        
    return {"status": "ok"}

@router.post("/api/ciudad3d/manzanas_atipicas/upload")
async def upload_trazado(
    seccion: str = Form(...),
    manzana: str = Form(...),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user)
):
    try:
        if not current_user.permissions.get("lfi_dibujar"):
            raise HTTPException(status_code=403, detail="No tiene permisos de dibujo de LFI ('lfi_dibujar') para subir archivos.")
            
        sec_clean = seccion.strip()
        man_clean = manzana.strip()
        
        sec_unpadded = sec_clean.lstrip('0') or '0'
        sec_padded = sec_clean.zfill(3)
        man_unpadded = man_clean.lstrip('0') or '0'
        man_padded = man_clean.zfill(3)

        file_filename = file.filename or "trazado.dxf"
        file_ext = os.path.splitext(file_filename)[1]
        if not file_ext or file_ext.lower() not in ['.dxf', '.dwg']:
            raise HTTPException(status_code=400, detail="Solo se permiten archivos con extensión .dxf o .dwg")

        with engine.connect() as conn:
            existing = conn.execute(text("""
                SELECT analista_asignado, estado, seccion, manzana 
                FROM public.manzanas_atipicas_workflow
                WHERE (TRIM(seccion) IN (:s, :s_unpadded, :s_padded))
                  AND (TRIM(manzana) IN (:m, :m_unpadded, :m_padded))
            """), {
                "s": sec_clean, "s_unpadded": sec_unpadded, "s_padded": sec_padded,
                "m": man_clean, "m_unpadded": man_unpadded, "m_padded": man_padded
            }).fetchone()
            
            if not existing:
                raise HTTPException(status_code=400, detail=f"La manzana {sec_clean}-{man_clean} no ha sido asignada ni iniciada.")
                
            assigned_user = (existing[0] or "").strip().lower()
            current_username = (current_user.username or "").strip().lower()
            
            if assigned_user and assigned_user != current_username and current_user.role.lower() not in ['admin', 'administrador']:
                raise HTTPException(status_code=403, detail=f"Esta manzana está asignada a {existing[0]}, no puede subir el archivo.")

            real_sec = existing[2]
            real_man = existing[3]

        upload_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "uploads", "trazados"))
        try:
            os.makedirs(upload_dir, mode=0o777, exist_ok=True)
            try:
                os.chmod(upload_dir, 0o777)
            except Exception:
                pass
        except Exception as dir_err:
            logger.error(f"Error creando directorio uploads ({upload_dir}): {dir_err}")

        safe_filename = f"{real_sec}-{real_man}-{int(time.time())}{file_ext}"
        file_path = os.path.join(upload_dir, safe_filename)
        
        try:
            content = await file.read()
            with open(file_path, "wb") as f:
                f.write(content)
            try:
                os.chmod(file_path, 0o666)
            except Exception:
                pass
        except PermissionError as p_err:
            logger.error(f"Permission error saving atipica file: {p_err}")
            base_up = os.path.abspath(os.path.join(upload_dir, ".."))
            raise HTTPException(
                status_code=500,
                detail=f"Permiso denegado en el servidor al escribir en '{upload_dir}'. Ejecute 'sudo chmod -R 777 {base_up}' en el servidor."
            )
        except Exception as e:
            logger.error(f"Error saving uploaded file: {e}")
            raise HTTPException(status_code=500, detail=f"Error al guardar archivo en el servidor: {str(e)}")
            
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE public.manzanas_atipicas_workflow
                SET estado = 'Para revisión', archivo_trazado = :f, updated_at = CURRENT_TIMESTAMP
                WHERE seccion = :s AND manzana = :m
            """), {"s": real_sec, "m": real_man, "f": safe_filename})
            
        return {"status": "ok", "estado": "Para revisión", "archivo_trazado": safe_filename}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error inesperado en upload_trazado: {exc}")
        raise HTTPException(status_code=500, detail=f"Error inesperado en el servidor: {str(exc)}")

@router.post("/api/ciudad3d/manzanas_atipicas/review")
def review_manzana_atipica(req: ReviewRequest, current_user: User = Depends(get_current_user)):
    if not current_user.permissions.get("lfi_revisar"):
        raise HTTPException(status_code=403, detail="No tiene permisos de revisión de LFI ('lfi_revisar') para revisar manzanas.")
        
    with engine.begin() as conn:
        existing = conn.execute(text("""
            SELECT estado FROM public.manzanas_atipicas_workflow
            WHERE seccion = :s AND manzana = :m
        """), {"s": req.seccion, "m": req.manzana}).fetchone()
        
        if not existing or existing[0] != 'Para revisión':
            raise HTTPException(status_code=400, detail="Esta manzana no está en estado 'Para revisión'")
            
        new_state = 'Subir a Ciudad 3D' if req.decision.upper() == 'OK' else 'En curso'
        
        if req.disposicion:
            conn.execute(text("""
                UPDATE public.manzanas_atipicas_workflow
                SET estado = :state, disposicion = :disp, updated_at = CURRENT_TIMESTAMP
                WHERE seccion = :s AND manzana = :m
            """), {"state": new_state, "disp": req.disposicion, "s": req.seccion, "m": req.manzana})
        else:
            conn.execute(text("""
                UPDATE public.manzanas_atipicas_workflow
                SET estado = :state, updated_at = CURRENT_TIMESTAMP
                WHERE seccion = :s AND manzana = :m
            """), {"state": new_state, "s": req.seccion, "m": req.manzana})
            
        if req.comentario:
            note_text = f"*** REVISIÓN [{req.decision.upper()}]: {req.comentario} ***"
            conn.execute(text("""
                INSERT INTO public.manzanas_atipicas_notes (seccion, manzana, username, nota, created_at)
                VALUES (:s, :m, :u, :n, CURRENT_TIMESTAMP)
            """), {"s": req.seccion, "m": req.manzana, "u": current_user.username, "n": note_text})
            
    return {"status": "ok", "estado": new_state}

@router.get("/api/ciudad3d/manzanas_atipicas/download_trazado")
def download_trazado_file(seccion: str, manzana: str, token: Optional[str] = Query(None), current_user: User = Depends(get_current_user_from_param_or_header)):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a esta sección")
        
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT archivo_trazado FROM public.manzanas_atipicas_workflow
            WHERE seccion = :s AND manzana = :m
        """), {"s": seccion, "m": manzana}).fetchone()
        
        if not row or not row[0]:
            raise HTTPException(status_code=404, detail="No hay trazado subido para esta manzana.")
            
        file_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "uploads", "trazados", row[0]))
        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="El archivo físico no fue encontrado en el servidor.")
            
        return FileResponse(file_path, filename=row[0])

@router.post("/api/ciudad3d/manzanas_atipicas/disposicion")
def update_manzana_atipica_disposicion(req: DisposicionRequest, current_user: User = Depends(get_current_user)):
    if not (current_user.permissions.get("lfi_dibujar") or current_user.permissions.get("lfi_revisar") or current_user.role.lower() in ['troneras', 'troneras-visor', 'admin', 'administrador']):
        raise HTTPException(status_code=403, detail="No tiene permisos de dibujo o revisión de LFI ('lfi_dibujar'/'lfi_revisar') para actualizar la disposición.")
        
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO public.manzanas_atipicas_workflow (seccion, manzana, disposicion, updated_at)
            VALUES (:s, :m, :d, CURRENT_TIMESTAMP)
            ON CONFLICT (seccion, manzana)
            DO UPDATE SET disposicion = :d, updated_at = CURRENT_TIMESTAMP
        """), {"s": req.seccion, "m": req.manzana, "d": req.disposicion})
        
    return {"status": "ok"}

@router.get("/api/ciudad3d/dxf/download")
async def download_manzana_dxf(
    seccion: str,
    manzana: str,
    token: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user_from_param_or_header)
):
    if not current_user.permissions.get("ciudad_3d"):
        raise HTTPException(status_code=403, detail="No tiene permisos para acceder a Ciudad 3D")
        
    warnings.filterwarnings("ignore")
    os.environ["DXF_WRITE_HATCH"] = "FALSE"
    
    try:
        import geopandas as gpd
        import pandas as pd
        import ezdxf
        from ezdxf.enums import TextEntityAlignment
        from shapely.geometry import LineString, MultiLineString
        import fiona
    except ImportError as ie:
        logger.error(f"Missing geospatial dependencies for DXF generation: {ie}")
        raise HTTPException(status_code=500, detail="El servidor no tiene instaladas las dependencias cartográficas.")
        
    def extract_lines(geom):
        if geom is None or geom.is_empty:
            return []
        gtype = geom.geom_type
        if gtype == 'Polygon':
            lines = [LineString(geom.exterior.coords)]
            for hole in geom.interiors:
                lines.append(LineString(hole.coords))
            return lines
        elif gtype == 'MultiPolygon':
            lines = []
            for poly in geom.geoms:
                lines.extend(extract_lines(poly))
            return lines
        elif gtype == 'LineString':
            return [geom]
        elif gtype == 'MultiLineString':
            return list(geom.geoms)
        elif gtype == 'GeometryCollection':
            lines = []
            for sub_geom in geom.geoms:
                lines.extend(extract_lines(sub_geom))
            return lines
        return []

    def polygon_to_boundary(geom):
        lines = extract_lines(geom)
        if not lines:
            return None
        return MultiLineString(lines)

    sec_escaped = seccion.strip()
    m_val = manzana.strip()
    
    if not sec_escaped or not m_val:
        raise HTTPException(status_code=400, detail="La sección y la manzana son obligatorias")

    try:
        from backend.routers.exportar_dwg import exportar_single_manzana_dxf
    except ImportError:
        from routers.exportar_dwg import exportar_single_manzana_dxf

    try:
        temp_path = exportar_single_manzana_dxf(geo_engine, sec_escaped, m_val)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        logger.error(f"Error generando DXF desde exportar_dwg: {e}")
        raise HTTPException(status_code=500, detail=f"Error generando DXF: {e}")

    from starlette.background import BackgroundTasks
    
    def clean_temp():
        try:
            os.remove(temp_path)
        except Exception:
            pass
            
    background_tasks = BackgroundTasks()
    background_tasks.add_task(clean_temp)
    
    sec_folder = sec_escaped.zfill(3)
    m_folder = m_val.zfill(3)
    filename = f"{sec_folder}-{m_folder}.dxf"
    
    return FileResponse(
        temp_path,
        media_type="application/dxf",
        filename=filename,
        background=background_tasks
    )

@router.post("/api/ciudad3d/extraer_lfi_troneras")
def extraer_lfi_troneras_endpoint(current_user: User = Depends(get_current_user)):
    user_role = (current_user.role or "").lower()
    user_perms = current_user.permissions or {}
    is_admin = user_role in ['admin', 'administrador'] or bool(user_perms.get("admin"))
    
    if not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Acceso restringido: Solo los administradores del tablero pueden ejecutar la extracción de vectores a public.lfi_troneras."
        )
        
    try:
        try:
            from extract_lfi_troneras import run_extraction_lfi_troneras
        except ImportError:
            from backend.extract_lfi_troneras import run_extraction_lfi_troneras
            
        result = run_extraction_lfi_troneras()
        return result
    except Exception as e:
        logger.error(f"Error en extracción LFI/Troneras: {e}")
        raise HTTPException(status_code=500, detail=f"Error durante el proceso de extracción: {str(e)}")


# -------------------------------------------------------------------------
# Catastro - Ciudad 3D: Seguimiento, Dashboard y Carga
# -------------------------------------------------------------------------

class CatastroItemCreate(BaseModel):
    fecha: Optional[str] = None
    mensura: Optional[str] = None
    expediente: Optional[str] = None
    tipo: Optional[str] = None
    smp_origen: Optional[str] = None
    smp_surgente: Optional[str] = None
    if_registro: Optional[str] = None
    registro: Optional[str] = None
    proceso_cartografia: Optional[str] = None
    constitucion: Optional[str] = None
    ficha_parcelaria: Optional[str] = None
    shape_parcelas: Optional[str] = None
    tad: Optional[str] = None
    ciudad_3d: Optional[str] = None

class CatastroItemUpdate(BaseModel):
    fecha: Optional[str] = None
    mensura: Optional[str] = None
    expediente: Optional[str] = None
    tipo: Optional[str] = None
    smp_origen: Optional[str] = None
    smp_surgente: Optional[str] = None
    if_registro: Optional[str] = None
    registro: Optional[str] = None
    proceso_cartografia: Optional[str] = None
    constitucion: Optional[str] = None
    ficha_parcelaria: Optional[str] = None
    shape_parcelas: Optional[str] = None
    tad: Optional[str] = None
    ciudad_3d: Optional[str] = None


@router.get("/api/ciudad3d/catastro/dashboard")
def get_catastro_dashboard(current_user: Optional[User] = Depends(get_current_user_from_param_or_header)):
    """Retorna KPIs y agregados para el dashboard de Seguimiento Catastro - Ciudad 3D."""
    if not geo_engine:
        raise HTTPException(status_code=500, detail="Motor geo_engine no configurado")
    try:
        with geo_engine.connect() as conn:
            # 1. Total y distribución por estado Ciudad 3D
            estados_res = conn.execute(text("""
                SELECT COALESCE(NULLIF(TRIM(ciudad_3d), ''), 'Sin Estado') as estado, COUNT(*) as cantidad
                FROM public.cd3d_catastro_seguimiento
                GROUP BY 1
                ORDER BY 2 DESC
            """)).fetchall()
            por_estado = {r[0]: r[1] for r in estados_res}

            # 2. Distribución por Tipo de Trámite
            tipos_res = conn.execute(text("""
                SELECT COALESCE(NULLIF(TRIM(tipo), ''), 'Sin Tipo') as tipo, COUNT(*) as cantidad
                FROM public.cd3d_catastro_seguimiento
                GROUP BY 1
                ORDER BY 2 DESC
            """)).fetchall()
            por_tipo = {r[0]: r[1] for r in tipos_res}

            # 3. Evolución mensual según Fecha
            evolucion_res = conn.execute(text("""
                SELECT TO_CHAR(fecha, 'YYYY-MM') as mes, COUNT(*) as cantidad
                FROM public.cd3d_catastro_seguimiento
                WHERE fecha IS NOT NULL AND fecha >= '2020-01-01'
                GROUP BY 1
                ORDER BY 1 ASC
            """)).fetchall()
            evolucion = [{"mes": r[0], "cantidad": r[1]} for r in evolucion_res]

            # 4. Total general
            total_general = conn.execute(text("SELECT COUNT(*) FROM public.cd3d_catastro_seguimiento")).scalar() or 0

            return {
                "total": total_general,
                "por_estado": por_estado,
                "por_tipo": por_tipo,
                "evolucion": evolucion
            }
    except Exception as e:
        logger.error(f"Error obteniendo dashboard catastro: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/ciudad3d/catastro/listado")
def list_catastro_seguimiento(
    search: Optional[str] = Query(None),
    tipo: Optional[str] = Query(None),
    ciudad_3d: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=10, le=500),
    current_user: Optional[User] = Depends(get_current_user_from_param_or_header)
):
    """Retorna listado paginado y filtrado de trámites catastrales."""
    if not geo_engine:
        raise HTTPException(status_code=500, detail="Motor geo_engine no configurado")
    try:
        offset = (page - 1) * page_size
        where_clauses = ["1=1"]
        params: Dict[str, Any] = {"limit": page_size, "offset": offset}

        if search:
            search_clean = f"%{search.strip().lower()}%"
            where_clauses.append("""(
                LOWER(COALESCE(mensura, '')) LIKE :search OR
                LOWER(COALESCE(expediente, '')) LIKE :search OR
                LOWER(COALESCE(smp_origen, '')) LIKE :search OR
                LOWER(COALESCE(smp_surgente, '')) LIKE :search OR
                LOWER(COALESCE(if_registro, '')) LIKE :search
            )""")
            params["search"] = search_clean

        if tipo and tipo.strip() and tipo != "TODOS":
            where_clauses.append("LOWER(TRIM(tipo)) = :tipo")
            params["tipo"] = tipo.strip().lower()

        if ciudad_3d and ciudad_3d.strip() and ciudad_3d != "TODOS":
            where_clauses.append("LOWER(TRIM(ciudad_3d)) = :ciudad_3d")
            params["ciudad_3d"] = ciudad_3d.strip().lower()

        where_sql = " AND ".join(where_clauses)

        with geo_engine.connect() as conn:
            count_sql = f"SELECT COUNT(*) FROM public.cd3d_catastro_seguimiento WHERE {where_sql}"
            total_count = conn.execute(text(count_sql), params).scalar() or 0

            data_sql = f"""
                SELECT 
                    id,
                    TO_CHAR(marca_temporal, 'YYYY-MM-DD HH24:MI:SS') as marca_temporal,
                    TO_CHAR(fecha, 'YYYY-MM-DD') as fecha,
                    mensura,
                    expediente,
                    tipo,
                    smp_origen,
                    smp_surgente,
                    if_registro,
                    TO_CHAR(registro, 'YYYY-MM-DD') as registro,
                    proceso_cartografia,
                    TO_CHAR(constitucion, 'YYYY-MM-DD') as constitucion,
                    TO_CHAR(ficha_parcelaria, 'YYYY-MM-DD') as ficha_parcelaria,
                    shape_parcelas,
                    tad,
                    ciudad_3d,
                    COALESCE(check_c3d, 'PENDIENTE') as check_c3d,
                    TO_CHAR(check_c3d_fecha, 'YYYY-MM-DD HH24:MI:SS') as check_c3d_fecha,
                    check_c3d_detalle,
                    TO_CHAR(created_at, 'YYYY-MM-DD HH24:MI:SS') as created_at
                FROM public.cd3d_catastro_seguimiento
                WHERE {where_sql}
                ORDER BY id DESC
                LIMIT :limit OFFSET :offset
            """
            rows = conn.execute(text(data_sql), params).mappings().fetchall()
            items = [dict(r) for r in rows]

            return {
                "total": total_count,
                "page": page,
                "page_size": page_size,
                "pages": (total_count + page_size - 1) // page_size,
                "items": items
            }
    except Exception as e:
        logger.error(f"Error listando seguimiento catastro: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/ciudad3d/catastro/crear")
def create_catastro_item(item: CatastroItemCreate, current_user: Optional[User] = Depends(get_current_user_from_param_or_header)):
    """Crea una nueva fila en el listado de seguimiento."""
    if not geo_engine:
        raise HTTPException(status_code=500, detail="Motor geo_engine no configurado")

    def parse_dt(d_str):
        if not d_str or not d_str.strip():
            return None
        d_str = d_str.strip()
        for f in ('%Y-%m-%d', '%d/%m/%Y'):
            try:
                return datetime.strptime(d_str, f).date()
            except ValueError:
                pass
        return None

    try:
        with geo_engine.begin() as conn:
            stmt = text("""
                INSERT INTO public.cd3d_catastro_seguimiento (
                    marca_temporal, fecha, mensura, expediente, tipo,
                    smp_origen, smp_surgente, if_registro, registro,
                    proceso_cartografia, constitucion, ficha_parcelaria,
                    shape_parcelas, tad, ciudad_3d
                ) VALUES (
                    NOW(), :fecha, :mensura, :expediente, :tipo,
                    :smp_origen, :smp_surgente, :if_registro, :registro,
                    :proceso_cartografia, :constitucion, :ficha_parcelaria,
                    :shape_parcelas, :tad, :ciudad_3d
                ) RETURNING id
            """)
            new_id = conn.execute(stmt, {
                "fecha": parse_dt(item.fecha),
                "mensura": item.mensura.strip() if item.mensura else None,
                "expediente": item.expediente.strip() if item.expediente else None,
                "tipo": item.tipo.strip() if item.tipo else None,
                "smp_origen": item.smp_origen.strip() if item.smp_origen else None,
                "smp_surgente": item.smp_surgente.strip() if item.smp_surgente else None,
                "if_registro": item.if_registro.strip() if item.if_registro else None,
                "registro": parse_dt(item.registro),
                "proceso_cartografia": item.proceso_cartografia.strip() if item.proceso_cartografia else None,
                "constitucion": parse_dt(item.constitucion),
                "ficha_parcelaria": parse_dt(item.ficha_parcelaria),
                "shape_parcelas": item.shape_parcelas.strip() if item.shape_parcelas else None,
                "tad": item.tad.strip() if item.tad else None,
                "ciudad_3d": item.ciudad_3d.strip() if item.ciudad_3d else None
            }).scalar()

            return {"success": True, "id": new_id, "message": "Trámite registrado correctamente."}
    except Exception as e:
        logger.error(f"Error creando registro de catastro: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/ciudad3d/catastro/{item_id}")
def update_catastro_item(item_id: int, item: CatastroItemUpdate, current_user: Optional[User] = Depends(get_current_user_from_param_or_header)):
    """Actualiza un trámite existente en catastro."""
    if not geo_engine:
        raise HTTPException(status_code=500, detail="Motor geo_engine no configurado")

    def parse_dt(d_str):
        if not d_str or not d_str.strip():
            return None
        d_str = d_str.strip()
        for f in ('%Y-%m-%d', '%d/%m/%Y'):
            try:
                return datetime.strptime(d_str, f).date()
            except ValueError:
                pass
        return None

    try:
        with geo_engine.begin() as conn:
            stmt = text("""
                UPDATE public.cd3d_catastro_seguimiento
                SET 
                    fecha = :fecha,
                    mensura = :mensura,
                    expediente = :expediente,
                    tipo = :tipo,
                    smp_origen = :smp_origen,
                    smp_surgente = :smp_surgente,
                    if_registro = :if_registro,
                    registro = :registro,
                    proceso_cartografia = :proceso_cartografia,
                    constitucion = :constitucion,
                    ficha_parcelaria = :ficha_parcelaria,
                    shape_parcelas = :shape_parcelas,
                    tad = :tad,
                    ciudad_3d = :ciudad_3d,
                    updated_at = NOW()
                WHERE id = :item_id
            """)
            conn.execute(stmt, {
                "item_id": item_id,
                "fecha": parse_dt(item.fecha),
                "mensura": item.mensura.strip() if item.mensura else None,
                "expediente": item.expediente.strip() if item.expediente else None,
                "tipo": item.tipo.strip() if item.tipo else None,
                "smp_origen": item.smp_origen.strip() if item.smp_origen else None,
                "smp_surgente": item.smp_surgente.strip() if item.smp_surgente else None,
                "if_registro": item.if_registro.strip() if item.if_registro else None,
                "registro": parse_dt(item.registro),
                "proceso_cartografia": item.proceso_cartografia.strip() if item.proceso_cartografia else None,
                "constitucion": parse_dt(item.constitucion),
                "ficha_parcelaria": parse_dt(item.ficha_parcelaria),
                "shape_parcelas": item.shape_parcelas.strip() if item.shape_parcelas else None,
                "tad": item.tad.strip() if item.tad else None,
                "ciudad_3d": item.ciudad_3d.strip() if item.ciudad_3d else None
            })

            return {"success": True, "message": "Trámite actualizado correctamente."}
    except Exception as e:
        logger.error(f"Error actualizando registro catastro {item_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/ciudad3d/catastro/verificar/{item_id}")
def recheck_catastro_item(item_id: int, current_user: Optional[User] = Depends(get_current_user_from_param_or_header)):
    """Rechequea el estado en Ciudad 3D para el SMP Surgente de un registro en particular."""
    if not geo_engine:
        raise HTTPException(status_code=500, detail="Motor geo_engine no configurado")

    try:
        try:
            from verify_catastro_cd3d import verify_record_smps
        except ImportError:
            from backend.verify_catastro_cd3d import verify_record_smps

        import json

        with geo_engine.begin() as conn:
            row = conn.execute(
                text("SELECT smp_surgente FROM public.cd3d_catastro_seguimiento WHERE id = :id"),
                {"id": item_id}
            ).fetchone()

            if not row:
                raise HTTPException(status_code=404, detail="Trámite no encontrado")

            smp_surgente = row[0]
            verif = verify_record_smps(smp_surgente)

            conn.execute(text("""
                UPDATE public.cd3d_catastro_seguimiento
                SET 
                    check_c3d = :check_c3d,
                    check_c3d_fecha = NOW(),
                    check_c3d_detalle = CAST(:check_c3d_detalle AS jsonb),
                    ciudad_3d = CASE WHEN :check_c3d = 'OK' THEN 'Publicado' ELSE ciudad_3d END,
                    updated_at = NOW()
                WHERE id = :id
            """), {
                "id": item_id,
                "check_c3d": verif["status"],
                "check_c3d_detalle": json.dumps(verif["detalles"])
            })

            # Obtener estado actualizado
            current_estado = conn.execute(
                text("SELECT ciudad_3d FROM public.cd3d_catastro_seguimiento WHERE id = :id"),
                {"id": item_id}
            ).scalar()

            return {
                "success": True,
                "id": item_id,
                "check_c3d": verif["status"],
                "ciudad_3d": current_estado,
                "check_c3d_detalle": verif["detalles"],
                "message": f"Verificación completada: {verif['status']}"
            }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error verificando registro catastro {item_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

