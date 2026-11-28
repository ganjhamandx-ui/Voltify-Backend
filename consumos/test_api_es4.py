from datetime import date, timedelta
from decimal import Decimal
from email.message import EmailMessage
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
import jwt
from rest_framework.test import APIClient

from . import jwt_auth
from .models import Artefacto, Comuna, Consumo, EmpresaElectrica, EstimacionTarifaria, Tarifa, Usuario
from .tarifas_externas import TarifaNoDisponible, consultar


class ApiES4Tests(TestCase):
    def setUp(self):
        self.cliente = APIClient()
        self.cuenta = get_user_model().objects.create_user('eva@example.test')
        self.comuna = Comuna.objects.create(nombre_comuna='Chile Chico', region='Aysén')
        self.empresa = EmpresaElectrica.objects.create(nombre_empresa='Edelaysen')
        self.perfil = self.crear_perfil(self.cuenta.username)
        self.otro = self.crear_perfil('otra@example.test')
        self.grupo = Group.objects.create(name='Permisos de prueba')
        self.cuenta.groups.add(self.grupo)
        self.grupo.permissions.set(Permission.objects.filter(
            content_type__app_label='consumos',
            codename__in=('view_artefacto', 'add_artefacto', 'change_artefacto', 'delete_artefacto', 'view_consumo'),
        ))

    def crear_perfil(self, correo):
        return Usuario.objects.create(
            nombre=correo, correo=correo, comuna=self.comuna, empresa=self.empresa,
            contrasena_hash='!', fecha_registro=date(2026, 1, 1),
        )

    def token(self):
        self.cliente.force_login(self.cuenta)
        respuesta = self.cliente.post('/api/v1/token/')
        self.assertEqual(respuesta.status_code, 200)
        self.cliente.logout()
        self.cliente.credentials(HTTP_AUTHORIZATION='Bearer ' + respuesta.data['access'])

    def test_crud_permiso_actual_y_retencion(self):
        url = '/api/v1/artefactos/'
        self.assertEqual(self.cliente.get(url).status_code, 401)
        self.token()
        ajeno = Artefacto.objects.create(usuario=self.otro, nombre_artefacto='Ajeno')
        self.assertEqual(self.cliente.get(f'{url}{ajeno.pk}/').status_code, 404)
        invalido = self.cliente.post(url, {'nombre_artefacto': 'Inválido', 'potencia_nominal_w': '0'})
        self.assertEqual(invalido.status_code, 400)
        alta = self.cliente.post(url, {
            'nombre_artefacto': 'Estufa', 'potencia_nominal_w': '500', 'usuario': self.otro.pk,
        })
        self.assertEqual(alta.status_code, 201, alta.data)
        pk = alta.data['id_artefacto']
        artefacto = Artefacto.objects.get(pk=pk)
        self.assertEqual(artefacto.usuario, self.perfil)
        consumo = Consumo.objects.create(artefacto=artefacto, consumo_kwh='5.00')
        detalle = f'{url}{pk}/'
        self.assertEqual(self.cliente.get(detalle).status_code, 200)
        self.assertEqual(self.cliente.put(detalle, {
            'nombre_artefacto': 'Estufa', 'potencia_nominal_w': '800',
        }).status_code, 200)
        self.assertEqual(self.cliente.patch(detalle, {'marca': 'Marca'}).status_code, 200)
        permiso = Permission.objects.get(content_type__app_label='consumos', codename='view_artefacto')
        self.grupo.permissions.remove(permiso)
        self.assertEqual(self.cliente.get(detalle).status_code, 403)
        self.grupo.permissions.add(permiso)
        self.assertEqual(self.cliente.get(detalle).status_code, 200)
        self.assertEqual(self.cliente.delete(detalle).status_code, 204)
        consumo.refresh_from_db()
        self.assertIsNone(consumo.artefacto_id)
        self.assertEqual(consumo.artefacto_id_historico, pk)
        self.assertEqual(consumo.usuario, self.perfil)

    def test_token_invalido_o_vencido(self):
        url = '/api/v1/consumos/'
        ahora = timezone.now()
        token = jwt.encode({
            'sub': str(self.cuenta.pk), 'aud': jwt_auth.AUDIENCIA, 'iss': jwt_auth.AUDIENCIA,
            'iat': ahora - timedelta(minutes=10), 'exp': ahora - timedelta(minutes=5),
            'ver': jwt_auth.firma_sesion(self.cuenta),
        }, jwt_auth.settings.SECRET_KEY, algorithm='HS256')
        for valor in ('invalido', token):
            self.cliente.credentials(HTTP_AUTHORIZATION='Bearer ' + valor)
            self.assertEqual(self.cliente.get(url).status_code, 401)

    def test_admin_cambia_permiso_sin_mudar_token(self):
        self.token()
        url = '/api/v1/artefactos/'
        self.assertEqual(self.cliente.get(url).status_code, 200)
        administrador = get_user_model().objects.create_superuser('admin-es4@example.test')
        admin_cliente = APIClient()
        admin_cliente.force_login(administrador)
        ruta_grupo = f'/admin/auth/group/{self.grupo.pk}/change/'
        permiso = Permission.objects.get(content_type__app_label='consumos', codename='view_artefacto')
        iniciales = list(self.grupo.permissions.values_list('pk', flat=True))
        for ids, esperado in (
            ([pk for pk in iniciales if pk != permiso.pk], 403),
            (iniciales, 200),
        ):
            respuesta = admin_cliente.post(ruta_grupo, {
                'name': self.grupo.name, 'permissions': ids, '_save': 'Guardar',
            })
            self.assertEqual(respuesta.status_code, 302)
            self.assertEqual(self.cliente.get(url).status_code, esperado)

    def test_alta_administrativa_reacciona_a_add_con_el_mismo_jwt(self):
        self.cuenta.username = 'gestor.avanzado'
        self.cuenta.is_staff = True
        self.cuenta.save()
        self.token()
        permiso = Permission.objects.get(content_type__app_label='consumos', codename='add_artefacto')
        datos = {'nombre_artefacto': 'Alta asignada', 'potencia_nominal_w': '400',
                 'propietario': self.otro.pk}
        url = '/api/v1/artefactos/'
        self.grupo.permissions.remove(permiso)
        self.assertEqual(self.cliente.post(url, datos).status_code, 403)
        self.grupo.permissions.add(permiso)
        alta = self.cliente.post(url, datos)
        self.assertEqual(alta.status_code, 201, alta.data)
        registro = Artefacto.objects.get(pk=alta.data['id_artefacto'])
        self.assertEqual(registro.usuario, self.otro)
        self.grupo.permissions.remove(permiso)
        self.assertEqual(self.cliente.post(url, datos).status_code, 403)

    def test_caida_proveedor_ignora_precios_local_y_manual(self):
        self.perfil.usar_tarifa_manual = True
        self.perfil.valor_kwh_manual = Decimal('0.01')
        self.perfil.cargo_fijo_manual = Decimal('0.01')
        self.perfil.save()
        Tarifa.objects.create(
            empresa=self.empresa, comuna=self.comuna, valor_kwh='9999', cargo_fijo_mensual='99999',
            fecha_inicio=date(2000, 1, 1),
        )
        self.token()
        with patch('consumos.tarifas_externas.consultar', side_effect=TarifaNoDisponible('proveedor_no_disponible')):
            fallo = self.cliente.post('/api/v1/estimaciones/', {
                'desde': '2025-01-01', 'hasta': '2025-01-05', 'opcion': 'BT1', 'red': 'Aéreo', 'tramo': 1,
            })
        self.assertEqual(fallo.status_code, 503)
        self.assertFalse(EstimacionTarifaria.objects.exists())

    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 28))
    def test_estimacion_sin_tramo_de_referencia_responde_422(self, _hoy):
        self.token()
        candidatos = {
            'version': 'prueba',
            'datos': [{'opcion': 'BT1', 'red': 'BT_AA', 'tramo': 2, 'fet': 1}],
        }
        with patch('consumos.tarifas_externas.consultar', return_value=candidatos) as consulta:
            respuesta = self.cliente.post('/api/v1/estimaciones/', {
                'desde': '2026-11-01', 'hasta': '2026-11-05',
            }, format='json')
        consulta.assert_called_once_with('candidatas', {
            'region': 'aysen', 'comuna': 'chile-chico', 'distribuidora': 'edelaysen', 'mes': '2026-11',
        })
        self.assertEqual(respuesta.status_code, 422)
        self.assertEqual(respuesta.json(), {'error': 'referencia_sin_cobertura'})
        self.assertFalse(EstimacionTarifaria.objects.exists())


@override_settings(VOLTIFY_TARIFF_API_URL='https://proveedor.example.test')
class TransporteTarifarioTests(SimpleTestCase):
    @patch('consumos.tarifas_externas.build_opener')
    def test_timeout_y_json_invalido(self, constructor):
        cliente = constructor.return_value
        cliente.open.side_effect = TimeoutError
        with self.assertRaisesMessage(TarifaNoDisponible, 'proveedor_no_disponible'):
            consultar('tarifas', {})
        self.assertEqual(cliente.open.call_args.kwargs['timeout'], 3)

        cliente.open.side_effect = None
        respuesta = BytesIO(b'{"version":')
        respuesta.headers = EmailMessage()
        respuesta.headers['Content-Type'] = 'application/json'
        cliente.open.return_value = respuesta
        with self.assertRaisesMessage(TarifaNoDisponible, 'respuesta_invalida'):
            consultar('tarifas', {})
