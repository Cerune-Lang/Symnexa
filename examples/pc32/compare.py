"""Compare one ELF64 PC32 relocation against the Rust LiseOS linker."""
import argparse
import json
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEXT_BASE = 0xFFFFFFFF80001000
ROUTES = (("run",), ("run-mir",), ("run-mir", "--ssa"), ("run-vm",))


def assemble(args, source, defines, obj):
    subprocess.run([args.clang, "--target=x86_64-unknown-linux-gnu", *defines,
                    "-c", HERE / source, "-o", obj], check=True)


def rx_segment(image):
    ident, kind, machine, version, entry, phoff, _, _, ehsize, stride, count, *_ = struct.unpack_from(
        "<16sHHIQQQIHHHHHH", image)
    if (ident[:7], kind, machine, version, ehsize, stride) != (b"\x7fELF\x02\x01\x01", 2, 62, 1, 64, 56):
        raise ValueError("expected a little-endian x86-64 ELF64 executable")
    segments = [struct.unpack_from("<II6Q", image, phoff + i * stride) for i in range(count)]
    (rx,) = [segment for segment in segments if segment[:2] == (1, 5)]
    _, _, offset, address, _, size, _, _ = rx
    if offset + size > len(image) or not address <= entry < address + size:
        raise ValueError("entry or executable segment outside image")
    return entry, rx, image[offset:offset + size]


def compare(args, root, case, objects, program, symbol, main_offset, field, displacement, errors=None, image_error=None):
    elf = root / "rust.elf"
    rust = subprocess.run([args.symnexa, "link", "--liseos", "-o", elf, *objects],
                          capture_output=True, encoding="utf-8")
    if errors:
        if rust.returncode == 0 or errors[0] not in rust.stderr or elf.exists():
            raise RuntimeError(f"{case}: expected {errors[0]!r}, got {rust}")
    else:
        rust.check_returncode()
        entry = struct.unpack_from("<Q", elf.read_bytes(), 24)[0]
        if entry != TEXT_BASE + main_offset:
            raise RuntimeError(f"{case}: unexpected Rust entry {entry:#x}")
        # All successful fixtures use an addend of -4. Recover S from P and the displacement
        # and compare it with the symbol address recorded by the Rust linker.
        symbols = subprocess.check_output([args.nm, "-P", elf])
        addresses = [int(row[2], 16) for line in symbols.splitlines()
                   if (row := line.split()) and row[0] == symbol.encode("utf-8")]
        if addresses != [TEXT_BASE + field + displacement + 4]:
            raise RuntimeError(f"{case}: unexpected Rust symbol address {addresses}")
        reference = root / "rust.text"
        subprocess.run([args.objcopy, "-O", "binary", "--only-section=.text", elf, reference], check=True)
        text = reference.read_bytes()
        if text[field:field + 4] != struct.pack("<i", displacement):
            raise RuntimeError(f"{case}: unexpected Rust displacement in {text.hex()}")

    for command, *options in ROUTES:
        files = root / "-".join([command, *options])
        files.mkdir()
        for obj in objects:
            shutil.copyfile(obj, files / obj.name)
        result = subprocess.run([args.cerune, command, HERE / program, *options,
                                 "--file-root", files], check=True, capture_output=True, text=True)
        output = files / "text.bin"
        if errors:
            if result.stdout.splitlines() != errors[1].splitlines() or output.exists():
                raise RuntimeError(f"{case}/{command}: expected rejection, got {result.stdout!r}")
        elif result.stdout.splitlines() != [str(entry), str(displacement)] or output.read_bytes() != text:
            raise RuntimeError(f"{case}/{command}: entry, displacement or text differs: {result.stdout!r}")
        if program == "pair.ceru":
            result = subprocess.run([args.cerune, command, HERE / "pair_exec.ceru", *options,
                                     "--file-root", files], check=True, capture_output=True, text=True)
            image = files / "pair.elf"
            expected_error = errors[1] if errors else image_error
            if expected_error:
                if result.stdout.splitlines() != expected_error.splitlines() or image.exists():
                    raise RuntimeError(f"{case}/{command}: expected image rejection, got {result.stdout!r}")
            else:
                raw = image.read_bytes()
                actual = rx_segment(raw)
                if actual != rx_segment(elf.read_bytes()) or result.stdout.splitlines() != [str(entry), str(displacement)]:
                    raise RuntimeError(f"{case}/{command}: ELF entry, RX header, payload or printed values differ")
                if struct.unpack_from("<H", raw, 56)[0] != 1 or len(raw) != 4096 + len(text):
                    raise RuntimeError(f"{case}/{command}: expected a single code segment")
    if errors:
        print(f"{case}: Rust and all four Cerune routes rejected the input")
    else:
        patch = text[field:field + 4].hex(" ")
        print(f"{case}: entry={entry:#x} {symbol}={addresses[0]:#x} displacement={displacement} "
              f"text_size={len(text)} patch={patch}")


