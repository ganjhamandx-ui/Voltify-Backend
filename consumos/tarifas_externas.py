"""Transporte HTTPS y cálculo mensual con cargos del catálogo independiente."""
import json
import re
import unicodedata
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone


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
        limite = 2_000_000 if recurso == 'candidatas' else 256_000
        with build_opener(SinRedirecciones()).open(solicitud, timeout=3) as respuesta:
            if respuesta.headers.get_content_type() != 'application/json':
                raise TarifaNoDisponible('respuesta_invalida')
            cuerpo = respuesta.read(limite + 1)
            if len(cuerpo) > limite:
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


def clave_territorial(texto):
    normal = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', normal).strip('-')


def territorios():
    datos = consultar('territorios', {}).get('datos')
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
        if tuple(map(clave_territorial, nombres)) != claves or (claves in resultado and resultado[claves] != nombres):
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
        fet = tarifa.get('fet')
        if type(fet) is not int or not 1 <= fet <= 5:
            raise ValueError('Tramo de consumo incompatible')
        maximo = (350, 500, 1000, 5000, None)[fet - 1]
        if maximo is not None and kwh > maximo:
            raise TarifaNoDisponible('consumo_fuera_de_rango')
        # El consumo de artefactos es un mínimo observado. Nunca determina el tramo.
        if tarifa['distribuidora'] != 'edelaysen':
            esperadas.add('transporte')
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
    region = clave_territorial(perfil.comuna.region)
    region = re.sub(r'^region-(?:de-la-|del-|de-)?', '', region)
    region = {'metropolitana-de-santiago': 'metropolitana',
              'aysen-del-general-carlos-ibanez-del-campo': 'aysen'}.get(region, region)
    comuna = clave_territorial(perfil.comuna.nombre_comuna)
    comuna = {'coihaique': 'coyhaique', 'alto-biobio': 'alto-bio-bio', 'aisen': 'aysen',
              'paihuano': 'paiguano'}.get(comuna, comuna)
    return {
        'region': region,
        'comuna': comuna,
        'distribuidora': clave_territorial(perfil.empresa.nombre_empresa) if perfil.empresa_id else '',
    }


CAMPOS_CONDICION = ('opcion', 'sector', 'red', 'tramo', 'fet')
ETIQUETAS = {
    'opcion': ('Tipo de tarifa', 'Usa la opción indicada por tu distribuidora. Si tu boleta la identifica, verifícala allí.'),
    'sector': ('Sector de tu suministro', 'Confirma con tu distribuidora cuál de estos sectores corresponde a tu suministro.'),
    'red': ('Tipo de red', 'Si la boleta no identifica tu tipo de conexión, confírmalo con la distribuidora.'),
    'tramo': ('Promedio mensual del año anterior', 'Revisa los kWh facturados de la vivienda en el año calendario anterior. Divide el total de los doce meses por doce o pide el promedio a tu distribuidora.'),
    'fet': ('Rango de consumo mensual de la vivienda', 'Usa los kWh facturados en la boleta completa. Este rango se usará para estimar los meses en que siga siendo representativo. Actualízalo si cambia.'),
}
REDES = {
    'BT_AA': 'Alta y baja tensión aéreas',
    'BT_SA': 'Alta tensión subterránea y baja tensión aérea',
    'BT_AS': 'Alta tensión aérea y baja tensión subterránea',
    'BT_SS': 'Alta y baja tensión subterráneas',
}
RANGOS = {
    'tramo': ('Hasta 200', 'Más de 200 a 210', 'Más de 210 a 220', 'Más de 220 a 230',
              'Más de 230 a 240', 'Más de 240'),
    'fet': ('Hasta 350', 'Más de 350 a 500', 'Más de 500 a 1.000', 'Más de 1.000 a 5.000', 'Más de 5.000'),
}


def condiciones_vigentes(perfil, dia):
    guardadas = perfil.condiciones_tarifarias
    mes = dia.strftime('%Y-%m')
    condiciones = dict(guardadas.get('suministro', {}))
    condiciones.update(guardadas.get(mes, {}))
    rangos = guardadas.get('rangos_consumo', {})
    vigencia = max((desde for desde in rangos if desde <= mes), default=None)
    if vigencia == mes or (vigencia and 'fet' not in guardadas.get(mes, {})):
        condiciones['fet'] = rangos[vigencia]
    if str(dia.year) in guardadas.get('promedio_anual', {}):
        condiciones['tramo'] = guardadas['promedio_anual'][str(dia.year)]
    return condiciones


