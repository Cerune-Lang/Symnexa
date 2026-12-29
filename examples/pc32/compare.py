"""Compare Cerune ELF and COFF observations with nm and PC32 results with the Rust linker."""
import argparse
import json
import re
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


def project_digest(args, target):
    project = HERE.parents[1]
    manifest = project / "Cerune.toml"
    plan = subprocess.check_output([args.cerune, "project", "plan", target,
                                    "--manifest", manifest, "--json"], timeout=30)
    grants = json.loads(plan)["run_permissions"]
    digest = grants.pop("sha256")
    inputs, outputs = {
        "origins": (["input.o"], []),
        "kernel-code": (["liseos.elf", "lld.elf"], []),
        "apply": (["input.o"], ["text.bin"]),
        "pair": (["first.o", "second.o"], ["text.bin"]),
        "pair-exec": (["first.o", "second.o"], ["pair.elf"]),
    }[target]
    if grants != {"file-create": outputs, "file-read": inputs,
                  "process-targets": [], "tcp-targets": []}:
        raise RuntimeError(f"{target}: unexpected permissions")
    return digest


def build_images(args, directory, target, *, limits=()):
    project = HERE.parents[1]
    manifest = project / "Cerune.toml"
    digest = project_digest(args, target)
    commands = {}
    for fmt in ("ir", "vm"):
        image = directory / f"{target}.{fmt}"
        subprocess.run([args.cerune, "project", "build", fmt, target, "--manifest", manifest,
                        "--allow-read", project, "--include-sources", *limits, "-o", image], check=True, timeout=60)
        commands[f"saved-{fmt}"] = [args.cerune, "run-image", fmt, image, "--manifest", manifest,
                                    "--target", target, "--permissions-sha256", digest]
    return commands


def compare(args, root, case, objects, program, symbol, main_offset, field, displacement,
            errors=None, image_error=None, *, saved=None):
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

    # A separate directory per route keeps the create-only writes independent.
    # Compare each application's trace to its own HIR run on the same objects.
    traces = {}
    expected_elf = None

    def execute(label, files, name, command):
        trace = root / f"{label}-{name}.jsonl"
        options = ["--trace", trace] if saved else []
        result = subprocess.run([*command, "--file-root", files, *options], check=True,
                                capture_output=True, text=True, timeout=60)
        if result.stderr:
            raise RuntimeError(f"{case}/{label}/{name}: unexpected diagnostic: {result.stderr!r}")
        if saved:
            events = trace.read_bytes()
            if not events or events != traces.setdefault(name, events):
                raise RuntimeError(f"{case}/{label}/{name}: execution trace differs from HIR")
        return result.stdout.splitlines()

    routes = {}
    programs = (program, "pair_exec.ceru") if program == "pair.ceru" else (program,)
    for command, *options in ROUTES:
        label = "-".join([command, *options])
        routes[label] = {name: [args.cerune, command, HERE / name, *options]
                         for name in programs}
    if saved:
        for name, commands in saved.items():
            for label, command in commands.items():
                routes.setdefault(label, {})[name] = command

    for label, commands in routes.items():
        files = root / label
        files.mkdir()
        for obj in objects:
            shutil.copyfile(obj, files / obj.name)
        lines = execute(label, files, program, commands[program])
        output = files / "text.bin"
        if errors:
            if lines != errors[1].splitlines() or output.exists():
                raise RuntimeError(f"{case}/{label}: expected rejection, got {lines!r}")
        elif lines != [str(entry), str(displacement)] or output.read_bytes() != text:
            raise RuntimeError(f"{case}/{label}: entry, displacement or text differs: {lines!r}")
        if program == "pair.ceru":
            lines = execute(label, files, "pair_exec.ceru", commands["pair_exec.ceru"])
            image = files / "pair.elf"
            expected_error = errors[1] if errors else image_error
            if expected_error:
                if lines != expected_error.splitlines() or image.exists():
                    raise RuntimeError(f"{case}/{label}: expected image rejection, got {lines!r}")
            else:
                raw = image.read_bytes()
                if expected_elf is None:
                    expected_elf = raw
                elif raw != expected_elf:
                    raise RuntimeError(f"{case}/{label}: ELF bytes differ from HIR")
                actual = rx_segment(raw)
                if actual != rx_segment(elf.read_bytes()) or lines != [str(entry), str(displacement)]:
                    raise RuntimeError(f"{case}/{label}: ELF entry, RX header, payload or printed values differ")
                if struct.unpack_from("<H", raw, 56)[0] != 1 or len(raw) != 4096 + len(text):
                    raise RuntimeError(f"{case}/{label}: expected a single code segment")
        for obj in objects:
            if (files / obj.name).read_bytes() != obj.read_bytes():
                raise RuntimeError(f"{case}/{label}: input {obj.name} changed")
    if errors:
        print(f"{case}: Rust and all {len(routes)} Cerune routes rejected the input")
    else:
        patch = text[field:field + 4].hex(" ")
        print(f"{case}: entry={entry:#x} {symbol}={addresses[0]:#x} displacement={displacement} "
              f"text_size={len(text)} patch={patch}")


