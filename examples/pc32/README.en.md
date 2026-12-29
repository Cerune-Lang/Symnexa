# Compare the four bytes written by a relocation

[日本語](README.md)

## Compute the displacement

Suppose the target is at offset 19, the field starts at offset 2, and the addend is −4. Both offsets start at zero.

```text
target − field    addend     signed 32-bit value     little-endian bytes
    19 − 2       + (−4)    →        13             →    0d 00 00 00
```

Pass the difference `17` and the addend `-4` to [pc32::encode](lib/pc32.ceru). It returns the displacement and its four bytes, or `Overflow` if the result is outside the signed 32-bit range. The [test](field_test.ceru) covers positive and negative displacements, both limits and their immediate neighbors, and extreme 64-bit operands. It needs no input files.

From the Symnexa root, check the [project](../../Cerune.toml), run the tests on four routes, and inspect the [app's file permissions](../../Cerune.permissions.toml).

```sh
cerune project check --manifest Cerune.toml --allow-read .
cerune project test --manifest Cerune.toml --tests Cerune.test.toml --allow-read .
cerune project plan pair-exec --manifest Cerune.toml
```

Once you have assembled the two objects in `pair-input` as shown below, replace `<SHA-256>` with the `permissions-sha256` printed by the last command. This reads `first.o` and `second.o` and creates `pair.elf`.

```sh
cerune project run pair-exec --manifest Cerune.toml --allow-read . --permissions-sha256 <SHA-256> --file-root pair-input
```

## Inspect names at the same offset

[origins](origins.ceru) reads an x86-64 ELF64 or COFF object from Cerune and locates the source and MIR labels in the machine code. From the Symnexa root, create a fresh directory. Check that `project plan` lists only read access to `input.o`.

```sh
mkdir -p target/inspect
printf 'print(7 * 8);\n' > target/inspect/value.ceru
cerune emit-obj target/inspect/value.ceru --target x86_64-unknown-linux-gnu --annotate-origins -o target/inspect/input.o
cerune project plan origins --manifest Cerune.toml
cerune project run origins --manifest Cerune.toml --allow-read . --permissions-sha256 <SHA-256> --file-root target/inspect
```

Replace `<SHA-256>` with the displayed `permissions-sha256`. Append a decimal offset from the start of `.text`, such as `-- 3264`, to list the matching labels in symbol table order. Offsets vary by compiler revision and input. With [Cerune a3860d60](https://github.com/Cerune-Lang/Cerune/tree/a3860d60edfd74d2aa16657e3ec248f61acf3fac) the example gives these three names.

```text
cerune_origin_mir_main_bb0_block_lir1
cerune_origin_mir_main_bb0_i0_lir2
cerune_origin_n2_main_2
```

This single position traces back to MIR block 0, its instruction 0 and source node 2.

| Fields | What they count |
| --- | --- |
| `symbols`, `name_bytes` | Rows after the null entry in ELF or all rows in COFF, and the sum of name lengths excluding NUL and padding |
| `source`, `mir`, `origin_bytes` | Counts and combined length of names defined in executable code starting with `cerune_origin_n` followed by a digit or with `cerune_origin_mir_` |
| `positions`, `shared`, `max_at_one` | Distinct positions with origin names, positions with multiple names and the largest number at one position |

The default read limit is 65,536 bytes. For a larger file, pass its size in bytes to `--max-bytes`. This example runs on Windows and reads a Linux object for [Ribuné](https://github.com/Cerune-Lang/Ribune/tree/b258ae564fb0adac251e67657d7b87f054b0d3e7) placed at `target/inspect/input.o`.

```sh
cerune project build native origins --manifest Cerune.toml --allow-read . --target x86_64-pc-windows-msvc --linker <clang> -o target/origins --array-heap-limit 1073741824
target/origins/program.exe --cerune-runtime-v1 --file-root target/inspect -- --max-bytes 67108864
```

This example reads up to 67,108,864 bytes. Cerune reserves eight bytes of array storage per byte of the input limit. Counting labels at each position also uses array storage. For larger objects, adjust both the run-time `--max-bytes` and the build-time `--array-heap-limit`.

| Diagnostic | When reading stops |
| --- | --- |
| `invalid-limit` | The requested limit exceeds the `std:fs::bytes` maximum of 2,147,483,647 bytes. |
| `budget-exceeded` | The reservation exceeds the remaining array budget before opening the file. |
| `limit-exceeded` | A one-byte probe after the requested length found more input. The count of consumed bytes includes the probe. |

[The measured input](https://github.com/Cerune-Lang/Cerune/issues/610#issuecomment-7879487443) has 841,745 origin names at 412,791 positions. The ELF reader accepts one executable section and at most one RELA table targeting that section. Inspection keeps the original bytes intact even with many rows in the table. The linking examples still apply a single relocation.

### Counting names at each position

The [reader](origins.ceru) uses the row count to choose enough bits for every symbol to share one position. A million rows need 20 bits per counter, so three counters fit in one 64-bit word. A label can follow the last instruction. The table covers positions from zero through the size of `.text`, inclusive.

For example, [the million-row ELF](https://github.com/Cerune-Lang/Cerune/issues/610#issuecomment-7880781394) has 4,059,119 bytes of `.text`. Its 4,059,120 counters take 10,824,320 bytes. Allow additional array space for the input file and the names selected for display.

### Count offsets with both source and MIR labels

Use `--by-kind` to see how many offsets in the machine code you can trace to both the source and MIR. Run this command on the `input.o` created above.

```sh
cerune project run origins --manifest Cerune.toml --allow-read . --permissions-sha256 <SHA-256> --file-root target/inspect -- --by-kind
```

For the Linux example above, Cerune v0.12.0 prints this extra line just before the usual summary.

```text
{source_only: 0, mir_only: 1, both: 12}
```

Zero offsets have only source labels, one has only MIR labels and twelve have both. Their sum is the 13 offsets counted by `positions`. For example, two source labels alone at one offset add one to both `source_only` and `shared`. Adding a MIR label there decreases `source_only` by one and increases `both` by one.

To specify a read limit and an offset as well, end the command with `-- --max-bytes 65536 --by-kind 3264`. The names at that offset come first, followed by the breakdown and usual summary for the whole file.

With `--by-kind`, each counter uses two extra bits to record the presence of source and MIR labels. In the million-row example above, each offset takes 22 bits. Two counters fit in a 64-bit word, so the table uses 16,236,480 bytes.

### Inspect a Windows object

In the example above, change the `emit-obj` target to `x86_64-pc-windows-msvc`. Create `input.o` in a fresh directory and point `--file-root` there. The first two bytes `64 86` select the [COFF reader](lib/coff.ceru).

The reader handles ordinary AMD64 COFF emitted by Sashimi. It expects two or three sections with executable `.text` first, and 18-byte symbol rows without auxiliary records. Names of up to eight bytes are inline. Longer names refer to the string table. All positions are checked before displaying the selected names. Linking still takes ELF inputs.

The [comparison](compare.py) checks totals and display order against `nm -p -P input.o` on four routes for plain objects and objects with MIR or SSA annotations. For `print(7 * 8);`, a local Cerune development build gave the three names above at `-- 3264` for Linux and `-- 3273` for Windows.

### Inspect origins with a saved application

Use the development compiler from [Cerune #642](https://github.com/Cerune-Lang/Cerune/pull/642). Prepare the tools listed in the [instructions below](#run-the-comparison) and run this command at the repository root.

```sh
python3 examples/pc32/compare.py --cerune /path/to/cerune --symnexa target/debug/symnexa --saved-origins
```

The only permission for `origins` is reading `input.o`. The test builds one IR and VM image pair for each array heap limit and reuses it for inputs with that setting. Alongside the default, it uses 64 KiB to exercise a failed reservation and 528 KiB for many names at the same position.

For each input the test compares output and traces across HIR, MIR, SSA, VM and the two saved programs. Reading the origin tables can exceed the default of 4,096 events. The test allows up to 65,536 events and 16 MiB per trace and requires a final status of `complete`. It checks ELF and COFF names against `nm` and inspects addresses after linking with the Rust linker. A stopped read must report the same reason, byte count, node ID and source location. You can include `--saved-apply` and `--saved-pair` in the same command.

### Inspect a position after linking

Place a Symnexa executable in the read directory as `input.o` and run the same `origins` command. An `ET_REL` symbol value is an offset in the input section. For `ET_EXEC`, the reader subtracts the start of `.text` from the virtual address. For multiple inputs, include the [placement offset](../../docs/design/linking.en.md) in the requested position.

The [comparison](compare.py) adds two names to `input.S`. They point to `1` before linking and `0xffffffff80001001` afterwards. Both lookups use `-- 1` and return the same two labels. The reader accepts a relocation table with zero entries. The `apply` example still expects an `ET_REL` file with a single relocation.

## Reading object bytes

Use the [Cerune v0.12.0](https://github.com/Cerune-Lang/Cerune/releases/tag/v0.12.0).

[The ELF reader](lib/elf.ceru) uses `read_le(borrow data, 40, 8)` from [`std:bytes`](https://github.com/Cerune-Lang/Cerune/blob/v0.12.0/src/standard/bytes.ceru) to read the section table offset at byte 40. Eight bytes yield `Some`. A short field yields `None`. `section` first checks that the selected row has all 64 bytes. It then reads the eight fields it needs in file order. Each `?` extracts the value from `Some` or returns `None` immediately. The relocation writer uses `encode_u32_le` for the displacement.

The [section table test](section_test.ceru) places two 64-byte rows after one leading byte. It checks all eight values in the second row, including their high bytes, then drops the last byte and expects `None`. Cerune counts eight bytes per `[u8]` element, so the [array allocation limit](../../Cerune.test.toml) is 129 × 8 = 1,032 bytes.

The [string table test](name_test.ceru) reads `main` at `[2, 6)` and its suffix `in` at `[4, 6)`. Shortening the table by one byte leaves the NUL in the file but outside the table, so the lookup returns `None`. The empty name at `[1, 1)` is still readable. All four routes borrow a fixed array with the dynamic array allocation limit set to zero.

Like [Repolarium](https://github.com/Cerune-Lang/Repolarium/tree/7a171ef), the reader uses `find` to locate the terminating NUL. It searches within the string table, checks the borrowed bytes before the NUL for valid UTF-8, and copies only names needed for later comparison.

[The comparison](compare.py) gets a displacement of 13 when both objects use `水鳥`. An extra export named `mainly` leaves the entry at `main`. Composed and decomposed spellings of `é` look alike but have different bytes, so the reference stays unresolved. A NUL just past the end of the string table or invalid UTF-8 in a symbol or section name stops the example before it creates an output file.

### Which input stopped the program?

[The two-input program](pair.ceru) reads `first.o` and checks its ELF data before opening `second.o`. [The test](compare.py) leaves the second file absent and varies the contents and size of the first file.

| first.o | Reads | Outcome |
| --- | ---: | --- |
| 63 bytes | 1 | The program reports a short ELF header as an invalid object |
| Last byte of the section table missing | 1 | `invalid section table` |
| Section table offset of 2⁶⁴ − 1 | 1 | `invalid section table` |
| Section name table index of 0 | 1 | `invalid section name table` |
| 65,536 bytes | 2 | The first read succeeds and the second reports `not-found` |
| 65,537 bytes | 1 | The first read reports `limit-exceeded` |

Compare exit status, output, diagnostics and directory contents in HIR, MIR, SSA and the VM with tracing on and off. After a failed read, `cerune debug-trace` identifies the last `read-bytes` site and its caller.

## Choose a program to run

| File passed to `cerune run` | Input files | Output file |
| --- | --- | --- |
| [apply.ceru](apply.ceru) | `input.o` | `text.bin` |
| [pair.ceru](pair.ceru) | `first.o`, `second.o` | `text.bin` |
| [pair_exec.ceru](pair_exec.ceru) | `first.o`, `second.o` | `pair.elf` |

[Cerune.toml](Cerune.toml) declares these three entries. Run `cerune project list --manifest examples/pc32/Cerune.toml` to see them.

Each row is one program. Both two-input examples call functions in [lib/pair_link.ceru](lib/pair_link.ceru). The files under `lib/` contain shared functions and types. The `fn main` in each listed file starts the linker example. The `main` symbol read from an input object supplies the entry address of the linked program.

[apply.ceru](apply.ceru) reads the patch location `P`, the referenced symbol location `S`, and the addend `A` from `input.o`. An `R_X86_64_PC32` relocation writes `S + A - P`. The patch is in `.text`. The symbol `anchor` can be in `.text` or in a read-only `PROGBITS` section.

| [Input](input.S) | Calculation | Four bytes written | ELF entry |
| --- | --- | --- | --- |
| Forward reference to `anchor` | `8 - 4 - 2 = 2` | `02 00 00 00` | `0xffffffff80001001` |
| Backward reference to `anchor` | `0 - 4 - 3 = -7` | `f9 ff ff ff` | `0xffffffff80001002` |
| In `.rodata`, text size 8 or 4,096 | `4096 + 19 - 4 - 2 = 4109` | `0d 10 00 00` | `0xffffffff80001001` |
| In `.rodata`, text size 4,097 | `8192 + 19 - 4 - 2 = 8205` | `0d 20 00 00` | `0xffffffff80001001` |

The calculations use offsets from the start of `.text`. The Rust linker rounds the end of the code up to a 4,096-byte page and starts `.rodata` there. The first input section, `.rodata.prefix`, occupies three bytes. The next, `.rodata.values`, requires 16-byte alignment and starts at offset 16. The symbol is at offset 3 within that section, placing `anchor` 19 bytes from the start of `.rodata`.

Cerune copies the code section, patches the four bytes, and creates `text.bin`. It prints the entry obtained by adding the section-relative value of `main` to the LiseOS text address `0xffffffff80001000`. The example takes an x86-64 ELF64 object up to 64 KiB with one executable section defining `main` and a referenced symbol defined in the same object.

## Resolve a definition in another object

[pair.ceru](pair.ceru) places the code from `first.o` and `second.o` in that order, filling alignment gaps with zeroes. The relocation's symbol index is local to the [caller](caller.S). The example follows it to the name in that object's string table and compares the full name with public definitions in the [provider](provider.S). It adds the symbol's section offset to the start of the defining object's code.

| Input order | Target + addend − patch, relative to the start of `.text` | Displacement | Patched bytes | Entry of `main` |
| --- | --- | ---: | --- | --- |
| Caller then provider | `19 - 4 - 2` | 13 | `0d 00 00 00` | `0xffffffff80001001` |
| Provider then caller | `3 - 4 - 10` | -11 | `f5 ff ff ff` | `0xffffffff80001009` |

The caller occupies seven bytes with eight-byte alignment. The provider occupies five bytes with 16-byte alignment. With the provider first, the caller starts at offset 8 and its patch field is another two bytes into the code. Run the first row in a fresh directory:

```sh
mkdir pair-input
clang --target=x86_64-unknown-linux-gnu -c examples/pc32/caller.S -o pair-input/first.o
clang --target=x86_64-unknown-linux-gnu -c examples/pc32/provider.S -o pair-input/second.o
cerune run examples/pc32/pair.ceru --file-root pair-input
```

Each input has one executable section containing the definitions used by the example. The pair has one relocation in total. Each input and the merged code are limited to 64 KiB. Both `GLOBAL` and `WEAK` definitions participate in name resolution. As in Rust, duplicate public definitions stop the example before it saves the code. For an unresolved or duplicate symbol it prints the reason and the bytes of the name. The comparison exercises reversed order, a renamed reference, a weak definition, a name with a different suffix, a local-only definition, and a duplicate public name.

### Jump to an external function

The two-object example accepts `R_X86_64_PC32` and `R_X86_64_PLT32`. The latter appears on jumps to external functions. Since the other object supplies the definition here, the static linker can branch directly to it. The provider can omit its relocation table or supply a table with zero rows. Even an empty table must have a valid target section and row size.

Consider a five-byte jump from `main` to `ribune_answer`. With both pieces of code aligned to 16 bytes, the two orders give these displacements.

| First definition | Next instruction | Function offset | Displacement |
| --- | ---: | ---: | ---: |
| `main` | 5 | 16 | 11 |
| `ribune_answer` | 37 | 0 | −37 |

The [comparison](compare.py) builds this example with Clang. To use the files from the `object-pair` application in [Sashimi #24](https://github.com/Cerune-Lang/Sashimi/pull/24), add `--sashimi-objects <directory containing first.o and second.o>` to the comparison command below. The test copies its inputs to a temporary directory and compares the entry point, the four patched bytes and the executable segment across Rust, HIR, MIR, SSA and VM.

## Save an ELF with an entry point and a load address

With the same `first.o` and `second.o`, run [pair_exec.ceru](pair_exec.ceru) to create `pair-input/pair.elf`.

```sh
cerune run examples/pc32/pair_exec.ceru --file-root pair-input
readelf -h -l pair-input/pair.elf
```

The entry point is the address of `main` in the table above. For caller-first order, the `LOAD` row maps 21 bytes at file offset `0x1000` to address `0xffffffff80001000`. The example writes one readable, executable segment and reports an error before saving if another input section requires space in memory. The test compares the entry, every field of the executable segment header, and all relocated bytes with the Rust ELF. Booting LiseOS will also require a segment containing the Limine requests.

## Run the comparison

From the Symnexa root on Linux, use Rust, Python 3, Clang, GNU objcopy and nm, and Cerune v0.12.0. The initial Rust reference was [Symnexa commit `70489b5`](https://github.com/Cerune-Lang/Symnexa/commit/70489b57c072d47776bc6d8d6f578c54520b37bb).

```sh
cargo build
python3 examples/pc32/compare.py --cerune /path/to/cerune --symnexa target/debug/symnexa
```

The [comparison](compare.py) assembles one or two objects per case and feeds identical bytes to the Rust linker and the Cerune HIR, MIR, SSA and VM executors. It extracts the entry and the entire `.text` from the Rust `ET_EXEC` and compares them with the printed entry and the saved bytes. It reads the Rust address of `anchor` with `nm -P` and checks it against the patch location, displacement and addend. Three more inputs cover signed 32-bit overflow, underflow, and a value that overflows only after adding the distance between sections. Rust exits with an error and the Cerune example prints `PC32 overflow` and returns before saving.

With this [development build of Cerune](https://github.com/Cerune-Lang/Cerune/commit/f67b6feb63dfe82cad72509915ca71d2e9041292), append `--saved-apply` to the command above to test execution from saved files. The test checks that `apply` may only read `input.o` and create `text.bin`, then builds one IR image and one VM image. For each image it compares the entry, displacement and every output byte on five successful inputs. On three overflow inputs it checks the message and verifies that the output file is absent.

## Link two objects with saved applications

With the development compiler from [Cerune #641](https://github.com/Cerune-Lang/Cerune/pull/641), add `--saved-pair` to build one IR image and one VM image for each of `pair` and `pair-exec`. The test reuses the same images across inputs.

```sh
python3 examples/pc32/compare.py --cerune /path/to/cerune --symnexa target/debug/symnexa --saved-pair
```

| Application | Files read | File created | What the test compares |
| --- | --- | --- | --- |
| `pair` | `first.o`, `second.o` | `text.bin` | Entry, displacement and relocated instructions |
| `pair-exec` | The same two objects | `pair.elf` | Entry and executable segment against the Rust linker, every ELF byte against Cerune HIR |

For each application, the test compares output and traces across four source routes and two replay routes. The 18 cases cover input order, undefined and duplicate names, invalid UTF-8 and other inputs. For example, when the image would require an additional data segment, `pair` saves the instructions and `pair-exec` explains why it returned before creating an ELF file.

To use the two objects produced by the [Sashimi test](https://github.com/Cerune-Lang/Sashimi/blob/fa6c0057bce3e8aa577b39b155ad4f11ac5a7778/scripts/check-object-pair.sh), pass the resulting `hir` directory to `--sashimi-objects`. You can include `--saved-apply` in the same invocation.
