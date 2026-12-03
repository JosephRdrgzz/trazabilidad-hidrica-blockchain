"""Punto de entrada:  python -m agua <comando>

  llaves crear NOMBRE --rol ROL   crea un keystore cifrado y publica su llave pública
  genesis                         arma config/genesis.json con las llaves públicas
  preparar-demo                   crea TODO para probar 3 nodos en una sola computadora
  preparar-red                    crea TODO para 3 computadoras y deja un paquete por persona
  instalar-paquete ARCHIVO.zip    instala en esta computadora el paquete que te mandaron
  ips joseph=IP vazquez=IP pinto=IP   cambia las IP de la red (misma línea en las tres)
  nodo --nombre N                 arranca un nodo (consola + página web)
  simulador --nodo N              simulador de válvula y sensores (por teclado)
  panel --nodo N                  lo mismo con botones, más Autoridad y Auditor
  shamir repartir|verificar|recuperar   técnica adicional
  verificar-reporte ARCHIVO       verifica un reporte sin tener la cadena

Todos aceptan --dir CARPETA (por omisión, la carpeta actual).
"""

import argparse
import json
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

from . import consola, llaves, minado, panel, reporte, shamir, simulador, web
from .config import (ROLES, cargar_contexto, cargar_json, cargar_red, crear_contexto,
                     es_concesion, guardar_json)
from .cripto import generar_llave
from .nodo import Nodo
from .red import Cliente

NODOS_DEMO = ("joseph", "vazquez", "pinto")
CONCESION_DEMO = "CONC-001"


def _crear_llave(base, nombre, rol, concesion, contrasena):
    ruta = llaves.ruta_keystore(base, nombre)
    if ruta.exists():
        raise ValueError(f"Ya existe {ruta}; no se sobrescribe una llave")
    publica = llaves.guardar_keystore(ruta, generar_llave(), contrasena, nombre, rol)
    ficha = {"nombre": nombre, "rol": rol, "publica": publica}
    if rol.startswith("sensor_"):
        ficha["concesion"] = concesion
    guardar_json(Path(base) / "config" / "publicas" / f"{nombre}.json", ficha)
    return ficha


def _elegir_bits(bits, segundos):
    """Si no se dio --bits, se calibra con la velocidad de esta computadora."""
    if bits is not None:
        return bits
    velocidad = minado.medir_hashes_por_segundo()
    elegidos = minado.bits_recomendados(velocidad, 3, segundos)
    print(f"Dificultad calibrada: esta computadora hace ~{velocidad:,.0f} intentos/s; con 3 nodos "
          f"y {elegidos} bits se espera un bloque cada ~{2 ** elegidos / (velocidad * 3):.0f} s.")
    return elegidos


HEARTBEAT_REAL = 30     # segundos sin latido que la cadena tolera
HEARTBEAT_DEMO = 10     # en la demostración, para no esperar: se detecta en ~15 s


def _armar_genesis(base, bits, forzar=False, demo=False):
    ruta = Path(base) / "config" / "genesis.json"
    if ruta.exists() and not forzar:
        raise ValueError(f"Ya existe {ruta}. Cambiarlo crea OTRA cadena; usa --forzar si es lo que quieres.")
    fichas = [cargar_json(p) for p in sorted((Path(base) / "config" / "publicas").glob("*.json"))]
    if not fichas:
        raise ValueError("No hay llaves públicas en config/publicas/")
    genesis = {"red": "agua-v1", "creado": int(time.time()), "bits_dificultad": bits,
               "intervalo_heartbeat": HEARTBEAT_DEMO if demo else HEARTBEAT_REAL,
               "max_tx_bloque": 50,
               "vigencia_tx": 3600, "autorizados": fichas}
    if demo:
        genesis["red"] = "agua-demo"
        genesis["modo_demo"] = True       # permite el botón «Reiniciar cadena»
    crear_contexto(genesis)             # valida antes de escribir
    guardar_json(ruta, genesis)
    return genesis


