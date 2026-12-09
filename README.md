# bike-rio-gbfs

Recolecta cada 15 minutos el estado de las estaciones del **Bike Rio** (Bike Itaú Río de Janeiro, operado por Tembici) desde su feed público
[GBFS v3.0](https://riodejaneiro.publicbikesystem.net/customer/gbfs/v3.0/gbfs.json) y estima **retiradas de bicicletas** (viajes) por hora,
por tipo de bicicleta (mecánica / eléctrica) y por estación.

No está afiliado a Tembici ni a Itaú. El feed es abierto (figura en el [registro de MobilityData](https://github.com/MobilityData/gbfs/blob/master/systems.csv),
sistema `bike_rio`) y no trae datos de usuarios ni viajes: solo el estado de las estaciones en cada momento.

## Cómo se estima

El feed muestra cuántas bicicletas hay disponibles en cada estación **en ese momento**. Cada corrida hace una ráfaga de 5 consultas (una por minuto) y,
entre una consulta y la siguiente, compara estación por estación:

- si bajó la cantidad de bicicletas disponibles, cuenta **retiradas** (un viaje que empieza); si subió, **devoluciones** (un viaje que termina);
- si el cambio de una estación en un intervalo es de 6 bicicletas o más, lo toma como **reposición** (camión) y no lo cuenta como viajes;
- si al mismo tiempo subió la cantidad de bicicletas fuera de servicio, descuenta esas bajas (una bicicleta que se marca como averiada deja de estar disponible sin que haya viaje), y al revés al repararse.

Limitaciones: si en el mismo intervalo sale y entra una bicicleta en la misma estación, el cambio neto es cero y no se ve (**las retiradas están subestimadas**);
solo se observan 4 de cada 15 minutos (las corridas programadas de GitHub pueden además demorarse o saltearse), por eso el análisis usa **tasas por minuto observado**
y las proyecta a la hora o al día; y las retiradas por tipo de bicicleta son estimaciones, no conteos. No son los viajes oficiales del sistema.

## Archivos (carpeta `datos/`)

| Archivo | Qué trae |
|---|---|
| `estaciones.csv` | catálogo: id, nombre, ubicación, puertos y si es «estación con carga» (campo `is_charging_station` del feed) |
| `fotos.csv` | una fila por corrida: bicicletas disponibles, eléctricas, fuera de servicio, estaciones vacías y llenas |
| `hora/AAAA-MM.csv` | por fecha y hora de Buenos Aires (UTC-3, la misma que en Río): minutos observados, retiradas y devoluciones (mecánicas `_m` y eléctricas `_e`), reposiciones, y bicicleta-minutos disponibles |
| `estacion_dia/AAAA-MM-DD.csv` | por estación y día: minutos observados, retiradas y devoluciones, reposiciones y bicicleta-minutos |

Las retiradas por hora se proyectan como `retiradas / minutos observados × 60`. Las **retiradas por bicicleta disponible** salen de dividir las retiradas
por las bicicleta-minutos (×60): sirven para comparar el uso de una eléctrica contra una mecánica.

## Uso local

```
python recolector.py                       # una ráfaga (5 consultas, 1 por minuto)
SONDEOS=3 PAUSA_SEG=20 python recolector.py # prueba rápida
```

Solo usa la biblioteca estándar de Python 3. La corrida programada está en `.github/workflows/recolector.yml` (también se puede lanzar a mano desde la pestaña *Actions*).
Si el repositorio queda sin actividad, GitHub puede desactivar las corridas programadas: se reactivan desde esa misma pestaña.
