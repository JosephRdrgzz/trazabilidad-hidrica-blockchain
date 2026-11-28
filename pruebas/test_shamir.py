"""Pruebas de la técnica adicional (criterio 1): Shamir 2-de-3 con Feldman."""

import itertools
import tempfile
import unittest
from pathlib import Path

from agua import bloques, cripto, llaves, shamir

from .ayudas import CONCESION, crear_mundo

llaves.ITERACIONES = 100_000


class PruebasShamir(unittest.TestCase):
    def test_cualquier_par_de_partes_reconstruye(self):
        secreto = cripto.generar_llave().privkey.secret_multiplier
        partes, compromisos = shamir.repartir(secreto, 2, 3)
        self.assertEqual(len(partes), 3)
        for par in itertools.combinations(partes, 2):
            self.assertEqual(shamir.reconstruir(list(par), 2), secreto)
        self.assertEqual(shamir.reconstruir(partes, 2), secreto)

    def test_tres_de_cinco(self):
        secreto = 123456789
        partes, _ = shamir.repartir(secreto, 3, 5)
        for trio in itertools.combinations(partes, 3):
            self.assertEqual(shamir.reconstruir(list(trio), 3), secreto)
        # Con 2 de las 3 necesarias Lagrange daría basura: se rechaza.
        with self.assertRaisesRegex(ValueError, "al menos 3"):
            shamir.reconstruir(partes[:2], 3)
        self.assertNotEqual(shamir.reconstruir(partes[:2], 2), secreto)

    def test_una_sola_parte_no_basta(self):
        partes, _ = shamir.repartir(987654321, 2, 3)
        with self.assertRaisesRegex(ValueError, "al menos 2"):
            shamir.reconstruir(partes[:1], 2)
        with self.assertRaisesRegex(ValueError, "repetidas"):
            shamir.reconstruir([partes[0], partes[0]], 2)

    def test_ejemplo_del_curso_con_lagrange(self):
        # esquema_shamir.pdf §4: f(x) = 13 + 7x + 4x², partes en x = 1, 2, 3.
        partes = [(x, (13 + 7 * x + 4 * x * x) % shamir.N) for x in (1, 2, 3)]
        self.assertEqual(shamir.reconstruir(partes, 3), 13)
        self.assertEqual(shamir.lagrange_en_cero([1, 2, 3]),
                         [3, shamir.N - 3, 1])

    def test_feldman_detecta_partes_falsas(self):
        sk = cripto.generar_llave()
        partes, compromisos = shamir.repartir(sk.privkey.secret_multiplier, 2, 3)
        self.assertEqual(compromisos[0], cripto.publica_hex(sk))       # C_0 es la llave pública
        for x, y in partes:
            self.assertTrue(shamir.verificar_parte(x, y, compromisos))
            self.assertFalse(shamir.verificar_parte(x, (y + 1) % shamir.N, compromisos))
        self.assertFalse(shamir.verificar_parte(1, partes[1][1], compromisos))
        self.assertFalse(shamir.verificar_parte(1, partes[0][1], ["zz", "zz"]))

    def test_repartir_y_recuperar_la_llave_de_la_autoridad(self):
        ctx, ll = crear_mundo()
        with tempfile.TemporaryDirectory() as carpeta:
            claves = ["custodio-uno-1", "custodio-dos-2", "custodio-tres-3"]
            rutas = shamir.repartir_llave(carpeta, "autoridad", ll["autoridad"], claves)
            self.assertEqual(len(rutas), 3)
            secreto_hex = ll["autoridad"].to_string().hex()
            for ruta in rutas:
                self.assertNotIn(secreto_hex, Path(ruta).read_text(encoding="utf-8"))
            # Se «pierde» el keystore; se recupera con las partes 1 y 3.
            abiertas = [shamir.abrir_parte(rutas[0], claves[0]),
                        shamir.abrir_parte(rutas[2], claves[2])]
            recuperada = shamir.recuperar_llave(abiertas)
            self.assertEqual(recuperada.to_string(), ll["autoridad"].to_string())
            # La llave recuperada firma una transacción que la cadena acepta.
            tx = bloques.crear_tx(ctx, "AnclarDocumento", CONCESION,
                                  {"nombre": "titulo.pdf", "sha256": "ab" * 32}, recuperada)
            self.assertEqual(bloques.verificar_tx(tx, ctx), "completa")
            # Una sola parte no alcanza; contraseña equivocada tampoco abre.
            with self.assertRaisesRegex(ValueError, "al menos 2"):
                shamir.recuperar_llave(abiertas[:1])
            with self.assertRaises(ValueError):
                shamir.abrir_parte(rutas[1], claves[0])
            # Partes de dos repartos distintos no se mezclan.
            otras = shamir.repartir_llave(Path(carpeta) / "otro", "autoridad", ll["autoridad"], claves)
            with self.assertRaisesRegex(ValueError, "repartos distintos"):
                shamir.recuperar_llave([abiertas[0], shamir.abrir_parte(otras[1], claves[1])])

    def test_parte_modificada_en_disco_no_pasa(self):
        _, ll = crear_mundo()
        with tempfile.TemporaryDirectory() as carpeta:
            claves = ["custodio-uno-1", "custodio-dos-2", "custodio-tres-3"]
            rutas = shamir.repartir_llave(carpeta, "autoridad", ll["autoridad"], claves)
            from agua.config import cargar_json, guardar_json
            contenido = cargar_json(rutas[0])
            contenido["x"] = 2                         # hacerse pasar por otra parte
            guardar_json(rutas[0], contenido)
            with self.assertRaises(ValueError):
                shamir.abrir_parte(rutas[0], claves[0])


if __name__ == "__main__":
    unittest.main()