def cmd_llaves(a):
    if a.rol.startswith("sensor_") and not es_concesion(a.concesion):
        raise ValueError("Los sensores necesitan --concesion con mayúsculas, dígitos y guiones "
                         "(p. ej. CONC-001)")
    contrasena = llaves.pedir_contrasena(f"Contraseña nueva para «{a.nombre}»: ", confirmar=True)
    ficha = _crear_llave(a.dir, a.nombre, a.rol, a.concesion, contrasena)
    print(f"Keystore cifrado: {llaves.ruta_keystore(a.dir, a.nombre)}  (NO se sube al repositorio)")
    print(f"Llave pública:    config/publicas/{a.nombre}.json  (ésta SÍ se comparte)")
    print(f"  {ficha['publica']}")


def cmd_genesis(a):
    genesis = _armar_genesis(a.dir, _elegir_bits(a.bits, a.segundos), a.forzar, a.demo)
    print(f"Génesis creado con {len(genesis['autorizados'])} llaves autorizadas.")
    print(f"Identificador de la red: {crear_contexto(genesis)['id_red']}")
    print("Los tres nodos deben tener exactamente este archivo.")


def cmd_preparar_demo(a):
    base = Path(a.dir)
    if (base / "config" / "genesis.json").exists():
        raise ValueError(f"{base} ya está preparada. Bórrala para empezar de cero.")
    contrasena = llaves.pedir_contrasena("Contraseña para las llaves de la demo: ", confirmar=True)
    for nombre in NODOS_DEMO:
        _crear_llave(base, f"nodo-{nombre}", "nodo", None, contrasena)
    _crear_llave(base, "autoridad", "autoridad", None, contrasena)
    _crear_llave(base, "auditor", "auditor", None, contrasena)
    for rol in simulador.SENSORES:
        _crear_llave(base, rol.replace("_", "-"), rol, CONCESION_DEMO, contrasena)
    _armar_genesis(base, _elegir_bits(a.bits, a.segundos), demo=True)
    guardar_json(base / "config" / "red.json", {"nodos": {
        nombre: {"host": "127.0.0.1", "puerto": 6001 + i} for i, nombre in enumerate(NODOS_DEMO)}})
    print(f"Demo local lista en «{base}»: 9 keystores cifrados, génesis y red (puertos 6001–6003).")
    print("Si usaste scripts/demo_local, las 4 ventanas se abren solas: escribe en cada una")
    print("esta misma contraseña. Para abrirlas a mano, una orden por terminal:")
    for nombre in NODOS_DEMO:
        print(f"  sh scripts/arrancar_nodo.sh {nombre} --dir {base}      (Windows: scripts\\arrancar_nodo.bat ...)")
    print(f"  sh scripts/arrancar_panel.sh vazquez --dir {base}")
    print("Explorador: http://127.0.0.1:7001 (7002, 7003)   Panel: http://127.0.0.1:8002")


# ---------------------------------------------------------------- red de tres computadoras
# Una sola persona ejecuta «preparar-red»: se crean las 9 llaves, el génesis y
# el archivo de red, y queda un .zip por integrante con SÓLO lo suyo. Cada
# quien instala su paquete con «instalar-paquete» y arranca su nodo.

LLAVES_DE = {                       # qué llaves guarda cada computadora
    "joseph": ("nodo-joseph", "autoridad"),
    "vazquez": ("nodo-vazquez", "sensor-valvula", "sensor-caudal", "sensor-sabotaje",
                "sensor-energia"),
    "pinto": ("nodo-pinto", "auditor"),
}
PAPEL_DE = {"joseph": "CONAGUA (Autoridad)", "vazquez": "Coca-Cola (Empresa y sensores)",
            "pinto": "Auditor Ambiental"}
PUERTO_RED = 6001
_ANFITRION = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\Z")
_EN_PAQUETE = re.compile(r"(config/(genesis|red)\.json|llaves/[a-z-]{1,40}\.keystore\.json|"
                         r"LEEME\.txt|paquete\.json)\Z")


