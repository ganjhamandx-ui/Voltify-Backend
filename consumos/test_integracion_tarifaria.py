import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .models import Artefacto, Comuna, Consumo, EmpresaElectrica, Usuario
from .tarifas_externas import CostosSuministro, TarifaNoDisponible


class IntegracionTarifariaTests(TestCase):
    def setUp(self):
        catalogo = json.loads((Path(settings.BASE_DIR) / 'tarifas_worker/catalogo.json').read_text(encoding='utf-8'))
        self.fuentes = {fuente['id']: fuente for fuente in catalogo['fuentes']}
        self.fichas = [
            ficha for ficha in catalogo['tarifas']
            if ficha['comuna'] == 'santiago' and ficha['red'] == 'BT_AA' and ficha['tramo'] == 1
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
        if recurso == 'cobertura':
            return {'datos': [{**ficha, 'mes': ficha['mes_revisado']} for ficha in self.fichas]}
        ficha = next(ficha for ficha in self.fichas if ficha['mes_revisado'] == parametros['mes'])
        return {'version': 'prueba', 'tarifa': {**ficha, 'fuente': self.fuentes[ficha['fuente']]}}

    def confirmar(self):
        for ficha in self.fichas:
            respuesta = self.client.post('/configuracion/', {'accion': 'confirmar_tarifa', 'ficha': ficha['id']})
            self.assertEqual(respuesta.status_code, 302)
        self.usuario.refresh_from_db()

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 27))
    def test_tres_meses_y_caida_del_proveedor(self, _hoy):
        with patch('consumos.tarifas_externas.consultar', side_effect=self.proveedor):
            self.confirmar()
            costos = CostosSuministro(self.usuario)
            total = costos.periodo(self.usuario.consumo_set.all(), date(2026, 9, 1), date(2026, 11, 27))
            self.assertEqual(total, (Decimal('7120.38'), Decimal('2120.17'), Decimal('9240.55')))
            reporte = self.client.get('/reportes/?periodo=tres_meses')
            self.assertEqual(reporte.context['costo_total'], total[2])
            self.assertEqual(self.client.get('/consumos/?periodo=tres_meses').context['costo_energia_total'], total[0])
            self.assertTrue(self.client.get('/metas/').context['tarifa_disponible'])
            self.assertTrue(self.client.get('/consejos/').context['tarifa_disponible'])
            self.assertContains(self.client.get('/configuracion/'), '734.640 CLP/mes')
            self.assertContains(self.client.get('/'), 'tarifas_mensuales')
        with patch('consumos.tarifas_externas.consultar', side_effect=TarifaNoDisponible('proveedor_no_disponible')):
            reporte = self.client.get('/reportes/?periodo=tres_meses')
            self.assertEqual(reporte.context['consumo_total'], Decimal('30'))
            self.assertIsNone(reporte.context['costo_total'])
            self.assertIsNone(self.client.get('/consumos/').context['costo_energia_total'])
            self.assertIsNone(self.client.get('/metas/').context['costo_total'])
            self.assertFalse(self.client.get('/consejos/').context['tarifa_disponible'])
            self.assertContains(self.client.get('/configuracion/'), 'Tarifa del mes actual no disponible')
            dashboard = self.client.get('/').context['dashboard_data']
            self.assertEqual(dashboard['tarifas_mensuales'], {})
            self.assertEqual(sum(fila['consumo_kwh'] for fila in dashboard['consumos']), 30)
