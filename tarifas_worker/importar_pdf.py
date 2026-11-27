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


PERIODOS_ENEL = {'09': 'Septiembre', '10': 'Octubre', '11': 'Noviembre'}


def importar_enel(archivo, mes='11'):
    nombre_mes = PERIODOS_ENEL[mes]
    periodo = f'2026-{mes}'
    pdf = PdfReader(archivo)
    texto_publicacion = pdf.pages[0].extract_text()
    if not all(dato in texto_publicacion.lower() for dato in (f'{nombre_mes.lower()}-2026', 'página 1 de 18')):
        raise ValueError('Cambió la vigencia de Enel.')
    f = fuente(archivo, f'enel-{periodo}', 'Enel Distribución Chile', ENEL_URL.replace('Noviembre', nombre_mes))
    f.update(titulo=f'Tarifas de Suministro Eléctrico, {nombre_mes.lower()} de 2026', hoja='Páginas 1 y 2')
    registros = []
    # Página 2: Santiago es el 14.º par neto/bruto, entre San Ramón y Tiltil.
    for pagina, comuna, nombre, encabezado, columna in (
        (1, 'cerrillos', 'Cerrillos', 'Cerrillos Cerro Navia Colina', 0),
        (2, 'santiago', 'Santiago', 'San Ramón Santiago Tiltil Tiltil Vitacura', 26),
    ):
        texto = pdf.pages[pagina - 1].extract_text()
        if encabezado not in texto or f'Página {pagina} de 18' not in texto:
            raise ValueError(f'Cambió el encabezado de Enel: {nombre}')
        lineas = texto.splitlines()
        ubicacion = f'p. {pagina} {nombre}'

        def valor(texto_fila, bruto=True):
            fila = next(linea for linea in lineas if texto_fila in linea and decimales(linea))
            valores = decimales(fila)
            if len(valores) != 34:
                raise ValueError(f'Cambió la matriz Enel: {texto_fila}')
            return valores[columna + int(bruto)]

        fijo = cargo('administracion', valor('Cargo fijo mensual'), 'Cargo fijo mensual',
                     f'{ubicacion}, cargo fijo', 'CLP/mes')
        comunes = [
            cargo('servicio_publico', valor('según tramo de consumo)', bruto=False), 'Cargo por servicio público',
                  f'{ubicacion}, servicio público, exento', impuesto='exento'),
            cargo('transporte', valor('Transporte de electricidad (2)'), 'Transporte de electricidad',
                  f'{ubicacion}, subtotal (2)'),
            cargo('energia', valor('Cargo por energía ($/kWh)'), 'Cargo por energía', f'{ubicacion}, cargo (3)'),
            cargo('compras_potencia', valor('Cargo por compras de potencia ($/kWh)'),
                  'Cargo por compras de potencia', f'{ubicacion}, cargo (4)'),
        ]
        for red in ('BT_AA', 'BT_SA', 'BT_AS', 'BT_SS'):
            for tramo in range(1, 7):
                tarifa = registro(f, comuna, nombre, 'enel-distribucion-chile', red, tramo, fijo, [
                    *comunes,
                    cargo('distribucion_etr', valor(f'{red} T{tramo} '), 'Potencia base en distribución',
                          f'{ubicacion}, cargo (5), {red} T{tramo}'),
                ])
                tarifa.update(
                    id=f'enel-distribucion-chile-{comuna}-bt1-{red.lower()}-etr{tramo}-fet1-{periodo}',
                    vigente_desde=f'{periodo}-01', mes_revisado=periodo,
                )
                # Preserva el identificador público ya utilizado para Cerrillos.
                if mes == '11' and comuna == 'cerrillos' and red == 'BT_AA':
                    tarifa['id'] = f'enel-distribucion-chile-cerrillos-bt1-etr{tramo}-fet1-2026-11'
                registros.append(tarifa)
    return f, registros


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
    directorio = Path(directorio)
    publicaciones = [importar_cge(directorio / 'cge-2026-11.pdf')]
    for mes in PERIODOS_ENEL:
        archivo = directorio / f'enel-2026-{mes}.pdf'
        if mes == '11' or archivo.exists():
            publicaciones.append(importar_enel(archivo, mes))
    for f, tarifas in publicaciones:
        catalogo['fuentes'].append(f)
        catalogo['tarifas'].extend(tarifas)
