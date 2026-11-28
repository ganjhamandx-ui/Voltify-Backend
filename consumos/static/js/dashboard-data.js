const dashboardSourceElement = document.getElementById(
    "voltify-dashboard-source"
);

const dashboardSource = dashboardSourceElement
    ? JSON.parse(dashboardSourceElement.textContent)
    : {
        artefactos: [],
        consumos: [],
        tarifa: {
            disponible: false,
            fuente: "sin_configurar",
            valor_kwh: null,
            cargo_fijo_mensual: null,
            empresa: "",
            comuna: ""
        },
        meta: {
            disponible: false,
            meta_consumo_kwh: null,
            meta_costo_clp: null,
            mes: null,
            anio: null
        }
    };

const sourceArtifacts = Array.isArray(
    dashboardSource.artefactos
)
    ? dashboardSource.artefactos
    : [];

const sourceConsumptions = Array.isArray(
    dashboardSource.consumos
)
    ? dashboardSource.consumos
        .map(item => ({
            ...item,
            consumo_kwh:
                Number(
                    item.consumo_kwh
                )
                ||
                0,
            parsedDate:
                new Date(
                    item.fecha.slice(0, 19)
                )
        }))
        .filter(
            item =>
                !Number.isNaN(
                    item.parsedDate.getTime()
                )
        )
    : [];

const sourceTariff = (
    dashboardSource.tarifa
    &&
    typeof dashboardSource.tarifa
    ===
    "object"
)
    ? dashboardSource.tarifa
    : {};

const sourceMeta = (
    dashboardSource.meta
    &&
    typeof dashboardSource.meta
    ===
    "object"
)
    ? dashboardSource.meta
    : {};

const tarifasMensuales = dashboardSource.tarifas_mensuales ?? {};

function claveMes(dia) {
    return dia.getFullYear() + "-" + String(dia.getMonth() + 1).padStart(2, "0");
}

function startOfDay(date) {
    const result =
        new Date(
            date
        );

    result.setHours(
        0,
        0,
        0,
        0
    );

    return result;
}


function addDays(
    date,
    amount
) {
    const result =
        new Date(
            date
        );

    result.setDate(
        result.getDate()
        +
        amount
    );

    return result;
}


function startOfMonth(date) {
    return new Date(
        date.getFullYear(),
        date.getMonth(),
        1
    );
}


function addMonths(
    date,
    amount
) {
    return new Date(
        date.getFullYear(),
        date.getMonth()
        +
        amount,
        1
    );
}


function filterConsumptions(
    start,
    end
) {
    return sourceConsumptions.filter(
        item => (
            item.parsedDate
            >=
            start
            &&
            item.parsedDate
            <
            end
        )
    );
}


function sumConsumptions(items) {
    return items.reduce(
        (
            total,
            item
        ) =>
            total
            +
            item.consumo_kwh,
        0
    );
}


function calculateChange(
    current,
    previous
) {
    if (
        previous <= 0
    ) {
        return null;
    }

    return Number(
        (
            (
                (
                    current
                    -
                    previous
                )
                /
                previous
            )
            *
            100
        ).toFixed(1)
    );
}


function mesesCosto(start, end) {
    // Los rangos son días de Santiago con fin exclusivo.
    const hasta = new Date(Math.min(end, tomorrowStart));
    const meses = [];
    for (let dia = start; dia < hasta;) {
        const siguiente = addMonths(startOfMonth(dia), 1);
        const cierre = new Date(Math.min(siguiente, hasta));
        const mes = claveMes(dia);
        meses.push({ mes, desde: dia, cierre, diasMes: addDays(siguiente, -1).getDate(),
            tarifa: tarifasMensuales[mes] ?? { estado: "estado_desconocido" } });
        dia = cierre;
    }
    return meses;
}


function costosPeriodo(items, start, end) {
    const meses = mesesCosto(start, end);
    if (!meses.length || meses.some(({ tarifa }) => tarifa.estado !== "disponible")) return null;
    let variable = 0;
    let fijo = 0;
    for (const { desde, cierre, diasMes, tarifa } of meses) {
        const kwh = sumConsumptions(items.filter(item => item.parsedDate >= desde && item.parsedDate < cierre));
        const dias = Math.round((cierre - desde) / 86400000);
        variable += Math.round(kwh * Number(tarifa.variable) * 100);
        fijo += Math.round(Number(tarifa.fijo) * dias / diasMes * 100);
    }
    return { variable: variable / 100, fijo: fijo / 100, total: (variable + fijo) / 100 };
}

