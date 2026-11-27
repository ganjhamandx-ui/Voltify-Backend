# API de tarifas Voltify ES4

Servicio público de solo lectura desarrollado para Voltify. El código y los datos se empaquetan en un Cloudflare Worker independiente de Django. Los pliegos son publicaciones de las distribuidoras y la API es un desarrollo del proyecto.

URL base verificada [voltify-backend-tarifas-es4.tarifas-worker.workers.dev](https://voltify-backend-tarifas-es4.tarifas-worker.workers.dev/v1/estado).

## Cobertura de la versión 2026-11-27.3

El catálogo contiene 4.362 fichas base y 21.810 combinaciones de tarifa y tramo de consumo en 300 comunas de 15 regiones. La cobertura es residencial BT1. El Código Único Territorial de SUBDERE verifica la relación entre comuna y región.

| Publicación | Períodos | Alcance verificado |
|---|---|---|
| Enel | Septiembre, octubre y noviembre de 2026 | 32 comunas de las tablas BT1, cuatro redes y seis tramos ETR |
| CGE | Noviembre de 2026 | Filas BT1 de CGE Distribución, CONAFE, ELECDA, ELIQSA, EMELARI y EMELAT, con red y sector |
| Grupo Saesa | Noviembre de 2026 | Columnas BT1 verificables de Saesa, Frontel, Luz Osorno y Edelaysen |

Los cinco tramos de recargo se derivan de las columnas de CGE o de los recargos publicados de Enel y Grupo Saesa. El cargo por servicio público se mantiene separado de los componentes con IVA. El promedio de energía que determina ETR se refiere al año calendario anterior. El recargo usa el consumo facturado de la vivienda.

Se excluye Tiltil de Enel porque las dos columnas BT1 tienen precios distintos y su encabezado no identifica cómo distinguirlas. Quedan fuera las opciones no BT1, los sistemas aislados y los meses que no figuran en las publicaciones importadas. El manifiesto conserva los originales y el criterio de extracción.

## Contrato v1

Solicitudes `GET` con `Accept: application/json`. Acceso público. Todas las respuestas llevan `version`. Los importes se serializan como cadenas decimales con unidad explícita. `vigente_hasta` puede ser nulo. `mes_revisado` restringe la consulta a los meses incorporados.

| Ruta | Parámetros | Resultado |
|---|---|---|
| `/v1/estado` | Ninguno | Versión, fichas base, combinaciones y comunas |
| `/v1/territorios` | Ninguno | Una fila por combinación territorial y distribuidora publicada |
| `/v1/candidatas` | `region`, `comuna`, `distribuidora`, `mes` | Fichas publicadas con cargos, condiciones y fuentes para la resolución automática |
| `/v1/regiones` | Ninguno | Regiones cubiertas |
| `/v1/comunas` | `region` | Comunas cubiertas de la región |
| `/v1/distribuidoras` | `region`, `comuna` | Distribuidoras cubiertas de la comuna |
| `/v1/cobertura` | Ninguno | Combinaciones, condiciones y mes |
| `/v1/tarifas` | `region`, `comuna`, `distribuidora`, `mes` en YYYY-MM, `opcion`, `red`, `tramo`, `fet` y `sector` cuando corresponda | Tarifa única con procedencia |
| `/v1/tarifas/{id}` | Identificador de edición | Tarifa y fuente por ID |
| `/v1/fuentes` | Ninguno | Emisor, documento, URL y SHA-256 |

`200` devuelve los datos. `400` indica parámetros territoriales o mes incompletos. `404` distingue por código JSON falta de cobertura, condiciones sin coincidencia y ruta o ID inexistente. `409` indica múltiples coincidencias. `422` incluye las condiciones de las alternativas. `405` indica método no admitido.

## Importación y publicación

```powershell
python -m pip install -r tarifas_worker/requirements.txt
python tarifas_worker/importar_edelaysen.py tarifas_worker/origen/saesa-2026-11.zip
node --test tarifas_worker/test.mjs
Set-Location tarifas_worker
npx --yes wrangler@4.169.0 deploy --dry-run
npx --yes wrangler@4.169.0 whoami
npx --yes wrangler@4.169.0 deploy
```

Con cada edición, conserva el original, confirma de nuevo vigencia y condiciones, ajusta los mapeos del importador y actualiza la versión. La fila de cobertura y los cargos deben poder comprobarse contra el original. Revisa la cuenta y el plan antes de publicar. Los límites del plan Free incluyen 100.000 solicitudes diarias, 10 ms de CPU por invocación y 128 MB de memoria. [Límites de Cloudflare Workers](https://developers.cloudflare.com/workers/platform/limits/).
