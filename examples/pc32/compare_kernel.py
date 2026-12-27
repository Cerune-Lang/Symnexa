"""Compare the linked LiseOS kernel with the same object linked by ld.lld."""
import argparse
import subprocess
import tempfile
from pathlib import Path

from compare import HERE, build_images, project_digest, rx_segment


def check(args, folder):
    project = HERE.parents[1]
    digest = project_digest(args, "kernel-code")
    commands = {
        route: [args.cerune, "project", "run", "kernel-code", "--manifest", project / "Cerune.toml",
                "--allow-read", project, "--route", route, "--permissions-sha256", digest]
        for route in ("hir", "mir", "ssa", "vm")
    }
    if args.saved:
        commands.update(build_images(args, folder, "kernel-code"))

    # Read the segments independently. The Cerune program reads the section table.
    reference = (args.build / "lld.elf").read_bytes()
    candidate = (args.build / "liseos.elf").read_bytes()
    left, ref, code = rx_segment(reference)
    right, rx, actual = rx_segment(candidate)
    offset = left - ref[3]
    if offset != right - rx[3] or code != actual:
        raise ValueError("the two linkers disagree on the boot code or entry offset")

    (folder / "lld.elf").write_bytes(reference)

    def expect(image, output):
        (folder / "liseos.elf").write_bytes(image)
        for route, command in commands.items():
            result = subprocess.check_output([*command, "--file-root", folder], timeout=30)
            if result != (output + "\n").encode():
                raise ValueError(f"{route}: expected {output}, got {result!r}")

    expect(candidate, f"Same{{entry: {offset}, size: {len(code)}}}")
    shifted = bytearray(candidate)
    shifted[24:32] = (rx[3] + len(code)).to_bytes(8, "little")
    expect(shifted, "invalid liseos.elf")
    changed = bytearray(candidate)
    changed[rx[2] + len(code) - 1] ^= 1
    expect(changed, f"ByteMismatch{{offset: {len(code) - 1}}}")
    expect(candidate[:44], "invalid liseos.elf")
    print(f"{len(commands)} routes agree: entry +{offset}, {len(code)} code bytes, three negative cases")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cerune", default="cerune")
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--saved", action="store_true", help="also check development Cerune IR and VM images")
    with tempfile.TemporaryDirectory(prefix="symnexa-boot-") as directory:
        check(parser.parse_args(), Path(directory))