def check_plt32(args, folder, saved):
    """Compare both orders of a tail jump and a provider with an empty RELA table."""

    def rela(blob):
        table = struct.unpack_from("<Q", blob, 40)[0]
        count = struct.unpack_from("<H", blob, 60)[0]
        row, = (at for at in range(table, table + 64 * count, 64)
                if struct.unpack_from("<I", blob, at + 4)[0] == 4)
        return row

    if folder is not None:
        caller, provider = [(folder / name).read_bytes() for name in ("first.o", "second.o")]
    else:
        def obj(source):
            return subprocess.check_output(
                [args.clang, "--target=x86_64-unknown-linux-gnu", "-c", "-x", "assembler", "-", "-o", "-"],
                input=b".text\n.balign 16\n" + source)

        caller = obj(b".globl main\nmain:\n jmp ribune_answer\n")
        # Clang omits an empty table. Request a row and set the table size
        # to zero, retaining its link, target section, offset and stride.
        provider = bytearray(obj(b".globl ribune_answer\nribune_answer:\n"
                                 b" movabsq $37, %rax\n jmp 1f\n movabsq $1, %rax\n1: retq\n"
                                 b".reloc ribune_answer, R_X86_64_PC32, ribune_answer-4\n"))
        struct.pack_into("<Q", provider, rela(provider) + 32, 0)

    offset, size = struct.unpack_from("<QQ", caller, rela(caller) + 24)
    if size != 24 or struct.unpack_from("<I", caller, offset + 8)[0] != 4:
        raise RuntimeError("expected one PLT32 relocation in the caller")
    if struct.unpack_from("<Q", provider, rela(provider) + 32)[0] != 0:
        raise RuntimeError("expected an empty RELA table in the definition")

    def pair(case, inputs, entry=0, field=1, displacement=11, errors=None):
        with tempfile.TemporaryDirectory(prefix="symnexa-plt32-") as tmp:
            root = Path(tmp)
            paths = [root / "first.o", root / "second.o"]
            for path, blob in zip(paths, inputs):
                path.write_bytes(blob)
            compare(args, root, case, paths, "pair.ceru", "ribune_answer", entry, field, displacement, errors,
                    saved=saved)

    pair("plt32", [caller, provider])
    pair("plt32-reversed", [provider, caller], 32, 33, -37)
    broken = bytearray(provider)
    struct.pack_into("<Q", broken, rela(provider) + 56, 0)
    pair("empty-bad-stride", [caller, broken],
         errors=("invalid RELA entries", "invalid RELA table for text"))
    unsupported = bytearray(caller)
    struct.pack_into("<I", unsupported, offset + 8, 3)
    pair("unsupported-kind", [unsupported, provider],
         errors=("unsupported x86-64 relocation type 3", "expected R_X86_64_PC32 or R_X86_64_PLT32"))
    count_error = "expected one relocation across two objects"
    pair("two-references", [caller, caller], errors=("duplicate global symbol: main", count_error))
    pair("no-reference", [provider, provider], errors=("duplicate global symbol: ribune_answer", count_error))