function buildMonthlyGoal() {
    if (
        sourceMeta.disponible
        !==
        true
    ) {
        return null;
    }

    const currentDate = now;

    const metaMonth =
        Number(
            sourceMeta.mes
        );

    const metaYear =
        Number(
            sourceMeta.anio
        );

    if (
        Number.isFinite(
            metaMonth
        )
        &&
        Number.isFinite(
            metaYear
        )
        &&
        (
            metaMonth
            !==
            currentDate.getMonth() + 1
            ||
            metaYear
            !==
            currentDate.getFullYear()
        )
    ) {
        return null;
    }

    const currentMonthStart =
        startOfMonth(
            currentDate
        );

    const currentMonthEnd =
        addMonths(
            currentMonthStart,
            1
        );

    const monthlyConsumption =
        Number(
            sumConsumptions(
                filterConsumptions(
                    currentMonthStart,
                    currentMonthEnd
                )
            ).toFixed(2)
        );

    const consumptionTarget =
        Number(
            sourceMeta.meta_consumo_kwh
        );

    if (
        Number.isFinite(
            consumptionTarget
        )
        &&
        consumptionTarget > 0
    ) {
        return {
            type:
                "kwh",

            current:
                monthlyConsumption,

            target:
                consumptionTarget,

            progress:
                Number(
                    (
                        monthlyConsumption
                        /
                        consumptionTarget
                        *
                        100
                    ).toFixed(1)
                )
        };
    }

    const costTarget =
        Number(
            sourceMeta.meta_costo_clp
        );

    if (
        Number.isFinite(
            costTarget
        )
        &&
        costTarget > 0
    ) {
        const monthlyBill = costosPeriodo(
            filterConsumptions(currentMonthStart, tomorrowStart), currentMonthStart, currentMonthEnd
        )?.total ?? null;

        if (
            monthlyBill
            ===
            null
        ) {
            return null;
        }

        return {
            type:
                "clp",

            current:
                monthlyBill,

            target:
                costTarget,

            progress:
                Number(
                    (
                        monthlyBill
                        /
                        costTarget
                        *
                        100
                    ).toFixed(1)
                )
        };
    }

    return null;
}


function shortDayLabel(date) {
    return new Intl.DateTimeFormat(
        "es-CL",
        {
            weekday:
                "short"
        }
    )
        .format(
            date
        )
        .replace(
            ".",
            ""
        )
        .replace(
            /^./,
            value =>
                value.toUpperCase()
        );
}


function shortDateLabel(date) {
    return new Intl.DateTimeFormat(
        "es-CL",
        {
            day:
                "2-digit",

            month:
                "2-digit"
        }
    ).format(
        date
    );
}


function shortMonthLabel(date) {
    return new Intl.DateTimeFormat(
        "es-CL",
        {
            month:
                "short"
        }
    )
        .format(
            date
        )
        .replace(
            ".",
            ""
        )
        .replace(
            /^./,
            value =>
                value.toUpperCase()
        );
}


function buildAppliances(items, start, end) {
    const totals =
        new Map();

    items.forEach(
        item => {
            const key =
                String(
                    item.artefacto_id
                );

            const current =
                totals.get(
                    key
                )
                ||
                {
                    id:
                        item.artefacto_id,

                    name:
                        item.artefacto,

                    category:
                        item.categoria
                        ||
                        "Otros",

                    consumption: 0,
                    items: []
                };

            current.items.push(item);
            current.consumption +=
                item.consumo_kwh;

            totals.set(
                key,
                current
            );
        }
    );

    return Array.from(
        totals.values()
    )
        .filter(
            item =>
                item.consumption
                >
                0
        )
        .sort(
            (
                a,
                b
            ) =>
                b.consumption
                -
                a.consumption
        )
        .map(
            item => ({
                ...item,

                consumption:
                    Number(
                        item.consumption
                            .toFixed(2)
                    ),

                estimatedCost: costosPeriodo(item.items, start, end)?.variable ?? null
            })
        );
}


function isMonitoring(value) {
    return (
        value === true
        ||
        value === 1
        ||
        value === "1"
        ||
        value === "true"
    );
}


function activeDevices() {
    return sourceArtifacts.filter(
        artefacto =>
            isMonitoring(
                artefacto.monitoreando
            )
    ).length;
}


function buildHourlySeries(items) {
    const values =
        Array.from(
            {
                length:
                    24
            },

            () =>
                0
        );

    items.forEach(
        item => {
            values[
                item.parsedDate
                    .getHours()
            ] +=
                item.consumo_kwh;
        }
    );

    return values.map(
        (
            value,
            hour
        ) => ({
            hour:
                `${
                    String(
                        hour
                    ).padStart(
                        2,
                        "0"
                    )
                }:00`,

            value:
                Number(
                    value.toFixed(2)
                )
        })
    );
}


