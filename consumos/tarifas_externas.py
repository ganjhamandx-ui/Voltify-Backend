"""Transporte HTTPS y cálculo mensual con cargos del catálogo independiente."""
import json
import re
from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.utils.text import slugify


class TarifaNoDisponible(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(codigo)


class SinRedirecciones(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def consultar(recurso, parametros):
    base = settings.VOLTIFY_TARIFF_API_URL.rstrip('/')
    url = urlsplit(base)
    if url.scheme != 'https' or not url.hostname or any(
        (url.username, url.password, url.path, url.query, url.fragment)
    ):
        raise TarifaNoDisponible('proveedor_sin_configurar')
    solicitud = Request(f'{base}/v1/{recurso}?{urlencode(parametros)}', headers={
        'Accept': 'application/json', 'User-Agent': 'Voltify/1.0',
    })
    try:
        with build_opener(SinRedirecciones()).open(solicitud, timeout=3) as respuesta:
            if respuesta.headers.get_content_type() != 'application/json':
                raise TarifaNoDisponible('respuesta_invalida')
            cuerpo = respuesta.read(256_001)
            if len(cuerpo) > 256_000:
                raise TarifaNoDisponible('respuesta_invalida')
            datos = json.loads(cuerpo)
            if not isinstance(datos, dict) or not isinstance(datos.get('version'), str) or not datos['version']:
                raise TarifaNoDisponible('respuesta_invalida')
            return datos
    except HTTPError as exc:
        codigo = {404: 'sin_cobertura', 409: 'tarifa_ambigua', 422: 'condiciones_requeridas'}
        raise TarifaNoDisponible(codigo.get(exc.code, 'proveedor_no_disponible')) from exc
    except (URLError, OSError):
        raise TarifaNoDisponible('proveedor_no_disponible') from None
    except (ValueError, RecursionError):
        raise TarifaNoDisponible('respuesta_invalida') from None


def territorios():
    datos = consultar('cobertura', {}).get('datos')
    resultado = {}
    if not isinstance(datos, list):
        raise TarifaNoDisponible('respuesta_invalida')
    for fila in datos:
        if not isinstance(fila, dict):
            raise TarifaNoDisponible('respuesta_invalida')
        claves = tuple(fila.get(campo) for campo in ('region', 'comuna', 'distribuidora'))
        nombres = tuple(fila.get(f'{campo}_nombre') for campo in ('region', 'comuna', 'distribuidora'))
        if any(not isinstance(nombre, str) or not nombre.strip() or len(nombre) > 100 for nombre in nombres):
            raise TarifaNoDisponible('respuesta_invalida')
        if any(not isinstance(clave, str) or not re.fullmatch(r'[a-z0-9-]{1,100}', clave) for clave in claves):
            raise TarifaNoDisponible('respuesta_invalida')
        if tuple(map(slugify, nombres)) != claves or (claves in resultado and resultado[claves] != nombres):
            raise TarifaNoDisponible('respuesta_invalida')
        resultado[claves] = nombres
    return resultado


def importe(cargo, unidad):
    if cargo['unidad'] != unidad or cargo['impuesto'] not in ('con_iva', 'exento'):
        raise ValueError('Unidad o impuesto desconocido')
    if not all(isinstance(cargo.get(campo), str) and cargo[campo] for campo in (
        'concepto', 'celda', 'clave', 'valor',
    )):
        raise ValueError('Cargo incompleto')
    valor = Decimal(cargo['valor'])
    if not valor.is_finite() or not 0 <= valor <= 1_000_000:
        raise ValueError('Cargo fuera de rango')
    return valor


def estimar_mes(kwh, inicio, fin, suministro):
    """Prorratea el cargo fijo por días calendario; fin es inclusivo."""
    if inicio > fin or (inicio.year, inicio.month) != (fin.year, fin.month):
        raise ValueError('El intervalo debe pertenecer a un mismo mes.')
    if not kwh.is_finite() or kwh < 0:
        raise ValueError('El consumo debe ser no negativo.')
    mes = inicio.strftime('%Y-%m')
    datos = consultar('tarifas', {**suministro, 'mes': mes})
    try:
        tarifa = datos['tarifa']
        desde = date.fromisoformat(tarifa['vigente_desde'])
        hasta = date.fromisoformat(tarifa['vigente_hasta']) if tarifa['vigente_hasta'] else None
        if tarifa['mes_revisado'] != mes or inicio < desde or (hasta and fin > hasta):
            raise ValueError('Vigencia incompatible')
        if any(tarifa.get(clave) != valor for clave, valor in suministro.items()):
            raise ValueError('Suministro o condiciones incompatibles')
        fuente = tarifa['fuente']
        enlace = urlsplit(fuente['url'])
        if enlace.scheme != 'https' or not enlace.hostname or enlace.username or enlace.password or not all(
            isinstance(fuente.get(campo), str) and fuente[campo]
            for campo in ('id', 'emisor', 'titulo', 'hoja', 'sha256', 'obtenido', 'revisado')
        ) or not re.fullmatch(r'[a-f0-9]{64}', fuente['sha256']) or not all(
            isinstance(tarifa.get(campo), str) and tarifa[campo] for campo in ('id', 'condicion')
        ):
            raise ValueError('Procedencia incompleta')
        date.fromisoformat(fuente['obtenido'])
        date.fromisoformat(fuente['revisado'])
        cargos = tarifa['componentes']
        claves = [cargo['clave'] for cargo in cargos]
        esperadas = {'servicio_publico', 'energia', 'compras_potencia', 'distribucion_etr'}
        if tarifa['distribuidora'] != 'edelaysen':
            esperadas.add('transporte')
        if suministro.get('fet') != 1 or tarifa.get('fet') != 1:
            raise ValueError('Tramo FET incompatible')
        if kwh > 350:
            raise TarifaNoDisponible('condiciones_requeridas')
        if set(claves) != esperadas or len(claves) != len(esperadas):
            raise ValueError('Componentes incompletos o duplicados')
        tasa = sum(importe(cargo, 'CLP/kWh') for cargo in cargos)
        if tasa <= 0:
            raise ValueError('Tarifa variable inválida')
        fijo = importe(tarifa['cargo_fijo'], 'CLP/mes')
        if tarifa['cargo_fijo']['clave'] != 'administracion' or any(
            cargo['impuesto'] != ('exento' if cargo['clave'] == 'servicio_publico' else 'con_iva')
            for cargo in cargos
        ):
            raise ValueError('Clasificación de los cargos incompatible')
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        raise TarifaNoDisponible('respuesta_invalida') from None

    dias = (fin - inicio).days + 1
    fijo *= Decimal(dias) / monthrange(inicio.year, inicio.month)[1]
    variable = (tasa * kwh).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    fijo = fijo.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return {
        'version': datos['version'], 'tarifa': tarifa, 'kwh': str(kwh),
        'precio_kwh': str(tasa), 'variable_clp': str(variable),
        'cargo_fijo_clp': str(fijo), 'total_estimado_clp': str(variable + fijo),
        'desde': inicio.isoformat(), 'hasta': fin.isoformat(),
    }


def estimar_consumos(perfil, datos):
    from django.db.models import Sum

    from .models import Consumo

    suministro = {
        'region': slugify(perfil.comuna.region),
        'comuna': slugify(perfil.comuna.nombre_comuna),
        'distribuidora': slugify(perfil.empresa.nombre_empresa),
        **{campo: datos[campo] for campo in ('opcion', 'red', 'tramo', 'fet', 'sector') if campo in datos},
    }
    consumos = Consumo.objects.filter(usuario=perfil)
    inicio, fin = datos['desde'], datos['hasta']
    periodos = []
    while inicio <= fin:
        cierre = min(fin, inicio.replace(day=monthrange(inicio.year, inicio.month)[1]))
        kwh = consumos.filter(fecha__date__range=(inicio, cierre)).aggregate(
            total=Sum('consumo_kwh', default=Decimal('0')),
        )['total']
        periodos.append(estimar_mes(kwh, inicio, cierre, suministro))
        if cierre == fin:
            break
        inicio = date.fromordinal(cierre.toordinal() + 1)
    return {
        'periodos': periodos,
        'total_estimado_clp': str(sum(Decimal(p['total_estimado_clp']) for p in periodos)),
    }