def check_names(args, saved):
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
            compare(args, root, label, objects, "pair.ceru", symbol, 1, 2, 13, errors, saved=saved)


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


def origin_reference(nm, obj, annotated, base=0):
    """nm -p keeps symbol order, including names sharing an offset."""
    rows = [line.split() for line in subprocess.check_output([nm, "-p", "-P", obj]).splitlines()]
    labels = {}
    source_positions, mir_positions = set(), set()
    source = mir = length = 0
    for name, kind, *fields in rows:
        if kind.lower() != b"t":
            continue
        offset = int(fields[0], 16) - base
        if re.match(rb"cerune_origin_n[0-9]", name):
            source += 1
            source_positions.add(offset)
        elif re.match(rb"cerune_origin_mir_.", name):
            mir += 1
            mir_positions.add(offset)
        else:
            continue
        length += len(name)
        labels.setdefault(offset, []).append(name.decode("ascii"))
    sizes = [len(names) for names in labels.values()]
    if annotated and (not source or not mir or max(sizes) < 2):
        raise RuntimeError("expected source and MIR labels, including a shared position")
    if not annotated and labels:
        raise RuntimeError("unexpected labels without --annotate-origins")
    position = max(labels, key=lambda p: len(labels[p]), default=0)
    summary = (f"{{symbols: {len(rows)}, name_bytes: {sum(len(row[0]) for row in rows)}, "
               f"source: {source}, mir: {mir}, origin_bytes: {length}, positions: {len(labels)}, "
               f"shared: {sum(size > 1 for size in sizes)}, max_at_one: {max(sizes, default=0)}}}")
    kinds = (f"{{source_only: {len(source_positions - mir_positions)}, "
             f"mir_only: {len(mir_positions - source_positions)}, "
             f"both: {len(source_positions & mir_positions)}}}")
    return position, labels.get(position, []), summary, kinds


def check_coff_origins(args, source, obj, verify, reject_link):
    for label, flags in [("plain", []), ("ssa", ["--ssa", "--annotate-origins"]),
                         ("mir", ["--annotate-origins"])]:
        obj.unlink(missing_ok=True)
        subprocess.run([args.cerune, "emit-obj", source, "--target", "x86_64-pc-windows-msvc",
                        *flags, "-o", obj], check=True)
        pos, aliases, stats, kinds = origin_reference(args.nm, obj, bool(flags))
        verify(f"COFF {label}", [str(pos)], [*aliases, stats])
        verify(f"COFF {label} kinds", ["--by-kind", str(pos)], [*aliases, kinds, stats])
        print(f"COFF {label}: {len(aliases)} names at {pos}, routes match nm")
    reject_link("expected x86-64 little-endian ET_REL")
    raw = obj.read_bytes()
    table, count = struct.unpack_from("<II", raw, 8)
    strings = table + count * 18
    rows = range(table, strings, 18)
    # An eight-byte inline name has no terminator. The next byte is the symbol value.
    main, = [at for at in rows if raw[at:at + 8] == b"main\0\0\0\0"]
    edited = bytearray(raw)
    edited[main:main + 8] = b"eightchr"
    obj.write_bytes(edited)
    offset, names, summary, _ = origin_reference(args.nm, obj, True)
    verify("COFF eight-byte name", [str(offset)], [*names, summary])

    # Corrupt a late alias to check that no earlier name reaches stdout on failure.
    wanted = aliases[-1].encode("ascii") + b"\0"
    row, = [at for at in rows if raw[at:at + 4] == bytes(4)
            and raw.startswith(wanted, strings + struct.unpack_from("<I", raw, at + 4)[0])]
    text_size = struct.unpack_from("<I", raw, 20 + 16)[0]
    for label, at, fmt, value, error in [
        ("count", 12, "I", 0xffffffff, "invalid COFF tables"),
        ("table in headers", 8, "I", 20, "invalid COFF tables"),
        ("overlapping section", 60 + 20, "I", 0, "invalid COFF tables"),
        ("short string table", strings, "I", 3, "invalid COFF tables"),
        ("name in size word", row + 4, "I", 3, "invalid symbol table"),
        ("name past end", row + 4, "I", len(raw) - strings, "invalid symbol table"),
        ("section", row + 12, "H", 65535, "invalid symbol table"),
        ("auxiliary row", row + 17, "B", 1, "invalid symbol table"),
        ("unterminated name", len(raw) - 1, "B", 65, "invalid symbol table"),
        ("invalid utf8", raw.index(wanted), "B", 255, "invalid symbol table"),
        ("outside code", row + 8, "I", text_size + 1, "symbol outside text"),
    ]:
        broken = bytearray(raw)
        struct.pack_into("<" + fmt, broken, at, value)
        obj.write_bytes(broken)
        verify(f"COFF {label}", [str(pos)], [error])


