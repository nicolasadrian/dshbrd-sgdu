/* ==========================================================================
   SGDU Wrapped 2026 — Fresh Kinetic Controller + Animate UI Primitives
   Zero Prev/Next Buttons · Tap / Swipe / Wheel / Keyboard · Real Data API
   ========================================================================== */
import {
  playSlidingNumber,
  initSplittingText,
  initSwappingText,
  syncSwappingTexts,
  initBubbleBackground,
  moveGlideIndicator,
  bindRippleEffect,
  bindMagneticEffect,
  emitParticleBurst
} from './animatePrimitives.js';
import { CABA_BARRIOS_GEO, CABA_VIEWBOX } from './cabaBarriosGeo.js';

const FALLBACK_DATA = {
  "anio": 2026,
  "corte_mes": "2026-12",
  "corte_label": "Diciembre 2026",
  "inicio_label": "Enero 2026",
  "generado_en": "2026-12-28",
  "escala": {
    "egresos_efectivos": 57329,
    "egresos_no_efectivos": 34465,
    "intervenciones_egresadas": 20355,
    "total_resueltos": 112149,
    "ingresos": 85047,
    "tasa_resolucion": 107.9,
    "analistas_activos": 306,
    "tratas_activas": 64,
    "mes_record": {
      "mes": "2026-09",
      "label": "Sep",
      "label_full": "Septiembre",
      "ingresos": 8859,
      "egresos_efectivos": 5941,
      "egresos_totales": 9778
    },
    "pulso_mensual": [
      {
        "mes": "2026-01",
        "label": "Ene",
        "label_full": "Enero",
        "ingresos": 6114,
        "egresos_efectivos": 4293,
        "egresos_totales": 6738
      },
      {
        "mes": "2026-02",
        "label": "Feb",
        "label_full": "Febrero",
        "ingresos": 5241,
        "egresos_efectivos": 3684,
        "egresos_totales": 5552
      },
      {
        "mes": "2026-03",
        "label": "Mar",
        "label_full": "Marzo",
        "ingresos": 6714,
        "egresos_efectivos": 4312,
        "egresos_totales": 6450
      },
      {
        "mes": "2026-04",
        "label": "Abr",
        "label_full": "Abril",
        "ingresos": 7217,
        "egresos_efectivos": 4876,
        "egresos_totales": 7569
      },
      {
        "mes": "2026-05",
        "label": "May",
        "label_full": "Mayo",
        "ingresos": 6993,
        "egresos_efectivos": 4380,
        "egresos_totales": 7698
      },
      {
        "mes": "2026-06",
        "label": "Jun",
        "label_full": "Junio",
        "ingresos": 8027,
        "egresos_efectivos": 4964,
        "egresos_totales": 9275
      },
      {
        "mes": "2026-07",
        "label": "Jul",
        "label_full": "Julio",
        "ingresos": 7089,
        "egresos_efectivos": 5025,
        "egresos_totales": 8014
      },
      {
        "mes": "2026-08",
        "label": "Ago",
        "label_full": "Agosto",
        "ingresos": 7774,
        "egresos_efectivos": 5535,
        "egresos_totales": 8284
      },
      {
        "mes": "2026-09",
        "label": "Sep",
        "label_full": "Septiembre",
        "ingresos": 8859,
        "egresos_efectivos": 5941,
        "egresos_totales": 9778
      },
      {
        "mes": "2026-10",
        "label": "Oct",
        "label_full": "Octubre",
        "ingresos": 8353,
        "egresos_efectivos": 5380,
        "egresos_totales": 8454
      },
      {
        "mes": "2026-11",
        "label": "Nov",
        "label_full": "Noviembre",
        "ingresos": 7329,
        "egresos_efectivos": 4854,
        "egresos_totales": 7610
      },
      {
        "mes": "2026-12",
        "label": "Dic",
        "label_full": "Diciembre",
        "ingresos": 5337,
        "egresos_efectivos": 4085,
        "egresos_totales": 6372
      }
    ]
  },
  "stock": {
    "inicio_total": 10145,
    "cierre_total": 3931,
    "absorbidos_total": 6214,
    "pct_baja_total": 61.3,
    "inicio_propio": 8080,
    "cierre_propio": 3645,
    "pct_baja_propio": 54.9,
    "pico": {
      "mes": "2026-03",
      "label": "Mar",
      "label_full": "Marzo",
      "stock_propio": 8452,
      "stock_total": 10182,
      "subsanaciones": 989
    },
    "racha_caida_meses": 9,
    "gerencias_mejoraron": 8,
    "gerencias_total": 8,
    "mensual": [
      {
        "mes": "2026-01",
        "label": "Ene",
        "label_full": "Enero",
        "stock_propio": 8080,
        "stock_total": 10145,
        "subsanaciones": 843
      },
      {
        "mes": "2026-02",
        "label": "Feb",
        "label_full": "Febrero",
        "stock_propio": 7840,
        "stock_total": 9686,
        "subsanaciones": 876
      },
      {
        "mes": "2026-03",
        "label": "Mar",
        "label_full": "Marzo",
        "stock_propio": 8452,
        "stock_total": 10182,
        "subsanaciones": 989
      },
      {
        "mes": "2026-04",
        "label": "Abr",
        "label_full": "Abril",
        "stock_propio": 8254,
        "stock_total": 9921,
        "subsanaciones": 1370
      },
      {
        "mes": "2026-05",
        "label": "May",
        "label_full": "Mayo",
        "stock_propio": 6551,
        "stock_total": 7962,
        "subsanaciones": 2742
      },
      {
        "mes": "2026-06",
        "label": "Jun",
        "label_full": "Junio",
        "stock_propio": 5578,
        "stock_total": 6921,
        "subsanaciones": 2631
      },
      {
        "mes": "2026-07",
        "label": "Jul",
        "label_full": "Julio",
        "stock_propio": 5223,
        "stock_total": 6386,
        "subsanaciones": 2770
      },
      {
        "mes": "2026-08",
        "label": "Ago",
        "label_full": "Agosto",
        "stock_propio": 4963,
        "stock_total": 5843,
        "subsanaciones": 2385
      },
      {
        "mes": "2026-09",
        "label": "Sep",
        "label_full": "Septiembre",
        "stock_propio": 4407,
        "stock_total": 5121,
        "subsanaciones": 2059
      },
      {
        "mes": "2026-10",
        "label": "Oct",
        "label_full": "Octubre",
        "stock_propio": 4478,
        "stock_total": 5002,
        "subsanaciones": 1852
      },
      {
        "mes": "2026-11",
        "label": "Nov",
        "label_full": "Noviembre",
        "stock_propio": 4488,
        "stock_total": 4826,
        "subsanaciones": 1776
      },
      {
        "mes": "2026-12",
        "label": "Dic",
        "label_full": "Diciembre",
        "stock_propio": 3645,
        "stock_total": 3931,
        "subsanaciones": 1780
      }
    ],
    "por_gerencia": [
      {
        "key": "morfologia",
        "nombre": "Morfología",
        "direccion": "DGIUR",
        "inicio": 412,
        "cierre": 70,
        "absorbidos": 342,
        "pct_baja": 83.0
      },
      {
        "key": "usos",
        "nombre": "Usos del Suelo",
        "direccion": "DGIUR",
        "inicio": 610,
        "cierre": 144,
        "absorbidos": 466,
        "pct_baja": 76.4
      },
      {
        "key": "aph",
        "nombre": "APH",
        "direccion": "DGIUR",
        "inicio": 40,
        "cierre": 11,
        "absorbidos": 29,
        "pct_baja": 72.5
      },
      {
        "key": "contable",
        "nombre": "Contable",
        "direccion": "DGROC",
        "inicio": 520,
        "cierre": 222,
        "absorbidos": 298,
        "pct_baja": 57.3
      },
      {
        "key": "instalaciones",
        "nombre": "Instalaciones",
        "direccion": "DGROC",
        "inicio": 2933,
        "cierre": 1329,
        "absorbidos": 1604,
        "pct_baja": 54.7
      },
      {
        "key": "etapa_proyecto",
        "nombre": "Etapa Proyecto",
        "direccion": "DGROC",
        "inicio": 747,
        "cierre": 343,
        "absorbidos": 404,
        "pct_baja": 54.1
      },
      {
        "key": "catastro",
        "nombre": "Catastro",
        "direccion": "DGROC",
        "inicio": 2338,
        "cierre": 1143,
        "absorbidos": 1195,
        "pct_baja": 51.1
      },
      {
        "key": "regularizacion",
        "nombre": "Regularización",
        "direccion": "DGROC",
        "inicio": 480,
        "cierre": 383,
        "absorbidos": 97,
        "pct_baja": 20.2
      }
    ]
  },
  "velocidad": {
    "mediana_inicio_dias": 29.9,
    "mediana_cierre_dias": 18.1,
    "pct_mejora_tiempos": 39.5,
    "mensual": [
      {
        "mes": "2026-01",
        "label": "Ene",
        "casos": 3334,
        "mediana_dias": 38.5
      },
      {
        "mes": "2026-02",
        "label": "Feb",
        "casos": 3029,
        "mediana_dias": 26.6
      },
      {
        "mes": "2026-03",
        "label": "Mar",
        "casos": 3419,
        "mediana_dias": 26.6
      },
      {
        "mes": "2026-04",
        "label": "Abr",
        "casos": 3859,
        "mediana_dias": 25.6
      },
      {
        "mes": "2026-05",
        "label": "May",
        "casos": 3465,
        "mediana_dias": 22.8
      },
      {
        "mes": "2026-06",
        "label": "Jun",
        "casos": 3865,
        "mediana_dias": 21.0
      },
      {
        "mes": "2026-07",
        "label": "Jul",
        "casos": 4036,
        "mediana_dias": 19.8
      },
      {
        "mes": "2026-08",
        "label": "Ago",
        "casos": 4522,
        "mediana_dias": 12.0
      },
      {
        "mes": "2026-09",
        "label": "Sep",
        "casos": 4781,
        "mediana_dias": 14.7
      },
      {
        "mes": "2026-10",
        "label": "Oct",
        "casos": 4298,
        "mediana_dias": 15.8
      },
      {
        "mes": "2026-11",
        "label": "Nov",
        "casos": 3778,
        "mediana_dias": 22.9
      },
      {
        "mes": "2026-12",
        "label": "Dic",
        "casos": 3267,
        "mediana_dias": 15.8
      }
    ],
    "tratas_aceleradas": [
      {
        "gerencia": "instalaciones",
        "area": "Instalaciones",
        "trata": "MDUG2901A",
        "nombre": "Elevadores / Transporte",
        "dias_inicio": 125.8,
        "dias_cierre": 56.0,
        "pct_baja": 55.5,
        "casos": 472
      },
      {
        "gerencia": "instalaciones",
        "area": "Instalaciones",
        "trata": "MDUG2101A",
        "nombre": "Prevención Incendios",
        "dias_inicio": 91.5,
        "dias_cierre": 43.6,
        "pct_baja": 52.3,
        "casos": 531
      },
      {
        "gerencia": "usos",
        "area": "Usos",
        "trata": "MDUG4001A",
        "nombre": "Consulta de Usos",
        "dias_inicio": 94.9,
        "dias_cierre": 47.0,
        "pct_baja": 50.5,
        "casos": 353
      },
      {
        "gerencia": "catastro",
        "area": "Catastro",
        "trata": "MDUG0134N",
        "nombre": "Estado Parcelario",
        "dias_inicio": 46.0,
        "dias_cierre": 27.9,
        "pct_baja": 39.3,
        "casos": 4566
      },
      {
        "gerencia": "catastro",
        "area": "Catastro",
        "trata": "MDUG0115B",
        "nombre": "Plano de Mensura Particular",
        "dias_inicio": 137.6,
        "dias_cierre": 85.9,
        "pct_baja": 37.6,
        "casos": 185
      },
      {
        "gerencia": "contable",
        "area": "Contable",
        "trata": "MDUG3001A",
        "nombre": "Liquidación Etapa Proyecto",
        "dias_inicio": 45.9,
        "dias_cierre": 29.2,
        "pct_baja": 36.4,
        "casos": 882
      }
    ],
    "subsanaciones_pico": 2770,
    "subsanaciones_pico_mes": "Julio",
    "subsanaciones_cierre": 1780,
    "subsanaciones_pct_baja": 35.7
  },
  "ciudad": {
    "permisos_obra": 2191,
    "m2_permisados": 3081106,
    "m2_construir": 1710215,
    "m2_ampliar": 366955,
    "m2_modificar": 1003936,
    "barrios_activos": 48,
    "top_barrios": [
      {
        "barrio": "Palermo",
        "permisos": 198,
        "m2": 409091
      },
      {
        "barrio": "Núñez",
        "permisos": 101,
        "m2": 333244
      },
      {
        "barrio": "Belgrano",
        "permisos": 103,
        "m2": 204158
      },
      {
        "barrio": "Villa Devoto",
        "permisos": 163,
        "m2": 194689
      },
      {
        "barrio": "Saavedra",
        "permisos": 112,
        "m2": 188573
      }
    ],
    "por_barrio": [
      {
        "key": "PALERMO",
        "barrio": "Palermo",
        "comuna": 14,
        "permisos": 198,
        "m2": 409091,
        "m2_nueva": 222837,
        "m2_modif": 168991,
        "m2_ampl": 17263,
        "conformes": 0,
        "rank": 1
      },
      {
        "key": "NUNEZ",
        "barrio": "Núñez",
        "comuna": 13,
        "permisos": 101,
        "m2": 333244,
        "m2_nueva": 150318,
        "m2_modif": 69087,
        "m2_ampl": 113839,
        "conformes": 0,
        "rank": 2
      },
      {
        "key": "BELGRANO",
        "barrio": "Belgrano",
        "comuna": 13,
        "permisos": 103,
        "m2": 204158,
        "m2_nueva": 109894,
        "m2_modif": 86906,
        "m2_ampl": 7358,
        "conformes": 0,
        "rank": 3
      },
      {
        "key": "VILLA DEVOTO",
        "barrio": "Villa Devoto",
        "comuna": 11,
        "permisos": 163,
        "m2": 194689,
        "m2_nueva": 88752,
        "m2_modif": 99654,
        "m2_ampl": 6283,
        "conformes": 0,
        "rank": 4
      },
      {
        "key": "SAAVEDRA",
        "barrio": "Saavedra",
        "comuna": 12,
        "permisos": 112,
        "m2": 188573,
        "m2_nueva": 80380,
        "m2_modif": 80557,
        "m2_ampl": 27636,
        "conformes": 0,
        "rank": 5
      },
      {
        "key": "CABALLITO",
        "barrio": "Caballito",
        "comuna": 6,
        "permisos": 109,
        "m2": 182242,
        "m2_nueva": 116161,
        "m2_modif": 49652,
        "m2_ampl": 16429,
        "conformes": 0,
        "rank": 6
      },
      {
        "key": "PUERTO MADERO",
        "barrio": "Puerto Madero",
        "comuna": 1,
        "permisos": 3,
        "m2": 152274,
        "m2_nueva": 94760,
        "m2_modif": 54257,
        "m2_ampl": 3257,
        "conformes": 0,
        "rank": 7
      },
      {
        "key": "VILLA URQUIZA",
        "barrio": "Villa Urquiza",
        "comuna": 12,
        "permisos": 139,
        "m2": 124847,
        "m2_nueva": 93344,
        "m2_modif": 24433,
        "m2_ampl": 7070,
        "conformes": 0,
        "rank": 8
      },
      {
        "key": "COLEGIALES",
        "barrio": "Colegiales",
        "comuna": 13,
        "permisos": 58,
        "m2": 83036,
        "m2_nueva": 47890,
        "m2_modif": 31965,
        "m2_ampl": 3182,
        "conformes": 0,
        "rank": 9
      },
      {
        "key": "BALVANERA",
        "barrio": "Balvanera",
        "comuna": 3,
        "permisos": 29,
        "m2": 82647,
        "m2_nueva": 34818,
        "m2_modif": 41835,
        "m2_ampl": 5995,
        "conformes": 0,
        "rank": 10
      },
      {
        "key": "ALMAGRO",
        "barrio": "Almagro",
        "comuna": 5,
        "permisos": 63,
        "m2": 81588,
        "m2_nueva": 39053,
        "m2_modif": 29026,
        "m2_ampl": 13509,
        "conformes": 0,
        "rank": 11
      },
      {
        "key": "VILLA CRESPO",
        "barrio": "Villa Crespo",
        "comuna": 15,
        "permisos": 69,
        "m2": 81416,
        "m2_nueva": 58333,
        "m2_modif": 18974,
        "m2_ampl": 4109,
        "conformes": 0,
        "rank": 12
      },
      {
        "key": "FLORES",
        "barrio": "Flores",
        "comuna": 7,
        "permisos": 91,
        "m2": 77562,
        "m2_nueva": 51076,
        "m2_modif": 11427,
        "m2_ampl": 15060,
        "conformes": 0,
        "rank": 13
      },
      {
        "key": "VILLA LURO",
        "barrio": "Villa Luro",
        "comuna": 10,
        "permisos": 46,
        "m2": 54298,
        "m2_nueva": 22403,
        "m2_modif": 5273,
        "m2_ampl": 26622,
        "conformes": 0,
        "rank": 14
      },
      {
        "key": "RECOLETA",
        "barrio": "Recoleta",
        "comuna": 2,
        "permisos": 31,
        "m2": 51754,
        "m2_nueva": 34559,
        "m2_modif": 12298,
        "m2_ampl": 4896,
        "conformes": 0,
        "rank": 15
      },
      {
        "key": "VILLA DEL PARQUE",
        "barrio": "Villa del Parque",
        "comuna": 11,
        "permisos": 68,
        "m2": 50324,
        "m2_nueva": 38134,
        "m2_modif": 10605,
        "m2_ampl": 1585,
        "conformes": 0,
        "rank": 16
      },
      {
        "key": "VILLA ORTUZAR",
        "barrio": "Villa Ortúzar",
        "comuna": 15,
        "permisos": 33,
        "m2": 49387,
        "m2_nueva": 40299,
        "m2_modif": 8581,
        "m2_ampl": 506,
        "conformes": 0,
        "rank": 17
      },
      {
        "key": "MATADEROS",
        "barrio": "Mataderos",
        "comuna": 9,
        "permisos": 69,
        "m2": 45135,
        "m2_nueva": 35515,
        "m2_modif": 4432,
        "m2_ampl": 5189,
        "conformes": 0,
        "rank": 18
      },
      {
        "key": "MONSERRAT",
        "barrio": "Monserrat",
        "comuna": 1,
        "permisos": 13,
        "m2": 44680,
        "m2_nueva": 24466,
        "m2_modif": 12203,
        "m2_ampl": 8011,
        "conformes": 0,
        "rank": 19
      },
      {
        "key": "CHACARITA",
        "barrio": "Chacarita",
        "comuna": 15,
        "permisos": 27,
        "m2": 43952,
        "m2_nueva": 18209,
        "m2_modif": 21196,
        "m2_ampl": 4547,
        "conformes": 0,
        "rank": 20
      },
      {
        "key": "SAN NICOLAS",
        "barrio": "San Nicolás",
        "comuna": 1,
        "permisos": 12,
        "m2": 35824,
        "m2_nueva": 6258,
        "m2_modif": 18345,
        "m2_ampl": 11221,
        "conformes": 0,
        "rank": 21
      },
      {
        "key": "VILLA PUEYRREDON",
        "barrio": "Villa Pueyrredón",
        "comuna": 12,
        "permisos": 56,
        "m2": 35777,
        "m2_nueva": 30864,
        "m2_modif": 2133,
        "m2_ampl": 2780,
        "conformes": 0,
        "rank": 22
      },
      {
        "key": "MONTE CASTRO",
        "barrio": "Monte Castro",
        "comuna": 10,
        "permisos": 35,
        "m2": 34378,
        "m2_nueva": 8271,
        "m2_modif": 3336,
        "m2_ampl": 22770,
        "conformes": 0,
        "rank": 23
      },
      {
        "key": "PARQUE CHACABUCO",
        "barrio": "Parque Chacabuco",
        "comuna": 7,
        "permisos": 32,
        "m2": 29970,
        "m2_nueva": 14468,
        "m2_modif": 11815,
        "m2_ampl": 3687,
        "conformes": 0,
        "rank": 24
      },
      {
        "key": "NUEVA POMPEYA",
        "barrio": "Nueva Pompeya",
        "comuna": 4,
        "permisos": 13,
        "m2": 27680,
        "m2_nueva": 22582,
        "m2_modif": 4450,
        "m2_ampl": 648,
        "conformes": 0,
        "rank": 25
      },
      {
        "key": "LINIERS",
        "barrio": "Liniers",
        "comuna": 9,
        "permisos": 52,
        "m2": 25765,
        "m2_nueva": 18497,
        "m2_modif": 5396,
        "m2_ampl": 1872,
        "conformes": 0,
        "rank": 26
      },
      {
        "key": "BOEDO",
        "barrio": "Boedo",
        "comuna": 5,
        "permisos": 23,
        "m2": 25354,
        "m2_nueva": 19312,
        "m2_modif": 5474,
        "m2_ampl": 567,
        "conformes": 0,
        "rank": 27
      },
      {
        "key": "PARQUE CHAS",
        "barrio": "Parque Chas",
        "comuna": 15,
        "permisos": 18,
        "m2": 23396,
        "m2_nueva": 6702,
        "m2_modif": 15947,
        "m2_ampl": 748,
        "conformes": 0,
        "rank": 28
      },
      {
        "key": "RETIRO",
        "barrio": "Retiro",
        "comuna": 1,
        "permisos": 6,
        "m2": 23235,
        "m2_nueva": 0,
        "m2_modif": 21993,
        "m2_ampl": 1242,
        "conformes": 0,
        "rank": 29
      },
      {
        "key": "VILLA SOLDATI",
        "barrio": "Villa Soldati",
        "comuna": 8,
        "permisos": 6,
        "m2": 21482,
        "m2_nueva": 21053,
        "m2_modif": 265,
        "m2_ampl": 163,
        "conformes": 0,
        "rank": 30
      },
      {
        "key": "FLORESTA",
        "barrio": "Floresta",
        "comuna": 10,
        "permisos": 24,
        "m2": 20187,
        "m2_nueva": 6201,
        "m2_modif": 5848,
        "m2_ampl": 8138,
        "conformes": 0,
        "rank": 31
      },
      {
        "key": "BARRACAS",
        "barrio": "Barracas",
        "comuna": 4,
        "permisos": 14,
        "m2": 19510,
        "m2_nueva": 13323,
        "m2_modif": 4651,
        "m2_ampl": 1536,
        "conformes": 0,
        "rank": 32
      },
      {
        "key": "VILLA SANTA RITA",
        "barrio": "Villa Santa Rita",
        "comuna": 11,
        "permisos": 29,
        "m2": 18987,
        "m2_nueva": 13652,
        "m2_modif": 4771,
        "m2_ampl": 564,
        "conformes": 0,
        "rank": 33
      },
      {
        "key": "COGHLAN",
        "barrio": "Coghlan",
        "comuna": 12,
        "permisos": 25,
        "m2": 18489,
        "m2_nueva": 9460,
        "m2_modif": 8531,
        "m2_ampl": 498,
        "conformes": 0,
        "rank": 34
      },
      {
        "key": "VILLA RIACHUELO",
        "barrio": "Villa Riachuelo",
        "comuna": 8,
        "permisos": 14,
        "m2": 17902,
        "m2_nueva": 15965,
        "m2_modif": 1442,
        "m2_ampl": 494,
        "conformes": 0,
        "rank": 35
      },
      {
        "key": "LA BOCA",
        "barrio": "La Boca",
        "comuna": 4,
        "permisos": 8,
        "m2": 17096,
        "m2_nueva": 8494,
        "m2_modif": 5587,
        "m2_ampl": 3016,
        "conformes": 0,
        "rank": 36
      },
      {
        "key": "SAN CRISTOBAL",
        "barrio": "San Cristóbal",
        "comuna": 3,
        "permisos": 10,
        "m2": 15303,
        "m2_nueva": 7377,
        "m2_modif": 1942,
        "m2_ampl": 5985,
        "conformes": 0,
        "rank": 37
      },
      {
        "key": "CONSTITUCION",
        "barrio": "Constitución",
        "comuna": 1,
        "permisos": 10,
        "m2": 13347,
        "m2_nueva": 6357,
        "m2_modif": 6755,
        "m2_ampl": 234,
        "conformes": 0,
        "rank": 38
      },
      {
        "key": "VILLA LUGANO",
        "barrio": "Villa Lugano",
        "comuna": 8,
        "permisos": 19,
        "m2": 13286,
        "m2_nueva": 4395,
        "m2_modif": 7422,
        "m2_ampl": 1469,
        "conformes": 0,
        "rank": 39
      },
      {
        "key": "VILLA GRAL. MITRE",
        "barrio": "Villa Gral. Mitre",
        "comuna": 11,
        "permisos": 26,
        "m2": 12373,
        "m2_nueva": 6706,
        "m2_modif": 4421,
        "m2_ampl": 1245,
        "conformes": 0,
        "rank": 40
      },
      {
        "key": "SAN TELMO",
        "barrio": "San Telmo",
        "comuna": 1,
        "permisos": 7,
        "m2": 11623,
        "m2_nueva": 1883,
        "m2_modif": 9263,
        "m2_ampl": 477,
        "conformes": 0,
        "rank": 41
      },
      {
        "key": "AGRONOMIA",
        "barrio": "Agronomía",
        "comuna": 15,
        "permisos": 23,
        "m2": 11479,
        "m2_nueva": 9224,
        "m2_modif": 1264,
        "m2_ampl": 991,
        "conformes": 0,
        "rank": 42
      },
      {
        "key": "VELEZ SARSFIELD",
        "barrio": "Vélez Sarsfield",
        "comuna": 10,
        "permisos": 21,
        "m2": 9442,
        "m2_nueva": 7213,
        "m2_modif": 1102,
        "m2_ampl": 1126,
        "conformes": 0,
        "rank": 43
      },
      {
        "key": "PARQUE PATRICIOS",
        "barrio": "Parque Patricios",
        "comuna": 4,
        "permisos": 13,
        "m2": 6343,
        "m2_nueva": 1019,
        "m2_modif": 4921,
        "m2_ampl": 402,
        "conformes": 0,
        "rank": 44
      },
      {
        "key": "PATERNAL",
        "barrio": "Paternal",
        "comuna": 15,
        "permisos": 17,
        "m2": 6171,
        "m2_nueva": 4496,
        "m2_modif": 630,
        "m2_ampl": 1046,
        "conformes": 0,
        "rank": 45
      },
      {
        "key": "PARQUE AVELLANEDA",
        "barrio": "Parque Avellaneda",
        "comuna": 9,
        "permisos": 13,
        "m2": 5446,
        "m2_nueva": 4476,
        "m2_modif": 588,
        "m2_ampl": 382,
        "conformes": 0,
        "rank": 46
      },
      {
        "key": "VERSALLES",
        "barrio": "Versalles",
        "comuna": 10,
        "permisos": 8,
        "m2": 4045,
        "m2_nueva": 3424,
        "m2_modif": 316,
        "m2_ampl": 305,
        "conformes": 0,
        "rank": 47
      },
      {
        "key": "VILLA REAL",
        "barrio": "Villa Real",
        "comuna": 10,
        "permisos": 13,
        "m2": 3874,
        "m2_nueva": 2752,
        "m2_modif": 635,
        "m2_ampl": 487,
        "conformes": 0,
        "rank": 48
      }
    ],
    "conformes_obra": 1008,
    "conformes_m2": 0
  },
  "ciudad3d": {
    "atipicas_total": 5681,
    "atipicas_con_dispo": 5079,
    "atipicas_trazadas": 2558,
    "atipicas_pct": 89.4,
    "troneras_wf_total": 4252,
    "troneras_listas_c3d": 3195,
    "troneras_listas_pct": 75.1,
    "troneras_dispo": 2886,
    "troneras_total_geom": 22893,
    "troneras_irregulares": 6135
  },
  "logros_areas": [
    {
      "area": "Contable",
      "insignia": "menos stock (520 → 222)",
      "metrica": "−57%"
    },
    {
      "area": "Instalaciones",
      "insignia": "expedientes menos en stock",
      "metrica": "−1.604"
    },
    {
      "area": "Catastro",
      "insignia": "egresos efectivos resueltos",
      "metrica": "29.415"
    },
    {
      "area": "Usos del Suelo",
      "insignia": "menos stock (610 → 144)",
      "metrica": "−76%"
    },
    {
      "area": "Morfología",
      "insignia": "menos stock (412 → 70)",
      "metrica": "−83%"
    },
    {
      "area": "Etapa Proyecto",
      "insignia": "intervenciones resueltas",
      "metrica": "2.820"
    },
    {
      "area": "APH",
      "insignia": "intervenciones resueltas",
      "metrica": "2.554"
    },
    {
      "area": "Regularización",
      "insignia": "egresos efectivos resueltos",
      "metrica": "2.542"
    }
  ]
};

