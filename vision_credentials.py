"""One endpoint-bound generic Windows credential per application settings profile."""
import ctypes
from ctypes import wintypes
import hashlib
import os


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.c_void_p),
        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


class WindowsKey:
    def __init__(self, profile_path):
        scope = os.path.normcase(os.path.realpath(profile_path)).encode("utf-8")
        self.target = "PDF_Bookmarks/vision/" + hashlib.sha256(scope).hexdigest()

    @staticmethod
    def _api():
        if os.name != "nt":
            raise OSError("在此设备记住密钥需要 Windows 凭据管理器。")
        api = ctypes.WinDLL("Advapi32", use_last_error=True)
        ptr = ctypes.POINTER(_Credential)
        api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ptr)]
        api.CredWriteW.argtypes = [ptr, wintypes.DWORD]
        api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        api.CredFree.argtypes = [ctypes.c_void_p]
        api.CredFree.restype = None
        return api

    def read(self, endpoint):
        api = self._api()
        ptr = ctypes.POINTER(_Credential)()
        if not api.CredReadW(self.target, 1, 0, ctypes.byref(ptr)):
            error = ctypes.get_last_error()
            if error == 1168:  # ERROR_NOT_FOUND
                return ""
            raise ctypes.WinError(error)
        try:
            record = ptr.contents
            if record.UserName != endpoint:
                return ""
            return ctypes.string_at(record.CredentialBlob, record.CredentialBlobSize).decode("ascii")
        finally:
            api.CredFree(ptr)

    def write(self, endpoint, key):
        data = key.encode("ascii")
        if len(data) > 2560:
            raise ValueError("此密钥超出 Windows 通用凭据的长度限制。")
        blob = ctypes.create_string_buffer(data)
        record = _Credential(Type=1, TargetName=self.target, UserName=endpoint, Persist=2,
                             CredentialBlob=ctypes.cast(blob, ctypes.c_void_p), CredentialBlobSize=len(data))
        try:
            if not self._api().CredWriteW(ctypes.byref(record), 0):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            ctypes.memset(blob, 0, len(blob))

    def forget(self):
        if not self._api().CredDeleteW(self.target, 1, 0):
            error = ctypes.get_last_error()
            if error != 1168:
                raise ctypes.WinError(error)