def _leer_ips(textos, pedir_las_que_falten):
    """Convierte «joseph=10.0.0.5» (o «joseph=10.0.0.5:6001») en {nombre: (host, puerto)}."""
    red = {}
    for texto in textos:
        for trozo in texto.replace(",", " ").split():
            nombre, _, valor = trozo.partition("=")
            host, _, puerto = valor.partition(":")
            if nombre not in LLAVES_DE:
                raise ValueError(f"Nodo desconocido «{nombre}»; son: {', '.join(LLAVES_DE)}")
            if not _ANFITRION.match(host):
                raise ValueError(f"La IP de {nombre} no es válida: «{valor}»")
            if puerto and not (puerto.isdigit() and 1 <= int(puerto) <= 64535):
                raise ValueError(f"Puerto inválido para {nombre}: «{puerto}»")
            red[nombre] = (host, int(puerto) if puerto else PUERTO_RED)
    for nombre in LLAVES_DE:
        if nombre not in red:
            if not pedir_las_que_falten:
                raise ValueError(f"Falta la IP de {nombre}. Ejemplo: joseph=10.0.0.5 "
                                 "vazquez=10.0.0.6 pinto=10.0.0.7")
            host = input(f"IP de la computadora de {nombre} ({PAPEL_DE[nombre]}): ").strip()
            if not _ANFITRION.match(host):
                raise ValueError(f"La IP de {nombre} no es válida: «{host}»")
            red[nombre] = (host, PUERTO_RED)
    return red


def _red_a_json(red):
    return {"nodos": {n: {"host": red[n][0], "puerto": red[n][1]} for n in LLAVES_DE}}


def _leeme(nombre, red):
    puerto = red[nombre][1]
    return f"""PAQUETE DE {nombre.upper()} · {PAPEL_DE[nombre]}

Trae: el génesis y la red (iguales para los tres) y SÓLO tus llaves, cifradas.
La contraseña te la pasa quien armó la red. No reenvíes este archivo a nadie más.

1) Guarda este .zip dentro de tu carpeta agua-blockchain e instálalo:

   Windows:   .venv\\Scripts\\python -m agua instalar-paquete paquete-{nombre}.zip
   macOS:     .venv/bin/python -m agua instalar-paquete paquete-{nombre}.zip

2) Sólo en Windows, una vez, en PowerShell como administrador:

   netsh advfirewall firewall add rule name="Agua blockchain" dir=in action=allow protocol=TCP localport={puerto}

3) Arranca tu nodo (pide la contraseña):

   Windows:   scripts\\arrancar_nodo.bat {nombre}
   macOS:     sh scripts/arrancar_nodo.sh {nombre}

4) En OTRA ventana, tu panel:

   Windows:   scripts\\arrancar_panel.bat {nombre}
   macOS:     sh scripts/arrancar_panel.sh {nombre}

5) Abre en el navegador:  tablero http://127.0.0.1:{puerto + 2000}   explorador http://127.0.0.1:{puerto + 1000}

Si cambian de red (otras IP), los tres ejecutan la MISMA línea, con las IP nuevas:

   Windows:   .venv\\Scripts\\python -m agua ips joseph=IP vazquez=IP pinto=IP
   macOS:     .venv/bin/python -m agua ips joseph=IP vazquez=IP pinto=IP
"""


def cmd_preparar_red(a):
    salida = Path(a.salida) if a.salida else Path(a.dir) / "paquetes"
    red = _leer_ips(a.ips, pedir_las_que_falten=True)
    contrasena = llaves.pedir_contrasena("Contraseña para las llaves (la misma para los tres): ",
                                         confirmar=True)
    armado = salida / "_armado"
    if armado.exists():
        shutil.rmtree(armado)
    try:
        for nombre in LLAVES_DE:
            _crear_llave(armado, f"nodo-{nombre}", "nodo", None, contrasena)
        _crear_llave(armado, "autoridad", "autoridad", None, contrasena)
        _crear_llave(armado, "auditor", "auditor", None, contrasena)
        for rol in simulador.SENSORES:
            _crear_llave(armado, rol.replace("_", "-"), rol, CONCESION_DEMO, contrasena)
        genesis = _armar_genesis(armado, a.bits, demo=not a.real)
        guardar_json(armado / "config" / "red.json", _red_a_json(red))
        creados = []
        for nombre, sus_llaves in LLAVES_DE.items():
            destino = salida / f"paquete-{nombre}.zip"
            with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as paquete:
                paquete.write(armado / "config" / "genesis.json", "config/genesis.json")
                paquete.write(armado / "config" / "red.json", "config/red.json")
                for llave in sus_llaves:
                    paquete.write(llaves.ruta_keystore(armado, llave),
                                  f"llaves/{llave}.keystore.json")
                paquete.writestr("paquete.json", json.dumps({"nodo": nombre}))
                paquete.writestr("LEEME.txt", _leeme(nombre, red))
            creados.append(destino)
    finally:
        shutil.rmtree(armado, ignore_errors=True)       # aquí estaban las 9 llaves juntas
    identificador = crear_contexto(genesis)["id_red"]
    print(f"\nRed lista ({'demostración: permite reiniciar la cadena' if not a.real else 'real'}, "
          f"{a.bits} bits). Identificador: {identificador[:12]}…")
    for nombre, destino in zip(LLAVES_DE, creados):
        print(f"  {destino}   ->  mándaselo a {nombre} ({PAPEL_DE[nombre]}, {red[nombre][0]})")
    print("\nMándales también la contraseña. Cada quien, dentro de su carpeta agua-blockchain:")
    print("  python -m agua instalar-paquete paquete-SU_NOMBRE.zip     (los pasos vienen en su LEEME.txt)")
    print("Tú instala el tuyo igual. Después de repartirlos, borra la carpeta de paquetes.")


