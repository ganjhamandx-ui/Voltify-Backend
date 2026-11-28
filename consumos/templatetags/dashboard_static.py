from hashlib import sha256
from pathlib import Path

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static


register = template.Library()


@register.simple_tag
def dashboard_static(path):
    url = static(path)
    source = finders.find(path)
    if source:
        version = sha256(Path(source).read_bytes()).hexdigest()[:16]
        return f'{url}?v={version}'
    return url
