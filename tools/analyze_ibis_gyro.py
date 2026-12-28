#!/usr/bin/env python3
"""Static analyzer for Sony A7R3 (FW 3.10) av-cam.bin Bonobo / IBIS gyro telemetry."""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs

BASE = 0x635C6000


def get_cstr(blob: bytes, file_off: int, maxlen: int = 1000) -> str:
    end = blob.find(b"\x00", file_off, file_off + maxlen)
    if end == -1:
        end = file_off + maxlen
    return blob[file_off:end].decode("ascii", "replace")


def dump_range(blob: bytes, md: Cs, title: str, start_va: int, size: int) -> None:
    print(f"\n================ {title} ({hex(start_va)}..{hex(start_va + size)}) ================")
    off = start_va - BASE
    for ins in md.disasm(blob[off : off + size], start_va):
        extra = ""
        if ins.mnemonic in ("ldr", "ldr.w") and "[pc, #" in ins.op_str:
            disp = int(ins.op_str.split("#")[1].split("]")[0], 0)
            lit_va = ((ins.address + 4) & ~3) + disp
            lit_off = lit_va - BASE
            if 0 <= lit_off <= len(blob) - 4:
                val = struct.unpack_from("<I", blob, lit_off)[0]
                extra = f"  ; lit@{hex(lit_va)} = 0x{val:08x}"
        print(f"  0x{ins.address:08x}:  {ins.mnemonic:<8s} {ins.op_str}{extra}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--avcam", type=Path, required=True, help="Path to user-extracted A7R3 FW 3.10 av-cam.bin")
    args = ap.parse_args()
    blob = args.avcam.read_bytes()
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    md.skipdata = True

    print("=== Bonobo / GInv telemetry format strings ===")
    for label, foff in (("0x63ef628b", 0x93028B), ("0x63ef7157", 0x931157)):
        print(f"\n{label}:", repr(get_cstr(blob, foff)))

    dump_range(blob, md, "Bonobo BNB3 Pitch/Yaw/Roll getters", 0x63D03958, 0x60)
    dump_range(blob, md, "Bonobo 16-slot 60 Hz gyro ring writer", 0x63867F48, 0x98)
    dump_range(blob, md, "Bonobo 16-slot gyro ring getter", 0x63867FFC, 0x90)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