def cmd_instalar_paquete(a):
    base, archivo = Path(a.dir), Path(a.archivo)
    if not archivo.is_file():
        raise ValueError(f"No encuentro «{archivo}». Guárdalo en esta carpeta o da la ruta completa.")
    try:
        with zipfile.ZipFile(archivo) as paquete:
            nombres = paquete.namelist()
            # Sólo se aceptan los archivos esperados (nada de rutas raras dentro del zip).
            if not nombres or any(not _EN_PAQUETE.match(n) for n in nombres):
                raise ValueError("Ese .zip no es un paquete de esta red")
            nodo = json.loads(paquete.read("paquete.json")).get("nodo")
            if nodo not in LLAVES_DE:
                raise ValueError("El paquete no dice de qué nodo es")
            contenido = {n: paquete.read(n) for n in nombres if n not in ("paquete.json", "LEEME.txt")}
            leeme = paquete.read("LEEME.txt").decode("utf-8")
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("Ese archivo no es un paquete válido") from None
    crear_contexto(json.loads(contenido["config/genesis.json"]))      # valida antes de tocar nada
    # Lo que hubiera de antes (llaves, cadena, génesis, red) se aparta, no se borra.
    anterior = base / f"respaldo-anterior-{time.strftime('%Y%m%d-%H%M%S')}"
    for viejo in (base / "llaves", base / "datos", base / "config" / "genesis.json",
                  base / "config" / "red.json"):
        if viejo.exists():
            anterior.mkdir(parents=True, exist_ok=True)
            shutil.move(str(viejo), str(anterior / viejo.name))
    for nombre, datos in contenido.items():
        destino = base / nombre
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(datos)
    (base / f"LEEME-{nodo}.txt").write_text(leeme, encoding="utf-8")
    print(f"Paquete de «{nodo}» ({PAPEL_DE[nodo]}) instalado: {len(contenido) - 2} llaves, génesis y red.")
    if anterior.exists():
        print(f"Lo que había antes se guardó en {anterior.name}/")
    windows = sys.platform.startswith("win")
    print("\nAhora, en dos ventanas:")
    print(f"  {'scripts' + chr(92) + 'arrancar_nodo.bat' if windows else 'sh scripts/arrancar_nodo.sh'} {nodo}")
    print(f"  {'scripts' + chr(92) + 'arrancar_panel.bat' if windows else 'sh scripts/arrancar_panel.sh'} {nodo}")
    puerto = cargar_red(base)[nodo][1]
    print(f"Tablero: http://127.0.0.1:{puerto + 2000}   Explorador: http://127.0.0.1:{puerto + 1000}")
    if windows:
        print("Sólo la primera vez, en PowerShell como administrador (viene en el LEEME):")
        print(f'  netsh advfirewall firewall add rule name="Agua blockchain" dir=in action=allow '
              f"protocol=TCP localport={puerto}")


def cmd_ips(a):
    """Reescribe config/red.json. Los tres ejecutan la misma línea."""
    red = _leer_ips(a.ips, pedir_las_que_falten=False)
    guardar_json(Path(a.dir) / "config" / "red.json", _red_a_json(red))
    print("Red actualizada:")
    for nombre in LLAVES_DE:
        print(f"  {nombre:<8} {red[nombre][0]}:{red[nombre][1]}")
    print("Reinicia el nodo y el panel para que tomen las IP nuevas.")