function buildDailySeries(
    start,
    days
) {
    return Array.from(
        {
            length:
                days
        },

        (
            _,
            index
        ) => {
            const dayStart =
                addDays(
                    start,
                    index
                );

            const dayEnd =
                addDays(
                    dayStart,
                    1
                );

            return {
                hour:
                    shortDayLabel(
                        dayStart
                    ),

                value:
                    Number(
                        sumConsumptions(
                            filterConsumptions(
                                dayStart,
                                dayEnd
                            )
                        ).toFixed(2)
                    )
            };
        }
    );
}


function buildWeeklySeries(
    monthStart,
    monthEnd
) {
    const weeks = [];

    let cursor =
        new Date(
            monthStart
        );

    let week = 1;

    while (
        cursor
        <
        monthEnd
    ) {
        const next =
            new Date(
                Math.min(
                    addDays(
                        cursor,
                        7
                    ).getTime(),

                    monthEnd.getTime()
                )
            );

        weeks.push(
            {
                hour:
                    `Semana ${week}`,

                value:
                    Number(
                        sumConsumptions(
                            filterConsumptions(
                                cursor,
                                next
                            )
                        ).toFixed(2)
                    )
            }
        );

        cursor = next;

        week += 1;
    }

    return weeks;
}


function buildMonthlySeries(
    start,
    months
) {
    return Array.from(
        {
            length:
                months
        },

        (
            _,
            index
        ) => {
            const monthStart =
                addMonths(
                    start,
                    index
                );

            const monthEnd =
                addMonths(
                    monthStart,
                    1
                );

            return {
                hour:
                    shortMonthLabel(
                        monthStart
                    ),

                value:
                    Number(
                        sumConsumptions(
                            filterConsumptions(
                                monthStart,
                                monthEnd
                            )
                        ).toFixed(2)
                    )
            };
        }
    );
}


function buildDayComparison(
    todayStart
) {
    const current =
        buildHourlySeries(
            filterConsumptions(
                todayStart,

                addDays(
                    todayStart,
                    1
                )
            )
        );

    const previousStart =
        addDays(
            todayStart,
            -1
        );

    const previous =
        buildHourlySeries(
            filterConsumptions(
                previousStart,
                todayStart
            )
        );

    return current
        .filter(
            (
                _,
                index
            ) =>
                index
                %
                2
                ===
                0
        )
        .map(
            (
                item,
                index
            ) => {
                const sourceIndex =
                    index
                    *
                    2;

                return {
                    hour:
                        item.hour,

                    current:
                        Number(
                            (
                                current[
                                    sourceIndex
                                ].value
                                +
                                (
                                    current[
                                        sourceIndex
                                        +
                                        1
                                    ]?.value
                                    ||
                                    0
                                )
                            ).toFixed(2)
                        ),

                    previous:
                        Number(
                            (
                                previous[
                                    sourceIndex
                                ].value
                                +
                                (
                                    previous[
                                        sourceIndex
                                        +
                                        1
                                    ]?.value
                                    ||
                                    0
                                )
                            ).toFixed(2)
                        )
                };
            }
        );
}


function buildWeekComparison(
    weekStart
) {
    const previousWeekStart =
        addDays(
            weekStart,
            -7
        );

    return Array.from(
        {
            length:
                7
        },

        (
            _,
            index
        ) => {
            const currentStart =
                addDays(
                    weekStart,
                    index
                );

            const currentEnd =
                addDays(
                    currentStart,
                    1
                );

            const previousStart =
                addDays(
                    previousWeekStart,
                    index
                );

            const previousEnd =
                addDays(
                    previousStart,
                    1
                );

            return {
                hour:
                    shortDayLabel(
                        currentStart
                    ),

                current:
                    Number(
                        sumConsumptions(
                            filterConsumptions(
                                currentStart,
                                currentEnd
                            )
                        ).toFixed(2)
                    ),

                previous:
                    Number(
                        sumConsumptions(
                            filterConsumptions(
                                previousStart,
                                previousEnd
                            )
                        ).toFixed(2)
                    )
            };
        }
    );
}