const fmtInt = (n) => Math.round(Number(n || 0)).toLocaleString('es-AR');
const fmtDec = (n, d = 1) => Number(n || 0).toLocaleString('es-AR', { minimumFractionDigits: d, maximumFractionDigits: d });
const fmtM2Short = (m2) => `${fmtDec(m2 / 1_000_000, 2)} M`;
const fmtCompactM2 = (m2) => m2 >= 1_000_000 ? `${fmtDec(m2 / 1_000_000, 2)} M` : `${Math.round(m2 / 1000)}k`;
const prefersReducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

let wrappedData = FALLBACK_DATA;
let currentSlide = 0;
let selectedStockIdx = 0;
let stockPtsCache = [];
let stockChartWidth = 960;
let stockPlayTimer = null;
let barriosDataMap = new Map();
let barriosTopKeys = [];
let cabaStoryStage = -2; // -1 = toda la ciudad, 0..4 = top 5 barrio index
let lastTouchNavTs = 0;

let isPlaying = !prefersReducedMotion();
let progressRaf = null;
let elapsedMs = 0;
let lastFrameTs = 0;
let activeCounters = [];

const appEl = document.getElementById('wrapped-app');
const slides = Array.from(document.querySelectorAll('.slide'));
const progressTrack = document.getElementById('progress-track');
const counterEl = document.getElementById('slide-counter');
const btnPlayToggle = document.getElementById('btn-play-toggle');
const iconPause = document.getElementById('icon-pause');
const iconPlay = document.getElementById('icon-play');