def cmd_nodo(a):
    contexto = cargar_contexto(a.dir)
    red = cargar_red(a.dir)
    if a.nombre not in red:
        raise ValueError(f"«{a.nombre}» no está en config/red.json ({', '.join(red)})")
    contrasena = llaves.pedir_contrasena(f"Contraseña del keystore «nodo-{a.nombre}»: ")
    sk = llaves.abrir_keystore(llaves.ruta_keystore(a.dir, f"nodo-{a.nombre}"), contrasena)
    nodo = Nodo(a.dir, a.nombre, sk, contexto, red)
    nodo.iniciar()
    puerto = red[a.nombre][1]
    print(f"Nodo «{a.nombre}» escuchando en el puerto {puerto} (red {contexto['id_red'][:12]}…)")
    if not a.sin_web:
        try:
            web.iniciar(nodo, puerto + 1000)
            print(f"Explorador de bloques: http://127.0.0.1:{puerto + 1000}")
        except (OSError, OverflowError) as error:
            print(f"No se pudo abrir el explorador de bloques: {error}")
    try:
        if a.sin_consola:
            while True:
                time.sleep(3600)
        else:
            consola.ciclo(nodo, a.dir)
    except KeyboardInterrupt:
        pass
    finally:
        nodo.detener()
        print("Nodo detenido.")


def cmd_simulador(a):
    contexto = cargar_contexto(a.dir)
    red = cargar_red(a.dir)
    if a.nodo not in red:
        raise ValueError(f"«{a.nodo}» no está en config/red.json")
    if not es_concesion(a.concesion):
        raise ValueError("Identificador de concesión inválido (p. ej. CONC-001)")
    contrasena = llaves.pedir_contrasena("Contraseña de los keystores de los sensores: ")
    llaves_sensores = {
        rol: llaves.abrir_keystore(llaves.ruta_keystore(a.dir, rol.replace("_", "-")), contrasena)
        for rol in simulador.SENSORES}
    try:
        cliente = Cliente("127.0.0.1", red[a.nodo][1], contexto["id_red"], "simulador")
    except OSError as error:
        raise ValueError(f"No se pudo conectar con el nodo local «{a.nodo}»: {error}. "
                         "¿Está encendido en esta computadora?") from None
    sim = simulador.Simulador(contexto, cliente, llaves_sensores, a.concesion, a.semilla,
                              segundos_por_tick=a.tick)
    print(f"Simulador conectado al nodo «{a.nodo}». Concesión {a.concesion}, semilla {a.semilla}.")
    try:
        if a.escenario:
            sim.escenario(a.escenario)
        else:
            simulador.consola(sim)
    except ConnectionError as error:
        raise ValueError(f"Se perdió la conexión con el nodo: {error}") from None
    finally:
        cliente.cerrar()


