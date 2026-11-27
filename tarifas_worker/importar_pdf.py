"""Extrae BT1 para los primeros suministros revisados de Enel y CGE."""
import hashlib
import re
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader

ENEL_URL = (
    'https://www.enel.cl/content/dam/enel-cl/es/personas/informacion-de-utilidad/'
    'tarifas-y-reglamentos/tarifas/tarifas-reguladas/2026/'
    'Enel%20Distribuci%C3%B3n%20Chile%20SA._Tarifas%20Suministro%20El%C3%A9ctrico'
    '%208T_%20VAD%205T%20Noviembre%20de%202026.pdf'
)
CGE_URL = (
    'https://legales.elmostrador.cl/c_avisos/imagenes/Tarifas%20de%20Suministro%20'
    'El%C3%A9ctrico%20vigentes%20a%20partir%20del%201%20de%20noviembre%202026.pdf'
)
NUMERO = r'\d+(?:\.\d{3})*,\d+'


def decimales(linea):
    return [
        str(Decimal(valor.replace('.', '').replace(',', '.')))
        for valor in re.findall(NUMERO, linea)
    ]


def cargo(clave, valor, concepto, ubicacion, unidad='CLP/kWh', impuesto='con_iva'):
    return {
        'clave': clave, 'valor': valor, 'concepto': concepto, 'unidad': unidad,
        'impuesto': impuesto, 'celda': ubicacion,
    }


def fuente(archivo, id_fuente, emisor, url):
    return {
        'id': id_fuente, 'emisor': emisor, 'titulo': 'Tarifas de Suministro Eléctrico, noviembre de 2026',
        'url': url, 'hoja': 'Página 1', 'sha256': hashlib.sha256(archivo.read_bytes()).hexdigest(),
        'obtenido': '2026-11-27', 'revisado': '2026-11-27',
    }


def registro(fuente, comuna, nombre, distribuidora, red, tramo, fijo, componentes):
    return {
        'id': f'{distribuidora}-{comuna}-bt1-etr{tramo}-fet1-2026-11',
        'region': 'metropolitana', 'region_nombre': 'Metropolitana',
        'comuna': comuna, 'comuna_nombre': nombre,
        'distribuidora': distribuidora, 'distribuidora_nombre': fuente['emisor'],
        'opcion': 'BT1', 'red': red, 'tramo': tramo, 'fet': 1,
        'condicion': f'ETR {tramo} según promedio del año anterior. FET 1 hasta 350 kWh mensuales del suministro.',
        'vigente_desde': '2026-11-01', 'vigente_hasta': None, 'mes_revisado': '2026-11',
        'fuente': fuente['id'], 'cargo_fijo': fijo, 'componentes': componentes,
    }


def importar_enel(archivo):
    texto = PdfReader(archivo).pages[0].extract_text()
    if not all(dato in texto for dato in ('Cerrillos Cerro Navia Colina', 'noviembre-2026', 'Página 1 de 18')):
        raise ValueError('Cambió la cabecera o vigencia de Enel.')
    f = fuente(archivo, 'enel-2026-11', 'Enel Distribución Chile', ENEL_URL)
    lineas = texto.splitlines()

    def valor(texto_fila, columna=1):
        fila = next(linea for linea in lineas if texto_fila in linea and decimales(linea))
        valores = decimales(fila)
        if len(valores) != 34:
            raise ValueError(f'Cambió la matriz Enel: {texto_fila}')
        return valores[columna]

    fijo = cargo('administracion', valor('Cargo fijo mensual'), 'Cargo fijo mensual',
                 'p. 1 Cerrillos, cargo fijo', 'CLP/mes')
    comunes = [
        cargo('servicio_publico', valor('según tramo de consumo)', 0), 'Cargo por servicio público',
              'p. 1 Cerrillos, servicio público, exento', impuesto='exento'),
        cargo('transporte', valor('Transporte de electricidad (2)'), 'Transporte de electricidad',
              'p. 1 Cerrillos, subtotal (2)'),
        cargo('energia', valor('Cargo por energía ($/kWh)'), 'Cargo por energía', 'p. 1 Cerrillos, cargo (3)'),
        cargo('compras_potencia', valor('Cargo por compras de potencia ($/kWh)'),
              'Cargo por compras de potencia', 'p. 1 Cerrillos, cargo (4)'),
    ]
    return f, [
        registro(f, 'cerrillos', 'Cerrillos', 'enel-distribucion-chile', 'BT_AA', tramo, fijo, [
            *comunes,
            cargo('distribucion_etr', valor(f'BT_AA T{tramo} '), 'Potencia base en distribución',
                  f'p. 1 Cerrillos, cargo (5), BT_AA T{tramo}'),
        ])
        for tramo in range(1, 7)
    ]


def importar_cge(archivo):
    pdf = PdfReader(archivo)
    texto = pdf.pages[0].extract_text()
    fila = next(linea for linea in texto.splitlines() if linea.startswith('CGE DISTRIBUCIÓN Alhué STxE-6-A Aéreo '))
    if '1 de noviembre de 2026' not in texto or len(decimales(fila)) < 15:
        raise ValueError('Cambió la cabecera, estructura o vigencia de CGE.')
    f = fuente(archivo, 'cge-2026-11', 'CGE Distribución', CGE_URL)
    f['hoja'] = 'Páginas 1 y 3'
    valores = decimales(fila)[:15]
    fijo = cargo('administracion', valores[0], 'Cargo fijo mensual',
                 'p. 1 Alhué STxE-6-A', 'CLP/mes')
    comunes = [
        cargo('servicio_publico', valores[2], 'Cargo por servicio público',
              'p. 1 Alhué, columna 1 del cargo público', impuesto='exento'),
        cargo('transporte', valores[1], 'Cargo por uso del sistema de transmisión', 'p. 1 Alhué'),
        cargo('energia', valores[7], 'Cargo por energía', 'p. 1 Alhué'),
        cargo('compras_potencia', valores[8], 'Cargo por compras de potencia', 'p. 1 Alhué'),
    ]
    registros = [
        registro(f, 'alhue', 'Alhué', 'cge-distribucion', 'Aéreo', tramo, fijo, [
            *comunes,
            cargo('distribucion_etr', valores[8 + tramo], 'Potencia base en distribución',
                  f'p. 1 Alhué, columna ETR {tramo}'),
        ])
        for tramo in range(1, 7)
    ]
    for tarifa in registros:
        tarifa['sector'] = 'STxE-6-A'
    return f, registros


def incorporar(catalogo, directorio):
    for importar, nombre in (
        (importar_enel, 'enel-2026-11.pdf'), (importar_cge, 'cge-2026-11.pdf'),
    ):
        f, tarifas = importar(Path(directorio) / nombre)
        catalogo['fuentes'].append(f)
        catalogo['tarifas'].extend(tarifas)
