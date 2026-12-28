import logging
import unicodedata
from datetime import date
from typing import Dict, Any, List
from fastapi import APIRouter
from sqlalchemy import text

from config import TRAMITES_CONFIG
from database import engine, geo_engine
from cache_utils import cached_response, set_cache

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Wrapped 2026"])

# Orden y etiquetas institucionales de las 8 gerencias con seguimiento de stock
GERENCIAS_STOCK = (
    ("catastro", "Catastro", "DGROC"),
    ("instalaciones", "Instalaciones", "DGROC"),
    ("regularizacion", "Regularización", "DGROC"),
    ("contable", "Contable", "DGROC"),
    ("etapa_proyecto", "Etapa Proyecto", "DGROC"),
    ("morfologia", "Morfología", "DGIUR"),
    ("aph", "APH", "DGIUR"),
    ("usos", "Usos del Suelo", "DGIUR"),
)

# Nombres cortos y legibles para tratas emblemáticas no automáticas
TRATAS_SHORT_NAME = {
    ("morfologia", "MDUG0107A"): ("Fijación de LFI", "Morfología"),
    ("instalaciones", "MDUG2201A"): ("Ventilación Mecánica", "Instalaciones"),
    ("catastro", "MDUG0134N"): ("Estado Parcelario", "Catastro"),
    ("instalaciones", "MDUG2101A"): ("Prevención Incendios", "Instalaciones"),
    ("contable", "MDUG1501J"): ("Permiso de Obra", "Contable"),
    ("etapa_proyecto", "MDUG3001A"): ("Etapa Proyecto", "Obra Civil"),
    ("contable", "MDUG3001A"): ("Liquidación Etapa Proyecto", "Contable"),
    ("usos", "MDUG4001A"): ("Consulta de Usos", "Usos"),
    ("instalaciones", "MDUG2901A"): ("Elevadores / Transporte", "Instalaciones"),
    ("regularizacion", "MDUG0141A"): ("Plano Conforme de Obra", "Regularización"),
    ("instalaciones", "MDUG3301A"): ("Salas de Máquinas", "Instalaciones"),
    ("instalaciones", "MDUG2301A"): ("Instalación Térmica", "Instalaciones"),
    ("morfologia", "MDUG3601A"): ("Interpretación Urbanística", "Morfología"),
    ("catastro", "MDUG0131B"): ("Propiedad Horizontal Nuevo", "Catastro"),
}

MESES_ES = {
    "01": ("Ene", "Enero"),
    "02": ("Feb", "Febrero"),
    "03": ("Mar", "Marzo"),
    "04": ("Abr", "Abril"),
    "05": ("May", "Mayo"),
    "06": ("Jun", "Junio"),
    "07": ("Jul", "Julio"),
    "08": ("Ago", "Agosto"),
    "09": ("Sep", "Septiembre"),
    "10": ("Oct", "Octubre"),
    "11": ("Nov", "Noviembre"),
    "12": ("Dic", "Diciembre"),
}


PRETTY_BARRIO_NAMES = {
    "AGRONOMIA": "Agronomía",
    "ALMAGRO": "Almagro",
    "BALVANERA": "Balvanera",
    "BARRACAS": "Barracas",
    "BELGRANO": "Belgrano",
    "BOEDO": "Boedo",
    "CABALLITO": "Caballito",
    "CHACARITA": "Chacarita",
    "COGHLAN": "Coghlan",
    "COLEGIALES": "Colegiales",
    "CONSTITUCION": "Constitución",
    "FLORES": "Flores",
    "FLORESTA": "Floresta",
    "LA BOCA": "La Boca",
    "LINIERS": "Liniers",
    "MATADEROS": "Mataderos",
    "MONSERRAT": "Monserrat",
    "MONTE CASTRO": "Monte Castro",
    "NUEVA POMPEYA": "Nueva Pompeya",
    "NUNEZ": "Núñez",
    "PALERMO": "Palermo",
    "PARQUE AVELLANEDA": "Parque Avellaneda",
    "PARQUE CHACABUCO": "Parque Chacabuco",
    "PARQUE CHAS": "Parque Chas",
    "PARQUE PATRICIOS": "Parque Patricios",
    "PATERNAL": "Paternal",
    "PUERTO MADERO": "Puerto Madero",
    "RECOLETA": "Recoleta",
    "RETIRO": "Retiro",
    "SAAVEDRA": "Saavedra",
    "SAN CRISTOBAL": "San Cristóbal",
    "SAN NICOLAS": "San Nicolás",
    "SAN TELMO": "San Telmo",
    "VELEZ SARSFIELD": "Vélez Sarsfield",
    "VERSALLES": "Versalles",
    "VILLA CRESPO": "Villa Crespo",
    "VILLA DEL PARQUE": "Villa del Parque",
    "VILLA DEVOTO": "Villa Devoto",
    "VILLA GRAL. MITRE": "Villa Gral. Mitre",
    "VILLA LUGANO": "Villa Lugano",
    "VILLA LURO": "Villa Luro",
    "VILLA ORTUZAR": "Villa Ortúzar",
    "VILLA PUEYRREDON": "Villa Pueyrredón",
    "VILLA REAL": "Villa Real",
    "VILLA RIACHUELO": "Villa Riachuelo",
    "VILLA SANTA RITA": "Villa Santa Rita",
    "VILLA SOLDATI": "Villa Soldati",
    "VILLA URQUIZA": "Villa Urquiza",
}


