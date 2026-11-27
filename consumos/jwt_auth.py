"""Validacion de tokens de acceso de Voltify."""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.crypto import constant_time_compare, salted_hmac
import jwt
from rest_framework import authentication, exceptions


AUDIENCIA = 'voltify-api-v1'
DURACION = timedelta(minutes=5)


def firma_sesion(cuenta):
    return salted_hmac('voltify-api-v1', cuenta.get_session_auth_hash(), algorithm='sha256').hexdigest()


class AutenticacionJWT(authentication.BaseAuthentication):
    def authenticate_header(self, request):
        return 'Bearer'

    def authenticate(self, request):
        partes = authentication.get_authorization_header(request).split()
        if not partes:
            return None
        if len(partes) != 2 or partes[0].lower() != b'bearer' or len(partes[1]) > 4096:
            raise exceptions.AuthenticationFailed('Encabezado Bearer inválido.')

        cuentas = get_user_model()
        try:
            datos = jwt.decode(
                partes[1], settings.SECRET_KEY, algorithms=['HS256'], audience=AUDIENCIA,
                issuer=AUDIENCIA,
                options={'require': ['sub', 'exp', 'iat', 'aud', 'iss', 'ver']},
            )
            cuenta = cuentas.objects.get(pk=int(datos['sub']), is_active=True)
            if not constant_time_compare(firma_sesion(cuenta), datos['ver']):
                raise exceptions.AuthenticationFailed('Token revocado.')
        except (jwt.InvalidTokenError, cuentas.DoesNotExist, ValueError, TypeError, OverflowError):
            raise exceptions.AuthenticationFailed('Token inválido o vencido.') from None
        return cuenta, datos