/* ==========================================================================
   COUNTERS
   ========================================================================== */
function cancelCounters() {
  activeCounters.forEach((id) => cancelAnimationFrame(id));
  activeCounters = [];
  clearInterval(stockPlayTimer);
  stockPlayTimer = null;
}

function animateNumber(el, from, to, duration, formatter, delay = 70) {
  if (!el) return;
  if (prefersReducedMotion()) {
    el.textContent = formatter(to);
    return;
  }
  el.textContent = formatter(from);
  const startAt = performance.now() + delay;

  function step(now) {
    if (now < startAt) {
      activeCounters.push(requestAnimationFrame(step));
      return;
    }
    const t = Math.min(1, (now - startAt) / duration);
    const eased = t === 1 ? 1 : 1 - Math.pow(2, -10 * t);
    el.textContent = formatter(from + (to - from) * eased);
    if (t < 1) activeCounters.push(requestAnimationFrame(step));
    else el.textContent = formatter(to);
  }
  activeCounters.push(requestAnimationFrame(step));
}

/* ==========================================================================
   STORIES PROGRESS & AUTO-ADVANCE
   ========================================================================== */
function buildProgressSegments() {
  progressTrack.innerHTML = '';
  slides.forEach((_, idx) => {
    const seg = document.createElement('button');
    seg.type = 'button';
    seg.className = 'progress-seg';
    seg.setAttribute('role', 'tab');
    seg.setAttribute('aria-label', `Pantalla ${idx + 1}`);
    seg.innerHTML = '<span class="progress-fill"></span>';
    seg.addEventListener('click', (e) => { e.stopPropagation(); goToSlide(idx); });
    progressTrack.appendChild(seg);
  });
}

