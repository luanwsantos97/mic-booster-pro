"""
Mute nativo do microfone no Windows via Core Audio API (IMMDeviceEnumerator + IAudioEndpointVolume).

Permite mutar/desmutar o microfone físico diretamente no Windows (sem precisar de VB-Cable
e mesmo com o processamento DSP pausado), usando apenas ctypes/COM nativo (zero dependências).
"""

from __future__ import annotations

import ctypes
from ctypes import POINTER, byref, c_int, c_uint, c_ulong, c_void_p, c_wchar_p


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "GUID":
        s = s.strip("{}").replace("-", "")
        d1 = int(s[0:8], 16)
        d2 = int(s[8:12], 16)
        d3 = int(s[12:16], 16)
        d4 = (ctypes.c_ubyte * 8)(*[int(s[16 + i * 2 : 18 + i * 2], 16) for i in range(8)])
        return cls(d1, d2, d3, d4)


CLSID_MMDeviceEnumerator = GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
IID_IMMDeviceEnumerator = GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
IID_IAudioEndpointVolume = GUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")

CLSCTX_ALL = 0x17
E_CAPTURE = 1
DEVICE_STATE_ACTIVE = 0x00000001
E_CONSOLE = 0
E_COMMUNICATIONS = 2

ole32 = ctypes.windll.ole32
ole32.CoInitialize.argtypes = [c_void_p]
ole32.CoInitialize.restype = ctypes.c_long
ole32.CoCreateInstance.argtypes = [
    POINTER(GUID),
    c_void_p,
    c_ulong,
    POINTER(GUID),
    POINTER(c_void_p),
]
ole32.CoCreateInstance.restype = ctypes.c_long


def _vtable_fn(com_ptr: c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(com_ptr, POINTER(POINTER(c_void_p))).contents
    func_type = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return func_type(vtable[index])


def _release(com_ptr: c_void_p) -> None:
    if com_ptr and com_ptr.value:
        try:
            _vtable_fn(com_ptr, 2, c_ulong)(com_ptr)
        except Exception:
            pass


def set_windows_mic_mute(muted: bool) -> bool:
    """
    Muta ou desmuta todos os microfones de captura ativos (exceto CABLE Output) no Windows.
    Retorna True se pelo menos um dispositivo foi atualizado.
    """
    ole32.CoInitialize(None)
    enum_ptr = c_void_p()
    hr = ole32.CoCreateInstance(
        byref(CLSID_MMDeviceEnumerator),
        None,
        CLSCTX_ALL,
        byref(IID_IMMDeviceEnumerator),
        byref(enum_ptr),
    )
    if hr != 0 or not enum_ptr.value:
        return False

    updated = False
    try:
        # IMMDeviceEnumerator::EnumAudioEndpoints (vtable index 3)
        coll_ptr = c_void_p()
        fn_enum = _vtable_fn(enum_ptr, 3, ctypes.c_long, c_int, c_ulong, POINTER(c_void_p))
        if fn_enum(enum_ptr, E_CAPTURE, DEVICE_STATE_ACTIVE, byref(coll_ptr)) == 0 and coll_ptr.value:
            try:
                # IMMDeviceCollection::GetCount (index 3) & Item (index 4)
                count = c_uint(0)
                _vtable_fn(coll_ptr, 3, ctypes.c_long, POINTER(c_uint))(coll_ptr, byref(count))
                fn_item = _vtable_fn(coll_ptr, 4, ctypes.c_long, c_uint, POINTER(c_void_p))

                for i in range(count.value):
                    dev_ptr = c_void_p()
                    if fn_item(coll_ptr, i, byref(dev_ptr)) != 0 or not dev_ptr.value:
                        continue
                    try:
                        # IMMDevice::Activate (index 3) -> IAudioEndpointVolume
                        vol_ptr = c_void_p()
                        fn_act = _vtable_fn(
                            dev_ptr, 3, ctypes.c_long, POINTER(GUID), c_ulong, c_void_p, POINTER(c_void_p)
                        )
                        if fn_act(dev_ptr, byref(IID_IAudioEndpointVolume), CLSCTX_ALL, None, byref(vol_ptr)) == 0 and vol_ptr.value:
                            try:
                                # IAudioEndpointVolume::SetMute (index 14)
                                fn_set_mute = _vtable_fn(vol_ptr, 14, ctypes.c_long, c_int, c_void_p)
                                if fn_set_mute(vol_ptr, 1 if muted else 0, None) == 0:
                                    updated = True
                            finally:
                                _release(vol_ptr)
                    finally:
                        _release(dev_ptr)
            finally:
                _release(coll_ptr)
    finally:
        _release(enum_ptr)

    return updated


def get_default_mic_mute() -> bool:
    """Lê o estado de mute do microfone padrão do Windows."""
    ole32.CoInitialize(None)
    enum_ptr = c_void_p()
    hr = ole32.CoCreateInstance(
        byref(CLSID_MMDeviceEnumerator),
        None,
        CLSCTX_ALL,
        byref(IID_IMMDeviceEnumerator),
        byref(enum_ptr),
    )
    if hr != 0 or not enum_ptr.value:
        return False

    try:
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint (index 4)
        dev_ptr = c_void_p()
        fn_def = _vtable_fn(enum_ptr, 4, ctypes.c_long, c_int, c_int, POINTER(c_void_p))
        if fn_def(enum_ptr, E_CAPTURE, E_CONSOLE, byref(dev_ptr)) != 0 or not dev_ptr.value:
            return False
        try:
            vol_ptr = c_void_p()
            fn_act = _vtable_fn(dev_ptr, 3, ctypes.c_long, POINTER(GUID), c_ulong, c_void_p, POINTER(c_void_p))
            if fn_act(dev_ptr, byref(IID_IAudioEndpointVolume), CLSCTX_ALL, None, byref(vol_ptr)) != 0 or not vol_ptr.value:
                return False
            try:
                # IAudioEndpointVolume::GetMute (index 15)
                state = c_int(0)
                fn_get = _vtable_fn(vol_ptr, 15, ctypes.c_long, POINTER(c_int))
                if fn_get(vol_ptr, byref(state)) == 0:
                    return bool(state.value)
            finally:
                _release(vol_ptr)
        finally:
            _release(dev_ptr)
    finally:
        _release(enum_ptr)
    return False