def check_origins(args):
    project = HERE.parents[1]
    manifest = project / "Cerune.toml"
    digest = project_digest(args, "origins")
    saved = {}
    checked = 0

    with tempfile.TemporaryDirectory(prefix="symnexa-origins-") as tmp:
        root = Path(tmp)
        source = root / "value.ceru"
        source.write_bytes(b"print(7 * 8);\n")
        files = root / "files"
        files.mkdir()
        obj = files / "input.o"

        def verify(case, options, expected, *, heap=None, failure=None):
            nonlocal checked
            reference = None
            events = None
            limits = [] if heap is None else ["--array-heap-limit", str(heap)]
            before = obj.read_bytes()
            routes = {
                route: [args.cerune, "project", "run", "origins", "--manifest", manifest,
                        "--allow-read", project, "--route", route, "--permissions-sha256", digest, *limits]
                for route in ("hir", "mir", "ssa", "vm")
            }
            if args.saved_origins:
                # The array limit belongs to the saved program, not the replay command.
                if heap not in saved:
                    directory = root / f"images-{heap}"
                    directory.mkdir()
                    saved[heap] = build_images(args, directory, "origins", limits=limits)
                routes.update(saved[heap])
            for route, command in routes.items():
                trace = root / f"{checked}-{route}.jsonl"
                flags = []
                if args.saved_origins:
                    # Reading the annotated tables can exceed the CLI default of 4096 events.
                    flags = ["--trace", trace, "--trace-event-limit", "65536",
                             "--trace-byte-limit", "16777216"]
                run = subprocess.run([*command, "--file-root", files, *flags, "--", *options],
                                     capture_output=True, text=True, timeout=60)
                if run.stdout.splitlines() != expected or run.returncode != int(failure is not None):
                    raise RuntimeError(f"{case}/{route}: expected {expected}, got {run}")
                if failure is None:
                    if run.stderr:
                        raise RuntimeError(f"{case}/{route}: {run.stderr}")
                else:
                    phase, code, limit, transferred = failure
                    prefix = f"cerune: file-v1 operation=read-bytes phase={phase} code={code} limit={limit} "
                    # The VM may also describe the bytecode instruction after the source span.
                    diagnostic = run.stderr.partition(" at ")[0]
                    if (not diagnostic.startswith(prefix) or f" transferred={transferred} " not in diagnostic
                            or not re.search(r" node=\d+ file=\d+ bytes=\d+\.\.\d+$", diagnostic)
                            or (reference is not None and diagnostic != reference)):
                        raise RuntimeError(f"{case}/{route}: unexpected stop {run.stderr}")
                    reference = diagnostic
                if args.saved_origins:
                    current = trace.read_bytes()
                    end = json.loads(current.rstrip().rsplit(b"\n", 1)[-1])
                    if end.get("event") != "end" or end.get("status") != "complete":
                        raise RuntimeError(f"{case}/{route}: incomplete trace: {end.get('status')}")
                    if events is not None and current != events:
                        raise RuntimeError(f"{case}/{route}: execution trace differs from HIR")
                    events = current
                    trace.unlink()
                if list(files.iterdir()) != [obj] or obj.read_bytes() != before:
                    raise RuntimeError(f"{case}/{route}: changed input directory")
            checked += 1

        for label, flags in [("plain", []), ("ssa", ["--ssa", "--annotate-origins"]),
                             ("mir", ["--annotate-origins"])]:
            obj.unlink(missing_ok=True)
            subprocess.run([args.cerune, "emit-obj", source, "--target", "x86_64-unknown-linux-gnu",
                            *flags, "-o", obj], check=True)
            offset, names, summary, kinds = origin_reference(args.nm, obj, bool(flags))
            verify(label, [str(offset)], [*names, summary])
            verify(f"{label} kinds", ["--by-kind"], [kinds, summary])
            print(f"{label}: {len(names)} names at {offset}, routes match nm")

        raw = obj.read_bytes()
        verify("exact read", ["--max-bytes", str(len(raw))], [summary])
        verify("kinds with limit and offset", ["--max-bytes", str(len(raw)), "--by-kind", str(offset)],
               [*names, kinds, summary])
        verify("duplicate option", ["--by-kind", "--by-kind"], ["expected a decimal text offset"])
        verify("negative", ["-1"], ["expected a decimal text offset"])
        for value in ("0", "-1", "9223372036854775808"):
            verify(f"invalid size {value}", ["--max-bytes", value], ["expected a positive i64 for --max-bytes"])
        # A small heap exercises large limits without allocating a large fixture.
        for limit in (67108865, 2147483647):
            verify(f"reserve {limit}", ["--max-bytes", str(limit)], [], heap=65536,
                   failure=("reserve", "budget-exceeded", limit, 0))
        verify("file limit", ["--max-bytes", "2147483648"], [],
               failure=("validate", "invalid-limit", 2147483648, 0))
        verify("short by one", ["--max-bytes", str(len(raw) - 1)], [],
               failure=("read", "limit-exceeded", len(raw) - 1, len(raw)))
        verify("past text", ["9223372036854775807"], ["offset outside text"])
        def reject_link(reason):
            before = obj.read_bytes()
            for route, *options in ROUTES:
                run = subprocess.run([args.cerune, route, HERE / "apply.ceru", *options, "--file-root", files],
                                     check=True, capture_output=True, text=True, timeout=60)
                if (run.stdout.splitlines() != [reason] or run.stderr
                        or list(files.iterdir()) != [obj] or obj.read_bytes() != before):
                    raise RuntimeError(f"{route}: unexpected link result {run}")

        reject_link("expected one relocation into text")

        # A name containing a line break must not print even the preceding valid aliases.
        last = names[-1].encode("ascii")
        if raw.count(last + b"\0") != 1:
            raise RuntimeError("expected one copy of the selected name")
        obj.write_bytes(raw.replace(last + b"\0", last[:-1] + b"\n\0"))
        verify("invalid alias", [str(offset)], ["invalid origin name"])
        verify("invalid alias with kinds", ["--by-kind", str(offset)], ["invalid origin name"])
        table = struct.unpack_from("<Q", raw, 40)[0]
        count = struct.unpack_from("<H", raw, 60)[0]
        sections = range(table, table + 64 * count, 64)
        rela, = [at for at in sections if struct.unpack_from("<I", raw, at + 4)[0] == 4]
        symtab, = [at for at in sections if struct.unpack_from("<I", raw, at + 4)[0] == 2]
        code, = [at for at in sections if struct.unpack_from("<Q", raw, at + 8)[0] & 6 == 6]
        end = struct.unpack_from("<Q", raw, code + 32)[0]
        start, length = struct.unpack_from("<QQ", raw, symtab + 24)
        names_index = struct.unpack_from("<I", raw, symtab + 40)[0]
        strings = struct.unpack_from("<Q", raw, table + 64 * names_index + 24)[0]
        # Labels can share the position just past the last instruction. Exercise list growth.
        moved = bytearray(raw)
        aliases = []
        for row in range(start, start + length, 24):
            name_at = strings + struct.unpack_from("<I", raw, row)[0]
            if raw.startswith(b"cerune_origin_", name_at):
                aliases.append(row)
                struct.pack_into("<Q", moved, row + 8, end)
        obj.write_bytes(moved)
        position, all_names, stats, kinds = origin_reference(args.nm, obj, True)
        if position != end or len(all_names) <= 4 or len(all_names) != len(aliases):
            raise RuntimeError("expected more than four aliases at the end of the code")
        verify("shared end", [str(end)], [*all_names, stats])
        verify("kinds at end", ["--by-kind"], [kinds, stats])
        struct.pack_into("<Q", moved, aliases[-1] + 8, end + 1)
        obj.write_bytes(moved)
        verify("past end", [str(end)], ["symbol outside text"])

        # The freestanding LiseOS kernel has a RELA header with zero rows.
        empty = bytearray(raw)
        struct.pack_into("<Q", empty, rela + 32, 0)
        obj.write_bytes(empty)
        verify("empty RELA", [str(offset)], [*names, summary])
        reject_link("expected one relocation into text")
        struct.pack_into("<Q", empty, rela + 56, 0)
        obj.write_bytes(empty)
        verify("empty RELA without stride", [], ["invalid RELA table for text"])

        partial = bytearray(raw)
        size = struct.unpack_from("<Q", partial, rela + 32)[0]
        struct.pack_into("<Q", partial, rela + 32, size - 1)
        obj.write_bytes(partial)
        verify("incomplete RELA", [], ["invalid RELA table for text"])

        # Two local labels share main's first byte. The linked values are high virtual addresses.
        assemble(args, "input.S", ["-DORIGINS"], obj)
        pos, aliases, summary, kinds = origin_reference(args.nm, obj, True)
        if pos != 1 or len(aliases) != 2:
            raise RuntimeError("expected both labels one byte into text")
        verify("before link", [str(pos)], [*aliases, summary])
        verify("kinds before link", ["--by-kind"], [kinds, summary])
        image = root / "linked.elf"
        subprocess.run([args.symnexa, "link", "--liseos", "-o", image, obj], check=True)
        linked = image.read_bytes()
        entry, rx, _ = rx_segment(linked)
        if entry != TEXT_BASE + pos or rx[3] != TEXT_BASE:
            raise RuntimeError("unexpected placement of main")
        obj.write_bytes(linked)
        offset, names, stats, kinds = origin_reference(args.nm, obj, True, TEXT_BASE)
        if (offset, names) != (pos, aliases):
            raise RuntimeError("link changed the order or offset of local labels")
        verify("after link", [str(pos)], [*aliases, stats])
        verify("kinds after link", ["--by-kind"], [kinds, stats])
        reject_link("expected x86-64 little-endian ET_REL")
        print(f"linked: {len(names)} labels at text+{pos}, routes match nm before and after")

        table = struct.unpack_from("<Q", linked, 40)[0]
        count = struct.unpack_from("<H", linked, 60)[0]
        code, = [at for at in range(table, table + 64 * count, 64)
                 if struct.unpack_from("<Q", linked, at + 8)[0] & 6 == 6]
        for base, error in [(TEXT_BASE + pos + 1, "symbol outside text"),
                            (2**64 - 1, "text address overflow")]:
            invalid = bytearray(linked)
            struct.pack_into("<Q", invalid, code + 16, base)
            obj.write_bytes(invalid)
            verify(error, [str(pos)], [error])

        check_coff_origins(args, source, obj, verify, reject_link)

        # The symbol count chooses the field width. Fill the top field of a
        # word, cross to the next word and include the label at the text end.
        for offsets in ([15] * 15, [12] * 16, [0, 14, 15, 15, 16, 16, 16, 4096],
                        [0, 0, 1, 1] + [7] * 27 + [8], [7] * 255, [6] * 8 + [7] * 247 + [8]):
            lines = [".text"]
            previous = 0
            for i, at in enumerate(offsets):
                if at > previous:
                    lines.append(f".zero {at - previous}")
                # At offsets 0 and 1, same-kind duplicates count as shared but not both.
                # With 32 rows, the MIR bit for offset 7 is bit 63 and offset 8 starts a word.
                prefix = "mir_" if at == 1 or (at > 1 and i % 2) else "n"
                lines.append(f"cerune_origin_{prefix}{i}:")
                previous = at
            subprocess.run([args.clang, "--target=x86_64-unknown-linux-gnu",
                            "-x", "assembler", "-c", "-", "-o", obj],
                           input=("\n".join(lines) + "\n").encode("ascii"), check=True)
            offset, names, summary, kinds = origin_reference(args.nm, obj, True)
            # 512 KiB is reserved for input. A table with one i64 per byte
            # of the 4096-byte text would exceed the 16 KiB left for arrays.
            verify(f"{len(offsets)} rows", [str(offset)], [*names, summary], heap=528 * 1024)
            verify(f"{len(offsets)} rows by kind", ["--by-kind"], [kinds, summary], heap=528 * 1024)
            print(f"{len(offsets)} rows: {len(names)} names at {offset}, routes match nm")

        if args.saved_origins:
            print(f"origins: {checked} cases matched outputs and traces on six routes, "
                  f"{len(saved)} array limits")


