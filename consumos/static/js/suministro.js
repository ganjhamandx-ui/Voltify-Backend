const opcionesSuministro = JSON.parse(document.getElementById('voltify-suministros').textContent);
const regionSuministro = document.getElementById('id_region');
const comunaSuministro = document.getElementById('id_comuna');
const empresaSuministro = document.getElementById('id_empresa');

function filtrarOpciones(select, permitidas, limpiar) {
    for (const opcion of select.options) {
        opcion.disabled = opcion.hidden = Boolean(opcion.value && !permitidas.has(opcion.value));
    }
    if (limpiar || select.selectedOptions[0]?.disabled) select.value = '';
}

function actualizarSuministro(limpiarComuna = false, limpiarEmpresa = false) {
    const regionales = opcionesSuministro.filter(([region]) => region === regionSuministro.value);
    filtrarOpciones(comunaSuministro, new Set(regionales.map(([, comuna]) => comuna)), limpiarComuna);
    const comunales = regionales.filter(([, comuna]) => comuna === comunaSuministro.value);
    filtrarOpciones(empresaSuministro, new Set(comunales.map(([, , empresa]) => empresa)), limpiarEmpresa);
}

regionSuministro.addEventListener('change', () => actualizarSuministro(true, true));
comunaSuministro.addEventListener('change', () => actualizarSuministro(false, true));
actualizarSuministro();