function updatePlayIcon() {
  iconPause.style.display = isPlaying ? 'block' : 'none';
  iconPlay.style.display = isPlaying ? 'none' : 'block';
  btnPlayToggle.setAttribute('aria-label', isPlaying ? 'Pausar' : 'Reanudar');
}

const THEME_HEX = {
  blue: '#0076bb',
  navy: '#004571',
  sky: '#009fe3',
  emerald: '#047857',
  yellow: '#FFD700',
  'split-c3d': '#004571'
};
let wakeLockSentinel = null;
let autoFullscreenTried = false;

const isMobileViewport = () =>
  window.matchMedia('(max-width: 1024px) and (pointer: coarse)').matches ||
  ('ontouchstart' in window && window.innerWidth <= 1024);

const isFullscreenActive = () =>
  Boolean(document.fullscreenElement || document.webkitFullscreenElement);

const supportsFullscreen = () =>
  Boolean(
    document.fullscreenEnabled ||
    document.webkitFullscreenEnabled ||
    document.documentElement?.requestFullscreen ||
    document.documentElement?.webkitRequestFullscreen
  );

async function requestScreenWakeLock() {
  if (!('wakeLock' in navigator) || document.visibilityState !== 'visible') return;
  if (wakeLockSentinel && !wakeLockSentinel.released) return;
  try {
    wakeLockSentinel = await navigator.wakeLock.request('screen');
    wakeLockSentinel.addEventListener('release', () => {
      wakeLockSentinel = null;
    });
  } catch {
    // Algunos navegadores bloquean Wake Lock sin gesto previo o en modo ahorro
  }
}

async function releaseScreenWakeLock() {
  if (!wakeLockSentinel) return;
  try {
    await wakeLockSentinel.release();
  } catch {}
  wakeLockSentinel = null;
}

function syncWakeLock() {
  const duration = Number(slides[currentSlide]?.dataset.duration || 0);
  if (isPlaying && duration > 0 && document.visibilityState === 'visible') {
    requestScreenWakeLock();
  } else {
    releaseScreenWakeLock();
  }
}

async function enterFullscreen() {
  if (isFullscreenActive()) return;
  const el = document.documentElement;
  try {
    if (el.requestFullscreen) {
      await el.requestFullscreen({ navigationUI: 'hide' });
    } else if (el.webkitRequestFullscreen) {
      el.webkitRequestFullscreen();
    }
  } catch {
    // iOS Safari o políticas del navegador pueden no permitir Fullscreen API
  }
}

async function exitFullscreen() {
  if (!isFullscreenActive()) return;
  try {
    if (document.exitFullscreen) await document.exitFullscreen();
    else if (document.webkitExitFullscreen) document.webkitExitFullscreen();
  } catch {}
}

function updateFullscreenIcon() {
  const btn = document.getElementById('btn-fullscreen');
  const icEnter = document.getElementById('icon-fs-enter');
  const icExit = document.getElementById('icon-fs-exit');
  if (!btn) return;
  const active = isFullscreenActive();
  if (icEnter) icEnter.style.display = active ? 'none' : 'block';
  if (icExit) icExit.style.display = active ? 'block' : 'none';
  btn.setAttribute('aria-label', active ? 'Salir de pantalla completa' : 'Pantalla completa');
  btn.title = active ? 'Salir de pantalla completa' : 'Pantalla completa';
}

function maybeEnterMobileFullscreen() {
  if (autoFullscreenTried || !isMobileViewport() || isFullscreenActive()) return;
  autoFullscreenTried = true;
  enterFullscreen();
}

function setPlaying(nextState) {
  isPlaying = nextState;
  updatePlayIcon();
  if (isPlaying) {
    lastFrameTs = performance.now();
    scheduleProgressTick();
  } else if (progressRaf) {
    cancelAnimationFrame(progressRaf);
    progressRaf = null;
  }
  syncWakeLock();
}

function scheduleProgressTick() {
  if (progressRaf) cancelAnimationFrame(progressRaf);
  const duration = Number(slides[currentSlide]?.dataset.duration || 0);
  const seg = progressTrack.children[currentSlide];
  const fill = seg?.querySelector('.progress-fill');

  if (!duration || !isPlaying) {
    if (fill && !duration) fill.style.transform = 'scaleX(1)';
    return;
  }

  lastFrameTs = performance.now();
  function tick(now) {
    if (!isPlaying) return;
    const delta = now - lastFrameTs;
    lastFrameTs = now;
    elapsedMs += delta;
    const ratio = Math.min(1, elapsedMs / duration);
    if (fill) fill.style.transform = `scaleX(${ratio.toFixed(4)})`;

    if (currentSlide === 5) {
      syncCabaStoryTimeline(elapsedMs, duration);
    }

    if (ratio >= 1) {
      if (currentSlide < slides.length - 1) goToSlide(currentSlide + 1);
      else setPlaying(false);
      return;
    }
    progressRaf = requestAnimationFrame(tick);
  }
  progressRaf = requestAnimationFrame(tick);
}

/* ==========================================================================
   SLIDE NAVIGATION & PER-SLIDE CHOREOGRAPHY
   ========================================================================== */
function goToSlide(nextIdx) {
  const clamped = Math.max(0, Math.min(slides.length - 1, nextIdx));
  const activeSlide = slides[clamped];

  currentSlide = clamped;
  elapsedMs = 0;
  cancelCounters();

  slides.forEach((s, i) => {
    s.classList.remove('is-active', 'is-prev');
    if (i < currentSlide) s.classList.add('is-prev');
    if (i === currentSlide) {
      void s.offsetWidth;
      s.classList.add('is-active');
      s.scrollTop = 0;
    }
  });

  const themeKey = activeSlide.dataset.theme || 'blue';
  appEl.dataset.theme = themeKey;
  appEl.dataset.slide = String(currentSlide);
  const metaTheme = document.getElementById('meta-theme-color');
  if (metaTheme && THEME_HEX[themeKey]) {
    metaTheme.setAttribute('content', THEME_HEX[themeKey]);
    document.body.style.backgroundColor = THEME_HEX[themeKey];
  }

  const segs = Array.from(progressTrack.children);
  segs.forEach((seg, i) => {
    const fill = seg.querySelector('.progress-fill');
    seg.classList.toggle('is-done', i < currentSlide);
    seg.setAttribute('aria-selected', i === currentSlide ? 'true' : 'false');
    if (fill) {
      if (i < currentSlide) fill.style.transform = 'scaleX(1)';
      else if (i > currentSlide) fill.style.transform = 'scaleX(0)';
      else fill.style.transform = isPlaying && Number(activeSlide.dataset.duration) > 0 ? 'scaleX(0)' : 'scaleX(1)';
    }
  });

  counterEl.textContent = `${currentSlide + 1}/${slides.length}`;

  runSlideChoreography(currentSlide);
  syncSwappingTexts(activeSlide);
  scheduleProgressTick();
  syncWakeLock();
}

function animateSvgRing(id, pct, radius = 52) {
  const el = document.getElementById(id);
  if (!el) return;
  const c = 2 * Math.PI * radius;
  el.style.transition = 'none';
  el.style.strokeDashoffset = String(c);
  void el.getBoundingClientRect();
  el.style.transition = '';
  const target = c * (1 - Math.min(100, Math.max(0, pct)) / 100);
  requestAnimationFrame(() => { el.style.strokeDashoffset = String(target); });
}

function runSlideChoreography(idx) {
  const { escala, stock, velocidad, ciudad, ciudad3d } = wrappedData;

  if (idx === 1) {
    playSlidingNumber(document.getElementById('s2-total'), fmtInt(escala.total_resueltos), { staggerMs: 54, baseDelayMs: 40 });
    playSlidingNumber(document.getElementById('s2-tasa'), `${fmtDec(escala.tasa_resolucion, 1)}%`, { staggerMs: 42, baseDelayMs: 140, extraSpins: 0 });
    playSlidingNumber(document.getElementById('s2-efectivos'), fmtInt(escala.egresos_efectivos), { staggerMs: 38, baseDelayMs: 210, extraSpins: 0 });
    playSlidingNumber(document.getElementById('s2-analistas'), fmtInt(escala.analistas_activos), { staggerMs: 45, baseDelayMs: 280, extraSpins: 0 });
  }

  if (idx === 2) {
    playSlidingNumber(document.getElementById('s3-pct'), `−${fmtDec(stock.pct_baja_total, 1)}%`, { staggerMs: 62, baseDelayMs: 60 });
    if (stockPtsCache.length) {
      if (prefersReducedMotion()) {
        selectStockMonth(stockPtsCache.length - 1, stockPtsCache);
      } else {
        let step = 0;
        selectStockMonth(0, stockPtsCache);
        stockPlayTimer = setInterval(() => {
          step++;
          if (step >= stockPtsCache.length) {
            clearInterval(stockPlayTimer);
            stockPlayTimer = null;
            if (currentSlide === 2) {
              emitParticleBurst(document.getElementById('s3-pct'), ['#004571', '#FFFFFF', '#009fe3'], 16);
            }
            return;
          }
          selectStockMonth(step, stockPtsCache);
        }, 105);
      }
    }
  }

  if (idx === 3) {
    playSlidingNumber(document.getElementById('s4-absorbidos'), `−${fmtInt(stock.inicio_propio - stock.cierre_propio)}`, { staggerMs: 55, baseDelayMs: 60 });
    document.querySelectorAll('.g-pct[data-target-pct]').forEach((el, i) => {
      const target = Number(el.dataset.targetPct || 0);
      animateNumber(el, 0, target, 820, (v) => `−${Math.round(v)}%`, 160 + i * 50);
    });
  }

  if (idx === 4) {
    playSlidingNumber(document.getElementById('s5-tiempos-pct'), `−${fmtDec(velocidad.pct_mejora_tiempos || 52.3, 1)}%`, { staggerMs: 58, baseDelayMs: 50 });
    playSlidingNumber(document.getElementById('s5-subs-pct'), `−${fmtDec(velocidad.subsanaciones_pct_baja, 1)}%`, { staggerMs: 45, baseDelayMs: 180, extraSpins: 0 });
    document.querySelectorAll('.tt-pct[data-target-pct]').forEach((el, i) => {
      const target = Number(el.dataset.targetPct || 0);
      animateNumber(el, 0, target, 820, (v) => `−${Math.round(v)}%`, 180 + i * 55);
    });
  }

  if (idx === 5) {
    playSlidingNumber(document.getElementById('s6-m2-exact'), fmtInt(ciudad.m2_permisados), { staggerMs: 44, baseDelayMs: 50 });
    playSlidingNumber(document.getElementById('s6-permisos-inline'), fmtInt(ciudad.permisos_obra), { staggerMs: 40, baseDelayMs: 160, extraSpins: 0 });
    playSlidingNumber(document.getElementById('s6-conformes'), fmtInt(ciudad.conformes_obra), { staggerMs: 45, baseDelayMs: 220, extraSpins: 0 });
    const activos = ciudad.barrios_activos || (ciudad.por_barrio?.length) || 48;
    playSlidingNumber(document.getElementById('s6-barrios-activos'), `${activos}/48`, { staggerMs: 42, baseDelayMs: 270, extraSpins: 0 });

    cabaStoryStage = -2;
    if (prefersReducedMotion()) {
      applyCabaStoryStage(0);
    } else {
      applyCabaStoryStage(-1);
    }
  }

  if (idx === 6 && ciudad3d) {
    playSlidingNumber(document.getElementById('s7-atip-dispo'), fmtInt(ciudad3d.atipicas_con_dispo), { staggerMs: 52, baseDelayMs: 60 });
    playSlidingNumber(document.getElementById('s7-tron-listas'), fmtInt(ciudad3d.troneras_listas_c3d), { staggerMs: 52, baseDelayMs: 130 });
    animateNumber(document.getElementById('s7-atip-trazadas'), 0, ciudad3d.atipicas_trazadas, 840, fmtInt, 160);
    animateNumber(document.getElementById('s7-atip-total'), 0, ciudad3d.atipicas_total, 840, fmtInt, 210);
    animateNumber(document.getElementById('s7-tron-dispo'), 0, ciudad3d.troneras_dispo, 840, fmtInt, 210);
    animateNumber(document.getElementById('s7-tron-total'), 0, ciudad3d.troneras_total_geom, 840, fmtInt, 260);
  }

  if (idx === 7) {
    playSlidingNumber(document.getElementById('p-stock'), `−${fmtDec(stock.pct_baja_total, 1)}%`, { staggerMs: 48, baseDelayMs: 50 });
    playSlidingNumber(document.getElementById('p-tiempos'), `−${fmtDec(velocidad.pct_mejora_tiempos || 52.3, 1)}%`, { staggerMs: 48, baseDelayMs: 140 });
    playSlidingNumber(document.getElementById('p-resueltos'), fmtInt(escala.total_resueltos), { staggerMs: 42, baseDelayMs: 220 });
    playSlidingNumber(document.getElementById('p-m2'), `${fmtM2Short(ciudad.m2_permisados)} m²`, { staggerMs: 42, baseDelayMs: 300 });
  }

  if (idx === 8) {
    setTimeout(() => {
      if (currentSlide === 8) {
        emitParticleBurst(document.getElementById('closing-hero'), ['#FFD700', '#FFFFFF', '#009fe3'], 18);
      }
    }, 320);
  }
}

