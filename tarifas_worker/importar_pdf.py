"""Extrae tablas residenciales BT1 y sus recargos publicados."""
import hashlib
import re
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader

from territorio import cargar_territorios, slug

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


def registro(fuente, territorio, distribuidora, red, tramo, fijo, componentes):
    comuna = territorio['comuna']
    return {
        'id': f'{distribuidora}-{comuna}-bt1-etr{tramo}-fet1-2026-11',
        **territorio,
        'distribuidora': distribuidora, 'distribuidora_nombre': fuente['emisor'],
        'opcion': 'BT1', 'red': red, 'tramo': tramo, 'fet': 1,
        'condicion': f'ETR {tramo} según promedio del año anterior. Cargo por servicio público según el consumo mensual facturado.',
        'vigente_desde': '2026-11-01', 'vigente_hasta': None, 'mes_revisado': '2026-11',
        'fuente': fuente['id'], 'cargo_fijo': fijo, 'componentes': componentes,
    }


PERIODOS_ENEL = {'09': 'Septiembre', '10': 'Octubre', '11': 'Noviembre'}


COLUMNAS_ENEL = (
    ('Cerrillos', 'Cerro Navia', 'Colina', 'Conchalí', 'Estación Central', 'Huechuraba',
     'Independencia', 'La Cisterna', 'La Florida', 'La Granja', 'La Reina', 'Lampa',
     'Las Condes', 'Lo Barnechea', 'Lo Espejo', 'Lo Prado', 'Macul'),
    ('Maipú', 'Ñuñoa', 'Pedro Aguirre Cerda', 'Peñalolén', 'Providencia', 'Pudahuel',
     'Quilicura', 'Quinta Normal', 'Recoleta', 'Renca', 'San Joaquín', 'San Miguel',
     'San Ramón', 'Santiago', 'Tiltil', 'Tiltil', 'Vitacura'),
)


def importes_fet(base, recargos):
    if len(recargos) != 4:
        raise ValueError('El pliego no contiene cuatro recargos mensuales verificables.')
    return [base, *[str(Decimal(base) + Decimal(recargo)) for recargo in recargos]]


def importar_enel(archivo, mes='11'):
    territorios = cargar_territorios()
    nombre_mes = PERIODOS_ENEL[mes]
    periodo = f'2026-{mes}'
    pdf = PdfReader(archivo)
    texto_publicacion = pdf.pages[0].extract_text()
    if not all(dato in texto_publicacion.lower() for dato in (f'{nombre_mes.lower()}-2026', 'página 1 de 18')):
        raise ValueError('Cambió la vigencia de Enel.')
    fuente_enel = fuente(archivo, f'enel-{periodo}', 'Enel Distribución Chile',
                         ENEL_URL.replace('Noviembre', nombre_mes))
    fuente_enel.update(titulo=f'Tarifas de Suministro Eléctrico, {nombre_mes.lower()} de 2026', hoja='Páginas 1 y 2')
    registros = []
    for pagina, comunas in enumerate(COLUMNAS_ENEL, start=1):
        texto = pdf.pages[pagina - 1].extract_text()
        if f'Página {pagina} de 18' not in texto or any(nombre.lower() not in texto.lower() for nombre in comunas):
            raise ValueError(f'Cambió la cabecera Enel de la página {pagina}')
        lineas = texto.splitlines()
        recargos = [valor for linea in lineas if 'Recargo' in linea
                    for valor in decimales(linea)]
        matriz = {}
        filas = ['Cargo fijo mensual', 'según tramo de consumo)', 'Transporte de electricidad (2)',
                 'Cargo por energía ($/kWh)', 'Cargo por compras de potencia ($/kWh)']
        redes = ('BT_AA', 'BT_SA', 'BT_AS', 'BT_SS')
        filas += [f'{red} T{tramo} ' for red in redes for tramo in range(1, 7)]
        for fila in filas:
            valores = next(decimales(linea) for linea in lineas if fila in linea and decimales(linea))
            if len(valores) != 2 * len(comunas):
                raise ValueError(f'Cambió la matriz Enel: {fila}')
            matriz[fila] = valores
        for indice, nombre in enumerate(comunas):
            # El pliego repite Tiltil con importes distintos sin un sector identificable
            # en el encabezado BT1. Evita publicar una combinación que parezca única.
            if comunas.count(nombre) > 1:
                continue
            territorio = territorios[slug(nombre)]
            comuna = territorio['comuna']
            ubicacion = f'p. {pagina} {nombre}, columna {indice + 1}'
            neto, bruto = 2 * indice, 2 * indice + 1
            fijo = cargo('administracion', matriz['Cargo fijo mensual'][bruto], 'Cargo fijo mensual',
                         ubicacion, 'CLP/mes')
            servicio = matriz['según tramo de consumo)'][neto]
            comunes = [
                cargo('servicio_publico', servicio, 'Cargo por servicio público', ubicacion, impuesto='exento'),
                cargo('transporte', matriz['Transporte de electricidad (2)'][bruto],
                      'Transporte de electricidad', ubicacion),
                cargo('energia', matriz['Cargo por energía ($/kWh)'][bruto], 'Cargo por energía', ubicacion),
                cargo('compras_potencia', matriz['Cargo por compras de potencia ($/kWh)'][bruto],
                      'Cargo por compras de potencia', ubicacion),
            ]
            for red in redes:
                for tramo in range(1, 7):
                    tarifa = registro(fuente_enel, territorio, 'enel-distribucion-chile', red, tramo, fijo, [
                        *comunes,
                        cargo('distribucion_etr', matriz[f'{red} T{tramo} '][bruto],
                              'Potencia base en distribución', f'{ubicacion}, {red} T{tramo}'),
                    ])
                    tarifa.update(
                        id=f'enel-distribucion-chile-{comuna}-bt1-{red.lower()}-etr{tramo}-fet1-{periodo}',
                        vigente_desde=f'{periodo}-01', mes_revisado=periodo,
                        servicio_publico_fet=importes_fet(servicio, recargos),
                    )
                    if mes == '11' and comuna == 'cerrillos' and red == 'BT_AA':
                        tarifa['id'] = f'enel-distribucion-chile-cerrillos-bt1-etr{tramo}-fet1-2026-11'
                    registros.append(tarifa)
    return fuente_enel, registros


