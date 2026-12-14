"""Secret storage in the OS credential store (Windows Credential Manager via keyring).

Secrets are never written to the database, settings or any plain-text file. On
hosts with no credential backend (e.g. a headless Docker host) secrets can only
be supplied through environment variables, which are read-only to the app.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from urllib.parse import quote

import httpx

SERVICE = "ZerotheBot"
OLD_SERVICE = "OpenGrokBot"   # pre-rename credential store; read as a fallback, never written to

try:  # keyring is a hard dependency, but fail soft so the app can still explain itself
    import keyring
    from keyring.backend import KeyringBackend as _KeyringBackend
    from keyring.errors import KeyringError, PasswordDeleteError
except Exception:  # pragma: no cover
    keyring = None  # type: ignore

    class _KeyringBackend:  # type: ignore
        priority = 1.0

    class KeyringError(Exception):  # type: ignore
        pass

    class PasswordDeleteError(Exception):  # type: ignore
        pass


class SecretStoreError(RuntimeError):
    pass


class _ExternalVault:
    """HashiCorp Vault KV v2 adapter used when an external vault is configured.

    Values are exchanged only with Vault over HTTPS. The adapter accepts either
    a short-lived VAULT_TOKEN or AppRole credentials; no secret value is copied
    into the ZerotheBot database or local encrypted file.
    """
    def __init__(self) -> None:
        self.addr = (os.environ.get("ZEROTHEBOT_VAULT_ADDR") or os.environ.get("VAULT_ADDR") or "").rstrip("/")
        self.mount = (os.environ.get("ZEROTHEBOT_VAULT_MOUNT") or "kv").strip("/")
        self.prefix = (os.environ.get("ZEROTHEBOT_VAULT_PREFIX") or "zerothebot").strip("/")
        self.token = os.environ.get("ZEROTHEBOT_VAULT_TOKEN") or os.environ.get("VAULT_TOKEN") or ""
        self.role_id = os.environ.get("ZEROTHEBOT_VAULT_ROLE_ID") or ""
        self.secret_id = os.environ.get("ZEROTHEBOT_VAULT_SECRET_ID") or ""
        self._token_at = 0.0
        self._lock = threading.RLock()

    @property
    def configured(self) -> bool:
        return bool(self.addr and (self.token or (self.role_id and self.secret_id)))

    def _headers(self) -> dict[str, str]:
        if not self.token and self.role_id and self.secret_id:
            r = httpx.post(self.addr + "/v1/auth/approle/login",
                           json={"role_id": self.role_id, "secret_id": self.secret_id}, timeout=20)
            r.raise_for_status()
            self.token = str((r.json().get("auth") or {}).get("client_token") or "")
            self._token_at = time.time()
        if not self.token:
            raise SecretStoreError("External Vault is configured without a token or AppRole credentials.")
        return {"X-Vault-Token": self.token, "Accept": "application/json"}

    def _path(self, name: str) -> str:
        clean = "/".join(p for p in str(name).strip().split("/") if p and p not in (".", ".."))
        if not clean:
            raise SecretStoreError("Secret name is empty.")
        return quote("/".join(x for x in (self.prefix, clean) if x), safe="/")

    def get(self, name: str) -> str | None:
        with self._lock:
            r = httpx.get(f"{self.addr}/v1/{self.mount}/data/{self._path(name)}", headers=self._headers(), timeout=20)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            data = (r.json().get("data") or {}).get("data") or {}
            value = data.get("value")
            return str(value) if value is not None else None

    def set(self, name: str, value: str) -> None:
        with self._lock:
            r = httpx.post(f"{self.addr}/v1/{self.mount}/data/{self._path(name)}",
                           headers=self._headers(), json={"data": {"value": value}}, timeout=20)
            r.raise_for_status()

    def delete(self, name: str) -> None:
        with self._lock:
            r = httpx.delete(f"{self.addr}/v1/{self.mount}/metadata/{self._path(name)}",
                             headers=self._headers(), timeout=20)
            if r.status_code not in (200, 204, 404):
                r.raise_for_status()

    def status(self) -> dict:
        return {"configured": self.configured, "address": self.addr, "mount": self.mount,
                "prefix": self.prefix, "auth": "approle" if self.role_id and self.secret_id and not self.token else "token" if self.token else "missing"}


_EXTERNAL: _ExternalVault | None = None


def external_vault() -> _ExternalVault:
    global _EXTERNAL
    # Re-read environment after service bootstrap so deployment can inject
    # Vault credentials without importing this module a second time.
    if _EXTERNAL is None or _EXTERNAL.addr != (os.environ.get("ZEROTHEBOT_VAULT_ADDR") or os.environ.get("VAULT_ADDR") or "").rstrip("/"):
        _EXTERNAL = _ExternalVault()
    return _EXTERNAL


VAULT_FILE = "secrets.vault"       # encrypted JSON blob (Fernet) in the data dir
VAULT_KEY_FILE = "secrets.key"     # vault key, chmod 600; override with ZEROTHEBOT_VAULT_KEY


class _VaultBackend(_KeyringBackend):
    """Encrypted-at-rest credential file for hosts with no OS credential store.

    Headless servers (Linux VMs, containers) ship keyring without a usable
    backend, which used to make every plugin Connect fail: the refresh token
    could never be written. This backend keeps secrets in one Fernet-encrypted
    blob next to the database, so Connect works out of the box. The desktop app
    still uses the OS credential store whenever one is available.

    The key lives in the same data dir (mode 600) unless ZEROTHEBOT_VAULT_KEY
    supplies one, which is what you want when the data dir is on shared storage.
    """

    priority = 1.0

    def __init__(self) -> None:
        self._lock = threading.RLock()

    # -- storage plumbing ---------------------------------------------------
    @staticmethod
    def _dir():
        from . import paths
        return paths.data_dir()

    def _fernet(self):
        from cryptography.fernet import Fernet
        env = os.environ.get("ZEROTHEBOT_VAULT_KEY") or os.environ.get("OPENGROKBOT_VAULT_KEY")
        if env:
            try:
                return Fernet(env.strip().encode())
            except Exception as e:  # noqa: BLE001
                raise SecretStoreError(
                    "ZEROTHEBOT_VAULT_KEY is not a valid key (it must be a 32-byte urlsafe-base64 value)."
                ) from e
        kp = self._dir() / VAULT_KEY_FILE
        if kp.is_file():
            key = kp.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            tmp = kp.with_name(kp.name + ".tmp")
            tmp.write_bytes(key)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, kp)
        return Fernet(key)

    def _read(self, f) -> dict:
        p = self._dir() / VAULT_FILE
        if not p.is_file():
            return {}
        try:
            data = json.loads(f.decrypt(p.read_bytes()).decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            raise SecretStoreError(
                f"The local credential vault ({p.name}) could not be opened. If you set "
                "ZEROTHEBOT_VAULT_KEY, make sure it is the same key that encrypted it."
            ) from e
        return data if isinstance(data, dict) else {}

    def _write(self, f, data: dict) -> None:
        p = self._dir() / VAULT_FILE
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_bytes(f.encrypt(json.dumps(data).encode("utf-8")))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)

    # -- keyring-compatible API ---------------------------------------------
    def get_password(self, service: str, name: str) -> str | None:
        with self._lock:
            try:
                f = self._fernet()
            except Exception:  # noqa: BLE001  (unreadable vault behaves like "no secret")
                return None
            return self._read(f).get(f"{service}|{name}") or None

    def set_password(self, service: str, name: str, value: str) -> None:
        with self._lock:
            f = self._fernet()
            data = self._read(f)
            data[f"{service}|{name}"] = value
            self._write(f, data)

    def delete_password(self, service: str, name: str) -> None:
        with self._lock:
            try:
                f = self._fernet()
            except Exception:  # noqa: BLE001
                return
            data = self._read(f)
            if data.pop(f"{service}|{name}", None) is not None:
                self._write(f, data)


_VAULT: _VaultBackend | None = None


def vault_backend() -> _VaultBackend | None:
    """The encrypted-file backend in use, or None when the OS store is available."""
    if _VAULT is not None:
        return _VAULT
    try:
        kr = keyring.get_keyring() if keyring is not None else None
    except Exception:  # noqa: BLE001
        return None
    return kr if isinstance(kr, _VaultBackend) else None


def install_fallback_backend() -> bool:
    """Use the encrypted file vault when the OS credential store is unusable.

    Returns True when some writable backend is available afterwards.
    """
    global _VAULT
    if backend_available():
        return True
    if keyring is None:
        return False
    try:
        _VAULT = _VaultBackend()
        keyring.set_keyring(_VAULT)
    except Exception:  # noqa: BLE001
        _VAULT = None
        return False
    # Belt and braces: some keyring builds resolve the backend lazily, so make
    # sure the module-level handle points at the vault as well.
    try:
        import keyring.core as _kc
        _kc._keyring_backend = _VAULT
    except Exception:  # noqa: BLE001
        pass
    return backend_available()


def _env_name(name: str) -> str:
    return "ZEROTHEBOT_SECRET_" + re.sub(r"[^A-Za-z0-9]+", "_", name).upper().strip("_")


def _old_env_name(name: str) -> str:
    return "OPENGROKBOT_SECRET_" + re.sub(r"[^A-Za-z0-9]+", "_", name).upper().strip("_")


_ENV_ALIASES = {
    "provider:anthropic": "ANTHROPIC_API_KEY",
    "provider:openai": "OPENAI_API_KEY",
    "provider:openrouter": "OPENROUTER_API_KEY",
    "provider:groq": "GROQ_API_KEY",
}


def backend_available() -> bool:
    if external_vault().configured:
        return True
    if keyring is None:
        return False
    try:
        kr = keyring.get_keyring()
        return "fail" not in type(kr).__module__.lower() and "null" not in type(kr).__module__.lower()
    except Exception:
        return False


def _read_keyring(service: str, name: str) -> str | None:
    if keyring is None:
        return None
    try:
        return keyring.get_password(service, name) or None
    except Exception:
        return None


def get_secret(name: str) -> str | None:
    remote = external_vault()
    if remote.configured:
        try:
            return remote.get(name)
        except Exception:
            # A temporary Vault outage must not leak values or crash startup.
            return None
    v = _read_keyring(SERVICE, name)
    if v:
        return v
    old = _read_keyring(OLD_SERVICE, name)
    if old:   # pre-rename key: carry it forward into the new store (best effort)
        try:
            keyring.set_password(SERVICE, name, old)
        except Exception:
            pass
        return old
    for env in (_env_name(name), _old_env_name(name), _ENV_ALIASES.get(name, "")):
        if env and os.environ.get(env):
            return os.environ[env]
    return None


def has_secret(name: str) -> bool:
    return bool(get_secret(name))


def set_secret(name: str, value: str) -> None:
    remote = external_vault()
    if remote.configured:
        try:
            remote.set(name, value)
            return
        except Exception as e:
            raise SecretStoreError(f"Could not save secret to external Vault: {e}") from e
    if keyring is None or not backend_available():
        raise SecretStoreError(
            "No credential store is available on this machine. Set the environment variable "
            f"{_env_name(name)} instead (secrets are never stored in plain text)."
        )
    try:
        keyring.set_password(SERVICE, name, value)
    except SecretStoreError:
        raise
    except Exception as e:
        raise SecretStoreError(f"Could not save secret to the credential store: {e}") from e


def delete_secret(name: str) -> None:
    remote = external_vault()
    if remote.configured:
        try:
            remote.delete(name)
        except Exception:
            pass
        return
    if keyring is None:
        return
    for service in (SERVICE, OLD_SERVICE):
        try:
            keyring.delete_password(service, name)
        except (PasswordDeleteError, KeyringError):
            pass
        except Exception:
            pass


def list_secrets() -> list[str]:
    """Names stored in this server's encrypted vault (never the values)."""
    names: set[str] = set()
    vault = vault_backend()
    if vault is not None:
        try:
            data = vault._read(vault._fernet())
        except Exception:  # noqa: BLE001
            data = {}
        for key in data:
            if "|" in key:
                service, name = key.split("|", 1)
                if service == SERVICE and name:
                    names.add(name)
    # OS keyrings cannot be enumerated; the encrypted vault file is the listable store.
    return sorted(names)