def cmd_panel(a):
    contexto = cargar_contexto(a.dir)
    red = cargar_red(a.dir)
    if a.nodo not in red:
        raise ValueError(f"«{a.nodo}» no está en config/red.json")
    contrasena = llaves.pedir_contrasena("Contraseña de los keystores de esta computadora: ")

    def abrir_si_existe(nombre):
        ruta = llaves.ruta_keystore(a.dir, nombre)
        return llaves.abrir_keystore(ruta, contrasena) if ruta.exists() else None

    sensores = {rol: abrir_si_existe(rol.replace("_", "-")) for rol in simulador.SENSORES}
    if any(sk is None for sk in sensores.values()):
        sensores = None                 # faltan llaves de sensor: sin esos mandos
    sk_autoridad, sk_auditor = abrir_si_existe("autoridad"), abrir_si_existe("auditor")
    if not sensores and sk_autoridad is None and sk_auditor is None:
        raise ValueError("En esta computadora no hay llaves de sensores, Autoridad ni Auditor")
    puerto = a.puerto or red[a.nodo][1] + 2000
    try:
        tablero = panel.crear(contexto, "127.0.0.1", red[a.nodo][1], a.concesion, sensores,
                              sk_autoridad, sk_auditor, a.semilla, a.tick)
        panel.iniciar(tablero, puerto)
    except (OSError, OverflowError) as error:
        raise ValueError(f"No se pudo iniciar el panel (¿está encendido el nodo «{a.nodo}» "
                         f"en esta computadora?): {error}") from None
    mandos = [texto for texto, hay in (("sensores", sensores), ("Autoridad", sk_autoridad),
                                       ("Auditor", sk_auditor)) if hay]
    print(f"Panel de control: http://127.0.0.1:{puerto}   (mandos: {', '.join(mandos)})")
    print("Deja esta ventana abierta. Ctrl+C para cerrar el panel.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print()


def _ficha_de_llave(a, publica):
    """La parte debe ser de una llave que conste en el génesis de esta red."""
    ficha = cargar_contexto(a.dir)["autorizados"].get(publica)
    if ficha is None:
        raise ValueError("Esa parte es de una llave que NO está en el génesis de esta red")
    return ficha


def cmd_shamir(a):
    def clave_de_parte(texto, confirmar=False):
        # Cada custodio teclea la suya: aquí no vale la variable de entorno.
        return llaves.pedir_contrasena(texto, confirmar=confirmar, permitir_entorno=False)

    if a.accion == "repartir":
        contrasena = llaves.pedir_contrasena(f"Contraseña del keystore «{a.llave}»: ")
        sk = llaves.abrir_keystore(llaves.ruta_keystore(a.dir, a.llave), contrasena)
        claves = [clave_de_parte(f"Contraseña del custodio de la parte {i} de {a.n}: ", True)
                  for i in range(1, a.n + 1)]
        rutas = shamir.repartir_llave(a.dir, a.llave, sk, claves, a.k)
        print(f"Llave «{a.llave}» repartida: {a.k} de {a.n} partes la reconstruyen.")
        for ruta in rutas:
            print(f"  {ruta}")
        print("Entrega cada archivo a un custodio distinto y bórralo de esta computadora.")
        print(f"El keystore original ({llaves.ruta_keystore(a.dir, a.llave).name}) sigue aquí "
              "para operar; las partes son el respaldo si se pierde.")
    elif a.accion == "verificar":
        if not a.partes:
            raise ValueError("Indica al menos un archivo de parte")
        for archivo in a.partes:
            parte = shamir.abrir_parte(archivo, clave_de_parte(f"Contraseña de {archivo}: "))
            ficha = _ficha_de_llave(a, parte["publica"])
            print(f"  {archivo}: parte {parte['x']} de {parte['n']} VÁLIDA (Feldman) para la "
                  f"llave «{ficha['nombre']}» del génesis ({parte['publica'][:16]}…)")
    elif a.accion == "recuperar":
        ruta = llaves.ruta_keystore(a.dir, a.llave)
        if ruta.exists():
            raise ValueError(f"Ya existe {ruta}; muévelo antes de recuperar")
        if not a.partes:
            raise ValueError("Indica los archivos de las partes")
        abiertas = [shamir.abrir_parte(p, clave_de_parte(f"Contraseña de {p}: "))
                    for p in a.partes]
        sk = shamir.recuperar_llave(abiertas)
        ficha = _ficha_de_llave(a, abiertas[0]["publica"])
        nueva = clave_de_parte("Contraseña NUEVA para el keystore recuperado: ", True)
        publica = llaves.guardar_keystore(ruta, sk, nueva, a.llave, ficha["rol"])
        print(f"Llave reconstruida con {len(abiertas)} partes; coincide con la pública de "
              f"«{ficha['nombre']}» en el génesis ({publica[:16]}…)")
        print(f"Keystore nuevo: {ruta}")


def cmd_verificar_reporte(a):
    contexto = cargar_contexto(a.dir)
    problemas = reporte.verificar(cargar_json(a.archivo), contexto)
    consola.imprimir_problemas(problemas, consola.REPORTE_BIEN)
    if not problemas:
        print("  Nota: sin un nodo a la mano no se puede saber si el emisor omitió eventos.")
    if problemas:
        sys.exit(1)


def main(argumentos=None):
    comun = argparse.ArgumentParser(add_help=False)
    comun.add_argument("--dir", default=".", help="carpeta con config/, llaves/ y datos/")
    p = argparse.ArgumentParser(prog="python -m agua", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="comando", required=True)

    s = sub.add_parser("llaves", parents=[comun], help="crear un keystore")
    s.add_argument("accion", choices=["crear"])
    s.add_argument("nombre")
    s.add_argument("--rol", required=True, choices=ROLES)
    s.add_argument("--concesion")
    s.set_defaults(funcion=cmd_llaves)

    s = sub.add_parser("genesis", parents=[comun], help="armar el génesis")
    s.add_argument("--bits", type=int,
                   help="dificultad del PoW en bits; si se omite se calibra con esta computadora")
    s.add_argument("--segundos", type=float, default=4, help="segundos por bloque que se buscan")
    s.add_argument("--demo", action="store_true",
                   help="red de demostración: permite «reiniciar cadena» (no usar en la entrega real)")
    s.add_argument("--forzar", action="store_true")
    s.set_defaults(funcion=cmd_genesis)

    s = sub.add_parser("preparar-demo", help="demo de 3 nodos en una computadora")
    s.add_argument("--dir", default="demo_local")
    s.add_argument("--bits", type=int, help="si se omite se calibra con esta computadora")
    s.add_argument("--segundos", type=float, default=4)
    s.set_defaults(funcion=cmd_preparar_demo)

    s = sub.add_parser("preparar-red", parents=[comun],
                       help="red de 3 computadoras: llaves, génesis y un paquete por persona")
    s.add_argument("ips", nargs="*", help="joseph=IP vazquez=IP pinto=IP (si faltan, las pregunta)")
    s.add_argument("--bits", type=int, default=22,
                   help="dificultad del PoW (22 va bien con laptops; más alto = bloques más lentos)")
    s.add_argument("--real", action="store_true",
                   help="red de entrega: SIN el botón de reiniciar cadena")
    s.add_argument("--salida", help="carpeta donde dejar los paquetes (por omisión, paquetes/)")
    s.set_defaults(funcion=cmd_preparar_red)

    s = sub.add_parser("instalar-paquete", parents=[comun], help="instalar el paquete recibido")
    s.add_argument("archivo")
    s.set_defaults(funcion=cmd_instalar_paquete)

    s = sub.add_parser("ips", parents=[comun], help="cambiar las IP de la red")
    s.add_argument("ips", nargs="+", help="joseph=IP vazquez=IP pinto=IP")
    s.set_defaults(funcion=cmd_ips)

    s = sub.add_parser("nodo", parents=[comun], help="arrancar un nodo")
    s.add_argument("--nombre", required=True)
    s.add_argument("--sin-consola", action="store_true")
    s.add_argument("--sin-web", action="store_true")
    s.set_defaults(funcion=cmd_nodo)

    s = sub.add_parser("simulador", parents=[comun], help="válvula y sensores")
    s.add_argument("--nodo", required=True, help="nombre del nodo LOCAL al que se conecta")
    s.add_argument("--concesion", default=CONCESION_DEMO)
    s.add_argument("--escenario", choices=simulador.ESCENARIOS)
    s.add_argument("--semilla", type=int, default=2026)
    s.add_argument("--tick", type=float, default=2.0, help="segundos reales por paso")
    s.set_defaults(funcion=cmd_simulador)

    s = sub.add_parser("panel", parents=[comun], help="panel web con botones")
    s.add_argument("--nodo", required=True, help="nombre del nodo LOCAL al que se conecta")
    s.add_argument("--concesion", default=CONCESION_DEMO)
    s.add_argument("--puerto", type=int, help="puerto del panel (por omisión, el del nodo + 2000)")
    s.add_argument("--semilla", type=int, default=2026)
    s.add_argument("--tick", type=float, default=2.0, help="segundos reales por paso")
    s.set_defaults(funcion=cmd_panel)

    s = sub.add_parser("shamir", parents=[comun], help="repartir o recuperar una llave")
    s.add_argument("accion", choices=["repartir", "verificar", "recuperar"])
    s.add_argument("partes", nargs="*", help="archivos de partes")
    s.add_argument("--llave", default="autoridad")
    s.add_argument("--k", type=int, default=2)
    s.add_argument("--n", type=int, default=3)
    s.set_defaults(funcion=cmd_shamir)

    s = sub.add_parser("verificar-reporte", parents=[comun], help="verificar un reporte")
    s.add_argument("archivo")
    s.set_defaults(funcion=cmd_verificar_reporte)

    for salida in (sys.stdout, sys.stderr):
        try:        # consolas de Windows sin UTF-8: sustituir, no fallar
            salida.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    a = p.parse_args(argumentos)
    try:
        a.funcion(a)
    except (ValueError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