/* ==========================================================================
   DATA RENDERERS
   ========================================================================== */
function renderAll(data) {
  wrappedData = data;
  const { escala, stock, velocidad, ciudad, ciudad3d, logros_areas } = data;

  document.getElementById('corte-badge').textContent = data.corte_label;

  // 1/9 Marquee dinámico sincronizado con datos en vivo
  const marqueeEl = document.querySelector('.marquee-track');
  if (marqueeEl) {
    const chunk = `
      <span>−${fmtDec(stock.pct_baja_total, 1)}% STOCK</span><i>·</i>
      <span>${fmtInt(escala.total_resueltos)} RESUELTOS</span><i>·</i>
      <span>−${fmtDec(velocidad.pct_mejora_tiempos, 1)}% TIEMPOS</span><i>·</i>
      <span>${stock.gerencias_mejoraron} DE ${stock.gerencias_total} GERENCIAS</span><i>·</i>
      <span>${fmtM2Short(ciudad.m2_permisados)} m²</span><i>·</i>
      <span>CIUDAD 3D</span><i>·</i>
    `;
    marqueeEl.innerHTML = chunk + chunk;
  }

  // 2/9 Escala
  document.getElementById('s2-total').textContent = fmtInt(escala.total_resueltos);
  document.getElementById('s2-tasa').textContent = `${fmtDec(escala.tasa_resolucion, 1)}%`;
  document.getElementById('s2-efectivos').textContent = fmtInt(escala.egresos_efectivos);
  document.getElementById('s2-analistas').textContent = fmtInt(escala.analistas_activos);
  if (escala.mes_record) {
    document.getElementById('s2-peak-note').textContent = `Récord ${escala.mes_record.label} · ${fmtInt(escala.mes_record.egresos_efectivos)}`;
  }
  renderPulsoChart(escala.pulso_mensual, escala.mes_record?.mes);

  // 3/9 Stock
  document.getElementById('s3-racha-pill').textContent = `${stock.racha_caida_meses} meses seguidos bajando`;
  document.getElementById('s3-pct').textContent = `−${fmtDec(stock.pct_baja_total, 1)}%`;
  document.getElementById('s3-flow-pill').textContent = `${fmtInt(stock.inicio_total)} → ${fmtInt(stock.cierre_total)}`;
  selectedStockIdx = Math.max(0, stock.mensual.length - 1);
  renderStockChart(stock.mensual);

  // 4/9 8 de 8
  document.getElementById('s4-absorbidos').textContent = `−${fmtInt(stock.inicio_propio - stock.cierre_propio)}`;
  renderGerenciasBars(stock.por_gerencia);

  // 5/9 Velocidad (sin automáticos)
  document.getElementById('s5-tiempos-pct').textContent = `−${fmtDec(velocidad.pct_mejora_tiempos, 1)}%`;
  document.getElementById('s5-tiempos-sub').textContent = `${fmtDec(velocidad.mediana_inicio_dias, 1)} → ${fmtDec(velocidad.mediana_cierre_dias, 1)} días · sin trámites automáticos`;
  document.getElementById('s5-subs-pct').textContent = `−${fmtDec(velocidad.subsanaciones_pct_baja, 1)}%`;
  document.getElementById('s5-subs-desc').textContent = 'subsanaciones';
  renderTratasSpeed(velocidad.tratas_aceleradas);

  // 6/9 m2 + Mapa interactivo de los 48 barrios de CABA
  const barriosActivos = ciudad.barrios_activos || ciudad.por_barrio?.length || 48;
  document.getElementById('s6-m2-exact').textContent = fmtInt(ciudad.m2_permisados);
  document.getElementById('s6-permisos-inline').textContent = fmtInt(ciudad.permisos_obra);
  document.getElementById('s6-conformes').textContent = fmtInt(ciudad.conformes_obra);
  document.getElementById('s6-barrios-activos').textContent = `${barriosActivos}/48`;

  const m2Sum = Math.max(1, (ciudad.m2_construir || 0) + (ciudad.m2_modificar || 0) + (ciudad.m2_ampliar || 0));
  document.getElementById('seg-nueva').style.width = `${((ciudad.m2_construir / m2Sum) * 100).toFixed(1)}%`;
  document.getElementById('seg-modif').style.width = `${((ciudad.m2_modificar / m2Sum) * 100).toFixed(1)}%`;
  document.getElementById('seg-ampl').style.width  = `${((ciudad.m2_ampliar / m2Sum) * 100).toFixed(1)}%`;
  document.getElementById('s6-m2-nueva').textContent = fmtCompactM2(ciudad.m2_construir);
  document.getElementById('s6-m2-modif').textContent = fmtCompactM2(ciudad.m2_modificar);
  document.getElementById('s6-m2-ampl').textContent  = fmtCompactM2(ciudad.m2_ampliar);
  renderCabaMap(ciudad);

  // 7/9 Ciudad 3D (puros números, cero porcentajes, cero DGEUI)
  if (ciudad3d) {
    document.getElementById('s7-atip-dispo').textContent = fmtInt(ciudad3d.atipicas_con_dispo);
    document.getElementById('s7-atip-trazadas').textContent = fmtInt(ciudad3d.atipicas_trazadas);
    document.getElementById('s7-atip-total').textContent = fmtInt(ciudad3d.atipicas_total);
    document.getElementById('s7-tron-listas').textContent = fmtInt(ciudad3d.troneras_listas_c3d);
    document.getElementById('s7-tron-dispo').textContent = fmtInt(ciudad3d.troneras_dispo);
    document.getElementById('s7-tron-total').textContent = fmtInt(ciudad3d.troneras_total_geom);
    const barAtip = document.getElementById('c3d-bar-atip');
    const barTron = document.getElementById('c3d-bar-tron');
    if (barAtip) barAtip.style.width = `${Math.min(100, Math.max(12, (ciudad3d.atipicas_con_dispo / Math.max(1, ciudad3d.atipicas_total)) * 100)).toFixed(1)}%`;
    if (barTron) barTron.style.width = `${Math.min(100, Math.max(12, (ciudad3d.troneras_listas_c3d / Math.max(1, ciudad3d.troneras_wf_total)) * 100)).toFixed(1)}%`;
  }

  // 8/9 Resumen 2026 (4 pilares coherentes)
  document.getElementById('poster-corte').textContent = data.corte_label.toUpperCase();
  document.getElementById('p-stock').textContent = `−${fmtDec(stock.pct_baja_total, 1)}%`;
  document.getElementById('p-stock-sub').textContent = `${fmtInt(stock.inicio_total)} → ${fmtInt(stock.cierre_total)} expedientes`;
  document.getElementById('p-tiempos').textContent = `−${fmtDec(velocidad.pct_mejora_tiempos, 1)}%`;
  document.getElementById('p-tiempos-sub').textContent = `${fmtDec(velocidad.mediana_inicio_dias, 1)} → ${fmtDec(velocidad.mediana_cierre_dias, 1)} días · sin automáticos`;
  document.getElementById('p-resueltos').textContent = fmtInt(escala.total_resueltos);
  document.getElementById('p-resueltos-sub').textContent = `${fmtDec(escala.tasa_resolucion, 1)}% tasa de salida · ${fmtInt(escala.analistas_activos)} analistas`;
  document.getElementById('p-m2').textContent = `${fmtM2Short(ciudad.m2_permisados)} m²`;
  if (ciudad3d) {
    document.getElementById('p-c3d').textContent = `${fmtInt(ciudad3d.atipicas_con_dispo)} atípicas · ${fmtInt(ciudad3d.troneras_listas_c3d)} troneras C3D`;
  }
}

function renderPulsoChart(series, peakMes) {
  const box = document.getElementById('chart-pulso');
  box.innerHTML = '';
  if (!series?.length) return;
  const maxVal = Math.max(...series.map((d) => d.egresos_efectivos), 1);
  box.style.setProperty('--pulso-count', String(series.length));

  series.forEach((d, idx) => {
    const isPeak = d.mes === peakMes;
    const row = document.createElement('div');
    row.className = 'pulso-row' + (isPeak ? ' is-peak' : '');
    const pctW = Math.max(24, Math.round((d.egresos_efectivos / maxVal) * 100));
    row.innerHTML = `
      <div class="pulso-fill" style="--bar-w:${pctW}%; transition-delay:${55 + idx * 38}ms"></div>
      <span class="pulso-label">${d.label}</span>
      <span class="pulso-val" style="transition-delay:${130 + idx * 38}ms">${fmtInt(d.egresos_efectivos)}${isPeak ? ' <em class="pulso-peak-tag">RÉCORD</em>' : ''}</span>
    `;
    box.appendChild(row);
  });
}

