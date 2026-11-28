"""Técnica adicional: compartición de secretos de Shamir con verificación de Feldman.

Qué responde: ¿cómo evitar que la llave de la Autoridad dependa de una sola
persona o de un solo archivo?

La llave privada (un número d) se reparte en 3 partes; con 2 cualesquiera se
reconstruye y con 1 sola no se sabe NADA de la llave.

Es el esquema de esquema_shamir.pdf:
  - §5 Algoritmos 1 y 2 (repartir con un polinomio, reconstruir con Lagrange);
  - §9.2 reparto de una clave secp256k1 trabajando módulo el orden n de la
    curva, con compromisos de Feldman C_j = a_j·G para que cada custodio
    compruebe su parte sin ver el secreto: y_i·G = Σ x_i^j · C_j.

Cómo leer la salida: cada parte es un punto (x, y) del polinomio. C_0 es la
llave pública de siempre, así que al reconstruir se comprueba que d·G = C_0.
"""

import os
import secrets
from pathlib import Path

from ecdsa import SECP256k1, VerifyingKey

from . import cripto, llaves
from .config import cargar_json, guardar_json

G = SECP256k1.generator
N = SECP256k1.order          # las cuentas se hacen módulo el orden de la curva


def _punto_a_hex(punto):
    return VerifyingKey.from_public_point(punto, curve=SECP256k1).to_string("compressed").hex()


def _hex_a_punto(texto):
    return VerifyingKey.from_string(bytes.fromhex(texto), curve=SECP256k1).pubkey.point


def _evaluar(coeficientes, x):
    """Evalúa el polinomio en x con la regla de Horner (módulo N)."""
    resultado = 0
    for coeficiente in reversed(coeficientes):
        resultado = (resultado * x + coeficiente) % N
    return resultado


def repartir(secreto, k, n):
    """Reparte `secreto` en n partes; hacen falta k para reconstruirlo.

    Devuelve (partes, compromisos): partes = [(x, y), ...] y compromisos =
    [C_0, ..., C_{k-1}] en hexadecimal.
    """
    if not 2 <= k <= n <= 255:
        raise ValueError("Se requiere 2 ≤ k ≤ n ≤ 255")
    if not 1 <= secreto < N:
        raise ValueError("El secreto debe estar entre 1 y n−1")
    # f(x) = secreto + a1·x + ... + a_{k-1}·x^{k-1}, coeficientes aleatorios
    coeficientes = [secreto] + [secrets.randbelow(N - 1) + 1 for _ in range(k - 1)]
    partes = [(x, _evaluar(coeficientes, x)) for x in range(1, n + 1)]
    compromisos = [_punto_a_hex(G * a) for a in coeficientes]
    return partes, compromisos


def verificar_parte(x, y, compromisos):
    """Feldman: True si la parte (x, y) pertenece al polinomio comprometido."""
    try:
        if not 1 <= y < N or not 1 <= x <= 255:
            return False
        esperado = None
        potencia = 1
        for compromiso in compromisos:
            termino = _hex_a_punto(compromiso) * potencia
            esperado = termino if esperado is None else esperado + termino
            potencia = (potencia * x) % N
        return esperado == G * y
    except Exception:           # compromiso mal formado: la parte no se acepta
        return False


def lagrange_en_cero(xs):
    """Coeficientes λ_i de Lagrange para interpolar en x = 0 (módulo N)."""
    coeficientes = []
    for i, xi in enumerate(xs):
        numerador, denominador = 1, 1
        for j, xj in enumerate(xs):
            if i != j:
                numerador = (numerador * (-xj)) % N
                denominador = (denominador * (xi - xj)) % N
        coeficientes.append(numerador * pow(denominador, -1, N) % N)
    return coeficientes


