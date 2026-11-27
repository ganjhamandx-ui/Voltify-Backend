"""Cruza comunas publicadas con el listado CUT de SUBDERE."""
import re
import unicodedata
from pathlib import Path

import xlrd


def slug(texto):
    normal = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', normal).strip('-')


def cargar_territorios():
    ruta = Path(__file__).with_name('origen') / 'CUT_2018_v04.xls'
    hoja = xlrd.open_workbook(ruta).sheet_by_index(0)
    nombres_regionales = {'08': 'Biobío', '11': 'Aysén', '13': 'Metropolitana'}
    territorios = {}
    for indice in range(1, hoja.nrows):
        codigo, region, _, _, _, cut, comuna = hoja.row_values(indice)
        region = nombres_regionales.get(codigo, region)
        clave = slug(comuna)
        territorios[clave] = {
            'region': slug(region), 'region_nombre': region,
            'comuna': clave, 'comuna_nombre': comuna, 'cut': cut,
        }
    for alias, clave in {
        'alto-bio-bio': 'alto-biobio', 'coihaique': 'coyhaique',
        'aisen': 'aysen', 'ohiggins': 'o-higgins',
        's-juan-de-la-costa': 'san-juan-de-la-costa', 'sta-barbara': 'santa-barbara',
        'paihuano': 'paiguano',
    }.items():
        if clave in territorios:
            territorios[alias] = territorios[clave]
    # Mantiene las claves públicas existentes para estas denominaciones.
    if 'alto-bio-bio' in territorios:
        territorios['alto-bio-bio'] = {**territorios['alto-bio-bio'],
                                      'comuna': 'alto-bio-bio', 'comuna_nombre': 'Alto Bío Bío'}
        territorios['alto-biobio'] = territorios['alto-bio-bio']
    return territorios