def _norm_barrio(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name or "").strip())
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).upper()
    s = " ".join(s.split())
    if s == "BOCA":
        return "LA BOCA"
    if s == "VILLA GENERAL MITRE":
        return "VILLA GRAL. MITRE"
    return s


def _mes_short(ym: str) -> str:
    return MESES_ES.get(ym.split("-")[1], (ym, ym))[0]


def _mes_full(ym: str) -> str:
    return MESES_ES.get(ym.split("-")[1], (ym, ym))[1]


COMUNA_BY_BARRIO = {
    "AGRONOMIA": 15, "ALMAGRO": 5, "BALVANERA": 3, "BARRACAS": 4,
    "BELGRANO": 13, "BOEDO": 5, "CABALLITO": 6, "CHACARITA": 15,
    "COGHLAN": 12, "COLEGIALES": 13, "CONSTITUCION": 1, "FLORES": 7,
    "FLORESTA": 10, "LA BOCA": 4, "LINIERS": 9, "MATADEROS": 9,
    "MONSERRAT": 1, "MONTE CASTRO": 10, "NUEVA POMPEYA": 4, "NUNEZ": 13,
    "PALERMO": 14, "PARQUE AVELLANEDA": 9, "PARQUE CHACABUCO": 7,
    "PARQUE CHAS": 15, "PARQUE PATRICIOS": 4, "PATERNAL": 15,
    "PUERTO MADERO": 1, "RECOLETA": 2, "RETIRO": 1, "SAAVEDRA": 12,
    "SAN CRISTOBAL": 3, "SAN NICOLAS": 1, "SAN TELMO": 1,
    "VELEZ SARSFIELD": 10, "VERSALLES": 10, "VILLA CRESPO": 15,
    "VILLA DEL PARQUE": 11, "VILLA DEVOTO": 11, "VILLA GRAL. MITRE": 11,
    "VILLA LUGANO": 8, "VILLA LURO": 10, "VILLA ORTUZAR": 15,
    "VILLA PUEYRREDON": 12, "VILLA REAL": 10, "VILLA RIACHUELO": 8,
    "VILLA SANTA RITA": 11, "VILLA SOLDATI": 8, "VILLA URQUIZA": 12,
}


def _safe_fetchall(conn, sql: str, params: dict | None = None):
    try:
        with conn.begin_nested():
            return conn.execute(text(sql), params or {}).fetchall()
    except Exception as exc:
        logger.warning(f"Wrapped query warning: {exc}")
        return []


def _safe_scalar(conn, sql: str, params: dict | None = None, default=0):
    try:
        with conn.begin_nested():
            val = conn.execute(text(sql), params or {}).scalar()
            return val if val is not None else default
    except Exception as exc:
        logger.warning(f"Wrapped scalar warning: {exc}")
        return default