function renderStockChart(series) {
  const container = document.getElementById('chart-stock');
  const scrubber = document.getElementById('stock-month-pills');
  if (!series?.length) return;

  const isCompact = window.innerWidth <= 820;
  const W = isCompact ? 420 : 1280;
  const H = isCompact ? 320 : 380;
  const padL = isCompact ? 14 : 16;
  const padR = isCompact ? 14 : 16;
  const padT = isCompact ? 42 : 44;
  const padB = isCompact ? 30 : 34;
  stockChartWidth = W;

  const innerW = W - padL - padR, innerH = H - padT - padB;
  const maxY = Math.max(...series.map((d) => d.stock_total), 1) * 1.1;

  const pts = series.map((d, i) => ({
    ...d, i,
    x: padL + (series.length === 1 ? innerW / 2 : (i / (series.length - 1)) * innerW),
    y: padT + innerH - (d.stock_total / maxY) * innerH
  }));
  stockPtsCache = pts;

  const lineD = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');
  const areaD = `${lineD} L ${pts[pts.length - 1].x.toFixed(1)} ${(padT + innerH).toFixed(1)} L ${pts[0].x.toFixed(1)} ${(padT + innerH).toFixed(1)} Z`;

  const dotActiveR = isCompact ? 7.5 : 9;
  const dotIdleR = isCompact ? 4 : 4.5;
  const labelFont = isCompact ? 11 : 12.5;

  const dotsSvg = pts.map((p) => `
    <g class="stock-pt" data-idx="${p.i}">
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="20" fill="transparent" style="cursor:pointer"/>
      <circle class="stock-dot" data-dot="${p.i}" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${p.i === selectedStockIdx ? dotActiveR : dotIdleR}" fill="${p.i === selectedStockIdx ? '#FFD700' : '#FFFFFF'}" stroke="#004571" stroke-width="2.8"/>
      <text x="${p.x.toFixed(1)}" y="${(H - 10).toFixed(1)}" text-anchor="middle" fill="#FFFFFF" font-size="${labelFont}" font-weight="700" font-family="Helvetica Neue, Helvetica, Archivo, Arial, sans-serif">${p.label}</text>
    </g>
  `).join('');

  container.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Curva mensual de caída del stock">
      <defs>
        <linearGradient id="stockSkyFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#FFD700" stop-opacity="0.34"/>
          <stop offset="100%" stop-color="#FFD700" stop-opacity="0.02"/>
        </linearGradient>
      </defs>
      <line x1="${padL}" y1="${padT + innerH}" x2="${W - padR}" y2="${padT + innerH}" stroke="rgba(255,255,255,0.32)" stroke-width="1.5"/>
      <path class="stock-area-path" d="${areaD}" fill="url(#stockSkyFill)"/>
      <path class="stock-line-path" d="${lineD}" fill="none" stroke="#FFD700" stroke-width="5.5" stroke-linecap="round" stroke-linejoin="round"/>
      <g id="stock-marker-label"></g>
      ${dotsSvg}
    </svg>
  `;

  scrubber.innerHTML = '';
  scrubber.style.setProperty('--stock-count', String(pts.length));
  scrubber.style.setProperty('--stock-cols-m', String(Math.ceil(pts.length / 2)));
  pts.forEach((p) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'month-pill' + (p.i === selectedStockIdx ? ' is-selected' : '');
    btn.setAttribute('data-au-ripple', '');
    btn.textContent = p.label;
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      clearInterval(stockPlayTimer);
      setPlaying(false);
      selectStockMonth(p.i, pts);
    });
    scrubber.appendChild(btn);
  });

  container.querySelectorAll('.stock-pt').forEach((g) => {
    const idx = Number(g.dataset.idx);
    g.addEventListener('click', (e) => {
      e.stopPropagation();
      clearInterval(stockPlayTimer);
      setPlaying(false);
      selectStockMonth(idx, pts);
    });
    g.addEventListener('mouseenter', () => { if (!stockPlayTimer) selectStockMonth(idx, pts); });
  });

  selectStockMonth(selectedStockIdx, pts);
}

function selectStockMonth(idx, pts) {
  selectedStockIdx = idx;
  const p = pts[idx];
  const base = pts[0].stock_total || 1;
  const deltaPct = ((p.stock_total - base) / base) * 100;

  document.getElementById('scrub-mes').textContent = p.label_full;
  document.getElementById('scrub-val').textContent = fmtInt(p.stock_total);
  document.getElementById('scrub-delta').textContent =
    idx === 0 ? 'Base' : `${deltaPct <= 0 ? '−' : '+'}${fmtDec(Math.abs(deltaPct), 1)}%`;

  const isCompact = stockChartWidth <= 500;
  document.querySelectorAll('[data-dot]').forEach((dot) => {
    const i = Number(dot.dataset.dot);
    dot.setAttribute('r', i === idx ? (isCompact ? '7.5' : '9') : (isCompact ? '4' : '4.5'));
    dot.setAttribute('fill', i === idx ? '#FFD700' : '#FFFFFF');
  });

  const scrubber = document.getElementById('stock-month-pills');
  let activePill = null;
  document.querySelectorAll('.month-pill').forEach((pill, i) => {
    const isSel = i === idx;
    pill.classList.toggle('is-selected', isSel);
    if (isSel) activePill = pill;
  });
  if (scrubber && activePill) {
    requestAnimationFrame(() => moveGlideIndicator(scrubber, activePill));
  }

  const labelGroup = document.getElementById('stock-marker-label');
  if (labelGroup) {
    const pillW = isCompact ? 64 : 76;
    const halfW = pillW / 2;
    const lx = Math.max(halfW + 4, Math.min(stockChartWidth - halfW - 4, p.x));
    const ly = Math.max(24, p.y - (isCompact ? 34 : 28));
    labelGroup.innerHTML = `
      <rect x="${(lx - halfW).toFixed(1)}" y="${(ly - 17).toFixed(1)}" width="${pillW}" height="24" rx="12" fill="#004571"/>
      <text x="${lx.toFixed(1)}" y="${(ly - 1).toFixed(1)}" text-anchor="middle" fill="#FFD700" font-size="${isCompact ? 11.5 : 12.5}" font-weight="600" font-family="'Readex Pro', Archivo, Arial, sans-serif">${fmtInt(p.stock_total)}</text>
    `;
  }
}

function renderGerenciasBars(list) {
  const container = document.getElementById('chart-gerencias');
  container.innerHTML = '';
  if (!list?.length) return;

  list.forEach((g, idx) => {
    const pctW = Math.max(24, Math.min(100, Number(g.pct_baja || 0)));
    const color = pctW >= 85 ? '#047857' : pctW >= 78 ? '#0076bb' : '#009fe3';
    const row = document.createElement('div');
    row.className = 'g-band';
    row.innerHTML = `
      <div class="g-band-fill" style="--pct-w:${pctW.toFixed(1)}%; --band-color:${color}; transition-delay:${90 + idx * 55}ms"></div>
      <div class="g-band-left">
        <span class="g-name">${g.nombre}</span>
        <span class="g-nums">${fmtInt(g.inicio)} → ${fmtInt(g.cierre)}</span>
      </div>
      <span class="g-pct" data-target-pct="${Math.round(g.pct_baja)}">−${Math.round(g.pct_baja)}%</span>
    `;
    container.appendChild(row);
  });
}

function renderTratasSpeed(list) {
  const box = document.getElementById('chart-tratas-speed');
  if (!box) return;
  box.innerHTML = '';
  if (!list?.length) return;

  list.forEach((t, idx) => {
    const ratio = t.dias_inicio > 0 ? Math.max(0.06, t.dias_cierre / t.dias_inicio) : 0.2;
    const row = document.createElement('div');
    row.className = 'trata-block';
    row.innerHTML = `
      <div class="tb-fill" style="--target-scale:${ratio.toFixed(3)}; transition-delay:${140 + idx * 65}ms"></div>
      <div class="tb-head">
        <span class="tt-name">${t.nombre}</span>
        <span class="tt-pct" data-target-pct="${Math.round(t.pct_baja)}">−${Math.round(t.pct_baja)}%</span>
      </div>
      <div class="tb-foot">
        <span>${t.area}</span>
        <span>${Math.round(t.dias_inicio)}d → ${Math.round(t.dias_cierre)}d</span>
      </div>
    `;
    box.appendChild(row);
  });
}

function choroplethColor(m2, maxM2) {
  const ratio = Math.sqrt(Math.max(0, m2) / Math.max(1, maxM2));
  if (ratio >= 0.78) return '#38bdf8';
  if (ratio >= 0.56) return '#009fe3';
  if (ratio >= 0.38) return '#0076bb';
  if (ratio >= 0.24) return '#005a94';
  return '#00385e';
}

function shortBarrioLabel(name) {
  return String(name || '')
    .replace(/^Villa /i, 'V. ')
    .replace(/^Parque /i, 'P. ');
}

function renderCabaMap(ciudad) {
  const holder = document.getElementById('caba-map-holder');
  const stepsBox = document.getElementById('caba-story-steps');
  if (!holder) return;

  const list = ciudad?.por_barrio?.length ? ciudad.por_barrio : FALLBACK_DATA.ciudad.por_barrio;
  barriosDataMap = new Map();
  list.forEach((b) => barriosDataMap.set(b.key, b));

  const maxM2 = Math.max(...list.map((b) => b.m2 || 0), 1);
  const palermoGeo = CABA_BARRIOS_GEO.find((g) => g.key === 'PALERMO') || { cx: 360, cy: 190 };
  barriosTopKeys = list.slice(0, 5).map((b) => b.key);

  const polysSvg = CABA_BARRIOS_GEO.map((g) => {
    const info = barriosDataMap.get(g.key);
    const m2 = info?.m2 || 0;
    const fill = choroplethColor(m2, maxM2);
    const dist = Math.hypot(g.cx - palermoGeo.cx, g.cy - palermoGeo.cy);
    const delay = Math.min(480, Math.round(dist * 0.9));
    return `<path class="caba-poly" data-key="${g.key}" d="${g.d}" fill="${fill}" style="--poly-delay:${delay}ms"/>`;
  }).join('');

  holder.innerHTML = `
    <svg id="caba-map-svg" class="caba-map-svg is-city-mode" viewBox="0 0 ${CABA_VIEWBOX.w} ${CABA_VIEWBOX.h}" preserveAspectRatio="xMidYMid meet">
      <g class="caba-polys-layer">${polysSvg}</g>
      <path id="caba-route-path" class="caba-route-path" d="" fill="none" pointer-events="none"/>
      <g id="caba-visited-pins" pointer-events="none"></g>
      <path id="caba-active-halo" class="caba-active-halo" d="" pointer-events="none"/>
      <path id="caba-active-poly" class="caba-active-poly" d="" pointer-events="none"/>
      <g id="caba-active-beacon" class="caba-active-beacon" pointer-events="none">
        <circle class="caba-beacon-ring" r="15" fill="none" stroke="#002845" stroke-width="2.5"/>
        <circle class="caba-beacon-dot" r="5" fill="#002845" stroke="#FFFFFF" stroke-width="2"/>
      </g>
      <g id="caba-active-tag" class="caba-active-tag" pointer-events="none">
        <rect id="caba-tag-bg" x="0" y="0" width="136" height="30" rx="15" fill="#002845" stroke="#FFD700" stroke-width="2"/>
        <text id="caba-tag-txt" x="68" y="19.5" text-anchor="middle" fill="#FFD700" font-size="13" font-weight="700" font-family="'Archivo', Arial, sans-serif"></text>
      </g>
    </svg>
  `;

  if (stepsBox) {
    stepsBox.innerHTML = '';
    list.slice(0, 5).forEach((b, idx) => {
      const step = document.createElement('div');
      step.className = 'caba-step';
      step.dataset.step = String(idx);
      step.innerHTML = `
        <span class="caba-step-bar"><i class="caba-step-fill"></i></span>
        <span class="caba-step-name"><em>#${idx + 1}</em> ${shortBarrioLabel(b.barrio)}</span>
      `;
      stepsBox.appendChild(step);
    });
  }

  cabaStoryStage = -2;
  applyCabaStoryStage(-1);
}

const CABA_CITY_MS = 2400;

function syncCabaStoryTimeline(elapsed, totalDuration) {
  if (!barriosTopKeys.length) return;
  const count = barriosTopKeys.length;
  const tourSpan = Math.max(1000, totalDuration - CABA_CITY_MS);
  const perBarrio = tourSpan / count;

  let nextStage = -1;
  let stepProgress = 0;
  if (elapsed >= CABA_CITY_MS) {
    const tourElapsed = elapsed - CABA_CITY_MS;
    nextStage = Math.min(count - 1, Math.floor(tourElapsed / perBarrio));
    stepProgress = Math.min(1, Math.max(0, (tourElapsed - nextStage * perBarrio) / perBarrio));
  }

  if (nextStage !== cabaStoryStage) {
    applyCabaStoryStage(nextStage);
  }

  // Update smooth filling progress indicator on Top 5 visual rail
  const stepsBox = document.getElementById('caba-story-steps');
  if (stepsBox) {
    Array.from(stepsBox.children).forEach((el, i) => {
      const fill = el.querySelector('.caba-step-fill');
      el.classList.toggle('is-done', nextStage > i);
      el.classList.toggle('is-current', nextStage === i);
      if (fill) {
        const pct = nextStage > i ? 1 : (nextStage === i ? stepProgress : 0);
        fill.style.transform = `scaleX(${pct.toFixed(4)})`;
      }
    });
  }
}

function triggerSpotSwapAnim() {
  const box = document.getElementById('caba-spot-content');
  if (!box || prefersReducedMotion()) return;
  box.classList.remove('is-entering');
  void box.offsetWidth;
  box.classList.add('is-entering');
}

function applyCabaStoryStage(stageIdx) {
  cabaStoryStage = stageIdx;
  const ciudad = wrappedData?.ciudad || FALLBACK_DATA.ciudad;
  const svg = document.getElementById('caba-map-svg');
  const activeHalo = document.getElementById('caba-active-halo');
  const activePoly = document.getElementById('caba-active-poly');
  const beacon = document.getElementById('caba-active-beacon');
  const tag = document.getElementById('caba-active-tag');
  const routePath = document.getElementById('caba-route-path');
  const visitedPins = document.getElementById('caba-visited-pins');

  const kickerEl = document.getElementById('s6-b-kicker');
  const nameEl = document.getElementById('s6-b-name');
  const m2El = document.getElementById('s6-b-m2');
  const shareEl = document.getElementById('s6-b-share');
  const permEl = document.getElementById('s6-b-perm');
  const nuevaEl = document.getElementById('s6-b-nueva');
  const modifEl = document.getElementById('s6-b-modif');
  const sN = document.getElementById('s6-b-seg-nueva');
  const sM = document.getElementById('s6-b-seg-modif');
  const sA = document.getElementById('s6-b-seg-ampl');

  // ACT 1: TODA LA CIUDAD (Totalidad de m² permisados en los 48 barrios)
  if (stageIdx < 0) {
    if (svg) {
      svg.classList.add('is-city-mode');
      svg.classList.remove('is-tour-mode');
      svg.querySelectorAll('.caba-poly').forEach((p) => {
        p.classList.remove('is-active', 'is-visited');
      });
    }
    if (activeHalo) activeHalo.setAttribute('d', '');
    if (activePoly) activePoly.setAttribute('d', '');
    if (beacon) beacon.style.opacity = '0';
    if (tag) tag.style.opacity = '0';
    if (routePath) routePath.setAttribute('d', '');
    if (visitedPins) visitedPins.innerHTML = '';

    const activos = ciudad.barrios_activos || ciudad.por_barrio?.length || 48;
    if (kickerEl) kickerEl.textContent = `CABA · ${activos}/48 BARRIOS`;
    if (nameEl) nameEl.textContent = 'Toda la Ciudad';
    if (m2El) m2El.textContent = `${fmtInt(ciudad.m2_permisados)} m²`;
    if (shareEl) shareEl.textContent = 'permisados en 2026';
    if (permEl) permEl.textContent = fmtInt(ciudad.permisos_obra);
    if (nuevaEl) nuevaEl.textContent = `${fmtCompactM2(ciudad.m2_construir)} m²`;
    if (modifEl) modifEl.textContent = `${fmtCompactM2(ciudad.m2_modificar)} m²`;

    const cSum = Math.max(1, (ciudad.m2_construir || 0) + (ciudad.m2_modificar || 0) + (ciudad.m2_ampliar || 0));
    if (sN) sN.style.width = `${((ciudad.m2_construir / cSum) * 100).toFixed(1)}%`;
    if (sM) sM.style.width = `${((ciudad.m2_modificar / cSum) * 100).toFixed(1)}%`;
    if (sA) sA.style.width = `${((ciudad.m2_ampliar / cSum) * 100).toFixed(1)}%`;

    const stepsBox = document.getElementById('caba-story-steps');
    if (stepsBox) {
      Array.from(stepsBox.children).forEach((el) => {
        el.classList.remove('is-done', 'is-current');
        const fill = el.querySelector('.caba-step-fill');
        if (fill) fill.style.transform = 'scaleX(0)';
      });
    }
    triggerSpotSwapAnim();
    return;
  }

  // ACT 2: BARRIO POR BARRIO (TOP 5 EN M² PERMISADOS)
  const key = barriosTopKeys[stageIdx];
  const geo = CABA_BARRIOS_GEO.find((g) => g.key === key);
  const info = barriosDataMap.get(key);
  if (!geo || !info) return;

  const visitedKeys = new Set(barriosTopKeys.slice(0, stageIdx));
  if (svg) {
    svg.classList.remove('is-city-mode');
    svg.classList.add('is-tour-mode');
    svg.querySelectorAll('.caba-poly').forEach((p) => {
      const k = p.dataset.key;
      p.classList.toggle('is-active', k === key);
      p.classList.toggle('is-visited', visitedKeys.has(k));
    });
  }

  if (activeHalo) activeHalo.setAttribute('d', geo.d);
  if (activePoly) activePoly.setAttribute('d', geo.d);

  // Connect visited Top 5 centroids with a subtle dashed gold sweep path
  const trailGeos = barriosTopKeys.slice(0, stageIdx + 1)
    .map((k) => CABA_BARRIOS_GEO.find((g) => g.key === k))
    .filter(Boolean);
  if (routePath) {
    routePath.setAttribute('d', trailGeos.length >= 2
      ? trailGeos.map((g, i) => `${i === 0 ? 'M' : 'L'}${g.cx.toFixed(1)},${g.cy.toFixed(1)}`).join(' ')
      : '');
  }
  if (visitedPins) {
    visitedPins.innerHTML = trailGeos.slice(0, -1).map((g, i) => `
      <g transform="translate(${g.cx.toFixed(1)}, ${g.cy.toFixed(1)})">
        <circle r="11" fill="#002845" stroke="#009fe3" stroke-width="2"/>
        <text y="4" text-anchor="middle" fill="#FFFFFF" font-size="10.5" font-weight="700" font-family="'Readex Pro', Archivo, sans-serif">${i + 1}</text>
      </g>
    `).join('');
  }

  if (beacon) {
    beacon.style.opacity = '1';
    beacon.setAttribute('transform', `translate(${geo.cx}, ${geo.cy})`);
  }

  const tagBg = document.getElementById('caba-tag-bg');
  const tagTxt = document.getElementById('caba-tag-txt');
  if (tag && tagBg && tagTxt) {
    const label = `#${info.rank} ${info.barrio} · ${fmtCompactM2(info.m2)} m²`;
    tagTxt.textContent = label;
    const pillW = Math.max(124, label.length * 7.4 + 24);
    tagBg.setAttribute('width', pillW.toFixed(0));
    tagTxt.setAttribute('x', (pillW / 2).toFixed(1));
    const tx = Math.max(10, Math.min(CABA_VIEWBOX.w - pillW - 10, geo.cx - pillW / 2));
    const ty = geo.cy < 66 ? geo.cy + 18 : geo.cy - 46;
    tag.style.opacity = '1';
    tag.setAttribute('transform', `translate(${tx.toFixed(1)}, ${ty.toFixed(1)})`);
  }

  const totalCiudadM2 = Math.max(1, ciudad.m2_permisados || 3081106);
  const sharePct = (info.m2 / totalCiudadM2) * 100;

  if (kickerEl) kickerEl.textContent = `TOP 5 · #${info.rank} · COMUNA ${info.comuna || geo.comuna}`;
  if (nameEl) nameEl.textContent = info.barrio;
  if (m2El) m2El.textContent = `${fmtInt(info.m2)} m²`;
  if (shareEl) shareEl.textContent = `${fmtDec(sharePct, 1)}% de CABA`;
  if (permEl) permEl.textContent = fmtInt(info.permisos);
  if (nuevaEl) nuevaEl.textContent = `${fmtCompactM2(info.m2_nueva)} m²`;
  if (modifEl) modifEl.textContent = `${fmtCompactM2(info.m2_modif)} m²`;

  const bSum = Math.max(1, (info.m2_nueva || 0) + (info.m2_modif || 0) + (info.m2_ampl || 0));
  if (sN) sN.style.width = `${((info.m2_nueva / bSum) * 100).toFixed(1)}%`;
  if (sM) sM.style.width = `${((info.m2_modif / bSum) * 100).toFixed(1)}%`;
  if (sA) sA.style.width = `${((info.m2_ampl / bSum) * 100).toFixed(1)}%`;

  triggerSpotSwapAnim();
}

