//! The allocator gate on a guest's final ELF (review R4-5 F1, 28.11.2026), run by `hzengine build` before the ELF
//! becomes an image.
//!
//! The legacy sighash cache (patches/libzync/0101) is keyed by C-heap addresses and is sound only because EVERY block
//! the C / C++ code frees went through the guest's C heap (prover/methods/guest/src/c_heap.rs: malloc / free /
//! realloc / calloc, recycling, clearing `hz_lsh_key`). Two link-level facts can break that pairing without any source
//! change, and the guest's start-up check samples neither:
//! - libstdc++'s ALIGNED `operator new` (new_opa.o) takes its block from newlib's `memalign` (newlib's own heap over
//!   `_sbrk`), while aligned `operator delete` (del_opa.o) hands it to `free`, the C heap: a foreign block on a C-heap
//!   free list. Any over-aligned heap object (alignas > 16 on rv32) would link it.
//! - newlib's own allocator (`_malloc_r`, `_free_r`, `_realloc_r`) is linked for its stdio internals, where it pairs
//!   with itself. A newlib function that RETURNS a block from it for the caller to `free` (strdup, asprintf,
//!   open_memstream, getline, realpath, ...) would cross the heaps.
//! So the build refuses an ELF that DEFINES any of those symbols (a defined symbol is linked code; --gc-sections
//! keeps only what is reachable). An ELF without a symbol table cannot be checked and is refused too.
//! Pure std: `rustc --test src/elfgate.rs` runs its tests without the SDK.

/// Symbols a guest ELF must not define (rv32: size_t is `unsigned int`, mangled `j`).
pub const FORBIDDEN: &[&str] = &[
    // aligned operator new / new[] (libstdc++ new_opa.o, new_opvnt.o, ...): newlib memalign, freed into the C heap
    "_ZnwjSt11align_val_t", "_ZnajSt11align_val_t",
    "_ZnwjSt11align_val_tRKSt9nothrow_t", "_ZnajSt11align_val_tRKSt9nothrow_t",
    // newlib's aligned allocators (its own heap)
    "memalign", "_memalign_r", "aligned_alloc", "posix_memalign", "valloc", "_valloc_r", "pvalloc", "_pvalloc_r",
    // newlib functions that return a newlib-heap block for the CALLER to free (which would be the C heap's free)
    "strdup", "_strdup_r", "strndup", "_strndup_r", "wcsdup", "_wcsdup_r",
    "asprintf", "_asprintf_r", "vasprintf", "_vasprintf_r", "asnprintf", "_asnprintf_r", "vasnprintf", "_vasnprintf_r",
    "asiprintf", "_asiprintf_r", "vasiprintf", "_vasiprintf_r",
    "open_memstream", "_open_memstream_r", "open_wmemstream", "_open_wmemstream_r",
    "getline", "getdelim", "__getdelim", "realpath", "tempnam", "_tempnam_r",
    // newlib functions that take the CALLER's block into newlib's heap (review round 5; none in a 25.11 guest)
    "reallocf", "_reallocf_r", "cfree", "_cfree_r", "malloc_usable_size", "_malloc_usable_size_r",
];

fn u16_at(b: &[u8], o: usize) -> Option<u16> {
    Some(u16::from_le_bytes(b.get(o..o + 2)?.try_into().ok()?))
}
fn u32_at(b: &[u8], o: usize) -> Option<u32> {
    Some(u32::from_le_bytes(b.get(o..o + 4)?.try_into().ok()?))
}

