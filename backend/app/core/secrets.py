from __future__ import annotations

import base64
import ctypes
import hashlib
import sys
from ctypes import wintypes

from app.core.logging import get_logger

log = get_logger("secrets")

SECRET_SETTING_KEYS = frozenset({"asr_api_key", "calendar_ics_url"})
DPAPI_PREFIX = "dpapi:v1:"
# macOS: o banco guarda só o nome do item; o segredo fica no Keychain.
# Alcance: protege contra cópia do banco ou do disco, não contra um processo malicioso rodando
# como o mesmo usuário (que pode pedir o item ao Keychain ou ler a memória do app). Idem DPAPI.
KEYCHAIN_PREFIX = "keychain:v1:"
KEYCHAIN_SERVICE = "app.droidnote.secrets"
_ITEM_NOT_FOUND = -25300


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def is_protected(stored: str) -> bool:
    return stored.startswith((DPAPI_PREFIX, KEYCHAIN_PREFIX))


def protect_setting(key: str, value: str, *, scope: str = "") -> str:
    """Valor a gravar no banco. `scope` (o caminho do banco) separa os itens do Keychain."""
    if key not in SECRET_SETTING_KEYS:
        return value
    if sys.platform == "darwin":
        account = f"{hashlib.sha256(scope.encode('utf-8')).hexdigest()[:16]}:{key}"
        if not value:
            _keychain_delete(account)
            return value
        _keychain_set(account, value.encode("utf-8"))
        return KEYCHAIN_PREFIX + account
    if not value:
        return value
    return DPAPI_PREFIX + _protect(value)


def unprotect_setting(key: str, value: str | None) -> str | None:
    if value is None or key not in SECRET_SETTING_KEYS:
        return value
    if not value:
        return value
    if value.startswith(KEYCHAIN_PREFIX):
        # Item apagado, acesso negado ou banco trazido de outro Mac: vale como "sem chave".
        try:
            data = _keychain_get(value[len(KEYCHAIN_PREFIX) :])
        except OSError as exc:
            log.warning("keychain read failed key=%s error=%s", key, exc)
            return ""
        return data.decode("utf-8") if data is not None else ""
    if value.startswith(DPAPI_PREFIX):
        return _unprotect(value[len(DPAPI_PREFIX) :])
    return value


# shortcut: API SecKeychain (obsoleta desde 10.10, mas presente) em vez de SecItem, que pede
# montar CFDictionary por ctypes. Trocar se a Apple remover os símbolos. O segredo nunca vai
# para a linha de comando de outro processo.
def _security() -> ctypes.CDLL:
    lib = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    ref, u32, text = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p
    out_u32, out_ref = ctypes.POINTER(u32), ctypes.POINTER(ref)
    signatures = {
        "SecKeychainAddGenericPassword": [ref, u32, text, u32, text, u32, text, out_ref],
        "SecKeychainFindGenericPassword": [ref, u32, text, u32, text, out_u32, out_ref, out_ref],
        "SecKeychainItemModifyAttributesAndData": [ref, ref, u32, text],
        "SecKeychainItemFreeContent": [ref, ref],
        "SecKeychainItemDelete": [ref],
    }
    for name, argtypes in signatures.items():
        function = getattr(lib, name)
        function.argtypes = argtypes
        function.restype = ctypes.c_int32
    return lib


def _release(item: ctypes.c_void_p) -> None:
    core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    core.CFRelease.argtypes = [ctypes.c_void_p]
    core.CFRelease.restype = None
    core.CFRelease(item)


def _check(status: int) -> None:
    if status != 0:
        raise OSError(f"Não foi possível usar o Keychain deste Mac (código {status}).")


def _find(lib: ctypes.CDLL, account: str, length=None, data=None) -> ctypes.c_void_p | None:
    service, name = KEYCHAIN_SERVICE.encode("utf-8"), account.encode("utf-8")
    item = ctypes.c_void_p()
    status = lib.SecKeychainFindGenericPassword(
        None, len(service), service, len(name), name, length, data, ctypes.byref(item)
    )
    if status == _ITEM_NOT_FOUND:
        return None
    _check(status)
    return item


def _keychain_set(account: str, secret: bytes) -> None:
    lib = _security()
    item = _find(lib, account)
    if item is None:
        service, name = KEYCHAIN_SERVICE.encode("utf-8"), account.encode("utf-8")
        _check(
            lib.SecKeychainAddGenericPassword(
                None, len(service), service, len(name), name, len(secret), secret, None
            )
        )
        return
    try:
        _check(lib.SecKeychainItemModifyAttributesAndData(item, None, len(secret), secret))
    finally:
        _release(item)


def _keychain_get(account: str) -> bytes | None:
    lib = _security()
    length, data = ctypes.c_uint32(), ctypes.c_void_p()
    item = _find(lib, account, ctypes.byref(length), ctypes.byref(data))
    if item is None:
        return None
    try:
        return ctypes.string_at(data, length.value)
    finally:
        lib.SecKeychainItemFreeContent(None, data)
        _release(item)


def _keychain_delete(account: str) -> None:
    lib = _security()
    item = _find(lib, account)
    if item is None:
        return
    try:
        _check(lib.SecKeychainItemDelete(item))
    finally:
        _release(item)


def _protect(plain: str) -> str:
    if sys.platform != "win32":
        # Só Linux de desenvolvimento chega aqui: codificação, não cifra.
        return base64.b64encode(plain.encode("utf-8")).decode("ascii")
    blob = _crypt_protect(plain.encode("utf-8"))
    return base64.b64encode(blob).decode("ascii")


def _unprotect(payload: str) -> str:
    raw = base64.b64decode(payload.encode("ascii"))
    if sys.platform != "win32":
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:  # banco copiado de um Windows: o DPAPI não abre aqui
            return ""
    return _crypt_unprotect(raw).decode("utf-8")


def _crypt_protect(data: bytes) -> bytes:
    buffer = ctypes.create_string_buffer(data)
    blob_in = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(blob_out),
    ):
        raise OSError("Não foi possível proteger a chave da API neste Windows.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _crypt_unprotect(data: bytes) -> bytes:
    buffer = ctypes.create_string_buffer(data)
    blob_in = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(blob_out),
    ):
        raise OSError("Não foi possível ler a chave da API protegida.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)