function buildMonthComparison(
    currentStart,
    currentEnd
) {
    const previousStart =
        addMonths(
            currentStart,
            -1
        );

    const previousEnd =
        currentStart;

    const currentWeeks =
        buildWeeklySeries(
            currentStart,
            currentEnd
        );

    const previousWeeks =
        buildWeeklySeries(
            previousStart,
            previousEnd
        );

    const length =
        Math.max(
            currentWeeks.length,
            previousWeeks.length
        );

    return Array.from(
        {
            length
        },

        (
            _,
            index
        ) => ({
            hour:
                `Semana ${index + 1}`,

            current:
                currentWeeks[
                    index
                ]?.value
                ||
                0,

            previous:
                previousWeeks[
                    index
                ]?.value
                ||
                0
        })
    );
}


function buildThreeMonthComparison(
    currentStart
) {
    const previousStart =
        addMonths(
            currentStart,
            -3
        );

    return Array.from(
        {
            length:
                3
        },

        (
            _,
            index
        ) => {
            const currentMonth =
                addMonths(
                    currentStart,
                    index
                );

            const currentEnd =
                addMonths(
                    currentMonth,
                    1
                );

            const previousMonth =
                addMonths(
                    previousStart,
                    index
                );

            const previousEnd =
                addMonths(
                    previousMonth,
                    1
                );

            return {
                hour:
                    shortMonthLabel(
                        currentMonth
                    ),

                current:
                    Number(
                        sumConsumptions(
                            filterConsumptions(
                                currentMonth,
                                currentEnd
                            )
                        ).toFixed(2)
                    ),

                previous:
                    Number(
                        sumConsumptions(
                            filterConsumptions(
                                previousMonth,
                                previousEnd
                            )
                        ).toFixed(2)
                    )
            };
        }
    );
}


function buildTrend(
    start,
    units,
    unitType
) {
    return Array.from(
        {
            length:
                units
        },

        (
            _,
            index
        ) => {
            let itemStart;
            let itemEnd;
            let label;


            if (
                unitType
                ===
                "day"
            ) {
                itemStart =
                    addDays(
                        start,
                        index
                    );

                itemEnd =
                    addDays(
                        itemStart,
                        1
                    );

                label =
                    shortDateLabel(
                        itemStart
                    );

            } else if (
                unitType
                ===
                "week"
            ) {
                itemStart =
                    addDays(
                        start,
                        index
                        *
                        7
                    );

                itemEnd =
                    addDays(
                        itemStart,
                        7
                    );

                label =
                    `Sem ${index + 1}`;

            } else {
                itemStart =
                    addMonths(
                        start,
                        index
                    );

                itemEnd =
                    addMonths(
                        itemStart,
                        1
                    );

                label =
                    shortMonthLabel(
                        itemStart
                    );

            }

            const items = filterConsumptions(itemStart, new Date(Math.min(itemEnd, tomorrowStart)));
            const costos = costosPeriodo(items, itemStart, itemEnd);
            return {
                day: label,
                consumption: Number(sumConsumptions(items).toFixed(2)),
                cost: costos?.variable ?? null,
                billCost: costos?.total ?? null
            };
        }
    );
}


function makePeriodData({
    start,
    end,
    previousStart,
    previousEnd,
    mainSeries,
    trend,
    comparison
}) {
    const currentItems =
        filterConsumptions(
            start,
            end
        );

    const previousItems =
        filterConsumptions(
            previousStart,
            previousEnd
        );

    const currentTotal =
        sumConsumptions(
            currentItems
        );

    const previousTotal =
        sumConsumptions(
            previousItems
        );

    const costo = costosPeriodo(currentItems, start, end);
    const anterior = costosPeriodo(previousItems, previousStart, previousEnd);
    const currentEnergyCost = costo?.variable ?? null;
    const previousEnergyCost = anterior?.variable ?? null;
    const currentBillTotal = costo?.total ?? null;
    const previousBillTotal = anterior?.total ?? null;
    const fixedChargeApplied = costo?.fijo ?? null;
    const tariffAvailable = costo !== null;
    const tarifa = tarifasMensuales[claveMes(start)];
    const meses = mesesCosto(start, end);
    const pendientesTarifa = meses
        .filter(({ tarifa }) => tarifa.estado !== "disponible")
        .map(({ mes, tarifa }) => ({ mes, estado: tarifa.estado, campo: tarifa.campo }));
    const mesesReferenciaHistorica = meses.filter(({ tarifa }) => tarifa.modo === "referencia_historica")
        .map(({ mes }) => mes);

    return {
        consumptionToday:
            Number(
                currentTotal
                    .toFixed(2)
            ),

        consumptionChange:
            calculateChange(
                currentTotal,
                previousTotal
            ),

        estimatedCost:
            currentEnergyCost,

        costChange:
            (
                currentEnergyCost
                !==
                null
                &&
                previousEnergyCost
                !==
                null
            )

                ? calculateChange(
                    currentEnergyCost,
                    previousEnergyCost
                )

                : null,

        costAvailable:
            tariffAvailable,

        energyCost:
            currentEnergyCost,

        estimatedBill:
            currentBillTotal,

        previousEstimatedBill:
            previousBillTotal,

        fixedChargeApplied,
        pendientesTarifa,
        mesesReferenciaHistorica,


        tariff: {
            available:
                tariffAvailable,

            source:
                sourceTariff.fuente
                ||
                "sin_configurar",

            rate: tarifa?.estado === "disponible" && claveMes(start) === claveMes(addDays(end, -1)) ? Number(tarifa.variable) : null,
            monthlyFixedCharge: tarifa?.estado === "disponible" && claveMes(start) === claveMes(addDays(end, -1)) ? Number(tarifa.fijo) : null,

            company:
                sourceTariff.empresa
                ||
                "",

            commune:
                sourceTariff.comuna
                ||
                ""
        },

        activeDevices:
            activeDevices(),

        totalDevices:
            sourceArtifacts.length,

        goal:
            buildMonthlyGoal(),

        hourlyConsumption:
            mainSeries,

        appliances:
            buildAppliances(
                currentItems, start, end
            ),

        trend,

        comparison
    };
}


