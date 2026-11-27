"""Importa las columnas BT1 de los pliegos regulados de noviembre de 2026."""
import hashlib
import json
import sys
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
from importar_pdf import decimales, incorporar, importes_fet
from territorio import cargar_territorios, slug

URL = (
    'https://webserver-websaesa-prd.lfr.cloud/documents/37727/10411315/2026.11.zip/'
    '1a7851e8-9c4e-c67b-ff67-160f44c73810?t=1793195198468'
)
SUMINISTROS = (
    ('Edelaysen', 6, 179, 185),
    ('Saesa', 10, 236, 242),
    ('Frontel', 6, 198, 204),
    ('Luz Osorno', 6, 197, 203),
)


def importar(archivo):
    contenido = archivo.read_bytes()
    fuentes, registros = [], []
    with ZipFile(BytesIO(contenido)) as paquete:
        for suministro in SUMINISTROS:
            titulo = f'2026.11 Suministro Regulado {suministro[0]}.xlsx'
            libro, = [nombre for nombre in paquete.namelist() if nombre.endswith('/' + titulo)]
            hoja = load_workbook(BytesIO(paquete.read(libro)), data_only=True).worksheets[0]
            fuentes_libro, tarifas = extraer(hoja, suministro, titulo, hashlib.sha256(contenido).hexdigest())
            fuentes.append(fuentes_libro)
            registros.extend(tarifas)
    return {'version': '2026-11-27.3', 'fuentes': fuentes, 'tarifas': registros}


def extraer(hoja, suministro, titulo, hash_zip):
    empresa, cabecera, fet, etr = suministro
    empresa_id = slug(empresa)
    territorios = cargar_territorios()
    if not hoja[f'B{cabecera + 3}'].value.startswith('Tarifa BT1'):
        raise ValueError('Cambió el bloque BT1.')
    if '01 de noviembre de 2026' not in hoja[f'B{cabecera - 1}'].value:
        raise ValueError('Cambió la vigencia del pliego.')
    if '350 kWh' not in hoja[f'B{fet}'].value or 'Exento del cargo' not in hoja[f'E{fet}'].value:
        raise ValueError('Cambió el límite FET.')

    tiene_transporte = empresa_id != 'edelaysen'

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
    recargos = [valor for fila in range(fet + 1, fet + 5) for valor in decimales(hoja[f'E{fila}'].value)]
    omitidas = []
    for col in range(4, hoja.max_column):
        encabezado = hoja.cell(cabecera, col).value
        if not isinstance(encabezado, str) or ' - ' not in encabezado:
            continue
        nombre, red = (parte.strip() for parte in encabezado.rsplit(' - ', 1))
        territorio = territorios.get(slug(nombre))
        if not territorio or hoja.cell(cabecera + 2, col + 1).value != '$ C/IVA':
            omitidas.append(encabezado)
            continue
        comuna = territorio['comuna']

        def cargo(fila, clave, impuesto, unidad):
            celda = hoja.cell(fila, col + 1)
            valor = celda.value
            if not isinstance(valor, (float, int)) or valor < 0:
                raise ValueError(f'Valor inválido en {celda.coordinate}.')
            if hoja[f'C{fila}'].value.strip() != {'CLP/mes': '$/mes', 'CLP/kWh': '$/kWh'}[unidad]:
                raise ValueError(f'Unidad inválida en C{fila}.')
            return {
                'clave': clave, 'impuesto': impuesto, 'unidad': unidad,
                'valor': str(Decimal(str(valor)).quantize(Decimal('0.001'))),
                'celda': celda.coordinate, 'concepto': hoja[f'B{fila}'].value.strip(),
            }

        try:
            fijo = cargo(cabecera + 4, 'administracion', 'con_iva', 'CLP/mes')
            comunes = [
                cargo(cabecera + 6, 'servicio_publico', 'exento', 'CLP/kWh'),
                cargo(fila_energia, 'energia', 'con_iva', 'CLP/kWh'),
                cargo(fila_energia + 1, 'compras_potencia', 'con_iva', 'CLP/kWh'),
            ]
            if tiene_transporte:
                comunes.append(cargo(cabecera + 7, 'transporte', 'con_iva', 'CLP/kWh'))
            distribucion = [cargo(fila_energia + 1 + tramo, 'distribucion_etr', 'con_iva', 'CLP/kWh')
                            for tramo in range(1, 7)]
        except ValueError as exc:
            omitidas.append(f'{encabezado}: {exc}')
            continue
        for tramo, variable in enumerate(distribucion, 1):
            registros.append({
                'id': f'{empresa_id}-{comuna}-bt1-{slug(red)}-etr{tramo}-fet1-2026-11',
                **territorio, 'distribuidora': empresa_id, 'distribuidora_nombre': empresa,
                'opcion': 'BT1', 'red': red, 'tramo': tramo, 'fet': 1,
                'condicion': hoja[f'B{etr + tramo}'].value.strip(),
                'vigente_desde': '2026-11-01', 'vigente_hasta': None, 'mes_revisado': '2026-11',
                'fuente': fuente['id'], 'cargo_fijo': fijo, 'componentes': [*comunes, variable],
                'servicio_publico_fet': importes_fet(comunes[0]['valor'], recargos),
            })
    print('Exclusiones', empresa, omitidas)
    return fuente, registros


if __name__ == '__main__':
    destino = Path(__file__).with_name('catalogo.json')
    datos = importar(Path(sys.argv[1]))
    incorporar(datos, destino.parent / 'origen')
    ids = [tarifa['id'] for tarifa in datos['tarifas']]
    if len(ids) != len(set(ids)):
        raise ValueError('La importación produjo identificadores duplicados.')
    cabecera = json.dumps({k: v for k, v in datos.items() if k != 'tarifas'}, ensure_ascii=False)
    filas = ',\n'.join(json.dumps(fila, ensure_ascii=False, separators=(',', ':')) for fila in datos['tarifas'])
    destino.write_text(cabecera[:-1] + ', "tarifas": [\n' + filas + '\n]}\n', encoding='utf-8')