def vault_status() -> dict:
    """Return configuration metadata only; never return secret values."""
    remote = external_vault()
    return {"backend": "external-vault" if remote.configured else "local",
            "external": remote.status(), "local_backend": bool(vault_backend())}


def env_secret_names() -> list[str]:
    """Environment variables that act as read-only secrets on this host."""
    return sorted(k for k in os.environ
                  if k.startswith("ZEROTHEBOT_SECRET_") or k.startswith("OPENGROKBOT_SECRET_"))


def redact(text: str, extra: list[str] | None = None) -> str:
    """Best-effort scrub of obvious secret shapes from text headed to logs/exports."""
    if not text:
        return text
    patterns = [
        r"sk-ant-[A-Za-z0-9_\-]{20,}",
        r"sk-[A-Za-z0-9_\-]{20,}",
        r"xox[abprs]-[A-Za-z0-9\-]{10,}",
        r"gh[pousr]_[A-Za-z0-9]{30,}",
        r"github_pat_[A-Za-z0-9_]{30,}",
        r"AIza[0-9A-Za-z_\-]{30,}",
        r"lin_api_[A-Za-z0-9]{30,}",
        r"secret_[A-Za-z0-9]{30,}",
        r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}",
    ]
    out = text
    for p in patterns:
        out = re.sub(p, "[REDACTED]", out)
    for s in extra or []:
        if s and len(s) > 6:
            out = out.replace(s, "[REDACTED]")
    return out


# Headless hosts (Linux servers/containers) ship keyring with a "fail" backend.
# Install the encrypted file vault so plugins can actually store credentials.
install_fallback_backend()