/// The names of every DEFINED symbol (st_shndx != SHN_UNDEF) in a little-endian ELF32's SHT_SYMTAB sections.
pub fn defined_symbols(elf: &[u8]) -> Result<Vec<String>, String> {
    if elf.len() < 52 || &elf[..4] != b"\x7fELF" {
        return Err("not an ELF file".into());
    }
    if elf[4] != 1 || elf[5] != 1 {
        return Err("not a little-endian ELF32 (the guest is riscv32)".into());
    }
    let bad = || "ELF header or section table out of bounds".to_string();
    let shoff = u32_at(elf, 0x20).ok_or_else(bad)? as usize;
    let shentsize = u16_at(elf, 0x2e).ok_or_else(bad)? as usize;
    let shnum = u16_at(elf, 0x30).ok_or_else(bad)? as usize;
    if shentsize < 40 {
        return Err("ELF section header size below 40".into());
    }
    let sh = |i: usize, f: usize| -> Option<u32> { u32_at(elf, shoff.checked_add(i.checked_mul(shentsize)?)?.checked_add(f)?) };
    let mut out = Vec::new();
    let mut symtabs = 0;
    for i in 0..shnum {
        if sh(i, 4).ok_or_else(bad)? != 2 {
            continue; // SHT_SYMTAB only
        }
        symtabs += 1;
        let (off, size, link, ent) = (
            sh(i, 16).ok_or_else(bad)? as usize,
            sh(i, 20).ok_or_else(bad)? as usize,
            sh(i, 24).ok_or_else(bad)? as usize,
            sh(i, 36).ok_or_else(bad)? as usize,
        );
        if ent < 16 || link >= shnum {
            return Err("malformed symbol table".into());
        }
        let (str_off, str_size) = (sh(link, 16).ok_or_else(bad)? as usize, sh(link, 20).ok_or_else(bad)? as usize);
        let strtab = elf.get(str_off..str_off.checked_add(str_size).ok_or_else(bad)?).ok_or_else(bad)?;
        let syms = elf.get(off..off.checked_add(size).ok_or_else(bad)?).ok_or_else(bad)?;
        for s in syms.chunks_exact(ent) {
            let name = u32_at(s, 0).unwrap() as usize;
            let shndx = u16_at(s, 14).unwrap();
            if shndx == 0 || name == 0 {
                continue;
            }
            let rest = strtab.get(name..).ok_or("symbol name out of bounds")?;
            let end = rest.iter().position(|&c| c == 0).ok_or("unterminated symbol name")?;
            out.push(String::from_utf8_lossy(&rest[..end]).into_owned());
        }
    }
    if symtabs == 0 {
        return Err("no symbol table (a stripped ELF cannot be checked)".into());
    }
    Ok(out)
}

