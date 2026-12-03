"""Pruebas de «preparar-red», «instalar-paquete» e «ips»: la red de tres computadoras.

Recorre el camino completo: una persona arma la red, cada quien instala su
paquete en su carpeta y los tres nodos se conectan y comparten la cadena.
"""

import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from agua import bloques, llaves
from agua.__main__ import LLAVES_DE, main
from agua.config import cargar_contexto, cargar_red
from agua.nodo import Nodo

from .ayudas import esperar, puertos_libres

llaves.ITERACIONES = 100_000
CONTRASENA = "paquetes-de-prueba"


def ejecutar(*argumentos):
    """Corre «python -m agua ...» dentro de la prueba. Devuelve (código, salida)."""
    salida = io.StringIO()
    codigo = 0
    with redirect_stdout(salida), redirect_stderr(salida):
        try:
            main([str(a) for a in argumentos])
        except SystemExit as fin:
            codigo = fin.code or 0
    return codigo, salida.getvalue()


class PruebasPaquetes(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="agua-paquetes-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        os.environ["AGUA_CONTRASENA"] = CONTRASENA
        self.addCleanup(os.environ.pop, "AGUA_CONTRASENA", None)
        self.paquetes = self.base / "paquetes"
        codigo, self.salida = ejecutar(
            "preparar-red", "joseph=10.0.0.5", "vazquez=10.0.0.6", "pinto=10.0.0.7",
            "--bits", "8", "--dir", self.base)
        self.assertEqual(codigo, 0, self.salida)

    def carpeta_de(self, nombre):
        return self.base / f"computadora-{nombre}"

    def instalar(self, nombre):
        codigo, salida = ejecutar("instalar-paquete", self.paquetes / f"paquete-{nombre}.zip",
                                  "--dir", self.carpeta_de(nombre))
        self.assertEqual(codigo, 0, salida)
        return salida

    def test_un_paquete_por_persona_con_solo_sus_llaves(self):
        self.assertFalse((self.paquetes / "_armado").exists())       # no quedan las 9 juntas
        self.assertEqual(sorted(p.name for p in self.paquetes.iterdir()),
                         ["paquete-joseph.zip", "paquete-pinto.zip", "paquete-vazquez.zip"])
        genesis = set()
        for nombre, sus_llaves in LLAVES_DE.items():
            with zipfile.ZipFile(self.paquetes / f"paquete-{nombre}.zip") as paquete:
                dentro = set(paquete.namelist())
                self.assertEqual(dentro, {"config/genesis.json", "config/red.json", "paquete.json",
                                          "LEEME.txt"} | {f"llaves/{k}.keystore.json"
                                                          for k in sus_llaves})
                genesis.add(paquete.read("config/genesis.json"))
                leeme = paquete.read("LEEME.txt").decode("utf-8")
                self.assertIn(f"instalar-paquete paquete-{nombre}.zip", leeme)
                self.assertIn(f"arrancar_nodo.bat {nombre}", leeme)
                self.assertNotIn(CONTRASENA, leeme)
        self.assertEqual(len(genesis), 1)                            # el mismo génesis para los tres
        datos = json.loads(genesis.pop())
        self.assertEqual((len(datos["autorizados"]), datos["bits_dificultad"], datos["modo_demo"]),
                         (9, 8, True))
        for nombre in LLAVES_DE:
            self.assertIn(f"paquete-{nombre}.zip", self.salida)

    def test_instalar_aparta_lo_anterior_y_deja_lo_nuevo(self):
        carpeta = self.carpeta_de("pinto")
        (carpeta / "llaves").mkdir(parents=True)
        (carpeta / "llaves" / "auditor.keystore.json").write_text("vieja", encoding="utf-8")
        (carpeta / "datos" / "pinto").mkdir(parents=True)
        (carpeta / "datos" / "pinto" / "cadena.json").write_text("[]", encoding="utf-8")
        salida = self.instalar("pinto")
        self.assertIn("respaldo-anterior-", salida)
        self.assertEqual(sorted(p.name for p in (carpeta / "llaves").iterdir()),
                         ["auditor.keystore.json", "nodo-pinto.keystore.json"])
        self.assertFalse((carpeta / "datos").exists())               # la cadena vieja no estorba
        respaldo = next(carpeta.glob("respaldo-anterior-*"))
        self.assertEqual((respaldo / "llaves" / "auditor.keystore.json").read_text(encoding="utf-8"),
                         "vieja")
        self.assertEqual(cargar_red(carpeta)["vazquez"], ("10.0.0.6", 6001))
        self.assertTrue((carpeta / "LEEME-pinto.txt").exists())
        llaves.abrir_keystore(llaves.ruta_keystore(carpeta, "auditor"), CONTRASENA)
        with self.assertRaises(ValueError):
            llaves.abrir_keystore(llaves.ruta_keystore(carpeta, "auditor"), "otra-contraseña")

    def test_no_se_instala_un_zip_cualquiera(self):
        malo = self.base / "malo.zip"
        with zipfile.ZipFile(malo, "w") as paquete:
            paquete.writestr("../fuera.txt", "x")
            paquete.writestr("paquete.json", json.dumps({"nodo": "pinto"}))
        codigo, salida = ejecutar("instalar-paquete", malo, "--dir", self.carpeta_de("pinto"))
        self.assertEqual(codigo, 1)
        self.assertIn("no es un paquete", salida)
        self.assertFalse((self.base / "fuera.txt").exists())
        (self.base / "roto.zip").write_text("no soy un zip", encoding="utf-8")
        self.assertEqual(ejecutar("instalar-paquete", self.base / "roto.zip",
                                  "--dir", self.carpeta_de("pinto"))[0], 1)
        self.assertEqual(ejecutar("instalar-paquete", self.base / "no-existe.zip")[0], 1)

    def test_ips_invalidas(self):
        for argumentos in (("ips", "joseph=10.0.0.5"),                       # faltan dos
                           ("ips", "joseph=10.0.0.5", "vazquez=x y", "pinto=1.1.1.1"),
                           ("ips", "maria=10.0.0.5", "vazquez=1.1.1.2", "pinto=1.1.1.1"),
                           ("ips", "joseph=1.1.1.3:99999", "vazquez=1.1.1.2", "pinto=1.1.1.1")):
            codigo, _ = ejecutar(*argumentos, "--dir", self.base)
            self.assertEqual(codigo, 1, argumentos)

    def test_los_tres_instalan_y_la_red_funciona(self):
        puertos = puertos_libres(3)
        nueva_red = [f"{nombre}=127.0.0.1:{puerto}" for nombre, puerto in zip(LLAVES_DE, puertos)]
        nodos = {}
        for nombre in LLAVES_DE:
            self.instalar(nombre)
            # Cambian de red: los tres ejecutan la MISMA línea.
            codigo, salida = ejecutar("ips", *nueva_red, "--dir", self.carpeta_de(nombre))
            self.assertEqual(codigo, 0, salida)
        contextos = {n: cargar_contexto(self.carpeta_de(n)) for n in LLAVES_DE}
        self.assertEqual(len({c["id_red"] for c in contextos.values()}), 1)
        for nombre in LLAVES_DE:
            carpeta = self.carpeta_de(nombre)
            sk = llaves.abrir_keystore(llaves.ruta_keystore(carpeta, f"nodo-{nombre}"), CONTRASENA)
            nodos[nombre] = Nodo(carpeta, nombre, sk, contextos[nombre], cargar_red(carpeta),
                                 avisar=lambda _: None, escuchar_en="127.0.0.1")
            nodos[nombre].iniciar()
            self.addCleanup(nodos[nombre].detener)
        self.assertTrue(esperar(lambda: all(len(n.red.nombres_conectados()) == 2
                                            for n in nodos.values())), "no se conectaron")
        # CONAGUA (en la carpeta de joseph) propone; el Auditor (en la de pinto) cofirma.
        autoridad = llaves.abrir_keystore(
            llaves.ruta_keystore(self.carpeta_de("joseph"), "autoridad"), CONTRASENA)
        auditor = llaves.abrir_keystore(
            llaves.ruta_keystore(self.carpeta_de("pinto"), "auditor"), CONTRASENA)
        propuesta = bloques.crear_tx(contextos["joseph"], "AsignarCuota", "CONC-001",
                                     {"cuota_m3": 10000, "periodo": "2026-12"}, autoridad)
        self.assertTrue(nodos["joseph"].recibir_tx(propuesta)[0])
        ident = bloques.id_tx(propuesta)
        self.assertTrue(esperar(lambda: ident in nodos["pinto"].propuestas))
        self.assertTrue(nodos["pinto"].cofirmar(ident[:12], auditor)[0])
        self.assertTrue(esperar(lambda: all(
            "CONC-001" in n.cadena.estado()["concesiones"] for n in nodos.values())))
        self.assertEqual(len({n.cadena.punta for n in nodos.values()}), 1)
        # Cada computadora sólo tiene sus llaves: en la de vazquez no está la de la Autoridad.
        self.assertFalse(llaves.ruta_keystore(self.carpeta_de("vazquez"), "autoridad").exists())
        self.assertFalse(llaves.ruta_keystore(self.carpeta_de("joseph"), "auditor").exists())


if __name__ == "__main__":
    unittest.main()
