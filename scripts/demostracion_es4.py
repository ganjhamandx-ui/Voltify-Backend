"""Ejercita la API con una cuenta de prueba y un artefacto desechable."""
import argparse
from getpass import getpass
from http.cookiejar import CookieJar
import json
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener


def ejecutar(base, correo):
    cookies = CookieJar()
    cliente = build_opener(HTTPCookieProcessor(cookies))

    def solicitar(ruta, metodo='GET', cuerpo=None, headers=None):
        solicitud = Request(base + ruta, data=cuerpo, method=metodo, headers=headers or {})
        try:
            respuesta = cliente.open(solicitud, timeout=15)
        except HTTPError as exc:
            respuesta = exc
        with respuesta:
            contenido = respuesta.read()
            datos = json.loads(contenido) if respuesta.headers.get_content_type() == 'application/json' else None
            return respuesta.status, datos

    def csrf():
        return next(cookie.value for cookie in cookies if cookie.name == 'csrftoken')

    print('Sin autenticación:', solicitar('/api/v1/artefactos/')[0])
    solicitar('/iniciar-sesion/')
    solicitar('/iniciar-sesion/', 'POST', urlencode({
        'correo': correo, 'contrasena': getpass('Contraseña de la cuenta de prueba: '),
        'csrfmiddlewaretoken': csrf(),
    }).encode(), {'Content-Type': 'application/x-www-form-urlencoded', 'Referer': base + '/iniciar-sesion/'})
    estado, datos = solicitar('/api/v1/token/', 'POST', b'', {
        'X-CSRFToken': csrf(), 'Referer': base + '/iniciar-sesion/',
    })
    if estado != 200:
        raise SystemExit(f'Emisión JWT rechazada ({estado}).')
    auth = {'Authorization': 'Bearer ' + datos['access'], 'Content-Type': 'application/json'}

    def api(ruta, metodo='GET', cuerpo=None):
        estado, datos = solicitar(ruta, metodo, json.dumps(cuerpo).encode() if cuerpo is not None else None, auth)
        print(metodo, ruta, estado, json.dumps(datos, ensure_ascii=False))
        return estado, datos

    lista = '/api/v1/artefactos/'
    api(lista, 'POST', {'nombre_artefacto': 'Prueba inválida ES4', 'potencia_nominal_w': '0'})
    estado, artefacto = api(lista, 'POST', {'nombre_artefacto': 'Demostración ES4', 'potencia_nominal_w': '450'})
    if estado != 201:
        raise SystemExit('El alta requiere permiso de artefactos y un perfil Voltify.')
    detalle = f"{lista}{artefacto['id_artefacto']}/"
    try:
        api(detalle)
        api(detalle, 'PUT', {'nombre_artefacto': 'Demostración ES4', 'potencia_nominal_w': '550'})
        api(detalle, 'PATCH', {'potencia_nominal_w': '600'})
        api(detalle)
    finally:
        api(detalle, 'DELETE')
    api(detalle)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('correo', help='Correo de una cuenta Voltify de prueba')
    parser.add_argument('--base', default='http://127.0.0.1:8000')
    args = parser.parse_args()
    url = urlsplit(args.base)
    if url.scheme != 'https' and (url.scheme != 'http' or url.hostname not in ('127.0.0.1', 'localhost')):
        parser.error('Usa HTTPS o una instalación local en loopback.')
    ejecutar(args.base.rstrip('/'), args.correo)