def check_names(args):
    """Change only the name bytes, keeping every ELF offset intact."""
    bad = "invalid UTF-8 in ELF string table"
    japanese = "水鳥".encode()
    composed, decomposed = "éabc".encode(), "e\u0301abc".encode()
    missing = ("unresolved symbol éabc", f"unresolved symbol\n{list(composed)}")
    for label, name, replacements, errors in [
        ("utf8-reference", b"answer", [japanese, japanese], None),
        ("no-normalization", b"answer", [composed, decomposed], missing),
        ("invalid-reference", b"answer", [b"answe\xff"] * 2, (bad, bad)),
        ("invalid-local", b"field", [b"fiel\xff"], (bad, bad)),
        ("invalid-section", b".symtab", [b".symta\xff"], (bad, bad)),
    ]:
        with tempfile.TemporaryDirectory(prefix=f"symnexa-{label}-") as tmp:
            root = Path(tmp)
            objects = [root / "first.o", root / "second.o"]
            assemble(args, "caller.S", [], objects[0])
            assemble(args, "provider.S", [], objects[1])
            # An unrelated export starting with "main" must not become a second entry.
            if label == "utf8-reference":
                provider = objects[1].read_bytes()
                if provider.count(b"shared\0") != 1:
                    raise RuntimeError("expected the shared export")
                objects[1].write_bytes(provider.replace(b"shared\0", b"mainly\0"))
            for obj, replacement in zip(objects, replacements):
                data = obj.read_bytes()
                if len(replacement) > len(name) or data.count(name + b"\0") != 1:
                    raise RuntimeError(f"{label}: unexpected string table in {obj.name}")
                obj.write_bytes(data.replace(name + b"\0", replacement.ljust(len(name) + 1, b"\0")))
            symbol = replacements[0].decode() if not errors else None
            compare(args, root, label, objects, "pair.ceru", symbol, 1, 2, 13, errors)


def check_string_table(args):
    """The byte after the string table may be zero. It cannot terminate a name."""
    with tempfile.TemporaryDirectory(prefix="symnexa-nul-") as tmp:
        root = Path(tmp)
        assemble(args, "caller.S", ["-DREF=answer"], root / "first.o")
        provider = root / "second.o"
        assemble(args, "provider.S", ["-DDEF=answer"], provider)
        data = bytearray(provider.read_bytes())
        table = struct.unpack_from("<Q", data, 40)[0]
        count = struct.unpack_from("<H", data, 60)[0]
        sym, = [at for at in range(table, table + 64 * count, 64)
                if struct.unpack_from("<I", data, at + 4)[0] == 2]
        names = table + 64 * struct.unpack_from("<I", data, sym + 40)[0]
        offset, size = struct.unpack_from("<QQ", data, names + 24)
        start = data.index(b"answer\0", offset, offset + size) - offset
        # Leave the NUL on disk but outside the declared section.
        struct.pack_into("<Q", data, names + 32, start + len(b"answer"))
        provider.write_bytes(data)
        for command, *options in ROUTES:
            result = subprocess.run([args.cerune, command, HERE / "pair.ceru", *options,
                                     "--file-root", root], check=True, capture_output=True, text=True)
            if result.stdout.splitlines() != ["invalid symbol name"] or (root / "text.bin").exists():
                raise RuntimeError(f"{command}: unexpected truncated name result {result.stdout!r}")
        print("string table: all four routes rejected the out-of-section NUL")