def check_apply(args, saved):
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
            compare(args, root, case, [obj], "apply.ceru", "anchor", main_offset, field, displacement, errors,
                    saved=saved)

    if saved:
        print("apply: saved IR and VM matched all eight cases")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cerune", required=True)
    parser.add_argument("--symnexa", required=True)
    parser.add_argument("--clang", default="clang")
    parser.add_argument("--objcopy", default="objcopy")
    parser.add_argument("--nm", default="nm")
    parser.add_argument("--sashimi-objects", type=Path, help="directory with Sashimi first.o and second.o")
    parser.add_argument("--saved-apply", action="store_true",
                        help="also compare saved IR and VM for apply with a development build of Cerune")
    parser.add_argument("--saved-pair", action="store_true",
                        help="also compare saved IR and VM for pair and pair-exec")
    parser.add_argument("--saved-origins", action="store_true",
                        help="also compare saved IR and VM for origins with each array limit")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="symnexa-images-") as tmp:
        directory = Path(tmp)
        saved = {}
        if args.saved_pair:
            saved["pair.ceru"] = build_images(args, directory, "pair")
            saved["pair_exec.ceru"] = build_images(args, directory, "pair-exec")
        check_plt32(args, args.sashimi_objects, saved)
        check_names(args, saved)
        check_external(args, saved)
        if saved:
            print("pair and pair-exec: saved IR and VM matched outputs and traces")
        apply = {"apply.ceru": build_images(args, directory, "apply")} if args.saved_apply else {}
        check_apply(args, apply)

    check_origins(args)
    check_string_table(args)
    check_file_reads(args)


def check_external(args, saved):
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
                    image_error="expected only text in the load image" if case == "extra-data" else None,
                    saved=saved)


if __name__ == "__main__":
    main()
