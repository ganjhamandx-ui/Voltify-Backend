"""Transporte HTTPS y cálculo mensual con cargos del catálogo independiente."""
import json
import re
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone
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


def estimar_mes(kwh, inicio, fin, suministro, *, datos=None):
    """Prorratea el cargo fijo por días calendario; fin es inclusivo."""
    if inicio > fin or (inicio.year, inicio.month) != (fin.year, fin.month):
        raise ValueError('El intervalo debe pertenecer a un mismo mes.')
    if not kwh.is_finite() or kwh < 0:
        raise ValueError('El consumo debe ser no negativo.')
    mes = inicio.strftime('%Y-%m')
    if datos is None:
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


def claves_suministro(perfil):
    region = slugify(perfil.comuna.region)
    if region == 'region-metropolitana-de-santiago':
        region = 'metropolitana'
    return {
        'region': region,
        'comuna': slugify(perfil.comuna.nombre_comuna),
        'distribuidora': slugify(perfil.empresa.nombre_empresa) if perfil.empresa_id else '',
    }


def condiciones_publicadas(perfil):
    claves = claves_suministro(perfil)
    filas = consultar('cobertura', {}).get('datos')
    if not isinstance(filas, list):
        raise TarifaNoDisponible('respuesta_invalida')
    redes = {
        'BT_AA': 'Alta y baja tensión aéreas',
        'BT_SA': 'Alta tensión subterránea y baja tensión aérea',
        'BT_AS': 'Alta tensión aérea y baja tensión subterránea',
        'BT_SS': 'Alta y baja tensión subterráneas',
    }
    rangos = ('hasta 200', 'más de 200 a 210', 'más de 210 a 220',
              'más de 220 a 230', 'más de 230 a 240', 'más de 240')
    resultado = []
    for fila in filas:
        if not isinstance(fila, dict) or any(fila.get(campo) != valor for campo, valor in claves.items()):
            continue
        if not all(isinstance(fila.get(campo), str) and fila[campo] for campo in ('id', 'mes', 'opcion', 'red')):
            raise TarifaNoDisponible('respuesta_invalida')
        tramo = fila.get('tramo')
        if not re.fullmatch(r'[1-9][0-9]{3}-(0[1-9]|1[0-2])', fila['mes']) or type(tramo) is not int or not 1 <= tramo <= 6:
            raise TarifaNoDisponible('respuesta_invalida')
        resultado.append({
            **fila, 'red_etiqueta': redes.get(fila['red'], fila['red']),
            'etr_etiqueta': f'ETR {tramo} ({rangos[tramo - 1]} kWh)',
        })
    return resultado


def meses_del_periodo(inicio, fin):
    while inicio <= fin:
        cierre = min(fin, inicio.replace(day=monthrange(inicio.year, inicio.month)[1]))
        yield inicio, cierre
        inicio = cierre + timedelta(days=1)


def consumo_periodo(consumos, inicio, fin):
    return consumos.filter(fecha__date__range=(inicio, fin)).aggregate(
        total=Sum('consumo_kwh', default=Decimal('0')),
    )['total']


class CostosSuministro:
    """Resuelve cada mes una vez por pantalla; no persiste importes como tarifa."""

    def __init__(self, perfil):
        self.perfil = perfil
        self.claves = claves_suministro(perfil)
        self.tarifas = {}
        self.proveedor_disponible = True

    def cotizar(self, dia):
        mes = dia.strftime('%Y-%m')
        if mes not in self.tarifas:
            seleccion = self.perfil.condiciones_tarifarias.get(mes)
            cotizacion = None
            if seleccion and self.proveedor_disponible:
                primero = dia.replace(day=1)
                ultimo = dia.replace(day=monthrange(dia.year, dia.month)[1])
                kwh = consumo_periodo(self.perfil.consumo_set, primero, ultimo)
                try:
                    cotizacion = estimar_mes(kwh, primero, ultimo, {**self.claves, **seleccion})
                except TarifaNoDisponible as exc:
                    self.proveedor_disponible = exc.codigo not in (
                        'proveedor_no_disponible', 'proveedor_sin_configurar', 'respuesta_invalida',
                    )
            self.tarifas[mes] = cotizacion
        return self.tarifas[mes]

    def variable(self, consumo):
        cotizacion = self.cotizar(timezone.localtime(consumo.fecha).date())
        if cotizacion is not None:
            return consumo.consumo_kwh * Decimal(cotizacion['precio_kwh'])
        return None

    def periodo(self, consumos, inicio, fin):
        """Suma el variable y un fijo prorrateado por cada mes tocado."""
        if inicio is None or inicio > fin:
            return None, None, None
        variable = Decimal('0')
        fijo = Decimal('0')
        for desde, hasta in meses_del_periodo(inicio, fin):
            cotizacion = self.cotizar(desde)
            if cotizacion is None:
                return None, None, None
            kwh = consumo_periodo(consumos, desde, hasta)
            variable += (kwh * Decimal(cotizacion['precio_kwh'])).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            fijo_mensual = importe(cotizacion['tarifa']['cargo_fijo'], 'CLP/mes')
            dias = (hasta - desde).days + 1
            fijo += (fijo_mensual * dias /
                     monthrange(desde.year, desde.month)[1]).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return variable, fijo, variable + fijo


def estimar_consumos(perfil, datos):
    from .models import Consumo

    consumos = Consumo.objects.filter(usuario=perfil)
    periodos = []
    for inicio, cierre in meses_del_periodo(datos['desde'], datos['hasta']):
        explicitas = {campo: datos[campo] for campo in ('opcion', 'red', 'tramo', 'fet', 'sector') if campo in datos}
        condiciones = explicitas or perfil.condiciones_tarifarias.get(inicio.strftime('%Y-%m'))
        if not condiciones:
            raise TarifaNoDisponible('condiciones_requeridas')
        ultimo = inicio.replace(day=monthrange(inicio.year, inicio.month)[1])
        if consumo_periodo(consumos, inicio.replace(day=1), ultimo) > 350:
            raise TarifaNoDisponible('condiciones_requeridas')
        kwh = consumo_periodo(consumos, inicio, cierre)
        periodos.append(estimar_mes(kwh, inicio, cierre, {**claves_suministro(perfil), **condiciones}))
    return {
        'periodos': periodos,
        'total_estimado_clp': str(sum(Decimal(p['total_estimado_clp']) for p in periodos)),
    }