/* ==========================================================================
   BOLD SGDU WRAPPED PNG EXPORT (1080 x 1350 · Card-Free Editorial · Helvetica)
   ========================================================================== */
function downloadSummaryPng() {
  const canvas = document.createElement('canvas');
  canvas.width = 1080;
  canvas.height = 1350;
  const ctx = canvas.getContext('2d');
  const { stock, escala, velocidad, ciudad, ciudad3d } = wrappedData;
  const HFONT = '"Helvetica Neue", Helvetica, "Archivo", Arial, sans-serif';

  ctx.fillStyle = '#004571';
  ctx.fillRect(0, 0, 1080, 1350);

  // Kinetic solid accent disc
  ctx.fillStyle = '#0076bb';
  ctx.beginPath();
  ctx.arc(990, 210, 310, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = 'rgba(255,255,255,0.84)';
  ctx.font = `700 26px ${HFONT}`;
  ctx.fillText('SGDU · BUENOS AIRES CIUDAD', 76, 102);
  ctx.fillStyle = '#FFD700';
  ctx.fillText(wrappedData.corte_label.toUpperCase(), 724, 102);

  ctx.fillStyle = '#FFFFFF';
  ctx.font = `800 132px ${HFONT}`;
  ctx.fillText('2026', 72, 256);
  ctx.fillStyle = '#FFD700';
  ctx.font = `800 44px ${HFONT}`;
  ctx.fillText('Gracias por hacerlo posible.', 76, 322);

  // Open-air editorial typographic bands (zero cards)
  const rows = [
    {
      val: `−${fmtDec(stock.pct_baja_total, 1)}%`,
      lbl: 'Stock acumulado',
      sub: `${fmtInt(stock.inicio_total)} → ${fmtInt(stock.cierre_total)} expedientes · 8 de 8 gerencias`,
      bar: '#FFD700',
      numColor: '#FFD700'
    },
    {
      val: `−${fmtDec(velocidad.pct_mejora_tiempos, 1)}%`,
      lbl: 'Tiempos de gestión',
      sub: `${fmtDec(velocidad.mediana_inicio_dias, 1)} → ${fmtDec(velocidad.mediana_cierre_dias, 1)} días · sin trámites automáticos`,
      bar: '#34d399',
      numColor: '#34d399'
    },
    {
      val: fmtInt(escala.total_resueltos),
      lbl: 'Expedientes resueltos',
      sub: `${fmtDec(escala.tasa_resolucion, 1)}% tasa de salida · ${fmtInt(escala.analistas_activos)} analistas`,
      bar: '#009fe3',
      numColor: '#FFFFFF'
    },
    {
      val: `${fmtM2Short(ciudad.m2_permisados)} m²`,
      lbl: 'Ciudad permisada y 3D',
      sub: `${fmtInt(ciudad3d?.atipicas_con_dispo || 0)} atípicas · ${fmtInt(ciudad3d?.troneras_listas_c3d || 0)} troneras listas C3D`,
      bar: '#FFFFFF',
      numColor: '#FFFFFF'
    }
  ];

  // Top hairline rule
  ctx.fillStyle = 'rgba(255,255,255,0.34)';
  ctx.fillRect(76, 378, 928, 3);

  rows.forEach((r, idx) => {
    const y = 381 + idx * 194;
    // Left color accent bar
    ctx.fillStyle = r.bar;
    ctx.fillRect(76, y + 22, 10, 148);

    // Hero number
    ctx.fillStyle = r.numColor;
    ctx.font = `800 84px ${HFONT}`;
    ctx.fillText(r.val, 114, y + 104);

    // Label + subtitle
    ctx.fillStyle = '#FFFFFF';
    ctx.font = `800 30px ${HFONT}`;
    ctx.fillText(r.lbl, 114, y + 146);

    ctx.fillStyle = 'rgba(255,255,255,0.74)';
    ctx.font = `600 22px ${HFONT}`;
    ctx.fillText(r.sub, 114, y + 176);

    // Row divider
    ctx.fillStyle = 'rgba(255,255,255,0.16)';
    ctx.fillRect(76, y + 193, 928, 2);
  });

  ctx.fillStyle = '#FFD700';
  ctx.font = `800 34px ${HFONT}`;
  ctx.fillText('Vamos por un 2027 todavía mejor.', 76, 1222);

  ctx.fillStyle = 'rgba(255,255,255,0.74)';
  ctx.font = `700 22px ${HFONT}`;
  ctx.fillText('Secretaría de Gestión y Desarrollo Urbano · GCBA', 76, 1284);
  ctx.fillStyle = '#FFD700';
  ctx.fillText('/wrapped2026', 846, 1284);

  const link = document.createElement('a');
  link.download = 'SGDU-Wrapped-2026.png';
  link.href = canvas.toDataURL('image/png');
  link.click();
  setShareFeedback('Descargado: SGDU-Wrapped-2026.png');
}

function roundRect(ctx, x, y, w, h, r, fill) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();
}

