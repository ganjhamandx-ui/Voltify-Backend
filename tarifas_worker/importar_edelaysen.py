"""Importa las columnas revisadas del pliego regulado de noviembre de 2026."""
import hashlib
import json
import sys
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
from importar_pdf import incorporar

URL = (
    'https://webserver-websaesa-prd.lfr.cloud/documents/37727/10411315/2026.11.zip/'
    '1a7851e8-9c4e-c67b-ff67-160f44c73810?t=1793195198468'
)
SUMINISTROS = (
    ('Edelaysen', 'edelaysen', 'Aysén', 'aysen', 'Chile Chico', 'chile-chico', 'H', 'I', 6, 179, 185),
    ('Saesa', 'saesa', 'Los Lagos', 'los-lagos', 'Ancud', 'ancud', 'D', 'E', 10, 236, 242),
    ('Frontel', 'frontel', 'Biobío', 'biobio', 'Alto Bío Bío', 'alto-bio-bio', 'D', 'E', 6, 198, 204),
    ('Luz Osorno', 'luz-osorno', 'Los Lagos', 'los-lagos', 'Frutillar', 'frutillar', 'D', 'E', 6, 197, 203),
)


def importar(archivo):
    contenido = archivo.read_bytes()
    fuentes, registros = [], []
    with ZipFile(BytesIO(contenido)) as paquete:
        for suministro in SUMINISTROS:
            titulo = f'2026.11 Suministro Regulado {suministro[0]}.xlsx'
            libro, = [nombre for nombre in paquete.namelist() if nombre.endswith('/' + titulo)]
            hoja = load_workbook(BytesIO(paquete.read(libro)), data_only=True).worksheets[0]
            fuente, tarifas = extraer(hoja, suministro, titulo, hashlib.sha256(contenido).hexdigest())
            fuentes.append(fuente)
            registros.extend(tarifas)
    return {'version': '2026-11-27.1', 'fuentes': fuentes, 'tarifas': registros}


def extraer(hoja, suministro, titulo, hash_zip):
    empresa, empresa_id, region, region_id, comuna, comuna_id, neto, bruto, cabecera, fet, etr = suministro
    if (hoja[f'{neto}{cabecera}'].value, hoja[f'{bruto}{cabecera + 2}'].value) != (
        f'{comuna} - Aéreo', '$ C/IVA',
    ):
        raise ValueError('Cambió la estructura del pliego.')
    if not hoja[f'B{cabecera + 3}'].value.startswith('Tarifa BT1'):
        raise ValueError('Cambió el bloque BT1.')
    if '01 de noviembre de 2026' not in hoja[f'B{cabecera - 1}'].value:
        raise ValueError('Cambió la vigencia del pliego.')
    if '350 kWh' not in hoja[f'B{fet}'].value or 'Exento del cargo' not in hoja[f'E{fet}'].value:
        raise ValueError('Cambió el límite FET.')

    tiene_transporte = empresa_id != 'edelaysen'

    def cargo(fila, clave, impuesto, unidad):
        celda = f'{bruto}{fila}'
        valor = hoja[celda].value
        if not isinstance(valor, (float, int)) or valor < 0:
            raise ValueError(f'Valor inválido en {celda}.')
        if hoja[f'C{fila}'].value.strip() != {'CLP/mes': '$/mes', 'CLP/kWh': '$/kWh'}[unidad]:
            raise ValueError(f'Unidad inválida en C{fila}.')
        return {
            'clave': clave, 'impuesto': impuesto, 'unidad': unidad,
            'valor': str(Decimal(str(valor)).quantize(Decimal('0.001'))),
            'celda': celda, 'concepto': hoja[f'B{fila}'].value.strip(),
        }

    fuente = {
        'id': f'{empresa_id}-2026-11',
        'emisor': empresa,
        'titulo': titulo,
        'url': URL,
        'hoja': hoja.title,
        'sha256': hash_zip,
        'obtenido': '2026-11-27',
        'revisado': '2026-11-27',
    }
    registros = []
    fila_energia = cabecera + 8 + int(tiene_transporte)
    comunes = [
        cargo(cabecera + 6, 'servicio_publico', 'exento', 'CLP/kWh'),
        cargo(fila_energia, 'energia', 'con_iva', 'CLP/kWh'),
        cargo(fila_energia + 1, 'compras_potencia', 'con_iva', 'CLP/kWh'),
    ]
    if tiene_transporte:
        comunes.append(cargo(cabecera + 7, 'transporte', 'con_iva', 'CLP/kWh'))
    for tramo in range(1, 7):
        registros.append({
            'id': f'{empresa_id}-{comuna_id}-bt1-aereo-etr{tramo}-fet1-2026-11',
            'region': region_id, 'region_nombre': region,
            'comuna': comuna_id, 'comuna_nombre': comuna,
            'distribuidora': empresa_id, 'distribuidora_nombre': empresa,
            'opcion': 'BT1', 'red': 'Aéreo', 'tramo': tramo, 'fet': 1,
            'condicion': hoja[f'B{etr + tramo}'].value.strip() + '. FET 1 hasta 350 kWh mensuales del suministro.',
            'vigente_desde': '2026-11-01', 'vigente_hasta': None,
            'mes_revisado': '2026-11',
            'fuente': fuente['id'],
            'cargo_fijo': cargo(cabecera + 4, 'administracion', 'con_iva', 'CLP/mes'),
            'componentes': [
                *comunes,
                cargo(fila_energia + 1 + tramo, 'distribucion_etr', 'con_iva', 'CLP/kWh'),
            ],
        })
    return fuente, registros


if __name__ == '__main__':
    destino = Path(__file__).with_name('catalogo.json')
    datos = importar(Path(sys.argv[1]))
    incorporar(datos, destino.parent / 'origen')
    destino.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