const now = dashboardSource.fecha_local ? new Date(dashboardSource.fecha_local + "T00:00:00") : new Date();

const todayStart =
    startOfDay(
        now
    );

const tomorrowStart =
    addDays(
        todayStart,
        1
    );

const weekStart =
    addDays(
        todayStart,
        -6
    );

const weekEnd =
    tomorrowStart;

const previousWeekStart =
    addDays(
        weekStart,
        -7
    );

const previousWeekEnd =
    weekStart;

const monthStart =
    startOfMonth(
        now
    );

const monthEnd =
    addMonths(
        monthStart,
        1
    );

const previousMonthStart =
    addMonths(
        monthStart,
        -1
    );

const previousMonthEnd =
    monthStart;

const threeMonthStart =
    addMonths(
        monthStart,
        -2
    );

const threeMonthEnd =
    monthEnd;

const previousThreeMonthStart =
    addMonths(
        threeMonthStart,
        -3
    );

const previousThreeMonthEnd =
    threeMonthStart;


const dashboardData = {

    day:
        makePeriodData({

            start:
                todayStart,

            end:
                tomorrowStart,

            previousStart:
                addDays(
                    todayStart,
                    -1
                ),

            previousEnd:
                todayStart,

            mainSeries:
                buildHourlySeries(
                    filterConsumptions(
                        todayStart,
                        tomorrowStart
                    )
                ),

            trend:
                buildTrend(
                    addDays(
                        todayStart,
                        -6
                    ),
                    7,
                    "day"
                ),

            comparison:
                buildDayComparison(
                    todayStart
                ),

            fixedChargeMonths:
                0
        }),


    week:
        makePeriodData({

            start:
                weekStart,

            end:
                weekEnd,

            previousStart:
                previousWeekStart,

            previousEnd:
                previousWeekEnd,

            mainSeries:
                buildDailySeries(
                    weekStart,
                    7
                ),

            trend:
                buildTrend(
                    addDays(
                        todayStart,
                        -27
                    ),
                    4,
                    "week"
                ),

            comparison:
                buildWeekComparison(
                    weekStart
                ),

            fixedChargeMonths:
                0
        }),


    month:
        makePeriodData({

            start:
                monthStart,

            end:
                monthEnd,

            previousStart:
                previousMonthStart,

            previousEnd:
                previousMonthEnd,

            mainSeries:
                buildWeeklySeries(
                    monthStart,
                    monthEnd
                ),

            trend:
                buildTrend(
                    addMonths(
                        monthStart,
                        -3
                    ),
                    4,
                    "month"
                ),

            comparison:
                buildMonthComparison(
                    monthStart,
                    monthEnd
                ),

            fixedChargeMonths:
                1
        }),


    "3months":
        makePeriodData({

            start:
                threeMonthStart,

            end:
                threeMonthEnd,

            previousStart:
                previousThreeMonthStart,

            previousEnd:
                previousThreeMonthEnd,

            mainSeries:
                buildMonthlySeries(
                    threeMonthStart,
                    3
                ),

            trend:
                buildTrend(
                    addMonths(
                        monthStart,
                        -5
                    ),
                    6,
                    "month"
                ),

            comparison:
                buildThreeMonthComparison(
                    threeMonthStart
                ),

            fixedChargeMonths:
                3
        })
};
