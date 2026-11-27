import catalogo from './catalogo.json' with { type: 'json' };

const tarifas = catalogo.tarifas;
const combinaciones = tarifas.reduce((total, tarifa) => total + tarifa.servicio_publico_fet.length, 0);
const fuentes = new Map(catalogo.fuentes.map(fuente => [fuente.id, fuente]));
const porId = new Map(tarifas.map(tarifa => [tarifa.id, tarifa]));
const porSuministro = new Map();

function clave(tarifa) {
    return JSON.stringify([tarifa.region, tarifa.comuna, tarifa.distribuidora]);
}

for (const tarifa of tarifas) {
    const suministro = clave(tarifa);
    const opciones = porSuministro.get(suministro) ?? [];
    opciones.push(tarifa);
    porSuministro.set(suministro, opciones);
}

function json(datos, status = 200) {
    return Response.json({ version: catalogo.version, ...datos }, {
        status, headers: { 'Cache-Control': 'no-store' },
    });
}

function error(codigo, status) {
    return json({ error: codigo }, status);
}

function opcionesUnicas(filas, campo) {
    return [...new Map(filas.map(fila => [
        fila[campo], { id: fila[campo], nombre: fila[`${campo}_nombre`] },
    ])).values()];
}

function conFuente(tarifa) {
    const { servicio_publico_fet, ...publica } = tarifa;
    return { ...publica, fuente: fuentes.get(tarifa.fuente) };
}

function conFet(tarifa, fet) {
    const precio = tarifa.servicio_publico_fet?.[fet - 1];
    if (precio === undefined) return null;
    return {
        ...tarifa, fet, id: tarifa.id.replace('-fet1-', `-fet${fet}-`),
        componentes: tarifa.componentes.map(cargo => cargo.clave === 'servicio_publico'
            ? { ...cargo, valor: precio, celda: cargo.celda + ` / tramo de consumo ${fet}` }
            : cargo),
    };
}

const territorios = [...porSuministro.values()].map(([tarifa]) =>
    Object.fromEntries([
        'region', 'region_nombre', 'comuna', 'comuna_nombre', 'distribuidora', 'distribuidora_nombre',
    ].map(campo => [campo, tarifa[campo]])));

export default {
    fetch(request) {
        if (request.method !== 'GET') {
            const respuesta = error('metodo_no_permitido', 405);
            respuesta.headers.set('Allow', 'GET');
            return respuesta;
        }
        const { pathname, searchParams: p } = new URL(request.url);
        const suministro = {
            region: p.get('region'), comuna: p.get('comuna'),
            distribuidora: p.get('distribuidora'),
        };
        const regionales = territorios.filter(t => t.region === suministro.region);
        const comunales = regionales.filter(t => t.comuna === suministro.comuna);

        switch (pathname) {
            case '/v1/estado':
                return json({ estado: 'ok', registros: tarifas.length,
                    combinaciones,
                    comunas: new Set(territorios.map(t => t.comuna)).size });
            case '/v1/territorios':
                return json({ datos: territorios });
            case '/v1/candidatas': {
                if (!Object.values(suministro).every(Boolean) || !/^\d{4}-(0[1-9]|1[0-2])$/.test(p.get('mes') ?? '')) {
                    return error('suministro_y_mes_requeridos', 400);
                }
                const filas = (porSuministro.get(clave(suministro)) ?? []).filter(t => t.mes_revisado === p.get('mes'));
                return filas.length ? json({
                    datos: filas.flatMap(t => t.servicio_publico_fet.map((_, i) => conFuente(conFet(t, i + 1)))),
                }) : error('sin_cobertura', 404);
            }
            case '/v1/fuentes':
                return json({ datos: catalogo.fuentes });
            case '/v1/regiones':
                return json({ datos: opcionesUnicas(territorios, 'region') });
            case '/v1/comunas':
                return suministro.region
                    ? json({ datos: opcionesUnicas(regionales, 'comuna') })
                    : error('region_requerida', 400);
            case '/v1/distribuidoras':
                return suministro.region && suministro.comuna
                    ? json({ datos: opcionesUnicas(comunales, 'distribuidora') })
                    : error('region_y_comuna_requeridas', 400);
            case '/v1/cobertura':
                return json({ datos: (Object.values(suministro).every(Boolean)
                    ? porSuministro.get(clave(suministro)) ?? [] : tarifas).map(t => ({
                    id: t.id, region: t.region, comuna: t.comuna,
                    region_nombre: t.region_nombre, comuna_nombre: t.comuna_nombre,
                    distribuidora_nombre: t.distribuidora_nombre,
                    distribuidora: t.distribuidora, opcion: t.opcion,
                    red: t.red, tramo: t.tramo, fet: t.fet ?? null,
                    sector: t.sector ?? null, mes: t.mes_revisado,
                })) });
            case '/v1/tarifas': {
                const mes = p.get('mes');
                if (!Object.values(suministro).every(Boolean) || !/^\d{4}-(0[1-9]|1[0-2])$/.test(mes ?? '')) {
                    return error('suministro_y_mes_requeridos', 400);
                }
                const candidatas = (porSuministro.get(clave(suministro)) ?? [])
                    .filter(t => t.mes_revisado === mes);
                if (candidatas.length === 0) return error('sin_cobertura', 404);
                const opcion = p.get('opcion');
                const red = p.get('red');
                const tramo = p.get('tramo');
                const fet = p.get('fet');
                const sector = p.get('sector');
                if (!opcion || !red || !tramo ||
                    (candidatas.some(t => t.fet) && !fet) ||
                    (candidatas.some(t => t.sector) && !sector)) {
                    return json({
                        error: 'condiciones_requeridas',
                        opciones: candidatas.map(t => ({
                            opcion: t.opcion, red: t.red, tramo: t.tramo,
                            fet: t.fet ?? null, sector: t.sector ?? null,
                            condicion: t.condicion,
                        })),
                    }, 422);
                }
                if (!/^[1-5]$/.test(fet)) return error('tramo_de_consumo_invalido', 400);
                const coincidencias = candidatas.filter(t =>
                    t.opcion === opcion && t.red === red && String(t.tramo) === tramo &&
                    (t.sector ?? null) === sector)
                    .map(t => conFet(t, Number(fet))).filter(Boolean);
                if (coincidencias.length === 0) return error('sin_coincidencia', 404);
                if (coincidencias.length !== 1) return error('tarifa_ambigua', 409);
                return json({ tarifa: conFuente(coincidencias[0]) });
            }
            default: {
                const prefijo = '/v1/tarifas/';
                const id = pathname.slice(prefijo.length);
                const tramo = id.match(/-fet([1-5])-/);
                const base = pathname.startsWith(prefijo) && tramo && porId.get(id.replace(tramo[0], '-fet1-'));
                const tarifa = base && conFet(base, Number(tramo[1]));
                return tarifa ? json({ tarifa: conFuente(tarifa) }) : error('no_encontrado', 404);
            }
        }
    },
};