def resolver_tarifa(perfil, inicio, fin, kwh=Decimal('0'), *, revisar_fet=False):
    suministro = claves_suministro(perfil)
    if not suministro['distribuidora']:
        raise TarifaNoDisponible('suministro_pendiente')
    condiciones = condiciones_vigentes(perfil, inicio)
    if revisar_fet:
        condiciones.pop('fet', None)
    datos = consultar('candidatas', {**suministro, 'mes': inicio.strftime('%Y-%m')})
    filas = datos.get('datos')
    if not isinstance(filas, list) or not filas or any(not isinstance(fila, dict) for fila in filas):
        raise TarifaNoDisponible('respuesta_invalida')
    opciones = []
    for fila in filas:
        tramo = fila.get('tramo')
        if type(tramo) is not int or not 1 <= tramo <= 6 or any(
            not isinstance(fila.get(campo), str) or not fila[campo] for campo in ('opcion', 'red')
        ) or (fila.get('sector') is not None and not isinstance(fila['sector'], str)):
            raise TarifaNoDisponible('respuesta_invalida')
        if any(fila.get(campo) != valor for campo, valor in condiciones.items()):
            continue
        cotizacion = estimar_mes(Decimal('0'), inicio, fin, suministro,
                                 datos={'version': datos['version'], 'tarifa': fila})
        firma = (Decimal(cotizacion['precio_kwh']), importe(fila['cargo_fijo'], 'CLP/mes'),
                 fila['vigente_desde'], fila.get('vigente_hasta'))
        opciones.append((fila, cotizacion, firma))
    if not opciones:
        raise TarifaNoDisponible('condiciones_fuera_de_cobertura')
    if revisar_fet:
        valores = sorted({fila['fet'] for fila, _, _ in opciones})
        titulo, ayuda = ETIQUETAS['fet']
        return None, {'campo': 'fet', 'titulo': titulo, 'ayuda': ayuda,
                      'opciones': [(valor, f'{RANGOS["fet"][valor - 1]} kWh') for valor in valores]}
    if len({firma for _, _, firma in opciones}) == 1:
        # Representante documental de resultados idénticos. No confirma una condición.
        fila, _, _ = min(opciones, key=lambda opcion: opcion[0]['id'])
        return estimar_mes(kwh, inicio, fin, suministro,
                           datos={'version': datos['version'], 'tarifa': fila}), None
    for campo in CAMPOS_CONDICION:
        grupos = {}
        for fila, _, firma in opciones:
            grupos.setdefault(fila.get(campo), set()).add(firma)
        if len(grupos) <= 1 or len({frozenset(firmas) for firmas in grupos.values()}) == 1:
            continue
        if None in grupos:
            continue
        valores = sorted(grupos)
        nombres = ([(valor, f'{RANGOS[campo][valor - 1]} kWh') for valor in valores]
                   if campo in RANGOS else [(valor, REDES.get(valor, valor)) for valor in valores])
        titulo, ayuda = ETIQUETAS[campo]
        return None, {'campo': campo, 'titulo': titulo, 'ayuda': ayuda, 'opciones': nombres}
    raise TarifaNoDisponible('tarifa_ambigua')


def meses_del_periodo(inicio, fin):
    while inicio <= fin:
        cierre = min(fin, inicio.replace(day=monthrange(inicio.year, inicio.month)[1]))
        yield inicio, cierre
        inicio = cierre + timedelta(days=1)


def consumo_periodo(consumos, inicio, fin):
    # Aplica la zona local a los límites, incluso si MySQL carece de tablas horarias.
    desde = timezone.make_aware(datetime.combine(inicio, time.min))
    hasta = timezone.make_aware(datetime.combine(fin + timedelta(days=1), time.min))
    return consumos.filter(fecha__gte=desde, fecha__lt=hasta).aggregate(
        total=Sum('consumo_kwh', default=Decimal('0')),
    )['total']


class CostosSuministro:
    """Resuelve cada mes una vez por pantalla; no persiste importes como tarifa."""

    def __init__(self, perfil):
        self.perfil = perfil
        self.tarifas = {}
        self.error_proveedor = None

    def cotizar(self, dia):
        return self.resultado_mes(dia)[0]

    def resultado_mes(self, dia):
        mes = dia.strftime('%Y-%m')
        if mes not in self.tarifas:
            cotizacion = None
            motivo = self.error_proveedor
            campo = None
            if motivo is None:
                primero = dia.replace(day=1)
                ultimo = dia.replace(day=monthrange(dia.year, dia.month)[1])
                kwh = consumo_periodo(self.perfil.consumo_set, primero, ultimo)
                try:
                    cotizacion, aclaracion = resolver_tarifa(self.perfil, primero, ultimo, kwh)
                except TarifaNoDisponible as exc:
                    motivo = exc.codigo
                    if motivo in ('proveedor_no_disponible', 'proveedor_sin_configurar'):
                        self.error_proveedor = motivo
                else:
                    if aclaracion:
                        motivo = 'condiciones_requeridas'
                        campo = aclaracion['campo']
            self.tarifas[mes] = cotizacion, motivo, campo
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
        kwh = consumo_periodo(consumos, inicio, cierre)
        ultimo = inicio.replace(day=monthrange(inicio.year, inicio.month)[1])
        kwh_mes = consumo_periodo(consumos, inicio.replace(day=1), ultimo)
        if explicitas:
            cotizacion = estimar_mes(kwh, inicio, cierre, {**claves_suministro(perfil), **explicitas})
        else:
            cotizacion, _ = resolver_tarifa(perfil, inicio, cierre, kwh)
            if cotizacion is None:
                raise TarifaNoDisponible('condiciones_requeridas')
        maximo = (350, 500, 1000, 5000, None)[cotizacion['tarifa']['fet'] - 1]
        if maximo is not None and kwh_mes > maximo:
            raise TarifaNoDisponible('consumo_fuera_de_rango')
        periodos.append(cotizacion)
    return {
        'periodos': periodos,
        'total_estimado_clp': str(sum(Decimal(p['total_estimado_clp']) for p in periodos)),
    }