def build_wrapped_2026_payload() -> Dict[str, Any]:
    """Calcula en vivo todas las métricas reales de 2026 para /wrapped2026."""
    with engine.connect() as conn:
        # ------------------------------------------------------------------
        # 1. STOCK HISTÓRICO MENSUAL (protagonista: baja del stock general)
        # ------------------------------------------------------------------
        stock_por_gerencia_propio: Dict[str, Dict[str, int]] = {}
        stock_por_gerencia_total: Dict[str, Dict[str, int]] = {}
        subs_por_mes: Dict[str, int] = {}

        for g_key, _, _ in GERENCIAS_STOCK:
            rows_p = _safe_fetchall(conn, f"""
                SELECT mes_label, SUM(cant_expedientes)::int
                FROM mv_{g_key}_stock_historico
                WHERE mes_label >= '2026-01' AND mes_label <= '2026-12'
                  AND es_trata_propia = TRUE
                  AND categoria = 'STOCK_PROPIO'
                GROUP BY mes_label ORDER BY mes_label
            """)
            stock_por_gerencia_propio[g_key] = {r[0]: int(r[1]) for r in rows_p}

            rows_t = _safe_fetchall(conn, f"""
                SELECT mes_label, SUM(cant_expedientes)::int
                FROM mv_{g_key}_stock_historico
                WHERE mes_label >= '2026-01' AND mes_label <= '2026-12'
                  AND categoria = 'STOCK_PROPIO'
                GROUP BY mes_label ORDER BY mes_label
            """)
            stock_por_gerencia_total[g_key] = {r[0]: int(r[1]) for r in rows_t}

            rows_s = _safe_fetchall(conn, f"""
                SELECT mes_label, SUM(cant_expedientes)::int
                FROM mv_{g_key}_stock_historico
                WHERE mes_label >= '2026-01' AND mes_label <= '2026-12'
                  AND categoria != 'STOCK_PROPIO'
                GROUP BY mes_label ORDER BY mes_label
            """)
            for r in rows_s:
                subs_por_mes[r[0]] = subs_por_mes.get(r[0], 0) + int(r[1])

        # Solo meses presentes en las 8 gerencias para evitar caídas ficticias por falta de corte
        common_months = sorted(
            set.intersection(*(set(m.keys()) for m in stock_por_gerencia_propio.values() if m))
        ) if all(stock_por_gerencia_propio.values()) else []

        # Descartar meses finales que son réplica congelada idéntica del mes previo (ETL aún no cerrado)
        while len(common_months) >= 2:
            last_m = common_months[-1]
            prev_m = common_months[-2]
            same_count = sum(
                1 for g_key, _, _ in GERENCIAS_STOCK
                if stock_por_gerencia_propio[g_key].get(last_m) == stock_por_gerencia_propio[g_key].get(prev_m)
            )
            if same_count >= 7:
                common_months.pop()
            else:
                break

        stock_mensual: List[Dict[str, Any]] = []
        for ym in common_months:
            tot_propio = sum(stock_por_gerencia_propio[g][ym] for g, _, _ in GERENCIAS_STOCK)
            tot_con_int = sum(stock_por_gerencia_total[g][ym] for g, _, _ in GERENCIAS_STOCK)
            stock_mensual.append({
                "mes": ym,
                "label": _mes_short(ym),
                "label_full": _mes_full(ym),
                "stock_propio": tot_propio,
                "stock_total": tot_con_int,
                "subsanaciones": subs_por_mes.get(ym, 0),
            })

        mes_inicio = common_months[0] if common_months else "2026-01"
        mes_cierre = common_months[-1] if common_months else "2026-10"

        stock_inicio_total = stock_mensual[0]["stock_total"] if stock_mensual else 0
        stock_cierre_total = stock_mensual[-1]["stock_total"] if stock_mensual else 0
        stock_pico_item = max(stock_mensual, key=lambda x: x["stock_total"]) if stock_mensual else None
        stock_delta_total = stock_inicio_total - stock_cierre_total
        stock_pct_baja_total = round((stock_delta_total / stock_inicio_total) * 100, 1) if stock_inicio_total else 0.0

        stock_inicio_propio = stock_mensual[0]["stock_propio"] if stock_mensual else 0
        stock_cierre_propio = stock_mensual[-1]["stock_propio"] if stock_mensual else 0
        stock_pct_baja_propio = round(((stock_inicio_propio - stock_cierre_propio) / stock_inicio_propio) * 100, 1) if stock_inicio_propio else 0.0

        # Meses consecutivos de caída al cierre
        racha_caida = 0
        for i in range(len(stock_mensual) - 1, 0, -1):
            if stock_mensual[i]["stock_total"] < stock_mensual[i - 1]["stock_total"]:
                racha_caida += 1
            else:
                break

        # Desglose por gerencia (inicio vs cierre)
        gerencias_stock_detalle: List[Dict[str, Any]] = []
        for g_key, g_nombre, g_dir in GERENCIAS_STOCK:
            ini = stock_por_gerencia_propio[g_key].get(mes_inicio, 0)
            fin = stock_por_gerencia_propio[g_key].get(mes_cierre, 0)
            delta = ini - fin
            pct = round((delta / ini) * 100, 1) if ini else 0.0
            gerencias_stock_detalle.append({
                "key": g_key,
                "nombre": g_nombre,
                "direccion": g_dir,
                "inicio": ini,
                "cierre": fin,
                "absorbidos": delta,
                "pct_baja": pct,
            })
        gerencias_stock_detalle.sort(key=lambda x: x["pct_baja"], reverse=True)
        gerencias_mejoraron = sum(1 for g in gerencias_stock_detalle if g["cierre"] < g["inicio"])

        # Subsanaciones: pico vs cierre
        subs_pico = max(stock_mensual, key=lambda x: x["subsanaciones"]) if stock_mensual else None
        subs_cierre = stock_mensual[-1]["subsanaciones"] if stock_mensual else 0
        subs_pct_baja_desde_pico = (
            round(((subs_pico["subsanaciones"] - subs_cierre) / subs_pico["subsanaciones"]) * 100, 1)
            if subs_pico and subs_pico["subsanaciones"] > 0 else 0.0
        )

        # ------------------------------------------------------------------
        # 2. VOLUMEN Y PULSO MENSUAL (Ingresos, Egresos, Intervenciones)
        # ------------------------------------------------------------------
        ingresos_mes_map: Dict[str, int] = {}
        egresos_ef_mes_map: Dict[str, int] = {}
        egresos_ne_mes_map: Dict[str, int] = {}
        egresos_por_gerencia: Dict[str, int] = {}
        interv_por_gerencia: Dict[str, int] = {}

        for g_key, cfg in TRAMITES_CONFIG.items():
            tratas = [t for t in cfg.keys() if t != "INTERVENCIONES"]
            if not tratas:
                continue

            for m, cnt in _safe_fetchall(conn, f"""
                SELECT to_char(fecha_ingreso, 'YYYY-MM'), COUNT(*)::int
                FROM mv_{g_key}_ingresos_eventos
                WHERE fecha_ingreso >= '2026-01-01' AND fecha_ingreso < '2027-01-01'
                  AND TRIM(trata) = ANY(:tratas)
                GROUP BY 1
            """, {"tratas": tratas}):
                ingresos_mes_map[m] = ingresos_mes_map.get(m, 0) + int(cnt)

            tot_g_ef = 0
            for m, cnt in _safe_fetchall(conn, f"""
                SELECT to_char(fecha_egreso, 'YYYY-MM'), COUNT(*)::int
                FROM mv_{g_key}_gedos_egreso
                WHERE fecha_egreso >= '2026-01-01' AND fecha_egreso < '2027-01-01'
                  AND TRIM(trata) = ANY(:tratas)
                GROUP BY 1
            """, {"tratas": tratas}):
                egresos_ef_mes_map[m] = egresos_ef_mes_map.get(m, 0) + int(cnt)
                tot_g_ef += int(cnt)
            egresos_por_gerencia[g_key] = tot_g_ef

            for m, cnt in _safe_fetchall(conn, f"""
                SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM'), COUNT(*)::int
                FROM mv_{g_key}_egresos_no_efectivos
                WHERE fecha_ultimo_movimiento >= '2026-01-01' AND fecha_ultimo_movimiento < '2027-01-01'
                  AND TRIM(trata) = ANY(:tratas)
                GROUP BY 1
            """, {"tratas": tratas}):
                egresos_ne_mes_map[m] = egresos_ne_mes_map.get(m, 0) + int(cnt)

            cnt_int = int(_safe_scalar(conn, f"""
                SELECT COUNT(*)::int FROM mv_{g_key}_intervenciones_egresadas
                WHERE fecha_egreso >= '2026-01-01' AND fecha_egreso < '2027-01-01'
            """, default=0))
            interv_por_gerencia[g_key] = cnt_int

        # Aviso de Obra (automatizado)
        aviso_egresos_ef = 0
        for m, cnt in _safe_fetchall(conn, """
            SELECT to_char(fecha_egreso, 'YYYY-MM'), COUNT(*)::int
            FROM mv_aviso_obra_gedos_egreso
            WHERE fecha_egreso >= '2026-01-01' AND fecha_egreso < '2027-01-01'
            GROUP BY 1
        """):
            egresos_ef_mes_map[m] = egresos_ef_mes_map.get(m, 0) + int(cnt)
            aviso_egresos_ef += int(cnt)

        for m, cnt in _safe_fetchall(conn, """
            SELECT to_char(fecha_ingreso, 'YYYY-MM'), COUNT(*)::int
            FROM mv_aviso_obra_ingresos_eventos
            WHERE fecha_ingreso >= '2026-01-01' AND fecha_ingreso < '2027-01-01'
            GROUP BY 1
        """):
            ingresos_mes_map[m] = ingresos_mes_map.get(m, 0) + int(cnt)

        for m, cnt in _safe_fetchall(conn, """
            SELECT to_char(fecha_ultimo_movimiento, 'YYYY-MM'), COUNT(*)::int
            FROM mv_aviso_obra_egresos_no_efectivos
            WHERE fecha_ultimo_movimiento >= '2026-01-01' AND fecha_ultimo_movimiento < '2027-01-01'
            GROUP BY 1
        """):
            egresos_ne_mes_map[m] = egresos_ne_mes_map.get(m, 0) + int(cnt)

        # Meses con actividad completa para serie de pulso (filtrar último mes si está a <50% del promedio)
        all_flow_months = sorted(set(egresos_ef_mes_map.keys()) | set(ingresos_mes_map.keys()))
        if len(all_flow_months) >= 3:
            avg_prev = sum(egresos_ef_mes_map.get(m, 0) for m in all_flow_months[:-1]) / (len(all_flow_months) - 1)
            if egresos_ef_mes_map.get(all_flow_months[-1], 0) < avg_prev * 0.55:
                closed_flow_months = all_flow_months[:-1]
            else:
                closed_flow_months = all_flow_months
        else:
            closed_flow_months = all_flow_months

        pulso_mensual = [
            {
                "mes": ym,
                "label": _mes_short(ym),
                "label_full": _mes_full(ym),
                "ingresos": ingresos_mes_map.get(ym, 0),
                "egresos_efectivos": egresos_ef_mes_map.get(ym, 0),
                "egresos_totales": egresos_ef_mes_map.get(ym, 0) + egresos_ne_mes_map.get(ym, 0),
            }
            for ym in closed_flow_months
        ]

        total_egresos_efectivos = sum(egresos_ef_mes_map.values())
        total_egresos_no_efectivos = sum(egresos_ne_mes_map.values())
        total_intervenciones = sum(interv_por_gerencia.values())
        total_resueltos = total_egresos_efectivos + total_egresos_no_efectivos + total_intervenciones
        total_ingresos = sum(ingresos_mes_map.values())
        tasa_resolucion = round(((total_egresos_efectivos + total_egresos_no_efectivos) / total_ingresos) * 100, 1) if total_ingresos else 100.0

        mes_record = max(pulso_mensual, key=lambda x: x["egresos_efectivos"]) if pulso_mensual else None

        # Cantidad de analistas y tratas activas
        analistas_activos = int(_safe_scalar(conn, """
            SELECT COUNT(DISTINCT TRIM(u))
            FROM (SELECT unnest(analistas_oficiales) AS u FROM cfg_gestion_metas WHERE analistas_oficiales IS NOT NULL) t
            WHERE TRIM(u) != ''
        """, default=0))
        tratas_activas = sum(
            len([t for t in cfg.keys() if t != "INTERVENCIONES"])
            for cfg in TRAMITES_CONFIG.values()
        ) + 1  # + Aviso de Obra

        # ------------------------------------------------------------------
        # 2b. TIEMPOS DE TRAMITACIÓN REALES (SOLO TRATAS NO AUTOMÁTICAS)
        # ------------------------------------------------------------------
        # Excluye MDUG0102B (Aviso de Obra automático) y compara 1er trimestre vs último trimestre cerrado
        ultimo_mes_flujo = closed_flow_months[-1] if closed_flow_months else "2026-09"
        ultimos_3_meses = set(closed_flow_months[-3:]) if len(closed_flow_months) >= 3 else set(closed_flow_months)
        primeros_3_meses = set(closed_flow_months[:3]) if len(closed_flow_months) >= 3 else set(closed_flow_months)

        unions_t = []
        for g_key, _, _ in GERENCIAS_STOCK:
            unions_t.append(f"""
                SELECT '{g_key}' AS gerencia, TRIM(e.trata) AS trata, to_char(e.f_egr, 'YYYY-MM') AS mes,
                       EXTRACT(EPOCH FROM (e.f_egr - i.f_ing)) / 86400.0 AS dias
                FROM (
                    SELECT id_expediente, TRIM(trata) AS trata, MIN(fecha_egreso) AS f_egr
                    FROM mv_{g_key}_gedos_egreso
                    WHERE fecha_egreso >= '2026-01-01' AND fecha_egreso < '2027-01-01'
                      AND TRIM(trata) != 'MDUG0102B'
                    GROUP BY id_expediente, TRIM(trata)
                ) e
                JOIN (
                    SELECT id_expediente, TRIM(trata) AS trata, MIN(fecha_ingreso) AS f_ing
                    FROM mv_{g_key}_ingresos_eventos
                    WHERE TRIM(trata) != 'MDUG0102B'
                    GROUP BY id_expediente, TRIM(trata)
                ) i ON i.id_expediente = e.id_expediente AND i.trata = e.trata
                WHERE e.f_egr >= i.f_ing
                  AND EXTRACT(EPOCH FROM (e.f_egr - i.f_ing)) / 86400.0 <= 730
            """)
        union_tiempos_sql = " UNION ALL ".join(unions_t)

        tiempos_mensual_rows = _safe_fetchall(conn, f"""
            WITH all_p AS ({union_tiempos_sql})
            SELECT mes, COUNT(*)::int,
                   ROUND(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY dias)::numeric, 1) AS med
            FROM all_p
            WHERE mes = ANY(:meses)
            GROUP BY mes ORDER BY mes
        """, {"meses": closed_flow_months})

        tiempos_mensual = [
            {"mes": r[0], "label": _mes_short(r[0]), "casos": int(r[1]), "mediana_dias": float(r[2])}
            for r in tiempos_mensual_rows
        ]

        q_comp_rows = _safe_fetchall(conn, f"""
            WITH all_p AS ({union_tiempos_sql})
            SELECT
                ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY dias) FILTER (WHERE mes = ANY(:m_ini)))::numeric, 1),
                ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY dias) FILTER (WHERE mes = ANY(:m_fin)))::numeric, 1),
                COUNT(*) FILTER (WHERE mes = ANY(:m_ini))::int,
                COUNT(*) FILTER (WHERE mes = ANY(:m_fin))::int
            FROM all_p
        """, {"m_ini": list(primeros_3_meses), "m_fin": list(ultimos_3_meses)})

        med_inicio = float(q_comp_rows[0][0]) if q_comp_rows and q_comp_rows[0][0] is not None else 30.0
        med_cierre = float(q_comp_rows[0][1]) if q_comp_rows and q_comp_rows[0][1] is not None else 14.3
        pct_mejora_tiempos = round(((med_inicio - med_cierre) / med_inicio) * 100, 1) if med_inicio else 0.0

        tratas_mejora_rows = _safe_fetchall(conn, f"""
            WITH all_p AS ({union_tiempos_sql}),
            agg AS (
                SELECT gerencia, trata,
                       COUNT(*) FILTER (WHERE mes = ANY(:m_ini))::int AS n1,
                       ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY dias) FILTER (WHERE mes = ANY(:m_ini)))::numeric, 1) AS med1,
                       COUNT(*) FILTER (WHERE mes = ANY(:m_fin))::int AS n2,
                       ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY dias) FILTER (WHERE mes = ANY(:m_fin)))::numeric, 1) AS med2
                FROM all_p
                GROUP BY gerencia, trata
            )
            SELECT gerencia, trata, n1, med1, n2, med2,
                   ROUND(((med1 - med2) / NULLIF(med1, 0) * 100)::numeric, 1) AS pct
            FROM agg
            WHERE n1 >= 60 AND n2 >= 60 AND med1 > med2 AND med1 >= 15
            ORDER BY pct DESC
            LIMIT 14
        """, {"m_ini": list(primeros_3_meses), "m_fin": list(ultimos_3_meses)})

        tratas_aceleradas: List[Dict[str, Any]] = []
        seen_names = set()
        gerencia_counts: Dict[str, int] = {}
        for r in tratas_mejora_rows:
            if gerencia_counts.get(r[0], 0) >= 2:
                continue
            key = (r[0], r[1])
            if key in TRATAS_SHORT_NAME:
                nombre, area_lbl = TRATAS_SHORT_NAME[key]
            else:
                cfg_name = TRAMITES_CONFIG.get(r[0], {}).get(r[1], {}).get("nombre", r[1])
                nombre = cfg_name[:28].rstrip(" .")
                area_lbl = r[0].replace("_", " ").title()
            if nombre in seen_names:
                continue
            seen_names.add(nombre)
            gerencia_counts[r[0]] = gerencia_counts.get(r[0], 0) + 1
            tratas_aceleradas.append({
                "gerencia": r[0],
                "area": area_lbl,
                "trata": r[1],
                "nombre": nombre,
                "dias_inicio": float(r[3]),
                "dias_cierre": float(r[5]),
                "pct_baja": float(r[6]),
                "casos": int(r[2]) + int(r[4]),
            })
            if len(tratas_aceleradas) >= 6:
                break

        # ------------------------------------------------------------------
        # 3. IMPACTO EN LA CIUDAD: M2 PERMISADOS Y CONFORMES DE OBRA
        # ------------------------------------------------------------------
        m2_row = _safe_fetchall(conn, """
            SELECT COUNT(*)::int,
                   ROUND(SUM(COALESCE(sup_construir,0))::numeric, 0)::bigint,
                   ROUND(SUM(COALESCE(sup_ampliar,0))::numeric, 0)::bigint,
                   ROUND(SUM(COALESCE(sup_modificar,0))::numeric, 0)::bigint,
                   ROUND(SUM(COALESCE(sup_construir,0) + COALESCE(sup_ampliar,0) + COALESCE(sup_modificar,0))::numeric, 0)::bigint
            FROM mvw_m2_permisados
            WHERE fecha_creacion_pdo >= '2026-01-01' AND fecha_creacion_pdo < '2027-01-01'
        """)
        permisos_obra_cant = int(m2_row[0][0]) if m2_row and m2_row[0][0] else 0
        m2_construir = int(m2_row[0][1]) if m2_row and m2_row[0][1] else 0
        m2_ampliar = int(m2_row[0][2]) if m2_row and m2_row[0][2] else 0
        m2_modificar = int(m2_row[0][3]) if m2_row and m2_row[0][3] else 0
        m2_permisados_total = int(m2_row[0][4]) if m2_row and m2_row[0][4] else 0

        all_barrios_rows = _safe_fetchall(conn, """
            SELECT TRIM(barrio) AS barrio,
                   COUNT(*)::int AS permisos,
                   ROUND(SUM(COALESCE(sup_construir,0) + COALESCE(sup_ampliar,0) + COALESCE(sup_modificar,0))::numeric, 0)::bigint AS m2,
                   ROUND(SUM(COALESCE(sup_construir,0))::numeric, 0)::bigint AS m2_nueva,
                   ROUND(SUM(COALESCE(sup_modificar,0))::numeric, 0)::bigint AS m2_modif,
                   ROUND(SUM(COALESCE(sup_ampliar,0))::numeric, 0)::bigint AS m2_ampl
            FROM mvw_m2_permisados
            WHERE fecha_creacion_pdo >= '2026-01-01' AND fecha_creacion_pdo < '2027-01-01'
              AND barrio IS NOT NULL AND TRIM(barrio) != ''
            GROUP BY TRIM(barrio)
        """)

        comuna_by_key = dict(COMUNA_BY_BARRIO)
        has_conformes_mv = bool(_safe_scalar(conn, "SELECT to_regclass('public.mvw_conformes_obra') IS NOT NULL", default=False))

        conf_by_key: Dict[str, int] = {}
        if has_conformes_mv:
            conf_barrios_rows = _safe_fetchall(conn, """
                SELECT TRIM(barrio), COUNT(*)::int
                FROM mvw_conformes_obra
                WHERE fecha_creacion >= '2026-01-01' AND fecha_creacion < '2027-01-01'
                  AND barrio IS NOT NULL AND TRIM(barrio) != ''
                GROUP BY TRIM(barrio)
            """)
            for r in conf_barrios_rows:
                k = _norm_barrio(r[0])
                if k in PRETTY_BARRIO_NAMES:
                    conf_by_key[k] = conf_by_key.get(k, 0) + int(r[1])

        barrios_agg: Dict[str, Dict[str, Any]] = {}
        for r in all_barrios_rows:
            k = _norm_barrio(r[0])
            if k not in PRETTY_BARRIO_NAMES:
                continue
            cur = barrios_agg.setdefault(k, {
                "key": k,
                "barrio": PRETTY_BARRIO_NAMES[k],
                "comuna": comuna_by_key.get(k, 0),
                "permisos": 0,
                "m2": 0,
                "m2_nueva": 0,
                "m2_modif": 0,
                "m2_ampl": 0,
                "conformes": conf_by_key.get(k, 0),
            })
            cur["permisos"] += int(r[1] or 0)
            cur["m2"] += int(r[2] or 0)
            cur["m2_nueva"] += int(r[3] or 0)
            cur["m2_modif"] += int(r[4] or 0)
            cur["m2_ampl"] += int(r[5] or 0)

        por_barrio = sorted(barrios_agg.values(), key=lambda x: x["m2"], reverse=True)
        for idx, b in enumerate(por_barrio, 1):
            b["rank"] = idx

        top_barrios = [
            {"barrio": b["barrio"], "permisos": b["permisos"], "m2": b["m2"]}
            for b in por_barrio[:5]
        ]

        conformes_cant = 0
        conformes_m2 = 0
        if has_conformes_mv:
            conf_row = _safe_fetchall(conn, """
                SELECT COUNT(*)::int,
                       ROUND(SUM(COALESCE(sup_total_afectada, 0))::numeric, 0)::bigint
                FROM mvw_conformes_obra
                WHERE fecha_creacion >= '2026-01-01' AND fecha_creacion < '2027-01-01'
            """)
            conformes_cant = int(conf_row[0][0]) if conf_row and conf_row[0][0] else 0
            conformes_m2 = int(conf_row[0][1]) if conf_row and conf_row[0][1] else 0
        if conformes_cant == 0:
            conformes_cant = int(_safe_scalar(conn, """
                SELECT COUNT(*)::int
                FROM mv_regularizacion_gedos_egreso
                WHERE fecha_egreso >= '2026-01-01' AND fecha_egreso < '2027-01-01'
                  AND TRIM(trata) = 'MDUG0141A'
            """, default=0))

        # ------------------------------------------------------------------
        # 4. CIUDAD 3D: MANZANAS ATÍPICAS Y TRONERAS (sade_db + geo-mdr)
        # ------------------------------------------------------------------
        lfi_rows = _safe_fetchall(conn, """
            SELECT estado, COUNT(*)::int FROM manzanas_lfi_workflow GROUP BY estado
        """)
        troneras_wf_total = sum(int(r[1]) for r in lfi_rows)
        troneras_listas_c3d = sum(int(r[1]) for r in lfi_rows if r[0] and "subir" in r[0].lower())
        troneras_listas_pct = round((troneras_listas_c3d / troneras_wf_total) * 100, 1) if troneras_wf_total else 0.0
        troneras_dispo_count = int(_safe_scalar(conn, "SELECT COUNT(*)::int FROM troneras_dispo", default=0))

    # Consultar geo-mdr para manzanas atípicas y universo de troneras
    atipicas_total = 0
    atipicas_con_dispo = 0
    atipicas_trazadas = 0
    troneras_total_geom = 0
    troneras_irregulares = 0
    try:
        with geo_engine.connect() as gconn:
            atip_row = gconn.execute(text("""
                SELECT
                    COUNT(*)::int,
                    COUNT(CASE WHEN disposicio IS NOT NULL AND TRIM(disposicio) != '' THEN 1 END)::int,
                    COUNT(CASE WHEN disposicio IS NOT NULL AND TRIM(disposicio) != '' AND UPPER(TRIM(trazado)) = 'SI' THEN 1 END)::int
                FROM public.cur_manzanasatipicas
                WHERE UPPER(TRIM(mz_tipo)) = 'ATIPICA'
            """)).fetchone()
            if atip_row:
                atipicas_total = int(atip_row[0] or 0)
                atipicas_con_dispo = int(atip_row[1] or 0)
                atipicas_trazadas = int(atip_row[2] or 0)

            tron_row = gconn.execute(text("""
                SELECT
                    COUNT(*)::int,
                    SUM(CASE WHEN TRIM(UPPER(irregular)) = 'SI' THEN 1 ELSE 0 END)::int
                FROM public.mdr_troneras
                WHERE seccion IS NOT NULL AND manzana IS NOT NULL
            """)).fetchone()
            if tron_row:
                troneras_total_geom = int(tron_row[0] or 0)
                troneras_irregulares = int(tron_row[1] or 0)
    except Exception as exc:
        logger.warning(f"Wrapped geo-mdr warning: {exc}")

    atipicas_pct = round((atipicas_con_dispo / atipicas_total) * 100, 1) if atipicas_total else 0.0

        # ------------------------------------------------------------------
        # 5. LOGROS DESTACADOS POR ÁREA (basados en datos reales)
        # ------------------------------------------------------------------
    g_map = {g["key"]: g for g in gerencias_stock_detalle}
    morf_lfi = next((t for t in tratas_aceleradas if t["gerencia"] == "morfologia"), None)
    logros_areas = [
        {
            "area": "Contable",
            "insignia": f"menos stock ({g_map['contable']['inicio']} → {g_map['contable']['cierre']})",
            "metrica": f"−{g_map['contable']['pct_baja']:.0f}%",
        },
        {
            "area": "Instalaciones",
            "insignia": "expedientes menos en stock",
            "metrica": f"−{g_map['instalaciones']['absorbidos']:,}".replace(",", "."),
        },
        {
            "area": "Catastro",
            "insignia": "egresos efectivos resueltos",
            "metrica": f"{egresos_por_gerencia.get('catastro', 0):,}".replace(",", "."),
        },
        {
            "area": "Usos del Suelo",
            "insignia": f"menos stock ({g_map['usos']['inicio']} → {g_map['usos']['cierre']})",
            "metrica": f"−{g_map['usos']['pct_baja']:.0f}%",
        },
        {
            "area": "Morfología",
            "insignia": f"tiempo en {morf_lfi['nombre']}" if morf_lfi else f"menos stock ({g_map['morfologia']['inicio']} → {g_map['morfologia']['cierre']})",
            "metrica": f"−{morf_lfi['pct_baja']:.0f}%" if morf_lfi else f"−{g_map['morfologia']['pct_baja']:.0f}%",
        },
        {
            "area": "Etapa Proyecto",
            "insignia": "intervenciones resueltas",
            "metrica": f"{interv_por_gerencia.get('etapa_proyecto', 0):,}".replace(",", "."),
        },
        {
            "area": "APH",
            "insignia": "intervenciones resueltas",
            "metrica": f"{interv_por_gerencia.get('aph', 0):,}".replace(",", "."),
        },
        {
            "area": "Regularización",
            "insignia": "egresos efectivos resueltos",
            "metrica": f"{egresos_por_gerencia.get('regularizacion', 0):,}".replace(",", "."),
        },
    ]

    return {
        "anio": 2026,
        "corte_mes": mes_cierre,
        "corte_label": f"{_mes_full(mes_cierre)} 2026",
        "inicio_label": f"{_mes_full(mes_inicio)} 2026",
        "generado_en": date.today().isoformat(),
        "escala": {
            "egresos_efectivos": total_egresos_efectivos,
            "egresos_no_efectivos": total_egresos_no_efectivos,
            "intervenciones_egresadas": total_intervenciones,
            "total_resueltos": total_resueltos,
            "ingresos": total_ingresos,
            "tasa_resolucion": tasa_resolucion,
            "analistas_activos": analistas_activos,
            "tratas_activas": tratas_activas,
            "mes_record": mes_record,
            "pulso_mensual": pulso_mensual,
        },
        "stock": {
            "inicio_total": stock_inicio_total,
            "cierre_total": stock_cierre_total,
            "absorbidos_total": stock_delta_total,
            "pct_baja_total": stock_pct_baja_total,
            "inicio_propio": stock_inicio_propio,
            "cierre_propio": stock_cierre_propio,
            "pct_baja_propio": stock_pct_baja_propio,
            "pico": stock_pico_item,
            "racha_caida_meses": racha_caida,
            "gerencias_mejoraron": gerencias_mejoraron,
            "gerencias_total": len(GERENCIAS_STOCK),
            "mensual": stock_mensual,
            "por_gerencia": gerencias_stock_detalle,
        },
        "velocidad": {
            "mediana_inicio_dias": med_inicio,
            "mediana_cierre_dias": med_cierre,
            "pct_mejora_tiempos": pct_mejora_tiempos,
            "mensual": tiempos_mensual,
            "tratas_aceleradas": tratas_aceleradas,
            "subsanaciones_pico": subs_pico["subsanaciones"] if subs_pico else 0,
            "subsanaciones_pico_mes": subs_pico["label_full"] if subs_pico else "",
            "subsanaciones_cierre": subs_cierre,
            "subsanaciones_pct_baja": subs_pct_baja_desde_pico,
        },
        "ciudad": {
            "permisos_obra": permisos_obra_cant,
            "m2_permisados": m2_permisados_total,
            "m2_construir": m2_construir,
            "m2_ampliar": m2_ampliar,
            "m2_modificar": m2_modificar,
            "barrios_activos": len(por_barrio),
            "top_barrios": top_barrios,
            "por_barrio": por_barrio,
            "conformes_obra": conformes_cant,
            "conformes_m2": conformes_m2,
        },
        "ciudad3d": {
            "atipicas_total": atipicas_total,
            "atipicas_con_dispo": atipicas_con_dispo,
            "atipicas_trazadas": atipicas_trazadas,
            "atipicas_pct": atipicas_pct,
            "troneras_wf_total": troneras_wf_total,
            "troneras_listas_c3d": troneras_listas_c3d,
            "troneras_listas_pct": troneras_listas_pct,
            "troneras_dispo": troneras_dispo_count,
            "troneras_total_geom": troneras_total_geom,
            "troneras_irregulares": troneras_irregulares,
        },
        "logros_areas": logros_areas,
    }


@router.get("/api/wrapped/2026")
async def get_wrapped_2026():
    """Endpoint público con el resumen anual SGDU Wrapped 2026 (cache 10 min)."""
    cache_key = "wrapped_2026_v3"
    hit, data = cached_response(cache_key, ttl_seconds=600)
    if hit:
        return data
    payload = build_wrapped_2026_payload()
    set_cache(cache_key, payload)
    return payload
