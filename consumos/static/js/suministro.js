function filtrarOpciones(select, permitidas, limpiar) {
    for (const opcion of select.options) {
        opcion.disabled = opcion.hidden = Boolean(opcion.value && !permitidas.has(opcion.value));
    }
    if (limpiar || select.selectedOptions[0]?.disabled) select.value = '';
}

function actualizarSuministro(limpiarComuna = false, limpiarEmpresa = false) {
    const opcionesSuministro = JSON.parse(document.getElementById('voltify-suministros').textContent);
    const regionSuministro = document.getElementById('id_region');
    const comunaSuministro = document.getElementById('id_comuna');
    const empresaSuministro = document.getElementById('id_empresa');
    const regionales = opcionesSuministro.filter(([region]) => region === regionSuministro.value);
    filtrarOpciones(comunaSuministro, new Set(regionales.map(([, comuna]) => comuna)), limpiarComuna);
    const comunales = regionales.filter(([, comuna]) => comuna === comunaSuministro.value);
    const empresas = new Set(comunales.map(([, , empresa]) => empresa));
    filtrarOpciones(empresaSuministro, empresas, limpiarEmpresa);
    if (empresas.size === 1) empresaSuministro.value = [...empresas][0];
}

document.addEventListener('change', event => {
    const campo = event.target.id;
    if (campo === 'id_region') actualizarSuministro(true, true);
    if (campo === 'id_comuna') actualizarSuministro(false, true);
    if (['id_region', 'id_comuna', 'id_empresa'].includes(campo) && document.getElementById('form-configuracion')) {
        const datos = document.getElementById('datos-tarifa');
        datos.hidden = true;
        const aclaracion = document.getElementById('aclaracion-tarifa');
        if (aclaracion) aclaracion.hidden = true;
        document.querySelectorAll('#datos-tarifa button, #aclaracion-tarifa input, #aclaracion-tarifa select')
            .forEach(control => { control.disabled = true; });
        document.getElementById('estado-tarifa').textContent =
            'Suministro modificado. Guarda los cambios para consultar la tarifa.';
    }
});
actualizarSuministro();

document.addEventListener('submit', async event => {
    const form = event.target;
    if (form.id !== 'form-configuracion' || !window.fetch) return;
    event.preventDefault();
    if (form.getAttribute('aria-busy') === 'true') return;
    const estado = document.getElementById('estado-tarifa');
    const datos = document.getElementById('datos-tarifa');
    const cuerpo = new FormData(form, event.submitter);
    const controles = Array.from(form.elements).filter(control => !control.disabled);
    controles.forEach(control => { control.disabled = true; });
    datos.hidden = true;
    estado.textContent = 'Guardando el suministro y consultando la tarifa…';
    form.setAttribute('aria-busy', 'true');

    try {
        const respuesta = await fetch(form.action, { method: 'POST', body: cuerpo });
        if (!respuesta.ok) throw new Error('Respuesta no disponible');
        const pagina = new DOMParser().parseFromString(await respuesta.text(), 'text/html');
        const actualizado = pagina.getElementById(form.id);
        if (!actualizado) {
            if (respuesta.redirected) window.location.assign(respuesta.url);
            throw new Error('Formulario no disponible');
        }
        document.getElementById('voltify-suministros').textContent =
            pagina.getElementById('voltify-suministros').textContent;
        document.querySelector('.configuracion-info-card').replaceWith(pagina.querySelector('.configuracion-info-card'));
        form.replaceWith(actualizado);
        actualizarSuministro();
        const resumen = document.getElementById('estado-tarifa');
        resumen.tabIndex = -1;
        resumen.focus();
        resumen.scrollIntoView({ block: 'nearest' });
    } catch (error) {
        estado.textContent = 'No se pudo verificar el guardado. Reintenta para consultar la tarifa.';
        controles.forEach(control => { control.disabled = false; });
        form.removeAttribute('aria-busy');
    }
});