function setShareFeedback(msg) {
  const el = document.getElementById('share-feedback');
  if (!el) return;
  el.textContent = msg;
  clearTimeout(setShareFeedback._t);
  setShareFeedback._t = setTimeout(() => { el.textContent = ''; }, 3200);
}

/* ==========================================================================
   INTERACTIONS (Zero Prev/Next Buttons · Full Tap / Swipe / Wheel / Keys)
   ========================================================================== */
function bindInteractions() {
  const btnFs = document.getElementById('btn-fullscreen');
  if (btnFs && supportsFullscreen()) {
    btnFs.style.display = 'inline-flex';
    btnFs.addEventListener('click', (e) => {
      e.stopPropagation();
      autoFullscreenTried = true;
      if (isFullscreenActive()) exitFullscreen();
      else enterFullscreen();
      syncWakeLock();
    });
    document.addEventListener('fullscreenchange', updateFullscreenIcon);
    document.addEventListener('webkitfullscreenchange', updateFullscreenIcon);
    updateFullscreenIcon();
  }

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') syncWakeLock();
    else releaseScreenWakeLock();
  });

  document.getElementById('btn-start')?.addEventListener('click', (e) => {
    e.stopPropagation();
    maybeEnterMobileFullscreen();
    requestScreenWakeLock();
    goToSlide(1);
  });
  document.getElementById('btn-restart')?.addEventListener('click', (e) => {
    e.stopPropagation();
    emitParticleBurst(e.currentTarget, ['#FFD700', '#FFFFFF', '#009fe3'], 12);
    maybeEnterMobileFullscreen();
    setPlaying(true);
    goToSlide(0);
  });
  btnPlayToggle?.addEventListener('click', (e) => {
    e.stopPropagation();
    setPlaying(!isPlaying);
    emitParticleBurst(btnPlayToggle, ['#FFD700', '#FFFFFF'], 8);
  });

  window.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowRight' || e.key === 'PageDown') { e.preventDefault(); goToSlide(currentSlide + 1); }
    else if (e.key === 'ArrowLeft' || e.key === 'PageUp') { e.preventDefault(); goToSlide(currentSlide - 1); }
    else if (e.key === ' ') { if (document.activeElement?.tagName === 'BUTTON') return; e.preventDefault(); setPlaying(!isPlaying); }
    else if (e.key === 'Home') goToSlide(0);
    else if (e.key === 'End') goToSlide(slides.length - 1);
    else if (/^[1-9]$/.test(e.key)) goToSlide(Number(e.key) - 1);
  });

  let wheelLockUntil = 0;
  window.addEventListener('wheel', (e) => {
    const now = performance.now();
    if (now < wheelLockUntil) return;
    const dominant = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
    if (Math.abs(dominant) < 28) return;
    wheelLockUntil = now + 520;
    if (dominant > 0) goToSlide(currentSlide + 1);
    else goToSlide(currentSlide - 1);
  }, { passive: true });

  const stage = document.getElementById('stage');
  const interactiveSelector = 'button, a, .stock-pt, .month-pill';

  stage.addEventListener('click', (e) => {
    if (performance.now() - lastTouchNavTs < 450) return;
    if (e.target.closest(interactiveSelector)) return;
    if (e.clientX < window.innerWidth * 0.3) goToSlide(currentSlide - 1);
    else if (currentSlide < slides.length - 1) goToSlide(currentSlide + 1);
  });

  let touchStartX = 0, touchStartY = 0, touchStartT = 0;
  let wasPlayingBeforeHold = false;
  let holdTimer = null;

  stage.addEventListener('touchstart', (e) => {
    if (e.touches.length !== 1 || e.target.closest(interactiveSelector)) return;
    touchStartX = e.touches[0].clientX;
    touchStartY = e.touches[0].clientY;
    touchStartT = performance.now();
    wasPlayingBeforeHold = isPlaying;
    holdTimer = setTimeout(() => { if (isPlaying) setPlaying(false); }, 220);
  }, { passive: true });

  stage.addEventListener('touchend', (e) => {
    clearTimeout(holdTimer);
    if (!touchStartT) return;
    maybeEnterMobileFullscreen();
    if (isPlaying) requestScreenWakeLock();
    const dx = e.changedTouches[0].clientX - touchStartX;
    const dy = e.changedTouches[0].clientY - touchStartY;
    const dt = performance.now() - touchStartT;
    touchStartT = 0;

    if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy) * 1.15) {
      lastTouchNavTs = performance.now();
      if (wasPlayingBeforeHold && !isPlaying) setPlaying(true);
      if (dx < 0) goToSlide(currentSlide + 1);
      else goToSlide(currentSlide - 1);
      return;
    }
    if (dt >= 220) { if (wasPlayingBeforeHold) setPlaying(true); return; }
    if (Math.abs(dx) < 12 && Math.abs(dy) < 12) {
      lastTouchNavTs = performance.now();
      const tapX = e.changedTouches[0].clientX;
      if (tapX < window.innerWidth * 0.3) goToSlide(currentSlide - 1);
      else if (currentSlide < slides.length - 1) goToSlide(currentSlide + 1);
    }
  }, { passive: true });

  let resizeTimer = null;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (wrappedData?.stock?.mensual) renderStockChart(wrappedData.stock.mensual);
    }, 180);
  });
}

/* ==========================================================================
   INIT
   ========================================================================== */
async function init() {
  initSplittingText(document);
  initSwappingText(document);
  initBubbleBackground(document.getElementById('au-bubble-bg'), { interactive: true });
  buildProgressSegments();
  renderAll(FALLBACK_DATA);
  bindInteractions();
  bindRippleEffect();
  bindMagneticEffect();
  updatePlayIcon();

  const params = new URLSearchParams(window.location.search);
  const initialSlide = Math.max(0, Math.min(slides.length - 1, (parseInt(params.get('slide'), 10) || 1) - 1));
  goToSlide(initialSlide);

  try {
    const res = await fetch('/api/wrapped/2026', { headers: { Accept: 'application/json' } });
    if (res.ok) {
      const live = await res.json();
      if (live?.stock && live?.escala) {
        renderAll(live);
        runSlideChoreography(currentSlide);
      }
    }
  } catch (err) {
    console.info('Wrapped 2026 usando snapshot local:', err?.message || err);
  }
}

init();
