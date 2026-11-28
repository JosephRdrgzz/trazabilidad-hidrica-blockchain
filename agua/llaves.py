"""Salvaguarda de la clave privada: keystore cifrado con contraseña.

Qué responde: ¿cómo se guarda una llave privada sin que quede en texto plano?

Método: la contraseña pasa por PBKDF2-HMAC-SHA256 (función lenta a propósito,
hash_aplicaciones.pdf punto 3) y con la clave que resulta se cifra con AES-GCM
(mismo patrón nonce + tag + cifrado de esquema_shamir.pdf, listado 9).

En el archivo sólo quedan: sal, iteraciones, nonce, tag y texto cifrado.
Sin la contraseña no se puede recuperar la llave; si alguien altera el
archivo, AES-GCM lo detecta.
"""

import getpass
import hashlib
import os
import secrets
from pathlib import Path

from Crypto.Cipher import AES

from . import cripto
from .config import cargar_json, guardar_json

ITERACIONES = 300_000
LARGO_MINIMO = 8


def _derivar(contrasena, sal, iteraciones):
    return hashlib.pbkdf2_hmac("sha256", contrasena.encode("utf-8"), sal,
                               iteraciones, dklen=32)


def cifrar(datos, contrasena, etiqueta):
    """Cifra bytes con una contraseña. Devuelve un diccionario guardable.

    `etiqueta` es un texto público que queda ligado al cifrado (si alguien
    lo cambia, el descifrado falla).
    """
    if len(contrasena) < LARGO_MINIMO:
        raise ValueError(f"La contraseña debe tener al menos {LARGO_MINIMO} caracteres")
    sal = secrets.token_bytes(16)
    clave = _derivar(contrasena, sal, ITERACIONES)
    cifrador = AES.new(clave, AES.MODE_GCM)
    cifrador.update(etiqueta.encode("utf-8"))
    cifrado, tag = cifrador.encrypt_and_digest(datos)
    return {
        "kdf": "pbkdf2-hmac-sha256",
        "iteraciones": ITERACIONES,
        "sal": sal.hex(),
        "cifrado": "aes-256-gcm",
        "nonce": cifrador.nonce.hex(),
        "tag": tag.hex(),
        "datos": cifrado.hex(),
    }


def descifrar(caja, contrasena, etiqueta):
    """Inverso de `cifrar`. Lanza ValueError si la contraseña no es correcta."""
    try:
        iteraciones = caja["iteraciones"]
        if type(iteraciones) is not int or not 100_000 <= iteraciones <= 5_000_000:
            raise ValueError("iteraciones fuera de rango")
        clave = _derivar(contrasena, bytes.fromhex(caja["sal"]), iteraciones)
        cifrador = AES.new(clave, AES.MODE_GCM, nonce=bytes.fromhex(caja["nonce"]))
        cifrador.update(etiqueta.encode("utf-8"))
        return cifrador.decrypt_and_verify(bytes.fromhex(caja["datos"]),
                                           bytes.fromhex(caja["tag"]))
    except (ValueError, KeyError, TypeError):
        raise ValueError("Contraseña incorrecta o archivo alterado") from None


def ruta_keystore(base, nombre):
    return Path(base) / "llaves" / f"{nombre}.keystore.json"


def guardar_keystore(ruta, sk, contrasena, nombre, rol):
    publica = cripto.publica_hex(sk)
    caja = cifrar(sk.to_string(), contrasena, publica)
    contenido = {"version": 1, "nombre": nombre, "rol": rol, "publica": publica}
    contenido.update(caja)
    guardar_json(ruta, contenido)
    try:
        os.chmod(ruta, 0o600)      # sólo el dueño puede leerlo (en Windows no aplica)
    except OSError:
        pass
    return publica


def abrir_keystore(ruta, contrasena):
    """Devuelve la llave privada. ValueError si la contraseña es incorrecta."""
    ruta = Path(ruta)
    if not ruta.exists():
        raise ValueError(f"No existe el keystore {ruta}")
    try:
        contenido = cargar_json(ruta)
        publica = contenido["publica"]
        if not isinstance(publica, str):
            raise ValueError("llave pública mal formada")
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"El keystore {ruta} está dañado") from None
    secreto = descifrar(contenido, contrasena, publica)
    try:
        sk = cripto.llave_desde_entero(int.from_bytes(secreto, "big"))
    except Exception:
        raise ValueError("El keystore no contiene una llave válida") from None
    if cripto.publica_hex(sk) != publica:
        raise ValueError("El keystore no corresponde a su llave pública")
    return sk


def pedir_contrasena(texto="Contraseña: ", confirmar=False, permitir_entorno=True):
    """Pide la contraseña sin mostrarla en pantalla.

    Para pruebas y demostraciones desatendidas se puede dar en la variable de
    entorno AGUA_CONTRASENA; nunca se escribe en archivos ni en el código.
    Las partes de Shamir no la aceptan (`permitir_entorno=False`): cada
    custodio debe teclear la suya, o las tres quedarían con la misma.
    """
    de_entorno = os.environ.get("AGUA_CONTRASENA") if permitir_entorno else None
    if de_entorno:
        return de_entorno
    contrasena = getpass.getpass(texto)
    if confirmar and getpass.getpass("Repite la contraseña: ") != contrasena:
        raise ValueError("Las contraseñas no coinciden")
    return contrasena