def check_file_reads(args):
    """Check the first failing read without ever creating second.o."""
    with tempfile.TemporaryDirectory(prefix="symnexa-read-") as tmp:
        root = Path(tmp)
        obj = root / "caller.o"
        assemble(args, "caller.S", ["-DREF=answer"], obj)
        original = obj.read_bytes()
        table = struct.unpack_from("<Q", original, 40)[0]
        count = struct.unpack_from("<H", original, 60)[0]
        no_names = bytearray(original)
        struct.pack_into("<H", no_names, 62, 0)
        huge_offset = bytearray(original)
        struct.pack_into("<Q", huge_offset, 40, (1 << 64) - 1)
        cases = [
            ("short", original[:63], 1, None, b"expected x86-64 little-endian ET_REL\n"),
            ("short-table", original[:table + 64 * count - 1], 1, None, b"invalid section table\n"),
            ("no-name-table", no_names, 1, None, b"invalid section name table\n"),
            ("huge-offset", huge_offset, 1, None, b"invalid section table\n"),
            ("at-limit", original.ljust(65536, b"\0"), 2, "not-found", b""),
            ("too-long", original.ljust(65537, b"\0"), 1, "limit-exceeded", b""),
        ]
        for label, data, reads, reason, expected in cases:
            reference = None
            for route, *options in ROUTES:
                for traced in (False, True):
                    directory = root / f"{label}-{'-'.join([route, *options])}-{traced}"
                    directory.mkdir()
                    first = directory / "first.o"
                    first.write_bytes(data)
                    history = directory.with_suffix(".jsonl")
                    program = [args.cerune, route, HERE / "pair.ceru", *options,
                               "--file-root", directory, "--diagnostic-format", "runtime-v1"]
                    if traced:
                        program.extend(["--trace", history])
                    run = subprocess.run(program, capture_output=True, timeout=30)
                    observed = (run.returncode, run.stdout, run.stderr)
                    if reference is None:
                        reference = observed
                    if observed != reference or list(directory.iterdir()) != [first] or first.read_bytes() != data:
                        raise RuntimeError(f"{directory.name}: output, diagnostic or files changed")
                    if reason:
                        if run.returncode == 0 or run.stdout != expected or f"code={reason}".encode() not in run.stderr:
                            raise RuntimeError(f"{directory.name}: expected {reason}")
                    elif observed != (0, expected, b""):
                        raise RuntimeError(f"{directory.name}: expected an invalid object")
                    if not traced:
                        continue
                    rows = [json.loads(line) for line in history.read_bytes().splitlines()]
                    calls = [r for r in rows if r["event"] == "call" and r["function"].endswith("_read_bytes")]
                    if len(calls) != reads:
                        raise RuntimeError(f"{directory.name}: expected {reads} reads")
                    replay = json.loads(subprocess.check_output(
                        [args.cerune, "debug-trace", history], timeout=30))
                    if replay["recording"] != "complete":
                        raise RuntimeError(f"{directory.name}: incomplete trace")
                    if reason:
                        stop = replay["event"]
                        position = f"node={stop['node']} file={stop['file']} bytes={stop['start']}..{stop['end']}"
                        if (stop["event"], stop["operation"], stop["code"]) != ("stop", "read-bytes", reason) or (
                            position.encode() not in run.stderr or replay["calls"][0]["seq"] != calls[-1]["seq"]
                        ):
                            raise RuntimeError(f"{directory.name}: wrong stop or caller")
            print(f"{label}: {reads} read(s), {reason or 'invalid ELF'}, four routes with and without tracing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cerune", required=True)
    parser.add_argument("--symnexa", required=True)
    parser.add_argument("--clang", default="clang")
    parser.add_argument("--objcopy", default="objcopy")
    parser.add_argument("--nm", default="nm")
    args = parser.parse_args()
    check_names(args)
    check_string_table(args)
    check_file_reads(args)
    for case, defines, main_offset, field, displacement in [
        ("forward", [], 1, 2, 2),
        ("backward", ["-DBACKWARD"], 2, 3, -7),
        ("rodata", ["-DRODATA"], 1, 2, 4109),
        ("rodata-page-end", ["-DRODATA", "-DTEXT_SIZE=4096"], 1, 2, 4109),
        ("rodata-next-page", ["-DRODATA", "-DTEXT_SIZE=4097"], 1, 2, 8205),
        ("rodata-overflow", ["-DRODATA", "-DPLACEMENT_OVERFLOW"], 1, 2, None),
        ("overflow", ["-DOVERFLOW"], 1, 2, None),
        ("underflow", ["-DBACKWARD", "-DUNDERFLOW"], 2, 3, None),
    ]:
        with tempfile.TemporaryDirectory(prefix=f"symnexa-{case}-") as tmp:
            root = Path(tmp)
            obj = root / "input.o"
            assemble(args, "input.S", defines, obj)
            errors = ("32-bit relocation overflow", "PC32 overflow") if displacement is None else None
            compare(args, root, case, [obj], "apply.ceru", "anchor", main_offset, field, displacement, errors)

    missing = ("unresolved symbol answer", f"unresolved symbol\n{list(b'answer')}")
    duplicate = ("duplicate global symbol: shared", f"duplicate global symbol\n{list(b'shared')}")
    for case, reverse, reference, definition, flags, errors in [
        ("external", False, "answer", "answer", [], None),
        ("reversed", True, "other_symbol", "other_symbol", [], None),
        ("extra-data", False, "answer", "answer", ["-DEXTRA_DATA"], None),
        ("weak", False, "answer", "answer", ["-DWEAK"], None),
        ("missing", False, "answer", "answer_extra", [], missing),
        ("local", False, "answer", "answer", ["-DLOCAL"], missing),
        ("duplicate", False, "answer", "answer", ["-DDUPLICATE"], duplicate),
    ]:
        with tempfile.TemporaryDirectory(prefix=f"symnexa-{case}-") as tmp:
            root = Path(tmp)
            first, second = root / "first.o", root / "second.o"
            caller, provider = (second, first) if reverse else (first, second)
            assemble(args, "caller.S", [f"-DREF={reference}", *flags], caller)
            assemble(args, "provider.S", [f"-DDEF={definition}", *flags], provider)
            main_offset, field, displacement = (9, 10, -11) if reverse else (1, 2, 13)
            compare(args, root, case, [first, second], "pair.ceru", reference,
                    main_offset, field, displacement, errors,
                    image_error="expected only text in the load image" if case == "extra-data" else None)


if __name__ == "__main__":
    main()
