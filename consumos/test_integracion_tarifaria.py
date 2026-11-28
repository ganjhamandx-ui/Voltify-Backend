import json
from calendar import monthrange
from hashlib import sha256
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .models import Artefacto, Comuna, Consumo, EmpresaElectrica, EstimacionTarifaria, Usuario
from .tarifas_externas import (
    CostosSuministro, TarifaNoDisponible, condiciones_vigentes, consumo_periodo, estimar_consumos,
    resolver_tarifa,
)


class IntegracionTarifariaTests(TestCase):
    def setUp(self):
        catalogo = json.loads((Path(settings.BASE_DIR) / 'tarifas_worker/catalogo.json').read_text(encoding='utf-8'))
        self.fuentes = {fuente['id']: fuente for fuente in catalogo['fuentes']}
        self.fichas = [
            ficha for ficha in catalogo['tarifas']
            if ficha['comuna'] == 'santiago' and ficha['red'] == 'BT_AA'
        ]
        comuna = Comuna.objects.create(nombre_comuna='Santiago', region='Región Metropolitana de Santiago')
        empresa = EmpresaElectrica.objects.create(nombre_empresa='Enel Distribución Chile')
        correo = 'tarifa@example.test'
        self.usuario = Usuario.objects.create(
            nombre='Tarifa', correo=correo, comuna=comuna, empresa=empresa,
            contrasena_hash='!', fecha_registro=date(2026, 9, 1),
        )
        artefacto = Artefacto.objects.create(usuario=self.usuario, nombre_artefacto='Luz')
        for mes in (9, 10, 11):
            Consumo.objects.create(
                artefacto=artefacto, consumo_kwh=Decimal('10'),
                fecha=timezone.make_aware(datetime(2026, mes, 15, 12)),
            )
        self.client.force_login(get_user_model().objects.create_user(correo))
        sesion = self.client.session
        sesion['usuario_id'] = self.usuario.pk
        sesion.save()

    def proveedor(self, recurso, parametros):
        if recurso == 'territorios':
            return {'datos': [self.fichas[-1]]}
        if parametros['comuna'] != 'santiago':
            raise TarifaNoDisponible('sin_cobertura')
        fichas = [fila for fila in self.fichas if fila['mes_revisado'] == parametros['mes']]
        if not fichas:
            raise TarifaNoDisponible('sin_cobertura')
        candidatas = []
        for ficha in fichas:
            for fet in (1, 2):
                componentes = [
                    {**cargo, 'valor': ficha['servicio_publico_fet'][fet - 1]}
                    if cargo['clave'] == 'servicio_publico' else cargo
                    for cargo in ficha['componentes']
                ]
                for red in ('BT_AA', 'BT_SA'):
                    candidatas.append({
                        **ficha, 'fet': fet, 'red': red, 'id': f"{ficha['id']}-{fet}-{red}",
                        'componentes': componentes, 'fuente': self.fuentes[ficha['fuente']],
                    })
        return {'version': 'prueba', 'datos': candidatas}

    def datos_formulario(self, **cambios):
        return {'nombre': self.usuario.nombre, 'correo': self.usuario.correo,
                'region': 'metropolitana', 'comuna': 'santiago', 'empresa': 'enel-distribucion-chile',
                **cambios}

    def confirmar(self):
        pendiente = self.client.post('/configuracion/', self.datos_formulario())
        self.assertEqual(pendiente.context['aclaracion']['campo'], 'fet')
        self.assertNotContains(pendiente, 'Promedio mensual del año anterior')
        cotizado = self.client.post('/configuracion/', self.datos_formulario(
            campo_tarifa='fet', valor_tarifa='1',
        ))
        self.assertContains(cotizado, 'Suministro guardado. Tarifa disponible.')
        self.assertEqual(cotizado.context['cotizacion_actual']['criterio'],
                         {'modo': 'referencia_residencial', 'desde': '2026-11', 'tramo': 1})
        self.usuario.refresh_from_db()
        self.assertEqual(self.usuario.condiciones_tarifarias, {'rangos_consumo': {'2026-11': 1}})

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 27))
    def test_revision_preserva_rangos_y_costos_historicos(self, _hoy):
        condiciones = {
            'suministro': {'fet': 1}, '2026-09': {'fet': 1},
            '2026-10': {'fet': 2}, '2026-11': {'fet': 1},
        }
        self.usuario.condiciones_tarifarias = condiciones
        self.usuario.save(update_fields=['condiciones_tarifarias'])

        def recalcular(mes):
            resultado = estimar_consumos(self.usuario, {
                'desde': date(2026, mes, 1), 'hasta': date(2026, mes, monthrange(2026, mes)[1]),
            })
            periodo, = resultado['periodos']
            return periodo['tarifa']['fet'], periodo['kwh'], resultado['total_estimado_clp']

        with patch('consumos.tarifas_externas.consultar', side_effect=self.proveedor):
            antes = [recalcular(mes) for mes in (9, 10, 11)]
            self.assertEqual(antes, [(1, '10', '3099.41'), (2, '10', '3112.80'), (1, '10', '3111.03')])
            instantanea = estimar_consumos(self.usuario, {
                'desde': date(2026, 9, 1), 'hasta': date(2026, 11, 30),
            })
            historial = EstimacionTarifaria.objects.create(usuario=self.usuario, resultado=instantanea)

            respuesta = self.client.post('/configuracion/', self.datos_formulario(revisar_tarifa='fet'))
            self.assertEqual(respuesta.context['revision_fet'], '2026-11')
            self.assertEqual(respuesta.context['aclaracion']['campo'], 'fet')
            self.usuario.refresh_from_db()
            self.assertEqual(self.usuario.condiciones_tarifarias, condiciones)

            datos = self.datos_formulario(revision_fet='2026-11', campo_tarifa='fet')
            self.client.post('/configuracion/', {**datos, 'valor_tarifa': '99'})
            self.usuario.refresh_from_db()
            self.assertEqual(self.usuario.condiciones_tarifarias, condiciones)

            respuesta = self.client.post('/configuracion/', {**datos, 'valor_tarifa': '2'})
            self.assertContains(respuesta, 'Suministro guardado. Tarifa disponible.')
            self.usuario.refresh_from_db()
            self.assertEqual(self.usuario.condiciones_tarifarias, {
                **condiciones, 'rangos_consumo': {'2026-11': 2},
            })
            self.assertEqual([recalcular(mes) for mes in (9, 10, 11)], [*antes[:2], (2, '10', '3120.26')])
            self.assertEqual(condiciones_vigentes(self.usuario, date(2026, 12, 1))['fet'], 2)
            historial.refresh_from_db()
            self.assertEqual(historial.resultado, instantanea)
            self.assertEqual(self.usuario.consumo_set.count(), 3)

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 27))
    def test_no_consulta_suministro_anterior_si_la_combinacion_es_invalida(self, _hoy):
        with patch('consumos.tarifas_externas.consultar', side_effect=self.proveedor) as consulta:
            respuesta = self.client.post('/configuracion/', self.datos_formulario(comuna='sin-cobertura'))
            self.assertContains(respuesta, 'Cambios sin guardar')
            self.assertEqual([llamada.args[0] for llamada in consulta.call_args_list], ['territorios'])

    def test_sin_cobertura_y_consumo_parcial_no_confirma_un_tramo(self):
        with patch('consumos.tarifas_externas.consultar', side_effect=self.proveedor):
            septiembre = date(2026, 9, 1)
            _, aclaracion = resolver_tarifa(self.usuario, septiembre, date(2026, 9, 30), Decimal('380'))
            self.assertEqual(aclaracion['campo'], 'fet')
            self.assertEqual(self.usuario.condiciones_tarifarias, {})
            with self.assertRaisesMessage(TarifaNoDisponible, 'sin_cobertura'):
                resolver_tarifa(self.usuario, date(2026, 8, 1), date(2026, 8, 31))

    def test_consumo_mensual_respeta_medianoche_local(self):
        limite = timezone.make_aware(datetime(2026, 11, 1))
        artefacto = self.usuario.artefacto_set.get()
        for fecha, kwh in ((limite - timedelta(seconds=1), '0.90'), (limite, '0.20')):
            Consumo.objects.create(artefacto=artefacto, fecha=fecha, consumo_kwh=Decimal(kwh))
        consumos = self.usuario.consumo_set
        self.assertEqual(consumo_periodo(consumos, date(2026, 10, 1), date(2026, 10, 31)), Decimal('10.90'))
        self.assertEqual(consumo_periodo(consumos, date(2026, 11, 1), date(2026, 11, 30)), Decimal('10.20'))

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 27))
    def test_dashboard_distingue_cobertura_y_condicion_pendiente(self, _hoy):
        with patch('consumos.tarifas_externas.consultar', side_effect=self.proveedor):
            self.confirmar()
            respuesta = self.client.get('/')
        dashboard = respuesta.context['dashboard_data']
        meses = dashboard['tarifas_mensuales']
        self.assertEqual(meses['2026-11']['estado'], 'disponible')
        self.assertEqual(meses['2026-11']['modo'], 'referencia_residencial')
        self.assertEqual(meses['2026-10'], {'estado': 'condiciones_requeridas', 'campo': 'fet'})
        self.assertEqual(meses['2026-09'], {'estado': 'condiciones_requeridas', 'campo': 'fet'})
        self.assertEqual(meses['2026-08']['estado'], 'sin_cobertura')
        for archivo in ('dashboard-data.js', 'dashboard.js'):
            ruta = Path(settings.BASE_DIR) / 'consumos/static/js' / archivo
            version = sha256(ruta.read_bytes()).hexdigest()[:16]
            self.assertContains(respuesta, f'/static/js/{archivo}?v={version}')

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 27))
    def test_referencia_y_tramos_historicos_confirmados(self, _hoy):
        condiciones = {'suministro': {'fet': 1}, '2026-09': {'tramo': 2}, '2026-11': {'tramo': 2}}
        self.usuario.condiciones_tarifarias = condiciones
        self.usuario.save(update_fields=['condiciones_tarifarias'])
        previo = EstimacionTarifaria.objects.create(usuario=self.usuario, resultado={'historico': True})
        with patch('consumos.tarifas_externas.consultar', side_effect=self.proveedor):
            periodos = estimar_consumos(self.usuario, {
                'desde': date(2026, 9, 1), 'hasta': date(2026, 11, 27),
            })['periodos']
            self.assertEqual([(fila['criterio']['modo'], fila['tarifa']['tramo']) for fila in periodos], [
                ('condiciones_historicas', 2), ('referencia_historica', 1), ('referencia_residencial', 1),
            ])
            configuracion = self.client.get('/configuracion/')
            dashboard = self.client.get('/')
        cotizacion = configuracion.context['cotizacion_actual']
        resumen = dashboard.context['resumen_tarifa']
        self.assertEqual(resumen['variable'], cotizacion['precio_kwh'])
        self.assertEqual(resumen['fijo'], cotizacion['tarifa']['cargo_fijo']['valor'])
        for respuesta in (configuracion, dashboard):
            self.assertContains(respuesta, 'Tarifa de referencia · noviembre 2026')
            self.assertContains(respuesta, '237,64 CLP/kWh')
            self.assertContains(respuesta, '734,64 CLP/mes')
        self.usuario.refresh_from_db()
        previo.refresh_from_db()
        self.assertEqual(self.usuario.condiciones_tarifarias, condiciones)
        self.assertEqual(previo.resultado, {'historico': True})
        self.assertEqual(self.usuario.consumo_set.count(), 3)

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 27))
    def test_referencia_sin_cobertura_no_usa_otro_tramo(self, _hoy):
        self.fichas = [fila for fila in self.fichas if fila['tramo'] == 2]
        with patch('consumos.tarifas_externas.consultar', side_effect=self.proveedor):
            configuracion = self.client.get('/configuracion/')
            dashboard = self.client.get('/')
        self.assertContains(configuracion, 'La publicación no incluye la tarifa de referencia')
        self.assertIsNone(configuracion.context['cotizacion_actual'])
        self.assertEqual(dashboard.context['resumen_tarifa']['estado'], 'referencia_sin_cobertura')
        self.assertEqual(len(dashboard.context['dashboard_data']['consumos']), 3)

    def test_referencia_no_supone_una_red_sin_confirmar(self):
        def proveedor(recurso, parametros):
            datos = self.proveedor(recurso, parametros)
            datos['datos'] = [fila for fila in datos['datos']
                              if fila['tramo'] != 1 or fila['red'] == 'BT_AA']
            return datos

        inicio = date(2026, 11, 1)
        fin = date(2026, 11, 30)
        with patch('consumos.tarifas_externas.consultar', side_effect=proveedor):
            cotizacion, aclaracion = resolver_tarifa(self.usuario, inicio, fin)
            self.assertIsNone(cotizacion)
            self.assertEqual(aclaracion['campo'], 'red')
            with self.assertRaisesMessage(TarifaNoDisponible, 'referencia_sin_cobertura'):
                estimar_consumos(self.usuario, {'desde': inicio, 'hasta': fin, 'red': 'BT_SA', 'fet': 1})
            resultado = estimar_consumos(self.usuario, {'desde': inicio, 'hasta': fin, 'red': 'BT_AA', 'fet': 1})
        self.assertEqual(resultado['periodos'][0]['tarifa']['tramo'], 1)

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 27))
    def test_cambio_de_suministro_conserva_la_cotizacion_previa(self, _hoy):
        self.usuario.condiciones_tarifarias = {'suministro': {'red': 'BT_AA', 'fet': 1},
                                             'promedio_anual': {'2026': 2}}
        self.usuario.save(update_fields=['condiciones_tarifarias'])

        def proveedor(recurso, parametros):
            datos = self.proveedor(recurso, parametros)
            if recurso == 'territorios':
                datos['datos'].append({**datos['datos'][0], 'comuna': 'las-condes', 'comuna_nombre': 'Las Condes'})
            return datos

        desde = date(2026, 10, 1)
        hasta = date(2026, 10, 31)
        with patch('consumos.tarifas_externas.consultar', side_effect=proveedor):
            anterior, _ = resolver_tarifa(self.usuario, desde, hasta)
            self.client.post('/configuracion/', self.datos_formulario(comuna='las-condes'))
            self.usuario.refresh_from_db()
            self.assertEqual(self.usuario.comuna.nombre_comuna, 'Las Condes')
            actual, _ = resolver_tarifa(self.usuario, desde, hasta)
        self.assertEqual(actual, anterior)
        self.assertEqual(actual['tarifa']['tramo'], 2)

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 27))
    def test_tres_meses_y_caida_del_proveedor(self, _hoy):
        self.usuario.condiciones_tarifarias = {'rangos_consumo': {'2026-09': 1}}
        self.usuario.save(update_fields=['condiciones_tarifarias'])
        with patch('consumos.tarifas_externas.consultar', side_effect=self.proveedor):
            costos = CostosSuministro(self.usuario)
            total = costos.periodo(self.usuario.consumo_set.all(), date(2026, 9, 1), date(2026, 11, 27))
            self.assertEqual(total, (Decimal('7120.38'), Decimal('2120.17'), Decimal('9240.55')))
            reporte = self.client.get('/reportes/?periodo=tres_meses')
            self.assertEqual(reporte.context['costo_total'], total[2])
            self.assertEqual(self.client.get('/consumos/?periodo=tres_meses').context['costo_energia_total'], total[0])
            self.assertTrue(self.client.get('/metas/').context['tarifa_disponible'])
            self.assertTrue(self.client.get('/consejos/').context['tarifa_disponible'])
            self.assertContains(self.client.get('/configuracion/'), '734,64 CLP/mes')
            dashboard = self.client.get('/').context['dashboard_data']
            self.assertEqual(
                [dashboard['tarifas_mensuales'][f'2026-{mes:02d}']['estado'] for mes in (9, 10, 11)],
                ['disponible'] * 3,
            )
        with patch('consumos.tarifas_externas.consultar', side_effect=TarifaNoDisponible('proveedor_no_disponible')):
            reporte = self.client.get('/reportes/?periodo=tres_meses')
            self.assertEqual(reporte.context['consumo_total'], Decimal('30'))
            self.assertIsNone(reporte.context['costo_total'])
            self.assertIsNone(self.client.get('/consumos/').context['costo_energia_total'])
            self.assertIsNone(self.client.get('/metas/').context['costo_total'])
            self.assertFalse(self.client.get('/consejos/').context['tarifa_disponible'])
            self.assertContains(self.client.get('/configuracion/'), 'El proveedor de tarifas no está disponible')
            dashboard = self.client.get('/').context['dashboard_data']
            self.assertEqual(
                {fila['estado'] for fila in dashboard['tarifas_mensuales'].values()},
                {'proveedor_no_disponible'},
            )
            self.assertEqual(sum(fila['consumo_kwh'] for fila in dashboard['consumos']), 30)
