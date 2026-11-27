import assert from 'node:assert/strict';
import test from 'node:test';
import worker from './src.mjs';

const llamar = (ruta, metodo = 'GET') =>
    worker.fetch(new Request(`https://test.invalid/v1${ruta}`, { method: metodo }));

test('cobertura real y cargos contrastados con las publicaciones originales', async () => {
    const cobertura = (await llamar('/cobertura').json()).datos;
    assert.ok(cobertura.length > 4000);
    assert.equal(new Set(cobertura.map(t => t.id)).size, cobertura.length);
    assert.equal((await llamar('/fuentes').json()).datos.length, 8);
    const esperados = {
        'edelaysen-chile-chico': ['1319.135', ['0.855', '172.888', '39.411', '74.616']],
        'enel-distribucion-chile-cerrillos': ['734.640', ['0.855', '20.489', '162.041', '29.843', '24.411']],
        'cge-distribucion-alhue': ['1075.36', ['0.855', '31.512', '149.345', '31.502', '34.293']],
    };
    for (const [prefijo, [fijo, variables]] of Object.entries(esperados)) {
        const ficha = cobertura.find(t => t.id.startsWith(prefijo) && t.tramo === 1 && t.mes === '2026-11');
        const respuesta = llamar('/tarifas/' + ficha.id);
        assert.equal(respuesta.status, 200);
        const { tarifa } = await respuesta.json();
        assert.equal(tarifa.cargo_fijo.valor, fijo);
        assert.deepEqual(tarifa.componentes.map(c => c.valor), variables);
        assert.match(tarifa.fuente.sha256, /^[a-f0-9]{64}$/);
    }
});

test('candidatas separan sectores, tramos facturados y la región del CUT', async () => {
    const estado = await llamar('/estado').json();
    assert.equal(estado.combinaciones, estado.registros * 5);
    assert.ok(estado.comunas >= 299);
    const base = '/candidatas?region=biobio&comuna=san-pedro-de-la-paz&distribuidora=cge-distribucion';
    const { datos } = await llamar(base + '&mes=2026-11').json();
    assert.equal(new Set(datos.map(t => t.sector)).size, 4);
    const servicio = datos.find(t => t.sector === 'STxE-2-A' && t.tramo === 1 && t.fet === 5)
        .componentes.find(cargo => cargo.clave === 'servicio_publico');
    assert.equal(servicio.valor, '4.084');
    assert.equal(llamar(base + '&mes=2026-09').status, 404);

    const enel = await llamar('/candidatas?region=metropolitana&comuna=santiago&distribuidora=enel-distribucion-chile&mes=2026-11').json();
    const tarifa = enel.datos.find(t => t.red === 'BT_AA' && t.tramo === 1 && t.fet === 2);
    assert.equal(tarifa.componentes.find(cargo => cargo.clave === 'servicio_publico').valor, '1.778');
    assert.equal((await llamar('/tarifas/' + tarifa.id).json()).tarifa.fet, 2);
});

test('Santiago usa la columna de su comuna y el pliego de cada mes', async () => {
    const base = '/tarifas?region=metropolitana&comuna=santiago&distribuidora=enel-distribucion-chile&opcion=BT1&red=BT_AA&tramo=1&fet=1';
    for (const [mes, fijo, etr] of [
        ['09', '727.230', '23.990'], ['10', '731.760', '23.953'], ['11', '734.640', '24.411'],
    ]) {
        const respuesta = llamar(base + '&mes=2026-' + mes);
        assert.equal(respuesta.status, 200);
        const { tarifa } = await respuesta.json();
        assert.equal(tarifa.cargo_fijo.valor, fijo);
        assert.equal(tarifa.componentes.find(c => c.clave === 'distribucion_etr').valor, etr);
        assert.equal(tarifa.fuente.id, 'enel-2026-' + mes);
    }
});

test('consulta por suministro, condiciones faltantes e histórico sin cobertura', async () => {
    const base = '/tarifas?region=aysen&comuna=chile-chico&distribuidora=edelaysen';
    const condiciones = '&opcion=BT1&red=A%C3%A9reo&tramo=1&fet=1';
    assert.equal(llamar(base).status, 400);
    const incompleta = llamar(base + '&mes=2026-11');
    assert.equal(incompleta.status, 422);
    assert.equal((await incompleta.json()).opciones.length, 6);
    assert.equal(llamar(base + '&mes=2026-10' + condiciones).status, 404);
    assert.equal(llamar(base + '&mes=2026-11' + condiciones).status, 200);
    assert.equal(llamar('/tarifas/desconocida').status, 404);
    assert.equal(llamar('/estado', 'POST').status, 405);
});
