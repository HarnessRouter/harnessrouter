"""Run a command with no network: `python3 -I no_network.py [--] <argv...>`, or `--check`.

What run_command (realtime_shell.py) starts every command through. The model's command is untrusted input, and what the
model reads can be written by anyone (a calendar event, a web page a tool fetched), so a command must not be a way to
send anything anywhere. This process installs a seccomp filter on itself and then becomes the command (execv): the filter
cannot be taken off, and every process the command starts inherits it.

The filter (classic BPF, Linux, x86_64 and aarch64):
  - socket(2) of any family but AF_UNIX fails with EACCES: no TCP or UDP, to the internet or to this box's own loopback
    (where the gateway, the runner and the turn's relays listen), so no DNS lookup either; no raw, packet, netlink or
    vsock socket. AF_UNIX stays: local programs use it among their own processes (LibreOffice's pipe, multiprocessing).
  - io_uring (setup, enter, register) fails with EPERM: its own socket operation does not pass through socket(2).
  - ptrace, process_vm_readv/writev, pidfd_open and pidfd_getfd fail with EPERM: no way to borrow another process's
    open connection, or to act through a process of the same user that has the network (a typed turn's driver, which
    also makes itself non-dumpable: realtime_driver.py).
  - a system call of another ABI (32-bit, x32) kills the process: its numbers are not the ones checked.
  - no_new_privs is set first, so no setuid program run by the command gains a privilege back.

Nothing is run when the filter cannot be installed (not Linux, another architecture, a kernel without seccomp): this
exits 126 and says so. `--check` installs the filter and proves it in this process: an AF_INET socket is refused and an
AF_UNIX one is not. Standard library only: the runner's and the Realtime Harness's interpreters both run it.
"""
from __future__ import annotations

import ctypes
import errno
import os
import platform
import socket
import sys

PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2
RET_ALLOW = 0x7FFF0000
RET_KILL_PROCESS = 0x80000000
RET_ERRNO = 0x00050000
AF_UNIX = 1
X32_BIT = 0x40000000
# BPF opcodes: load a word at an absolute offset of seccomp_data, jump if equal / greater or equal, return
LD_W_ABS, JEQ_K, JGE_K, RET_K = 0x20, 0x15, 0x35, 0x06
NR_OFF, ARCH_OFF, ARG0_OFF = 0, 4, 16          # seccomp_data: int nr; u32 arch; u64 ip; u64 args[6] (little endian)

# (the audit arch the kernel reports, the system call numbers)
ARCHES = {
    "x86_64": (0xC000003E, {"socket": 41, "ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311,
                            "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
                            "pidfd_open": 434, "pidfd_getfd": 438}),
    "aarch64": (0xC00000B7, {"socket": 198, "ptrace": 117, "process_vm_readv": 270, "process_vm_writev": 271,
                             "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
                             "pidfd_open": 434, "pidfd_getfd": 438}),
}
DENIED = ("io_uring_setup", "io_uring_enter", "io_uring_register", "ptrace", "process_vm_readv", "process_vm_writev",
          "pidfd_open", "pidfd_getfd")
REFUSED = 126


def _arch() -> str:
    m = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)


def program(arch: str) -> list[tuple[int, int, int, int]]:
    """The filter for one architecture, as (code, jt, jf, k) instructions."""
    audit, nr = ARCHES[arch]
    p = [(LD_W_ABS, 0, 0, ARCH_OFF),
         (JEQ_K, 1, 0, audit),                          # this architecture's own ABI, or
         (RET_K, 0, 0, RET_KILL_PROCESS),               # killed: another ABI's numbers are not the ones below
         (LD_W_ABS, 0, 0, NR_OFF)]
    if arch == "x86_64":
        p += [(JGE_K, 0, 1, X32_BIT), (RET_K, 0, 0, RET_KILL_PROCESS)]          # the x32 ABI, the same way
    p += [(JEQ_K, 0, 4, nr["socket"]),
          (LD_W_ABS, 0, 0, ARG0_OFF),                   # the socket's family
          (JEQ_K, 0, 1, AF_UNIX),
          (RET_K, 0, 0, RET_ALLOW),
          (RET_K, 0, 0, RET_ERRNO | errno.EACCES)]
    for name in DENIED:
        p += [(JEQ_K, 0, 1, nr[name]), (RET_K, 0, 0, RET_ERRNO | errno.EPERM)]
    p.append((RET_K, 0, 0, RET_ALLOW))
    return p


def install() -> None:
    """Install the filter on this process, or raise OSError saying why it could not be."""
    if not sys.platform.startswith("linux"):
        raise OSError(errno.ENOSYS, "a command is kept off the network only on Linux")
    arch = _arch()
    if arch not in ARCHES:
        raise OSError(errno.ENOSYS, f"no filter for the {arch} architecture")

    class SockFilter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte), ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]

    class SockFprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(SockFilter))]

    ins = program(arch)
    table = (SockFilter * len(ins))(*[SockFilter(*i) for i in ins])
    prog = SockFprog(len(ins), table)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        e = ctypes.get_errno()
        raise OSError(e, f"no_new_privs could not be set: {os.strerror(e)}")
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.addressof(prog), 0, 0) != 0:
        e = ctypes.get_errno()
        raise OSError(e, f"the filter could not be installed: {os.strerror(e)}")


def check() -> bool:
    """Install the filter here and prove it: no AF_INET or AF_INET6 socket, and still an AF_UNIX one."""
    install()
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            socket.socket(family, socket.SOCK_STREAM).close()
            return False
        except OSError as e:
            if e.errno != errno.EACCES:
                return False
    a, b = socket.socketpair(socket.AF_UNIX)
    a.close()
    b.close()
    return True


def main(argv: list[str]) -> int:
    if argv[:1] == ["--check"]:
        try:
            return 0 if check() else 1
        except OSError as e:
            print(f"no_network: {e.strerror or e}", file=sys.stderr)
            return 1
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv:
        print("usage: no_network.py [--] <command...> | --check", file=sys.stderr)
        return 2
    try:
        install()
    except OSError as e:
        print(f"the command was not run: it could not be kept off the network ({e.strerror or e})", file=sys.stderr)
        return REFUSED
    try:
        os.execv(argv[0], argv)
    except OSError as e:
        print(f"the command could not be started ({e.strerror or e})", file=sys.stderr)
        return 127
    return 127                                          # not reached: execv replaced this process


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