/// Ok(number of defined symbols) if the ELF defines none of FORBIDDEN; otherwise the offending names.
pub fn check(elf: &[u8]) -> Result<usize, String> {
    let syms = defined_symbols(elf)?;
    let mut bad: Vec<&str> = FORBIDDEN.iter().copied().filter(|f| syms.iter().any(|s| s == f)).collect();
    bad.sort_unstable();
    bad.dedup();
    if bad.is_empty() {
        Ok(syms.len())
    } else {
        Err(format!(
            "the guest ELF links {} (review R4-5 F1: a block from newlib's heap would reach the C heap's free(), which the \
             legacy sighash cache's soundness rests on; define it on the C heap or remove its use)",
            bad.join(", ")
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A minimal ELF32 LE with one SHT_SYMTAB: each (name, defined) becomes a symbol (shndx 1 if defined, else 0).
    fn elf_with(syms: &[(&str, bool)]) -> Vec<u8> {
        let mut strtab = vec![0u8];
        let mut symtab = vec![0u8; 16]; // the null symbol
        for (n, def) in syms {
            let off = strtab.len() as u32;
            strtab.extend_from_slice(n.as_bytes());
            strtab.push(0);
            let mut e = [0u8; 16];
            e[0..4].copy_from_slice(&off.to_le_bytes());
            e[12] = 0x12; // STB_GLOBAL | STT_FUNC
            e[14..16].copy_from_slice(&(if *def { 1u16 } else { 0 }).to_le_bytes());
            symtab.extend_from_slice(&e);
        }
        let mut b = vec![0u8; 52];
        b[..4].copy_from_slice(b"\x7fELF");
        b[4] = 1;
        b[5] = 1;
        let sym_off = b.len();
        b.extend_from_slice(&symtab);
        let str_off = b.len();
        b.extend_from_slice(&strtab);
        let shoff = b.len();
        // sections: 0 null, 1 .text (PROGBITS), 2 .symtab (link 3), 3 .strtab
        let sec = |t: u32, off: usize, size: usize, link: u32, ent: u32| {
            let mut s = [0u8; 40];
            s[4..8].copy_from_slice(&t.to_le_bytes());
            s[16..20].copy_from_slice(&(off as u32).to_le_bytes());
            s[20..24].copy_from_slice(&(size as u32).to_le_bytes());
            s[24..28].copy_from_slice(&link.to_le_bytes());
            s[36..40].copy_from_slice(&ent.to_le_bytes());
            s
        };
        for s in [sec(0, 0, 0, 0, 0), sec(1, 0, 0, 0, 0), sec(2, sym_off, symtab.len(), 3, 16), sec(3, str_off, strtab.len(), 0, 0)] {
            b.extend_from_slice(&s);
        }
        b[0x20..0x24].copy_from_slice(&(shoff as u32).to_le_bytes());
        b[0x2e..0x30].copy_from_slice(&40u16.to_le_bytes());
        b[0x30..0x32].copy_from_slice(&4u16.to_le_bytes());
        b
    }

    #[test]
    fn todays_allocator_symbols_pass() {
        // what the core guest's ELF defines today (nm, 28.11.2026): the C heap's malloc / free / realloc, newlib's
        // reentrant allocator for its stdio internals, plain operator new / delete
        let e = elf_with(&[("malloc", true), ("free", true), ("realloc", true), ("_malloc_r", true), ("_free_r", true),
            ("_realloc_r", true), ("_calloc_r", true), ("_sbrk", true), ("_Znwj", true), ("_ZdlPv", true), ("_ZdlPvj", true)]);
        assert_eq!(check(&e), Ok(11));
    }

    #[test]
    fn aligned_new_is_refused() {
        let e = elf_with(&[("malloc", true), ("_ZnwjSt11align_val_t", true), ("memalign", true)]);
        let r = check(&e).unwrap_err();
        assert!(r.contains("_ZnwjSt11align_val_t") && r.contains("memalign"), "{r}");
    }

    #[test]
    fn a_cross_heap_returner_is_refused() {
        for f in ["strdup", "asprintf", "open_memstream", "posix_memalign", "getline"] {
            assert!(check(&elf_with(&[("malloc", true), (f, true)])).is_err(), "{f}");
        }
    }

    #[test]
    fn an_undefined_reference_is_not_a_definition() {
        assert_eq!(check(&elf_with(&[("memalign", false), ("malloc", true)])), Ok(1));
    }

    #[test]
    fn stripped_or_not_an_elf_is_refused() {
        let mut e = elf_with(&[("malloc", true)]);
        // turn the SHT_SYMTAB into PROGBITS: no symbol table left
        let shoff = u32::from_le_bytes(e[0x20..0x24].try_into().unwrap()) as usize;
        e[shoff + 2 * 40 + 4] = 1;
        assert!(check(&e).unwrap_err().contains("no symbol table"));
        assert!(check(b"not an elf at all, but long enough to have a header: 0123456789").is_err());
        assert!(check(&e[..20]).is_err());
    }

    /// HZ_ELFGATE_ELF=<a built guest ELF>: the gate on a real one (it must pass and see the C heap's malloc).
    #[test]
    fn a_real_guest_elf() {
        let Ok(p) = std::env::var("HZ_ELFGATE_ELF") else { return };
        let b = std::fs::read(&p).unwrap();
        let syms = defined_symbols(&b).unwrap();
        let r = check(&b);
        eprintln!("{p}: {} defined symbols; malloc defined: {}; gate: {r:?}", syms.len(), syms.iter().any(|s| s == "malloc"));
        assert!(r.is_ok());
    }
}
