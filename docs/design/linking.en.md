# Symnexa linker implementation

[日本語](linking.ja.md) · [Documentation](../README.md)

Symnexa will resolve symbols and relocations in object files and produce executable images. The first use case is the x86-64 ELF64 kernel for LiseOS. **An initial Rust implementation is available.** Input formats and relocations remain deliberately limited.

## Inputs and outputs

| Property | Scope |
| --- | --- |
| Input | x86-64 little-endian ELF64 ET_REL |
| Output | ELF64 ET_EXEC |
| Entry | `main` symbol |
| Virtual base | `0xffffffff80000000` |
| Sections | `.text`, `.rodata`, `.data`, `.bss`, Limine data |
| Program headers | Read-only, executable, and writable `PT_LOAD` segments |
| Excluded | Dynamic linking, shared libraries, TLS, PE executables |

The LiseOS boot test checks the entry address and execute permission in an x86-64 ELF. The [origin inspector](../../examples/pc32/README.en.md) can also read Windows COFF objects from Sashimi. COFF linking is a possible extension.

## Linking

1. Parse the ELF header, sections, symbols, and relocation entries.
2. Place sections by size and alignment. Reserve memory for `.bss`.
3. Check for duplicate public symbols and locate the single defined `main` in executable memory.
4. Resolve references and apply each relocation. Report unresolved references and unsupported relocation kinds.
5. Record local origin labels and public symbols. Write the section table, ELF header and `PT_LOAD` entries.
6. Use the LiseOS audit script to check the entry point and segment layout of the resulting ELF.

The Rust implementation handles `R_X86_64_64`, `R_X86_64_PC32`, `R_X86_64_PLT32`, `R_X86_64_32`, and `R_X86_64_32S`, and rejects unsupported types.

### Checking ELF64 section headers

[SectionHeader](../../src/elf.rs) reads and writes the ten fields of each 64-byte row in file order. In the `.symtab` header, `link` at offset 40 selects the string table for names. The `info` field at offset 44 identifies the first non-local symbol.

[The linker](../../src/link.rs) sets the fields by name. The Rust test reads a row containing the byte values 0 through 63, then writes it back and checks every byte. The [Cerune test](../../examples/pc32/section_test.ceru) reads `link` and `info` at the same offsets and checks their high bytes.

### Trace machine code back to source

Symnexa keeps local labels starting with `cerune_origin_` from executable sections in input order, then in each object's symbol table order. Repeated names and aliases at the same address keep their own rows. Global and weak definitions resolve external references.

If the first object contributes four bytes and the next one needs 16-byte alignment, the second contribution begins at output `.text + 16`. A label one byte into it has value `0xffffffff80001000 + 16 + 1`. Pass `-- 17` to [origins in Cerune](../../examples/pc32/README.en.md) to look up that label.

Output `.symtab` starts with the null entry followed by local origin labels, then public names. Its `sh_info` counts all local rows including the null entry. The symbol and string tables sit outside the loadable segments, so retaining these names preserves the entry point and instruction bytes.

## Segment placement

The current LiseOS linker script marks `.text` read/execute, `.rodata` read-only, and `.data` read/write. Limine request data belongs in a data segment.

Segments with different permissions must not share a 4 KiB page. ELF's `p_offset` and `p_vaddr` must satisfy the congruence required by `p_align`.

## Limine data

The LiseOS linker script currently emits request start/end markers and base revision 3 using `QUAD` directives. Symnexa will need to produce equivalent data or accept those bytes from Cerune-generated inputs.

Limine-specific data should be selected explicitly for the LiseOS use case, not inserted into every ELF output.

## Verification

- Reject malformed ELF objects and unsupported relocations.
- Validate symbol addresses, program headers, and load permissions.
- Compare entry, segments, and Limine markers against `ld.lld` output.
- Boot LiseOS in QEMU and confirm entry into the Cerune `main` through GDB.

## Moving to Cerune

The Cerune example applies one `R_X86_64_PC32` from code to code or read-only data within one ELF64 object. It places read-only input sections in section-table order using their individual alignments to locate the referenced symbol. The comparison checks the entry, symbol address and entire `.text` against the Rust ELF. The two-input example resolves a definition by name in another object and compares the entry and patched code in both input orders.

[Compare Cerune and Rust](../../examples/pc32/README.en.md) · [Boot verification details](../integration/liseos.en.md)
