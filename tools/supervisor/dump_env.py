"""Read-only diagnostic: print the HL_* environment of a running process (same user).

Prints variable NAMES and values for non-secret names only. Anything whose name looks secret is printed as
<redacted>. Nothing is written anywhere. Windows x64 only.

Usage: python dump_env.py <pid>
"""
import ctypes
import re
import sys
from ctypes import wintypes

SECRET = re.compile(r"KEY|SECRET|PRIVATE|TOKEN|PASS|MNEMONIC|SEED|CREDENTIAL", re.I)
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010


class PROCESS_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [("Reserved1", ctypes.c_void_p), ("PebBaseAddress", ctypes.c_void_p),
                ("Reserved2", ctypes.c_void_p * 2), ("UniqueProcessId", ctypes.c_void_p),
                ("Reserved3", ctypes.c_void_p)]


def read_env(pid: int) -> dict:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        raise OSError("OpenProcess failed: %d" % ctypes.get_last_error())
    try:
        pbi = PROCESS_BASIC_INFORMATION()
        status = ntdll.NtQueryInformationProcess(h, 0, ctypes.byref(pbi), ctypes.sizeof(pbi), None)
        if status != 0:
            raise OSError("NtQueryInformationProcess status 0x%x" % status)

        def rd(addr: int, size: int) -> bytes:
            buf = ctypes.create_string_buffer(size)
            got = ctypes.c_size_t()
            if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(got)):
                raise OSError("ReadProcessMemory failed at 0x%x" % addr)
            return buf.raw

        def ptr(addr: int) -> int:
            return int.from_bytes(rd(addr, 8), "little")

        peb = pbi.PebBaseAddress
        params = ptr(peb + 0x20)            # PEB.ProcessParameters (x64)
        env_ptr = ptr(params + 0x80)        # RTL_USER_PROCESS_PARAMETERS.Environment (x64)
        raw = rd(env_ptr, 64 * 1024)
        text = raw.decode("utf-16-le", errors="ignore")
        out = {}
        for item in text.split("\x00"):
            if not item:
                break
            if "=" in item and not item.startswith("="):
                k, v = item.split("=", 1)
                out[k] = v
        return out
    finally:
        k32.CloseHandle(h)


def main() -> int:
    pid = int(sys.argv[1])
    env = read_env(pid)
    for k in sorted(env):
        if not k.upper().startswith("HL_"):
            continue
        print("%s=%s" % (k, "<redacted>" if SECRET.search(k) else env[k]))
    print("HL_NAMES_COUNT=%d" % sum(1 for k in env if k.upper().startswith("HL_")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
