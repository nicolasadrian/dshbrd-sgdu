# Ciudad 3D Tejido Urbano – API de consulta

Única pieza que conoce las credenciales de PostgreSQL. El plugin de SketchUp
solo llama por HTTPS a:

    GET /v1/manzanas/{seccion_manzana}     ej. /v1/manzanas/083-148
    GET /salud

La respuesta agrupa los registros por parcela (SMP), con la geometría ya en
WGS84 (GeoJSON) y los atributos de cada registro.

## Despliegue en Cloud Run (mismo proyecto que la instancia Cloud SQL)

```bash
PROYECTO=mi-proyecto
REGION=us-central1
INSTANCIA=$PROYECTO:$REGION:nombre-instancia   # "Nombre de conexión" en la consola de Cloud SQL

# 1) Contraseña del usuario de solo lectura en Secret Manager
printf '%s' '_Plug!n3D*_' | gcloud secrets create ciudad3d-db-pass --data-file=-

# 2) Cuenta de servicio con permisos mínimos
gcloud iam service-accounts create ciudad3d-api
SA=ciudad3d-api@$PROYECTO.iam.gserviceaccount.com
gcloud projects add-iam-policy-binding $PROYECTO --member=serviceAccount:$SA --role=roles/cloudsql.client
gcloud secrets add-iam-policy-binding ciudad3d-db-pass --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor

# 3) Deploy (desde esta carpeta)
gcloud run deploy ciudad3d-api --source . --region $REGION \
  --service-account $SA --allow-unauthenticated \
  --add-cloudsql-instances $INSTANCIA \
  --set-env-vars DB_HOST=/cloudsql/$INSTANCIA,DB_NAME=geo-mdr,DB_USER=sketckup,DB_SSLMODE=disable \
  --set-secrets DB_PASSWORD=ciudad3d-db-pass:latest \
  --max-instances 3 --memory 512Mi
```

`DB_SSLMODE=disable` es correcto en este caso: la conexión por `/cloudsql/...`
va por el conector de Cloud SQL, que ya está cifrado y autenticado por IAM.

La URL que devuelve el deploy (`https://ciudad3d-api-xxxx.a.run.app`) va en
`API_URL` de `config.rb` del plugin.

## Cerrar el acceso directo a la base

Con la API funcionando, en Cloud SQL › Conexiones › Redes autorizadas se
quitan las redes que se habían abierto para los usuarios del plugin. La base
deja de ser alcanzable desde internet salvo por las redes que ya usen otros
sistemas.

## Variables opcionales

| Variable | Default | Uso |
|---|---|---|
| `API_KEYS` | vacío | Claves aceptadas en `X-API-Key`, separadas por coma |
| `LIMITE_POR_MINUTO` | 60 | Consultas por IP por minuto (por instancia) |
| `SRID_SI_ES_CERO` | 97433 | SRID a asumir si la geometría tiene SRID 0 |
| `TABLA_SCHEMA`, `TABLA_NOMBRE` | public, tejido | Tabla de origen |
| `CAMPO_SMP`, `CAMPO_ALTURA`, `CAMPO_GEOM` | smp, altura, autodetectado | Columnas |

## Prueba local

```bash
pip install -r requirements.txt
DB_HOST=127.0.0.1 DB_PASSWORD='...' uvicorn main:app --port 8080
curl localhost:8080/v1/manzanas/083-148
```
