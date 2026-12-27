# Compare two linkers on the LiseOS kernel

[日本語](liseos.ja.md) · [Documentation](../README.md)

[LiseOS](https://github.com/Cerune-Lang/LiseOS) uses `ld.lld` for its usual build. Symnexa CI links the same `kernel.o` with its Rust linker, [compares the executables in Cerune](../../examples/pc32/kernel_code.ceru), then boots the Symnexa output in QEMU and checks that GDB reaches `main`.

## What to compare

We built the loop in [LiseOS 62f8461](https://github.com/Cerune-Lang/LiseOS/tree/62f84619cc413decc2232e8d6214e10a5566d276) with Cerune v0.12.0 on Windows.

| Linker | Start of code | Entry address | Entry offset in bytes |
| --- | --- | --- | ---: |
| ld.lld | `0xffffffff80000000` | `0xffffffff80000050` | 80 |
| Symnexa | `0xffffffff80001000` | `0xffffffff80001050` | 80 |

[Symnexa](../../src/link.rs) reserves the first 4 KiB for headers and starts the code on the next page. All 117 bytes of code matched in this example. For programs with embedded absolute addresses, check relocation calculations and their targets as well.

## Run the comparison

Install the [LiseOS build tools](https://github.com/Cerune-Lang/LiseOS/blob/main/README.en.md) and Cerune v0.12.0 on Linux or WSL. Place both repositories in the same parent directory and run these commands in Symnexa. Save any previous LiseOS build artifacts you want to keep before reusing its `build` directory.

```sh
bash ../LiseOS/scripts/build.sh
cp ../LiseOS/build/liseos.elf ../LiseOS/build/lld.elf
cargo run --locked -- link --liseos -o ../LiseOS/build/liseos.elf ../LiseOS/build/kernel.o
python3 ../LiseOS/scripts/audit_elf.py --kernel ../LiseOS/build/liseos.elf
python3 -B examples/pc32/compare_kernel.py --build ../LiseOS/build
bash scripts/liseos-smoke.sh
```

The [test](../../examples/pc32/compare_kernel.py) reads the executable segment from the program headers. Cerune reads code via the section table. The test covers the current kernel with one executable section occupying the executable segment. The app has read access to copies of `lld.elf` and `liseos.elf`. It checks the original pair, an entry immediately past the code, a change to the last code byte and a truncated file on HIR, MIR, SSA and VM.

Each input is limited to 65,536 bytes. To compare saved IR and VM images with a development compiler, add `--cerune <executable> --saved` to the comparison command.

The [boot test](../../scripts/liseos-smoke.sh) puts the Symnexa executable directly into the ISO. Run `bash scripts/iso.sh` in LiseOS to restore its usual build.

[Linker implementation](../design/linking.en.md)
