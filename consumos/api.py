"""Recursos privados de Voltify y JWT emitidos por una sesión autenticada."""
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
import jwt
from rest_framework import authentication, exceptions, permissions, serializers, viewsets
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from .models import Artefacto, Consumo, EstimacionTarifaria, Usuario
from .tarifas_externas import TarifaNoDisponible, estimar_consumos


from .jwt_auth import AUDIENCIA, DURACION, firma_sesion


@api_view(['POST'])
@authentication_classes([authentication.SessionAuthentication])
@permission_classes([permissions.IsAuthenticated])
def emitir_token(request):
    ahora = timezone.now()
    token = jwt.encode(
        {
            'sub': str(request.user.pk), 'iat': ahora, 'exp': ahora + DURACION,
            'iss': AUDIENCIA, 'aud': AUDIENCIA, 'ver': firma_sesion(request.user),
        },
        settings.SECRET_KEY, algorithm='HS256',
    )
    return Response(
        {'access': token, 'token_type': 'Bearer', 'expires_in': int(DURACION.total_seconds())},
        headers={'Cache-Control': 'no-store'},
    )


class PermisosModelo(permissions.DjangoModelPermissions):
    perms_map = {
        **permissions.DjangoModelPermissions.perms_map,
        'GET': ['%(app_label)s.view_%(model_name)s'],
        'HEAD': ['%(app_label)s.view_%(model_name)s'],
    }


class DatosPropios:
    permission_classes = [PermisosModelo]

    def get_queryset(self):
        datos = self.queryset.all()
        cuenta = self.request.user
        if not cuenta.is_authenticated or cuenta.is_staff:
            # El acceso administrativo requiere los permisos vigentes del modelo.
            return datos if cuenta.is_authenticated else datos.none()
        return datos.filter(usuario__correo__iexact=cuenta.get_username())


class ArtefactoSerializer(serializers.ModelSerializer):
    propietario = serializers.PrimaryKeyRelatedField(
        queryset=Usuario.objects.all(), source='usuario', required=False, write_only=True,
    )
    potencia_nominal_w = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal('0.01'),
    )

    class Meta:
        model = Artefacto
        fields = (
            'id_artefacto', 'nombre_artefacto', 'categoria', 'marca', 'modelo',
            'potencia_nominal_w', 'monitoreando', 'fecha_registro', 'propietario',
        )
        read_only_fields = ('id_artefacto', 'monitoreando', 'fecha_registro')

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        if not request or not request.user.is_staff or request.method != 'POST':
            fields.pop('propietario')
        return fields


class ConsumoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Consumo
        fields = ('id_consumo', 'artefacto_id_historico', 'artefacto_nombre', 'consumo_kwh', 'fecha')
        read_only_fields = fields


class ArtefactoViewSet(DatosPropios, viewsets.ModelViewSet):
    queryset = Artefacto.objects.filter(activo=True).order_by('pk')
    serializer_class = ArtefactoSerializer

    def perform_create(self, serializer):
        perfil = serializer.validated_data.get('usuario')
        if self.request.user.is_staff and perfil is not None:
            serializer.save(usuario=perfil, fecha_registro=timezone.now())
            return
        try:
            perfil = Usuario.objects.get(correo__iexact=self.request.user.get_username())
        except (Usuario.DoesNotExist, Usuario.MultipleObjectsReturned):
            if self.request.user.is_staff:
                raise serializers.ValidationError({'propietario': 'Selecciona un perfil Voltify existente.'}) from None
            raise exceptions.PermissionDenied('La cuenta requiere un perfil Voltify asociado.') from None
        serializer.save(usuario=perfil, fecha_registro=timezone.now())

    def perform_destroy(self, instance):
        # La señal del modelo conserva el control de retención al igual que en la web.
        try:
            instance.delete()
        except ValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc


class ConsumoViewSet(DatosPropios, viewsets.ReadOnlyModelViewSet):
    queryset = Consumo.objects.order_by('-fecha', '-pk')
    serializer_class = ConsumoSerializer


class EstimacionSerializer(serializers.Serializer):
    desde = serializers.DateField()
    hasta = serializers.DateField()
    opcion = serializers.ChoiceField(choices=['BT1', 'BT1a'], required=False)
    red = serializers.CharField(max_length=40, required=False)
    tramo = serializers.IntegerField(min_value=1, max_value=6, required=False)
    fet = serializers.IntegerField(min_value=1, max_value=5, required=False)
    sector = serializers.CharField(max_length=40, required=False)

    def validate(self, attrs):
        desde, hasta = attrs['desde'], attrs['hasta']
        if desde.year < 2000 or desde > hasta or hasta > timezone.localdate():
            raise serializers.ValidationError('Intervalo de fechas inválido.')
        if (hasta.year - desde.year) * 12 + hasta.month - desde.month >= 12:
            raise serializers.ValidationError('El intervalo admite hasta 12 meses calendario.')
        return attrs


@api_view(['POST'])
def crear_estimacion(request):
    if not request.user.has_perm('consumos.view_consumo'):
        raise exceptions.PermissionDenied()
    perfil = Usuario.objects.select_related('comuna', 'empresa').filter(
        correo__iexact=request.user.get_username(),
    ).first()
    if not perfil or not perfil.empresa_id:
        return Response({'error': 'configuracion_pendiente'}, status=422)

    serializer = EstimacionSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    datos = serializer.validated_data
    try:
        resultado = estimar_consumos(perfil, datos)
    except TarifaNoDisponible as exc:
        estado = 422 if exc.codigo in (
            'sin_cobertura', 'referencia_sin_cobertura', 'tarifa_ambigua', 'condiciones_requeridas',
            'condiciones_fuera_de_cobertura', 'consumo_fuera_de_rango', 'suministro_pendiente',
        ) else 503
        return Response({'error': exc.codigo}, status=estado)
    historial = EstimacionTarifaria.objects.create(usuario=perfil, resultado=resultado)
    return Response({'id': historial.pk, **resultado}, status=201)


@api_view(['GET'])
def estimacion_guardada(request, pk):
    if not request.user.has_perm('consumos.view_consumo'):
        raise exceptions.PermissionDenied()
    historial = EstimacionTarifaria.objects.filter(
        usuario__correo__iexact=request.user.get_username(), pk=pk,
    ).first()
    if not historial:
        raise exceptions.NotFound()
    return Response({
        'id': historial.pk, 'tipo': 'estimacion_historica',
        'fecha': serializers.DateTimeField().to_representation(historial.fecha),
        **historial.resultado,
    })
