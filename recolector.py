"""
Recolector del Bike Rio (Bike Itaú Río de Janeiro, Tembici) a partir de su feed público GBFS v3.0.

Cada corrida hace una ráfaga de SONDEOS consultas del estado de las estaciones, separadas por PAUSA_SEG segundos, y estima cuántas bicicletas
se retiraron y se devolvieron en cada intervalo comparando una consulta con la anterior (solo dentro de la misma ráfaga). Los resultados se
suman a los archivos de ./datos (ver README.md). No se consulta nada más que el feed abierto, que no trae datos de usuarios ni viajes.

Variables de entorno (todas opcionales):
  SONDEOS=5               consultas por corrida
  PAUSA_SEG=60            segundos entre consultas
  UMBRAL_REPOSICION=6     cambio de bicicletas en una estación, en un intervalo, a partir del cual se lo toma como reposición (camión), no como viajes
  DATOS_DIR=./datos       carpeta de salida
"""

import csv
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = 'https://riodejaneiro.publicbikesystem.net/customer/gbfs/v3.0/'
SONDEOS = int(os.environ.get('SONDEOS', '5'))
PAUSA_SEG = int(os.environ.get('PAUSA_SEG', '60'))
UMBRAL_REPOSICION = int(os.environ.get('UMBRAL_REPOSICION', '6'))
DATOS = os.environ.get('DATOS_DIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'datos'))
UTC_RIO = timedelta(hours=-3)   # UTC-3: la misma hora que Buenos Aires (Río no tiene horario de verano desde 2019)
MAX_INTERVALO_MIN = 5.0         # si entre dos consultas pasó más que esto (la red falló), el intervalo no se usa
STALE_MIN = 120


def bajar(nombre, intentos=3):
    ultimo = None
    for i in range(intentos):
        try:
            req = urllib.request.Request(BASE_URL + nombre, headers={'User-Agent': 'bike-rio-gbfs/1.0 (recoleccion de datos abiertos)'})
            with urllib.request.urlopen(req, timeout=30) as f:
                return json.load(f)
        except Exception as e:   # noqa: BLE001 - se reintenta y se informa al final
            ultimo = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(f'no se pudo bajar {nombre}: {ultimo}')


def iso(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


def texto(lista, idioma='pt'):
    for t in lista or []:
        if t.get('language') == idioma:
            return t.get('text', '')
    return (lista or [{}])[0].get('text', '')


def leer_csv(ruta):
    if not os.path.exists(ruta):
        return []
    with open(ruta, encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def escribir_csv(ruta, columnas, filas):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(columnas)
        w.writerows(filas)


def estaciones_info(tipos):
    """Catálogo de estaciones (se refresca cada corrida: es un solo pedido)."""
    info = bajar('station_information')['data']['stations']
    filas = []
    for s in info:
        nombre = texto(s['name'])
        corto = nombre.split(' - ', 1)[1] if ' - ' in nombre else nombre
        filas.append([s['station_id'], corto, round(s['lat'], 5), round(s['lon'], 5), s['capacity'], int(bool(s.get('is_charging_station')))])
    escribir_csv(os.path.join(DATOS, 'estaciones.csv'), ['id', 'nombre', 'lat', 'lon', 'puertos', 'con_carga'], filas)
    return {s['station_id']: s for s in info}


def sondear(tipos):
    """Una consulta: devuelve (hora del feed, {id: (mecanicas, electricas, fuera de servicio, puertos libres, ultimo reporte)})."""
    j = bajar('station_status')
    t = iso(j['last_updated'])
    est = {}
    for s in j['data']['stations']:
        e = sum(v['count'] for v in s.get('vehicle_types_available', []) if tipos.get(v['vehicle_type_id']) == 'electric_assist')
        total = s['num_vehicles_available']
        est[s['station_id']] = (total - e, e, s['num_vehicles_disabled'], s['num_docks_available'], s.get('last_reported'))
    return t, est


def main():
    tipos = {v['vehicle_type_id']: v['propulsion_type'] for v in bajar('vehicle_types')['data']['vehicle_types']}
    estaciones_info(tipos)

    sondeos = []
    for i in range(SONDEOS):
        if i:
            time.sleep(PAUSA_SEG)
        try:
            sondeos.append(sondear(tipos))
        except RuntimeError as e:
            print('AVISO:', e)
    if not sondeos:
        sys.exit('No se pudo consultar el feed en ningún intento.')

    # ── foto del sistema (primera consulta de la ráfaga) ──
    t0, est0 = sondeos[0]
    local0 = t0 + UTC_RIO
    r = dict(bicis=0, electricas=0, fuera=0, vacias=0, llenas=0, con_electrica=0, sin_informar=0)
    for m, e, d, libres, lr in est0.values():
        r['bicis'] += m + e
        r['electricas'] += e
        r['fuera'] += d
        r['vacias'] += (m + e) == 0
        r['llenas'] += libres == 0
        r['con_electrica'] += e > 0
    fotos = os.path.join(DATOS, 'fotos.csv')
    nuevo = not os.path.exists(fotos)
    os.makedirs(DATOS, exist_ok=True)
    with open(fotos, 'a', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        if nuevo:
            w.writerow(['fecha_utc', 'fecha_local', 'estaciones', 'bicis', 'electricas', 'fuera_servicio', 'vacias', 'llenas', 'con_electrica'])
        w.writerow([t0.strftime('%Y-%m-%dT%H:%M:%SZ'), local0.strftime('%Y-%m-%d %H:%M'), len(est0), r['bicis'], r['electricas'], r['fuera'],
                    r['vacias'], r['llenas'], r['con_electrica']])

    # ── movimientos entre consultas consecutivas ──
    por_hora, por_est = {}, {}   # (fecha, hora) -> sumas;  (fecha, id) -> sumas
    HC = ['minutos', 'ret_m', 'ret_e', 'dev_m', 'dev_e', 'repo_eventos', 'repo_bicis', 'bici_min_m', 'bici_min_e']
    EC = ['minutos', 'ret_m', 'ret_e', 'dev_m', 'dev_e', 'repo_eventos', 'bici_min']
    usados = 0
    for (ta, ea), (tb, eb) in zip(sondeos, sondeos[1:]):
        dt = (tb - ta).total_seconds() / 60
        if dt <= 0 or dt > MAX_INTERVALO_MIN:
            continue   # el feed no se refrescó entre las dos consultas, o pasó demasiado tiempo
        usados += 1
        local = tb + UTC_RIO
        kh = (local.strftime('%Y-%m-%d'), local.hour)
        h = por_hora.setdefault(kh, dict.fromkeys(HC, 0.0))
        h['minutos'] += dt
        for sid, (mb, eb_, db, _, _) in eb.items():
            if sid not in ea:
                continue
            ma, ea_, da, _, _ = ea[sid]
            dM, dE, dD = mb - ma, eb_ - ea_, db - da
            k = (kh[0], sid)
            x = por_est.setdefault(k, dict.fromkeys(EC, 0.0))
            x['minutos'] += dt
            bici_m, bici_e = (ma + mb) / 2, (ea_ + eb_) / 2
            h['bici_min_m'] += bici_m * dt
            h['bici_min_e'] += bici_e * dt
            x['bici_min'] += (bici_m + bici_e) * dt
            if max(abs(dM), abs(dE), abs(dM + dE)) >= UMBRAL_REPOSICION:   # movimiento grande de una vez: reposición, no viajes
                h['repo_eventos'] += 1
                h['repo_bicis'] += abs(dM + dE)
                x['repo_eventos'] += 1
                continue
            ret_m, ret_e, dev_m, dev_e = max(0, -dM), max(0, -dE), max(0, dM), max(0, dE)
            # una bicicleta que pasa a «fuera de servicio» deja de estar disponible sin que haya viaje (y al revés al repararse)
            ret, dev = ret_m + ret_e, dev_m + dev_e
            if dD > 0 and ret > 0:
                f = (ret - min(dD, ret)) / ret
                ret_m, ret_e = ret_m * f, ret_e * f
            elif dD < 0 and dev > 0:
                f = (dev - min(-dD, dev)) / dev
                dev_m, dev_e = dev_m * f, dev_e * f
            for campo, v in (('ret_m', ret_m), ('ret_e', ret_e), ('dev_m', dev_m), ('dev_e', dev_e)):
                x[campo] += v
                h[campo] += v

    # ── se suman a los archivos (hora por mes, estación por día) ──
    for (mes, filas) in {k[0][:7]: None for k in por_hora}.items():
        ruta = os.path.join(DATOS, 'hora', f'{mes}.csv')
        acum = {(r_['fecha'], int(r_['hora'])): {c: float(r_[c]) for c in HC} for r_ in leer_csv(ruta)}
        for k, v in por_hora.items():
            if k[0][:7] != mes:
                continue
            a = acum.setdefault(k, dict.fromkeys(HC, 0.0))
            for c in HC:
                a[c] += v[c]
        escribir_csv(ruta, ['fecha', 'hora'] + HC, [[k[0], k[1]] + [round(a[c], 2) for c in HC] for k, a in sorted(acum.items())])
    for dia in sorted({k[0] for k in por_est}):
        ruta = os.path.join(DATOS, 'estacion_dia', f'{dia}.csv')
        acum = {r_['id']: {c: float(r_[c]) for c in EC} for r_ in leer_csv(ruta)}
        for (d_, sid), v in por_est.items():
            if d_ != dia:
                continue
            a = acum.setdefault(sid, dict.fromkeys(EC, 0.0))
            for c in EC:
                a[c] += v[c]
        escribir_csv(ruta, ['id'] + EC, [[sid] + [round(a[c], 2) for c in EC] for sid, a in sorted(acum.items(), key=lambda t: int(t[0]) if t[0].isdigit() else 0)])

    ret = sum(v['ret_m'] + v['ret_e'] for v in por_hora.values())
    print(f"Ráfaga de {len(sondeos)} consultas ({usados} intervalos usados): {ret:.1f} retiradas estimadas, "
          f"{sum(v['repo_eventos'] for v in por_hora.values()):.0f} reposiciones detectadas. Foto: {local0:%Y-%m-%d %H:%M} (hora de Buenos Aires).")


if __name__ == '__main__':
    main()
