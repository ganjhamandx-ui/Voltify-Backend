# API de tarifas Voltify ES4

Servicio público de solo lectura desarrollado para Voltify. El código y los datos se empaquetan en un Cloudflare Worker independiente de Django. Los pliegos son publicaciones de las distribuidoras y la API es un desarrollo del proyecto.

URL base verificada [voltify-backend-tarifas-es4.tarifas-worker.workers.dev](https://voltify-backend-tarifas-es4.tarifas-worker.workers.dev/v1/estado).

## Cobertura de la versión 2026-11-27.2

Enel cubre septiembre, octubre y noviembre de 2026 para Santiago y Cerrillos, con cuatro redes BT. El resto del catálogo cubre noviembre de 2026. Se limita la consulta al mes revisado, con seis tramos ETR y FET 1 hasta 350 kWh mensuales del suministro. ETR corresponde al promedio mensual del año calendario anterior. Cada combinación requiere la red indicada. El suministro de Alhué también requiere el sector tarifario exacto.

| Comuna | Región | Distribuidora | Red | Opción |
|---|---|---|---|---|
| Chile Chico | Aysén | Edelaysen | Aéreo | BT1 |
| Ancud | Los Lagos | Saesa | Aéreo | BT1 |
| Alto Bío Bío | Biobío | Frontel | Aéreo | BT1 |
| Frutillar | Los Lagos | Luz Osorno | Aéreo | BT1 |
| Cerrillos y Santiago | Metropolitana | Enel Distribución Chile | BT_AA, BT_SA, BT_AS, BT_SS | BT1 |
| Alhué | Metropolitana | CGE Distribución | Aéreo, STxE-6-A | BT1 |

Quedan fuera los meses aún sin importar, las demás comunas, redes, opciones y tramos FET. La comuna en el catálogo acredita una combinación publicada en el pliego. La identificación del suministro debe contrastarse con la información de la distribuidora.

## Contrato v1

Solicitudes `GET` con `Accept: application/json`. Acceso público. Todas las respuestas llevan `version`. Los importes se serializan como cadenas decimales con unidad explícita. `vigente_hasta` puede ser nulo. `mes_revisado` restringe la consulta a los meses incorporados.

| Ruta | Parámetros | Resultado |
|---|---|---|
| `/v1/estado` | Ninguno | Versión y número de registros |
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