def importar_cge(archivo):
    territorios = cargar_territorios()
    pdf = PdfReader(archivo)
    f = fuente(archivo, 'cge-2026-11', 'CGE Distribución', CGE_URL)
    f['hoja'] = 'Páginas 1 a 3, tabla BT1'
    registros = []
    omitidas = set()
    ids = set()
    patron = re.compile(r'^(CGE DISTRIBUCIÓN|CONAFE|ELECDA|ELIQSA|EMELAT|EMELARI) (.+?)\s*(STx\S+) (.+?) (?=\d[\d.]*,\d)')
    for numero, pagina in enumerate(pdf.pages[:3], 1):
        texto = pagina.extract_text()
        if numero == 1 and '1 de noviembre de 2026' not in texto:
            raise ValueError('Cambió la vigencia de CGE.')
        for linea in texto.splitlines():
            if 'STx' not in linea:
                continue
            fila = patron.match(linea)
            if not fila or len(decimales(linea)) < 15:
                omitidas.add(f'p. {numero}: fila CGE de estructura incompatible')
                continue
            empresa, nombre, sector, red = fila.groups()
            empresa = 'CGE Distribución' if empresa == 'CGE DISTRIBUCIÓN' else empresa
            territorio = territorios.get(slug(nombre))
            if not territorio:
                omitidas.add(f'CGE: {nombre}, comuna sin correspondencia CUT')
                continue
            valores = decimales(linea)[:15]
            ubicacion = f'p. {numero} {nombre} {sector}'
            fijo = cargo('administracion', valores[0], 'Cargo fijo mensual', ubicacion, 'CLP/mes')
            comunes = [
                cargo('servicio_publico', valores[2], 'Cargo por servicio público', ubicacion, impuesto='exento'),
                cargo('transporte', valores[1], 'Cargo por uso del sistema de transmisión', ubicacion),
                cargo('energia', valores[7], 'Cargo por energía', ubicacion),
                cargo('compras_potencia', valores[8], 'Cargo por compras de potencia', ubicacion),
            ]
            for tramo in range(1, 7):
                tarifa = registro({**f, 'emisor': empresa}, territorio, slug(empresa), red, tramo, fijo, [
                    *comunes,
                    cargo('distribucion_etr', valores[8 + tramo], 'Potencia base en distribución',
                          f'{ubicacion}, columna ETR {tramo}'),
                ])
                if territorio['comuna'] != 'alhue' or sector != 'STxE-6-A' or red != 'Aéreo':
                    tarifa['id'] = tarifa['id'].replace('-bt1-', f'-bt1-{slug(sector)}-{slug(red)}-')
                if tarifa['id'] in ids:
                    raise ValueError(f'CGE publicó varias filas con la misma identidad: {ubicacion}')
                ids.add(tarifa['id'])
                tarifa.update(sector=sector, servicio_publico_fet=valores[2:7])
                registros.append(tarifa)
    print('Exclusiones CGE:', sorted(omitidas))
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
