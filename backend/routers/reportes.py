import logging
import math
import re
import pandas as pd
import traceback
from typing import List, Optional, Dict, Any
from datetime import datetime, date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from collections import defaultdict

# Import configs, database, auth and cache utilities
from config import TRAMITES_CONFIG
from database import engine
from schemas import (
    User, MHAssignRequest, MHUnassignRequest,
    DGEUIExpedienteCreate, DGEUIExpedienteUpdate
)
from auth_utils import get_current_user, get_current_user_from_param_or_header
from cache_utils import cached_response, set_cache

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Reports & Analytics"])


def calculate_trata_expected_egresos(conn, gerencia_clean: str, trata: Optional[str] = None) -> int:
    try:
        interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"
        trata_filter = "TRUE"
        egr_trata_filter = "TRUE"
        if trata:
            trata_clean = trata.strip()
            if trata_clean == 'INTERVENCIONES':
                trata_filter = f"TRIM(trata) NOT IN (SELECT TRIM(unnest(tratas_incluidas)) FROM cfg_gestion_metas WHERE gerencia = '{gerencia_clean}')"
                egr_trata_filter = "TRIM(trata) = 'INTERVENCIONES'"
            else:
                trata_filter = f"TRIM(trata) = '{trata_clean}'"
                egr_trata_filter = f"TRIM(trata) = '{trata_clean}'"

        # Generate last 6 complete months in python
        now = datetime.now()
        curr_y, curr_m = now.year, now.month
        curr_m -= 1
        if curr_m == 0:
            curr_m = 12
            curr_y -= 1
            
        complete_months = []
        for _ in range(6):
            complete_months.append(f"{curr_y}-{str(curr_m).zfill(2)}")
            curr_m -= 1
            if curr_m == 0:
                curr_m = 12
                curr_y -= 1

        sql_hist = f"""
            WITH periodos(mes_label) AS (
                SELECT * FROM (VALUES {", ".join([f"('{m}')" for m in complete_months])}) as t(m)
            ),
            egr AS (
                SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                FROM (
                    SELECT fecha_egreso, trata FROM mv_{gerencia_clean}_gedos_egreso
                    UNION ALL
                    SELECT fecha_egreso, 'INTERVENCIONES' as trata FROM {interv_egr_table}
                ) t_egr
                WHERE {egr_trata_filter}
                GROUP BY 1
            ),
            egr_ne AS (
                SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM') as mes_label, COUNT(*) as cant
                FROM mv_{gerencia_clean}_egresos_no_efectivos
                WHERE {trata_filter}
                GROUP BY 1
            )
            SELECT 
                p.mes_label,
                COALESCE(e.cant, 0) + COALESCE(ne.cant, 0) as egresos_totales
            FROM periodos p
            LEFT JOIN egr e ON e.mes_label = p.mes_label
            LEFT JOIN egr_ne ne ON ne.mes_label = p.mes_label
            ORDER BY p.mes_label ASC
        """
        result = conn.execute(text(sql_hist))
        hist_data = [dict(row._mapping) for row in result]
        if not hist_data:
            return 0
        sorted_vals = sorted([float(d['egresos_totales']) for d in hist_data])
        n = len(sorted_vals)
        mid = n // 2
        if n % 2 == 1:
            val = sorted_vals[mid]
        else:
            val = (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0
        return round(val)
    except Exception as e:
        logger.error(f"Error calculate_trata_expected_egresos: {e}")
        return 0


def calculate_all_trata_expected_egresos_batch(conn, gerencia_clean: str, trata_codes: list) -> dict:
    """Versión batch: 1 sola query para todas las tratas en vez de N queries separadas."""
    try:
        interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"

        now = datetime.now()
        curr_y, curr_m = now.year, now.month
        curr_m -= 1
        if curr_m == 0:
            curr_m = 12
            curr_y -= 1
        complete_months = []
        for _ in range(6):
            complete_months.append(f"{curr_y}-{str(curr_m).zfill(2)}")
            curr_m -= 1
            if curr_m == 0:
                curr_m = 12
                curr_y -= 1

        sql = f"""
            WITH periodos(mes_label) AS (
                SELECT * FROM (VALUES {", ".join([f"('{m}')" for m in complete_months])}) as t(m)
            ),
            egr AS (
                SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, TRIM(trata) as trata, COUNT(*) as cant
                FROM mv_{gerencia_clean}_gedos_egreso
                GROUP BY 1, 2
            ),
            egr_interv AS (
                SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, 'INTERVENCIONES' as trata, COUNT(*) as cant
                FROM {interv_egr_table}
                GROUP BY 1
            ),
            egr_ne AS (
                SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM') as mes_label, TRIM(trata) as trata, COUNT(*) as cant
                FROM mv_{gerencia_clean}_egresos_no_efectivos
                GROUP BY 1, 2
            ),
            all_egr AS (
                SELECT mes_label, trata, cant FROM egr
                UNION ALL
                SELECT mes_label, trata, cant FROM egr_interv
                UNION ALL
                SELECT mes_label, trata, cant FROM egr_ne
            )
            SELECT p.mes_label, ae.trata, COALESCE(SUM(ae.cant), 0) as total
            FROM periodos p
            LEFT JOIN all_egr ae ON ae.mes_label = p.mes_label
            GROUP BY p.mes_label, ae.trata
        """
        result = conn.execute(text(sql))

        trata_months: dict = defaultdict(lambda: defaultdict(int))
        for row in result:
            r = row._mapping
            t = str(r["trata"] or "").strip().upper()
            trata_months[t][r["mes_label"]] += int(r["total"] or 0)

        targets = {}
        for t_code in trata_codes:
            t_upper = t_code.strip().upper()
            vals = sorted(float(trata_months[t_upper].get(m, 0)) for m in complete_months)
            n = len(vals)
            if n == 0:
                targets[t_upper] = 0
            else:
                mid = n // 2
                targets[t_upper] = round(vals[mid] if n % 2 == 1 else (vals[mid - 1] + vals[mid]) / 2.0)
        return targets
    except Exception as e:
        logger.error(f"Error calculate_all_trata_expected_egresos_batch: {e}")
        return {t.strip().upper(): 0 for t in trata_codes}


# --- Endpoints de Reportes ---

def get_analyst_consolidado_data(analysts: List[str], cache_key: str) -> List[Dict[str, Any]]:
    hit, cached_val = cached_response(cache_key, ttl_seconds=120)
    if hit:
        return cached_val

    now = datetime.now()
    months_list = []
    curr_y, curr_m = now.year, now.month
    for _ in range(5):
        months_list.append(f"{curr_y}-{str(curr_m).zfill(2)}")
        curr_m -= 1
        if curr_m == 0:
            curr_m = 12
            curr_y -= 1

    # --- Fast path: use materialized views if available ---
    is_pp = set(analysts) == {"NDEFAVERI", "NARGANDONAJULIO", "DGIUR-GERENCIAPPP"}
    is_copua = set(analysts) == {"CAPUAM-02"}
    mv_table = None
    if is_pp:
        mv_table = "mv_publico_privado_reporte_historico"
    elif is_copua:
        mv_table = "mv_copua_reporte_historico"

    if mv_table:
        try:
            months_filter_tuples = ", ".join([f"(split_part('{m}', '-', 1)::int, split_part('{m}', '-', 2)::int)" for m in months_list])
            # Build a simpler months IN filter
            month_conditions = " OR ".join([f"(anio = {m.split('-')[0]} AND mes = {int(m.split('-')[1])})" for m in months_list])
            curr_mes = now.strftime('%Y-%m')
            with engine.connect() as conn:
                sql_mv = text(f"""
                    SELECT anio, mes, "COD TRATA", "DETALLE TRATA", "ING", "EGR_EF", "EGR_NE", "STOCK_PROPIO", "STOCK_SUBS"
                    FROM {mv_table}
                    WHERE ({month_conditions})
                    ORDER BY anio DESC, mes DESC, "COD TRATA"
                """)
                rows = conn.execute(sql_mv).fetchall()

                # For current month, replace STOCK with live values (MV may be stale)
                grid = {}
                for r in rows:
                    m_label = f"{r[0]:04d}-{r[1]:02d}"
                    k = (r[2], m_label)
                    grid[k] = {
                        "COD TRATA": r[2],
                        "DETALLE TRATA": r[3],
                        "mes_label": m_label,
                        "anio": r[0],
                        "mes": r[1],
                        "ING": r[4],
                        "EGR_EF": r[5],
                        "EGR_NE": r[6],
                        "STOCK_PROPIO": r[7],
                        "STOCK_SUBS": r[8],
                        "acronimos": "",
                        "meta_egr_prom": 0
                    }

                # Override current month stock with live counts
                sql_stock_live = text("""
                    SELECT up.destinatario_actual AS analyst, COUNT(*) AS cant
                    FROM mv_ultimo_pase up
                    WHERE up.destinatario_actual = ANY(:targets)
                      AND NOT EXISTS (
                          SELECT 1 FROM mvw_ee_actividades_secgdu a
                          WHERE a.id_expediente = up.id_expediente
                            AND a.usuario_alta = up.destinatario_actual
                            AND a.estado = 'PENDIENTE'
                            AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                      )
                    GROUP BY 1
                """)
                for r in conn.execute(sql_stock_live, {"targets": analysts}).fetchall():
                    k = (r[0], curr_mes)
                    if k in grid:
                        grid[k]["STOCK_PROPIO"] = r[1]

                sql_subs_live = text("""
                    SELECT up.destinatario_actual AS analyst, COUNT(*) AS cant
                    FROM mv_ultimo_pase up
                    JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = up.id_expediente AND a.usuario_alta = up.destinatario_actual
                    WHERE up.destinatario_actual = ANY(:targets)
                      AND a.estado = 'PENDIENTE'
                      AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                    GROUP BY 1
                """)
                for r in conn.execute(sql_subs_live, {"targets": analysts}).fetchall():
                    k = (r[0], curr_mes)
                    if k in grid:
                        grid[k]["STOCK_SUBS"] = r[1]

            # Fill missing slots with zeros
            result = []
            for analyst in analysts:
                for m_label in months_list:
                    k = (analyst, m_label)
                    if k in grid:
                        result.append(grid[k])
                    else:
                        parts = m_label.split('-')
                        result.append({"COD TRATA": analyst, "DETALLE TRATA": analyst, "mes_label": m_label, "anio": int(parts[0]), "mes": int(parts[1]), "ING": 0, "EGR_EF": 0, "EGR_NE": 0, "STOCK_PROPIO": 0, "STOCK_SUBS": 0, "acronimos": "", "meta_egr_prom": 0})
            set_cache(cache_key, result)
            return result
        except Exception as e:
            logger.warning(f"MV lookup failed for {mv_table}, falling back to live query: {e}")
            # Fall through to live query below

    # --- Slow path: live query (used when MV is not available yet) ---
    grid = {}
    for analyst in analysts:
        for m_label in months_list:
            parts = m_label.split('-')
            grid[(analyst, m_label)] = {
                "COD TRATA": analyst,
                "DETALLE TRATA": analyst,
                "mes_label": m_label,
                "anio": int(parts[0]),
                "mes": int(parts[1]),
                "ING": 0,
                "EGR_EF": 0,
                "EGR_NE": 0,
                "STOCK_PROPIO": 0,
                "STOCK_SUBS": 0,
                "acronimos": "",
                "meta_egr_prom": 0
            }

    try:
        with engine.connect() as conn:
            sql_ing = """
                WITH primer_ingreso AS (
                    SELECT id_expediente, destinatario, min(fecha) as min_fecha
                    FROM mvw_ee_pases_secgdu
                    WHERE destinatario = ANY(:targets)
                    GROUP BY id_expediente, destinatario
                )
                SELECT 
                    destinatario AS analyst,
                    to_char(min_fecha, 'YYYY-MM') AS mes_label,
                    COUNT(*) as cant
                FROM primer_ingreso
                GROUP BY 1, 2
            """
            res_ing = conn.execute(text(sql_ing), {"targets": analysts}).fetchall()
            for r in res_ing:
                k = (r[0], r[1])
                if k in grid:
                    grid[k]["ING"] = r[2]

            sql_egr = """
                SELECT 
                    usuario AS analyst,
                    to_char(fecha, 'YYYY-MM') AS mes_label,
                    COUNT(DISTINCT id_expediente) as cant
                FROM mvw_ee_pases_secgdu
                WHERE usuario = ANY(:targets) AND NOT (destinatario = ANY(:targets))
                GROUP BY 1, 2
            """
            res_egr = conn.execute(text(sql_egr), {"targets": analysts}).fetchall()
            for r in res_egr:
                k = (r[0], r[1])
                if k in grid:
                    grid[k]["EGR_NE"] = r[2]

            sql_stock_hist = """
                WITH fechas_corte AS (
                    SELECT (date_trunc('month', mes.mes) + '1 mon -1 days'::interval)::date AS fecha_corte
                    FROM generate_series(
                        date_trunc('month', CURRENT_DATE) - '5 mons'::interval,
                        date_trunc('month', CURRENT_DATE),
                        '1 mon'::interval
                    ) mes(mes)
                ),
                destinatario_por_corte AS (
                    SELECT DISTINCT ON (p.id_expediente, fc.fecha_corte)
                        p.id_expediente,
                        fc.fecha_corte,
                        p.destinatario AS destinatario_cierre
                    FROM fechas_corte fc
                    JOIN mvw_ee_pases_secgdu p ON p.fecha::date <= fc.fecha_corte
                    WHERE p.id_expediente IN (
                        SELECT DISTINCT id_expediente FROM mvw_ee_pases_secgdu WHERE destinatario = ANY(:targets)
                    )
                    ORDER BY p.id_expediente, fc.fecha_corte, p.fecha DESC
                ),
                subsanacion_abierta_al_cierre AS (
                    SELECT DISTINCT ON (dpc.id_expediente, dpc.fecha_corte)
                        dpc.id_expediente,
                        dpc.fecha_corte,
                        true AS tiene_subsanacion_abierta
                    FROM destinatario_por_corte dpc
                    JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = dpc.id_expediente 
                        AND a.usuario_alta = dpc.destinatario_cierre 
                        AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD' 
                        AND a.fecha_alta::date <= dpc.fecha_corte 
                        AND (a.fecha_cierre IS NULL OR a.fecha_cierre::date > dpc.fecha_corte)
                    ORDER BY dpc.id_expediente, dpc.fecha_corte, a.fecha_alta DESC
                )
                SELECT 
                    to_char(dpc.fecha_corte, 'YYYY-MM') AS mes_label,
                    dpc.destinatario_cierre AS analyst,
                    SUM(CASE WHEN COALESCE(sac.tiene_subsanacion_abierta, false) THEN 0 ELSE 1 END) AS stock_propio,
                    SUM(CASE WHEN COALESCE(sac.tiene_subsanacion_abierta, false) THEN 1 ELSE 0 END) AS stock_subs
                FROM destinatario_por_corte dpc
                LEFT JOIN subsanacion_abierta_al_cierre sac ON sac.id_expediente = dpc.id_expediente AND sac.fecha_corte = dpc.fecha_corte
                WHERE dpc.destinatario_cierre = ANY(:targets)
                GROUP BY 1, 2
            """
            res_stock = conn.execute(text(sql_stock_hist), {"targets": analysts}).fetchall()
            for r in res_stock:
                k = (r[1], r[0])
                if k in grid:
                    grid[k]["STOCK_PROPIO"] = int(r[2] or 0)
                    grid[k]["STOCK_SUBS"] = int(r[3] or 0)

            curr_mes_label = now.strftime('%Y-%m')
            
            sql_stock_live = """
                SELECT 
                    up.destinatario_actual AS analyst,
                    COUNT(*) AS cant
                FROM mv_ultimo_pase up
                WHERE up.destinatario_actual = ANY(:targets)
                  AND NOT EXISTS (
                      SELECT 1 FROM mvw_ee_actividades_secgdu a
                      WHERE a.id_expediente = up.id_expediente
                        AND a.usuario_alta = up.destinatario_actual
                        AND a.estado = 'PENDIENTE'
                        AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                  )
                GROUP BY 1
            """
            res_stock_live = conn.execute(text(sql_stock_live), {"targets": analysts}).fetchall()
            for r in res_stock_live:
                k = (r[0], curr_mes_label)
                if k in grid:
                    grid[k]["STOCK_PROPIO"] = r[1]

            sql_subs_live = """
                SELECT 
                    up.destinatario_actual AS analyst,
                    COUNT(*) AS cant
                FROM mv_ultimo_pase up
                JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = up.id_expediente AND a.usuario_alta = up.destinatario_actual
                WHERE up.destinatario_actual = ANY(:targets)
                  AND a.estado = 'PENDIENTE'
                  AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                GROUP BY 1
            """
            res_subs_live = conn.execute(text(sql_subs_live), {"targets": analysts}).fetchall()
            for r in res_subs_live:
                k = (r[0], curr_mes_label)
                if k in grid:
                    grid[k]["STOCK_SUBS"] = r[1]

    except Exception as e:
        logger.error(f"Error querying analyst consolidado data: {e}")
        raise HTTPException(status_code=500, detail=str(e))

    result = []
    for analyst in analysts:
        for m_label in months_list:
            result.append(grid[(analyst, m_label)])

    set_cache(cache_key, result)
    return result



def _get_gerencia_analisis_produccion_data(gerencia_name: str, matview_name: str, fallback_analysts: list):
    try:
        with engine.connect() as conn:
            # Obtener analistas y buzones configurados activamente
            cfg_res = conn.execute(text("""
                SELECT DISTINCT usuario_sade AS usuario, nombre_completo, tipo
                FROM cfg_analistas_areas
                WHERE gerencia = :g AND activo = true
                UNION
                SELECT DISTINCT usuario_buzon AS usuario, usuario_buzon AS nombre_completo, 'buzon' AS tipo
                FROM cfg_gerencias_buzones_adicionales
                WHERE gerencia = :g;
            """), {"g": gerencia_name}).fetchall()
            
            # Deduplicar lista de usuarios respetando el orden
            analysts_set = set()
            analysts = []
            cfg_names = {}
            for r in cfg_res:
                u = r[0]
                if u not in analysts_set:
                    analysts_set.add(u)
                    analysts.append(u)
                if r[1] and r[1] != u:
                    cfg_names[u] = r[1]

            if not analysts:
                analysts = fallback_analysts

            # Nombres legibles de analistas
            users_res = conn.execute(text("SELECT usuario, apellido_nombre FROM datos_usuario WHERE usuario = ANY(:a)"), {"a": analysts}).fetchall()
            names_map = {u[0]: u[1] for u in users_res if u[1]}
            for u, n in cfg_names.items():
                if u not in names_map or not names_map[u]:
                    names_map[u] = n

            # 1. Producción mensual por analista y mes (ING y EGR desde Marzo 2026 en adelante)
            # Regla de ingreso: solo se contabiliza como ING si el remitente/contraparte NO pertenece al área
            prod_mes_sql = f"""
                SELECT 
                    mes_label,
                    anio,
                    mes,
                    analista,
                    COUNT(DISTINCT CASE WHEN tipo_evento = 'ING' AND NOT (contraparte = ANY(:a_area)) THEN id_expediente END) AS cant_ingresos,
                    COUNT(DISTINCT CASE WHEN tipo_evento = 'EGR' THEN id_expediente END) AS cant_egresos,
                    COUNT(DISTINCT id_expediente) AS exp_intervenidos,
                    COUNT(*) AS total_pases
                FROM {matview_name}
                WHERE mes_label >= '2026-03'
                GROUP BY mes_label, anio, mes, analista
                ORDER BY mes_label DESC, analista ASC
            """
            rows_prod = [dict(r._mapping) for r in conn.execute(text(prod_mes_sql), {"a_area": analysts}).fetchall()]

            # 1.b Stock mensual histórico (Stock Propio y Subsanación al cierre de cada mes)
            monthly_stock_sql = f"""
                WITH universo_ppp AS (
                    SELECT DISTINCT id_expediente 
                    FROM {matview_name}
                ),
                fechas_corte AS (
                    SELECT (date_trunc('month', mes) + interval '1 month - 1 day')::date AS fecha_corte,
                           to_char(mes, 'YYYY-MM') AS mes_label
                    FROM generate_series('2026-03-01'::date, CURRENT_DATE, '1 month') mes
                ),
                destinatario_por_corte AS (
                    SELECT DISTINCT ON (u.id_expediente, fc.fecha_corte)
                        u.id_expediente,
                        fc.fecha_corte,
                        fc.mes_label,
                        p.destinatario AS analista_cierre
                    FROM universo_ppp u
                    CROSS JOIN fechas_corte fc
                    JOIN mvw_ee_pases_secgdu p ON p.id_expediente = u.id_expediente AND p.fecha::date <= fc.fecha_corte
                    ORDER BY u.id_expediente, fc.fecha_corte, p.fecha DESC
                ),
                subsanacion_abierta AS (
                    SELECT DISTINCT ON (dpc.id_expediente, dpc.fecha_corte)
                        dpc.id_expediente,
                        dpc.fecha_corte,
                        true AS tiene_subs
                    FROM destinatario_por_corte dpc
                    JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = dpc.id_expediente
                        AND a.usuario_alta = dpc.analista_cierre
                        AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                        AND a.fecha_alta::date <= dpc.fecha_corte
                        AND (a.fecha_cierre IS NULL OR a.fecha_cierre::date > dpc.fecha_corte)
                    ORDER BY dpc.id_expediente, dpc.fecha_corte, a.fecha_alta DESC
                )
                SELECT 
                    dpc.mes_label,
                    dpc.analista_cierre AS analista,
                    COUNT(*) AS total_stock,
                    COUNT(CASE WHEN sa.tiene_subs THEN 1 END) AS subs,
                    COUNT(CASE WHEN sa.tiene_subs IS NULL THEN 1 END) AS propio
                FROM destinatario_por_corte dpc
                LEFT JOIN subsanacion_abierta sa ON sa.id_expediente = dpc.id_expediente AND sa.fecha_corte = dpc.fecha_corte
                WHERE dpc.analista_cierre = ANY(:a)
                GROUP BY dpc.mes_label, dpc.analista_cierre;
            """
            try:
                monthly_stock_rows = conn.execute(text(monthly_stock_sql), {"a": analysts}).fetchall()
                stock_map = {(r[0], r[1]): {"stock_propio": r[4], "stock_subs": r[3], "stock_total": r[2]} for r in monthly_stock_rows}
            except Exception as ex_m_stock:
                logger.warning(f"No se pudo calcular stock mensual histórico: {ex_m_stock}")
                stock_map = {}

            for r in rows_prod:
                r["analista_nombre"] = names_map.get(r["analista"], r["analista"])
                st = stock_map.get((r["mes_label"], r["analista"]), {"stock_propio": 0, "stock_subs": 0, "stock_total": 0})
                r["stock_propio"] = st["stock_propio"]
                r["stock_subs"] = st["stock_subs"]
                r["stock_total"] = st["stock_total"]

            # 2. Desglose por trata intervenida (desde Marzo 2026 en adelante)
            tratas_sql = f"""
                SELECT 
                    trata,
                    descripcion_trata,
                    analista,
                    mes_label,
                    COUNT(DISTINCT CASE WHEN tipo_evento = 'ING' AND NOT (contraparte = ANY(:a_area)) THEN id_expediente END) AS cant_ingresos,
                    COUNT(DISTINCT CASE WHEN tipo_evento = 'EGR' THEN id_expediente END) AS cant_egresos,
                    COUNT(DISTINCT id_expediente) AS exp_intervenidos
                FROM {matview_name}
                WHERE mes_label >= '2026-03'
                GROUP BY trata, descripcion_trata, analista, mes_label
                ORDER BY exp_intervenidos DESC
            """
            rows_tratas = [dict(r._mapping) for r in conn.execute(text(tratas_sql), {"a_area": analysts}).fetchall()]
            for r in rows_tratas:
                r["analista_nombre"] = names_map.get(r["analista"], r["analista"])

            # 3. Stock actual en poder de los analistas y estado de subsanación
            stock_sql = """
                SELECT 
                    up.destinatario_actual AS analista,
                    up.id_expediente,
                    t.expediente,
                    COALESCE(t.trata, 'SIN TRATA') AS trata,
                    COALESCE(t.descripcion_trata, 'Sin descripción') AS descripcion_trata,
                    to_char(up.fecha_ultimo_pase, 'YYYY-MM-DD HH24:MI:SS') AS fecha_ultimo_pase,
                    (CURRENT_DATE - up.fecha_ultimo_pase::date) AS dias_en_poder,
                    EXISTS (
                        SELECT 1 FROM mvw_ee_actividades_secgdu a
                        WHERE a.id_expediente = up.id_expediente
                          AND a.usuario_alta = up.destinatario_actual
                          AND a.estado = 'PENDIENTE'
                          AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                    ) AS tiene_subsanacion
                FROM mv_ultimo_pase up
                LEFT JOIN mvw_expedientes_tratas_secgdu t ON t.id_expediente = up.id_expediente
                WHERE up.destinatario_actual = ANY(:a)
                ORDER BY dias_en_poder DESC
            """
            rows_stock = [dict(r._mapping) for r in conn.execute(text(stock_sql), {"a": analysts}).fetchall()]
            stock_summary = {}
            for r in rows_stock:
                r["analista_nombre"] = names_map.get(r["analista"], r["analista"])
                u = r["analista"]
                if u not in stock_summary:
                    stock_summary[u] = {"stock_total": 0, "stock_propio": 0, "stock_subs": 0}
                stock_summary[u]["stock_total"] += 1
                if r.get("tiene_subsanacion"):
                    stock_summary[u]["stock_subs"] += 1
                else:
                    stock_summary[u]["stock_propio"] += 1

            # Sincronizar el mes en curso con el stock real actual (mv_ultimo_pase)
            current_month_label = datetime.now().strftime("%Y-%m")
            for r in rows_prod:
                if r["mes_label"] == current_month_label:
                    u = r["analista"]
                    curr_stk = stock_summary.get(u, {"stock_total": 0, "stock_propio": 0, "stock_subs": 0})
                    r["stock_propio"] = curr_stk["stock_propio"]
                    r["stock_subs"] = curr_stk["stock_subs"]
                    r["stock_total"] = curr_stk["stock_total"]

            # 4. Detalle de expedientes intervenidos (desde Marzo 2026 en adelante)
            exp_sql = f"""
                SELECT DISTINCT ON (id_expediente, analista, mes_label, tipo_evento)
                    id_expediente,
                    expediente,
                    trata,
                    descripcion_trata,
                    analista,
                    tipo_evento,
                    contraparte AS destinatario,
                    motivo,
                    fecha_evento AS fecha_pase,
                    fecha_primer_ingreso,
                    fecha_ultimo_egreso,
                    dias_en_gerencia,
                    mes_label,
                    anio,
                    mes
                FROM {matview_name}
                WHERE mes_label >= '2026-03'
                  AND (tipo_evento != 'ING' OR NOT (contraparte = ANY(:a_area)))
                ORDER BY id_expediente, analista, mes_label, tipo_evento, fecha_evento DESC
            """
            rows_exp = [dict(r._mapping) for r in conn.execute(text(exp_sql), {"a_area": analysts}).fetchall()]
            for r in rows_exp:
                r["analista_nombre"] = names_map.get(r["analista"], r["analista"])

            # 5. Obtener meta del mes en curso si es publico_privado
            meta_mes_info = None
            if gerencia_name == "publico_privado":
                try:
                    curr_label = datetime.now().strftime("%Y-%m")
                    meta_row = conn.execute(text("""
                        SELECT anio, mes, mes_label, meta_egresos, dias_laborables_mes, promedio_historico_base,
                               promedio_ingresos, stock_propio_base, pct_reduccion_stock
                        FROM metas_productividad_ppp
                        WHERE mes_label = :lbl
                        LIMIT 1
                    """), {"lbl": curr_label}).fetchone()
                    if meta_row:
                        meta_mes_info = dict(meta_row._mapping)
                except Exception as ex_meta:
                    logger.warning(f"No se pudo cargar meta de productividad PPP: {ex_meta}")

            return {
                "gerencia": gerencia_name,
                "analistas": [
                    {"usuario": a, "nombre": names_map.get(a, a)} for a in analysts
                ],
                "produccion_mensual": rows_prod,
                "tratas_distribucion": rows_tratas,
                "stock_actual": rows_stock,
                "stock_summary": stock_summary,
                "expedientes": rows_exp,
                "meta_actual": meta_mes_info
            }
    except Exception as e:
        logger.error(f"Error en analisis_produccion para {gerencia_name}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/publico_privado/analisis_produccion")
def get_publico_privado_analisis_produccion(current_user: User = Depends(get_current_user)):
    return _get_gerencia_analisis_produccion_data(
        "publico_privado", 
        "mvw_publico_privado_produccion", 
        ["NDEFAVERI", "NARGANDONAJULIO", "DGIUR-GERENCIAPPP", "DGIUR-SGOPU", "E.SALERNO", "JOSPINASUAREZ", "AESCOBARDELCID", "EWILLIAN"]
    )

@router.get("/api/reporte/copua/analisis_produccion")
def get_copua_analisis_produccion(current_user: User = Depends(get_current_user)):
    return _get_gerencia_analisis_produccion_data(
        "copua", 
        "mvw_copua_produccion", 
        ["CAPUAM-02", "GCTELLA", "MZURZOLO"]
    )

@router.get("/api/reporte/privada/analisis_produccion")
def get_privada_analisis_produccion(current_user: User = Depends(get_current_user)):
    return _get_gerencia_analisis_produccion_data(
        "privada", 
        "mvw_privada_produccion", 
        ["DGIUR-PRIVADA", "DGIUR-01", "SERODRIGUEZMOREIRA", "JFIGUEROALEONE", "PBRANDIMARTI", "VGAYTAN"]
    )

@router.get("/api/reporte/{gerencia}/config/all")
async def get_gerencia_config(gerencia: str, current_user: User = Depends(get_current_user)):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
    try:
        with engine.connect() as conn:
            query = text("""
                SELECT trata_reporte, buzones_ingreso, analistas_oficiales, acronimos_egreso, buzones_ingreso_intervenciones
                FROM cfg_gestion_metas
                WHERE gerencia = :g
            """)
            result = conn.execute(query, {"g": gerencia_clean})
            config_data = {}
            for r in result.fetchall():
                config_data[r[0]] = {
                    "buzones_ingreso": r[1] or [],
                    "analistas_oficiales": r[2] or [],
                    "acronimos_egreso": r[3] or [],
                    "buzones_ingreso_intervenciones": r[4] or []
                }
            return config_data
    except Exception as e:
        logger.error(f"Error fetching gerencia config: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/{gerencia}/consolidado")
def get_reporte_consolidado_gerencia(gerencia: str, current_user: User = Depends(get_current_user)):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'

    _ck = f"consolidado_{gerencia_clean}"
    hit, data = cached_response(_ck, ttl_seconds=120)
    if hit:
        return data
        
    if gerencia_clean not in TRAMITES_CONFIG:
        raise HTTPException(status_code=404, detail="Gerencia no encontrada.")
    
    trata_codes = list(TRAMITES_CONFIG[gerencia_clean].keys())
    
    # Obtener el último cuatrimestre completo + mes actual (5 meses total)
    now = datetime.now()
    months_list = []
    curr_y, curr_m = now.year, now.month
    
    for i in range(5):
        months_list.append(f"({curr_y}, {curr_m})")
        curr_m -= 1
        if curr_m == 0:
            curr_m = 12
            curr_y -= 1
            
    months_filter = ", ".join(months_list)
    
    try:
        with engine.connect() as conn:
            if gerencia_clean in ['instalaciones', 'morfologia', 'contable', 'etapa_proyecto', 'catastro', 'aph', 'usos', 'regularizacion']:
                modular_months = []
                m_y, m_m = now.year, now.month
                for _ in range(5):
                    modular_months.append(f"'{m_y}-{str(m_m).zfill(2)}'")
                    m_m -= 1
                    if m_m == 0: m_m = 12; m_y -= 1

                interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"

                sql = f"""
                    WITH periodos(mes_label) AS (
                        SELECT * FROM (VALUES {", ".join([f"({m})" for m in modular_months])}) as t(m)
                    ),
                    ing AS (
                        SELECT to_char(fecha_ingreso, 'YYYY-MM') as mes_label, 
                               CASE WHEN trata = ANY(:tratas_oficiales) THEN trata ELSE 'INTERVENCIONES' END as trata, 
                               COUNT(*) as cant
                        FROM mv_{gerencia_clean}_ingresos_eventos
                        GROUP BY 1, 2
                    ),
                    egr_ef AS (
                        SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, trata, COUNT(*) as cant
                        FROM mv_{gerencia_clean}_gedos_egreso
                        GROUP BY 1, 2
                        UNION ALL
                        SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, 'INTERVENCIONES' as trata, COUNT(*) as cant
                        FROM {interv_egr_table}
                        GROUP BY 1, 2
                    ),
                    egr_ne AS (
                        SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM') as mes_label, 
                               CASE WHEN trata = ANY(:tratas_oficiales) THEN trata ELSE 'INTERVENCIONES' END as trata, 
                               COUNT(*) as cant
                        FROM mv_{gerencia_clean}_egresos_no_efectivos
                        GROUP BY 1, 2
                    ),
                    stock_data AS (
                        SELECT mes_label, 
                               CASE WHEN trata = ANY(:tratas_oficiales) THEN trata ELSE 'INTERVENCIONES' END as trata,
                               SUM(CASE WHEN categoria = 'STOCK_PROPIO' THEN cant_expedientes ELSE 0 END) as stock_propio,
                               SUM(CASE WHEN categoria = 'SUBSANACION' THEN cant_expedientes ELSE 0 END) as stock_subs
                        FROM mv_{gerencia_clean}_stock_historico
                        GROUP BY 1, 2
                    ),
                    config_order AS (
                        SELECT * FROM (VALUES {", ".join([f"('{c}', {i})" for i, c in enumerate(trata_codes)])}) as t(trata_code, ord)
                    ),
                    current_stock AS (
                        SELECT trata, COUNT(*) as cant FROM mv_{gerencia_clean}_stock_propio GROUP BY 1
                        UNION ALL
                        SELECT 'INTERVENCIONES' as trata, COUNT(*) as cant FROM mv_{gerencia_clean}_intervenciones_stock GROUP BY 1
                    ),
                    current_subs AS (
                        SELECT trata, COUNT(*) as cant FROM mv_{gerencia_clean}_subsanaciones GROUP BY 1
                        UNION ALL
                        SELECT 'INTERVENCIONES' as trata, COUNT(*) as cant FROM mv_{gerencia_clean}_intervenciones_subs GROUP BY 1
                    )
                    SELECT 
                        et.trata as "COD TRATA", 
                        et.descripcion_trata as "DETALLE TRATA",
                        p.mes_label,
                        to_number(split_part(p.mes_label, '-', 1), '9999') as anio,
                        to_number(split_part(p.mes_label, '-', 2), '99') as mes,
                        COALESCE(i.cant, 0) as "ING",
                        COALESCE(ef.cant, 0) as "EGR_EF",
                        COALESCE(ne.cant, 0) as "EGR_NE",
                        CASE 
                            WHEN p.mes_label = to_char(CURRENT_DATE, 'YYYY-MM') THEN COALESCE(cs.cant, 0)
                            ELSE COALESCE(SUM(s.stock_propio), 0)
                        END as "STOCK_PROPIO",
                        CASE 
                            WHEN p.mes_label = to_char(CURRENT_DATE, 'YYYY-MM') THEN COALESCE(csub.cant, 0)
                            ELSE COALESCE(SUM(s.stock_subs), 0)
                        END as "STOCK_SUBS"
                    FROM periodos p
                    CROSS JOIN (
                        SELECT v.trata_code as trata,
                               COALESCE(
                                   (SELECT descripcion_trata FROM cfg_gestion_metas WHERE trata_reporte = v.trata_code AND gerencia = :g LIMIT 1),
                                   (SELECT descripcion_trata FROM cfg_gestion_metas WHERE v.trata_code = ANY(tratas_incluidas) AND gerencia = :g LIMIT 1),
                                   v.trata_code
                               ) as descripcion_trata
                        FROM (VALUES {", ".join([f"('{c}')" for c in trata_codes if c != 'INTERVENCIONES'])}) as v(trata_code)
                        UNION ALL
                        SELECT 'INTERVENCIONES', 'Intervenciones'
                    ) et
                    JOIN config_order o ON et.trata = o.trata_code
                    LEFT JOIN ing i ON i.mes_label = p.mes_label AND i.trata = et.trata
                    LEFT JOIN egr_ef ef ON ef.mes_label = p.mes_label AND ef.trata = et.trata
                    LEFT JOIN egr_ne ne ON ne.mes_label = p.mes_label AND ne.trata = et.trata
                    LEFT JOIN stock_data s ON s.mes_label = p.mes_label AND s.trata = et.trata
                    LEFT JOIN current_stock cs ON p.mes_label = to_char(CURRENT_DATE, 'YYYY-MM') AND cs.trata = et.trata
                    LEFT JOIN current_subs csub ON p.mes_label = to_char(CURRENT_DATE, 'YYYY-MM') AND csub.trata = et.trata
                    GROUP BY p.mes_label, 1, 2, 3, 4, o.ord, i.cant, ef.cant, ne.cant, cs.cant, csub.cant
                    ORDER BY o.ord, anio DESC, mes DESC
                """
                params = {"tratas_oficiales": [t for t in trata_codes if t != 'INTERVENCIONES'], "g": gerencia_clean}
            else:
                sql = f"""
                    WITH config_order AS (
                        SELECT * FROM (VALUES {", ".join([f"('{c}', {i})" for i, c in enumerate(trata_codes)])}) as t(trata_code, ord)
                    )
                    SELECT h.* FROM mvw_reporte_historico_{gerencia_clean} h
                    JOIN config_order o ON h."COD TRATA" = o.trata_code
                    WHERE (h.anio, h.mes) IN ({months_filter})
                    ORDER BY o.ord, h.anio DESC, h.mes DESC
                """
                params = {}

            result = conn.execute(text(sql), params)
            df = pd.DataFrame(result.fetchall(), columns=result.keys())
            
            expected_targets = {}
            try:
                with conn.begin_nested():
                    mes_cal = '2026-07-01'
                    month_res = conn.execute(text(f"SELECT mes_calendario FROM mv_plan_metas_{gerencia_clean} ORDER BY abs(extract(epoch from (mes_calendario::timestamp - CURRENT_TIMESTAMP))) ASC LIMIT 1")).fetchone()
                    if month_res:
                        mes_cal = month_res[0]

                    metas_query = f"SELECT TRIM(trata) as trata, egresos_totales_plan as nueva_meta_produccion FROM mv_plan_metas_{gerencia_clean} WHERE mes_calendario = :mes"
                    res_metas = conn.execute(text(metas_query), {"mes": mes_cal})
                    for row in res_metas:
                        r_dict = row._mapping
                        if r_dict["trata"]:
                            val = round(r_dict["nueva_meta_produccion"] or 0)
                            if val > 0:
                                expected_targets[str(r_dict["trata"]).strip().upper()] = val
            except Exception as e:
                logger.warning(f"No se pudo consultar mv_plan_metas_{gerencia_clean}, usando fallback: {e}")

            # Fallback para tratas sin meta asignada o con meta 0 (mismo criterio que familias)
            fallbacks = calculate_all_trata_expected_egresos_batch(conn, gerencia_clean, trata_codes + ['INTERVENCIONES'])
            for t_code in trata_codes + ['INTERVENCIONES']:
                t_u = t_code.strip().upper()
                if expected_targets.get(t_u, 0) <= 0:
                    expected_targets[t_u] = fallbacks.get(t_u, 0)

            if "INTERVENCIONES" not in expected_targets or expected_targets["INTERVENCIONES"] <= 0:
                expected_targets["INTERVENCIONES"] = round(calculate_trata_expected_egresos(conn, gerencia_clean, 'INTERVENCIONES'))

            config_for_g = TRAMITES_CONFIG.get(gerencia_clean, {})
            if "DETALLE TRATA" in df.columns:
                def _resolve_detalle(row):
                    cur = row.get("DETALLE TRATA")
                    cod = row.get("COD TRATA")
                    if not cur or cur == cod or str(cur).strip() == str(cod).strip():
                        return config_for_g.get(cod, {}).get("nombre", cur)
                    return cur
                df["DETALLE TRATA"] = df.apply(_resolve_detalle, axis=1)
            df["acronimos"] = df["COD TRATA"].apply(lambda x: config_for_g.get(x, {}).get("acronimos", ""))
            df["meta_egr_prom"] = df["COD TRATA"].apply(lambda x: expected_targets.get(str(x).strip().upper(), 0))
            
            result = df.to_dict(orient='records')
            set_cache(_ck, result)
            return result
    except Exception as e:
        logger.error(f"Error en consolidado: {e}")
        raise HTTPException(status_code=500, detail=str(e))




@router.get("/api/reporte/{gerencia}/metas")
async def get_metas_proyeccion(gerencia: str, trata: Optional[str] = None, current_user: User = Depends(get_current_user)):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
    try:
        with engine.connect() as conn:
            interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos"
            
            trata_filter = "TRUE"
            egr_trata_filter = "TRUE"
            if trata:
                trata_clean = trata.strip()
                if trata_clean == 'INTERVENCIONES':
                    trata_filter = f"TRIM(trata) NOT IN (SELECT TRIM(unnest(tratas_incluidas)) FROM cfg_gestion_metas WHERE gerencia = '{gerencia_clean}')"
                    egr_trata_filter = "TRIM(trata) = 'INTERVENCIONES'"
                else:
                    trata_filter = f"TRIM(trata) = '{trata_clean}'"
                    egr_trata_filter = f"TRIM(trata) = '{trata_clean}'"

            sql_hist = f"""
                WITH ing AS (
                    SELECT to_char(fecha_ingreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                    FROM mv_{gerencia_clean}_ingresos_eventos
                    WHERE {trata_filter}
                    GROUP BY 1
                ),
                egr AS (
                    SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                    FROM (
                        SELECT fecha_egreso, trata FROM mv_{gerencia_clean}_gedos_egreso
                        UNION ALL
                        SELECT fecha_egreso, 'INTERVENCIONES' as trata FROM {interv_egr_table}
                    ) t_egr
                    WHERE {egr_trata_filter}
                    GROUP BY 1
                ),
                egr_ne AS (
                    SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM') as mes_label, COUNT(*) as cant
                    FROM mv_{gerencia_clean}_egresos_no_efectivos
                    WHERE {trata_filter}
                    GROUP BY 1
                ),
                stock AS (
                    SELECT mes_label, 
                           SUM(CASE WHEN categoria = 'STOCK_PROPIO' THEN cant_expedientes ELSE 0 END) as stock_sector, 
                           SUM(CASE WHEN categoria = 'SUBSANACION' THEN cant_expedientes ELSE 0 END) as stock_corriente
                    FROM mv_{gerencia_clean}_stock_historico
                    WHERE {trata_filter}
                    GROUP BY 1
                )
                SELECT 
                    s.mes_label,
                    COALESCE(i.cant, 0) as ingresos,
                    COALESCE(e.cant, 0) + COALESCE(ne.cant, 0) as egresos_totales,
                    COALESCE(s.stock_sector, 0) as stock_sector,
                    COALESCE(s.stock_corriente, 0) as stock_corriente,
                    FALSE as es_proyeccion
                FROM stock s
                LEFT JOIN ing i ON i.mes_label = s.mes_label
                LEFT JOIN egr e ON e.mes_label = s.mes_label
                LEFT JOIN egr_ne ne ON ne.mes_label = s.mes_label
                ORDER BY s.mes_label ASC
            """
            
            result = conn.execute(text(sql_hist))
            hist_data = [dict(row._mapping) for row in result]
            
            if not hist_data:
                return {"history": [], "projection": [], "metas": {}}

            current_month_str = datetime.now().strftime('%Y-%m')
            complete_months = [d for d in hist_data if d['mes_label'] < current_month_str]
            recent = complete_months[-6:] if len(complete_months) >= 6 else complete_months
            
            def calculate_median(values):
                if not values:
                    return 0
                sorted_vals = sorted(values)
                n = len(sorted_vals)
                mid = n // 2
                if n % 2 == 1:
                    return sorted_vals[mid]
                else:
                    return (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0

            avg_ing = calculate_median([float(d['ingresos']) for d in recent])
            avg_egr = calculate_median([float(d['egresos_totales']) for d in recent])
            current_sector = float(hist_data[-1]['stock_sector'])
            current_corriente = float(hist_data[-1]['stock_corriente'])
            
            duracion_dias = 90.0
            if trata and trata != 'INTERVENCIONES':
                try:
                    dur_res = conn.execute(text("""
                        SELECT COALESCE(dias_propio_sector_este_ano, dias_propio_sector, 90)
                        FROM planificacion_tiempos_tramitacion_resumen
                        WHERE gerencia = :g AND trata = :t
                        LIMIT 1
                    """), {"g": gerencia_clean, "t": trata}).fetchone()
                    if dur_res and dur_res[0]:
                        duracion_dias = float(dur_res[0])
                except Exception as dur_err:
                    conn.rollback()
                    logger.warning(f"Error obteniendo duracion de resolucion: {dur_err}")
            
            healthy_corriente_target = avg_ing * (duracion_dias / 30.0)
            excess_corriente = max(0.0, current_corriente - healthy_corriente_target)
            
            meta_maint = avg_ing
            meta_clean_required = (current_sector / 6.0) + (excess_corriente / 3.0)
            
            db_expected_target = None
            db_ingresos_promedio = None
            try:
                mes_cal = '2026-07-01'
                month_res = conn.execute(text(f"SELECT mes_calendario FROM mv_plan_metas_{gerencia_clean} ORDER BY abs(extract(epoch from (mes_calendario::timestamp - CURRENT_TIMESTAMP))) ASC LIMIT 1")).fetchone()
                if month_res:
                    mes_cal = month_res[0]

                if trata and trata != 'INTERVENCIONES':
                    meta_res = conn.execute(text(f"SELECT COALESCE(egresos_totales_plan, 0), COALESCE(ingresos_promedio, 0) FROM mv_plan_metas_{gerencia_clean} WHERE TRIM(UPPER(trata)) = :t AND mes_calendario = :mes LIMIT 1"), {"t": trata.strip().upper(), "mes": mes_cal}).fetchone()
                    if meta_res:
                        db_expected_target = float(meta_res[0])
                        db_ingresos_promedio = float(meta_res[1])
                elif trata == 'INTERVENCIONES':
                    meta_res = conn.execute(text(f"SELECT COALESCE(egresos_totales_plan, 0), COALESCE(ingresos_promedio, 0) FROM mv_plan_metas_{gerencia_clean} WHERE TRIM(UPPER(trata)) = 'INTERVENCIONES' AND mes_calendario = :mes LIMIT 1"), {"mes": mes_cal}).fetchone()
                    if meta_res:
                        db_expected_target = float(meta_res[0])
                        db_ingresos_promedio = float(meta_res[1])
                    else:
                        db_expected_target = float(calculate_trata_expected_egresos(conn, gerencia_clean, 'INTERVENCIONES'))
                        db_ingresos_promedio = avg_ing
                else:
                    sum_res = conn.execute(text(f"SELECT SUM(COALESCE(egresos_totales_plan, 0)), SUM(COALESCE(ingresos_promedio, 0)) FROM mv_plan_metas_{gerencia_clean} WHERE mes_calendario = :mes"), {"mes": mes_cal}).fetchone()
                    if sum_res and sum_res[0] is not None:
                        db_expected_target = float(sum_res[0])
                        db_ingresos_promedio = float(sum_res[1])
                    
                    has_int = conn.execute(text(f"SELECT COUNT(*) FROM mv_plan_metas_{gerencia_clean} WHERE TRIM(UPPER(trata)) = 'INTERVENCIONES' AND mes_calendario = :mes"), {"mes": mes_cal}).scalar() or 0
                    if not has_int:
                        int_fallback = float(calculate_trata_expected_egresos(conn, gerencia_clean, 'INTERVENCIONES'))
                        db_expected_target = (db_expected_target or 0.0) + int_fallback
                        db_ingresos_promedio = (db_ingresos_promedio or 0.0) + avg_ing
            except Exception as meta_err:
                conn.rollback()
                logger.warning(f"Error obteniendo egresos/ingresos de mv_plan_metas_{gerencia_clean}: {meta_err}")

            if db_ingresos_promedio is not None:
                avg_ing = db_ingresos_promedio
                meta_maint = avg_ing

            if db_expected_target is not None:
                meta_total_target = db_expected_target
            else:
                meta_total_target = max(meta_maint / 0.75, meta_clean_required / 0.25)
            
            meta_maint_allocated = meta_total_target * 0.75
            meta_clean_allocated = meta_total_target * 0.25
            
            projection_current = []
            projection_target = []
            
            if complete_months:
                last_hist = complete_months[-1]
                temp_sector_current = float(last_hist['stock_sector'])
                temp_corriente_current = float(last_hist['stock_corriente'])
                temp_sector_target = float(last_hist['stock_sector'])
                temp_corriente_target = float(last_hist['stock_corriente'])
                
                last_dt = datetime.strptime(last_hist['mes_label'], '%Y-%m')
                for i in range(1, 13):
                    next_month = (last_dt.month - 1 + i) % 12 + 1
                    next_year = last_dt.year + ((last_dt.month - 1 + i) // 12)
                    mes_label = f"{next_year}-{next_month:02d}"
                    
                    # Trend actual
                    temp_sector_current = max(0.0, temp_sector_current + (avg_ing * 0.25) - (avg_egr * 0.25))
                    temp_corriente_current = max(0.0, temp_corriente_current + (avg_ing * 0.75) - (avg_egr * 0.75))
                    projection_current.append({
                        "mes_label": mes_label,
                        "ingresos": round(avg_ing),
                        "egresos_totales": round(avg_egr),
                        "stock_sector": round(temp_sector_current),
                        "stock_corriente": round(temp_corriente_current),
                        "es_proyeccion": True,
                        "escenario": "actual"
                    })
                    
                    # Trend objetivo
                    monthly_target = meta_total_target
                    temp_sector_target = max(0.0, temp_sector_target - (monthly_target * 0.25))
                    temp_corriente_target = max(0.0, temp_corriente_target + avg_ing - (monthly_target * 0.75))
                    projection_target.append({
                        "mes_label": mes_label,
                        "ingresos": round(avg_ing),
                        "egresos_totales": round(monthly_target),
                        "stock_sector": round(temp_sector_target),
                        "stock_corriente": round(temp_corriente_target),
                        "es_proyeccion": True,
                        "escenario": "objetivo"
                    })

            projection_target_db = []
            try:
                plan_trata_filter = f"TRIM(trata) = '{trata}'" if trata and trata != 'INTERVENCIONES' else "TRUE"
                plan_sql = f"""
                    SELECT nro_mes, to_char(mes_calendario, 'YYYY-MM') as mes_label,
                           SUM(COALESCE(ingresos_promedio, 0)) as ingresos,
                           SUM(COALESCE(egresos_totales_plan, 0)) as egresos_totales,
                           SUM(COALESCE(stock_sector_fin, 0)) as stock_sector,
                           SUM(COALESCE(stock_corriente, 0)) as stock_corriente
                    FROM mv_plan_metas_{gerencia_clean}
                    WHERE {plan_trata_filter} AND mes_calendario >= '2026-06-01'
                    GROUP BY 1, 2
                    ORDER BY 1 ASC
                """
                plan_res = conn.execute(text(plan_sql))
                for row in plan_res:
                    r_dict = row._mapping
                    projection_target_db.append({
                        "mes_label": r_dict["mes_label"],
                        "ingresos": round(float(r_dict["ingresos"])),
                        "egresos_totales": round(float(r_dict["egresos_totales"])),
                        "stock_sector": round(float(r_dict["stock_sector"])),
                        "stock_corriente": round(float(r_dict["stock_corriente"])),
                        "es_proyeccion": True,
                        "escenario": "objetivo"
                    })
            except Exception as plan_err:
                conn.rollback()
                logger.warning(f"No se pudo consultar mv_plan_metas_{gerencia_clean}, usando fallback matemático: {plan_err}")

            if projection_target_db:
                projection_target = projection_target_db

            capacidad_limpieza_actual = avg_egr * 0.25
            meses_barrido_estimado = current_sector / capacidad_limpieza_actual if capacidad_limpieza_actual > 0 else 999

            return {
                "history": hist_data,
                "projection_current": projection_current,
                "projection_target": projection_target,
                "metas": {
                    "avg_ing": round(avg_ing),
                    "avg_egr_actual": round(avg_egr),
                    "meta_mantenimiento": round(meta_maint_allocated),
                    "meta_limpieza_objetivo": round(meta_clean_allocated),
                    "meta_total_recomendada": round(meta_total_target),
                    "meses_barrido_actual": round(meses_barrido_estimado),
                    "duracion_resolucion": round(duracion_dias)
                }
            }
    except Exception as e:
        logger.error(f"Error en metas proyección: {e}")
        raise HTTPException(status_code=500, detail=str(e))

def calculate_single_trata_fallback(conn, gerencia_clean: str, t_upper: str) -> tuple:
    try:
        interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"
        sql_hist = f"""
            WITH ing AS (
                SELECT to_char(fecha_ingreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                FROM mv_{gerencia_clean}_ingresos_eventos
                WHERE TRIM(trata) = :t
                GROUP BY 1
            ),
            egr AS (
                SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                FROM (
                    SELECT fecha_egreso, trata FROM mv_{gerencia_clean}_gedos_egreso
                    UNION ALL
                    SELECT fecha_egreso, 'INTERVENCIONES' as trata FROM {interv_egr_table}
                ) t_egr
                WHERE TRIM(trata) = :t
                GROUP BY 1
            ),
            egr_ne AS (
                SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM') as mes_label, COUNT(*) as cant
                FROM mv_{gerencia_clean}_egresos_no_efectivos
                WHERE TRIM(trata) = :t
                GROUP BY 1
            ),
            stock AS (
                SELECT mes_label, 
                       SUM(CASE WHEN categoria = 'STOCK_PROPIO' THEN cant_expedientes ELSE 0 END) as stock_sector, 
                       SUM(CASE WHEN categoria = 'SUBSANACION' THEN cant_expedientes ELSE 0 END) as stock_corriente
                FROM mv_{gerencia_clean}_stock_historico
                WHERE TRIM(trata) = :t
                GROUP BY 1
            )
            SELECT 
                s.mes_label,
                COALESCE(i.cant, 0) as ingresos,
                COALESCE(e.cant, 0) + COALESCE(ne.cant, 0) as egresos_totales,
                COALESCE(s.stock_sector, 0) as stock_sector,
                COALESCE(s.stock_corriente, 0) as stock_corriente
            FROM stock s
            LEFT JOIN ing i ON i.mes_label = s.mes_label
            LEFT JOIN egr e ON e.mes_label = s.mes_label
            LEFT JOIN egr_ne ne ON ne.mes_label = s.mes_label
            ORDER BY s.mes_label ASC
        """
        result = conn.execute(text(sql_hist), {"t": t_upper})
        hist_data = [dict(row._mapping) for row in result]
        
        if not hist_data:
            return 0, 0

        current_month_str = datetime.now().strftime('%Y-%m')
        complete_months = [d for d in hist_data if d['mes_label'] < current_month_str]
        recent = complete_months[-6:] if len(complete_months) >= 6 else complete_months
        
        if not recent:
            recent = hist_data

        def calculate_median(values):
            if not values:
                return 0
            sorted_vals = sorted(values)
            n = len(sorted_vals)
            mid = n // 2
            if n % 2 == 1:
                return sorted_vals[mid]
            else:
                return (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0

        avg_ing = calculate_median([float(d['ingresos']) for d in recent])
        avg_egr = calculate_median([float(d['egresos_totales']) for d in recent])
        current_sector = float(hist_data[-1]['stock_sector'])
        current_corriente = float(hist_data[-1]['stock_corriente'])
        
        duracion_dias = 90.0
        try:
            dur_res = conn.execute(text("""
                SELECT COALESCE(dias_propio_sector_este_ano, dias_propio_sector, 90)
                FROM planificacion_tiempos_tramitacion_resumen
                WHERE gerencia = :g AND trata = :t
                LIMIT 1
            """), {"g": gerencia_clean, "t": t_upper}).fetchone()
            if dur_res and dur_res[0]:
                duracion_dias = float(dur_res[0])
        except Exception:
            pass
        
        healthy_corriente_target = avg_ing * (duracion_dias / 30.0)
        excess_corriente = max(0.0, current_corriente - healthy_corriente_target)
        
        meta_maint = avg_ing
        meta_clean_required = (current_sector / 6.0) + (excess_corriente / 3.0)
        
        meta_total_target = max(meta_maint / 0.75, meta_clean_required / 0.25)
        
        return round(meta_total_target), round(avg_ing)
    except Exception as e:
        logger.error(f"Error en calculate_single_trata_fallback para {t_upper}: {e}")
        return 0, 0

@router.get("/api/reporte/familia")
async def get_reporte_familia(
    trata: List[str] = Query(...), 
    current_user: User = Depends(get_current_user)
):
    _ck = f"familia_{'_'.join(sorted(trata))}"
    hit, data = cached_response(_ck, ttl_seconds=300)
    if hit:
        return data
    try:
        trata_to_gerencia = {}
        for g, cfg in TRAMITES_CONFIG.items():
            for t in cfg.keys():
                if t != 'INTERVENCIONES':
                    trata_to_gerencia[t.upper()] = g.lower()

        trata_overrides = {
            "MDUG3001A": "etapa_proyecto",
            "MDUG0104A": "etapa_proyecto",
            "MDUG1501J": "etapa_proyecto",
            "MDUG0142A": "etapa_proyecto",
            "MDUG4003A": "etapa_proyecto"
        }

        aggregated_history = {}
        total_ingresos_promedio = 0
        total_egresos_totales_plan = 0

        with engine.connect() as conn:
            for t_code in trata:
                t_upper = t_code.strip().upper()
                gerencia_clean = trata_overrides.get(t_upper) or trata_to_gerencia.get(t_upper)
                if not gerencia_clean:
                    continue

                VALID_PLAN_VIEWS = {'usos', 'aph', 'contable', 'etapa_proyecto', 'regularizacion', 'morfologia', 'instalaciones'}
                meta_found = False
                if gerencia_clean in VALID_PLAN_VIEWS:
                    try:
                        # Buscar el mes más cercano en la planificación
                        mes_cal = '2026-07-01'
                        month_res = conn.execute(text(f"SELECT mes_calendario FROM mv_plan_metas_{gerencia_clean} ORDER BY abs(extract(epoch from (mes_calendario::timestamp - CURRENT_TIMESTAMP))) ASC LIMIT 1")).fetchone()
                        if month_res:
                            mes_cal = month_res[0]

                        meta_res = conn.execute(text(f"""
                            SELECT COALESCE(egresos_totales_plan, 0), COALESCE(ingresos_promedio, 0) 
                            FROM mv_plan_metas_{gerencia_clean} 
                            WHERE TRIM(UPPER(trata)) = :t AND mes_calendario = :mes LIMIT 1
                        """), {"t": t_upper, "mes": mes_cal}).fetchone()

                        if meta_res and float(meta_res[0]) > 0:
                            total_egresos_totales_plan += float(meta_res[0])
                            total_ingresos_promedio += float(meta_res[1])
                            meta_found = True
                    except Exception as meta_err:
                        logger.warning(f"Error fetching plan metas for {t_upper} in {gerencia_clean}: {meta_err}")

                if not meta_found:
                    try:
                        fallback_egr, fallback_ing = calculate_single_trata_fallback(conn, gerencia_clean, t_upper)
                        total_egresos_totales_plan += fallback_egr
                        total_ingresos_promedio += fallback_ing
                    except Exception:
                        pass

                try:
                    sql_hist = f"""
                        WITH periodos AS (
                            SELECT DISTINCT mes_label FROM mv_{gerencia_clean}_stock_historico
                            ORDER BY mes_label DESC LIMIT 12
                        ),
                        ing AS (
                            SELECT to_char(fecha_ingreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                            FROM mv_{gerencia_clean}_ingresos_eventos WHERE TRIM(trata) = :t
                            GROUP BY 1
                        ),
                        egr_ef AS (
                            SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                            FROM mv_{gerencia_clean}_gedos_egreso WHERE TRIM(trata) = :t
                            GROUP BY 1
                        ),
                        egr_ne AS (
                            SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM') as mes_label, COUNT(*) as cant
                            FROM mv_{gerencia_clean}_egresos_no_efectivos WHERE TRIM(trata) = :t
                            GROUP BY 1
                        ),
                        stock_data AS (
                            SELECT mes_label, 
                                   SUM(CASE WHEN categoria = 'STOCK_PROPIO' THEN cant_expedientes ELSE 0 END) as stock_propio,
                                   SUM(CASE WHEN categoria = 'SUBSANACION' THEN cant_expedientes ELSE 0 END) as stock_subs
                            FROM mv_{gerencia_clean}_stock_historico WHERE TRIM(trata) = :t
                            GROUP BY 1
                        )
                        SELECT 
                            p.mes_label,
                            COALESCE(i.cant, 0) as "ING",
                            COALESCE(ef.cant, 0) as "EGR_EF",
                            COALESCE(ne.cant, 0) as "EGR_NE",
                            COALESCE(s.stock_propio, 0) as "STOCK_PROPIO",
                            COALESCE(s.stock_subs, 0) as "STOCK_SUBS"
                        FROM periodos p
                        LEFT JOIN ing i ON i.mes_label = p.mes_label
                        LEFT JOIN egr_ef ef ON ef.mes_label = p.mes_label
                        LEFT JOIN egr_ne ne ON ne.mes_label = p.mes_label
                        LEFT JOIN stock_data s ON s.mes_label = p.mes_label
                        ORDER BY p.mes_label DESC
                    """
                    res_hist = conn.execute(text(sql_hist), {"t": t_upper})
                    for row in res_hist:
                        r_dict = row._mapping
                        mes_label = r_dict["mes_label"]
                        if mes_label not in aggregated_history:
                            aggregated_history[mes_label] = {
                                "mes_label": mes_label,
                                "ING": 0,
                                "EGR_EF": 0,
                                "EGR_NE": 0,
                                "STOCK_PROPIO": 0,
                                "STOCK_SUBS": 0
                            }
                        aggregated_history[mes_label]["ING"] += int(r_dict["ING"])
                        aggregated_history[mes_label]["EGR_EF"] += int(r_dict["EGR_EF"])
                        aggregated_history[mes_label]["EGR_NE"] += int(r_dict["EGR_NE"])
                        aggregated_history[mes_label]["STOCK_PROPIO"] += int(r_dict["STOCK_PROPIO"])
                        aggregated_history[mes_label]["STOCK_SUBS"] += int(r_dict["STOCK_SUBS"])
                except Exception as hist_err:
                    logger.warning(f"Error fetching history for {t_upper} in {gerencia_clean}: {hist_err}")

        history_list = sorted(list(aggregated_history.values()), key=lambda x: x["mes_label"])
        
        formatted_history = []
        for h in history_list:
            parts = h["mes_label"].split('-')
            formatted_history.append({
                "anio": int(parts[0]),
                "mes": int(parts[1]),
                "ING": h["ING"],
                "EGR_EF": h["EGR_EF"],
                "EGR_NE": h["EGR_NE"],
                "STOCK_PROPIO": h["STOCK_PROPIO"],
                "STOCK_SUBS": h["STOCK_SUBS"]
            })

        result = {
            "history": formatted_history,
            "metas": {
                "ingresos_esperados": round(total_ingresos_promedio),
                "egresos_totales_plan": round(total_egresos_totales_plan)
            }
        }
        set_cache(_ck, result)
        return result
    except Exception as e:
        logger.error(f"Error en reporte familia: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/familias_overview")
async def get_reporte_familias_overview(current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            db_rows = conn.execute(text("SELECT nombre, tratas FROM public.cfg_tramites_familias ORDER BY id")).fetchall()
            FAMILIAS_CONFIG = {r[0]: r[1] for r in db_rows}
    except Exception as db_err:
        logger.error(f"Error reading families config from DB: {db_err}")
        FAMILIAS_CONFIG = {}
    
    trata_to_gerencia = {}
    for g, cfg in TRAMITES_CONFIG.items():
        for t in cfg.keys():
            if t != 'INTERVENCIONES':
                trata_to_gerencia[t.upper()] = g.lower()

    trata_overrides = {
        "MDUG3001A": "etapa_proyecto",
        "MDUG0104A": "etapa_proyecto",
        "MDUG1501J": "etapa_proyecto",
        "MDUG0142A": "etapa_proyecto",
        "MDUG4003A": "etapa_proyecto",
        "INTERVENCIONES_CATASTRO": "catastro",
        "INTERVENCIONES_CONFORME": "regularizacion",
        "INTERVENCIONES_APH": "aph",
        "INTERVENCIONES_USOS": "usos",
        "INTERVENCIONES_MORFOLOGIA": "morfologia"
    }

    VALID_PLAN_VIEWS = {'usos', 'aph', 'contable', 'etapa_proyecto', 'regularizacion', 'morfologia', 'instalaciones'}
    
    results = []
    
    try:
        with engine.connect() as conn:
            for family_name, tratas in FAMILIAS_CONFIG.items():
                total_target = 0
                total_actual = 0
                total_prev = 0
                
                for t_code in tratas:
                    t_upper = t_code.strip().upper()
                    gerencia_clean = trata_overrides.get(t_upper) or trata_to_gerencia.get(t_upper)
                    if not gerencia_clean:
                        continue
                        
                    # 1. Metas esperadas
                    meta_found = False
                    if gerencia_clean in VALID_PLAN_VIEWS:
                        try:
                            month_res = conn.execute(text(f"SELECT mes_calendario FROM mv_plan_metas_{gerencia_clean} ORDER BY abs(extract(epoch from (mes_calendario::timestamp - CURRENT_TIMESTAMP))) ASC LIMIT 1")).fetchone()
                            mes_cal = month_res[0] if month_res else '2026-07-01'

                            meta_res = conn.execute(text(f"""
                                SELECT COALESCE(egresos_totales_plan, 0)
                                FROM mv_plan_metas_{gerencia_clean} 
                                WHERE TRIM(UPPER(trata)) = :t AND mes_calendario = :mes LIMIT 1
                            """), {"t": t_upper, "mes": mes_cal}).fetchone()
                            if meta_res and float(meta_res[0]) > 0:
                                total_target += float(meta_res[0])
                                meta_found = True
                        except Exception as meta_err:
                            logger.warning(f"Error fetching plan meta for {t_upper} in {gerencia_clean}: {meta_err}")

                    if not meta_found:
                        try:
                            fallback_dict = calculate_all_trata_expected_egresos_batch(conn, gerencia_clean, [t_upper, 'INTERVENCIONES'])
                            t_key = 'INTERVENCIONES' if t_upper.startswith("INTERVENCIONES_") else t_upper
                            total_target += float(fallback_dict.get(t_key, 0))
                        except Exception:
                            pass
                        
                    # 2. Egresos reales mes actual y mes anterior
                    try:
                        sql_months = f"""
                            SELECT DISTINCT mes_label FROM mv_{gerencia_clean}_stock_historico
                            ORDER BY mes_label DESC LIMIT 2
                        """
                        months_rows = conn.execute(text(sql_months)).fetchall()
                        if len(months_rows) >= 1:
                            mes_val = months_rows[0][0]
                            if t_upper.startswith("INTERVENCIONES_"):
                                interv_table = f"mv_{gerencia_clean}_interv_egresos_eventos"
                                egr_ef_res = conn.execute(text(f"""
                                    SELECT COUNT(*) FROM {interv_table} 
                                    WHERE to_char(fecha_egreso, 'YYYY-MM') = :m
                                """), {"m": mes_val}).fetchone()
                                egr_ne_res = None
                            else:
                                egr_ef_res = conn.execute(text(f"""
                                    SELECT COUNT(*) FROM mv_{gerencia_clean}_gedos_egreso 
                                    WHERE TRIM(trata) = :t AND to_char(fecha_egreso, 'YYYY-MM') = :m
                                """), {"t": t_upper, "m": mes_val}).fetchone()
                                
                                egr_ne_res = conn.execute(text(f"""
                                    SELECT COUNT(*) FROM mv_{gerencia_clean}_egresos_no_efectivos
                                    WHERE TRIM(trata) = :t AND to_char(fecha_ultimo_movimiento, 'YYYY-MM') = :m
                                """), {"t": t_upper, "m": mes_val}).fetchone()
                            
                            if egr_ef_res:
                                total_actual += int(egr_ef_res[0])
                            if egr_ne_res:
                                total_actual += int(egr_ne_res[0])
                                
                        if len(months_rows) >= 2:
                            mes_prev = months_rows[1][0]
                            if t_upper.startswith("INTERVENCIONES_"):
                                interv_table = f"mv_{gerencia_clean}_interv_egresos_eventos"
                                egr_ef_prev = conn.execute(text(f"""
                                    SELECT COUNT(*) FROM {interv_table} 
                                    WHERE to_char(fecha_egreso, 'YYYY-MM') = :m
                                """), {"m": mes_prev}).fetchone()
                                egr_ne_prev = None
                            else:
                                egr_ef_prev = conn.execute(text(f"""
                                    SELECT COUNT(*) FROM mv_{gerencia_clean}_gedos_egreso 
                                    WHERE TRIM(trata) = :t AND to_char(fecha_egreso, 'YYYY-MM') = :m
                                """), {"t": t_upper, "m": mes_prev}).fetchone()
                                
                                egr_ne_prev = conn.execute(text(f"""
                                    SELECT COUNT(*) FROM mv_{gerencia_clean}_egresos_no_efectivos
                                    WHERE TRIM(trata) = :t AND to_char(fecha_ultimo_movimiento, 'YYYY-MM') = :m
                                """), {"t": t_upper, "m": mes_prev}).fetchone()
                            
                            if egr_ef_prev:
                                total_prev += int(egr_ef_prev[0])
                            if egr_ne_prev:
                                total_prev += int(egr_ne_prev[0])
                    except Exception as hist_err:
                        logger.warning(f"Error fetching actual/prev egresos for {t_upper} in {gerencia_clean}: {hist_err}")
                
                progress_pct = round((total_actual / total_target) * 100) if total_target > 0 else 0
                
                variation_pct = 0.0
                if total_prev > 0:
                    variation_pct = round(((total_actual - total_prev) / total_prev) * 100, 1)
                
                descriptions = {
                    "Catastro": "14 trámites (Planos de mensura, PH, etc.)",
                    "Registros": "5 trámites (Inicio de obras, Model BA, etc.)",
                    "Incendio": "Prevención contra incendios",
                    "Conforme": "Conforme a obra civil",
                    "Instalaciones": "8 trámites (Sanitaria, Ventilación, Térmica, etc.)",
                    "Consultas de Usos": "5 trámites de localización y antenas",
                    "Permisos": "3 trámites (Permiso civil, Demoliciones, etc.)",
                    "Interpretaciones/Informe Urbanisitco": "Interpretación e informe urbanístico",
                    "Consultas Obligatorias": "APH y Catalogados / General",
                    "Otros": "9 trámites (Aviso de obra, Foguistas, etc.)"
                }
                
                results.append({
                    "family_name": family_name,
                    "actual_egr": round(total_actual),
                    "target_egr": round(total_target),
                    "progress_pct": progress_pct,
                    "variation_pct": variation_pct,
                    "trata_count": len(tratas),
                    "tratas": tratas,
                    "description": descriptions.get(family_name, f"{len(tratas)} trámites")
                })
                
        return results
    except Exception as e:
        logger.error(f"Error in families overview: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# --- Specific endpoints for Público Privado and COPUA to handle row clicks and cell clicks ---

def get_analyst_history_data(analyst: str, cache_key: str) -> List[Dict[str, Any]]:
    """Returns 12-month history for a given analyst.
    Uses materialized views if available (fast path), otherwise falls back to live queries.
    """
    # Determine if this analyst belongs to a known MV-backed area
    PP_ANALYSTS = {"NDEFAVERI", "NARGANDONAJULIO", "DGIUR-GERENCIAPPP"}
    COPUA_ANALYSTS = {"CAPUAM-02"}
    mv_table = None
    if analyst in PP_ANALYSTS:
        mv_table = "mv_publico_privado_reporte_historico"
    elif analyst in COPUA_ANALYSTS:
        mv_table = "mv_copua_reporte_historico"

    if mv_table:
        try:
            with engine.connect() as conn:
                sql = text(f"""
                    SELECT anio, mes, "DETALLE TRATA", "ING", "EGR_EF", "EGR_NE", "STOCK_PROPIO", "STOCK_SUBS"
                    FROM {mv_table}
                    WHERE "COD TRATA" = :analyst
                    ORDER BY anio DESC, mes DESC
                    LIMIT 12
                """)
                rows = conn.execute(sql, {"analyst": analyst}).fetchall()

            # Override current month stock with live values
            now = datetime.now()
            curr_mes_label = now.strftime('%Y-%m')
            result = []
            for r in rows:
                m_label = f"{r[0]:04d}-{r[1]:02d}"
                result.append({
                    "anio": r[0], "mes": r[1], "DETALLE TRATA": r[2],
                    "ING": r[3], "EGR_EF": r[4], "EGR_NE": r[5],
                    "STOCK_PROPIO": r[6], "STOCK_SUBS": r[7]
                })

            # Override current month stock/subs with live counts
            with engine.connect() as conn:
                r_sp = conn.execute(text("""
                    SELECT COUNT(*) FROM mv_ultimo_pase up
                    WHERE up.destinatario_actual = :analyst
                      AND NOT EXISTS (
                          SELECT 1 FROM mvw_ee_actividades_secgdu a
                          WHERE a.id_expediente = up.id_expediente
                            AND a.usuario_alta = up.destinatario_actual
                            AND a.estado = 'PENDIENTE'
                            AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                      )
                """), {"analyst": analyst}).scalar()
                r_ss = conn.execute(text("""
                    SELECT COUNT(*) FROM mv_ultimo_pase up
                    JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = up.id_expediente AND a.usuario_alta = up.destinatario_actual
                    WHERE up.destinatario_actual = :analyst
                      AND a.estado = 'PENDIENTE'
                      AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                """), {"analyst": analyst}).scalar()

            for item in result:
                m_label_item = f"{item['anio']:04d}-{item['mes']:02d}"
                if m_label_item == curr_mes_label:
                    item["STOCK_PROPIO"] = int(r_sp or 0)
                    item["STOCK_SUBS"] = int(r_ss or 0)

            return result
        except Exception as e:
            logger.warning(f"MV lookup failed for {mv_table} analyst={analyst}, falling back: {e}")

    # --- Live query fallback ---

    now = datetime.now()
    months_list = []
    curr_y, curr_m = now.year, now.month
    for _ in range(12):
        months_list.append(f"{curr_y}-{str(curr_m).zfill(2)}")
        curr_m -= 1
        if curr_m == 0:
            curr_m = 12
            curr_y -= 1

    grid = {}
    for m_label in months_list:
        parts = m_label.split('-')
        grid[m_label] = {
            "anio": int(parts[0]),
            "mes": int(parts[1]),
            "DETALLE TRATA": analyst,
            "ING": 0,
            "EGR_EF": 0,
            "EGR_NE": 0,
            "STOCK_PROPIO": 0,
            "STOCK_SUBS": 0
        }

    try:
        with engine.connect() as conn:
            sql_ing = """
                WITH primer_ingreso AS (
                    SELECT id_expediente, destinatario, min(fecha) as min_fecha
                    FROM mvw_ee_pases_secgdu
                    WHERE destinatario = :analyst
                    GROUP BY id_expediente, destinatario
                )
                SELECT 
                    to_char(min_fecha, 'YYYY-MM') AS mes_label,
                    COUNT(*) as cant
                FROM primer_ingreso
                GROUP BY 1
            """
            res_ing = conn.execute(text(sql_ing), {"analyst": analyst}).fetchall()
            for r in res_ing:
                if r[0] in grid:
                    grid[r[0]]["ING"] = r[1]

            sql_egr = """
                SELECT 
                    to_char(fecha, 'YYYY-MM') AS mes_label,
                    COUNT(DISTINCT id_expediente) as cant
                FROM mvw_ee_pases_secgdu
                WHERE usuario = :analyst AND NOT (destinatario = :analyst)
                GROUP BY 1
            """
            res_egr = conn.execute(text(sql_egr), {"analyst": analyst}).fetchall()
            for r in res_egr:
                if r[0] in grid:
                    grid[r[0]]["EGR_NE"] = r[1]

            sql_stock_hist = """
                WITH fechas_corte AS (
                    SELECT (date_trunc('month', mes.mes) + '1 mon -1 days'::interval)::date AS fecha_corte
                    FROM generate_series(
                        date_trunc('month', CURRENT_DATE) - '11 mons'::interval,
                        date_trunc('month', CURRENT_DATE),
                        '1 mon'::interval
                    ) mes(mes)
                ),
                destinatario_por_corte AS (
                    SELECT DISTINCT ON (p.id_expediente, fc.fecha_corte)
                        p.id_expediente,
                        fc.fecha_corte,
                        p.destinatario AS destinatario_cierre
                    FROM fechas_corte fc
                    JOIN mvw_ee_pases_secgdu p ON p.fecha::date <= fc.fecha_corte
                    WHERE p.id_expediente IN (
                        SELECT DISTINCT id_expediente FROM mvw_ee_pases_secgdu WHERE destinatario = :analyst
                    )
                    ORDER BY p.id_expediente, fc.fecha_corte, p.fecha DESC
                ),
                subsanacion_abierta_al_cierre AS (
                    SELECT DISTINCT ON (dpc.id_expediente, dpc.fecha_corte)
                        dpc.id_expediente,
                        dpc.fecha_corte,
                        true AS tiene_subsanacion_abierta
                    FROM destinatario_por_corte dpc
                    JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = dpc.id_expediente 
                        AND a.usuario_alta = dpc.destinatario_cierre 
                        AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD' 
                        AND a.fecha_alta::date <= dpc.fecha_corte 
                        AND (a.fecha_cierre IS NULL OR a.fecha_cierre::date > dpc.fecha_corte)
                    ORDER BY dpc.id_expediente, dpc.fecha_corte, a.fecha_alta DESC
                )
                SELECT 
                    to_char(dpc.fecha_corte, 'YYYY-MM') AS mes_label,
                    SUM(CASE WHEN COALESCE(sac.tiene_subsanacion_abierta, false) THEN 0 ELSE 1 END) AS stock_propio,
                    SUM(CASE WHEN COALESCE(sac.tiene_subsanacion_abierta, false) THEN 1 ELSE 0 END) AS stock_subs
                FROM destinatario_por_corte dpc
                LEFT JOIN subsanacion_abierta_al_cierre sac ON sac.id_expediente = dpc.id_expediente AND sac.fecha_corte = dpc.fecha_corte
                WHERE dpc.destinatario_cierre = :analyst
                GROUP BY 1
            """
            res_stock = conn.execute(text(sql_stock_hist), {"analyst": analyst}).fetchall()
            for r in res_stock:
                if r[0] in grid:
                    grid[r[0]]["STOCK_PROPIO"] = int(r[1] or 0)
                    grid[r[0]]["STOCK_SUBS"] = int(r[2] or 0)

            curr_mes_label = now.strftime('%Y-%m')
            
            sql_stock_live = """
                SELECT COUNT(*) AS cant
                FROM mv_ultimo_pase up
                WHERE up.destinatario_actual = :analyst
                  AND NOT EXISTS (
                      SELECT 1 FROM mvw_ee_actividades_secgdu a
                      WHERE a.id_expediente = up.id_expediente
                        AND a.usuario_alta = up.destinatario_actual
                        AND a.estado = 'PENDIENTE'
                        AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                  )
            """
            res_stock_live = conn.execute(text(sql_stock_live), {"analyst": analyst}).fetchone()
            if res_stock_live and curr_mes_label in grid:
                grid[curr_mes_label]["STOCK_PROPIO"] = res_stock_live[0]

            sql_subs_live = """
                SELECT COUNT(*) AS cant
                FROM mv_ultimo_pase up
                JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = up.id_expediente AND a.usuario_alta = up.destinatario_actual
                WHERE up.destinatario_actual = :analyst
                  AND a.estado = 'PENDIENTE'
                  AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
            """
            res_subs_live = conn.execute(text(sql_subs_live), {"analyst": analyst}).fetchone()
            if res_subs_live and curr_mes_label in grid:
                grid[curr_mes_label]["STOCK_SUBS"] = res_subs_live[0]

    except Exception as e:
        logger.error(f"Error querying analyst history data: {e}")
        raise HTTPException(status_code=500, detail=str(e))

    result = []
    for m_label in months_list:
        result.append(grid[m_label])
    return result

def get_analyst_stock_detail_data(analyst: str) -> Dict[str, Any]:
    # Fast path: use materialized views if this analyst is PP or COPUA
    PP_ANALYSTS = {"NDEFAVERI", "NARGANDONAJULIO", "DGIUR-GERENCIAPPP"}
    COPUA_ANALYSTS = {"CAPUAM-02"}
    mv_stock_table = None
    if analyst in PP_ANALYSTS:
        mv_stock_table = "mv_publico_privado_stock_propio"
    elif analyst in COPUA_ANALYSTS:
        mv_stock_table = "mv_copua_stock_propio"

    if mv_stock_table:
        try:
            with engine.connect() as conn:
                sql = text(f"""
                    SELECT 
                        id_expediente,
                        expediente,
                        caratula as fecha_ing,
                        fecha_recepcion_analista as fecha_ultimo_pase,
                        dias_en_poder_actual as dias,
                        analista,
                        analista_nombre,
                        trata,
                        caratula,
                        descripcion_trata,
                        descripcion,
                        estado_expediente,
                        CURRENT_DATE - caratula::date as dias_en_gerencia
                    FROM {mv_stock_table}
                    WHERE analista = :analyst
                """)
                rows = [dict(r._mapping) for r in conn.execute(sql, {"analyst": analyst}).fetchall()]
        except Exception as e:
            logger.warning(f"MV stock detail failed for {mv_stock_table}, falling back: {e}")
            rows = None

        if rows is not None:
            # Build response from MV rows
            analyst_data = {}
            propio_month_counts = {}
            ranges = [(0, 15, "Menos de 15 dias"), (15, 30, "15 a 30 dias"), (30, 45, "30 a 45 dias"), (45, 60, "45 a 60 dias"), (60, 75, "60 a 75 dias"), (75, 90, "75 a 90 dias"), (90, 999999, "Mas de 90 dias")]

            for row in rows:
                analista_key = row.get('analista') or 'SIN ASIGNAR'
                analista_nombre = row.get('analista_nombre') or analista_key
                dias = row.get('dias') or 0
                f_pase = row.get('fecha_ultimo_pase')

                if f_pase and hasattr(f_pase, 'strftime'):
                    mes_key = f_pase.strftime('%Y-%m')
                elif isinstance(f_pase, str):
                    mes_key = f_pase[:7]
                else:
                    mes_key = 'SIN FECHA'

                if analista_key not in analyst_data:
                    analyst_data[analista_key] = {"analista": analista_key, "analista_nombre": analista_nombre, "rangos": {r[2]: 0 for r in ranges}, "expedientes": []}
                if analista_key not in propio_month_counts:
                    propio_month_counts[analista_key] = {}

                propio_month_counts[analista_key][mes_key] = propio_month_counts[analista_key].get(mes_key, 0) + 1
                for lo, hi, label in ranges:
                    if lo <= (dias or 0) < hi:
                        analyst_data[analista_key]["rangos"][label] += 1
                        break

                analyst_data[analista_key]["expedientes"].append({
                    "id_expediente": row.get('id_expediente'),
                    "expediente": row.get('expediente'),
                    "fecha_ing": str(row.get('fecha_ing') or ''),
                    "fecha_ultimo_pase": str(f_pase or ''),
                    "dias": int(dias or 0),
                    "trata": row.get('trata'),
                    "descripcion_trata": row.get('descripcion_trata'),
                    "descripcion": row.get('descripcion'),
                    "estado_expediente": row.get('estado_expediente'),
                    "dias_en_gerencia": int(row.get('dias_en_gerencia') or 0),
                })

            for a_key in analyst_data:
                months = sorted(propio_month_counts[a_key].items())
                analyst_data[a_key]["meses_labels"] = [m for m, _ in months]
                analyst_data[a_key]["meses_counts"] = [c for _, c in months]

            return {"tipo": "STOCK_PROPIO", "analistas": list(analyst_data.values())}

    # --- Live query fallback ---
    try:
        with engine.connect() as conn:
            sql = """
                SELECT 
                    up.id_expediente, 
                    ext.expediente as expediente,
                    ext.fecha_creacion as fecha_ing,
                    up.fecha_ultimo_pase as fecha_ultimo_pase,
                    (CURRENT_DATE - up.fecha_ultimo_pase::date) as dias,
                    up.destinatario_actual as analista,
                    du.apellido_nombre as analista_nombre,
                    ext.trata,
                    ext.fecha_creacion as caratula,
                    ext.descripcion_trata,
                    ext.descripcion,
                    up.estado_en_pase as estado_expediente,
                    (CURRENT_DATE - ext.fecha_creacion::date) as dias_en_gerencia
                FROM mv_ultimo_pase up
                LEFT JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = up.id_expediente
                LEFT JOIN datos_usuario du ON up.destinatario_actual = du.usuario
                WHERE up.destinatario_actual = :analyst
                  AND NOT EXISTS (
                      SELECT 1 FROM mvw_ee_actividades_secgdu a
                      WHERE a.id_expediente = up.id_expediente
                        AND a.usuario_alta = up.destinatario_actual
                        AND a.estado = 'PENDIENTE'
                        AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                  )
            """
            result = conn.execute(text(sql), {"analyst": analyst})
            rows = [dict(r._mapping) for r in result.fetchall()]


            analyst_data = {}
            propio_month_counts = {}
            ranges = [(0, 15, "Menos de 15 dias"), (15, 30, "15 a 30 dias"), (30, 45, "30 a 45 dias"), (45, 60, "45 a 60 dias"), (60, 75, "60 a 75 dias"), (75, 90, "75 a 90 dias"), (90, 999999, "Mas de 90 dias")]
            
            for row in rows:
                analista = row.get('analista') or 'SIN ASIGNAR'
                analista_nombre = row.get('analista_nombre') or analista
                dias = row.get('dias') or 0
                f_pase = row.get('fecha_ultimo_pase')
                
                if f_pase and hasattr(f_pase, 'strftime'):
                    m_key = f_pase.strftime("%Y-%m")
                    propio_month_counts[m_key] = propio_month_counts.get(m_key, 0) + 1

                if analista not in analyst_data:
                    analyst_data[analista] = {"analista": analista, "analista_nombre": analista_nombre, "TOTAL": 0}
                    for _, _, r_name in ranges: analyst_data[analista][r_name] = 0
                
                analyst_data[analista]["TOTAL"] += 1
                for r_min, r_max, r_name in ranges:
                    if r_min <= dias < r_max:
                        analyst_data[analista][r_name] += 1
                        break
            
            month_dist = [{"periodo": m, "cantidad": propio_month_counts.get(m, 0)} for m in sorted(propio_month_counts.keys())]
            
            expedientes = []
            for r in rows:
                expedientes.append({
                    "id_expediente": r.get("id_expediente"),
                    "expediente": r.get("expediente"),
                    "fecha_ing": r.get("fecha_ing").strftime("%Y-%m-%d %H:%M:%S") if r.get("fecha_ing") and hasattr(r.get("fecha_ing"), "strftime") else None,
                    "fecha_ultimo_pase": r.get("fecha_ultimo_pase").strftime("%Y-%m-%d %H:%M:%S") if r.get("fecha_ultimo_pase") and hasattr(r.get("fecha_ultimo_pase"), "strftime") else None,
                    "dias": r.get("dias") if r.get("dias") is not None else 0,
                    "analista": r.get("analista"),
                    "analista_nombre": r.get("analista_nombre") or r.get("analista"),
                    "trata": r.get("trata"),
                    "caratula": r.get("caratula").strftime("%Y-%m-%d %H:%M:%S") if r.get("caratula") and hasattr(r.get("caratula"), "strftime") else (str(r.get("caratula"))[:19] if r.get("caratula") else None),
                    "descripcion_trata": r.get("descripcion_trata"),
                    "descripcion": r.get("descripcion"),
                    "estado_expediente": r.get("estado_expediente"),
                    "dias_en_gerencia": r.get("dias_en_gerencia") if r.get("dias_en_gerencia") is not None else 0
                })

            return {
                "nombre_trata": analyst,
                "stock_propio_count": len(rows),
                "month_distribution": month_dist,
                "analyst_distribution": list(analyst_data.values()),
                "expedientes": expedientes
            }
    except Exception as e:
        logger.error(f"Error in analyst stock_detail: {e}")
        raise HTTPException(status_code=500, detail=str(e))

def get_analyst_detalle_periodo_data(analyst: str, targets: List[str], period: str, metric: str) -> List[Dict[str, Any]]:
    periodo_norm = period
    if '-' in period:
        parts = period.split('-')
        if len(parts) == 2:
            try:
                year = int(parts[0])
                month = int(parts[1])
                periodo_norm = f"{year:04d}-{month:02d}"
            except ValueError:
                pass

    current_month_str = datetime.now().strftime('%Y-%m')
    is_current_month = (periodo_norm == current_month_str)

    import calendar
    try:
        p_parts = periodo_norm.split('-')
        p_year = int(p_parts[0])
        p_month = int(p_parts[1])
        p_last_day = calendar.monthrange(p_year, p_month)[1]
        cut_off_date = f"{p_year:04d}-{p_month:02d}-{p_last_day:02d}"
    except Exception:
        cut_off_date = datetime.now().strftime('%Y-%m-%d')

    sql = ""
    params = {
        "analyst": analyst,
        "periodo": periodo_norm,
        "cut_off_date": cut_off_date,
        "targets": targets
    }

    if metric in ['STOCK_PROPIO', 'STOCK_SUBS', 'STOCK_TOTAL'] and not is_current_month:
        if metric == 'STOCK_PROPIO':
            sql = """
                WITH destinatario_por_corte AS (
                    SELECT DISTINCT ON (p.id_expediente) 
                        p.id_expediente,
                        p.destinatario AS analista,
                        p.fecha AS fecha_recepcion_analista
                    FROM mvw_ee_pases_secgdu p
                    WHERE p.id_expediente IN (
                        SELECT DISTINCT id_expediente FROM mvw_ee_pases_secgdu WHERE destinatario = :analyst
                    ) AND CAST(p.fecha AS date) <= CAST(:cut_off_date AS date)
                    ORDER BY p.id_expediente, p.fecha DESC
                ),
                subsanacion_abierta AS (
                    SELECT DISTINCT ON (d.id_expediente) d.id_expediente, true AS tiene_subsanacion
                    FROM destinatario_por_corte d
                    JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = d.id_expediente 
                                                   AND a.usuario_alta = d.analista 
                                                   AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'::text 
                                                   AND CAST(a.fecha_alta AS date) <= CAST(:cut_off_date AS date) 
                                                   AND (a.fecha_cierre IS NULL OR CAST(a.fecha_cierre AS date) > CAST(:cut_off_date AS date))
                    ORDER BY d.id_expediente, a.fecha_alta DESC
                )
                SELECT 
                    'OFICIAL' AS "TIPO TRAMITE",
                    ext.expediente AS "EXPEDIENTE",
                    ext.trata AS "TRAMITE",
                    to_char(ext.fecha_creacion, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                    to_char(d.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                    (CAST(:cut_off_date AS date) - CAST(d.fecha_recepcion_analista AS date)) AS "DIAS EN PODER",
                    (CAST(:cut_off_date AS date) - CAST(ext.fecha_creacion AS date)) AS "DIAS EN GERENCIA",
                    d.analista AS "ANALISTA",
                    du.apellido_nombre AS "ANALISTA NOMBRE",
                    ext.descripcion_trata AS "DESCRIPCION TRATA",
                    ext.descripcion AS "DESCRIPCION",
                    ext.estado_en_pase AS "ESTADO EXPEDIENTE"
                FROM destinatario_por_corte d
                JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = d.id_expediente
                LEFT JOIN datos_usuario du ON d.analista = du.usuario
                LEFT JOIN subsanacion_abierta sa ON sa.id_expediente = d.id_expediente
                WHERE d.analista = :analyst AND sa.tiene_subsanacion IS NOT TRUE
            """
        elif metric == 'STOCK_SUBS':
            sql = """
                WITH destinatario_por_corte AS (
                    SELECT DISTINCT ON (p.id_expediente) 
                        p.id_expediente,
                        p.destinatario AS analista,
                        p.fecha AS fecha_recepcion_analista
                    FROM mvw_ee_pases_secgdu p
                    WHERE p.id_expediente IN (
                        SELECT DISTINCT id_expediente FROM mvw_ee_pases_secgdu WHERE destinatario = :analyst
                    ) AND CAST(p.fecha AS date) <= CAST(:cut_off_date AS date)
                    ORDER BY p.id_expediente, p.fecha DESC
                ),
                subsanacion_abierta AS (
                    SELECT DISTINCT ON (d.id_expediente) d.id_expediente, true AS tiene_subsanacion
                    FROM destinatario_por_corte d
                    JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = d.id_expediente 
                                                   AND a.usuario_alta = d.analista 
                                                   AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'::text 
                                                   AND CAST(a.fecha_alta AS date) <= CAST(:cut_off_date AS date) 
                                                   AND (a.fecha_cierre IS NULL OR CAST(a.fecha_cierre AS date) > CAST(:cut_off_date AS date))
                    ORDER BY d.id_expediente, a.fecha_alta DESC
                )
                SELECT 
                    'OFICIAL' AS "TIPO TRAMITE",
                    ext.expediente AS "EXPEDIENTE",
                    ext.trata AS "TRAMITE",
                    to_char(ext.fecha_creacion, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                    to_char(d.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                    (CAST(:cut_off_date AS date) - CAST(d.fecha_recepcion_analista AS date)) AS "DIAS EN PODER",
                    (CAST(:cut_off_date AS date) - CAST(ext.fecha_creacion AS date)) AS "DIAS EN GERENCIA",
                    d.analista AS "ANALISTA",
                    du.apellido_nombre AS "ANALISTA NOMBRE",
                    ext.descripcion_trata AS "DESCRIPCION TRATA",
                    ext.descripcion AS "DESCRIPCION",
                    ext.estado_en_pase AS "ESTADO EXPEDIENTE"
                FROM destinatario_por_corte d
                JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = d.id_expediente
                LEFT JOIN datos_usuario du ON d.analista = du.usuario
                JOIN subsanacion_abierta sa ON sa.id_expediente = d.id_expediente
                WHERE d.analista = :analyst AND sa.tiene_subsanacion IS TRUE
            """
    elif metric == 'ING':
        sql = """
            WITH primer_ingreso AS (
                SELECT id_expediente, destinatario, min(fecha) as min_fecha
                FROM mvw_ee_pases_secgdu
                WHERE destinatario = :analyst
                GROUP BY id_expediente, destinatario
            )
            SELECT 
                'OFICIAL' AS "TIPO TRAMITE",
                ext.expediente AS "EXPEDIENTE",
                ext.trata AS "TRAMITE",
                to_char(pi.min_fecha, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                to_char(up.fecha_ultimo_pase, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                (CURRENT_DATE - up.fecha_ultimo_pase::date) AS "DIAS EN PODER",
                (CURRENT_DATE - ext.fecha_creacion::date) AS "DIAS EN GERENCIA",
                up.destinatario_actual AS "ANALISTA",
                du.apellido_nombre AS "ANALISTA NOMBRE",
                ext.descripcion_trata AS "DESCRIPCION TRATA",
                ext.descripcion AS "DESCRIPCION",
                up.estado_en_pase AS "ESTADO EXPEDIENTE"
            FROM primer_ingreso pi
            JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = pi.id_expediente
            LEFT JOIN mv_ultimo_pase up ON up.id_expediente = pi.id_expediente
            LEFT JOIN datos_usuario du ON up.destinatario_actual = du.usuario
            WHERE to_char(pi.min_fecha, 'YYYY-MM') = :periodo
        """
    elif metric == 'EGR_NE':
        sql = """
            WITH egr_pases AS (
                SELECT DISTINCT ON (id_expediente) id_expediente, fecha, destinatario
                FROM mvw_ee_pases_secgdu
                WHERE usuario = :analyst AND NOT (destinatario = ANY(:targets))
                  AND to_char(fecha, 'YYYY-MM') = :periodo
                ORDER BY id_expediente, fecha DESC
            )
            SELECT 
                'OFICIAL' AS "TIPO TRAMITE",
                ext.expediente AS "EXPEDIENTE",
                ext.trata AS "TRAMITE",
                to_char(ext.fecha_creacion, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                to_char(ep.fecha, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                (CURRENT_DATE - ep.fecha::date) AS "DIAS EN PODER",
                (CURRENT_DATE - ext.fecha_creacion::date) AS "DIAS EN GERENCIA",
                ep.destinatario AS "ANALISTA",
                du.apellido_nombre AS "ANALISTA NOMBRE",
                ext.descripcion_trata AS "DESCRIPCION TRATA",
                ext.descripcion AS "DESCRIPCION",
                ext.estado_en_pase AS "ESTADO EXPEDIENTE"
            FROM egr_pases ep
            JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = ep.id_expediente
            LEFT JOIN datos_usuario du ON ep.destinatario = du.usuario
        """
    elif metric == 'STOCK_PROPIO' and is_current_month:
        sql = """
            SELECT 
                'OFICIAL' AS "TIPO TRAMITE",
                ext.expediente AS "EXPEDIENTE",
                ext.trata AS "TRAMITE",
                to_char(ext.fecha_creacion, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                to_char(up.fecha_ultimo_pase, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                (CURRENT_DATE - up.fecha_ultimo_pase::date) AS "DIAS EN PODER",
                (CURRENT_DATE - ext.fecha_creacion::date) AS "DIAS EN GERENCIA",
                up.destinatario_actual AS "ANALISTA",
                du.apellido_nombre AS "ANALISTA NOMBRE",
                ext.descripcion_trata AS "DESCRIPCION TRATA",
                ext.descripcion AS "DESCRIPCION",
                up.estado_en_pase AS "ESTADO EXPEDIENTE"
            FROM mv_ultimo_pase up
            JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = up.id_expediente
            LEFT JOIN datos_usuario du ON up.destinatario_actual = du.usuario
            WHERE up.destinatario_actual = :analyst
              AND NOT EXISTS (
                  SELECT 1 FROM mvw_ee_actividades_secgdu a
                  WHERE a.id_expediente = up.id_expediente
                    AND a.usuario_alta = up.destinatario_actual
                    AND a.estado = 'PENDIENTE'
                    AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
              )
        """
    elif metric == 'STOCK_SUBS' and is_current_month:
        sql = """
            SELECT 
                'OFICIAL' AS "TIPO TRAMITE",
                ext.expediente AS "EXPEDIENTE",
                ext.trata AS "TRAMITE",
                to_char(ext.fecha_creacion, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                to_char(up.fecha_ultimo_pase, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                (CURRENT_DATE - up.fecha_ultimo_pase::date) AS "DIAS EN PODER",
                (CURRENT_DATE - ext.fecha_creacion::date) AS "DIAS EN GERENCIA",
                up.destinatario_actual AS "ANALISTA",
                du.apellido_nombre AS "ANALISTA NOMBRE",
                ext.descripcion_trata AS "DESCRIPCION TRATA",
                ext.descripcion AS "DESCRIPCION",
                up.estado_en_pase AS "ESTADO EXPEDIENTE"
            FROM mv_ultimo_pase up
            JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = up.id_expediente
            LEFT JOIN datos_usuario du ON up.destinatario_actual = du.usuario
            JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = up.id_expediente AND a.usuario_alta = up.destinatario_actual
            WHERE up.destinatario_actual = :analyst
              AND a.estado = 'PENDIENTE'
              AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
        """

    if not sql:
        return []

    try:
        with engine.connect() as conn:
            res = conn.execute(text(sql), params)
            return [dict(r._mapping) for r in res.fetchall()]
    except Exception as e:
        logger.error(f"Error querying analyst detail period data: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/publico_privado/tramite/{trata}")
def get_publico_privado_tramite(trata: str, current_user: User = Depends(get_current_user)):
    return get_analyst_history_data(trata, f"history_publico_privado_{trata}")

@router.get("/api/reporte/copua/tramite/{trata}")
def get_copua_tramite(trata: str, current_user: User = Depends(get_current_user)):
    return get_analyst_history_data(trata, f"history_copua_{trata}")

@router.get("/api/reporte/publico_privado/tramite/{trata}/stock_detail")
def get_publico_privado_stock_detail(trata: str, current_user: User = Depends(get_current_user)):
    return get_analyst_stock_detail_data(trata)

@router.get("/api/reporte/copua/tramite/{trata}/stock_detail")
def get_copua_stock_detail(trata: str, current_user: User = Depends(get_current_user)):
    return get_analyst_stock_detail_data(trata)

@router.get("/api/reporte/publico_privado/tramite/{trata}/detalle_periodo")
def get_publico_privado_detalle_periodo(trata: str, periodo: str, metrica: str, current_user: User = Depends(get_current_user)):
    targets = ["NDEFAVERI", "NARGANDONAJULIO", "DGIUR-GERENCIAPPP"]
    return get_analyst_detalle_periodo_data(trata, targets, periodo, metrica)

@router.get("/api/reporte/copua/tramite/{trata}/detalle_periodo")
def get_copua_detalle_periodo(trata: str, periodo: str, metrica: str, current_user: User = Depends(get_current_user)):
    targets = ["CAPUAM-02"]
    return get_analyst_detalle_periodo_data(trata, targets, periodo, metrica)

@router.get("/api/reporte/{gerencia}/tramite/{trata}")
async def get_reporte_tramite_historico(gerencia: str, trata: str, current_user: User = Depends(get_current_user)):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
    try:
        now = datetime.now()
        months_list = []
        curr_y, curr_m = now.year, now.month
        for i in range(12):
            months_list.append(f"({curr_y}, {curr_m})")
            curr_m -= 1
            if curr_m == 0:
                curr_m = 12
                curr_y -= 1
        months_filter = ", ".join(months_list)

        with engine.connect() as conn:
            if trata == 'INTERVENCIONES':
                nombre_trata = "Intervenciones"
            else:
                trata_info = conn.execute(text("""
                    SELECT COALESCE(
                        (SELECT descripcion_trata FROM cfg_gestion_metas WHERE trata_reporte = :t AND gerencia = :g LIMIT 1),
                        (SELECT descripcion_trata FROM cfg_gestion_metas WHERE :t = ANY(tratas_incluidas) AND gerencia = :g LIMIT 1),
                        (SELECT descripcion_trata FROM vw_expedientes_maestro WHERE trata = :t LIMIT 1)
                    )
                """), {"t": trata, "g": gerencia_clean}).fetchone()
                nombre_trata = trata_info[0] if trata_info else trata

            if gerencia_clean in ['instalaciones', 'morfologia', 'contable', 'etapa_proyecto', 'catastro', 'aph', 'usos', 'regularizacion']:
                trata_filter = f"trata = '{trata}'" if trata != 'INTERVENCIONES' else f"trata NOT IN (SELECT unnest(tratas_incluidas) FROM cfg_gestion_metas WHERE gerencia = '{gerencia_clean}')"
                
                interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"
                egr_trata_where = "trata = 'INTERVENCIONES'" if trata == 'INTERVENCIONES' else f"trata = '{trata}'"

                sql = f"""
                    WITH periodos AS (
                        SELECT DISTINCT mes_label FROM mv_{gerencia_clean}_stock_historico
                        UNION
                        SELECT to_char(CURRENT_DATE, 'YYYY-MM')
                        ORDER BY mes_label DESC LIMIT 12
                    ),
                    ing AS (
                        SELECT to_char(fecha_ingreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                        FROM mv_{gerencia_clean}_ingresos_eventos WHERE {trata_filter}
                        GROUP BY 1
                    ),
                    egr_ef AS (
                        SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_label, COUNT(*) as cant
                        FROM (
                            SELECT fecha_egreso, trata FROM mv_{gerencia_clean}_gedos_egreso
                            UNION ALL
                            SELECT fecha_egreso, 'INTERVENCIONES' as trata FROM {interv_egr_table}
                        ) t_egr
                        WHERE {egr_trata_where}
                        GROUP BY 1
                    ),
                    egr_ne AS (
                        SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM') as mes_label, COUNT(*) as cant
                        FROM mv_{gerencia_clean}_egresos_no_efectivos WHERE {trata_filter}
                        GROUP BY 1
                    ),
                    stock_data AS (
                        SELECT mes_label, 
                               SUM(CASE WHEN categoria = 'STOCK_PROPIO' THEN cant_expedientes ELSE 0 END) as stock_propio,
                               SUM(CASE WHEN categoria = 'SUBSANACION' THEN cant_expedientes ELSE 0 END) as stock_subs
                        FROM mv_{gerencia_clean}_stock_historico WHERE {trata_filter}
                        GROUP BY 1
                    ),
                    current_stock AS (
                        SELECT COUNT(*) as cant FROM mv_{gerencia_clean}_stock_propio WHERE {trata_filter}
                        UNION ALL
                        SELECT COUNT(*) as cant FROM mv_{gerencia_clean}_intervenciones_stock WHERE {'1=1' if trata == 'INTERVENCIONES' else 'FALSE'}
                    ),
                    current_subs AS (
                        SELECT COUNT(*) as cant FROM mv_{gerencia_clean}_subsanaciones WHERE {trata_filter}
                        UNION ALL
                        SELECT COUNT(*) as cant FROM mv_{gerencia_clean}_intervenciones_subs WHERE {'1=1' if trata == 'INTERVENCIONES' else 'FALSE'}
                    )
                    SELECT 
                        split_part(p.mes_label, '-', 1)::int as anio,
                        split_part(p.mes_label, '-', 2)::int as mes,
                        '{nombre_trata}'::text as "DETALLE TRATA",
                        COALESCE(i.cant, 0) as "ING",
                        COALESCE(ef.cant, 0) as "EGR_EF",
                        COALESCE(ne.cant, 0) as "EGR_NE",
                        COALESCE(
                            CASE WHEN p.mes_label = to_char(CURRENT_DATE, 'YYYY-MM') AND cs.cant IS NOT NULL 
                                 THEN cs.cant 
                                 ELSE s.stock_propio 
                            END, 0) as "STOCK_PROPIO",
                        COALESCE(
                            CASE WHEN p.mes_label = to_char(CURRENT_DATE, 'YYYY-MM') AND csub.cant IS NOT NULL 
                                 THEN csub.cant 
                                 ELSE s.stock_subs 
                            END, 0) as "STOCK_SUBS"
                    FROM periodos p
                    LEFT JOIN ing i ON i.mes_label = p.mes_label
                    LEFT JOIN egr_ef ef ON ef.mes_label = p.mes_label
                    LEFT JOIN egr_ne ne ON ne.mes_label = p.mes_label
                    LEFT JOIN stock_data s ON s.mes_label = p.mes_label
                    LEFT JOIN (SELECT SUM(cant) as cant FROM current_stock) cs ON true
                    LEFT JOIN (SELECT SUM(cant) as cant FROM current_subs) csub ON true
                    ORDER BY anio DESC, mes DESC
                """
            elif trata == 'INTERVENCIONES':
                sql = f"""
                    SELECT anio, mes, "DETALLE TRATA", "ING", "EGR_EF", "EGR_NE", "STOCK_PROPIO", "STOCK_SUBS"
                    FROM mvw_reporte_historico_{gerencia_clean}
                    WHERE "COD TRATA" = 'INTERVENCIONES'
                      AND (anio, mes) IN ({months_filter})
                    ORDER BY anio DESC, mes DESC
                """
            else:
                sql = f"""
                    SELECT anio, mes, "DETALLE TRATA", "ING", "EGR_EF", "EGR_NE", "STOCK_PROPIO", "STOCK_SUBS"
                    FROM mvw_reporte_historico_{gerencia_clean}
                    WHERE "COD TRATA" = '{trata}'
                      AND (anio, mes) IN ({months_filter})
                    ORDER BY anio DESC, mes DESC
                """

            df_hist = pd.read_sql(sql, conn)
            
        if df_hist.empty: return []
        return df_hist.to_dict(orient='records')
    except Exception as e:
        logger.error(f"Error en histórico individual: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/{gerencia}/tramite/{trata}/stock_detail")
async def get_tramite_stock_detail(gerencia: str, trata: str, current_user: User = Depends(get_current_user)):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
    if gerencia_clean not in TRAMITES_CONFIG: raise HTTPException(status_code=404, detail="Gerencia no encontrada.")

    try:
        with engine.connect() as conn:
            trata_info = conn.execute(text("""
                SELECT COALESCE(
                    (SELECT descripcion_trata FROM cfg_gestion_metas WHERE trata_reporte = :t AND gerencia = :g LIMIT 1),
                    (SELECT descripcion_trata FROM cfg_gestion_metas WHERE :t = ANY(tratas_incluidas) AND gerencia = :g LIMIT 1),
                    (SELECT descripcion_trata FROM vw_expedientes_maestro WHERE trata = :t LIMIT 1)
                )
            """), {"t": trata, "g": gerencia_clean}).fetchone()
            nombre_trata = trata_info[0] if trata_info else trata

            # 1. Obtener Tiempo de Tramitación / SLA de resolución
            # Prioridad 1: Si la trata tiene un SLA configurado en cfg_sla_tratas, se usa ese valor.
            # Prioridad 2: Si no tiene SLA, se usa el valor calculado (estimado) de planificacion_tiempos_tramitacion_resumen.
            t_resolucion = None
            origen_tiempo = "Estimado"
            
            try:
                # 1.a. Buscar en cfg_sla_tratas
                sla_row = conn.execute(text("""
                    SELECT dias_sla 
                    FROM cfg_sla_tratas 
                    WHERE LOWER(TRIM(gerencia)) = :g AND UPPER(TRIM(trata_reporte)) = :t
                    LIMIT 1
                """), {"g": gerencia_clean, "t": trata}).fetchone()

                # Si no lo encontró directo y la trata pudiera ser un código incluido
                if not sla_row:
                    sla_row = conn.execute(text("""
                        SELECT sla.dias_sla 
                        FROM cfg_sla_tratas sla
                        JOIN cfg_gestion_metas cfg ON LOWER(TRIM(sla.gerencia)) = LOWER(TRIM(cfg.gerencia))
                                                  AND UPPER(TRIM(sla.trata_reporte)) = UPPER(TRIM(cfg.trata_reporte))
                        WHERE LOWER(TRIM(cfg.gerencia)) = :g AND :t = ANY(cfg.tratas_incluidas)
                        LIMIT 1
                    """), {"g": gerencia_clean, "t": trata}).fetchone()

                if sla_row and sla_row[0] is not None and int(sla_row[0]) > 0:
                    t_resolucion = int(sla_row[0])
                    origen_tiempo = "SLA"
            except Exception as e_sla:
                logger.warning(f"Error al leer cfg_sla_tratas para {gerencia_clean}/{trata}: {e_sla}")

            # 1.b. Fallback a valor calculado (Estimado) si no hay SLA configurado
            if t_resolucion is None:
                try:
                    res_meta = conn.execute(text("""
                        SELECT dias_propio_sector_este_ano, dias_propio_sector
                        FROM planificacion_tiempos_tramitacion_resumen
                        WHERE gerencia = :g AND trata = :t
                        LIMIT 1
                    """), {"g": gerencia_clean, "t": trata}).fetchone()

                    if res_meta:
                        val_ano = res_meta[0]
                        val_ultimo = res_meta[1]
                        if val_ano is not None and float(val_ano) > 0:
                            t_resolucion = math.ceil(float(val_ano))
                        elif val_ultimo is not None and float(val_ultimo) > 0:
                            t_resolucion = math.ceil(float(val_ultimo))
                except Exception as e_meta:
                    logger.warning(f"Error al leer planificacion_tiempos_tramitacion_resumen para {gerencia_clean}/{trata}: {e_meta}")

            if t_resolucion is None or t_resolucion <= 0:
                t_resolucion = 30
                origen_tiempo = "Estimado"

            # 2. Query de Stock directo a la vista materializada de la gerencia
            if trata == 'INTERVENCIONES':
                sql_stock = f"""
                    SELECT 
                        s.id_expediente, s.expediente, s.trata, s.descripcion_trata, 
                        NULL::text as descripcion, NULL::text as caratula, 
                        'EN TRAMITE'::text as estado_expediente, s.fecha_primer_ingreso_gerencia, 
                        s.analista, s.fecha_recepcion_analista,
                        s.dias_en_poder_actual as dias, 
                        COALESCE((CURRENT_DATE - s.fecha_primer_ingreso_gerencia::date), s.dias_en_poder_actual, 0) as dias_en_gerencia,
                        COALESCE(NULLIF(TRIM(u.apellido_nombre), ''), NULLIF(TRIM(CONCAT(u.nombre, ' ', u.apellido)), ''), s.analista) as analista_nombre,
                        COALESCE(sub.cant_subs, 0) as cant_subsanaciones,
                        COALESCE(sub.dias_subs, 0) as dias_en_subsanacion,
                        p.motivo as motivo_pase,
                        p.fecha as fecha_ultimo_pase
                    FROM mv_{gerencia_clean}_intervenciones_stock s
                    LEFT JOIN datos_usuario u ON UPPER(TRIM(u.usuario)) = UPPER(TRIM(s.analista))
                    LEFT JOIN LATERAL (
                        SELECT 
                            COUNT(*) as cant_subs,
                            ROUND(SUM(EXTRACT(epoch FROM (COALESCE(fecha_cierre, CURRENT_TIMESTAMP) - fecha_alta)) / 86400.0)::numeric, 1) as dias_subs
                        FROM mvw_ee_actividades_secgdu a
                        WHERE a.id_expediente = s.id_expediente
                          AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                    ) sub ON true
                    LEFT JOIN LATERAL (
                        SELECT motivo, fecha
                        FROM mvw_ee_pases_secgdu pase
                        WHERE pase.id_expediente = s.id_expediente
                        ORDER BY pase.fecha DESC
                        LIMIT 1
                    ) p ON true
                    ORDER BY dias_en_gerencia DESC
                """
                result = conn.execute(text(sql_stock), {"g": gerencia_clean})
            else:
                sql_stock = f"""
                    SELECT 
                        s.id_expediente, s.expediente, s.trata, s.descripcion_trata, s.descripcion, s.caratula, 
                        s.estado_expediente, s.fecha_primer_ingreso_gerencia, s.analista, s.fecha_recepcion_analista,
                        s.dias_en_poder_actual as dias, s.dias_en_gerencia,
                        COALESCE(NULLIF(TRIM(u.apellido_nombre), ''), NULLIF(TRIM(CONCAT(u.nombre, ' ', u.apellido)), ''), s.analista) as analista_nombre,
                        COALESCE(sub.cant_subs, 0) as cant_subsanaciones,
                        COALESCE(sub.dias_subs, 0) as dias_en_subsanacion,
                        p.motivo as motivo_pase,
                        p.fecha as fecha_ultimo_pase
                    FROM mv_{gerencia_clean}_stock_propio s
                    LEFT JOIN datos_usuario u ON UPPER(TRIM(u.usuario)) = UPPER(TRIM(s.analista))
                    LEFT JOIN LATERAL (
                        SELECT 
                            COUNT(*) as cant_subs,
                            ROUND(SUM(EXTRACT(epoch FROM (COALESCE(fecha_cierre, CURRENT_TIMESTAMP) - fecha_alta)) / 86400.0)::numeric, 1) as dias_subs
                        FROM mvw_ee_actividades_secgdu a
                        WHERE a.id_expediente = s.id_expediente
                          AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                    ) sub ON true
                    LEFT JOIN LATERAL (
                        SELECT motivo, fecha
                        FROM mvw_ee_pases_secgdu pase
                        WHERE pase.id_expediente = s.id_expediente
                        ORDER BY pase.fecha DESC
                        LIMIT 1
                    ) p ON true
                    WHERE s.trata = :t
                    ORDER BY s.dias_en_gerencia DESC
                """
                result = conn.execute(text(sql_stock), {"g": gerencia_clean, "t": trata})
            rows = [dict(r._mapping) for r in result.fetchall()]

            # Distribución por antigüedad / analistas y segmentación Stock / Flujo
            analyst_data = {}
            propio_month_counts = {}
            ranges = [(0, 15, "Menos de 15 dias"), (15, 30, "15 a 30 dias"), (30, 45, "30 a 45 dias"), (45, 60, "45 a 60 dias"), (60, 75, "60 a 75 dias"), (75, 90, "75 a 90 dias"), (90, 999999, "Mas de 90 dias")]

            stock_count = 0
            flujo_count = 0
            formatted_expedientes = []

            for row in rows:
                analista = (row.get('analista') or 'SIN ASIGNAR').strip()
                analista_nombre = row.get('analista_nombre') or analista
                dias = row.get('dias') or 0
                dias_gerencia = row.get('dias_en_gerencia') or 0
                f_pase = row.get('fecha_ultimo_pase') or row.get('fecha_recepcion_analista') or row.get('fecha_primer_ingreso_gerencia')
                
                # Clasificación según el tiempo de resolución
                # Si dias_en_gerencia > tiempo de resolución => STOCK (excede tiempo esperado)
                # Si dias_en_gerencia <= tiempo de resolución => FLUJO (dentro del tiempo normal)
                if dias_gerencia > t_resolucion:
                    tipo_flujo = "STOCK"
                    stock_count += 1
                else:
                    tipo_flujo = "FLUJO"
                    flujo_count += 1

                if f_pase:
                    m_key = str(f_pase)[:7]
                    propio_month_counts[m_key] = propio_month_counts.get(m_key, 0) + 1

                if analista not in analyst_data:
                    analyst_data[analista] = {
                        "analista": analista, "analista_nombre": analista_nombre, "TOTAL": 0,
                        "STOCK_PROPIO": 0, "STOCK_SUBS": 0, "STOCK": 0, "FLUJO": 0
                    }
                    for _, _, r_name in ranges: analyst_data[analista][r_name] = 0
                
                analyst_data[analista]["TOTAL"] += 1
                analyst_data[analista]["STOCK_PROPIO"] += 1
                analyst_data[analista][tipo_flujo] += 1
                    
                for r_min, r_max, r_name in ranges:
                    if r_min <= dias < r_max:
                        analyst_data[analista][r_name] += 1
                        break

                dias_int = math.ceil(float(dias))
                dias_gerencia_int = math.ceil(float(dias_gerencia))
                dias_subs_int = math.ceil(float(row.get("dias_en_subsanacion") or 0))
                dias_restantes_flujo = max(0, t_resolucion - dias_gerencia_int) if tipo_flujo == "FLUJO" else 0

                formatted_expedientes.append({
                    "id_expediente": row.get("id_expediente"),
                    "expediente": row.get("expediente"),
                    "fecha_ing": str(row.get("fecha_primer_ingreso_gerencia")) if row.get("fecha_primer_ingreso_gerencia") else None,
                    "fecha_ultimo_pase": str(row.get("fecha_ultimo_pase")) if row.get("fecha_ultimo_pase") else None,
                    "fecha_caratulacion": str(row.get("caratula")) if row.get("caratula") else None,
                    "dias": dias_int,
                    "analista": analista,
                    "analista_nombre": analista_nombre,
                    "trata": row.get("trata"),
                    "caratula": str(row.get("caratula")),
                    "descripcion_trata": row.get("descripcion_trata") or nombre_trata,
                    "descripcion": row.get("descripcion"),
                    "estado_expediente": row.get("estado_expediente"),
                    "dias_en_gerencia": dias_gerencia_int,
                    "cant_subsanaciones": int(row.get("cant_subsanaciones") or 0),
                    "dias_en_subsanacion": dias_subs_int,
                    "dias_restantes_flujo": dias_restantes_flujo,
                    "motivo_pase": row.get("motivo_pase") or "Sin Motivo",
                    "tipo_flujo": tipo_flujo,
                    "categoria": "STOCK_PROPIO"
                })

            month_dist = [{"periodo": m, "cantidad": propio_month_counts.get(m, 0)} for m in sorted(propio_month_counts.keys())]

            return {
                "nombre_trata": nombre_trata,
                "tiempo_resolucion": math.ceil(t_resolucion),
                "origen_tiempo_resolucion": origen_tiempo,
                "stock_count": stock_count,
                "flujo_count": flujo_count,
                "stock_propio_count": len(formatted_expedientes),
                "month_distribution": month_dist,
                "analyst_distribution": list(analyst_data.values()),
                "expedientes": formatted_expedientes
            }
    except Exception as e:
        logger.error(f"Error en stock_detail: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/{gerencia}/tramite/{trata}/egresos_detail")
async def get_reporte_tramite_egresos_detail(
    gerencia: str,
    trata: str,
    current_user: User = Depends(get_current_user)
):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'

    try:
        with engine.connect() as conn:
            # 1. Obtener nombre de la trata
            if trata == 'INTERVENCIONES':
                nombre_trata = "Intervenciones"
            else:
                trata_info = conn.execute(text("""
                    SELECT COALESCE(
                        (SELECT descripcion_trata FROM cfg_gestion_metas WHERE trata_reporte = :t AND gerencia = :g LIMIT 1),
                        (SELECT descripcion_trata FROM cfg_gestion_metas WHERE :t = ANY(tratas_incluidas) AND gerencia = :g LIMIT 1),
                        (SELECT descripcion_trata FROM vw_expedientes_maestro WHERE trata = :t LIMIT 1)
                    )
                """), {"t": trata, "g": gerencia_clean}).fetchone()
                nombre_trata = trata_info[0] if trata_info else trata

            # Query de egresos
            if trata == 'INTERVENCIONES':
                interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"
                sql = f"""
                    SELECT id_expediente, expediente, trata, descripcion_trata,
                           fecha_egreso, fecha_egreso as fecha_caratulacion,
                           extract(year from fecha_egreso)::int as anio_caratula,
                           extract(year from fecha_egreso)::int as anio_egreso,
                           extract(month from fecha_egreso)::int as mes_egreso,
                           to_char(fecha_egreso, 'YYYY-MM') as mes_egreso_label,
                           COALESCE(dias_afuera, 0) as dias_totales, 0 as cant_subsanaciones,
                           0 as dias_subsanacion, COALESCE(dias_afuera, 0) as dias_intervenciones, 0 as dias_area
                    FROM {interv_egr_table}
                    ORDER BY fecha_egreso DESC
                    LIMIT 2000
                """
                result = conn.execute(text(sql))
            else:
                sql = """
                    SELECT id_expediente, expediente, trata, descripcion_trata,
                           fecha_caratulacion, fecha_egreso, anio_caratula, anio_egreso,
                           mes_egreso, mes_egreso_label, dias_totales, cant_subsanaciones,
                           dias_subsanacion, dias_intervenciones, dias_area
                    FROM mvw_egresos_resueltos_metricas
                    WHERE gerencia = :gerencia AND trata = :trata
                    ORDER BY fecha_egreso DESC
                """
                result = conn.execute(text(sql), {"gerencia": gerencia_clean, "trata": trata})
            rows = [dict(r._mapping) for r in result.fetchall()]

            # Obtener métricas consolidadas desde planificacion_tiempos_tramitacion_resumen
            res_resumen = conn.execute(text("""
                SELECT 
                    dias_propio_sector, dias_subsanacion, dias_intervenciones, dias_totales, total_resueltos_ultimo_mes,
                    dias_propio_sector_este_ano, dias_subsanacion_este_ano, dias_intervenciones_este_ano, dias_totales_este_ano,
                    total_resueltos_este_ano, ultimo_mes_cerrado
                FROM planificacion_tiempos_tramitacion_resumen
                WHERE gerencia = :gerencia AND trata = :trata
                LIMIT 1
            """), {"gerencia": gerencia_clean, "trata": trata}).mappings().fetchone()

            nombres_meses = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]

            # Determinar el último mes completo cerrado
            ultimo_mes_str = res_resumen["ultimo_mes_cerrado"] if (res_resumen and res_resumen["ultimo_mes_cerrado"]) else None
            if ultimo_mes_str and '-' in str(ultimo_mes_str):
                parts = str(ultimo_mes_str).split('-')
                last_m_year = int(parts[0])
                last_m_num = int(parts[1])
            else:
                today = date.today()
                if today.month == 1:
                    last_m_year = today.year - 1
                    last_m_num = 12
                else:
                    last_m_year = today.year
                    last_m_num = today.month - 1
            
            mes_completo_nombre = f"{nombres_meses[last_m_num - 1]} {last_m_year}"

            if res_resumen:
                metrics_last_month = {
                    "dias_area": math.ceil(float(res_resumen["dias_propio_sector"] or 0)),
                    "dias_intervenciones": math.ceil(float(res_resumen["dias_intervenciones"] or 0)),
                    "dias_subsanacion": math.ceil(float(res_resumen["dias_subsanacion"] or 0)),
                    "dias_totales": math.ceil(float(res_resumen["dias_totales"] or 0)),
                    "prom_dias_area": math.ceil(float(res_resumen["dias_propio_sector"] or 0)),
                    "prom_dias_intervenciones": math.ceil(float(res_resumen["dias_intervenciones"] or 0)),
                    "prom_dias_subsanacion": math.ceil(float(res_resumen["dias_subsanacion"] or 0)),
                    "prom_dias_totales": math.ceil(float(res_resumen["dias_totales"] or 0)),
                    "total_expedientes": int(res_resumen["total_resueltos_ultimo_mes"] or 0)
                }
                metrics_2026_last_month = {
                    "dias_area": math.ceil(float(res_resumen["dias_propio_sector_este_ano"] or 0)),
                    "dias_intervenciones": math.ceil(float(res_resumen["dias_intervenciones_este_ano"] or 0)),
                    "dias_subsanacion": math.ceil(float(res_resumen["dias_subsanacion_este_ano"] or 0)),
                    "dias_totales": math.ceil(float(res_resumen["dias_totales_este_ano"] or 0)),
                    "prom_dias_area": math.ceil(float(res_resumen["dias_propio_sector_este_ano"] or 0)),
                    "prom_dias_intervenciones": math.ceil(float(res_resumen["dias_intervenciones_este_ano"] or 0)),
                    "prom_dias_subsanacion": math.ceil(float(res_resumen["dias_subsanacion_este_ano"] or 0)),
                    "prom_dias_totales": math.ceil(float(res_resumen["dias_totales_este_ano"] or 0)),
                    "total_expedientes": int(res_resumen["total_resueltos_este_ano"] or 0)
                }
            else:
                rows_last_month = [r for r in rows if r.get("anio_egreso") == last_m_year and r.get("mes_egreso") == last_m_num]
                rows_2026_last_month = [r for r in rows_last_month if r.get("anio_caratula") == 2026]

                def calc_fallback_metrics(items):
                    if not items:
                        return {
                            "dias_area": 0, "dias_intervenciones": 0, "dias_subsanacion": 0, "dias_totales": 0,
                            "prom_dias_area": 0, "prom_dias_intervenciones": 0, "prom_dias_subsanacion": 0, "prom_dias_totales": 0,
                            "total_expedientes": 0
                        }
                    import statistics
                    a_m = math.ceil(statistics.mean([float(x["dias_area"] or 0) for x in items]))
                    i_m = math.ceil(statistics.mean([float(x["dias_intervenciones"] or 0) for x in items]))
                    s_m = math.ceil(statistics.mean([float(x["dias_subsanacion"] or 0) for x in items]))
                    t_m = math.ceil(statistics.mean([float(x["dias_totales"] or 0) for x in items]))
                    return {
                        "dias_area": a_m, "dias_intervenciones": i_m, "dias_subsanacion": s_m, "dias_totales": t_m,
                        "prom_dias_area": a_m, "prom_dias_intervenciones": i_m, "prom_dias_subsanacion": s_m, "prom_dias_totales": t_m,
                        "total_expedientes": len(items)
                    }

                metrics_last_month = calc_fallback_metrics(rows_last_month)
                metrics_2026_last_month = calc_fallback_metrics(rows_2026_last_month)

            # Formatear la lista de expedientes redondeando días a enteros hacia arriba
            formatted_expedientes = []
            for r in rows:
                formatted_expedientes.append({
                    "id_expediente": r["id_expediente"],
                    "expediente": r["expediente"],
                    "trata": r["trata"],
                    "descripcion_trata": r["descripcion_trata"] or nombre_trata,
                    "fecha_caratulacion": r["fecha_caratulacion"],
                    "fecha_egreso": r["fecha_egreso"],
                    "cant_subsanaciones": int(r["cant_subsanaciones"] or 0),
                    "dias_area": math.ceil(float(r["dias_area"] or 0)),
                    "dias_intervenciones": math.ceil(float(r["dias_intervenciones"] or 0)),
                    "dias_subsanacion": math.ceil(float(r["dias_subsanacion"] or 0)),
                    "dias_totales": math.ceil(float(r["dias_totales"] or 0))
                })

            return {
                "nombre_trata": nombre_trata,
                "trata": trata,
                "gerencia": gerencia_clean,
                "mes_completo": mes_completo_nombre,
                "mes_completo_num": last_m_num,
                "mes_completo_anio": last_m_year,
                "metricas_historicas": metrics_last_month,
                "metricas_2026": metrics_2026_last_month,
                "expedientes": formatted_expedientes
            }
    except Exception as e:
        logger.error(f"Error en egresos_detail: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/{gerencia}/tramite/{trata}/subsanaciones_detail")
async def get_reporte_tramite_subsanaciones_detail(
    gerencia: str,
    trata: str,
    current_user: User = Depends(get_current_user)
):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'

    try:
        with engine.connect() as conn:
            # 1. Obtener nombre de la trata
            if trata == 'INTERVENCIONES':
                nombre_trata = "Intervenciones"
            else:
                trata_info = conn.execute(text("""
                    SELECT COALESCE(
                        (SELECT descripcion_trata FROM cfg_gestion_metas WHERE trata_reporte = :t AND gerencia = :g LIMIT 1),
                        (SELECT descripcion_trata FROM cfg_gestion_metas WHERE :t = ANY(tratas_incluidas) AND gerencia = :g LIMIT 1),
                        (SELECT descripcion_trata FROM vw_expedientes_maestro WHERE trata = :t LIMIT 1)
                    )
                """), {"t": trata, "g": gerencia_clean}).fetchone()
                nombre_trata = trata_info[0] if trata_info else trata

            if trata == 'INTERVENCIONES':
                sql = f"""
                    SELECT 
                        s.id_expediente, s.expediente, s.trata, s.descripcion_trata, 
                        NULL::text as descripcion, NULL::text as caratula,
                        s.analista,
                        COALESCE(NULLIF(TRIM(u.apellido_nombre), ''), NULLIF(TRIM(CONCAT(u.nombre, ' ', u.apellido)), ''), s.analista) as analista_nombre,
                        s.fecha_primer_ingreso_gerencia, s.fecha_apertura_subsanacion, s.dias_subsanacion_abierta, 
                        COALESCE((CURRENT_DATE - s.fecha_primer_ingreso_gerencia::date), s.dias_subsanacion_abierta, 0) as dias_en_gerencia,
                        COALESCE(sub.cant_subs, 0) as cant_subsanaciones,
                        COALESCE(sub.dias_subs_total, 0) as dias_subsanacion_total,
                        0 as dias_intervenciones
                    FROM mv_{gerencia_clean}_intervenciones_subs s
                    LEFT JOIN datos_usuario u ON UPPER(TRIM(u.usuario)) = UPPER(TRIM(s.analista))
                    LEFT JOIN LATERAL (
                        SELECT 
                            COUNT(*) as cant_subs,
                            ROUND(SUM(EXTRACT(epoch FROM (COALESCE(fecha_cierre, CURRENT_TIMESTAMP) - fecha_alta)) / 86400.0)::numeric, 1) as dias_subs_total
                        FROM mvw_ee_actividades_secgdu a
                        WHERE a.id_expediente = s.id_expediente
                          AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                    ) sub ON true
                    ORDER BY s.dias_subsanacion_abierta DESC
                """
                result = conn.execute(text(sql), {"g": gerencia_clean})
            else:
                sql = f"""
                    SELECT 
                        s.id_expediente, s.expediente, s.trata, s.descripcion_trata, s.descripcion, s.caratula,
                        s.analista,
                        COALESCE(NULLIF(TRIM(u.apellido_nombre), ''), NULLIF(TRIM(CONCAT(u.nombre, ' ', u.apellido)), ''), s.analista) as analista_nombre,
                        s.fecha_primer_ingreso_gerencia, s.fecha_apertura_subsanacion, s.dias_subsanacion_abierta, s.dias_en_gerencia,
                        COALESCE(sub.cant_subs, 0) as cant_subsanaciones,
                        COALESCE(sub.dias_subs_total, 0) as dias_subsanacion_total,
                        COALESCE(interv.dias_intervenciones, 0) as dias_intervenciones
                    FROM mv_{gerencia_clean}_subsanaciones s
                    LEFT JOIN datos_usuario u ON UPPER(TRIM(u.usuario)) = UPPER(TRIM(s.analista))
                    LEFT JOIN LATERAL (
                        SELECT 
                            COUNT(*) as cant_subs,
                            ROUND(SUM(EXTRACT(epoch FROM (COALESCE(fecha_cierre, CURRENT_TIMESTAMP) - fecha_alta)) / 86400.0)::numeric, 1) as dias_subs_total
                        FROM mvw_ee_actividades_secgdu a
                        WHERE a.id_expediente = s.id_expediente
                          AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                    ) sub ON true
                    LEFT JOIN LATERAL (
                        WITH cfg AS (
                            SELECT analistas_oficiales, buzones_ingreso
                            FROM cfg_gestion_metas
                            WHERE gerencia = :g AND trata_reporte = 'INTERVENCIONES'
                            LIMIT 1
                        ),
                        pases AS (
                            SELECT 
                                p.fecha AS f_ini,
                                CASE 
                                    WHEN ((p.destinatario = ANY (cfg.analistas_oficiales)) OR (p.destinatario = ANY (cfg.buzones_ingreso))) THEN 'ADENTRO'
                                    ELSE 'AFUERA'
                                END AS ubicacion,
                                COALESCE(LEAD(p.fecha) OVER (ORDER BY p.fecha), CURRENT_TIMESTAMP) AS f_fin
                            FROM mvw_ee_pases_secgdu p
                            CROSS JOIN cfg
                            WHERE p.id_expediente = s.id_expediente
                              AND p.fecha >= s.fecha_primer_ingreso_gerencia
                        )
                        SELECT 
                            COALESCE(ROUND(SUM(CASE WHEN ubicacion = 'AFUERA' THEN (EXTRACT(epoch FROM (f_fin - f_ini)) / 86400.0) ELSE 0.0 END)::numeric, 1), 0) AS dias_intervenciones
                        FROM pases
                    ) interv ON true
                    WHERE s.trata = :t
                    ORDER BY s.dias_subsanacion_abierta DESC
                """
                result = conn.execute(text(sql), {"g": gerencia_clean, "t": trata})
            rows = [dict(r._mapping) for r in result.fetchall()]

            analyst_data = {}
            formatted_expedientes = []
            sum_dias_actual = 0
            sum_dias_total = 0

            for r in rows:
                analista = (r.get('analista') or 'SIN ASIGNAR').strip()
                analista_nombre = r.get('analista_nombre') or analista
                dias_actual = math.ceil(float(r.get('dias_subsanacion_abierta') or 0))
                dias_total_sub = math.ceil(float(r.get('dias_subsanacion_total') or 0))
                dias_ger = math.ceil(float(r.get('dias_en_gerencia') or 0))
                dias_int = math.ceil(float(r.get('dias_intervenciones') or 0))
                cant_subs = int(r.get('cant_subsanaciones') or 0)

                sum_dias_actual += dias_actual
                sum_dias_total += dias_total_sub

                if analista not in analyst_data:
                    analyst_data[analista] = {
                        "analista": analista,
                        "analista_nombre": analista_nombre,
                        "total": 0,
                        "dias_actual_sum": 0
                    }
                analyst_data[analista]["total"] += 1
                analyst_data[analista]["dias_actual_sum"] += dias_actual

                formatted_expedientes.append({
                    "id_expediente": r.get("id_expediente"),
                    "expediente": r.get("expediente"),
                    "trata": r.get("trata"),
                    "descripcion_trata": r.get("descripcion_trata") or nombre_trata,
                    "descripcion": r.get("descripcion"),
                    "caratula": str(r.get("caratula") or ""),
                    "analista": analista,
                    "analista_nombre": analista_nombre,
                    "fecha_ingreso_gerencia": str(r.get("fecha_primer_ingreso_gerencia")) if r.get("fecha_primer_ingreso_gerencia") else None,
                    "fecha_apertura_subsanacion": str(r.get("fecha_apertura_subsanacion")) if r.get("fecha_apertura_subsanacion") else None,
                    "dias_subsanacion_actual": dias_actual,
                    "cant_subsanaciones": cant_subs,
                    "dias_subsanacion_total": dias_total_sub,
                    "dias_en_gerencia": dias_ger,
                    "dias_intervenciones": dias_int
                })

            total_subs = len(formatted_expedientes)
            prom_dias_actual = math.ceil(sum_dias_actual / total_subs) if total_subs > 0 else 0
            prom_dias_total = math.ceil(sum_dias_total / total_subs) if total_subs > 0 else 0

            analysts_list = list(analyst_data.values())
            analysts_list.sort(key=lambda x: x["total"], reverse=True)

            return {
                "nombre_trata": nombre_trata,
                "trata": trata,
                "gerencia": gerencia_clean,
                "total_subsanaciones_abiertas": total_subs,
                "prom_dias_subsanacion_actual": prom_dias_actual,
                "prom_dias_subsanacion_total": prom_dias_total,
                "analyst_distribution": analysts_list,
                "expedientes": formatted_expedientes
            }
    except Exception as e:
        logger.error(f"Error en subsanaciones_detail: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/{gerencia}/buzones")
async def get_gerencia_buzones(gerencia: str, current_user: User = Depends(get_current_user)):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
    
    if gerencia_clean in ('secgdu_todos', 'secgdu'):
        try:
            with engine.connect() as conn:
                try:
                    sql = """
                        SELECT 
                            buzon as username,
                            buzon as name,
                            total_expedientes as count,
                            egresados_efectivos,
                            egresados_no_efectivos,
                            pendientes_actividad
                        FROM public.mv_secgdu_buzones_resumen
                        ORDER BY total_expedientes DESC
                    """
                    result = conn.execute(text(sql))
                    rows = [dict(r._mapping) for r in result.fetchall()]
                except Exception as ex_view:
                    logger.warning(f"mv_secgdu_buzones_resumen not available, using fallback query: {ex_view}")
                    sql = """
                        SELECT 
                            destinatario_actual as username,
                            destinatario_actual as name,
                            COUNT(*) as count,
                            0 as egresados_efectivos,
                            0 as egresados_no_efectivos,
                            0 as pendientes_actividad
                        FROM public.mv_ultimo_pase
                        WHERE destinatario_actual IS NOT NULL
                        GROUP BY destinatario_actual
                        ORDER BY count DESC
                    """
                    result = conn.execute(text(sql))
                    rows = [dict(r._mapping) for r in result.fetchall()]
                for r in rows:
                    r["expedientes"] = []
                return rows
        except Exception as e:
            logger.error(f"Error en get_gerencia_buzones (secgdu_todos): {e}")
            raise HTTPException(status_code=500, detail=str(e))

    if gerencia_clean == 'analisis_archivo':
        try:
            with engine.connect() as conn:
                sql = """
                    SELECT 
                        up.id_expediente, 
                        ext.expediente, 
                        up.fecha_ultimo_pase as fecha_primer_ingreso_gerencia, 
                        up.fecha_ultimo_pase as fecha_recepcion_analista, 
                        (CURRENT_DATE - up.fecha_ultimo_pase::date) as dias_en_poder_actual, 
                        up.destinatario_actual as analista, 
                        up.destinatario_actual as analista_nombre, 
                        ext.trata, 
                        ext.fecha_creacion,
                        ext.descripcion_trata, 
                        ext.descripcion, 
                        ext.estado as estado_expediente,
                        (CURRENT_DATE - up.fecha_ultimo_pase::date) as dias_en_gerencia,
                        'EGRESADO' as ubicacion
                    FROM mv_ultimo_pase up
                    JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = up.id_expediente
                    WHERE up.destinatario_actual IN (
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
                    )
                """
                result = conn.execute(text(sql))
                rows = [dict(r._mapping) for r in result.fetchall()]
                
                ids_by_gerencia = defaultdict(list)
                resolved_locations = {}
                trata_overrides = {
                    "MDUG3001A": "etapa_proyecto",
                    "MDUG0104A": "etapa_proyecto",
                    "MDUG1501J": "etapa_proyecto",
                    "MDUG0142A": "etapa_proyecto",
                    "MDUG4003A": "etapa_proyecto"
                }
                for r in rows:
                    id_exp = r["id_expediente"]
                    trata = r["trata"]
                    trata_upper = trata.strip().upper() if trata else ""
                    ger = None
                    if trata_upper in trata_overrides:
                        ger = trata_overrides[trata_upper]
                    else:
                        for g, config in TRAMITES_CONFIG.items():
                            if trata_upper in config:
                                ger = g
                                break
                    if ger:
                        ids_by_gerencia[ger].append(id_exp)
                    else:
                        resolved_locations[id_exp] = "FUERA DE TABLERO"

                for ger, ids in ids_by_gerencia.items():
                    if not ids:
                        continue
                    try:
                        sp_res = conn.execute(text(f"SELECT id_expediente FROM mv_{ger}_stock_propio WHERE id_expediente IN :ids"), {"ids": tuple(ids)}).fetchall()
                        for s_row in sp_res:
                            resolved_locations[s_row[0]] = "STOCK PROPIO"
                    except Exception:
                        pass
                    try:
                        sub_res = conn.execute(text(f"SELECT id_expediente FROM mv_{ger}_subsanaciones WHERE id_expediente IN :ids"), {"ids": tuple(ids)}).fetchall()
                        for s_row in sub_res:
                            resolved_locations[s_row[0]] = "SUBSANACION"
                    except Exception:
                        pass
                    try:
                        sp_int = conn.execute(text(f"SELECT id_expediente FROM mv_{ger}_intervenciones_stock WHERE id_expediente IN :ids"), {"ids": tuple(ids)}).fetchall()
                        for s_row in sp_int:
                            if s_row[0] not in resolved_locations:
                                resolved_locations[s_row[0]] = "STOCK PROPIO (INTERVENCION)"
                    except Exception:
                        pass
                    try:
                        sub_int = conn.execute(text(f"SELECT id_expediente FROM mv_{ger}_intervenciones_subs WHERE id_expediente IN :ids"), {"ids": tuple(ids)}).fetchall()
                        for s_row in sub_int:
                            if s_row[0] not in resolved_locations:
                                resolved_locations[s_row[0]] = "SUBSANACION (INTERVENCION)"
                    except Exception:
                        pass
                    try:
                        egr_ef = conn.execute(text(f"SELECT id_expediente FROM mv_{ger}_gedos_egreso WHERE id_expediente IN :ids"), {"ids": tuple(ids)}).fetchall()
                        for s_row in egr_ef:
                            resolved_locations[s_row[0]] = "EGRESADO"
                    except Exception:
                        pass
                    try:
                        egr_ne = conn.execute(text(f"SELECT id_expediente FROM mv_{ger}_egresos_no_efectivos WHERE id_expediente IN :ids"), {"ids": tuple(ids)}).fetchall()
                        for s_row in egr_ne:
                            resolved_locations[s_row[0]] = "EGRESADO (NO EFECTIVO)"
                    except Exception:
                        pass

                last_pase_motivos = {}
                try:
                    all_ids = [r["id_expediente"] for r in rows]
                    if all_ids:
                        motivos_res = conn.execute(text("""
                            SELECT DISTINCT ON (id_expediente) id_expediente, motivo
                            FROM mvw_ee_pases_secgdu
                            WHERE id_expediente IN :ids
                            ORDER BY id_expediente, fecha DESC
                        """), {"ids": tuple(all_ids)}).fetchall()
                        for m_row in motivos_res:
                            last_pase_motivos[m_row[0]] = m_row[1] or "Sin Motivo"
                except Exception as e:
                    logger.error(f"Error querying last pase motivos: {e}")

                archive_mailboxes = {
                    'ARCHIVODGTAL', 'DGSOCAI-ARCHIVO', 'MGEYA-ARCHIVO', 'PG-ARCHIVO',
                    'SECGDU-ARCHIVODESPACHO', 'SECLYT-ARCHIVO', 'SSGDU-ARCHIVODESPACHO', 'SSGU-ARCHIVODESPACHO',
                    'DGROC-ARCHIVO', 'DGROC-OBSOBRAPREARCHIVO'
                }
                
                allowed_mailboxes = None
                try:
                    res_user = conn.execute(text("SELECT buzones FROM public.cfg_buzones_analisis_acceso WHERE tipo_sujeto = 'usuario' AND nombre_sujeto = :n"), {"n": current_user.username}).fetchone()
                    if res_user:
                        allowed_mailboxes = set(res_user[0])
                    else:
                        res_role = conn.execute(text("SELECT buzones FROM public.cfg_buzones_analisis_acceso WHERE tipo_sujeto = 'rol' AND nombre_sujeto = :r"), {"r": current_user.role}).fetchone()
                        if res_role:
                            allowed_mailboxes = set(res_role[0])
                except Exception as db_err:
                    logger.error(f"Error checking allowed mailboxes: {db_err}")

                by_analyst = {}
                for r in rows:
                    username = r["analista"] or "SIN_ASIGNAR"
                    if allowed_mailboxes is not None and username not in allowed_mailboxes:
                        continue
                        
                    name = r["analista_nombre"] or "Sin Asignar"
                    
                    id_exp = r["id_expediente"]
                    if id_exp in resolved_locations:
                        ubic = resolved_locations[id_exp]
                    elif r["analista"] in archive_mailboxes:
                        ubic = "EGRESADO"
                    else:
                        ubic = "STOCK PROPIO"

                    fecha_ing = r["fecha_primer_ingreso_gerencia"].strftime("%Y-%m-%d %H:%M:%S") if r["fecha_primer_ingreso_gerencia"] and hasattr(r["fecha_primer_ingreso_gerencia"], "strftime") else (str(r["fecha_primer_ingreso_gerencia"])[:19] if r["fecha_primer_ingreso_gerencia"] else None)
                    fecha_pase = r["fecha_recepcion_analista"].strftime("%Y-%m-%d %H:%M:%S") if r["fecha_recepcion_analista"] and hasattr(r["fecha_recepcion_analista"], "strftime") else (str(r["fecha_recepcion_analista"])[:19] if r["fecha_recepcion_analista"] else None)
                    caratula = r["fecha_creacion"].strftime("%Y-%m-%d %H:%M:%S") if r["fecha_creacion"] and hasattr(r["fecha_creacion"], "strftime") else (str(r["fecha_creacion"])[:19] if r["fecha_creacion"] else None)
                    
                    exp_item = {
                        "id_expediente": r["id_expediente"],
                        "expediente": r["expediente"],
                        "fecha_ing": fecha_ing,
                        "fecha_ultimo_pase": fecha_pase,
                        "dias": r["dias_en_poder_actual"] if r["dias_en_poder_actual"] is not None else 0,
                        "trata": r["trata"],
                        "caratula": caratula,
                        "descripcion_trata": r["descripcion_trata"] or r["descripcion"] or "S/D",
                        "estado_expediente": r["estado_expediente"] or "S/D",
                        "dias_en_gerencia": r["dias_en_gerencia"] if r["dias_en_gerencia"] is not None else 0,
                        "estado_tablero": ubic,
                        "trata_en_tablero": (ubic != "FUERA DE TABLERO"),
                        "motivo_pase": last_pase_motivos.get(r["id_expediente"], "Sin Motivo")
                    }
                    
                    if username not in by_analyst:
                        by_analyst[username] = {
                            "username": username,
                            "name": name,
                            "count": 0,
                            "expedientes": []
                        }
                    by_analyst[username]["expedientes"].append(exp_item)
                    by_analyst[username]["count"] += 1
                
                requested_mailboxes = [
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
                ]
                for mb in requested_mailboxes:
                    if allowed_mailboxes is not None and mb not in allowed_mailboxes:
                        continue
                    if mb not in by_analyst:
                        by_analyst[mb] = {
                            "username": mb,
                            "name": mb,
                            "count": 0,
                            "expedientes": []
                        }
                return list(by_analyst.values())
        except Exception as e:
            logger.error(f"Error en get_gerencia_buzones (analisis_archivo): {e}")
            raise HTTPException(status_code=500, detail=str(e))

    valid_gerencias = list(TRAMITES_CONFIG.keys()) + ['copua', 'publico_privado', 'privada', 'auditoria']
    if gerencia_clean not in valid_gerencias:
        raise HTTPException(status_code=404, detail="Gerencia no encontrada.")
        
    try:
        with engine.connect() as conn:
            # Obtener configuración de tratas y analistas para la gerencia
            cfg_rows = conn.execute(text("""
                SELECT 
                    TRIM(UPPER(trata_reporte)) as trata_reporte,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(t)) FROM unnest(tratas_incluidas) t), ARRAY[]::text[]) as tratas_incluidas,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(b)) FROM unnest(buzones_ingreso) b), ARRAY[]::text[]) as buzones_ingreso,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(a)) FROM unnest(analistas_oficiales) a), ARRAY[]::text[]) as analistas_oficiales
                FROM cfg_gestion_metas
                WHERE gerencia = :g
            """), {"g": gerencia_clean}).fetchall()

            gerencia_tratas = set()
            gerencia_analistas = set()
            gerencia_buzones = set()
            for cr in cfg_rows:
                if cr[0]:
                    gerencia_tratas.add(cr[0])
                for inc in cr[1]:
                    if inc:
                        gerencia_tratas.add(inc)
                for bi in cr[2]:
                    if bi:
                        gerencia_buzones.add(bi)
                for ao in cr[3]:
                    if ao:
                        gerencia_analistas.add(ao)

            # Fallback de tratas desde TRAMITES_CONFIG si la tabla de metas no tiene configuradas
            if not gerencia_tratas and gerencia_clean in TRAMITES_CONFIG:
                gerencia_tratas = set(k.upper() for k in TRAMITES_CONFIG[gerencia_clean].keys() if k != 'INTERVENCIONES')

            # Obtener buzones/analistas adicionales configurados en cfg_gerencias_buzones_adicionales y cfg_analistas_areas
            try:
                adic_rows = conn.execute(text("""
                    SELECT UPPER(TRIM(usuario_buzon))
                    FROM public.cfg_gerencias_buzones_adicionales
                    WHERE LOWER(TRIM(gerencia)) = :g
                """), {"g": gerencia_clean}).fetchall()
                for ar in adic_rows:
                    if ar[0]:
                        gerencia_analistas.add(ar[0])
            except Exception:
                pass

            try:
                area_rows = conn.execute(text("""
                    SELECT UPPER(TRIM(usuario_sade))
                    FROM public.cfg_analistas_areas
                    WHERE LOWER(TRIM(gerencia)) = :g AND activo = true
                """), {"g": gerencia_clean}).fetchall()
                for ar in area_rows:
                    if ar[0]:
                        gerencia_analistas.add(ar[0])
            except Exception:
                pass

            # Lista total de analistas/buzones asignados a la gerencia (tratas por defecto + adicionales de análisis)
            target_users = gerencia_analistas.union(gerencia_buzones)

            # Traer todos los expedientes cuyo ÚLTIMO PASE (mv_ultimo_pase) está actualmente en poder de un analista/buzón de esta gerencia
            # y/o pertenecen a las tratas de la gerencia en posesión de su equipo
            sql = text("""
                WITH base_up AS (
                    SELECT 
                        up.id_expediente, 
                        up.destinatario_actual,
                        up.fecha_ultimo_pase,
                        up.usuario_remitente,
                        up.estado_en_pase
                    FROM mv_ultimo_pase up
                    WHERE (
                        (:has_targets = TRUE AND UPPER(TRIM(up.destinatario_actual)) = ANY(:targets))
                        OR :has_targets = FALSE
                    )
                ),
                base_exp AS (
                    SELECT 
                        b.id_expediente, 
                        COALESCE(e.expediente, 'S/D') as expediente, 
                        TRIM(COALESCE(e.trata, 'SIN_TRATA')) as trata,
                        COALESCE(e.descripcion_trata, 'S/D') as descripcion_trata,
                        COALESCE(e.descripcion, 'S/D') as descripcion,
                        COALESCE(e.estado, b.estado_en_pase, 'Tramitación') as estado_expediente,
                        e.caratula,
                        COALESCE(e.fecha_creacion, b.fecha_ultimo_pase) as fecha_creacion,
                        COALESCE(NULLIF(TRIM(b.destinatario_actual), ''), 'SIN_DESTINATARIO') AS analista,
                        b.fecha_ultimo_pase,
                        b.usuario_remitente,
                        (CURRENT_DATE - b.fecha_ultimo_pase::date) as dias_en_poder_actual,
                        (CURRENT_DATE - COALESCE(e.fecha_creacion, b.fecha_ultimo_pase)::date) as dias_en_gerencia
                    FROM base_up b
                    LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = b.id_expediente
                    WHERE (
                        (:has_targets = TRUE AND UPPER(TRIM(b.destinatario_actual)) = ANY(:targets))
                        OR (:has_tratas = TRUE AND UPPER(TRIM(e.trata)) = ANY(:tratas))
                    )
                ),
                ult_actividad AS (
                    SELECT DISTINCT ON (a.id_expediente) a.id_expediente, a.nombre_tipo_actividad, a.estado
                    FROM mvw_ee_actividades_secgdu a
                    WHERE a.id_expediente IN (SELECT id_expediente FROM base_exp)
                    ORDER BY a.id_expediente, a.fecha_alta DESC
                )
                SELECT 
                    b.id_expediente, 
                    b.expediente, 
                    b.trata, 
                    b.descripcion_trata, 
                    b.descripcion, 
                    b.estado_expediente, 
                    b.caratula, 
                    b.fecha_creacion, 
                    b.analista, 
                    COALESCE(du.apellido_nombre, b.analista) as analista_nombre, 
                    b.fecha_ultimo_pase, 
                    b.usuario_remitente, 
                    b.dias_en_poder_actual, 
                    b.dias_en_gerencia,
                    CASE 
                        WHEN UPPER(COALESCE(b.estado_expediente, '')) LIKE '%ARCHIVO%' THEN 'ARCHIVO'
                        WHEN UPPER(COALESCE(b.estado_expediente, '')) LIKE '%GUARDA%' THEN 'GUARDA_TEMPORAL'
                        WHEN ua.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD' AND ua.estado = 'PENDIENTE' THEN 'SUBSANACION'
                        ELSE 'STOCK PROPIO'
                    END AS estado_tablero
                FROM base_exp b
                LEFT JOIN ult_actividad ua ON ua.id_expediente = b.id_expediente
                LEFT JOIN datos_usuario du ON b.analista = du.usuario
                WHERE UPPER(COALESCE(b.estado_expediente, '')) NOT LIKE '%ARCHIVO%'
                  AND UPPER(COALESCE(b.estado_expediente, '')) NOT LIKE '%GUARDA%'
                ORDER BY b.analista, b.fecha_ultimo_pase DESC NULLS LAST
            """)

            target_list = list(target_users)
            tratas_list = list(gerencia_tratas)
            
            result = conn.execute(sql, {
                "has_targets": len(target_list) > 0,
                "targets": target_list if target_list else ['__NONE__'],
                "has_tratas": len(tratas_list) > 0,
                "tratas": tratas_list if tratas_list else ['__NONE__']
            })
            rows = [dict(r._mapping) for r in result.fetchall()]

            # Si target_users contiene analistas de la gerencia, aseguramos que aparezcan en la lista aunque tengan 0 expedientes
            by_analyst = {}
            for u in target_users:
                u_clean = u.strip().upper()
                by_analyst[u_clean] = {
                    "username": u_clean,
                    "name": u_clean,
                    "count": 0,
                    "stock_propio": 0,
                    "stock_subs": 0,
                    "expedientes": []
                }

            # Map user names if available
            nombres_sql = conn.execute(text("""
                SELECT UPPER(TRIM(usuario)) as u, 
                       UPPER(TRIM(COALESCE(NULLIF(TRIM(apellido_nombre), ''), NULLIF(TRIM(CONCAT(nombre, ' ', apellido)), '')))) as nom
                FROM datos_usuario
            """)).fetchall()
            nombres_map = {r[0]: r[1] for r in nombres_sql if r[0] and r[1]}

            for u in by_analyst:
                if u in nombres_map:
                    by_analyst[u]["name"] = nombres_map[u]

            for r in rows:
                username = (r["analista"] or "SIN_ASIGNAR").strip().upper()
                name = r["analista_nombre"] or nombres_map.get(username) or username
                ubicacion = r["estado_tablero"]
                
                fecha_pase = r["fecha_ultimo_pase"].strftime("%Y-%m-%d %H:%M:%S") if r["fecha_ultimo_pase"] and hasattr(r["fecha_ultimo_pase"], "strftime") else (str(r["fecha_ultimo_pase"])[:19] if r["fecha_ultimo_pase"] else None)
                caratula = r["fecha_creacion"].strftime("%Y-%m-%d %H:%M:%S") if r["fecha_creacion"] and hasattr(r["fecha_creacion"], "strftime") else (str(r["fecha_creacion"])[:19] if r["fecha_creacion"] else None)
                
                exp_item = {
                    "id_expediente": r["id_expediente"],
                    "expediente": r["expediente"],
                    "fecha_ing": fecha_pase,
                    "fecha_ultimo_pase": fecha_pase,
                    "dias": r["dias_en_poder_actual"] if r["dias_en_poder_actual"] is not None else 0,
                    "trata": r["trata"],
                    "caratula": caratula,
                    "descripcion_trata": r["descripcion_trata"] or r["descripcion"] or "S/D",
                    "estado_expediente": r["estado_expediente"] or "S/D",
                    "dias_en_gerencia": r["dias_en_gerencia"] if r["dias_en_gerencia"] is not None else 0,
                    "estado_tablero": ubicacion,
                    "motivo_pase": r.get("usuario_remitente") or "Sin Motivo"
                }
                
                if username not in by_analyst:
                    by_analyst[username] = {
                        "username": username,
                        "name": name,
                        "count": 0,
                        "stock_propio": 0,
                        "stock_subs": 0,
                        "expedientes": []
                    }
                by_analyst[username]["expedientes"].append(exp_item)
                by_analyst[username]["count"] += 1
                if ubicacion == "SUBSANACION":
                    by_analyst[username]["stock_subs"] += 1
                else:
                    by_analyst[username]["stock_propio"] += 1
                
            return sorted(list(by_analyst.values()), key=lambda x: x["count"], reverse=True)
    except Exception as e:
        logger.error(f"Error fetching gerencia buzones: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/secgdu/buzones/{username}/expedientes")
async def get_secgdu_buzon_expedientes(username: str, current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            sql = """
                SELECT 
                    up.id_expediente, 
                    COALESCE(ext.expediente, 'S/D') as expediente, 
                    up.fecha_ultimo_pase as fecha_recepcion_analista,
                    up.fecha_ultimo_pase as fecha_primer_ingreso_gerencia, 
                    (CURRENT_DATE - up.fecha_ultimo_pase::date) as dias_en_poder_actual, 
                    COALESCE(ext.trata, 'SIN_TRATA') as trata, 
                    COALESCE(ext.fecha_creacion, up.fecha_ultimo_pase) as fecha_creacion,
                    COALESCE(ext.descripcion_trata, 'S/D') as descripcion_trata, 
                    COALESCE(ext.descripcion, 'S/D') as descripcion, 
                    COALESCE(ext.estado, up.estado_en_pase, 'Tramitación') as estado_expediente,
                    (CURRENT_DATE - up.fecha_ultimo_pase::date) as dias_en_gerencia
                FROM mv_ultimo_pase up
                LEFT JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = up.id_expediente
                WHERE up.destinatario_actual = :u
            """
            result = conn.execute(text(sql), {"u": username})
            rows = [dict(r._mapping) for r in result.fetchall()]
            
            rules_sql = """
                SELECT DISTINCT 
                    UNNEST(tratas_incluidas) AS trata,
                    UNNEST(acronimos_egreso) AS acronimo,
                    firmantes_egreso
                FROM public.cfg_gestion_metas
                WHERE trata_reporte <> 'INTERVENCIONES'
            """
            rules_res = conn.execute(text(rules_sql)).fetchall()
            rules_by_trata = {}
            for r_trata, r_acro, r_firm in rules_res:
                if r_trata not in rules_by_trata:
                    rules_by_trata[r_trata] = []
                rules_by_trata[r_trata].append((r_acro, r_firm))

            ids = [r["id_expediente"] for r in rows]
            gedos_by_exp = {}
            if ids:
                gedo_sql = """
                    SELECT id_expediente, acronimo, usuario_creador
                    FROM public.mvw_datos_gedo_secgdu
                    WHERE id_expediente IN :ids
                """
                gedo_res = conn.execute(text(gedo_sql), {"ids": tuple(ids)}).fetchall()
                for g_id, g_acro, g_user in gedo_res:
                    if g_id not in gedos_by_exp:
                        gedos_by_exp[g_id] = []
                    gedos_by_exp[g_id].append((g_acro, g_user))

            pending_activities = set()
            if ids:
                act_sql = """
                    SELECT DISTINCT ON (id_expediente) id_expediente, estado
                    FROM public.mvw_ee_actividades_secgdu
                    WHERE id_expediente IN :ids
                    ORDER BY id_expediente, fecha_alta DESC
                """
                act_res = conn.execute(text(act_sql), {"ids": tuple(ids)}).fetchall()
                for a_id, a_est in act_res:
                    if a_est == 'PENDIENTE':
                        pending_activities.add(a_id)

            last_pase_motivos = {}
            if ids:
                motivos_res = conn.execute(text("""
                    SELECT DISTINCT ON (id_expediente) id_expediente, motivo
                    FROM mvw_ee_pases_secgdu
                    WHERE id_expediente IN :ids
                    ORDER BY id_expediente, fecha DESC
                """), {"ids": tuple(ids)}).fetchall()
                for m_row in motivos_res:
                    last_pase_motivos[m_row[0]] = m_row[1] or "Sin Motivo"

            expedientes = []
            for r in rows:
                id_exp = r["id_expediente"]
                trata = r["trata"]
                
                is_efectivo = False
                if trata in rules_by_trata and id_exp in gedos_by_exp:
                    for r_acro, r_firm in rules_by_trata[trata]:
                        for g_acro, g_user in gedos_by_exp[id_exp]:
                            if g_acro == r_acro:
                                if not r_firm or g_user in r_firm:
                                    is_efectivo = True
                                    break
                        if is_efectivo:
                            break
                
                is_no_efectivo = (r["estado_expediente"] == 'Guarda Temporal' and not is_efectivo)
                
                if is_efectivo:
                    ubic = "EGRESADO"
                elif is_no_efectivo:
                    ubic = "EGRESADO (NO EFECTIVO)"
                elif id_exp in pending_activities:
                    ubic = "PENDIENTE DE ACTIVIDAD"
                else:
                    ubic = "EN STOCK"
                
                fecha_ing = r["fecha_primer_ingreso_gerencia"].strftime("%Y-%m-%d %H:%M:%S") if r["fecha_primer_ingreso_gerencia"] and hasattr(r["fecha_primer_ingreso_gerencia"], "strftime") else (str(r["fecha_primer_ingreso_gerencia"])[:19] if r["fecha_primer_ingreso_gerencia"] else None)
                fecha_pase = r["fecha_recepcion_analista"].strftime("%Y-%m-%d %H:%M:%S") if r["fecha_recepcion_analista"] and hasattr(r["fecha_recepcion_analista"], "strftime") else (str(r["fecha_recepcion_analista"])[:19] if r["fecha_recepcion_analista"] else None)
                caratula = r["fecha_creacion"].strftime("%Y-%m-%d %H:%M:%S") if r["fecha_creacion"] and hasattr(r["fecha_creacion"], "strftime") else (str(r["fecha_creacion"])[:19] if r["fecha_creacion"] else None)
                
                exp_item = {
                    "id_expediente": id_exp,
                    "expediente": r["expediente"],
                    "fecha_ing": fecha_ing,
                    "fecha_ultimo_pase": fecha_pase,
                    "dias": r["dias_en_poder_actual"] if r["dias_en_poder_actual"] is not None else 0,
                    "trata": trata,
                    "caratula": caratula,
                    "descripcion_trata": r["descripcion_trata"] or r["descripcion"] or "S/D",
                    "estado_expediente": r["estado_expediente"] or "S/D",
                    "dias_en_gerencia": r["dias_en_gerencia"] if r["dias_en_gerencia"] is not None else 0,
                    "estado_tablero": ubic,
                    "trata_en_tablero": True,
                    "motivo_pase": last_pase_motivos.get(id_exp, "Sin Motivo")
                }
                expedientes.append(exp_item)
                
            return expedientes
    except Exception as e:
        logger.error(f"Error en get_secgdu_buzon_expedientes: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/{gerencia}/intervenciones/detalle")
async def get_intervenciones_detalle(gerencia: str, current_user: User = Depends(get_current_user)):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
    if gerencia_clean not in TRAMITES_CONFIG:
        raise HTTPException(status_code=404, detail="Gerencia no encontrada.")
    
    try:
        with engine.connect() as conn:
            if gerencia_clean in ['instalaciones', 'morfologia', 'contable', 'etapa_proyecto', 'catastro', 'aph', 'usos', 'regularizacion']:
                sql = f"""
                    SELECT trata, descripcion_trata as detalle, dias_en_poder_actual as dias_stock
                    FROM mv_{gerencia_clean}_intervenciones_stock
                """
                result = conn.execute(text(sql))
            else:
                cfg_query = text("""
                    SELECT buzones_ingreso, analistas_oficiales 
                    FROM cfg_gestion_metas 
                    WHERE gerencia = :g AND trata_reporte = 'INTERVENCIONES'
                """)
                cfg_res = conn.execute(cfg_query, {"g": gerencia_clean}).fetchone()
                
                if not cfg_res: return []
                
                sector_whitelist = (cfg_res[0] or []) + (cfg_res[1] or [])
                if not sector_whitelist: return []

                sql = """
                    SELECT trata, descripcion as detalle, dias_ultimo_movimiento as dias_stock
                    FROM mvw_stock_actual_detalle
                    WHERE is_subs = 0 
                      AND gerencia = :g
                      AND trata_reporte = 'INTERVENCIONES'
                      AND analista_actual = ANY(:whitelist)
                """
                result = conn.execute(text(sql), {"g": gerencia_clean, "whitelist": sector_whitelist})
            
            rows = [dict(r._mapping) for r in result.fetchall()]
            if not rows: return []
            df = pd.DataFrame(rows)

            def get_range(d):
                if d < 15: return "Menos de 15 dias"
                if d <= 30: return "15 a 30 dias"
                if d <= 45: return "30 a 45 dias"
                if d <= 60: return "45 a 60 dias"
                if d <= 75: return "60 a 75 dias"
                if d <= 90: return "75 a 90 dias"
                return "Mas de 90 dias"

            df['rango'] = df['dias_stock'].apply(get_range)
            
            trata_nombres = df.groupby('trata')['detalle'].first().to_dict()
            
            pivot = df.groupby(['trata', 'rango']).size().unstack(fill_value=0)
            
            ranges = ["Menos de 15 dias", "15 a 30 dias", "30 a 45 dias", "45 a 60 dias", "60 a 75 dias", "75 a 90 dias", "Mas de 90 dias"]
            for r in ranges:
                if r not in pivot.columns: pivot[r] = 0
            
            pivot['TOTAL'] = pivot.sum(axis=1)
            pivot = pivot.reset_index()
            
            pivot['detalle'] = pivot['trata'].map(trata_nombres)
            
            return pivot.sort_values(by='TOTAL', ascending=False).to_dict(orient='records')
    except Exception as e:
        logger.error(f"Error en intervenciones detalle: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/{gerencia}/tramite/{trata}/detalle_periodo")
async def get_tramite_detalle_periodo(
    gerencia: str, 
    trata: str, 
    periodo: str, 
    metrica: str, 
    current_user: User = Depends(get_current_user)
):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
        
    if gerencia_clean not in TRAMITES_CONFIG:
        raise HTTPException(status_code=404, detail="Gerencia no encontrada.")
        
    periodo_norm = periodo
    if '-' in periodo:
        parts = periodo.split('-')
        if len(parts) == 2:
            try:
                year = int(parts[0])
                month = int(parts[1])
                periodo_norm = f"{year:04d}-{month:02d}"
            except ValueError:
                pass
    try:
        with engine.connect() as conn:
            trata_codes = list(TRAMITES_CONFIG[gerencia_clean].keys())
            tratas_oficiales = [t for t in trata_codes if t != 'INTERVENCIONES']
            is_official = trata in tratas_oficiales
            
            # Determine if we should query live stock or historical stock
            from datetime import datetime
            current_month_str = datetime.now().strftime('%Y-%m')
            is_current_month = (periodo_norm == current_month_str)
            
            import calendar
            try:
                p_parts = periodo_norm.split('-')
                p_year = int(p_parts[0])
                p_month = int(p_parts[1])
                p_last_day = calendar.monthrange(p_year, p_month)[1]
                cut_off_date = f"{p_year:04d}-{p_month:02d}-{p_last_day:02d}"
            except Exception:
                cut_off_date = datetime.now().strftime('%Y-%m-%d')

            sql = ""
            params = {
                "periodo": periodo_norm,
                "trata": trata,
                "g": gerencia_clean,
                "cut_off_date": cut_off_date,
                "tratas_oficiales": tratas_oficiales
            }

            if metrica in ['STOCK_PROPIO', 'STOCK_SUBS', 'STOCK_TOTAL'] and not is_current_month:
                interv_egr_join = ""
                if gerencia_clean == 'contable':
                    interv_egr_table = "mv_contable_intervenciones_egresadas"
                else:
                    interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos"

                if metrica == 'STOCK_PROPIO':
                    sql = f"""
                        WITH cfg AS (
                            SELECT cfg_gestion_metas.analistas_oficiales,
                                   cfg_gestion_metas.buzones_ingreso
                            FROM cfg_gestion_metas 
                            WHERE cfg_gestion_metas.gerencia = :g AND cfg_gestion_metas.trata_reporte = 'INTERVENCIONES'
                        ),
                        destinatario_por_corte AS (
                            SELECT DISTINCT ON (u.id_expediente) 
                                u.id_expediente,
                                u.expediente,
                                u.trata,
                                u.es_trata_propia,
                                u.descripcion_trata,
                                u.descripcion,
                                u.caratula,
                                u.estado_expediente,
                                u.fecha_primer_ingreso_gerencia,
                                p.destinatario AS analista,
                                p.fecha AS fecha_recepcion_analista
                            FROM mv_{gerencia_clean}_universo u
                            JOIN mvw_ee_pases_secgdu p ON p.id_expediente = u.id_expediente AND p.fecha::date <= CAST(:cut_off_date AS date)
                            ORDER BY u.id_expediente, p.fecha DESC
                        ),
                        subsanacion_abierta AS (
                            SELECT DISTINCT ON (d.id_expediente) d.id_expediente, true AS tiene_subsanacion
                            FROM destinatario_por_corte d
                            JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = d.id_expediente 
                                                           AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'::text 
                                                           AND a.estado = 'PENDIENTE'::text
                                                           AND a.fecha_alta::date <= CAST(:cut_off_date AS date) 
                                                           AND (a.fecha_cierre IS NULL OR a.fecha_cierre::date > CAST(:cut_off_date AS date))
                            ORDER BY d.id_expediente, a.fecha_alta DESC
                        )
                        SELECT 
                            CASE WHEN d.es_trata_propia THEN 'OFICIAL' ELSE 'INTERVENCION' END AS "TIPO TRAMITE",
                            d.expediente AS "EXPEDIENTE",
                            d.trata AS "TRAMITE",
                            to_char(d.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                            to_char(d.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                            (CAST(:cut_off_date AS date) - CAST(d.fecha_recepcion_analista AS date)) AS "DIAS EN PODER",
                            d.analista AS "ANALISTA",
                            d.descripcion_trata AS "DETALLE TRATA",
                            d.descripcion AS "DESCRIPCION",
                            d.estado_expediente AS "ESTADO"
                        FROM destinatario_por_corte d
                        CROSS JOIN cfg
                        LEFT JOIN subsanacion_abierta s ON s.id_expediente = d.id_expediente
                        WHERE ((d.analista = ANY(cfg.analistas_oficiales)) OR (d.analista = ANY(cfg.buzones_ingreso)))
                          AND COALESCE(s.tiene_subsanacion, false) = false
                          AND NOT EXISTS (
                              SELECT 1 FROM mv_{gerencia_clean}_gedos_egreso ge
                              WHERE ge.id_expediente = d.id_expediente AND ge.fecha_egreso::date <= CAST(:cut_off_date AS date)
                          )
                          AND NOT EXISTS (
                              SELECT 1 FROM mv_{gerencia_clean}_egresos_no_efectivos ne
                              WHERE ne.id_expediente = d.id_expediente AND ne.fecha_ultimo_movimiento::date <= CAST(:cut_off_date AS date)
                          )
                          AND (:trata = 'ALL' 
                               OR :trata = 'INTERVENCIONES' AND d.trata NOT IN (SELECT unnest(tratas_incluidas) FROM cfg_gestion_metas WHERE gerencia = :g)
                               OR :trata != 'INTERVENCIONES' AND d.trata = :trata)
                        ORDER BY "DIAS EN PODER" DESC
                    """
                elif metrica == 'STOCK_SUBS':
                    sql = f"""
                        WITH cfg AS (
                            SELECT cfg_gestion_metas.analistas_oficiales,
                                   cfg_gestion_metas.buzones_ingreso
                            FROM cfg_gestion_metas 
                            WHERE cfg_gestion_metas.gerencia = :g AND cfg_gestion_metas.trata_reporte = 'INTERVENCIONES'
                        ),
                        destinatario_por_corte AS (
                            SELECT DISTINCT ON (u.id_expediente) 
                                u.id_expediente,
                                u.expediente,
                                u.trata,
                                u.es_trata_propia,
                                u.descripcion_trata,
                                u.descripcion,
                                u.caratula,
                                u.estado_expediente,
                                u.fecha_primer_ingreso_gerencia,
                                p.destinatario AS analista,
                                p.fecha AS fecha_recepcion_analista
                            FROM mv_{gerencia_clean}_universo u
                            JOIN mvw_ee_pases_secgdu p ON p.id_expediente = u.id_expediente AND p.fecha::date <= CAST(:cut_off_date AS date)
                            ORDER BY u.id_expediente, p.fecha DESC
                        ),
                        subsanacion_abierta AS (
                            SELECT DISTINCT ON (d.id_expediente) d.id_expediente, true AS tiene_subsanacion
                            FROM destinatario_por_corte d
                            JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = d.id_expediente 
                                                           AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'::text 
                                                           AND a.estado = 'PENDIENTE'::text
                                                           AND a.fecha_alta::date <= CAST(:cut_off_date AS date) 
                                                           AND (a.fecha_cierre IS NULL OR a.fecha_cierre::date > CAST(:cut_off_date AS date))
                            ORDER BY d.id_expediente, a.fecha_alta DESC
                        )
                        SELECT 
                            CASE WHEN d.es_trata_propia THEN 'OFICIAL' ELSE 'INTERVENCION' END AS "TIPO TRAMITE",
                            d.expediente AS "EXPEDIENTE",
                            d.trata AS "TRAMITE",
                            to_char(d.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                            to_char(d.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                            (CAST(:cut_off_date AS date) - CAST(d.fecha_recepcion_analista AS date)) AS "DIAS EN PODER",
                            d.analista AS "ANALISTA",
                            d.descripcion_trata AS "DETALLE TRATA",
                            d.descripcion AS "DESCRIPCION",
                            d.estado_expediente AS "ESTADO"
                        FROM destinatario_por_corte d
                        CROSS JOIN cfg
                        JOIN subsanacion_abierta s ON s.id_expediente = d.id_expediente
                        WHERE ((d.analista = ANY(cfg.analistas_oficiales)) OR (d.analista = ANY(cfg.buzones_ingreso)))
                          AND NOT EXISTS (
                              SELECT 1 FROM mv_{gerencia_clean}_gedos_egreso ge
                              WHERE ge.id_expediente = d.id_expediente AND ge.fecha_egreso::date <= CAST(:cut_off_date AS date)
                          )
                          AND NOT EXISTS (
                              SELECT 1 FROM mv_{gerencia_clean}_egresos_no_efectivos ne
                              WHERE ne.id_expediente = d.id_expediente AND ne.fecha_ultimo_movimiento::date <= CAST(:cut_off_date AS date)
                          )
                          AND (:trata = 'ALL' 
                               OR :trata = 'INTERVENCIONES' AND d.trata NOT IN (SELECT unnest(tratas_incluidas) FROM cfg_gestion_metas WHERE gerencia = :g)
                               OR :trata != 'INTERVENCIONES' AND d.trata = :trata)
                        ORDER BY "DIAS EN PODER" DESC
                    """
                elif metrica == 'STOCK_TOTAL':
                    sql = f"""
                        WITH cfg AS (
                            SELECT cfg_gestion_metas.analistas_oficiales,
                                   cfg_gestion_metas.buzones_ingreso
                            FROM cfg_gestion_metas 
                            WHERE cfg_gestion_metas.gerencia = :g AND cfg_gestion_metas.trata_reporte = 'INTERVENCIONES'
                        ),
                        destinatario_por_corte AS (
                            SELECT DISTINCT ON (u.id_expediente) 
                                u.id_expediente,
                                u.expediente,
                                u.trata,
                                u.es_trata_propia,
                                u.descripcion_trata,
                                u.descripcion,
                                u.caratula,
                                u.estado_expediente,
                                u.fecha_primer_ingreso_gerencia,
                                p.destinatario AS analista,
                                p.fecha AS fecha_recepcion_analista
                            FROM mv_{gerencia_clean}_universo u
                            JOIN mvw_ee_pases_secgdu p ON p.id_expediente = u.id_expediente AND p.fecha::date <= CAST(:cut_off_date AS date)
                            ORDER BY u.id_expediente, p.fecha DESC
                        ),
                        subsanacion_abierta AS (
                            SELECT DISTINCT ON (d.id_expediente) d.id_expediente, true AS tiene_subsanacion
                            FROM destinatario_por_corte d
                            JOIN mvw_ee_actividades_secgdu a ON a.id_expediente = d.id_expediente 
                                                           AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'::text 
                                                           AND a.estado = 'PENDIENTE'::text
                                                           AND a.fecha_alta::date <= CAST(:cut_off_date AS date) 
                                                           AND (a.fecha_cierre IS NULL OR a.fecha_cierre::date > CAST(:cut_off_date AS date))
                            ORDER BY d.id_expediente, a.fecha_alta DESC
                        )
                        SELECT 
                            CASE WHEN s.tiene_subsanacion = true THEN 'SUBSANACION' ELSE 'STOCK PROPIO' END AS "TIPO STOCK",
                            d.expediente AS "EXPEDIENTE",
                            d.trata AS "TRAMITE",
                            to_char(d.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO",
                            to_char(d.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA",
                            (CAST(:cut_off_date AS date) - CAST(d.fecha_recepcion_analista AS date)) AS "DIAS EN PODER",
                            d.analista AS "ANALISTA",
                            d.descripcion_trata AS "DETALLE TRATA",
                            d.estado_expediente AS "ESTADO"
                        FROM destinatario_por_corte d
                        CROSS JOIN cfg
                        LEFT JOIN subsanacion_abierta s ON s.id_expediente = d.id_expediente
                        WHERE ((d.analista = ANY(cfg.analistas_oficiales)) OR (d.analista = ANY(cfg.buzones_ingreso)))
                          AND NOT EXISTS (
                              SELECT 1 FROM mv_{gerencia_clean}_gedos_egreso ge
                              WHERE ge.id_expediente = d.id_expediente AND ge.fecha_egreso::date <= CAST(:cut_off_date AS date)
                          )
                          AND NOT EXISTS (
                              SELECT 1 FROM mv_{gerencia_clean}_egresos_no_efectivos ne
                              WHERE ne.id_expediente = d.id_expediente AND ne.fecha_ultimo_movimiento::date <= CAST(:cut_off_date AS date)
                          )
                          AND (:trata = 'ALL' 
                               OR :trata = 'INTERVENCIONES' AND d.trata NOT IN (SELECT unnest(tratas_incluidas) FROM cfg_gestion_metas WHERE gerencia = :g)
                               OR :trata != 'INTERVENCIONES' AND d.trata = :trata)
                        ORDER BY "DIAS EN PODER" DESC
                    """
            else:
                if trata == 'ALL':
                    if metrica == 'ING':
                        sql = f"""
                            SELECT 
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_ingreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                t.buzon AS "BUZON INGRESO",
                                e.usuario_modificador AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_ingresos_eventos t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            WHERE to_char(t.fecha_ingreso, 'YYYY-MM') = :periodo
                            ORDER BY t.fecha_ingreso DESC
                        """
                    elif metrica == 'EGR_EF':
                        interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"
                        if gerencia_clean != 'contable':
                            sql = f"""
                                SELECT 
                                    'OFICIAL' AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.documento_egreso AS "DOCUMENTO EGRESO/DESTINO", 
                                    t.acronimo_egreso AS "ACRONIMO EGRESO", 
                                    t.usuario_egreso AS "USUARIO EGRESO",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_gedos_egreso t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                UNION ALL
                                SELECT 
                                    'INTERVENCION' AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.destino_externo AS "DOCUMENTO EGRESO/DESTINO",
                                    '' AS "ACRONIMO EGRESO",
                                    t.usuario_que_envia AS "USUARIO EGRESO",
                                    t.descripcion_trata AS "DETALLE TRATA",
                                    e.estado AS "ESTADO"
                                FROM {interv_egr_table} t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                ORDER BY 4 DESC
                            """
                        else:
                            sql = f"""
                                SELECT 
                                    'OFICIAL' AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.documento_egreso AS "DOCUMENTO EGRESO/DESTINO", 
                                    t.acronimo_egreso AS "ACRONIMO EGRESO", 
                                    t.usuario_egreso AS "USUARIO EGRESO",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_gedos_egreso t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                UNION ALL
                                SELECT 
                                    'INTERVENCION' AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.destino_actual AS "DOCUMENTO EGRESO/DESTINO",
                                    '' AS "ACRONIMO EGRESO",
                                    '' AS "USUARIO EGRESO",
                                    t.descripcion_trata AS "DETALLE TRATA",
                                    e.estado AS "ESTADO"
                                FROM {interv_egr_table} t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                ORDER BY 4 DESC
                            """
                    elif metrica == 'EGR_NE':
                        sql = f"""
                            SELECT 
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_ultimo_movimiento, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA ULTIMO PASO",
                                t.poseedor_actual AS "DESTINATARIO/BUZON",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_egresos_no_efectivos t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            WHERE to_char(t.fecha_ultimo_movimiento, 'YYYY-MM') = :periodo
                            ORDER BY t.fecha_ultimo_movimiento DESC
                        """
                    elif metrica == 'EGR_TOT':
                        interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"
                        if gerencia_clean != 'contable':
                            sql = f"""
                                SELECT 
                                    'EFECTIVO' AS "TIPO EGRESO",
                                    'OFICIAL' AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.documento_egreso AS "DETALLE EGRESO (DOC/BUZON)",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_gedos_egreso t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                UNION ALL
                                SELECT 
                                    'EFECTIVO' AS "TIPO EGRESO",
                                    'INTERVENCION' AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.destino_externo AS "DETALLE EGRESO (DOC/BUZON)",
                                    t.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM {interv_egr_table} t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                UNION ALL
                                SELECT 
                                    'NO EFECTIVO' AS "TIPO EGRESO",
                                    CASE WHEN t.trata = ANY(:tratas_oficiales) THEN 'OFICIAL' ELSE 'INTERVENCION' END AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_ultimo_movimiento, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.poseedor_actual AS "DETALLE EGRESO (DOC/BUZON)",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_egresos_no_efectivos t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_ultimo_movimiento, 'YYYY-MM') = :periodo
                                ORDER BY 5 DESC
                            """
                        else:
                            sql = f"""
                                SELECT 
                                    'EFECTIVO' AS "TIPO EGRESO",
                                    'OFICIAL' AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.documento_egreso AS "DETALLE EGRESO (DOC/BUZON)",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_gedos_egreso t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                UNION ALL
                                SELECT 
                                    'EFECTIVO' AS "TIPO EGRESO",
                                    'INTERVENCION' AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.destino_actual AS "DETALLE EGRESO (DOC/BUZON)",
                                    t.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM {interv_egr_table} t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                UNION ALL
                                SELECT 
                                    'NO EFECTIVO' AS "TIPO EGRESO",
                                    CASE WHEN t.trata = ANY(:tratas_oficiales) THEN 'OFICIAL' ELSE 'INTERVENCION' END AS "TIPO TRAMITE",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_ultimo_movimiento, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.poseedor_actual AS "DETALLE EGRESO (DOC/BUZON)",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_egresos_no_efectivos t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_ultimo_movimiento, 'YYYY-MM') = :periodo
                                ORDER BY 5 DESC
                            """
                        params["tratas_oficiales"] = tratas_oficiales
                    elif metrica == 'STOCK_PROPIO':
                        sql = f"""
                            SELECT 
                                'OFICIAL' AS "TIPO TRAMITE",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_stock_propio t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            UNION ALL
                            SELECT 
                                'INTERVENCION' AS "TIPO TRAMITE",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                t.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_intervenciones_stock t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            ORDER BY "DIAS EN PODER" DESC
                        """
                    elif metrica == 'STOCK_SUBS':
                        sql = f"""
                            SELECT 
                                'OFICIAL' AS "TIPO TRAMITE",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_subsanaciones t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            UNION ALL
                            SELECT 
                                'INTERVENCION' AS "TIPO TRAMITE",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                t.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_intervenciones_subs t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            ORDER BY "DIAS EN PODER" DESC
                        """
                    elif metrica == 'STOCK_TOTAL':
                        sql = f"""
                            SELECT 
                                'STOCK PROPIO' AS "TIPO STOCK",
                                'OFICIAL' AS "TIPO TRAMITE",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_stock_propio t
                            LEFT JOIN vw_expedientes_maestro e ON e.id_expediente = t.id_expediente
                            UNION ALL
                            SELECT 
                                'SUBSANACION' AS "TIPO STOCK",
                                'OFICIAL' AS "TIPO TRAMITE",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_subsanaciones t
                            LEFT JOIN vw_expedientes_maestro e ON e.id_expediente = t.id_expediente
                            UNION ALL
                            SELECT 
                                'STOCK PROPIO' AS "TIPO STOCK",
                                'INTERVENCION' AS "TIPO TRAMITE",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                t.descripcion_trata AS "DETALLE TRATA", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_intervenciones_stock t
                            LEFT JOIN vw_expedientes_maestro e ON e.id_expediente = t.id_expediente
                            UNION ALL
                            SELECT 
                                'SUBSANACION' AS "TIPO STOCK",
                                'INTERVENCION' AS "TIPO TRAMITE",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                t.descripcion_trata AS "DETALLE TRATA", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_intervenciones_subs t
                            LEFT JOIN vw_expedientes_maestro e ON e.id_expediente = t.id_expediente
                            ORDER BY 7 DESC
                        """
                else:
                    if metrica == 'ING':
                        sql = f"""
                            SELECT 
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_ingreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                t.buzon AS "BUZON INGRESO",
                                e.usuario_modificador AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_ingresos_eventos t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            WHERE to_char(t.fecha_ingreso, 'YYYY-MM') = :periodo
                              AND (:trata = 'INTERVENCIONES' AND t.trata NOT IN (SELECT unnest(tratas_incluidas) FROM cfg_gestion_metas WHERE gerencia = :g)
                                   OR :trata != 'INTERVENCIONES' AND t.trata = :trata)
                            ORDER BY t.fecha_ingreso DESC
                        """
                    elif metrica == 'EGR_EF':
                        if is_official:
                            sql = f"""
                                SELECT 
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.documento_egreso AS "DOCUMENTO EGRESO", 
                                    t.acronimo_egreso AS "ACRONIMO EGRESO", 
                                    t.usuario_egreso AS "USUARIO EGRESO",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.descripcion AS "DESCRIPCION", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_gedos_egreso t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                  AND t.trata = :trata
                                ORDER BY t.fecha_egreso DESC
                            """
                        else:
                            interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"
                            if gerencia_clean != 'contable':
                                sql = f"""
                                    SELECT 
                                        t.expediente AS "EXPEDIENTE", 
                                        t.trata AS "TRAMITE", 
                                        to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                        t.usuario_que_envia AS "USUARIO QUE ENVIA", 
                                        t.destino_externo AS "DESTINO EXTERNO",
                                        t.descripcion_trata AS "DETALLE TRATA",
                                        e.descripcion AS "DESCRIPCION", 
                                        e.estado AS "ESTADO"
                                    FROM {interv_egr_table} t
                                    LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                    WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                    ORDER BY t.fecha_egreso DESC
                                """
                            else:
                                sql = f"""
                                    SELECT 
                                        t.expediente AS "EXPEDIENTE", 
                                        t.trata AS "TRAMITE", 
                                        to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                        t.destino_actual AS "DESTINO ACTUAL", 
                                        t.dias_afuera AS "DIAS AFUERA",
                                        t.descripcion_trata AS "DETALLE TRATA",
                                        e.descripcion AS "DESCRIPCION", 
                                        e.estado AS "ESTADO"
                                    FROM {interv_egr_table} t
                                    LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                    WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                    ORDER BY t.fecha_egreso DESC
                                """
                    elif metrica == 'EGR_NE':
                        sql = f"""
                            SELECT 
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_ultimo_movimiento, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA ULTIMO PASO",
                                t.poseedor_actual AS "DESTINATARIO/BUZON",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM mv_{gerencia_clean}_egresos_no_efectivos t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            WHERE to_char(t.fecha_ultimo_movimiento, 'YYYY-MM') = :periodo
                              AND (:trata = 'INTERVENCIONES' AND t.trata NOT IN (SELECT unnest(tratas_incluidas) FROM cfg_gestion_metas WHERE gerencia = :g)
                                   OR :trata != 'INTERVENCIONES' AND t.trata = :trata)
                            ORDER BY t.fecha_ultimo_movimiento DESC
                        """
                    elif metrica == 'EGR_TOT':
                        if is_official:
                            sql = f"""
                                SELECT 
                                    'EFECTIVO' AS "TIPO EGRESO",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.documento_egreso AS "DOCUMENTO EGRESO",
                                    t.acronimo_egreso AS "ACRONIMO EGRESO",
                                    t.documento_egreso AS "DETALLE EGRESO (DOC/BUZON)",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_gedos_egreso t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                  AND t.trata = :trata
                                UNION ALL
                                SELECT 
                                    'NO EFECTIVO' AS "TIPO EGRESO",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_ultimo_movimiento, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    '' AS "DOCUMENTO EGRESO",
                                    '' AS "ACRONIMO EGRESO",
                                    t.poseedor_actual AS "DETALLE EGRESO (DOC/BUZON)",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_egresos_no_efectivos t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_ultimo_movimiento, 'YYYY-MM') = :periodo
                                  AND t.trata = :trata
                                ORDER BY 4 DESC
                            """
                        else:
                            interv_egr_table = f"mv_{gerencia_clean}_interv_egresos_eventos" if gerencia_clean != 'contable' else "mv_contable_intervenciones_egresadas"
                            sql = f"""
                                SELECT 
                                    'EFECTIVO' AS "TIPO EGRESO",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    t.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM {interv_egr_table} t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_egreso, 'YYYY-MM') = :periodo
                                UNION ALL
                                SELECT 
                                    'NO EFECTIVO' AS "TIPO EGRESO",
                                    t.expediente AS "EXPEDIENTE", 
                                    t.trata AS "TRAMITE", 
                                    to_char(t.fecha_ultimo_movimiento, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA EGRESO",
                                    e.descripcion_trata AS "DETALLE TRATA", 
                                    e.estado AS "ESTADO"
                                FROM mv_{gerencia_clean}_egresos_no_efectivos t
                                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                                WHERE to_char(t.fecha_ultimo_movimiento, 'YYYY-MM') = :periodo
                                  AND t.trata NOT IN (SELECT unnest(tratas_incluidas) FROM cfg_gestion_metas WHERE gerencia = :g)
                                ORDER BY 4 DESC
                            """
                    elif metrica == 'STOCK_PROPIO':
                        stock_table = f"mv_{gerencia_clean}_stock_propio" if is_official else f"mv_{gerencia_clean}_intervenciones_stock"
                        sql = f"""
                            SELECT 
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM {stock_table} t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            WHERE (:trata = 'INTERVENCIONES' OR t.trata = :trata)
                            ORDER BY t.dias_en_poder_actual DESC
                        """
                    elif metrica == 'STOCK_SUBS':
                        stock_table = f"mv_{gerencia_clean}_subsanaciones" if is_official else f"mv_{gerencia_clean}_intervenciones_subs"
                        sql = f"""
                            SELECT 
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.descripcion AS "DESCRIPCION", 
                                e.estado AS "ESTADO"
                            FROM {stock_table} t
                            LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = t.id_expediente
                            WHERE (:trata = 'INTERVENCIONES' OR t.trata = :trata)
                            ORDER BY t.dias_en_poder_actual DESC
                        """
                    elif metrica == 'STOCK_TOTAL':
                        stock_table = f"mv_{gerencia_clean}_stock_propio" if is_official else f"mv_{gerencia_clean}_intervenciones_stock"
                        subs_table = f"mv_{gerencia_clean}_subsanaciones" if is_official else f"mv_{gerencia_clean}_intervenciones_subs"
                        sql = f"""
                            SELECT 
                                'STOCK PROPIO' AS "TIPO STOCK",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.estado AS "ESTADO"
                            FROM {stock_table} t
                            LEFT JOIN vw_expedientes_maestro e ON e.id_expediente = t.id_expediente
                            WHERE (:trata = 'INTERVENCIONES' OR t.trata = :trata)
                            UNION ALL
                            SELECT 
                                'SUBSANACION' AS "TIPO STOCK",
                                t.expediente AS "EXPEDIENTE", 
                                t.trata AS "TRAMITE", 
                                to_char(t.fecha_primer_ingreso_gerencia, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA INGRESO", 
                                to_char(t.fecha_recepcion_analista, 'YYYY-MM-DD HH24:MI:SS') AS "FECHA RECEPCION ANALISTA", 
                                t.dias_en_poder_actual AS "DIAS EN PODER", 
                                t.analista AS "ANALISTA",
                                e.descripcion_trata AS "DETALLE TRATA", 
                                e.estado AS "ESTADO"
                            FROM {subs_table} t
                            LEFT JOIN vw_expedientes_maestro e ON e.id_expediente = t.id_expediente
                            WHERE (:trata = 'INTERVENCIONES' OR t.trata = :trata)
                            ORDER BY 6 DESC
                        """

            result = conn.execute(text(sql), params)
            rows = result.fetchall()
            return [dict(row._mapping) for row in rows]
    except Exception as e:
        logger.error(f"Error en detalle_periodo: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/cierre_mes")
async def get_cierre_mes(mes: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$"), current_user: User = Depends(get_current_user)):
    if not mes:
        now = datetime.now()
        prev_m = now.month - 1
        prev_y = now.year
        if prev_m == 0:
            prev_m = 12
            prev_y -= 1
        mes = f"{prev_y}-{str(prev_m).zfill(2)}"

    _ck = f"cierre_mes_{mes}"
    hit, data = cached_response(_ck, ttl_seconds=300)
    if hit:
        return data
    try:
        try:
            parts = mes.split('-')
            year = int(parts[0])
            month = int(parts[1])
            dt_first = date(year, month, 1)
        except Exception:
            raise HTTPException(status_code=400, detail="Formato de mes inválido. Usar YYYY-MM")

        if dt_first.month == 1:
            prev_dt = date(dt_first.year - 1, 12, 1)
        else:
            prev_dt = date(dt_first.year, dt_first.month - 1, 1)
            
        prev_mes = f"{prev_dt.year}-{str(prev_dt.month).zfill(2)}"
        
        yoy_dt = date(dt_first.year - 1, dt_first.month, 1)
        yoy_mes = f"{yoy_dt.year}-{str(yoy_dt.month).zfill(2)}"
        
        target_date_str = f"{dt_first.year}-{str(dt_first.month).zfill(2)}-01"

        response_data = {
            "periodo": mes,
            "periodo_previo": prev_mes,
            "periodo_yoy": yoy_mes,
            "totales": {
                "ingresos": 0, "ingresos_prev": 0, "ingresos_yoy": 0,
                "egresos": 0, "egresos_prev": 0, "egresos_yoy": 0,
                "stock": 0, "stock_prev": 0, "stock_yoy": 0,
                "subsanaciones": 0, "subsanaciones_prev": 0, "subsanaciones_yoy": 0,
                "meta": 0, "cumplido": False
            },
            "gerencias": {}
        }

        with engine.connect() as conn:
            for g, config in TRAMITES_CONFIG.items():
                g_clean = g.lower()
                trata_codes = list(config.keys())
                tratas_oficiales = [t for t in trata_codes if t != 'INTERVENCIONES']
                interv_egr_table = f"mv_{g_clean}_interv_egresos_eventos" if g_clean != 'contable' else "mv_contable_intervenciones_egresadas"

                metas_plan = {}
                if mes >= '2026-05':
                    try:
                        trans = conn.begin_nested()
                        meta_res = conn.execute(text(f"SELECT TRIM(trata) as trata, COALESCE(egresos_totales_plan, 0) FROM mv_plan_metas_{g_clean} WHERE mes_calendario = :target"), {"target": target_date_str}).fetchall()
                        for r in meta_res:
                            metas_plan[r[0].upper()] = float(r[1])
                        trans.commit()
                    except Exception:
                        trans.rollback()

                fallbacks = calculate_all_trata_expected_egresos_batch(conn, g_clean, trata_codes + ['INTERVENCIONES'])
                for k, v in fallbacks.items():
                    if k not in metas_plan or metas_plan[k] == 0:
                        metas_plan[k] = float(v)

                ingresos = {}
                ingresos_prev = {}
                ingresos_yoy = {}
                try:
                    ing_res = conn.execute(text(f"""
                        SELECT 
                            CASE WHEN TRIM(trata) = ANY(:tratas_oficiales) THEN TRIM(trata) ELSE 'INTERVENCIONES' END as trata, 
                            to_char(fecha_ingreso, 'YYYY-MM') as mes_lbl, 
                            COUNT(*) 
                        FROM mv_{g_clean}_ingresos_eventos 
                        WHERE to_char(fecha_ingreso, 'YYYY-MM') IN (:m, :pm, :yoy) 
                        GROUP BY 1, 2
                    """), {"m": mes, "pm": prev_mes, "yoy": yoy_mes, "tratas_oficiales": tratas_oficiales}).fetchall()
                    for r in ing_res:
                        t_code = r[0].upper()
                        if r[1] == mes:
                            ingresos[t_code] = r[2]
                        elif r[1] == prev_mes:
                            ingresos_prev[t_code] = r[2]
                        elif r[1] == yoy_mes:
                            ingresos_yoy[t_code] = r[2]
                except Exception:
                    pass
 
                egr_ef = {}
                egr_ef_prev = {}
                egr_ef_yoy = {}
                try:
                    e_res = conn.execute(text(f"SELECT TRIM(trata) as trata, to_char(fecha_egreso, 'YYYY-MM') as mes_lbl, COUNT(*) FROM mv_{g_clean}_gedos_egreso WHERE to_char(fecha_egreso, 'YYYY-MM') IN (:m, :pm, :yoy) GROUP BY 1, 2"), {"m": mes, "pm": prev_mes, "yoy": yoy_mes}).fetchall()
                    for r in e_res:
                        t_code = r[0].upper()
                        if r[1] == mes:
                            egr_ef[t_code] = r[2]
                        elif r[1] == prev_mes:
                            egr_ef_prev[t_code] = r[2]
                        elif r[1] == yoy_mes:
                            egr_ef_yoy[t_code] = r[2]
                            
                    i_res = conn.execute(text(f"SELECT to_char(fecha_egreso, 'YYYY-MM') as mes_lbl, COUNT(*) FROM {interv_egr_table} WHERE to_char(fecha_egreso, 'YYYY-MM') IN (:m, :pm, :yoy) GROUP BY 1"), {"m": mes, "pm": prev_mes, "yoy": yoy_mes}).fetchall()
                    for r in i_res:
                        if r[0] == mes:
                            egr_ef['INTERVENCIONES'] = r[1]
                        elif r[0] == prev_mes:
                            egr_ef_prev['INTERVENCIONES'] = r[1]
                        elif r[0] == yoy_mes:
                            egr_ef_yoy['INTERVENCIONES'] = r[1]
                except Exception:
                    pass
 
                egr_ne = {}
                egr_ne_prev = {}
                egr_ne_yoy = {}
                try:
                    ne_res = conn.execute(text(f"""
                        SELECT 
                            CASE WHEN TRIM(trata) = ANY(:tratas_oficiales) THEN TRIM(trata) ELSE 'INTERVENCIONES' END as trata, 
                            to_char(fecha_ultimo_movimiento, 'YYYY-MM') as mes_lbl, 
                            COUNT(*) 
                        FROM mv_{g_clean}_egresos_no_efectivos 
                        WHERE to_char(fecha_ultimo_movimiento, 'YYYY-MM') IN (:m, :pm, :yoy) 
                        GROUP BY 1, 2
                    """), {"m": mes, "pm": prev_mes, "yoy": yoy_mes, "tratas_oficiales": tratas_oficiales}).fetchall()
                    for r in ne_res:
                        t_code = r[0].upper()
                        if r[1] == mes:
                            egr_ne[t_code] = r[2]
                        elif r[1] == prev_mes:
                            egr_ne_prev[t_code] = r[2]
                        elif r[1] == yoy_mes:
                            egr_ne_yoy[t_code] = r[2]
                except Exception:
                    pass
 
                stock = {}
                stock_prev = {}
                stock_yoy = {}
                subs = {}
                subs_prev = {}
                subs_yoy = {}
                try:
                    st_res = conn.execute(text(f"""
                        SELECT 
                            CASE WHEN TRIM(trata) = ANY(:tratas_oficiales) THEN TRIM(trata) ELSE 'INTERVENCIONES' END as trata, 
                            categoria, 
                            mes_label, 
                            SUM(cant_expedientes) 
                        FROM mv_{g_clean}_stock_historico 
                        WHERE mes_label IN (:m, :pm, :yoy)
                        GROUP BY 1, 2, 3
                    """), {"m": mes, "pm": prev_mes, "yoy": yoy_mes, "tratas_oficiales": tratas_oficiales}).fetchall()
                    for r in st_res:
                        t_code = r[0].upper()
                        cat = r[1].upper()
                        is_target = (r[2] == mes)
                        is_prev = (r[2] == prev_mes)
                        is_yoy = (r[2] == yoy_mes)
                        
                        val_num = int(r[3] or 0)
                        if cat == 'STOCK_PROPIO':
                            if is_target: stock[t_code] = val_num
                            elif is_prev: stock_prev[t_code] = val_num
                            elif is_yoy: stock_yoy[t_code] = val_num
                        elif cat == 'SUBSANACION':
                            if is_target: subs[t_code] = val_num
                            elif is_prev: subs_prev[t_code] = val_num
                            elif is_yoy: subs_yoy[t_code] = val_num
                except Exception:
                    pass

                g_detalles = []
                g_tot_ing = 0; g_tot_ing_p = 0; g_tot_ing_y = 0
                g_tot_egr = 0; g_tot_egr_p = 0; g_tot_egr_y = 0
                g_tot_st = 0; g_tot_st_p = 0; g_tot_st_y = 0
                g_tot_sb = 0; g_tot_sb_p = 0; g_tot_sb_y = 0
                g_tot_meta = 0

                interv_map = {
                    "catastro": ("INTERVENCIONES_CATASTRO", "Intervenciones de Catastro"),
                    "regularizacion": ("INTERVENCIONES_CONFORME", "Intervenciones de Conforme"),
                    "aph": ("INTERVENCIONES_APH", "Intervenciones de APH"),
                    "usos": ("INTERVENCIONES_USOS", "Intervenciones de Usos"),
                    "morfologia": ("INTERVENCIONES_MORFOLOGIA", "Intervenciones de Morfologia")
                }

                for t_id in trata_codes:
                    t_upper = t_id.upper()
                    
                    t_ing = ingresos.get(t_upper, 0)
                    t_ing_p = ingresos_prev.get(t_upper, 0)
                    t_ing_y = ingresos_yoy.get(t_upper, 0)
                    
                    t_egr = egr_ef.get(t_upper, 0) + egr_ne.get(t_upper, 0)
                    t_egr_p = egr_ef_prev.get(t_upper, 0) + egr_ne_prev.get(t_upper, 0)
                    t_egr_y = egr_ef_yoy.get(t_upper, 0) + egr_ne_yoy.get(t_upper, 0)

                    t_out_code = t_id
                    t_out_desc = config[t_id]["nombre"] if t_id != 'INTERVENCIONES' else "Intervenciones Externas del Sector"

                    if t_upper == 'INTERVENCIONES':
                        if g_clean in interv_map:
                            t_out_code, t_out_desc = interv_map[g_clean]
                        else:
                            t_ing = 0
                            t_ing_p = 0
                            t_ing_y = 0
                            t_egr = 0
                            t_egr_p = 0
                            t_egr_y = 0
                        
                    t_st = stock.get(t_upper, 0)
                    t_st_p = stock_prev.get(t_upper, 0)
                    t_st_y = stock_yoy.get(t_upper, 0)
                    
                    t_sb = subs.get(t_upper, 0)
                    t_sb_p = subs_prev.get(t_upper, 0)
                    t_sb_y = subs_yoy.get(t_upper, 0)
                    
                    t_meta = metas_plan.get(t_out_code, metas_plan.get(t_upper, 0))

                    g_tot_ing += t_ing
                    g_tot_ing_p += t_ing_p
                    g_tot_ing_y += t_ing_y
                    
                    g_tot_egr += t_egr
                    g_tot_egr_p += t_egr_p
                    g_tot_egr_y += t_egr_y
                    
                    g_tot_st += t_st
                    g_tot_st_p += t_st_p
                    g_tot_st_y += t_st_y
                    
                    g_tot_sb += t_sb
                    g_tot_sb_p += t_sb_p
                    g_tot_sb_y += t_sb_y
                    
                    g_tot_meta += t_meta

                    g_detalles.append({
                        "trata": t_out_code,
                        "descripcion_trata": t_out_desc,
                        "ingresos": t_ing,
                        "ingresos_prev": t_ing_p,
                        "ingresos_yoy": t_ing_y,
                        "egresos": t_egr,
                        "egresos_prev": t_egr_p,
                        "egresos_yoy": t_egr_y,
                        "meta": t_meta,
                        "cumplio_meta": (t_egr >= t_meta) if t_meta > 0 else True,
                        "stock": t_st,
                        "stock_prev": t_st_p,
                        "stock_yoy": t_st_y,
                        "subsanaciones": t_sb,
                        "subsanaciones_prev": t_sb_p,
                        "subsanaciones_yoy": t_sb_y
                    })

                response_data["gerencias"][g_clean] = {
                    "totales": {
                        "ingresos": g_tot_ing, "ingresos_prev": g_tot_ing_p, "ingresos_yoy": g_tot_ing_y,
                        "egresos": g_tot_egr, "egresos_prev": g_tot_egr_p, "egresos_yoy": g_tot_egr_y,
                        "stock": g_tot_st, "stock_prev": g_tot_st_p, "stock_yoy": g_tot_st_y,
                        "subsanaciones": g_tot_sb, "subsanaciones_prev": g_tot_sb_p, "subsanaciones_yoy": g_tot_sb_y,
                        "meta": g_tot_meta,
                        "cumplido": (g_tot_egr >= g_tot_meta) if g_tot_meta > 0 else True
                    },
                    "detalles": g_detalles
                }

                response_data["totales"]["ingresos"] += g_tot_ing
                response_data["totales"]["ingresos_prev"] += g_tot_ing_p
                response_data["totales"]["ingresos_yoy"] += g_tot_ing_y
                
                response_data["totales"]["egresos"] += g_tot_egr
                response_data["totales"]["egresos_prev"] += g_tot_egr_p
                response_data["totales"]["egresos_yoy"] += g_tot_egr_y
                
                response_data["totales"]["stock"] += g_tot_st
                response_data["totales"]["stock_prev"] += g_tot_st_p
                response_data["totales"]["stock_yoy"] += g_tot_st_y
                
                response_data["totales"]["subsanaciones"] += g_tot_sb
                response_data["totales"]["subsanaciones_prev"] += g_tot_sb_p
                response_data["totales"]["subsanaciones_yoy"] += g_tot_sb_y
                
                response_data["totales"]["meta"] += g_tot_meta

            response_data["totales"]["cumplido"] = (response_data["totales"]["egresos"] >= response_data["totales"]["meta"]) if response_data["totales"]["meta"] > 0 else True

        set_cache(_ck, response_data)
        return response_data
    except Exception as e:
        logger.error(f"Error en cierre_mes: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/sla")
async def get_sla_report(gerencia: Optional[str] = 'ALL', current_user: User = Depends(get_current_user)):
    _ck = f"sla_resumen_{gerencia or 'ALL'}"
    hit, data = cached_response(_ck, ttl_seconds=120)
    if hit:
        return data
    try:
        with engine.connect() as conn:
            g_clean = (gerencia or 'ALL').lower()
            if g_clean == 'conforme':
                g_clean = 'regularizacion'

            where_clause = "" if g_clean == 'all' else "WHERE gerencia = :g"
            params = {} if g_clean == 'all' else {"g": g_clean}

            sql = f"""
                SELECT 
                    gerencia,
                    trata,
                    descripcion_trata,
                    dias_propio_sector,
                    dias_subsanacion,
                    dias_intervenciones,
                    dias_totales,
                    total_resueltos_ultimo_mes,
                    dias_propio_sector_este_ano,
                    dias_subsanacion_este_ano,
                    dias_intervenciones_este_ano,
                    dias_totales_este_ano,
                    dias_mediana_ingresados_este_ano,
                    total_resueltos_este_ano,
                    ultimo_mes_cerrado
                FROM planificacion_tiempos_tramitacion_resumen
                {where_clause}
                ORDER BY gerencia ASC, trata ASC
            """
            result = conn.execute(text(sql), params).mappings().fetchall()

            records = []
            for row in result:
                g_code = row["gerencia"]
                t_code = row["trata"]
                g_cfg = TRAMITES_CONFIG.get(g_code, {})
                t_cfg = g_cfg.get(t_code, {})

                desc_trata = row["descripcion_trata"] or t_cfg.get("nombre") or t_code

                records.append({
                    "gerencia": g_code,
                    "trata": t_code,
                    "COD TRATA": t_code,
                    "descripcion_trata": desc_trata,
                    "DETALLE TRATA": desc_trata,
                    "acronimos": t_cfg.get("acronimos", ""),
                    # Último mes completo cerrado
                    "dias_propio_sector": float(row["dias_propio_sector"] or 0.0),
                    "dias_subsanacion": float(row["dias_subsanacion"] or 0.0),
                    "dias_intervenciones": float(row["dias_intervenciones"] or 0.0),
                    "dias_totales": float(row["dias_totales"] or 0.0),
                    "total_resueltos": int(row["total_resueltos_ultimo_mes"] or 0),
                    "total_resueltos_ultimo_mes": int(row["total_resueltos_ultimo_mes"] or 0),
                    # Ingresados en el año en curso
                    "dias_propio_sector_este_ano": float(row["dias_propio_sector_este_ano"] or 0.0),
                    "dias_subsanacion_este_ano": float(row["dias_subsanacion_este_ano"] or 0.0),
                    "dias_intervenciones_este_ano": float(row["dias_intervenciones_este_ano"] or 0.0),
                    "dias_totales_este_ano": float(row["dias_totales_este_ano"] or 0.0),
                    "total_resueltos_este_ano": int(row["total_resueltos_este_ano"] or 0),
                    "dias_mediana_ingresados_este_ano": float(row["dias_mediana_ingresados_este_ano"] or 0.0),
                    "ultimo_mes_cerrado": row["ultimo_mes_cerrado"] or ""
                })

            set_cache(_ck, records)
            return records
    except Exception as e:
        logger.error(f"Error en reporte/sla: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/api/reporte/sla/expedientes")
async def get_sla_expedientes(
    gerencia: str,
    trata: str,
    current_user: User = Depends(get_current_user)
):
    gerencia_clean = gerencia.lower()
    if gerencia_clean == 'conforme':
        gerencia_clean = 'regularizacion'
        
    try:
        with engine.connect() as conn:
            # 1. Obtener el último mes completo cerrado registrado para esta gerencia/trata
            res_meta = conn.execute(text("""
                SELECT ultimo_mes_cerrado
                FROM planificacion_tiempos_tramitacion_resumen
                WHERE gerencia = :g AND trata = :t
                LIMIT 1
            """), {"g": gerencia_clean, "t": trata}).fetchone()

            ultimo_mes = res_meta[0] if (res_meta and res_meta[0]) else None
            
            if not ultimo_mes:
                today = date.today()
                prev_y = today.year if today.month > 1 else today.year - 1
                prev_m = today.month - 1 if today.month > 1 else 12
                ultimo_mes = f"{prev_y}-{str(prev_m).zfill(2)}"

            # 2. Intentar primero consultar la vista rápida mvw_egresos_resueltos_metricas
            try:
                sql_mvw = """
                    SELECT expediente, trata, descripcion_trata,
                           fecha_caratulacion, fecha_egreso,
                           dias_area, dias_subsanacion, dias_intervenciones, dias_totales
                    FROM mvw_egresos_resueltos_metricas
                    WHERE gerencia = :g AND trata = :t AND mes_egreso_label = :mes
                    ORDER BY fecha_egreso DESC
                """
                res_mvw = conn.execute(text(sql_mvw), {"g": gerencia_clean, "t": trata, "mes": ultimo_mes}).mappings().fetchall()
                if res_mvw:
                    mapped_rows = []
                    for r in res_mvw:
                        mapped_rows.append({
                            "gerencia": gerencia_clean.upper(),
                            "expediente": r["expediente"],
                            "trata": r["trata"],
                            "descripcion_trata": r["descripcion_trata"] or r["trata"],
                            "fecha_caratula": str(r["fecha_caratulacion"]) if r["fecha_caratulacion"] else "",
                            "fecha_egreso": str(r["fecha_egreso"]) if r["fecha_egreso"] else "",
                            "mes_analizado": ultimo_mes,
                            "dias_gerencia": math.ceil(float(r["dias_area"] or 0)),
                            "dias_subsanacion": math.ceil(float(r["dias_subsanacion"] or 0)),
                            "dias_intervenciones": math.ceil(float(r["dias_intervenciones"] or 0)),
                            "dias_totales": math.ceil(float(r["dias_totales"] or 0))
                        })
                    return mapped_rows
            except Exception:
                pass

            # 3. Fallback en tiempo real calculando pases, tramos y subsanaciones TAD para el último mes
            sql = f"""
                WITH cfg AS (
                    SELECT analistas_oficiales, buzones_ingreso
                    FROM cfg_gestion_metas
                    WHERE gerencia = '{gerencia_clean}' AND trata_reporte = 'INTERVENCIONES'
                    LIMIT 1
                ),
                expedientes_egreso AS (
                    SELECT 
                        ee.id_expediente,
                        ee.expediente,
                        ee.trata,
                        to_char(ee.fecha_egreso, 'YYYY-MM') as mes_label,
                        ee.fecha_primer_ingreso_gerencia,
                        ee.fecha_egreso,
                        ee.caratula,
                        (EXTRACT(epoch FROM (ee.fecha_egreso - ee.fecha_primer_ingreso_gerencia)) / 86400.0) AS duracion_total
                    FROM mv_{gerencia_clean}_egresos_efectivos ee
                    WHERE ee.trata = :trata
                      AND to_char(ee.fecha_egreso, 'YYYY-MM') = :mes
                ),
                pases_cronologicos AS (
                    SELECT 
                        e.id_expediente,
                        e.trata,
                        e.mes_label,
                        p.fecha AS fecha_inicio_tramo,
                        CASE
                            WHEN ((p.destinatario = ANY (cfg.analistas_oficiales)) OR (p.destinatario = ANY (cfg.buzones_ingreso))) THEN 'ADENTRO'
                            ELSE 'AFUERA'
                        END AS ubicacion_destino,
                        COALESCE(LEAD(p.fecha) OVER (PARTITION BY e.id_expediente ORDER BY p.fecha), e.fecha_egreso) AS fecha_fin_tramo
                    FROM expedientes_egreso e
                    CROSS JOIN cfg
                    JOIN mvw_ee_pases_secgdu p ON p.id_expediente = e.id_expediente
                    WHERE p.fecha >= e.fecha_primer_ingreso_gerencia AND p.fecha <= e.fecha_egreso
                ),
                tramos_resumidos AS (
                    SELECT 
                        pc.id_expediente,
                        SUM(CASE WHEN pc.ubicacion_destino = 'AFUERA' THEN (EXTRACT(epoch FROM (pc.fecha_fin_tramo - pc.fecha_inicio_tramo)) / 86400.0) ELSE 0.0 END) AS dias_en_otras_areas,
                        SUM(CASE WHEN pc.ubicacion_destino = 'ADENTRO' THEN (EXTRACT(epoch FROM (pc.fecha_fin_tramo - pc.fecha_inicio_tramo)) / 86400.0) ELSE 0.0 END) AS dias_adentro_bruto
                    FROM pases_cronologicos pc
                    GROUP BY pc.id_expediente
                ),
                sol_sub AS (
                    SELECT 
                        id_expediente, 
                        fecha_alta as fecha_solicitud,
                        LEAD(fecha_alta) OVER (PARTITION BY id_expediente ORDER BY fecha_alta ASC) as next_solicitud
                    FROM mvw_ee_actividades_secgdu
                    WHERE nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                ),
                ciclos_sub AS (
                    SELECT 
                        s.id_expediente,
                        s.fecha_solicitud,
                        COALESCE(
                            (SELECT MIN(r.fecha_alta) 
                             FROM mvw_ee_actividades_secgdu r 
                             WHERE r.id_expediente = s.id_expediente 
                               AND r.nombre_tipo_actividad = 'SUBSANACION'
                               AND r.fecha_alta >= s.fecha_solicitud
                               AND (s.next_solicitud IS NULL OR r.fecha_alta <= s.next_solicitud)
                            ),
                            s.next_solicitud,
                            e.fecha_egreso
                        ) as fecha_fin_sub
                    FROM sol_sub s
                    JOIN expedientes_egreso e ON e.id_expediente = s.id_expediente
                    WHERE s.fecha_solicitud >= e.fecha_primer_ingreso_gerencia AND s.fecha_solicitud <= e.fecha_egreso
                ),
                subsanaciones_globales AS (
                    SELECT 
                        cs.id_expediente,
                        SUM(GREATEST(0, (EXTRACT(epoch FROM (cs.fecha_fin_sub - cs.fecha_solicitud)) / 86400.0))) AS duracion_subsanaciones
                    FROM ciclos_sub cs
                    GROUP BY cs.id_expediente
                ),
                pases_internos AS (
                    SELECT 
                        pc.id_expediente,
                        SUM(GREATEST(0, (EXTRACT(epoch FROM (LEAST(cs.fecha_fin_sub, pc.fecha_fin_tramo) - GREATEST(cs.fecha_solicitud, pc.fecha_inicio_tramo))) / 86400.0))) AS duracion_subsanaciones_adentro
                    FROM pases_cronologicos pc
                    JOIN ciclos_sub cs ON cs.id_expediente = pc.id_expediente
                    WHERE pc.ubicacion_destino = 'ADENTRO'
                      AND cs.fecha_solicitud < pc.fecha_fin_tramo AND cs.fecha_fin_sub > pc.fecha_inicio_tramo
                    GROUP BY pc.id_expediente
                )
                SELECT 
                    e.expediente,
                    e.trata,
                    COALESCE(
                        (SELECT descripcion_trata FROM cfg_gestion_metas WHERE trata_reporte = e.trata AND gerencia = '{gerencia_clean}' LIMIT 1),
                        e.trata
                    ) AS descripcion_trata,
                    to_char(e.caratula, 'YYYY-MM-DD HH24:MI:SS') AS fecha_caratula,
                    to_char(e.fecha_egreso, 'YYYY-MM-DD HH24:MI:SS') AS fecha_egreso,
                    GREATEST(0, (COALESCE(t.dias_adentro_bruto, e.duracion_total) - COALESCE(sa.duracion_subsanaciones_adentro, 0.0))) AS dias_gerencia,
                    COALESCE(s.duracion_subsanaciones, 0.0) AS dias_subsanacion,
                    COALESCE(t.dias_en_otras_areas, 0.0) AS dias_intervenciones,
                    (GREATEST(0, (COALESCE(t.dias_adentro_bruto, e.duracion_total) - COALESCE(sa.duracion_subsanaciones_adentro, 0.0))) + COALESCE(s.duracion_subsanaciones, 0.0) + COALESCE(t.dias_en_otras_areas, 0.0)) AS dias_totales
                FROM expedientes_egreso e
                LEFT JOIN tramos_resumidos t ON t.id_expediente = e.id_expediente
                LEFT JOIN subsanaciones_globales s ON s.id_expediente = e.id_expediente
                LEFT JOIN pases_internos sa ON sa.id_expediente = e.id_expediente
                ORDER BY e.fecha_egreso DESC
            """
            result = conn.execute(text(sql), {"trata": trata, "mes": ultimo_mes})
            rows = [dict(row._mapping) for row in result.fetchall()]
            
            mapped_rows = []
            for r in rows:
                mapped_rows.append({
                    "gerencia": gerencia_clean.upper(),
                    "expediente": r["expediente"],
                    "trata": r["trata"],
                    "descripcion_trata": r["descripcion_trata"],
                    "fecha_caratula": r["fecha_caratula"] or "",
                    "fecha_egreso": r["fecha_egreso"] or "",
                    "mes_analizado": ultimo_mes,
                    "dias_gerencia": math.ceil(float(r["dias_gerencia"] or 0)),
                    "dias_subsanacion": math.ceil(float(r["dias_subsanacion"] or 0)),
                    "dias_intervenciones": math.ceil(float(r["dias_intervenciones"] or 0)),
                    "dias_totales": math.ceil(float(r["dias_totales"] or 0))
                })
                
            return mapped_rows
    except Exception as e:
        logger.error(f"Error en reporte/sla/expedientes: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ──────────────────────────────────────────────────────────────
# UNIVERSO DE TRATAS
# ──────────────────────────────────────────────────────────────

@router.get("/api/reporte/universo-tratas")
async def get_universo_tratas(current_user: User = Depends(get_current_user)):
    """
    Retorna el universo completo de tratas del tablero SGDU con métricas:
    - cant_expedientes: total de expedientes por trata
    - cant_en_stock: expedientes cuyo estado NO es archivo ni guarda temporal
    - cant_archivo: expedientes en estado de ARCHIVO
    - cant_guarda_temporal: expedientes en estado de GUARDA TEMPORAL
    - alta_en_tablero: si la trata está configurada en cfg_gestion_metas
    - egresados: suma histórica de egresados efectivos para esa trata (solo si está dada de alta)
    """
    try:
        with engine.connect() as conn:
            # 1. Leer el universo base desde la vista materializada mvw_universo_tratas
            #    Si no existe, calcular en tiempo real desde mvw_expedientes_tratas_secgdu
            try:
                base_sql = text("""
                    SELECT
                        trata,
                        descripcion_trata,
                        cant_expedientes,
                        cant_en_stock,
                        cant_archivo,
                        cant_guarda_temporal,
                        alta_en_tablero
                    FROM mvw_universo_tratas
                    ORDER BY trata
                """)
                rows = conn.execute(base_sql).fetchall()
            except Exception:
                # Fallback: calcular desde la vista fuente si mvw_universo_tratas no existe
                logger.warning("mvw_universo_tratas no existe, calculando desde fuente...")
                base_sql = text("""
                    WITH base AS (
                        SELECT
                            TRIM(e.trata) AS trata,
                            MAX(e.descripcion_trata) AS descripcion_trata,
                            COUNT(DISTINCT e.id_expediente) AS cant_expedientes,
                            COUNT(DISTINCT CASE
                                WHEN UPPER(e.estado) NOT LIKE '%ARCHIVO%'
                                 AND UPPER(e.estado) NOT LIKE '%GUARDA%'
                                THEN e.id_expediente END) AS cant_en_stock,
                            COUNT(DISTINCT CASE
                                WHEN UPPER(e.estado) LIKE '%ARCHIVO%'
                                THEN e.id_expediente END) AS cant_archivo,
                            COUNT(DISTINCT CASE
                                WHEN UPPER(e.estado) LIKE '%GUARDA%'
                                THEN e.id_expediente END) AS cant_guarda_temporal
                        FROM mvw_expedientes_tratas_secgdu e
                        WHERE e.trata IS NOT NULL AND TRIM(e.trata) != ''
                        GROUP BY TRIM(e.trata)
                    )
                    SELECT
                        b.trata,
                        b.descripcion_trata,
                        b.cant_expedientes,
                        b.cant_en_stock,
                        b.cant_archivo,
                        b.cant_guarda_temporal,
                        EXISTS(
                            SELECT 1 FROM cfg_gestion_metas cfg
                            WHERE TRIM(UPPER(cfg.trata_reporte)) = b.trata
                               OR b.trata = ANY(
                                    SELECT TRIM(UPPER(t)) FROM unnest(cfg.tratas_incluidas) t
                               )
                        ) AS alta_en_tablero
                    FROM base b
                    ORDER BY b.trata
                """)
                rows = conn.execute(base_sql).fetchall()


            # 2. Obtener la configuración de gerencias para calcular egresados
            #    Solo para tratas que están "dadas de alta" en cfg_gestion_metas
            cfg_sql = text("""
                SELECT
                    TRIM(UPPER(trata_reporte)) AS trata_reporte,
                    COALESCE(
                        ARRAY(SELECT TRIM(UPPER(t)) FROM unnest(tratas_incluidas) t),
                        ARRAY[]::text[]
                    ) AS tratas_incluidas,
                    TRIM(LOWER(gerencia)) AS gerencia,
                    TRIM(LOWER(direccion)) AS direccion
                FROM cfg_gestion_metas
                ORDER BY gerencia, trata_reporte
            """)
            cfg_rows = conn.execute(cfg_sql).fetchall()

            # Mapear trata → gerencias configuradas
            trata_to_gerencias: dict = {}
            for cfg in cfg_rows:
                trata_rep = cfg[0] or ""
                tratas_inc = cfg[1] or []
                gerencia = cfg[2] or ""
                direccion = cfg[3] or "dgroc"

                # trata_reporte es la trata principal de la configuración
                if trata_rep:
                    if trata_rep not in trata_to_gerencias:
                        trata_to_gerencias[trata_rep] = []
                    trata_to_gerencias[trata_rep].append({
                        "gerencia": gerencia,
                        "direccion": direccion,
                        "type": "trata_reporte"
                    })

                # tratas_incluidas son tratas "hijas" que pertenecen a esta configuración
                for inc in tratas_inc:
                    inc_clean = inc.strip().upper()
                    if inc_clean and inc_clean != trata_rep:
                        if inc_clean not in trata_to_gerencias:
                            trata_to_gerencias[inc_clean] = []
                        trata_to_gerencias[inc_clean].append({
                            "gerencia": gerencia,
                            "direccion": direccion,
                            "type": "incluida"
                        })

            # 3. Calcular stock, subsanaciones y egresados usando el mismo approach que landing.py
            #    Iteramos TRAMITES_CONFIG (mismas gerencias, mismas tratas_oficiales) para
            #    garantizar que los totales coincidan exactamente con el landing.
            from config import TRAMITES_CONFIG

            egresados_por_trata: dict = {}
            subsanaciones_por_trata: dict = {}
            stock_tablero_por_trata: dict = {}
            # stock y subs globales de la gerencia (para el KPI total del landing)
            _stock_global = 0
            _subs_global  = 0

            for g, g_cfg in TRAMITES_CONFIG.items():
                g_clean = g.lower()
                tratas_oficiales = [t for t in g_cfg.keys() if t != 'INTERVENCIONES']
                if not tratas_oficiales:
                    continue

                # Egresos efectivos (por trata, para la columna Egresados)
                try:
                    egr_rows = conn.execute(text(f"""
                        SELECT TRIM(UPPER(trata)) as trata, COUNT(*) as total
                        FROM mv_{g_clean}_gedos_egreso
                        WHERE TRIM(UPPER(trata)) = ANY(:tratas)
                        GROUP BY TRIM(UPPER(trata))
                    """), {"tratas": [t.upper() for t in tratas_oficiales]}).fetchall()
                    for row in egr_rows:
                        t = (row[0] or "").strip().upper()
                        egresados_por_trata[t] = egresados_por_trata.get(t, 0) + int(row[1] or 0)
                except Exception as e:
                    logger.warning(f"Error leyendo egresos de {g_clean}: {e}")

                # Stock propio por trata (igual que landing: WHERE trata = ANY(:tratas))
                try:
                    stock_rows = conn.execute(text(f"""
                        SELECT TRIM(UPPER(trata)) as trata, COUNT(*) as total
                        FROM mv_{g_clean}_stock_propio
                        WHERE TRIM(UPPER(trata)) = ANY(:tratas)
                        GROUP BY TRIM(UPPER(trata))
                    """), {"tratas": [t.upper() for t in tratas_oficiales]}).fetchall()
                    for row in stock_rows:
                        t = (row[0] or "").strip().upper()
                        cnt = int(row[1] or 0)
                        stock_tablero_por_trata[t] = stock_tablero_por_trata.get(t, 0) + cnt
                        _stock_global += cnt
                except Exception as e:
                    logger.warning(f"Error leyendo stock_propio de {g_clean}: {e}")

                # Intervenciones en stock (igual que landing: sin filtro de trata)
                try:
                    r_int = int(conn.execute(text(f"SELECT COUNT(*) FROM mv_{g_clean}_intervenciones_stock")).scalar() or 0)
                    # Las intervenciones se acumulan en el primer trata_reporte de esta gerencia
                    primer_trata = next(iter([t for t in tratas_oficiales]), None)
                    if primer_trata:
                        t_key = primer_trata.strip().upper()
                        stock_tablero_por_trata[t_key] = stock_tablero_por_trata.get(t_key, 0) + r_int
                        _stock_global += r_int
                except Exception as e:
                    logger.warning(f"Error leyendo intervenciones_stock de {g_clean}: {e}")

                # Subsanaciones por trata
                try:
                    subs_rows = conn.execute(text(f"""
                        SELECT TRIM(UPPER(trata)) as trata, COUNT(*) as total
                        FROM mv_{g_clean}_subsanaciones
                        WHERE TRIM(UPPER(trata)) = ANY(:tratas)
                        GROUP BY TRIM(UPPER(trata))
                    """), {"tratas": [t.upper() for t in tratas_oficiales]}).fetchall()
                    for row in subs_rows:
                        t = (row[0] or "").strip().upper()
                        cnt = int(row[1] or 0)
                        subsanaciones_por_trata[t] = subsanaciones_por_trata.get(t, 0) + cnt
                        _subs_global += cnt
                except Exception as e:
                    logger.warning(f"Error leyendo subsanaciones de {g_clean}: {e}")

                # Intervenciones en subsanación
                try:
                    r_int = int(conn.execute(text(f"SELECT COUNT(*) FROM mv_{g_clean}_intervenciones_subs")).scalar() or 0)
                    primer_trata = next(iter([t for t in tratas_oficiales]), None)
                    if primer_trata:
                        t_key = primer_trata.strip().upper()
                        subsanaciones_por_trata[t_key] = subsanaciones_por_trata.get(t_key, 0) + r_int
                        _subs_global += r_int
                except Exception as e:
                    logger.warning(f"Error leyendo intervenciones_subs de {g_clean}: {e}")


            # 4. Ensamblar respuesta final
            resultado = []
            for row in rows:
                r = row._mapping
                trata = (r["trata"] or "").strip().upper()
                alta = bool(r["alta_en_tablero"])
                en_tablero = alta and trata in trata_to_gerencias

                # cant_expedientes siempre desde SADE (fuente de verdad del universo)
                cant_exp  = int(r["cant_expedientes"] or 0)
                cant_arch = int(r["cant_archivo"] or 0)
                cant_grd  = int(r["cant_guarda_temporal"] or 0)

                # Egresados históricos (solo para tratas en tablero)
                egresados = None
                if en_tablero:
                    egresados = egresados_por_trata.get(trata, 0)

                if en_tablero:
                    # Tratas EN TABLERO: stock y subs desde vistas de gerencia
                    cant_stock = stock_tablero_por_trata.get(trata, 0)
                    cant_subs  = subsanaciones_por_trata.get(trata, 0)
                else:
                    # Tratas FUERA DE TABLERO: todo desde SADE
                    cant_stock = int(r["cant_en_stock"] or 0)
                    cant_subs  = None

                resultado.append({
                    "trata": trata,
                    "descripcion_trata": r["descripcion_trata"] or "",
                    "alta_en_tablero": alta,
                    "cant_expedientes": cant_exp,
                    "egresados": egresados,
                    "cant_en_stock": cant_stock,
                    "cant_archivo": cant_arch,
                    "cant_guarda_temporal": cant_grd,
                    "cant_subsanacion_abierta": cant_subs,
                })

            return resultado

    except Exception as e:
        logger.error(f"Error en universo-tratas: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reporte/universo-tratas/detalle")
async def get_universo_trata_detalle(
    trata: str = Query(..., description="Código de la trata a consultar"),
    current_user: User = Depends(get_current_user)
):
    """
    Retorna el desglose de buzones y usuarios que poseen expedientes de la trata especificada,
    indicando cuántos expedientes tienen en Stock Propio, Subsanación Abierta (TAD), Guarda Temporal y Archivo.
    """
    try:
        trata_clean = trata.strip().upper()
        with engine.connect() as conn:
            # 1. Obtener datos descriptivos de la trata y si está en tablero
            trata_info_sql = text("""
                SELECT 
                    TRIM(e.trata) as trata,
                    MAX(e.descripcion_trata) as descripcion_trata,
                    COUNT(DISTINCT e.id_expediente) as cant_expedientes,
                    EXISTS(
                        SELECT 1 FROM cfg_gestion_metas cfg
                        WHERE TRIM(UPPER(cfg.trata_reporte)) = TRIM(UPPER(:t))
                           OR TRIM(UPPER(:t)) = ANY(
                                SELECT TRIM(UPPER(inc)) FROM unnest(cfg.tratas_incluidas) inc
                           )
                    ) AS alta_en_tablero
                FROM mvw_expedientes_tratas_secgdu e
                WHERE TRIM(UPPER(e.trata)) = :t
                GROUP BY TRIM(e.trata)
            """)
            trata_row = conn.execute(trata_info_sql, {"t": trata_clean}).fetchone()
            if not trata_row:
                return {
                    "trata": trata_clean,
                    "descripcion_trata": "",
                    "cant_expedientes": 0,
                    "alta_en_tablero": False,
                    "buzones": [],
                    "kpis": {
                        "total_buzones": 0,
                        "total_expedientes": 0,
                        "total_stock": 0,
                        "total_subsanacion": 0,
                        "total_guarda": 0,
                        "total_archivo": 0
                    }
                }

            desc_trata = trata_row[1] or ""
            cant_exp_total = int(trata_row[2] or 0)
            alta_en_tablero = bool(trata_row[3])

            # Obtener configuración de tratas, analistas oficiales y buzones de ingreso (excluyendo intervenciones)
            cfg_rows = conn.execute(text("""
                SELECT 
                    TRIM(UPPER(trata_reporte)) as trata_reporte,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(t)) FROM unnest(tratas_incluidas) t), ARRAY[]::text[]) as tratas_incluidas,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(b)) FROM unnest(buzones_ingreso) b), ARRAY[]::text[]) as buzones_ingreso,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(a)) FROM unnest(analistas_oficiales) a), ARRAY[]::text[]) as analistas_oficiales
                FROM cfg_gestion_metas
            """)).fetchall()

            tratas_en_tablero = set()
            buzones_ingreso_set = set()
            analistas_oficiales_set = set()
            for cr in cfg_rows:
                if cr[0]:
                    tratas_en_tablero.add(cr[0])
                for inc in cr[1]:
                    if inc:
                        tratas_en_tablero.add(inc)
                for bi in cr[2]:
                    if bi:
                        buzones_ingreso_set.add(bi)
                for ao in cr[3]:
                    if ao:
                        analistas_oficiales_set.add(ao)

            alta_en_tablero = trata_clean.upper() in tratas_en_tablero

            # 2. Consultar expedientes de la trata cruzando con último pase y subsanaciones abiertas
            exp_sql = text("""
                WITH base_exp AS (
                    SELECT 
                        e.id_expediente,
                        e.expediente,
                        TRIM(e.trata) as trata,
                        e.estado,
                        e.descripcion,
                        e.caratula,
                        e.fecha_creacion,
                        COALESCE(NULLIF(TRIM(up.destinatario_actual), ''), 'SIN_DESTINATARIO') AS destinatario_actual,
                        up.fecha_ultimo_pase,
                        up.usuario_remitente
                    FROM mvw_expedientes_tratas_secgdu e
                    LEFT JOIN mv_ultimo_pase up ON up.id_expediente = e.id_expediente
                    WHERE TRIM(e.trata) = :t
                ),
                subs_pendientes AS (
                    SELECT DISTINCT id_expediente, usuario_alta, fecha_alta
                    FROM mvw_ee_actividades_secgdu
                    WHERE estado = 'PENDIENTE' 
                      AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                )
                SELECT 
                    b.id_expediente,
                    b.expediente,
                    b.trata,
                    b.estado,
                    b.descripcion,
                    b.caratula,
                    b.fecha_creacion,
                    b.destinatario_actual,
                    b.fecha_ultimo_pase,
                    b.usuario_remitente,
                    (sp.id_expediente IS NOT NULL) AS tiene_subsanacion,
                    sp.fecha_alta AS fecha_subsanacion,
                    CASE 
                        WHEN UPPER(COALESCE(b.estado, '')) LIKE '%ARCHIVO%' THEN 'ARCHIVO'
                        WHEN UPPER(COALESCE(b.estado, '')) LIKE '%GUARDA%' THEN 'GUARDA_TEMPORAL'
                        WHEN sp.id_expediente IS NOT NULL THEN 'SUBSANACION'
                        ELSE 'STOCK_PROPIO'
                    END AS clasificacion
                FROM base_exp b
                LEFT JOIN subs_pendientes sp 
                       ON sp.id_expediente = b.id_expediente 
                      AND (sp.usuario_alta = b.destinatario_actual OR b.destinatario_actual LIKE 'B_%' OR b.destinatario_actual LIKE 'BS_%')
                ORDER BY b.fecha_ultimo_pase DESC NULLS LAST
            """)

            exp_rows = conn.execute(exp_sql, {"t": trata_clean}).fetchall()

            # 3. Agrupar por buzón / usuario
            # Consultar mapa de nombres desde datos_usuario
            nombres_sql = conn.execute(text("""
                SELECT 
                    UPPER(TRIM(usuario)) as u,
                    UPPER(TRIM(COALESCE(
                        NULLIF(TRIM(apellido_nombre), ''),
                        NULLIF(TRIM(CONCAT(nombre, ' ', apellido)), '')
                    ))) as nombre_apellido
                FROM datos_usuario
                WHERE usuario IS NOT NULL
            """)).fetchall()
            nombres_map = {r[0]: r[1] for r in nombres_sql if r[0] and r[1]}

            buzones_dict = {}
            kpis = {
                "total_buzones": 0,
                "total_expedientes": len(exp_rows),
                "total_stock": 0,
                "total_subsanacion": 0,
                "total_guarda": 0,
                "total_archivo": 0
            }

            for row in exp_rows:
                r = row._mapping
                dest = r["destinatario_actual"]
                clasif = r["clasificacion"]

                if dest not in buzones_dict:
                    dest_upper = dest.upper().strip()
                    es_buzon = dest_upper.startswith('B_') or dest_upper.startswith('BS_') or '/' in dest or '-' in dest or dest_upper.startswith('SECTOR_') or dest_upper.startswith('REPARTICION')
                    
                    rol_tablero = "Sin Configurar"
                    if dest_upper in analistas_oficiales_set and dest_upper in buzones_ingreso_set:
                        rol_tablero = "Analista y Buzón Ingreso"
                    elif dest_upper in analistas_oficiales_set:
                        rol_tablero = "Analista"
                    elif dest_upper in buzones_ingreso_set:
                        rol_tablero = "Buzón de Ingreso"
                    
                    nombre_ap = nombres_map.get(dest_upper) or ""
                    
                    buzones_dict[dest] = {
                        "destinatario": dest,
                        "nombre_apellido": nombre_ap,
                        "tipo": "Buzón" if es_buzon else "Usuario",
                        "rol_tablero": rol_tablero,
                        "cant_total": 0,
                        "cant_stock_propio": 0,
                        "cant_subsanacion": 0,
                        "cant_guarda": 0,
                        "cant_archivo": 0,
                        "expedientes": []
                    }

                b = buzones_dict[dest]
                b["cant_total"] += 1

                if clasif == "STOCK_PROPIO":
                    b["cant_stock_propio"] += 1
                    kpis["total_stock"] += 1
                elif clasif == "SUBSANACION":
                    b["cant_subsanacion"] += 1
                    kpis["total_subsanacion"] += 1
                elif clasif == "GUARDA_TEMPORAL":
                    b["cant_guarda"] += 1
                    kpis["total_guarda"] += 1
                elif clasif == "ARCHIVO":
                    b["cant_archivo"] += 1
                    kpis["total_archivo"] += 1

                # Agregar expediente al listado del buzón (guardando información útil para drill-down)
                f_pase = r["fecha_ultimo_pase"].strftime("%Y-%m-%d %H:%M") if r["fecha_ultimo_pase"] else None
                f_crea = r["fecha_creacion"].strftime("%Y-%m-%d") if r["fecha_creacion"] else None
                f_subs = r["fecha_subsanacion"].strftime("%Y-%m-%d %H:%M") if r["fecha_subsanacion"] else None

                b["expedientes"].append({
                    "id_expediente": r["id_expediente"],
                    "expediente": r["expediente"],
                    "estado": r["estado"] or "",
                    "clasificacion": clasif,
                    "fecha_ultimo_pase": f_pase,
                    "fecha_creacion": f_crea,
                    "fecha_subsanacion": f_subs,
                    "remitente": r["usuario_remitente"] or "",
                    "descripcion": r["descripcion"] or r["caratula"] or ""
                })

            # Convertir a lista y ordenar por cant_total descendente
            buzones_list = sorted(
                buzones_dict.values(),
                key=lambda x: (x["cant_stock_propio"] + x["cant_subsanacion"], x["cant_total"]),
                reverse=True
            )
            kpis["total_buzones"] = len(buzones_list)

            return {
                "trata": trata_clean,
                "descripcion_trata": desc_trata,
                "cant_expedientes": cant_exp_total,
                "alta_en_tablero": alta_en_tablero,
                "kpis": kpis,
                "buzones": buzones_list
            }

    except Exception as e:
        logger.error(f"Error en universo-tratas/detalle para trata '{trata}': {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reporte/universo-buzones")
async def get_universo_buzones(current_user: User = Depends(get_current_user)):
    """
    Retorna el universo completo de buzones y usuarios analistas en posesión de expedientes SGDU con métricas:
    - destinatario: nombre de usuario o buzón
    - nombre_apellido: nombre y apellido obtenido de datos_usuario SADE
    - tipo: 'Usuario' o 'Buzón'
    - rol_tablero: 'Analista' / 'Buzón de Ingreso' / 'Analista y Buzón Ingreso' / 'Sin Configurar'
    - cant_expedientes: total de expedientes en su poder
    - cant_tratas: cantidad de tratas distintas que tramita
    - cant_en_stock: expedientes en stock propio activo
    - cant_subsanacion: expedientes con solicitud de subsanación TAD pendiente
    - cant_guarda: expedientes en guarda temporal
    - cant_archivo: expedientes archivados
    """
    try:
        with engine.connect() as conn:
            # Obtener configuraciones de analistas oficiales y buzones de ingreso
            cfg_rows = conn.execute(text("""
                SELECT 
                    COALESCE(ARRAY(SELECT TRIM(UPPER(b)) FROM unnest(buzones_ingreso) b), ARRAY[]::text[]) as buzones_ingreso,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(a)) FROM unnest(analistas_oficiales) a), ARRAY[]::text[]) as analistas_oficiales
                FROM cfg_gestion_metas
            """)).fetchall()

            buzones_ingreso_set = set()
            analistas_oficiales_set = set()
            for cr in cfg_rows:
                for bi in cr[0]:
                    if bi:
                        buzones_ingreso_set.add(bi)
                for ao in cr[1]:
                    if ao:
                        analistas_oficiales_set.add(ao)

            # Consultar mapa de nombres desde datos_usuario
            nombres_sql = conn.execute(text("""
                SELECT 
                    UPPER(TRIM(usuario)) as u,
                    UPPER(TRIM(COALESCE(
                        NULLIF(TRIM(apellido_nombre), ''),
                        NULLIF(TRIM(CONCAT(nombre, ' ', apellido)), '')
                    ))) as nombre_apellido
                FROM datos_usuario
                WHERE usuario IS NOT NULL
            """)).fetchall()
            nombres_map = {r[0]: r[1] for r in nombres_sql if r[0] and r[1]}

            sql = text("""
                WITH base_exp AS (
                    SELECT 
                        e.id_expediente,
                        TRIM(e.trata) as trata,
                        e.estado,
                        COALESCE(NULLIF(TRIM(up.destinatario_actual), ''), 'SIN_DESTINATARIO') AS destinatario_actual
                    FROM mvw_expedientes_tratas_secgdu e
                    LEFT JOIN mv_ultimo_pase up ON up.id_expediente = e.id_expediente
                    WHERE e.trata IS NOT NULL AND TRIM(e.trata) != ''
                ),
                subs_pendientes AS (
                    SELECT DISTINCT id_expediente, usuario_alta
                    FROM mvw_ee_actividades_secgdu
                    WHERE estado = 'PENDIENTE' 
                      AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                )
                SELECT 
                    b.destinatario_actual,
                    COUNT(DISTINCT b.id_expediente) as cant_expedientes,
                    COUNT(DISTINCT b.trata) as cant_tratas,
                    COUNT(DISTINCT CASE 
                        WHEN UPPER(COALESCE(b.estado, '')) NOT LIKE '%ARCHIVO%' 
                         AND UPPER(COALESCE(b.estado, '')) NOT LIKE '%GUARDA%' 
                         AND sp.id_expediente IS NULL 
                        THEN b.id_expediente END) as cant_en_stock,
                    COUNT(DISTINCT CASE 
                        WHEN sp.id_expediente IS NOT NULL 
                        THEN b.id_expediente END) as cant_subsanacion,
                    COUNT(DISTINCT CASE 
                        WHEN UPPER(COALESCE(b.estado, '')) LIKE '%GUARDA%' 
                        THEN b.id_expediente END) as cant_guarda,
                    COUNT(DISTINCT CASE 
                        WHEN UPPER(COALESCE(b.estado, '')) LIKE '%ARCHIVO%' 
                        THEN b.id_expediente END) as cant_archivo
                FROM base_exp b
                LEFT JOIN subs_pendientes sp 
                       ON sp.id_expediente = b.id_expediente 
                      AND (sp.usuario_alta = b.destinatario_actual OR b.destinatario_actual LIKE 'B_%' OR b.destinatario_actual LIKE 'BS_%')
                GROUP BY b.destinatario_actual
                ORDER BY cant_expedientes DESC
            """)
            rows = conn.execute(sql).fetchall()

            resultado = []
            for r in rows:
                dest = (r[0] or "SIN_DESTINATARIO").strip()
                dest_upper = dest.upper()
                es_buzon = dest_upper.startswith('B_') or dest_upper.startswith('BS_') or '/' in dest or '-' in dest or dest_upper.startswith('SECTOR_') or dest_upper.startswith('REPARTICION')
                
                rol_tablero = "Sin Configurar"
                if dest_upper in analistas_oficiales_set and dest_upper in buzones_ingreso_set:
                    rol_tablero = "Analista y Buzón Ingreso"
                elif dest_upper in analistas_oficiales_set:
                    rol_tablero = "Analista"
                elif dest_upper in buzones_ingreso_set:
                    rol_tablero = "Buzón de Ingreso"

                nombre_ap = (nombres_map.get(dest_upper) or "").upper().strip()

                resultado.append({
                    "destinatario": dest_upper,
                    "nombre_apellido": nombre_ap,
                    "tipo": "Buzón" if es_buzon else "Usuario",
                    "rol_tablero": rol_tablero,
                    "cant_expedientes": int(r[1] or 0),
                    "cant_tratas": int(r[2] or 0),
                    "cant_en_stock": int(r[3] or 0),
                    "cant_subsanacion_abierta": int(r[4] or 0),
                    "cant_guarda_temporal": int(r[5] or 0),
                    "cant_archivo": int(r[6] or 0),
                })

            return resultado

    except Exception as e:
        logger.error(f"Error en universo-buzones: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reporte/universo-buzones/detalle")
async def get_universo_buzon_detalle(
    destinatario: str = Query(..., description="Buzón o usuario analista a consultar"),
    current_user: User = Depends(get_current_user)
):
    """
    Retorna el desglose de tratas que posee el buzón/usuario especificado con sus expedientes clasificados.
    """
    try:
        dest_clean = destinatario.strip()
        dest_upper = dest_clean.upper()
        es_buzon = dest_upper.startswith('B_') or dest_upper.startswith('BS_') or '/' in dest_clean or '-' in dest_clean or dest_upper.startswith('SECTOR_') or dest_upper.startswith('REPARTICION')

        with engine.connect() as conn:
            exp_sql = text("""
                WITH base_exp AS (
                    SELECT 
                        e.id_expediente,
                        e.expediente,
                        TRIM(e.trata) as trata,
                        e.descripcion_trata,
                        e.estado,
                        e.descripcion,
                        e.caratula,
                        e.fecha_creacion,
                        COALESCE(NULLIF(TRIM(up.destinatario_actual), ''), 'SIN_DESTINATARIO') AS destinatario_actual,
                        up.fecha_ultimo_pase,
                        up.usuario_remitente
                    FROM mvw_expedientes_tratas_secgdu e
                    LEFT JOIN mv_ultimo_pase up ON up.id_expediente = e.id_expediente
                    WHERE COALESCE(NULLIF(TRIM(up.destinatario_actual), ''), 'SIN_DESTINATARIO') = :d
                      AND e.trata IS NOT NULL AND TRIM(e.trata) != ''
                ),
                subs_pendientes AS (
                    SELECT DISTINCT id_expediente, usuario_alta, fecha_alta
                    FROM mvw_ee_actividades_secgdu
                    WHERE estado = 'PENDIENTE' 
                      AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                )
                SELECT 
                    b.id_expediente,
                    b.expediente,
                    b.trata,
                    b.descripcion_trata,
                    b.estado,
                    b.descripcion,
                    b.caratula,
                    b.fecha_creacion,
                    b.fecha_ultimo_pase,
                    b.usuario_remitente,
                    (sp.id_expediente IS NOT NULL) AS tiene_subsanacion,
                    sp.fecha_alta AS fecha_subsanacion,
                    CASE 
                        WHEN UPPER(COALESCE(b.estado, '')) LIKE '%ARCHIVO%' THEN 'ARCHIVO'
                        WHEN UPPER(COALESCE(b.estado, '')) LIKE '%GUARDA%' THEN 'GUARDA_TEMPORAL'
                        WHEN sp.id_expediente IS NOT NULL THEN 'SUBSANACION'
                        ELSE 'STOCK_PROPIO'
                    END AS clasificacion
                FROM base_exp b
                LEFT JOIN subs_pendientes sp 
                       ON sp.id_expediente = b.id_expediente 
                      AND (sp.usuario_alta = b.destinatario_actual OR b.destinatario_actual LIKE 'B_%' OR b.destinatario_actual LIKE 'BS_%')
                ORDER BY b.trata, b.fecha_ultimo_pase DESC NULLS LAST
            """)

            exp_rows = conn.execute(exp_sql, {"d": dest_clean}).fetchall()

            # Obtener configuración de tratas, analistas oficiales y buzones de ingreso (excluyendo intervenciones)
            cfg_rows = conn.execute(text("""
                SELECT 
                    TRIM(UPPER(trata_reporte)) as trata_reporte,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(t)) FROM unnest(tratas_incluidas) t), ARRAY[]::text[]) as tratas_incluidas,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(b)) FROM unnest(buzones_ingreso) b), ARRAY[]::text[]) as buzones_ingreso,
                    COALESCE(ARRAY(SELECT TRIM(UPPER(a)) FROM unnest(analistas_oficiales) a), ARRAY[]::text[]) as analistas_oficiales
                FROM cfg_gestion_metas
            """)).fetchall()

            tratas_en_tablero = set()
            buzones_ingreso_set = set()
            analistas_oficiales_set = set()
            for cr in cfg_rows:
                if cr[0]:
                    tratas_en_tablero.add(cr[0])
                for inc in cr[1]:
                    if inc:
                        tratas_en_tablero.add(inc)
                for bi in cr[2]:
                    if bi:
                        buzones_ingreso_set.add(bi)
                for ao in cr[3]:
                    if ao:
                        analistas_oficiales_set.add(ao)

            rol_tablero = "Sin Configurar"
            if dest_upper in analistas_oficiales_set and dest_upper in buzones_ingreso_set:
                rol_tablero = "Analista y Buzón Ingreso"
            elif dest_upper in analistas_oficiales_set:
                rol_tablero = "Analista"
            elif dest_upper in buzones_ingreso_set:
                rol_tablero = "Buzón de Ingreso"

            # Consultar nombre_apellido desde datos_usuario
            nombres_sql = conn.execute(text("""
                SELECT 
                    UPPER(TRIM(COALESCE(
                        NULLIF(TRIM(apellido_nombre), ''),
                        NULLIF(TRIM(CONCAT(nombre, ' ', apellido)), '')
                    ))) as nombre_apellido
                FROM datos_usuario
                WHERE UPPER(TRIM(usuario)) = :u
                LIMIT 1
            """), {"u": dest_upper}).fetchone()
            nombre_ap = ((nombres_sql[0] if nombres_sql else "") or "").upper().strip()

            # Agrupar por trata
            tratas_dict = {}
            kpis = {
                "total_tratas": 0,
                "total_expedientes": len(exp_rows),
                "total_stock": 0,
                "total_subsanacion": 0,
                "total_guarda": 0,
                "total_archivo": 0
            }

            for row in exp_rows:
                r = row._mapping
                trata_key = r["trata"]
                clasif = r["clasificacion"]

                if trata_key not in tratas_dict:
                    tratas_dict[trata_key] = {
                        "trata": trata_key,
                        "descripcion_trata": r["descripcion_trata"] or "",
                        "alta_en_tablero": trata_key.upper() in tratas_en_tablero,
                        "cant_total": 0,
                        "cant_stock_propio": 0,
                        "cant_subsanacion": 0,
                        "cant_guarda": 0,
                        "cant_archivo": 0,
                        "expedientes": []
                    }

                t = tratas_dict[trata_key]
                t["cant_total"] += 1

                if clasif == "STOCK_PROPIO":
                    t["cant_stock_propio"] += 1
                    kpis["total_stock"] += 1
                elif clasif == "SUBSANACION":
                    t["cant_subsanacion"] += 1
                    kpis["total_subsanacion"] += 1
                elif clasif == "GUARDA_TEMPORAL":
                    t["cant_guarda"] += 1
                    kpis["total_guarda"] += 1
                elif clasif == "ARCHIVO":
                    t["cant_archivo"] += 1
                    kpis["total_archivo"] += 1

                f_pase = r["fecha_ultimo_pase"].strftime("%Y-%m-%d %H:%M") if r["fecha_ultimo_pase"] else None
                f_crea = r["fecha_creacion"].strftime("%Y-%m-%d") if r["fecha_creacion"] else None
                f_subs = r["fecha_subsanacion"].strftime("%Y-%m-%d %H:%M") if r["fecha_subsanacion"] else None

                t["expedientes"].append({
                    "id_expediente": r["id_expediente"],
                    "expediente": r["expediente"],
                    "estado": r["estado"] or "",
                    "clasificacion": clasif,
                    "fecha_ultimo_pase": f_pase,
                    "fecha_creacion": f_crea,
                    "fecha_subsanacion": f_subs,
                    "remitente": r["usuario_remitente"] or "",
                    "descripcion": r["descripcion"] or r["caratula"] or ""
                })

            tratas_list = sorted(
                tratas_dict.values(),
                key=lambda x: (x["cant_stock_propio"] + x["cant_subsanacion"], x["cant_total"]),
                reverse=True
            )
            kpis["total_tratas"] = len(tratas_list)

            return {
                "destinatario": dest_clean,
                "nombre_apellido": nombre_ap,
                "tipo": "Buzón" if es_buzon else "Usuario",
                "rol_tablero": rol_tablero,
                "kpis": kpis,
                "tratas": tratas_list
            }

    except Exception as e:
        logger.error(f"Error en universo-buzones/detalle para destinatario '{destinatario}': {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ──────────────────────────────────────────────────────────────
# PLANIFICACIÓN NOVIEMBRE 2026
# ──────────────────────────────────────────────────────────────

@router.get("/api/reporte/planificacion-nov-2026")
async def get_planificacion_nov_2026(
    current_user: User = Depends(get_current_user)
):
    """
    Retorna el maestro de todas las tratas activas ordenadas por Dirección y Gerencia,
    con sus valores de SLA / Tiempo de resolución (SLA si está cargado o Estimado),
    Stock, Flujo y Subsanaciones, más las tarjetas de totales generales y resumen por gerencia.
    """
    try:
        with engine.connect() as conn:
            # 1. Tratas activas configuradas
            tratas_cfg = conn.execute(text("""
                SELECT id, COALESCE(direccion, 'DGROC') as direccion, LOWER(gerencia) as gerencia, 
                       UPPER(trata_reporte) as trata_reporte, descripcion_trata, tratas_incluidas 
                FROM cfg_gestion_metas 
                WHERE activo IS TRUE 
                ORDER BY direccion, gerencia, trata_reporte
            """)).mappings().fetchall()

            # 2. SLA configurado
            sla_rows = conn.execute(text("""
                SELECT LOWER(TRIM(gerencia)), UPPER(TRIM(trata_reporte)), dias_sla 
                FROM cfg_sla_tratas
            """)).fetchall()
            sla_map = {(r[0], r[1]): int(r[2]) for r in sla_rows if r[2] is not None}

            # 3. Tiempos estimados históricos
            est_rows = conn.execute(text("""
                SELECT LOWER(TRIM(gerencia)), UPPER(TRIM(trata)), dias_propio_sector_este_ano, dias_propio_sector 
                FROM planificacion_tiempos_tramitacion_resumen
            """)).fetchall()
            est_map = {}
            for r in est_rows:
                val = r[2] if r[2] is not None and float(r[2]) > 0 else r[3]
                if val is not None and float(val) > 0:
                    est_map[(r[0], r[1])] = round(float(val))

            # 4. Datos por gerencia (stock propio, subsanaciones e intervenciones)
            gerencias = list(set(r['gerencia'] for r in tratas_cfg))
            gerencia_data = {}
            for g in gerencias:
                try:
                    sp_rows = conn.execute(text(f"SELECT UPPER(TRIM(trata)) as trata, COALESCE(dias_en_gerencia, 0) as dias FROM mv_{g}_stock_propio")).fetchall()
                except Exception:
                    sp_rows = []
                try:
                    sb_rows = conn.execute(text(f"""
                        SELECT UPPER(TRIM(trata)) as trata,
                               COALESCE(dias_en_gerencia, 0) as dias_ger,
                               COALESCE(dias_subsanacion_abierta, 0) as dias_sub
                        FROM mv_{g}_subsanaciones 
                    """)).fetchall()
                except Exception:
                    sb_rows = []
                try:
                    int_rows = conn.execute(text(f"SELECT CURRENT_DATE - fecha_primer_ingreso_gerencia::date as dias FROM mv_{g}_intervenciones_stock")).fetchall()
                except Exception:
                    int_rows = []
                try:
                    int_subs_rows = conn.execute(text(f"""
                        SELECT CURRENT_DATE - fecha_primer_ingreso_gerencia::date as dias_ger,
                               COALESCE(dias_subsanacion_abierta, 0) as dias_sub
                        FROM mv_{g}_intervenciones_subs
                    """)).fetchall()
                except Exception:
                    int_subs_rows = []

                gerencia_data[g] = {
                    'sp_rows': sp_rows,
                    'sb_rows': sb_rows,
                    'int_rows': int_rows,
                    'int_subs_rows': int_subs_rows
                }

            # 5. Consolidación por Trata
            tratas_result = []
            tot_stock = 0
            tot_stock_subs = 0
            tot_flujo = 0
            tot_flujo_subs = 0
            tot_subs = 0
            tot_subs_mas_65 = 0
            tot_subs_hasta_65 = 0
            tot_tratas = len(tratas_cfg)

            gerencias_summary = {}

            for t in tratas_cfg:
                g = t['gerencia']
                dir_name = t['direccion']
                trata_code = t['trata_reporte']
                tratas_inc = [str(x).strip().upper() for x in (t['tratas_incluidas'] or [])]

                # Tiempo de resolución: primero SLA, luego Estimado, luego fallback 30
                t_res = sla_map.get((g, trata_code))
                origen = 'SLA' if t_res is not None else 'Estimado'
                if t_res is None:
                    t_res = est_map.get((g, trata_code), 30)

                g_info = gerencia_data.get(g, {'sp_rows': [], 'sb_rows': [], 'int_rows': [], 'int_subs_rows': []})

                if trata_code == 'INTERVENCIONES':
                    stk = sum(1 for r in g_info['int_rows'] if (r[0] or 0) > t_res)
                    flj = sum(1 for r in g_info['int_rows'] if (r[0] or 0) <= t_res)
                    int_subs = g_info['int_subs_rows']
                    sub = len(int_subs)
                    sub_mas_65 = sum(1 for r in int_subs if (r[1] or 0) > 65)
                    sub_hasta_65 = sum(1 for r in int_subs if (r[1] or 0) <= 65)
                    stk_subs = sum(1 for r in int_subs if max(0, (r[0] or 0) - (r[1] or 0)) > t_res)
                    flj_subs = sum(1 for r in int_subs if max(0, (r[0] or 0) - (r[1] or 0)) <= t_res)
                else:
                    matched_sp = [r for r in g_info['sp_rows'] if r[0] == trata_code or r[0] in tratas_inc]
                    stk = sum(1 for r in matched_sp if (r[1] or 0) > t_res)
                    flj = sum(1 for r in matched_sp if (r[1] or 0) <= t_res)
                    all_codes = set([trata_code] + tratas_inc)
                    matched_sb = [r for r in g_info['sb_rows'] if r[0] in all_codes]
                    sub = len(matched_sb)
                    sub_mas_65 = sum(1 for r in matched_sb if (r[2] or 0) > 65)
                    sub_hasta_65 = sum(1 for r in matched_sb if (r[2] or 0) <= 65)
                    stk_subs = sum(1 for r in matched_sb if max(0, (r[1] or 0) - (r[2] or 0)) > t_res)
                    flj_subs = sum(1 for r in matched_sb if max(0, (r[1] or 0) - (r[2] or 0)) <= t_res)

                tot_stock += stk
                tot_stock_subs += stk_subs
                tot_flujo += flj
                tot_flujo_subs += flj_subs
                tot_subs += sub
                tot_subs_mas_65 += sub_mas_65
                tot_subs_hasta_65 += sub_hasta_65

                if g not in gerencias_summary:
                    gerencias_summary[g] = {
                        'direccion': dir_name,
                        'gerencia': g,
                        'total_tratas': 0,
                        'stock': 0,
                        'stock_subs': 0,
                        'flujo': 0,
                        'flujo_subs': 0,
                        'subsanaciones': 0,
                        'subsanaciones_mas_65': 0,
                        'subsanaciones_hasta_65': 0,
                        'subsanaciones_mas_45': 0,
                        'subsanaciones_hasta_45': 0
                    }
                gerencias_summary[g]['total_tratas'] += 1
                gerencias_summary[g]['stock'] += stk
                gerencias_summary[g]['stock_subs'] += stk_subs
                gerencias_summary[g]['flujo'] += flj
                gerencias_summary[g]['flujo_subs'] += flj_subs
                gerencias_summary[g]['subsanaciones'] += sub
                gerencias_summary[g]['subsanaciones_mas_65'] += sub_mas_65
                gerencias_summary[g]['subsanaciones_hasta_65'] += sub_hasta_65
                gerencias_summary[g]['subsanaciones_mas_45'] += sub_mas_65
                gerencias_summary[g]['subsanaciones_hasta_45'] += sub_hasta_65

                tratas_result.append({
                    'id': t['id'],
                    'direccion': dir_name,
                    'gerencia': g,
                    'trata_reporte': trata_code,
                    'descripcion_trata': t['descripcion_trata'] or trata_code,
                    'tiempo_resolucion': t_res,
                    'origen_tiempo': origen,
                    'stock': stk,
                    'stock_subs': stk_subs,
                    'flujo': flj,
                    'flujo_subs': flj_subs,
                    'subsanaciones': sub,
                    'subsanaciones_mas_65': sub_mas_65,
                    'subsanaciones_hasta_65': sub_hasta_65,
                    'subsanaciones_mas_45': sub_mas_65,
                    'subsanaciones_hasta_45': sub_hasta_65,
                    'total_tramites': stk + flj + sub
                })

            tratas_result.sort(key=lambda x: (x['direccion'], x['gerencia'], x['trata_reporte']))

            return {
                "totales": {
                    "stock": tot_stock,
                    "stock_subs": tot_stock_subs,
                    "flujo": tot_flujo,
                    "flujo_subs": tot_flujo_subs,
                    "subsanaciones": tot_subs,
                    "subsanaciones_mas_65": tot_subs_mas_65,
                    "subsanaciones_hasta_65": tot_subs_hasta_65,
                    "subsanaciones_mas_45": tot_subs_mas_65,
                    "subsanaciones_hasta_45": tot_subs_hasta_65,
                    "total_expedientes": tot_stock + tot_flujo + tot_subs,
                    "total_tratas": tot_tratas
                },
                "gerencias": sorted(list(gerencias_summary.values()), key=lambda x: (x['direccion'], x['gerencia'])),
                "tratas": tratas_result
            }
    except Exception as e:
        logger.error(f"Error en planificacion-nov-2026: {e}")
        raise HTTPException(status_code=500, detail=str(e))




@router.get("/api/reporte/planificacion-nov-2026/expedientes")
async def get_planificacion_nov_2026_expedientes(
    target_year: int = 2026,
    gerencia: Optional[str] = None,
    trata: Optional[str] = None,
    categoria: Optional[str] = 'TODOS',
    periodo: Optional[str] = 'TODOS',
    q: Optional[str] = None,
    limit: int = 200,
    offset: int = 0,
    current_user: User = Depends(get_current_user)
):
    """
    Retorna la lista detallada de expedientes para la Planificación Noviembre 2026.
    """
    from config import TRAMITES_CONFIG

    try:
        with engine.connect() as conn:
            expedientes = []
            g_list = [gerencia.lower()] if (gerencia and gerencia.lower() in TRAMITES_CONFIG) else list(TRAMITES_CONFIG.keys())

            for g in g_list:
                g_clean = g.lower()
                
                # Fetch stock
                if categoria in ['TODOS', 'STOCK']:
                    for view_name in [f"mv_{g_clean}_stock_propio", f"mv_{g_clean}_intervenciones_stock"]:
                        try:
                            sql = f"""
                                SELECT 
                                    sp.id_expediente,
                                    sp.expediente,
                                    sp.trata,
                                    sp.descripcion_trata,
                                    sp.analista,
                                    sp.dias_en_poder_actual,
                                    sp.dias_en_gerencia,
                                    ext.fecha_creacion
                                FROM {view_name} sp
                                LEFT JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = sp.id_expediente
                            """
                            rows = conn.execute(text(sql)).fetchall()
                            for r in rows:
                                fc = r[7]
                                yr = fc.year if fc and hasattr(fc, 'year') else None
                                is_target = (yr == target_year)
                                p_type = 'ESTE_ANO' if is_target else 'PREVIO'

                                if periodo != 'TODOS' and periodo != p_type:
                                    continue
                                if trata and r[2] and trata.upper() not in r[2].upper():
                                    continue
                                if q:
                                    q_l = q.lower()
                                    exp_str = (r[1] or '').lower()
                                    tr_str = (r[2] or '').lower()
                                    an_str = (r[4] or '').lower()
                                    if q_l not in exp_str and q_l not in tr_str and q_l not in an_str:
                                        continue

                                expedientes.append({
                                    "id_expediente": r[0],
                                    "expediente": r[1],
                                    "trata": r[2],
                                    "descripcion_trata": r[3] or r[2],
                                    "gerencia": g_clean.upper(),
                                    "categoria": "STOCK",
                                    "periodo": p_type,
                                    "fecha_creacion": fc.strftime("%Y-%m-%d %H:%M:%S") if fc and hasattr(fc, "strftime") else (str(fc)[:19] if fc else None),
                                    "anio_creacion": yr,
                                    "analista": r[4] or "-",
                                    "dias_en_poder": int(r[5] or 0),
                                    "dias_en_gerencia": int(r[6] or 0)
                                })
                        except Exception:
                            pass

                # Fetch subsanaciones
                if categoria in ['TODOS', 'SUBSANACION']:
                    for view_name in [f"mv_{g_clean}_subsanaciones", f"mv_{g_clean}_intervenciones_subs"]:
                        try:
                            sql = f"""
                                SELECT 
                                    sub.id_expediente,
                                    sub.expediente,
                                    sub.trata,
                                    sub.descripcion_trata,
                                    sub.analista,
                                    sub.dias_en_poder_actual,
                                    sub.dias_en_gerencia,
                                    ext.fecha_creacion
                                FROM {view_name} sub
                                LEFT JOIN mvw_expedientes_tratas_secgdu ext ON ext.id_expediente = sub.id_expediente
                            """
                            rows = conn.execute(text(sql)).fetchall()
                            for r in rows:
                                fc = r[7]
                                yr = fc.year if fc and hasattr(fc, 'year') else None
                                is_target = (yr == target_year)
                                p_type = 'ESTE_ANO' if is_target else 'PREVIO'

                                if periodo != 'TODOS' and periodo != p_type:
                                    continue
                                if trata and r[2] and trata.upper() not in r[2].upper():
                                    continue
                                if q:
                                    q_l = q.lower()
                                    exp_str = (r[1] or '').lower()
                                    tr_str = (r[2] or '').lower()
                                    an_str = (r[4] or '').lower()
                                    if q_l not in exp_str and q_l not in tr_str and q_l not in an_str:
                                        continue

                                expedientes.append({
                                    "id_expediente": r[0],
                                    "expediente": r[1],
                                    "trata": r[2],
                                    "descripcion_trata": r[3] or r[2],
                                    "gerencia": g_clean.upper(),
                                    "categoria": "SUBSANACION",
                                    "periodo": p_type,
                                    "fecha_creacion": fc.strftime("%Y-%m-%d %H:%M:%S") if fc and hasattr(fc, "strftime") else (str(fc)[:19] if fc else None),
                                    "anio_creacion": yr,
                                    "analista": r[4] or "-",
                                    "dias_en_poder": int(r[5] or 0),
                                    "dias_en_gerencia": int(r[6] or 0)
                                })
                        except Exception:
                            pass

            total_count = len(expedientes)
            expedientes_paginated = expedientes[offset:offset + limit]

            return {
                "total": total_count,
                "limit": limit,
                "offset": offset,
                "expedientes": expedientes_paginated
            }
    except Exception as e:
        logger.error(f"Error en planificacion-nov-2026/expedientes: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reporte/planificacion-nov-2026/export-tarjeta")
async def export_planificacion_nov_2026_tarjeta(
    tipo: str,  # 'STOCK', 'FLUJO', 'SUBSANACIONES', 'SUBS_MAS_65', 'SUBS_HASTA_65', 'SUBS_STOCK', 'SUBS_FLUJO', 'TRATAS'
    current_user: User = Depends(get_current_user)
):
    """
    Descarga en formato CSV (compatible Excel con BOM) el universo de datos exacto correspondiente
    a cada tarjeta KPI de Planificación Noviembre 2026.
    """
    import io
    import csv
    from datetime import datetime
    from fastapi.responses import Response

    tipo_upper = (tipo or '').strip().upper()
    valid_tipos = ['STOCK', 'FLUJO', 'SUBSANACIONES', 'SUBS_MAS_45', 'SUBS_HASTA_45', 'SUBS_MAS_65', 'SUBS_HASTA_65', 'SUBS_STOCK', 'SUBS_FLUJO', 'TRATAS']
    if tipo_upper not in valid_tipos:
        raise HTTPException(status_code=400, detail=f"Tipo no válido. Debe ser uno de {valid_tipos}")

    try:
        with engine.connect() as conn:
            # 1. Tratas activas configuradas
            tratas_cfg = conn.execute(text("""
                SELECT id, COALESCE(direccion, 'DGROC') as direccion, LOWER(gerencia) as gerencia, 
                       UPPER(trata_reporte) as trata_reporte, descripcion_trata, tratas_incluidas 
                FROM cfg_gestion_metas 
                WHERE activo IS TRUE 
                ORDER BY direccion, gerencia, trata_reporte
            """)).mappings().fetchall()

            if tipo_upper == 'TRATAS':
                # Exportar resumen de todas las tratas monitoreadas
                # Reutilizamos el endpoint general
                data_planif = await get_planificacion_nov_2026(current_user=current_user)
                tratas = data_planif.get('tratas', [])

                output = io.StringIO()
                output.write('\ufeff')
                writer = csv.writer(output, delimiter=';')
                writer.writerow([
                    'DIRECCION', 'GERENCIA', 'TRATA', 'DESCRIPCION_TRATA',
                    'PLAZO_OBJETIVO_DIAS', 'TIPO_PLAZO', 'STOCK_EN_SECTOR',
                    'STOCK_SUBS_ESCENARIO', 'FLUJO_EN_PLAZO', 'FLUJO_SUBS_ESCENARIO',
                    'SUBSANACIONES_TOTAL', 'SUBS_MAS_65_DIAS', 'SUBS_HASTA_65_DIAS', 'TOTAL_ACTIVOS'
                ])
                for t in tratas:
                    writer.writerow([
                        t.get('direccion', ''),
                        t.get('gerencia', ''),
                        t.get('trata_reporte', ''),
                        t.get('descripcion_trata', ''),
                        t.get('tiempo_resolucion', 0),
                        t.get('origen_tiempo', ''),
                        t.get('stock', 0),
                        t.get('stock_subs', 0),
                        t.get('flujo', 0),
                        t.get('flujo_subs', 0),
                        t.get('subsanaciones', 0),
                        t.get('subsanaciones_mas_65', 0),
                        t.get('subsanaciones_hasta_65', 0),
                        t.get('total_tramites', 0)
                    ])

                filename = f"Planificacion_Tratas_Monitoreadas_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
                return Response(
                    content=output.getvalue().encode('utf-8-sig'),
                    media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'}
                )

            # Mapas de SLA y Tiempos Estimados
            sla_rows = conn.execute(text("""
                SELECT LOWER(TRIM(gerencia)), UPPER(TRIM(trata_reporte)), dias_sla 
                FROM cfg_sla_tratas
            """)).fetchall()
            sla_map = {(r[0], r[1]): int(r[2]) for r in sla_rows if r[2] is not None}

            est_rows = conn.execute(text("""
                SELECT LOWER(TRIM(gerencia)), UPPER(TRIM(trata)), dias_propio_sector_este_ano, dias_propio_sector 
                FROM planificacion_tiempos_tramitacion_resumen
            """)).fetchall()
            est_map = {}
            for r in est_rows:
                val = r[2] if r[2] is not None and float(r[2]) > 0 else r[3]
                if val is not None and float(val) > 0:
                    est_map[(r[0], r[1])] = round(float(val))

            # Para cada trata y expediente, buscar su plazo objetivo
            def get_plazo_objetivo(g, code):
                if (g, code) in sla_map:
                    return sla_map[(g, code)], 'SLA'
                for t_cfg in tratas_cfg:
                    if t_cfg['gerencia'] == g and (t_cfg['trata_reporte'] == code or code in [str(x).strip().upper() for x in (t_cfg['tratas_incluidas'] or [])]):
                        rep = t_cfg['trata_reporte']
                        if (g, rep) in sla_map:
                            return sla_map[(g, rep)], 'SLA'
                        if (g, rep) in est_map:
                            return est_map[(g, rep)], 'Estimado'
                if (g, code) in est_map:
                    return est_map[(g, code)], 'Estimado'
                return 30, 'Estimado (Default)'

            def get_trata_info(g, code):
                for t_cfg in tratas_cfg:
                    if t_cfg['gerencia'] == g and (t_cfg['trata_reporte'] == code or code in [str(x).strip().upper() for x in (t_cfg['tratas_incluidas'] or [])]):
                        return t_cfg['direccion'], t_cfg['trata_reporte'], t_cfg['descripcion_trata']
                return 'DGROC', code, code

            gerencias = list(set(r['gerencia'] for r in tratas_cfg))
            expedientes_rows = []

            # A. Exportar SUBSANACIONES (TOTAL, MAS_65, HASTA_65, SUBS_STOCK, SUBS_FLUJO)
            if tipo_upper in ['SUBSANACIONES', 'SUBS_MAS_45', 'SUBS_HASTA_45', 'SUBS_MAS_65', 'SUBS_HASTA_65', 'SUBS_STOCK', 'SUBS_FLUJO']:
                for g in gerencias:
                    # 1. Propias
                    try:
                        q_subs = conn.execute(text(f"""
                            SELECT id_expediente, expediente, UPPER(TRIM(trata)) as trata,
                                   descripcion_trata, analista, dias_en_poder_actual,
                                   dias_subsanacion_abierta, fecha_apertura_subsanacion,
                                   fecha_primer_ingreso_gerencia, dias_en_gerencia
                            FROM mv_{g}_subsanaciones
                        """)).fetchall()
                        for row in q_subs:
                            dias_sub = int(row[6] or 0)
                            dias_ger = int(row[9] or 0)
                            dias_neto = max(0, dias_ger - dias_sub)
                            plazo_obj, tipo_plazo = get_plazo_objetivo(g, row[2])
                            es_stock = (dias_neto > plazo_obj)

                            if tipo_upper in ['SUBS_MAS_65', 'SUBS_MAS_45'] and dias_sub <= 65:
                                continue
                            if tipo_upper in ['SUBS_HASTA_65', 'SUBS_HASTA_45'] and dias_sub > 65:
                                continue
                            if tipo_upper == 'SUBS_STOCK' and not es_stock:
                                continue
                            if tipo_upper == 'SUBS_FLUJO' and es_stock:
                                continue

                            dir_name, rep_trata, desc_trata = get_trata_info(g, row[2])
                            expedientes_rows.append({
                                'direccion': dir_name,
                                'gerencia': g.upper(),
                                'expediente': row[1],
                                'id_expediente': row[0],
                                'trata': row[2],
                                'trata_reporte': rep_trata,
                                'descripcion_trata': row[3] or desc_trata,
                                'analista': row[4] or '-',
                                'dias_subsanacion_abierta': dias_sub,
                                'rango_subsanacion': '> 65 días' if dias_sub > 65 else '<= 65 días',
                                'fecha_apertura_subsanacion': str(row[7])[:19] if row[7] else '',
                                'dias_en_poder': int(row[5] or 0),
                                'dias_en_gerencia': dias_ger,
                                'dias_neto_sin_subs': dias_neto,
                                'plazo_objetivo': plazo_obj,
                                'tipo_plazo': tipo_plazo,
                                'escenario_respuesta_hoy': 'STOCK (> Plazo)' if es_stock else 'FLUJO (En Plazo)',
                                'tipo_tramite': 'PROPIA'
                            })
                    except Exception:
                        pass

                    # 2. Intervenciones subs
                    try:
                        q_int_subs = conn.execute(text(f"""
                            SELECT id_expediente, expediente, UPPER(TRIM(trata)) as trata,
                                   descripcion_trata, analista, dias_en_poder_actual,
                                   dias_subsanacion_abierta, fecha_apertura_subsanacion,
                                   fecha_primer_ingreso_gerencia,
                                   CURRENT_DATE - fecha_primer_ingreso_gerencia::date as dias_en_gerencia
                            FROM mv_{g}_intervenciones_subs
                        """)).fetchall()
                        for row in q_int_subs:
                            dias_sub = int(row[6] or 0)
                            dias_ger = int(row[9] or 0)
                            dias_neto = max(0, dias_ger - dias_sub)
                            plazo_obj, tipo_plazo = get_plazo_objetivo(g, 'INTERVENCIONES')
                            es_stock = (dias_neto > plazo_obj)

                            if tipo_upper in ['SUBS_MAS_65', 'SUBS_MAS_45'] and dias_sub <= 65:
                                continue
                            if tipo_upper in ['SUBS_HASTA_65', 'SUBS_HASTA_45'] and dias_sub > 65:
                                continue
                            if tipo_upper == 'SUBS_STOCK' and not es_stock:
                                continue
                            if tipo_upper == 'SUBS_FLUJO' and es_stock:
                                continue

                            expedientes_rows.append({
                                'direccion': 'DGROC' if g in ['catastro', 'instalaciones', 'regularizacion', 'contable', 'etapa_proyecto'] else 'DGIUR',
                                'gerencia': g.upper(),
                                'expediente': row[1],
                                'id_expediente': row[0],
                                'trata': row[2],
                                'trata_reporte': 'INTERVENCIONES',
                                'descripcion_trata': row[3] or 'Intervenciones',
                                'analista': row[4] or '-',
                                'dias_subsanacion_abierta': dias_sub,
                                'rango_subsanacion': '> 65 días' if dias_sub > 65 else '<= 65 días',
                                'fecha_apertura_subsanacion': str(row[7])[:19] if row[7] else '',
                                'dias_en_poder': int(row[5] or 0),
                                'dias_en_gerencia': dias_ger,
                                'dias_neto_sin_subs': dias_neto,
                                'plazo_objetivo': plazo_obj,
                                'tipo_plazo': tipo_plazo,
                                'escenario_respuesta_hoy': 'STOCK (> Plazo)' if es_stock else 'FLUJO (En Plazo)',
                                'tipo_tramite': 'INTERVENCION'
                            })
                    except Exception:
                        pass

                # Generar CSV de subsanaciones
                output = io.StringIO()
                output.write('\ufeff')
                writer = csv.writer(output, delimiter=';')
                writer.writerow([
                    'DIRECCION', 'GERENCIA', 'EXPEDIENTE', 'ID_EXPEDIENTE',
                    'TRATA', 'TRATA_REPORTE', 'DESCRIPCION_TRATA', 'ANALISTA',
                    'DIAS_SUBSANACION_ABIERTA', 'RANGO_SUBSANACION',
                    'FECHA_APERTURA_SUBSANACION', 'DIAS_EN_PODER_ANALISTA',
                    'DIAS_EN_GERENCIA', 'DIAS_TRAMITACION_SIN_SUBS',
                    'PLAZO_OBJETIVO_DIAS', 'TIPO_PLAZO',
                    'ESCENARIO_RESPUESTA_HOY', 'TIPO_TRAMITE'
                ])
                for exp in expedientes_rows:
                    writer.writerow([
                        exp['direccion'], exp['gerencia'], exp['expediente'], exp['id_expediente'],
                        exp['trata'], exp['trata_reporte'], exp['descripcion_trata'], exp['analista'],
                        exp['dias_subsanacion_abierta'], exp['rango_subsanacion'],
                        exp['fecha_apertura_subsanacion'], exp['dias_en_poder'],
                        exp['dias_en_gerencia'], exp['dias_neto_sin_subs'],
                        exp['plazo_objetivo'], exp['tipo_plazo'],
                        exp['escenario_respuesta_hoy'], exp['tipo_tramite']
                    ])

                if tipo_upper in ['SUBS_MAS_65', 'SUBS_MAS_45']:
                    lbl = 'Subsanaciones_Mas_65_Dias'
                elif tipo_upper in ['SUBS_HASTA_65', 'SUBS_HASTA_45']:
                    lbl = 'Subsanaciones_Hasta_65_Dias'
                elif tipo_upper == 'SUBS_STOCK':
                    lbl = 'Subsanaciones_Escenario_Stock'
                elif tipo_upper == 'SUBS_FLUJO':
                    lbl = 'Subsanaciones_Escenario_Flujo'
                else:
                    lbl = 'Subsanaciones_Total'

                filename = f"Planificacion_{lbl}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
                return Response(
                    content=output.getvalue().encode('utf-8-sig'),
                    media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'}
                )

            # B. Exportar STOCK (en exceso de plazo) o FLUJO (en plazo)
            elif tipo_upper in ['STOCK', 'FLUJO']:
                for g in gerencias:
                    # 1. Propias
                    try:
                        q_sp = conn.execute(text(f"""
                            SELECT id_expediente, expediente, UPPER(TRIM(trata)) as trata,
                                   descripcion_trata, analista, dias_en_poder_actual,
                                   dias_en_gerencia, fecha_primer_ingreso_gerencia
                            FROM mv_{g}_stock_propio
                        """)).fetchall()
                        for row in q_sp:
                            dias_ger = int(row[6] or 0)
                            plazo_obj, tipo_plazo = get_plazo_objetivo(g, row[2])
                            es_stock = (dias_ger > plazo_obj)

                            if tipo_upper == 'STOCK' and not es_stock:
                                continue
                            if tipo_upper == 'FLUJO' and es_stock:
                                continue

                            dir_name, rep_trata, desc_trata = get_trata_info(g, row[2])
                            expedientes_rows.append({
                                'direccion': dir_name,
                                'gerencia': g.upper(),
                                'expediente': row[1],
                                'id_expediente': row[0],
                                'trata': row[2],
                                'trata_reporte': rep_trata,
                                'descripcion_trata': row[3] or desc_trata,
                                'analista': row[4] or '-',
                                'dias_en_gerencia': dias_ger,
                                'plazo_objetivo': plazo_obj,
                                'tipo_plazo': tipo_plazo,
                                'estado_plazo': 'FUERA DE PLAZO (STOCK)' if es_stock else 'EN PLAZO (FLUJO)',
                                'dias_en_poder': int(row[5] or 0),
                                'fecha_ingreso_gerencia': str(row[7])[:19] if row[7] else '',
                                'tipo_tramite': 'PROPIA'
                            })
                    except Exception:
                        pass

                    # 2. Intervenciones stock
                    try:
                        q_int = conn.execute(text(f"""
                            SELECT id_expediente, expediente, UPPER(TRIM(trata)) as trata,
                                   descripcion_trata, analista, dias_en_poder_actual,
                                   CURRENT_DATE - fecha_primer_ingreso_gerencia::date as dias_en_gerencia,
                                   fecha_primer_ingreso_gerencia
                            FROM mv_{g}_intervenciones_stock
                        """)).fetchall()
                        for row in q_int:
                            dias_ger = int(row[6] or 0)
                            plazo_obj, tipo_plazo = get_plazo_objetivo(g, 'INTERVENCIONES')
                            es_stock = (dias_ger > plazo_obj)

                            if tipo_upper == 'STOCK' and not es_stock:
                                continue
                            if tipo_upper == 'FLUJO' and es_stock:
                                continue

                            expedientes_rows.append({
                                'direccion': 'DGROC' if g in ['catastro', 'instalaciones', 'regularizacion', 'contable', 'etapa_proyecto'] else 'DGIUR',
                                'gerencia': g.upper(),
                                'expediente': row[1],
                                'id_expediente': row[0],
                                'trata': row[2],
                                'trata_reporte': 'INTERVENCIONES',
                                'descripcion_trata': row[3] or 'Intervenciones',
                                'analista': row[4] or '-',
                                'dias_en_gerencia': dias_ger,
                                'plazo_objetivo': plazo_obj,
                                'tipo_plazo': tipo_plazo,
                                'estado_plazo': 'FUERA DE PLAZO (STOCK)' if es_stock else 'EN PLAZO (FLUJO)',
                                'dias_en_poder': int(row[5] or 0),
                                'fecha_ingreso_gerencia': str(row[7])[:19] if row[7] else '',
                                'tipo_tramite': 'INTERVENCION'
                            })
                    except Exception:
                        pass

                # Generar CSV de Stock o Flujo
                output = io.StringIO()
                output.write('\ufeff')
                writer = csv.writer(output, delimiter=';')
                writer.writerow([
                    'DIRECCION', 'GERENCIA', 'EXPEDIENTE', 'ID_EXPEDIENTE',
                    'TRATA', 'TRATA_REPORTE', 'DESCRIPCION_TRATA', 'ANALISTA',
                    'DIAS_EN_GERENCIA', 'PLAZO_OBJETIVO_DIAS', 'TIPO_PLAZO',
                    'ESTADO_PLAZO', 'DIAS_EN_PODER_ANALISTA',
                    'FECHA_INGRESO_GERENCIA', 'TIPO_TRAMITE'
                ])
                for exp in expedientes_rows:
                    writer.writerow([
                        exp['direccion'], exp['gerencia'], exp['expediente'], exp['id_expediente'],
                        exp['trata'], exp['trata_reporte'], exp['descripcion_trata'], exp['analista'],
                        exp['dias_en_gerencia'], exp['plazo_objetivo'], exp['tipo_plazo'],
                        exp['estado_plazo'], exp['dias_en_poder'],
                        exp['fecha_ingreso_gerencia'], exp['tipo_tramite']
                    ])

                lbl = 'Stock_En_Sector' if tipo_upper == 'STOCK' else 'Flujo_En_Plazo'
                filename = f"Planificacion_{lbl}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
                return Response(
                    content=output.getvalue().encode('utf-8-sig'),
                    media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'}
                )

    except Exception as e:
        logger.error(f"Error exportando tarjeta {tipo}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reporte/planificacion-nov-2026/historico/{gerencia}")
async def get_planificacion_nov_2026_historico(
    gerencia: str,
    current_user: User = Depends(get_current_user)
):
    """
    Retorna la evolución mensual histórica de Stock y Subsanaciones Abiertas para una gerencia específica,
    con marca en Marzo 2026 (2026-03).
    """
    from config import TRAMITES_CONFIG

    g_clean = gerencia.lower()
    if g_clean not in TRAMITES_CONFIG and g_clean not in ["dgiur", "dgroc", "copua", "publico_privado"]:
        raise HTTPException(status_code=404, detail="Gerencia no válida")

    NOMBRES_GERENCIAS = {
        "dgiur": "DGIUR - Interpretaciones / Usos",
        "dgroc": "DGROC - Obras / Catastro",
        "catastro": "DGROC - Catastro",
        "instalaciones": "Instalaciones",
        "interpretaciones": "Interpretaciones Urbanísticas",
        "regularizacion": "Conforme a Obra / Regularización",
        "contable": "Contable / Derechos",
        "etapa_proyecto": "Etapa Proyecto",
        "morfologia": "Morfología Urbana",
        "aph": "Áreas de Protección Histórica",
        "usos": "DGIUR - Usos",
        "copua": "COPUA",
        "publico_privado": "Público Privado"
    }

    try:
        with engine.connect() as conn:
            curr_month = datetime.now().strftime("%Y-%m")
            sql = f"""
                SELECT 
                    mes_label,
                    SUM(CASE WHEN categoria = 'STOCK_PROPIO' THEN cant_expedientes ELSE 0 END) as stock,
                    SUM(CASE WHEN categoria = 'SUBSANACION' THEN cant_expedientes ELSE 0 END) as subsanaciones
                FROM mv_{g_clean}_stock_historico
                WHERE mes_label < '{curr_month}'
                GROUP BY mes_label
                ORDER BY mes_label ASC
            """
            rows = conn.execute(text(sql)).mappings().fetchall()

            series = []
            for r in rows:
                m_label = r["mes_label"]
                st_val = int(r["stock"] or 0)
                sub_val = int(r["subsanaciones"] or 0)

                series.append({
                    "mes_label": m_label,
                    "stock": st_val,
                    "subsanaciones": sub_val,
                    "is_hito": (m_label == "2026-03")
                })

            return {
                "gerencia": g_clean,
                "nombre_gerencia": NOMBRES_GERENCIAS.get(g_clean, g_clean.upper()),
                "hito_mes": "2026-03",
                "series": series
            }
    except Exception as e:
        logger.error(f"Error en planificacion-nov-2026/historico/{gerencia}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ──────────────────────────────────────────────────────────────
# PLANIFICACIÓN NOVIEMBRE 2026 - TIEMPOS DE TRAMITACIÓN
# ──────────────────────────────────────────────────────────────

@router.get("/api/reporte/planificacion-nov-2026/tiempos-tramitacion")
async def get_planificacion_tiempos_tramitacion(
    gerencia: Optional[str] = "ALL",
    current_user: User = Depends(get_current_user)
):
    """
    Retorna instantáneamente el detalle por Trata de los tiempos de tramitación
    (mediana del último mes cerrado y mediana de trámites ingresados este año)
    desde la tabla pre-agregada planificacion_tiempos_tramitacion_resumen.
    """
    g_clean = (gerencia or "ALL").lower()

    results = []
    try:
        with engine.connect() as conn:
            where_clause = "" if g_clean == "all" else "WHERE gerencia = :g"
            sql = f"""
                SELECT 
                    gerencia, trata, descripcion_trata, 
                    dias_propio_sector, dias_subsanacion, dias_intervenciones, dias_totales, total_resueltos_ultimo_mes,
                    dias_propio_sector_este_ano, dias_subsanacion_este_ano, dias_intervenciones_este_ano, dias_totales_este_ano,
                    dias_mediana_ingresados_este_ano, total_resueltos_este_ano,
                    ultimo_mes_cerrado
                FROM planificacion_tiempos_tramitacion_resumen
                {where_clause}
                ORDER BY gerencia ASC, trata ASC
            """
            params = {} if g_clean == "all" else {"g": g_clean}
            rows = conn.execute(text(sql), params).mappings().fetchall()

            for r in rows:
                results.append({
                    "gerencia": r["gerencia"],
                    "trata": r["trata"],
                    "descripcion_trata": r["descripcion_trata"],
                    "dias_propio_sector": float(r["dias_propio_sector"] or 0),
                    "dias_subsanacion": float(r["dias_subsanacion"] or 0),
                    "dias_intervenciones": float(r["dias_intervenciones"] or 0),
                    "dias_totales": float(r["dias_totales"] or 0),
                    "total_resueltos_ultimo_mes": int(r["total_resueltos_ultimo_mes"] or 0),
                    "dias_propio_sector_este_ano": float(r["dias_propio_sector_este_ano"] or 0),
                    "dias_subsanacion_este_ano": float(r["dias_subsanacion_este_ano"] or 0),
                    "dias_intervenciones_este_ano": float(r["dias_intervenciones_este_ano"] or 0),
                    "dias_totales_este_ano": float(r["dias_totales_este_ano"] or 0),
                    "dias_mediana_ingresados_este_ano": float(r["dias_mediana_ingresados_este_ano"] or 0),
                    "total_resueltos_este_ano": int(r["total_resueltos_este_ano"] or 0),
                    "ultimo_mes_cerrado": r["ultimo_mes_cerrado"] or ""
                })

        return {"gerencia": gerencia, "tratas": results, "total": len(results)}
    except Exception as e:
        logger.error(f"Error en planificacion-nov-2026/tiempos-tramitacion: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reporte/planificacion-nov-2026/tiempos-tramitacion/trata/{trata}")
async def get_planificacion_tiempos_tramitacion_trata_historico(
    trata: str,
    gerencia: Optional[str] = "catastro",
    current_user: User = Depends(get_current_user)
):
    """
    Retorna instantáneamente la evolución mensual de los tiempos de tramitación para una trata específica
    desde la tabla pre-agregada planificacion_tiempos_trata_historico.
    """
    g_clean = (gerencia or "catastro").lower()

    try:
        with engine.connect() as conn:
            curr_month = datetime.now().strftime("%Y-%m")
            sql = """
                SELECT mes_label, dias_propio_sector, dias_subsanacion, dias_intervenciones
                FROM planificacion_tiempos_trata_historico
                WHERE trata = :trata AND (:g IS NULL OR gerencia = :g) AND mes_label < :curr_m
                ORDER BY mes_label DESC
                LIMIT 12
            """
            rows = list(conn.execute(text(sql), {"trata": trata, "g": g_clean, "curr_m": curr_month}).mappings().fetchall())

            series = []
            for r in reversed(rows):
                series.append({
                    "mes_label": r["mes_label"],
                    "dias_propio_sector": float(r["dias_propio_sector"] or 0),
                    "dias_subsanacion": float(r["dias_subsanacion"] or 0),
                    "dias_intervenciones": float(r["dias_intervenciones"] or 0)
                })

            return {"trata": trata, "gerencia": g_clean, "series": series}
    except Exception as e:
        logger.error(f"Error en planificacion-nov-2026/tiempos-tramitacion/trata/{trata}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reporte/planificacion-nov-2026/metas-v2")
async def get_planificacion_metas_v2(
    gerencia: Optional[str] = "ALL",
    current_user: User = Depends(get_current_user)
):
    """
    Retorna instantáneamente la simulación de Metas V2 (Escenario 1 Interanual vs Escenario 2 Mes Anterior,
    desglose de Stock Propio vs Stock Flujo y Vencimientos) para las tratas oficiales.
    """
    g_clean = (gerencia or "ALL").lower()

    try:
        with engine.connect() as conn:
            where_clause = "" if g_clean == "all" else "WHERE gerencia = :g"
            sql = f"""
                SELECT *
                FROM planificacion_metas_v2_resumen
                {where_clause}
                ORDER BY gerencia ASC, trata ASC
            """
            params = {} if g_clean == "all" else {"g": g_clean}
            rows = conn.execute(text(sql), params).mappings().fetchall()

            results = []
            for r in rows:
                results.append({
                    "gerencia": r["gerencia"],
                    "trata": r["trata"],
                    "descripcion_trata": r["descripcion_trata"],
                    "stock_total": int(r["stock_total"] or 0),
                    "dias_tramitacion_base": float(r["dias_tramitacion_base"] or 0),
                    "stock_propio_estancado": int(r["stock_propio_estancado"] or 0),
                    "stock_flujo": int(r["stock_flujo"] or 0),
                    "cuota_stock_propio_mensual": float(r["cuota_stock_propio_mensual"] or 0),
                    "dias_tramitacion_este_ano": float(r["dias_tramitacion_este_ano"] or 0),
                    "stock_propio_estancado_este_ano": int(r["stock_propio_estancado_este_ano"] or 0),
                    "stock_flujo_este_ano": int(r["stock_flujo_este_ano"] or 0),
                    "cuota_stock_propio_mensual_este_ano": float(r["cuota_stock_propio_mensual_este_ano"] or 0),
                    "esc1": {
                        "ago": int(r["esc1_ago"] or 0),
                        "sep": int(r["esc1_sep"] or 0),
                        "oct": int(r["esc1_oct"] or 0),
                        "nov": int(r["esc1_nov"] or 0),
                        "ing_ago": int(r["ing_esc1_ago"] or 0),
                        "ing_sep": int(r["ing_esc1_sep"] or 0),
                        "ing_oct": int(r["ing_esc1_oct"] or 0),
                        "ing_nov": int(r["ing_esc1_nov"] or 0)
                    },
                    "esc2": {
                        "ago": int(r["esc2_ago"] or 0),
                        "sep": int(r["esc2_sep"] or 0),
                        "oct": int(r["esc2_oct"] or 0),
                        "nov": int(r["esc2_nov"] or 0),
                        "ing_ago": int(r["ing_esc2_ago"] or 0),
                        "ing_sep": int(r["ing_esc2_sep"] or 0),
                        "ing_oct": int(r["ing_esc2_oct"] or 0),
                        "ing_nov": int(r["ing_esc2_nov"] or 0)
                    },
                    "esc3": {
                        "ago": int(r["esc3_ago"] or 0),
                        "sep": int(r["esc3_sep"] or 0),
                        "oct": int(r["esc3_oct"] or 0),
                        "nov": int(r["esc3_nov"] or 0),
                        "ing_ago": int(r["ing_esc3_ago"] or 0),
                        "ing_sep": int(r["ing_esc3_sep"] or 0),
                        "ing_oct": int(r["ing_esc3_oct"] or 0),
                        "ing_nov": int(r["ing_esc3_nov"] or 0)
                    },
                    "esc4": {
                        "ago": int(r["esc4_ago"] or 0),
                        "sep": int(r["esc4_sep"] or 0),
                        "oct": int(r["esc4_oct"] or 0),
                        "nov": int(r["esc4_nov"] or 0),
                        "ing_ago": int(r["ing_esc4_ago"] or 0),
                        "ing_sep": int(r["ing_esc4_sep"] or 0),
                        "ing_oct": int(r["ing_esc4_oct"] or 0),
                        "ing_nov": int(r["ing_esc4_nov"] or 0)
                    },
                    "vencimientos": {
                        "agosto": int(r["vence_agosto"] or 0),
                        "septiembre": int(r["vence_septiembre"] or 0),
                        "octubre": int(r["vence_octubre"] or 0)
                    },
                    "vencimientos_este_ano": {
                        "agosto": int(r["vence_agosto_este_ano"] or 0),
                        "septiembre": int(r["vence_septiembre_este_ano"] or 0),
                        "octubre": int(r["vence_octubre_este_ano"] or 0)
                    }
                })

            return {"gerencia": gerencia, "tratas": results, "total": len(results)}
    except Exception as e:
        logger.error(f"Error en planificacion-nov-2026/metas-v2: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ═══════════════════════════════════════════════════════════════════════════
# SEGUIMIENTO MH (MDUG0131B - Plano de Propiedad Horizontal Nuevo)
# ═══════════════════════════════════════════════════════════════════════════

MH_EXISTING_AGENTS = ['MOCON', 'A.LAMPERT', 'BARTROLIG', 'ADILERNIA', 'NPONZO', 'AGUSMAZZONI', 'M.NAPOLI']
MH_NEW_AGENTS = ['JUANMANUELVILLAGRA', 'C.FEIJOO', 'JVELEZ', 'RNVAZQUEZ', 'R.DOMINGUEZOTERO', 'PCUGLIANDOLOHOLUBOWICZ']
MH_ALL_AGENTS = MH_EXISTING_AGENTS + MH_NEW_AGENTS

MH_MONTHLY_GOALS = {
    '2026-10': {'nuevos': 58, 'existentes': 60, 'total': 118, 'label': 'Octubre'},
    '2026-11': {'nuevos': 72, 'existentes': 75, 'total': 147, 'label': 'Noviembre'},
    '2026-12': {'nuevos': 86, 'existentes': 75, 'total': 161, 'label': 'Diciembre'},
    '2027-01': {'nuevos': 96, 'existentes': 75, 'total': 171, 'label': 'Enero'}
}

@router.get("/api/reportes/seguimiento-mh/dashboard")
async def get_seguimiento_mh_dashboard(current_user: User = Depends(get_current_user)):
    """
    Retorna métricas consolidadas de avance para Seguimiento MH:
    - Objetivos mensuales vs Egresos efectivos cumplidos por tipo de agente
    - Resumen de stock vs flujo
    - Métricas por analista (existentes y nuevos)
    - Desglose de tenencia real vs asignación
    """
    try:
        with engine.connect() as conn:
            # 1. Obtener SLA de días para MDUG0131B
            t_resolucion = 30
            try:
                res_sla = conn.execute(text("""
                    SELECT dias_propio_sector_este_ano, dias_propio_sector
                    FROM planificacion_tiempos_tramitacion_resumen
                    WHERE gerencia = 'catastro' AND trata = 'MDUG0131B'
                    LIMIT 1
                """)).fetchone()
                if res_sla:
                    val_ano, val_ult = res_sla[0], res_sla[1]
                    if val_ano and float(val_ano) > 0:
                        t_resolucion = math.ceil(float(val_ano))
                    elif val_ult and float(val_ult) > 0:
                        t_resolucion = math.ceil(float(val_ult))
            except Exception as e_sla:
                logger.warning(f"Error reading SLA for MDUG0131B: {e_sla}")

            # 2. Resumen de Stock MDUG0131B en Catastro (Excluyendo Egresos Efectivos y No Efectivos)
            sql_stock_summary = """
                WITH egresos_efectivos AS (
                    SELECT DISTINCT id_expediente
                    FROM mv_catastro_egresos_efectivos
                    WHERE trata = 'MDUG0131B'
                ),
                egresos_no_efectivos AS (
                    SELECT DISTINCT id_expediente
                    FROM mv_catastro_egresos_no_efectivos
                    WHERE trata = 'MDUG0131B'
                )
                SELECT 
                    COUNT(*) as total_stock,
                    COUNT(*) FILTER (WHERE COALESCE(s.dias_en_gerencia, 0) > :sla) as estancados_stock,
                    COUNT(*) FILTER (WHERE COALESCE(s.dias_en_gerencia, 0) <= :sla) as flujo_stock
                FROM mv_catastro_stock_propio s
                LEFT JOIN egresos_efectivos eef ON s.id_expediente = eef.id_expediente
                LEFT JOIN egresos_no_efectivos ene ON s.id_expediente = ene.id_expediente
                WHERE s.trata = 'MDUG0131B'
                  AND eef.id_expediente IS NULL
                  AND ene.id_expediente IS NULL
            """
            stock_res = conn.execute(text(sql_stock_summary), {"sla": t_resolucion}).mappings().fetchone()
            stock_propio_count = int(stock_res["total_stock"] or 0) if stock_res else 0
            stock_estancado = int(stock_res["estancados_stock"] or 0) if stock_res else 0
            stock_flujo = int(stock_res["flujo_stock"] or 0) if stock_res else 0

            # 3. Subsanaciones abiertas MDUG0131B (Excluyendo Egresos Efectivos y No Efectivos)
            sql_subs_summary = """
                WITH egresos_efectivos AS (
                    SELECT DISTINCT id_expediente
                    FROM mv_catastro_egresos_efectivos
                    WHERE trata = 'MDUG0131B'
                ),
                egresos_no_efectivos AS (
                    SELECT DISTINCT id_expediente
                    FROM mv_catastro_egresos_no_efectivos
                    WHERE trata = 'MDUG0131B'
                )
                SELECT COUNT(*) 
                FROM mv_catastro_subsanaciones sub
                LEFT JOIN egresos_efectivos eef ON sub.id_expediente = eef.id_expediente
                LEFT JOIN egresos_no_efectivos ene ON sub.id_expediente = ene.id_expediente
                WHERE sub.trata = 'MDUG0131B'
                  AND eef.id_expediente IS NULL
                  AND ene.id_expediente IS NULL
            """
            subsanaciones_count = conn.execute(text(sql_subs_summary)).scalar() or 0

            # 4. Egresos efectivos y no efectivos históricos/mensuales por usuario para MDUG0131B
            # Egresos efectivos (Gedos IFMHC)
            sql_egresos_efectivos = """
                SELECT 
                    to_char(d.fecha_asociacion, 'YYYY-MM') as mes_label,
                    UPPER(TRIM(d.usuario_creador)) as usuario,
                    COUNT(DISTINCT d.id_expediente) as cant_efectivos
                FROM mvw_datos_gedo_secgdu d
                JOIN mvw_expedientes_tratas_secgdu e ON d.id_expediente = e.id_expediente
                WHERE e.trata = 'MDUG0131B'
                  AND d.acronimo = 'IFMHC'
                  AND d.fecha_asociacion >= '2026-09-01'
                GROUP BY 1, 2
            """
            res_egr_ef = conn.execute(text(sql_egresos_efectivos)).mappings().fetchall()
            
            # Egresos no efectivos (Guarda Temporal)
            sql_egresos_ne = """
                SELECT 
                    to_char(ne.fecha_ultimo_movimiento, 'YYYY-MM') as mes_label,
                    COUNT(*) as cant_no_efectivos
                FROM mv_catastro_egresos_no_efectivos ne
                WHERE ne.trata = 'MDUG0131B'
                  AND ne.fecha_ultimo_movimiento >= '2026-09-01'
                GROUP BY 1
            """
            res_egr_ne = conn.execute(text(sql_egresos_ne)).mappings().fetchall()
            egr_ne_by_mes = {r["mes_label"]: int(r["cant_no_efectivos"]) for r in res_egr_ne}

            # 5. Agrupar métricas por agente y por mes
            agent_metrics = {}
            for agent in MH_ALL_AGENTS:
                agent_type = 'existente' if agent in MH_EXISTING_AGENTS else 'nuevo'
                agent_metrics[agent] = {
                    "usuario": agent,
                    "tipo": agent_type,
                    "asignados_activos": 0,
                    "en_poder_sade": 0,
                    "coincidencia_tenencia": 0,
                    "egresos_octubre": 0,
                    "egresos_noviembre": 0,
                    "egresos_diciembre": 0,
                    "egresos_enero": 0,
                    "total_egresos_efectivos": 0
                }

            # Calcular egresos por agente en cada mes
            monthly_totals = {
                '2026-10': {'nuevos': 0, 'existentes': 0, 'total': 0, 'meta_nuevos': 58, 'meta_existentes': 60, 'meta_total': 118, 'label': 'Octubre'},
                '2026-11': {'nuevos': 0, 'existentes': 0, 'total': 0, 'meta_nuevos': 72, 'meta_existentes': 75, 'meta_total': 147, 'label': 'Noviembre'},
                '2026-12': {'nuevos': 0, 'existentes': 0, 'total': 0, 'meta_nuevos': 86, 'meta_existentes': 75, 'meta_total': 161, 'label': 'Diciembre'},
                '2027-01': {'nuevos': 0, 'existentes': 0, 'total': 0, 'meta_nuevos': 96, 'meta_existentes': 75, 'meta_total': 171, 'label': 'Enero'}
            }

            for row in res_egr_ef:
                m_label = row["mes_label"]
                u = row["usuario"]
                cnt = int(row["cant_efectivos"] or 0)
                if u in agent_metrics:
                    agent_metrics[u]["total_egresos_efectivos"] += cnt
                    if m_label == '2026-10':
                        agent_metrics[u]["egresos_octubre"] += cnt
                    elif m_label == '2026-11':
                        agent_metrics[u]["egresos_noviembre"] += cnt
                    elif m_label == '2026-12':
                        agent_metrics[u]["egresos_diciembre"] += cnt
                    elif m_label == '2027-01':
                        agent_metrics[u]["egresos_enero"] += cnt

                if m_label in monthly_totals:
                    if u in MH_EXISTING_AGENTS:
                        monthly_totals[m_label]["existentes"] += cnt
                        monthly_totals[m_label]["total"] += cnt
                    elif u in MH_NEW_AGENTS:
                        monthly_totals[m_label]["nuevos"] += cnt
                        monthly_totals[m_label]["total"] += cnt

            # 6. Cruce de Asignaciones vs Poseedor Actual en SADE (Solo sobre cartera activa)
            sql_assignments = """
                WITH egresos_efectivos AS (
                    SELECT DISTINCT id_expediente
                    FROM mv_catastro_egresos_efectivos
                    WHERE trata = 'MDUG0131B'
                ),
                egresos_no_efectivos AS (
                    SELECT DISTINCT id_expediente
                    FROM mv_catastro_egresos_no_efectivos
                    WHERE trata = 'MDUG0131B'
                )
                SELECT 
                    a.id_expediente,
                    a.expediente,
                    a.usuario_asignado,
                    a.tipo_agente,
                    lp.destinatario as poseedor_sade,
                    lp.estado as estado_sade,
                    lp.fecha as fecha_ultimo_pase
                FROM public.seguimiento_mh_asignaciones a
                JOIN mvw_expedientes_tratas_secgdu e ON a.id_expediente = e.id_expediente
                LEFT JOIN egresos_efectivos eef ON a.id_expediente = eef.id_expediente
                LEFT JOIN egresos_no_efectivos ene ON a.id_expediente = ene.id_expediente
                LEFT JOIN LATERAL (
                    SELECT destinatario, estado, fecha
                    FROM mvw_ee_pases_secgdu p
                    WHERE p.id_expediente = a.id_expediente
                    ORDER BY p.fecha DESC
                    LIMIT 1
                ) lp ON true
                WHERE a.activo = TRUE
                  AND e.trata = 'MDUG0131B'
                  AND e.estado != 'Guarda Temporal'
                  AND (lp.estado IS NULL OR lp.estado != 'Guarda Temporal')
                  AND eef.id_expediente IS NULL
                  AND ene.id_expediente IS NULL
            """
            active_assignments = conn.execute(text(sql_assignments)).mappings().fetchall()
            total_asignados = len(active_assignments)
            total_coincidentes = 0

            for asig in active_assignments:
                usr = asig["usuario_asignado"]
                pos = (asig["poseedor_sade"] or "").strip().upper()
                if usr in agent_metrics:
                    agent_metrics[usr]["asignados_activos"] += 1
                if pos in agent_metrics:
                    agent_metrics[pos]["en_poder_sade"] += 1
                if usr == pos:
                    total_coincidentes += 1
                    if usr in agent_metrics:
                        agent_metrics[usr]["coincidencia_tenencia"] += 1

            return {
                "dias_sla": t_resolucion,
                "stock": {
                    "stock_propio": stock_propio_count,
                    "subsanaciones": subsanaciones_count,
                    "stock_estancado": stock_estancado,
                    "stock_flujo": stock_flujo,
                    "total_universo_activo": stock_propio_count + subsanaciones_count
                },
                "asignaciones_resumen": {
                    "total_asignados": total_asignados,
                    "total_coincidentes": total_coincidentes,
                    "total_no_coincidentes": max(0, total_asignados - total_coincidentes),
                    "porcentaje_coincidencia": round((total_coincidentes / total_asignados * 100), 1) if total_asignados > 0 else 0
                },
                "monthly_goals": monthly_totals,
                "agents_summary": list(agent_metrics.values()),
                "existing_agents": MH_EXISTING_AGENTS,
                "new_agents": MH_NEW_AGENTS
            }
    except Exception as e:
        logger.error(f"Error en seguimiento-mh/dashboard: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reportes/seguimiento-mh/expedientes")
async def get_seguimiento_mh_expedientes(
    filtro_estado: Optional[str] = Query(None, description="all, stock, subsanacion, asignados, no_asignados"),
    filtro_agente: Optional[str] = Query(None),
    filtro_tipo_agente: Optional[str] = Query(None),
    filtro_coincidencia: Optional[str] = Query(None, description="si, no"),
    search: Optional[str] = Query(None),
    limit: int = Query(500, le=1000),
    offset: int = Query(0),
    current_user: User = Depends(get_current_user)
):
    """
    Listado del universo activo de MDUG0131B (Stock + Subsanaciones TAD abiertas).
    Incluye estado de asignación, poseedor real en SADE y fecha de último pase.
    """
    try:
        with engine.connect() as conn:
            # Obtener SLA
            t_resolucion = 30
            try:
                res_sla = conn.execute(text("""
                    SELECT dias_propio_sector_este_ano, dias_propio_sector
                    FROM planificacion_tiempos_tramitacion_resumen
                    WHERE gerencia = 'catastro' AND trata = 'MDUG0131B'
                    LIMIT 1
                """)).fetchone()
                if res_sla:
                    val_ano, val_ult = res_sla[0], res_sla[1]
                    if val_ano and float(val_ano) > 0:
                        t_resolucion = math.ceil(float(val_ano))
                    elif val_ult and float(val_ult) > 0:
                        t_resolucion = math.ceil(float(val_ult))
            except Exception:
                pass

            sql = f"""
                WITH egresos_efectivos AS (
                    SELECT DISTINCT id_expediente
                    FROM mv_catastro_egresos_efectivos
                    WHERE trata = 'MDUG0131B'
                ),
                egresos_no_efectivos AS (
                    SELECT DISTINCT id_expediente
                    FROM mv_catastro_egresos_no_efectivos
                    WHERE trata = 'MDUG0131B'
                ),
                subs_abiertas AS (
                    SELECT DISTINCT ON (id_expediente)
                        id_expediente,
                        usuario_alta as subs_usuario,
                        fecha_alta as subs_fecha_alta,
                        ROUND(EXTRACT(epoch FROM (CURRENT_TIMESTAMP - fecha_alta)) / 86400.0)::int as dias_subs_abierta
                    FROM mvw_ee_actividades_secgdu
                    WHERE estado = 'PENDIENTE'
                      AND nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                    ORDER BY id_expediente, fecha_alta DESC
                ),
                ult_pases AS (
                    SELECT DISTINCT ON (p.id_expediente)
                        p.id_expediente,
                        p.destinatario as poseedor_sade,
                        p.usuario as emisor_ultimo_pase,
                        p.estado as estado_sade,
                        p.motivo as motivo_ultimo_pase,
                        p.fecha as fecha_ultimo_pase,
                        (CURRENT_DATE - p.fecha::date) as dias_en_poder
                    FROM mvw_ee_pases_secgdu p
                    JOIN mvw_expedientes_tratas_secgdu e ON p.id_expediente = e.id_expediente
                    WHERE e.trata = 'MDUG0131B' AND e.estado != 'Guarda Temporal'
                    ORDER BY p.id_expediente, p.fecha DESC
                )
                SELECT 
                    e.id_expediente,
                    e.expediente,
                    e.trata,
                    e.descripcion_trata,
                    e.descripcion,
                    e.caratula,
                    e.fecha_creacion,
                    (CURRENT_DATE - e.fecha_creacion::date) as dias_en_gerencia,
                    e.estado as estado_expediente,
                    CASE 
                        WHEN sa.id_expediente IS NOT NULL THEN 'SUBSANACION'
                        ELSE 'STOCK_PROPIO'
                    END as categoria_estado,
                    sa.dias_subs_abierta,
                    sa.subs_fecha_alta,
                    up.poseedor_sade,
                    up.emisor_ultimo_pase,
                    up.estado_sade,
                    up.motivo_ultimo_pase,
                    up.fecha_ultimo_pase,
                    COALESCE(up.dias_en_poder, 0) as dias_en_poder,
                    asig.usuario_asignado,
                    asig.tipo_agente,
                    asig.asignado_por,
                    asig.fecha_asignacion,
                    asig.observaciones as observaciones_asignacion,
                    CASE
                        WHEN asig.usuario_asignado IS NOT NULL AND asig.usuario_asignado = up.poseedor_sade THEN TRUE
                        WHEN asig.usuario_asignado IS NOT NULL THEN FALSE
                        ELSE NULL
                    END as coincide_tenencia_sade,
                    CASE
                        WHEN (CURRENT_DATE - e.fecha_creacion::date) <= {t_resolucion} THEN 'FLUJO'
                        ELSE 'ESTANCADO'
                    END as tipo_flujo
                FROM mvw_expedientes_tratas_secgdu e
                LEFT JOIN subs_abiertas sa ON e.id_expediente = sa.id_expediente
                LEFT JOIN ult_pases up ON e.id_expediente = up.id_expediente
                LEFT JOIN public.seguimiento_mh_asignaciones asig ON e.id_expediente = asig.id_expediente AND asig.activo = TRUE
                LEFT JOIN egresos_efectivos eef ON e.id_expediente = eef.id_expediente
                LEFT JOIN egresos_no_efectivos ene ON e.id_expediente = ene.id_expediente
                WHERE e.trata = 'MDUG0131B'
                  AND e.estado != 'Guarda Temporal'
                  AND (up.estado_sade IS NULL OR up.estado_sade != 'Guarda Temporal')
                  AND eef.id_expediente IS NULL
                  AND ene.id_expediente IS NULL
            """

            where_clauses = []
            params = {}

            if filtro_estado == 'stock':
                where_clauses.append("sa.id_expediente IS NULL")
            elif filtro_estado == 'subsanacion':
                where_clauses.append("sa.id_expediente IS NOT NULL")
            elif filtro_estado == 'asignados':
                where_clauses.append("asig.usuario_asignado IS NOT NULL")
            elif filtro_estado == 'no_asignados':
                where_clauses.append("asig.usuario_asignado IS NULL")

            if filtro_agente:
                where_clauses.append("asig.usuario_asignado = :agente")
                params["agente"] = filtro_agente.strip().upper()

            if filtro_tipo_agente:
                where_clauses.append("asig.tipo_agente = :tipo_agente")
                params["tipo_agente"] = filtro_tipo_agente.strip().lower()

            if filtro_coincidencia == 'si':
                where_clauses.append("asig.usuario_asignado IS NOT NULL AND asig.usuario_asignado = up.poseedor_sade")
            elif filtro_coincidencia == 'no':
                where_clauses.append("asig.usuario_asignado IS NOT NULL AND asig.usuario_asignado != up.poseedor_sade")

            if search:
                where_clauses.append("(e.expediente ILIKE :search OR e.descripcion ILIKE :search OR up.poseedor_sade ILIKE :search OR asig.usuario_asignado ILIKE :search)")
                params["search"] = f"%{search.strip()}%"

            if where_clauses:
                sql += " AND " + " AND ".join(where_clauses)

            sql += " ORDER BY up.fecha_ultimo_pase DESC NULLS LAST"

            count_sql = f"SELECT COUNT(*) FROM ({sql}) cnt_table"
            total_items = conn.execute(text(count_sql), params).scalar() or 0

            sql += f" LIMIT {limit} OFFSET {offset}"
            res = conn.execute(text(sql), params).mappings().fetchall()

            expedientes = []
            for r in res:
                expedientes.append({
                    "id_expediente": r["id_expediente"],
                    "expediente": r["expediente"],
                    "trata": r["trata"] or "MDUG0131B",
                    "descripcion_trata": r["descripcion_trata"] or "Plano de Propiedad Horizontal Nuevo",
                    "descripcion": r["descripcion"],
                    "caratula": str(r["caratula"]) if r["caratula"] else None,
                    "fecha_creacion": str(r["fecha_creacion"]) if r["fecha_creacion"] else None,
                    "dias_en_gerencia": int(r["dias_en_gerencia"] or 0),
                    "estado_expediente": r["estado_expediente"],
                    "categoria_estado": r["categoria_estado"],
                    "dias_subs_abierta": int(r["dias_subs_abierta"]) if r["dias_subs_abierta"] is not None else None,
                    "subs_fecha_alta": str(r["subs_fecha_alta"]) if r["subs_fecha_alta"] else None,
                    "poseedor_sade": r["poseedor_sade"],
                    "emisor_ultimo_pase": r["emisor_ultimo_pase"],
                    "estado_sade": r["estado_sade"],
                    "motivo_ultimo_pase": r["motivo_ultimo_pase"],
                    "fecha_ultimo_pase": str(r["fecha_ultimo_pase"]) if r["fecha_ultimo_pase"] else None,
                    "dias_en_poder": int(r["dias_en_poder"] or 0),
                    "usuario_asignado": r["usuario_asignado"],
                    "tipo_agente": r["tipo_agente"],
                    "asignado_por": r["asignado_por"],
                    "fecha_asignacion": str(r["fecha_asignacion"]) if r["fecha_asignacion"] else None,
                    "observaciones_asignacion": r["observaciones_asignacion"],
                    "coincide_tenencia_sade": r["coincide_tenencia_sade"],
                    "tipo_flujo": r["tipo_flujo"]
                })

            return {
                "total": total_items,
                "limit": limit,
                "offset": offset,
                "dias_sla": t_resolucion,
                "expedientes": expedientes
            }
    except Exception as e:
        logger.error(f"Error en seguimiento-mh/expedientes: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/reportes/seguimiento-mh/asignar")
async def assign_seguimiento_mh_expedientes(
    req: MHAssignRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Asigna o reasigna uno o varios expedientes a un agente (existente o nuevo).
    Registra el evento en seguimiento_mh_historial_asignaciones.
    """
    # Verificar permiso de asignación
    perms = current_user.permissions or {}
    user_role = (current_user.role or "").lower()
    has_assign_perm = (
        user_role in ["admin", "administrador"] 
        or perms.get("admin") 
        or perms.get("seguimiento_mh_asignar")
        or perms.get("seguimiento_mh") # Si tiene permiso general de seguimiento_mh y no está restringido
    )

    if not has_assign_perm:
        raise HTTPException(status_code=403, detail="No tienes permisos para asignar expedientes en Seguimiento MH")

    usuario_target = req.usuario_asignado.strip().upper()
    if usuario_target not in MH_ALL_AGENTS:
        raise HTTPException(status_code=400, detail=f"El usuario {usuario_target} no pertenece al equipo de seguimiento MH")

    tipo_agente = 'existente' if usuario_target in MH_EXISTING_AGENTS else 'nuevo'
    asignado_por = current_user.username

    try:
        with engine.begin() as conn:
            asignados_count = 0
            for item in req.expedientes:
                id_exp = item.id_expediente
                exp_nombre = item.expediente

                # Obtener usuario asignado anterior si existía
                prev_row = conn.execute(
                    text("SELECT usuario_asignado FROM public.seguimiento_mh_asignaciones WHERE id_expediente = :id"),
                    {"id": id_exp}
                ).fetchone()

                usuario_ant = prev_row[0] if prev_row else None
                accion = 'REASIGNACION' if usuario_ant and usuario_ant != usuario_target else 'ASIGNACION'

                # Upsert en seguimiento_mh_asignaciones
                conn.execute(text("""
                    INSERT INTO public.seguimiento_mh_asignaciones (
                        id_expediente, expediente, usuario_asignado, tipo_agente,
                        asignado_por, fecha_asignacion, observaciones, activo, actualizado_el
                    ) VALUES (
                        :id, :exp, :usr, :tipo, :asig_por, NOW(), :obs, TRUE, NOW()
                    )
                    ON CONFLICT (id_expediente) DO UPDATE SET
                        usuario_asignado = EXCLUDED.usuario_asignado,
                        tipo_agente = EXCLUDED.tipo_agente,
                        asignado_por = EXCLUDED.asignado_por,
                        fecha_asignacion = NOW(),
                        observaciones = EXCLUDED.observaciones,
                        activo = TRUE,
                        actualizado_el = NOW();
                """), {
                    "id": id_exp,
                    "exp": exp_nombre,
                    "usr": usuario_target,
                    "tipo": tipo_agente,
                    "asig_por": asignado_por,
                    "obs": req.observaciones
                })

                # Insertar en historial de asignaciones
                conn.execute(text("""
                    INSERT INTO public.seguimiento_mh_historial_asignaciones (
                        id_expediente, expediente, usuario_anterior, usuario_asignado,
                        tipo_agente, asignado_por, accion, observaciones, fecha
                    ) VALUES (
                        :id, :exp, :usr_ant, :usr_asig, :tipo, :asig_por, :accion, :obs, NOW()
                    )
                """), {
                    "id": id_exp,
                    "exp": exp_nombre,
                    "usr_ant": usuario_ant,
                    "usr_asig": usuario_target,
                    "tipo": tipo_agente,
                    "asig_por": asignado_por,
                    "accion": accion,
                    "obs": req.observaciones
                })
                asignados_count += 1

            return {
                "status": "ok",
                "message": f"Se asignaron exitosamente {asignados_count} expedientes a {usuario_target}",
                "asignados_count": asignados_count,
                "usuario_asignado": usuario_target,
                "tipo_agente": tipo_agente
            }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error asignando expedientes MH: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/reportes/seguimiento-mh/desasignar")
async def unassign_seguimiento_mh_expediente(
    req: MHUnassignRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Desasigna un expediente en Seguimiento MH y registra el evento.
    """
    perms = current_user.permissions or {}
    user_role = (current_user.role or "").lower()
    has_assign_perm = (
        user_role in ["admin", "administrador"] 
        or perms.get("admin") 
        or perms.get("seguimiento_mh_asignar")
        or perms.get("seguimiento_mh")
    )

    if not has_assign_perm:
        raise HTTPException(status_code=403, detail="No tienes permisos para desasignar expedientes")

    try:
        with engine.begin() as conn:
            prev_row = conn.execute(
                text("SELECT usuario_asignado, tipo_agente FROM public.seguimiento_mh_asignaciones WHERE id_expediente = :id AND activo = TRUE"),
                {"id": req.id_expediente}
            ).fetchone()

            if not prev_row:
                return {"status": "ok", "message": "El expediente no estaba asignado"}

            usuario_ant, tipo_agente = prev_row[0], prev_row[1]

            conn.execute(
                text("UPDATE public.seguimiento_mh_asignaciones SET activo = FALSE, actualizado_el = NOW() WHERE id_expediente = :id"),
                {"id": req.id_expediente}
            )

            conn.execute(text("""
                INSERT INTO public.seguimiento_mh_historial_asignaciones (
                    id_expediente, expediente, usuario_anterior, usuario_asignado,
                    tipo_agente, asignado_por, accion, observaciones, fecha
                ) VALUES (
                    :id, :exp, :usr_ant, 'SIN_ASIGNAR', :tipo, :asig_por, 'DESASIGNACION', :obs, NOW()
                )
            """), {
                "id": req.id_expediente,
                "exp": req.expediente,
                "usr_ant": usuario_ant,
                "tipo": tipo_agente,
                "asig_por": current_user.username,
                "obs": req.observaciones
            })

            return {"status": "ok", "message": f"Expediente {req.expediente} desasignado correctamente"}
    except Exception as e:
        logger.error(f"Error desasignando expediente MH: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/reportes/seguimiento-mh/expediente/{id_expediente}/historial")
async def get_seguimiento_mh_expediente_historial(
    id_expediente: int,
    current_user: User = Depends(get_current_user)
):
    """
    Retorna tanto el historial de movimientos de SADE (pases)
    como el historial de asignaciones internas de Seguimiento MH.
    """
    try:
        with engine.connect() as conn:
            # 1. Info básica del expediente
            exp_info = conn.execute(text("""
                SELECT id_expediente, expediente, trata, descripcion_trata, descripcion, caratula, estado, fecha_creacion
                FROM mvw_expedientes_tratas_secgdu
                WHERE id_expediente = :id
            """), {"id": id_expediente}).mappings().fetchone()

            if not exp_info:
                raise HTTPException(status_code=404, detail="Expediente no encontrado")

            # 2. Historial de Pases en SADE
            sql_pases = """
                SELECT fecha, usuario, operacion, estado, motivo, destinatario
                FROM mvw_ee_pases_secgdu
                WHERE id_expediente = :id
                ORDER BY fecha DESC
            """
            pases = conn.execute(text(sql_pases), {"id": id_expediente}).mappings().fetchall()

            # 3. Historial de Asignaciones Internas en Seguimiento MH
            sql_asig = """
                SELECT id, usuario_anterior, usuario_asignado, tipo_agente, asignado_por, accion, observaciones, fecha
                FROM public.seguimiento_mh_historial_asignaciones
                WHERE id_expediente = :id
                ORDER BY fecha DESC
            """
            asignaciones_hist = conn.execute(text(sql_asig), {"id": id_expediente}).mappings().fetchall()

            # 4. Asignación actual
            asig_actual = conn.execute(text("""
                SELECT usuario_asignado, tipo_agente, asignado_por, fecha_asignacion, observaciones, activo
                FROM public.seguimiento_mh_asignaciones
                WHERE id_expediente = :id AND activo = TRUE
            """), {"id": id_expediente}).mappings().fetchone()

            return {
                "expediente": dict(exp_info),
                "asignacion_actual": dict(asig_actual) if asig_actual else None,
                "historial_asignaciones": [dict(a) for a in asignaciones_hist],
                "historial_pases": [dict(p) for p in pases]
            }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error obteniendo historial de expediente MH: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ==============================================================================
# DGEUI - GESTIÓN Y SEGUIMIENTO DE EXPEDIENTES
# ==============================================================================

@router.get("/api/dgeui/expedientes")
def get_dgeui_expedientes(
    search: Optional[str] = None,
    eje: Optional[str] = None,
    prioridad: Optional[str] = None,
    estado: Optional[str] = None,
    dg: Optional[str] = None,
    responsable: Optional[str] = None,
    proxima_reunion: Optional[str] = None,
    nico: Optional[str] = None,
    current_user: User = Depends(get_current_user)
):
    try:
        with engine.connect() as conn:
            query = """
                WITH target_exps AS (
                    SELECT d.id_expediente, e.trata
                    FROM public.dgeui_expedientes d
                    JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = d.id_expediente
                    WHERE d.id_expediente IS NOT NULL
                ),
                cfg_rules AS (
                    SELECT UNNEST(tratas_incluidas) AS trata, 
                           UNNEST(acronimos_egreso) AS acronimo_egreso,
                           firmantes_egreso
                    FROM cfg_gestion_metas
                    WHERE acronimos_egreso IS NOT NULL AND array_length(acronimos_egreso, 1) > 0
                ),
                egresos_gedo AS (
                    SELECT g.id_expediente, 
                           MIN(g.fecha_asociacion) as fecha_egreso_gedo,
                           (ARRAY_AGG(g.documento ORDER BY g.fecha_asociacion))[1] as doc_egreso,
                           (ARRAY_AGG(g.acronimo ORDER BY g.fecha_asociacion))[1] as acronimo_egreso
                    FROM mvw_datos_gedo_secgdu g
                    JOIN target_exps te ON te.id_expediente = g.id_expediente
                    JOIN cfg_rules r ON r.trata = te.trata AND r.acronimo_egreso = g.acronimo
                    WHERE (r.firmantes_egreso IS NULL OR g.usuario_creador = ANY(r.firmantes_egreso))
                    GROUP BY g.id_expediente
                )
                SELECT d.id, d.id_expediente, d.nro_expediente, d.es_nota, d.sin_expediente, d.eje, d.prioridad, d.estado,
                       d.direccion, d.inmueble, d.smp, d.tipo_tramite, d.dg, d.gerencia_analista,
                       to_char(d.fecha, 'YYYY-MM-DD') AS fecha,
                       d.observaciones_internas, d.observaciones_dgroc_dgiur,
                       d.proxima_reunion, d.responsable, d.nico, d.creado_por,
                       to_char(d.fecha_creacion, 'YYYY-MM-DD HH24:MI:SS') AS fecha_creacion,
                       to_char(d.fecha_actualizacion, 'YYYY-MM-DD HH24:MI:SS') AS fecha_actualizacion,
                       to_char(e.fecha_creacion, 'YYYY-MM-DD') AS fecha_caratulacion,
                       e.trata, e.descripcion_trata,
                       up.destinatario_actual AS poseedor_sade,
                       to_char(up.fecha_ultimo_pase, 'YYYY-MM-DD HH24:MI:SS') AS fecha_ultimo_pase,
                       up.estado_en_pase AS estado_sade,
                       to_char(eg.fecha_egreso_gedo, 'YYYY-MM-DD') AS fecha_egreso_gedo,
                       eg.doc_egreso,
                       to_char(COALESCE(d.fecha, d.fecha_creacion::date), 'YYYY-MM-DD') AS fecha_carga_planilla,
                       CASE
                           WHEN d.estado = 'Finalizado' THEN 
                               GREATEST(0, (COALESCE(eg.fecha_egreso_gedo::date, up.fecha_ultimo_pase::date, d.fecha, CURRENT_DATE) - COALESCE(d.fecha, d.fecha_creacion::date)))
                           ELSE
                               GREATEST(0, (CURRENT_DATE - COALESCE(d.fecha, d.fecha_creacion::date)))
                       END AS dias_en_direccion,
                       CASE 
                           WHEN e.fecha_creacion IS NOT NULL THEN (CURRENT_DATE - e.fecha_creacion::date)
                           ELSE NULL
                       END AS dias_desde_caratulacion,
                       CASE
                           WHEN up.fecha_ultimo_pase IS NOT NULL THEN (CURRENT_DATE - up.fecha_ultimo_pase::date)
                           ELSE NULL
                       END AS dias_con_poseedor,
                       CASE
                           WHEN eg.fecha_egreso_gedo IS NOT NULL AND e.fecha_creacion IS NOT NULL 
                               THEN (eg.fecha_egreso_gedo::date - e.fecha_creacion::date)
                           WHEN up.fecha_ultimo_pase IS NOT NULL AND e.fecha_creacion IS NOT NULL 
                               THEN (up.fecha_ultimo_pase::date - e.fecha_creacion::date)
                           WHEN d.fecha IS NOT NULL AND e.fecha_creacion IS NOT NULL 
                               THEN (d.fecha - e.fecha_creacion::date)
                           ELSE NULL
                       END AS dias_demora_finalizado,
                       (
                           COALESCE(up.estado_en_pase, '') != 'Guarda Temporal'
                           AND EXISTS (
                               SELECT 1 FROM mvw_ee_actividades_secgdu a
                               WHERE a.id_expediente = d.id_expediente
                                 AND a.estado = 'PENDIENTE'
                                 AND a.nombre_tipo_actividad = 'SOLICITUD_SUBSANACION_TAD'
                                 AND NOT EXISTS (
                                     SELECT 1 FROM mvw_ee_actividades_secgdu r
                                     WHERE r.id_expediente = a.id_expediente
                                       AND r.nombre_tipo_actividad = 'SUBSANACION'
                                       AND r.fecha_alta > a.fecha_alta
                                 )
                           )
                       ) AS en_subsanacion
                FROM public.dgeui_expedientes d
                LEFT JOIN mvw_expedientes_tratas_secgdu e ON e.id_expediente = d.id_expediente
                LEFT JOIN mv_ultimo_pase up ON up.id_expediente = d.id_expediente
                LEFT JOIN egresos_gedo eg ON eg.id_expediente = d.id_expediente
                WHERE 1=1
            """
            params = {}
            if search:
                query += """ AND (
                    d.nro_expediente ILIKE :s OR d.eje ILIKE :s OR d.direccion ILIKE :s 
                    OR d.inmueble ILIKE :s OR d.smp ILIKE :s OR d.gerencia_analista ILIKE :s
                    OR d.observaciones_internas ILIKE :s OR d.observaciones_dgroc_dgiur ILIKE :s
                    OR up.destinatario_actual ILIKE :s
                )"""
                params["s"] = f"%{search.strip()}%"
            if eje and eje != 'ALL':
                query += " AND d.eje = :eje"
                params["eje"] = eje
            if prioridad and prioridad != 'ALL':
                query += " AND d.prioridad = :prioridad"
                params["prioridad"] = prioridad
            if estado and estado != 'ALL':
                query += " AND d.estado = :estado"
                params["estado"] = estado
            if dg and dg != 'ALL':
                query += " AND d.dg = :dg"
                params["dg"] = dg
            if responsable and responsable != 'ALL':
                query += " AND d.responsable = :responsable"
                params["responsable"] = responsable
            if proxima_reunion and proxima_reunion != 'ALL':
                query += " AND d.proxima_reunion = :proxima_reunion"
                params["proxima_reunion"] = proxima_reunion
            if nico and nico != 'ALL':
                query += " AND d.nico = :nico"
                params["nico"] = nico

            query += " ORDER BY d.id DESC"
            rows = conn.execute(text(query), params).mappings().fetchall()
            return [dict(r) for r in rows]
    except Exception as e:
        logger.error(f"Error al listar expedientes DGEUI: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/dgeui/ejes")
def get_dgeui_ejes(current_user: User = Depends(get_current_user)):
    """Devuelve la lista única de ejes existentes cargados previamente para el selector."""
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT DISTINCT eje 
                FROM public.dgeui_expedientes 
                WHERE eje IS NOT NULL AND TRIM(eje) <> ''
                ORDER BY eje ASC
            """)).fetchall()
            ejes_db = [r[0].strip() for r in rows if r[0]]
            default_ejes = ["AUSA", "Concesiones", "IRSA"]
            combined = sorted(list(set(default_ejes + ejes_db)))
            return combined
    except Exception as e:
        logger.error(f"Error al obtener ejes DGEUI: {e}")
        return ["AUSA", "Concesiones", "IRSA"]


def _buscar_y_normalizar_expediente(conn, raw_exp: str):
    """
    Normaliza y busca un número de expediente en mvw_expedientes_tratas_secgdu.
    Soporta variaciones de espacios en blanco, ceros a la izquierda (ej: 08311772 vs 8311772),
    guiones, minúsculas y diferencias en la repartición/sufijo.
    """
    if not raw_exp:
        return None
        
    s = raw_exp.strip().upper()
    
    # 1. Búsqueda directa o ILIKE exacta
    sql_base = """
        SELECT e.id_expediente, e.expediente, e.descripcion, e.caratula, e.trata, e.descripcion_trata,
               up.destinatario_actual AS poseedor_actual
        FROM mvw_expedientes_tratas_secgdu e
        LEFT JOIN mv_ultimo_pase up ON up.id_expediente = e.id_expediente
    """
    row = conn.execute(text(sql_base + " WHERE e.expediente = :nro LIMIT 1"), {"nro": s}).mappings().fetchone()
    if row:
        return row
        
    row = conn.execute(text(sql_base + " WHERE e.expediente ILIKE :nro LIMIT 1"), {"nro": f"%{s}%"}).mappings().fetchone()
    if row:
        return row

    # 2. Extracción inteligente de Año y Número (descartando ceros a la izquierda)
    # Ej: "EX-2026-08311772- GCABA-DGIUR" -> anio="2026", num="8311772"
    m = re.search(r'(\d{4})[^\d]+0*(\d+)', s)
    if m:
        anio = m.group(1)
        num = str(int(m.group(2)))
        
        # Identificar posibles siglas de repartición al final (ej: DGIUR, DGROC, DGEUI)
        tokens = [t for t in re.split(r'[^A-Z0-9]+', s) if t and t not in ('EX', anio, num, 'GCABA', 'MGEYA')]
        rep_suffix = tokens[-1] if tokens else ''
        
        # Probar con año + número + repartición
        if rep_suffix:
            row = conn.execute(text(sql_base + " WHERE e.expediente LIKE :pat AND e.expediente LIKE :rep LIMIT 1"), {
                "pat": f"EX-{anio}-{num}-%",
                "rep": f"%{rep_suffix}%"
            }).mappings().fetchone()
            if row:
                return row
                
        # Probar únicamente con año + número canónico
        row = conn.execute(text(sql_base + " WHERE e.expediente LIKE :pat LIMIT 1"), {
            "pat": f"EX-{anio}-{num}-%"
        }).mappings().fetchone()
        if row:
            return row

    # 3. Búsqueda por sólo número sin ceros a la izquierda
    num_only_match = re.search(r'0*([1-9]\d{4,})', s)
    if num_only_match:
        num_clean = num_only_match.group(1)
        row = conn.execute(text(sql_base + " WHERE e.expediente LIKE :pat LIMIT 1"), {
            "pat": f"%-{num_clean}-%"
        }).mappings().fetchone()
        if row:
            return row

    return None


@router.get("/api/dgeui/validar_expediente/{nro_expediente:path}")
def validar_expediente_dgeui(nro_expediente: str, current_user: User = Depends(get_current_user)):
    """Valida si un número de expediente existe en SADE/SGDU, lo normaliza automáticamente y devuelve sus metadatos asociados."""
    raw_nro = nro_expediente.strip()
    try:
        with engine.connect() as conn:
            row = _buscar_y_normalizar_expediente(conn, raw_nro)

            if row:
                exp_canonical = row["expediente"]
                ficha_dir = conn.execute(text("SELECT direccion FROM expediente_fichas WHERE expediente = :nro"), {"nro": exp_canonical}).scalar()
                
                # Detectar si fue normalizado/corregido respecto a lo que ingresó el usuario
                normalizado = (raw_nro.upper() != exp_canonical)
                
                return {
                    "valido": True,
                    "id_expediente": row["id_expediente"],
                    "nro_expediente": exp_canonical,
                    "normalizado": normalizado,
                    "descripcion": row["descripcion"] or row["caratula"],
                    "trata": row["trata"],
                    "descripcion_trata": row["descripcion_trata"],
                    "poseedor_actual": row["poseedor_actual"],
                    "direccion_sugerida": ficha_dir or ""
                }
            else:
                return {
                    "valido": False,
                    "mensaje": f"El expediente '{raw_nro}' no fue encontrado en la base de datos de expedientes."
                }
    except Exception as e:
        logger.error(f"Error al validar expediente DGEUI: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/dgeui/expedientes")
def create_dgeui_expediente(req: DGEUIExpedienteCreate, current_user: User = Depends(get_current_user)):
    try:
        raw_nro = (req.nro_expediente or "").strip()
        is_nota = bool(req.es_nota)
        is_sin_exp = bool(req.sin_expediente)

        with engine.connect() as conn:
            id_exp = None
            canonical_nro = raw_nro

            if is_sin_exp:
                canonical_nro = "Sin Expediente Iniciado"
            elif is_nota:
                # Si es nota, se guarda tal cual se pegó sin forzar validación contra mvw_expedientes
                canonical_nro = raw_nro if raw_nro else "Nota S/N"
            else:
                # Modo expediente normal: buscar y validar en DB
                if not raw_nro:
                    raise HTTPException(status_code=400, detail="Debe ingresar un número de expediente.")
                row = _buscar_y_normalizar_expediente(conn, raw_nro)
                if not row:
                    raise HTTPException(status_code=400, detail=f"El expediente '{raw_nro}' no existe en la base de datos.")
                id_exp = row["id_expediente"]
                canonical_nro = row["expediente"]

            ins_sql = """
                INSERT INTO public.dgeui_expedientes (
                    id_expediente, nro_expediente, es_nota, sin_expediente,
                    eje, prioridad, estado,
                    direccion, inmueble, smp, tipo_tramite, dg, gerencia_analista,
                    fecha, observaciones_internas, observaciones_dgroc_dgiur,
                    proxima_reunion, responsable, nico, creado_por, fecha_creacion, fecha_actualizacion
                ) VALUES (
                    :id_exp, :nro, :es_nota, :sin_exp,
                    :eje, :prio, :estado,
                    :dir, :inmueble, :smp, :tipo_tramite, :dg, :ger_analista,
                    :fecha, :obs_int, :obs_dg,
                    :prox_reunion, :resp, :nico, :creado_por, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                ) RETURNING id
            """
            fecha_val = None
            if req.fecha and req.fecha.strip():
                try:
                    fecha_val = datetime.strptime(req.fecha.strip(), "%Y-%m-%d").date()
                except Exception:
                    fecha_val = None

            new_id = conn.execute(text(ins_sql), {
                "id_exp": id_exp,
                "nro": canonical_nro,
                "es_nota": is_nota,
                "sin_exp": is_sin_exp,
                "eje": req.eje.strip() if req.eje else None,
                "prio": req.prioridad or "Sin prioridad",
                "estado": req.estado or "Sin Inicio",
                "dir": req.direccion or None,
                "inmueble": req.inmueble or None,
                "smp": req.smp or None,
                "tipo_tramite": req.tipo_tramite or None,
                "dg": req.dg or "DGEUI",
                "ger_analista": req.gerencia_analista or None,
                "fecha": fecha_val,
                "obs_int": req.observaciones_internas or None,
                "obs_dg": req.observaciones_dgroc_dgiur or None,
                "prox_reunion": req.proxima_reunion or "NO",
                "resp": req.responsable or None,
                "nico": req.nico or "No",
                "creado_por": current_user.username
            }).scalar()
            conn.commit()

            return {"ok": True, "id": new_id, "nro_expediente": canonical_nro, "mensaje": "Expediente DGEUI creado exitosamente"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al crear expediente DGEUI: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/dgeui/expedientes/{item_id}")
def update_dgeui_expediente(item_id: int, req: DGEUIExpedienteUpdate, current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            existing = conn.execute(text("SELECT id FROM public.dgeui_expedientes WHERE id = :id"), {"id": item_id}).fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Registro DGEUI no encontrado")

            fecha_val = None
            if req.fecha and req.fecha.strip():
                try:
                    fecha_val = datetime.strptime(req.fecha.strip(), "%Y-%m-%d").date()
                except Exception:
                    fecha_val = None

            # Determinar si cambia o se valida el número de expediente
            id_exp = None
            canonical_nro = req.nro_expediente
            is_nota = bool(req.es_nota)
            is_sin_exp = bool(req.sin_expediente)

            if is_sin_exp or not req.nro_expediente or req.nro_expediente.strip().upper().startswith('SIN INICIO') or req.nro_expediente.strip().upper() == 'SIN EXPEDIENTE':
                is_sin_exp = True
                is_nota = False
                canonical_nro = "Sin Expediente Iniciado"
                id_exp = None
            elif is_nota or req.nro_expediente.strip().upper().startswith('NO-'):
                is_nota = True
                is_sin_exp = False
                canonical_nro = req.nro_expediente.strip()
                id_exp = None
            else:
                row_exp = _buscar_y_normalizar_expediente(conn, req.nro_expediente)
                if row_exp:
                    id_exp = row_exp["id_expediente"]
                    canonical_nro = row_exp["expediente"]
                else:
                    canonical_nro = req.nro_expediente.strip()

            upd_sql = """
                UPDATE public.dgeui_expedientes SET
                    id_expediente = :id_exp,
                    nro_expediente = :nro,
                    es_nota = :es_nota,
                    sin_expediente = :sin_exp,
                    eje = COALESCE(:eje, eje),
                    prioridad = COALESCE(:prio, prioridad),
                    estado = COALESCE(:estado, estado),
                    direccion = COALESCE(:dir, direccion),
                    inmueble = COALESCE(:inmueble, inmueble),
                    smp = COALESCE(:smp, smp),
                    tipo_tramite = COALESCE(:tipo_tramite, tipo_tramite),
                    dg = COALESCE(:dg, dg),
                    gerencia_analista = COALESCE(:ger_analista, gerencia_analista),
                    fecha = :fecha,
                    observaciones_internas = :obs_int,
                    observaciones_dgroc_dgiur = :obs_dg,
                    proxima_reunion = COALESCE(:prox_reunion, proxima_reunion),
                    responsable = COALESCE(:resp, responsable),
                    nico = COALESCE(:nico, nico),
                    fecha_actualizacion = CURRENT_TIMESTAMP
                WHERE id = :id
            """
            conn.execute(text(upd_sql), {
                "id": item_id,
                "id_exp": id_exp,
                "nro": canonical_nro,
                "es_nota": is_nota,
                "sin_exp": is_sin_exp,
                "eje": req.eje.strip() if req.eje else None,
                "prio": req.prioridad,
                "estado": req.estado,
                "dir": req.direccion,
                "inmueble": req.inmueble,
                "smp": req.smp,
                "tipo_tramite": req.tipo_tramite,
                "dg": req.dg,
                "ger_analista": req.gerencia_analista,
                "fecha": fecha_val,
                "obs_int": req.observaciones_internas,
                "obs_dg": req.observaciones_dgroc_dgiur,
                "prox_reunion": req.proxima_reunion,
                "resp": req.responsable,
                "nico": req.nico
            })
            conn.commit()
            return {"ok": True, "nro_expediente": canonical_nro, "mensaje": "Registro DGEUI actualizado exitosamente"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al actualizar expediente DGEUI: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/api/dgeui/expedientes/{item_id}")
def delete_dgeui_expediente(item_id: int, current_user: User = Depends(get_current_user)):
    try:
        with engine.connect() as conn:
            conn.execute(text("DELETE FROM public.dgeui_expedientes WHERE id = :id"), {"id": item_id})
            conn.commit()
            return {"ok": True, "mensaje": "Registro DGEUI eliminado exitosamente"}
    except Exception as e:
        logger.error(f"Error al eliminar expediente DGEUI: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