def reconstruir(partes, k):
    """Recupera el secreto con al menos k partes distintas.

    El curso advierte que con menos de k partes Lagrange «devuelve basura sin
    avisar»; por eso aquí se rechaza explícitamente.
    """
    xs = [x for x, _ in partes]
    if len(set(xs)) != len(xs):
        raise ValueError("Hay partes repetidas")
    if len(partes) < k:
        raise ValueError(f"Se necesitan al menos {k} partes y sólo hay {len(partes)}")
    lambdas = lagrange_en_cero(xs)
    return sum(l * y for l, (_, y) in zip(lambdas, partes)) % N


# ---------------------------------------------------------------- archivos
# Cada parte se guarda cifrada con la contraseña de su custodio.

def ruta_parte(base, nombre, x):
    return Path(base) / "llaves" / "partes" / f"{nombre}.parte-{x}.json"


def guardar_parte(ruta, nombre, publica, k, n, x, y, compromisos, contrasena):
    caja = llaves.cifrar(y.to_bytes(32, "big"), contrasena, f"{publica}|{x}")
    contenido = {"version": 1, "esquema": "shamir-feldman-secp256k1", "llave": nombre,
                 "publica": publica, "k": k, "n": n, "x": x, "compromisos": compromisos}
    contenido.update(caja)
    guardar_json(ruta, contenido)
    try:
        os.chmod(ruta, 0o600)
    except OSError:
        pass


def abrir_parte(ruta, contrasena):
    """Descifra una parte y la comprueba con Feldman. Devuelve su contenido con «y»."""
    try:
        contenido = cargar_json(ruta)
        publica, x, k = contenido["publica"], contenido["x"], contenido["k"]
        compromisos = contenido["compromisos"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(f"No se pudo leer la parte {ruta}") from None
    if type(x) is not int or type(k) is not int or not isinstance(compromisos, list):
        raise ValueError("Parte mal formada")
    y = int.from_bytes(llaves.descifrar(contenido, contrasena, f"{publica}|{x}"), "big")
    if len(compromisos) != k or compromisos[0] != publica:
        raise ValueError("Los compromisos no corresponden a la llave pública")
    if not verificar_parte(x, y, compromisos):
        raise ValueError("La parte NO pasa la verificación de Feldman (parte falsa o dañada)")
    contenido["y"] = y
    return contenido


def repartir_llave(base, nombre, sk, contrasenas, k=2):
    """Reparte la llave `sk` en len(contrasenas) archivos cifrados."""
    n = len(contrasenas)
    existentes = [ruta_parte(base, nombre, x) for x in range(1, n + 1)
                  if ruta_parte(base, nombre, x).exists()]
    if existentes:
        raise ValueError(f"Ya existen partes de «{nombre}» ({existentes[0]}); muévelas antes "
                         "de repartir otra vez (un reparto nuevo invalida el anterior)")
    publica = cripto.publica_hex(sk)
    partes, compromisos = repartir(sk.privkey.secret_multiplier, k, n)
    rutas = []
    for (x, y), contrasena in zip(partes, contrasenas):
        if not verificar_parte(x, y, compromisos):
            raise ValueError("Error interno: una parte no verifica")
        ruta = ruta_parte(base, nombre, x)
        guardar_parte(ruta, nombre, publica, k, n, x, y, compromisos, contrasena)
        rutas.append(ruta)
    return rutas


def recuperar_llave(partes_abiertas):
    """Reconstruye la llave privada a partir de partes ya abiertas y verificadas."""
    if not partes_abiertas:
        raise ValueError("No se dieron partes")
    primera = partes_abiertas[0]
    for parte in partes_abiertas:
        if parte["publica"] != primera["publica"] or parte["compromisos"] != primera["compromisos"]:
            raise ValueError("Las partes son de repartos distintos")
    secreto = reconstruir([(p["x"], p["y"]) for p in partes_abiertas], primera["k"])
    sk = cripto.llave_desde_entero(secreto)
    if cripto.publica_hex(sk) != primera["publica"]:
        raise ValueError("La llave reconstruida no corresponde a la llave pública")
    return sk
