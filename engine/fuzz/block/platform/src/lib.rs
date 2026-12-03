//! The engine guest's platform (engine/platform/risc0-zkvm, linked as `risc0_zkvm`) for a NATIVE build of the SAME guest
//! (engine/fuzz/block/README.md). The guest's sources are the engine's assembled sources; only what OpenVM provides is
//! replaced here:
//!
//! - the input: the stream the engine would put in stdin chunk 1 is the file `HZ_NATIVE_IN`; the control chunk's flags
//!   come from `HZ_NATIVE_FLAGS` (bit 0 emit, bit 1 dry) and it carries no child commitments (dev mode gives none);
//! - the serde word format is the engine platform's own file (`#[path]`, one copy);
//! - `env::verify` accepts, as a METERING image's (feature bench-noverify, the image dev mode runs) does, and logs
//!   `HZVERIFY: <image id> <sha256(journal)>` so a harness can check each child against a journal it produced;
//! - `env::finalize` writes the journal to `HZ_NATIVE_JOURNAL` (no public values natively);
//! - `env::exit(code)` prints `HZEXIT:<code>` as the engine's does and ends the process with status 3;
//! - Rust's heap is a bump allocator over mmap (the guest's is OpenVM's bump allocator), recycling small blocks only after a
//!   256 MiB FIFO quarantine (see QUARANTINE), so an address is not handed out again soon after it was freed (c_heap.rs's
//!   start-up check samples that); it never calls malloc, so c_heap.rs's malloc/free (the guest's C heap) stand in for glibc's;
//! - a panic prints `thread 'main' panicked at <file:line:col>:` + the message on stdout (the engine's guest log has
//!   the same line) and ends the process with status 101: no journal, as no proof on the engine;
//! - OpenVM's SHA-256 extension `zkvm_sha256_impl` is RustCrypto's compression on the same native-word state, and its
//!   hinted square root (no host implementation) is a^((p+1)/4) checked by squaring (`native_sqrt`; native_edits.py).
#![allow(static_mut_refs)]
extern crate alloc;

#[path = "../../../../platform/risc0-zkvm/src/serde/mod.rs"]
#[allow(clippy::all)] // the engine platform's file, as it is
pub mod serde;
#[path = "../../../../platform/risc0-zkvm/src/len.rs"]
mod len;

pub(crate) const fn align_up(addr: usize, align: usize) -> usize {
    (addr + align - 1) & !(align - 1)
}

/// sha256, RustCrypto's (natively standing in for OpenVM's extension).
pub fn sha256(b: &[u8]) -> [u8; 32] {
    use realsha2::Digest;
    realsha2::Sha256::digest(b).into()
}

/// The metering tag, as the engine platform's (unused natively: there are no public values).
pub const BENCH_TAG: &[u8] = b"hazync/bench-noverify/v1";

// ---- the bump allocator --------------------------------------------------------------------------------------------
struct Bump;
static mut CUR: usize = 0;
static mut END: usize = 0;
const ARENA: usize = 64 << 20;

unsafe fn map(n: usize) -> usize {
    let p = libc::mmap(core::ptr::null_mut(), n, libc::PROT_READ | libc::PROT_WRITE,
                       libc::MAP_PRIVATE | libc::MAP_ANONYMOUS | libc::MAP_NORESERVE, -1, 0);
    if p == libc::MAP_FAILED { 0 } else { p as usize }
}

// Natively, OpenVM's modular arithmetic (the batch signature check's field and curve operations) runs its HOST
// fallback, which allocates a BigUint per operation where the zkVM has an instruction: a bump allocator that never
// reclaims runs a 32-bit process out of address space on a mainnet block with ~1,700 deferred signatures. So freed
// blocks of up to 64 KiB are recycled, but only after QUARANTINE bytes of LATER frees (FIFO): an address is never
// handed out again soon after its block was freed (c_heap.rs's start-up sample, a 64-byte free-then-alloc, still sees
// a fresh address), and on a regtest block nothing is ever recycled at all. faithful.sh checks the outcome.
const QUARANTINE: usize = 256 << 20;
const SMALL: usize = 64 << 10;
static mut FREE: [usize; SMALL / 16 + 1] = [0; SMALL / 16 + 1];
static mut Q_HEAD: usize = 0;
static mut Q_TAIL: usize = 0;
static mut Q_BYTES: usize = 0;

/// A freed block's first two words while it waits: [next, size class bytes].
unsafe fn qpush(p: usize, sz: usize) {
    *(p as *mut [usize; 2]) = [0, sz];
    if Q_TAIL != 0 { (*(Q_TAIL as *mut [usize; 2]))[0] = p; } else { Q_HEAD = p; }
    Q_TAIL = p;
    Q_BYTES += sz;
    while Q_BYTES > QUARANTINE && Q_HEAD != 0 {
        let h = Q_HEAD;
        let [next, s] = *(h as *const [usize; 2]);
        Q_HEAD = next;
        if next == 0 { Q_TAIL = 0; }
        Q_BYTES -= s;
        *(h as *mut usize) = FREE[s / 16];
        FREE[s / 16] = h;
    }
}

unsafe impl core::alloc::GlobalAlloc for Bump {
    unsafe fn alloc(&self, l: core::alloc::Layout) -> *mut u8 {
        // single-threaded, as the guest
        if l.align() <= 16 && l.size() <= SMALL {
            let s = align_up(l.size().max(16), 16);
            let f = FREE[s / 16];
            if f != 0 {
                FREE[s / 16] = *(f as *const usize);
                return f as *mut u8;
            }
            return self.fresh(core::alloc::Layout::from_size_align_unchecked(s, 16));
        }
        self.fresh(l)
    }
    unsafe fn dealloc(&self, p: *mut u8, l: core::alloc::Layout) {
        if l.align() <= 16 && l.size() <= SMALL {
            qpush(p as usize, align_up(l.size().max(16), 16));
        }
    }
}

impl Bump {
    unsafe fn fresh(&self, l: core::alloc::Layout) -> *mut u8 {
        let a = l.align().max(16);
        let mut p = align_up(CUR, a);
        if CUR == 0 || p.checked_add(l.size()).is_none_or(|e| e > END) {
            let need = l.size().saturating_add(a);
            if need > ARENA / 2 {
                // a large block gets its own mapping (the arena keeps serving small ones)
                let n = align_up(need, 4096);
                let b = map(n);
                return if b == 0 { core::ptr::null_mut() } else { align_up(b, a) as *mut u8 };
            }
            let b = map(ARENA);
            if b == 0 { return core::ptr::null_mut(); }
            CUR = b; END = b + ARENA;
            p = align_up(CUR, a);
        }
        CUR = p + l.size().max(1);
        p as *mut u8
    }
}

#[global_allocator]
static A: Bump = Bump;

// ---- what the guest's C/C++ and main.rs link against ----------------------------------------------------------------
fn panic_hook(info: &std::panic::PanicHookInfo) {
    use std::io::Write;
    let msg = if let Some(s) = info.payload().downcast_ref::<&str>() { s.to_string() }
              else if let Some(s) = info.payload().downcast_ref::<String>() { s.clone() } else { "Box<dyn Any>".into() };
    let loc = info.location().map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column())).unwrap_or_default();
    let mut o = std::io::stdout().lock();
    let _ = writeln!(o, "thread 'main' panicked at {loc}:\n{msg}");
    let _ = o.flush();
    unsafe { libc::_exit(101) }
}

/// main() calls this first (on the bare guest it runs the C++ constructors; natively glibc already ran them). Here it
/// installs the panic hook: a guest panic ends the process with status 101 (and C abort(), which the guest turns into
/// a panic, cannot recurse through libc's abort).
#[no_mangle]
pub extern "C" fn __libc_init_array() {
    std::panic::set_hook(Box::new(panic_hook));
}

extern "C" {
    fn abort() -> !;
}

/// A failed C/C++ `assert`. On the guest, newlib's __assert_func calls abort(), which main.rs turns into a panic; glibc's
/// __assert_fail would raise SIGABRT without passing through it. So natively too: the guest's abort() (newlib's message
/// does not reach the engine's guest log either; set HZ_NATIVE_ASSERT_MSG=1 to print it here).
///
/// # Safety
/// The arguments are NUL-terminated strings, as glibc's assert macro passes them.
#[no_mangle]
pub unsafe extern "C" fn __assert_fail(expr: *const core::ffi::c_char, file: *const core::ffi::c_char, line: u32, func: *const core::ffi::c_char) -> ! {
    let s = |p: *const core::ffi::c_char| if p.is_null() { String::new() } else { core::ffi::CStr::from_ptr(p).to_string_lossy().into_owned() };
    if std::env::var_os("HZ_NATIVE_ASSERT_MSG").is_some() { println!("assertion \"{}\" failed: file \"{}\", line {line}, function: {}", s(expr), s(file), s(func)); }
    abort()
}

/// OpenVM's SHA-256 extension: one compression, state = 8 native-endian words, as core-0201 / secp-0202 call it.
///
/// # Safety
/// `state` and `output` point to 32 bytes, `input` to 64 (the extension's contract).
#[no_mangle]
#[allow(deprecated)] // RustCrypto sha2 0.10's generic-array
pub unsafe extern "C" fn zkvm_sha256_impl(state: *const u8, input: *const u8, output: *mut u8) {
    let mut s = [0u32; 8];
    for (k, w) in s.iter_mut().enumerate() {
        *w = u32::from_ne_bytes(core::slice::from_raw_parts(state.add(4 * k), 4).try_into().unwrap());
    }
    let blk = realsha2::digest::generic_array::GenericArray::clone_from_slice(core::slice::from_raw_parts(input, 64));
    realsha2::compress256(&mut s, &[blk]);
    for (k, w) in s.iter().enumerate() {
        core::ptr::copy_nonoverlapping(w.to_ne_bytes().as_ptr(), output.add(4 * k), 4);
    }
}

/// OpenVM's hinted Sqrt off the zkVM (no host implementation): a^((p+1)/4) on OpenVM's Fq, Some iff its square is a.
/// The same function as engine/fuzz/native/hooks and engine/guest/difftest use.
#[allow(clippy::op_ref)] // OpenVM's field type implements arithmetic on references
pub fn native_sqrt(a: &k256::Secp256k1Coord) -> Option<k256::Secp256k1Coord> {
    use openvm_algebra_guest::IntMod;
    const E: [u8; 32] = [0x3f, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
                         0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xbf, 0xff, 0xff, 0x0c];
    let mut y = k256::Secp256k1Coord::ONE;
    for byte in E {
        for k in (0..8).rev() {
            y = &y * &y;
            if (byte >> k) & 1 == 1 { y = &y * a; }
        }
    }
    if &(&y * &y) == a { Some(y) } else { None }
}

pub mod guest {
    pub mod env {
        use alloc::vec::Vec;

        use crate::serde::{Deserializer, WordRead};

        struct State {
            input: &'static [u8],
            pos: usize,
            emit: bool,
            dry: bool,
            journal: Vec<u8>,
            finalized: bool,
        }

        static mut STATE: Option<State> = None;

        fn st() -> &'static mut State {
            unsafe {
                if STATE.is_none() {
                    let flags: u32 = std::env::var("HZ_NATIVE_FLAGS").ok().and_then(|v| v.parse().ok()).unwrap_or(1);
                    assert!(flags & !3 == 0, "engine: unknown control flags {flags:#x}");
                    let path = std::env::var("HZ_NATIVE_IN").expect("native: HZ_NATIVE_IN (the input stream file)");
                    let v = std::fs::read(&path).unwrap_or_else(|e| panic!("native: {path}: {e}"));
                    STATE = Some(State { input: aligned(v), pos: 0, emit: flags & 1 != 0, dry: flags & 2 != 0, journal: Vec::new(), finalized: false });
                }
                STATE.as_mut().unwrap()
            }
        }

        fn aligned(v: Vec<u8>) -> &'static [u8] {
            if (v.as_ptr() as usize).is_multiple_of(4) {
                return v.leak();
            }
            let n = v.len();
            let w: &'static mut [u32] = alloc::vec![0u32; n.div_ceil(4)].leak();
            let b: &'static mut [u8] = bytemuck::cast_slice_mut(w);
            b[..n].copy_from_slice(&v);
            &b[..n]
        }

        fn take(n: usize) -> &'static [u8] {
            let s = st();
            let end = s.pos.checked_add(n).expect("env::read: input length overflows");
            assert!(end <= s.input.len(), "env::read: input exhausted");
            let r = &s.input[s.pos..end];
            s.pos = end;
            r
        }

        struct Stdin;
        impl WordRead for Stdin {
            fn read_words(&mut self, words: &mut [u32]) -> crate::serde::Result<()> {
                let b = take(4 * words.len());
                for (w, c) in words.iter_mut().zip(b.as_chunks::<4>().0) {
                    *w = u32::from_le_bytes([c[0], c[1], c[2], c[3]]);
                }
                Ok(())
            }
            fn read_padded_bytes(&mut self, bytes: &mut [u8]) -> crate::serde::Result<()> {
                let n = bytes.len();
                bytes.copy_from_slice(take(n));
                take(crate::align_up(n, 4) - n);
                Ok(())
            }
        }

        pub fn read<T: serde::de::DeserializeOwned>() -> T {
            T::deserialize(&mut Deserializer::new(&mut Stdin)).expect("env::read: deserialization failed")
        }

        pub fn read_slice<T: bytemuck::Pod>(buf: &mut [T]) {
            let b: &mut [u8] = bytemuck::cast_slice_mut(buf);
            let n = b.len();
            b.copy_from_slice(take(n));
        }

        pub fn read_slice_ref<T: bytemuck::Pod>(n: usize) -> &'static [T] {
            let b = take(crate::len::byte_len::<T>(n));
            match bytemuck::try_cast_slice(b) {
                Ok(t) => t,
                Err(_) => {
                    let v: &'static mut [T] = alloc::vec![T::zeroed(); n].leak();
                    bytemuck::cast_slice_mut(v).copy_from_slice(b);
                    v
                }
            }
        }

        #[derive(Debug)]
        pub struct VerifyError;

        /// As the metering image's: accepts (no proof exists natively). Logs the child for the harness.
        pub fn verify<T: bytemuck::Pod>(image_id: [u32; 8], journal: &[T]) -> Result<(), VerifyError> {
            let s = st();
            let jb: &[u8] = bytemuck::cast_slice(journal);
            if !s.dry {
                let mut id = alloc::string::String::new();
                for w in image_id { for b in w.to_le_bytes() { id.push_str(&alloc::format!("{b:02x}")); } }
                let h: alloc::string::String = crate::sha256(jb).iter().map(|b| alloc::format!("{b:02x}")).collect();
                println!("HZVERIFY: {id} {h}");
            }
            Ok(())
        }

        pub fn commit<T: serde::Serialize + ?Sized>(x: &T) {
            let w = crate::serde::to_vec(x).expect("env::commit: serialization failed");
            let j = &mut st().journal;
            for x in w {
                j.extend_from_slice(&x.to_le_bytes());
            }
        }

        pub fn commit_slice<T: bytemuck::Pod>(x: &[T]) {
            st().journal.extend_from_slice(bytemuck::cast_slice(x));
        }

        pub fn log(msg: &str) {
            println!("{msg}");
        }

        pub fn cycle_count() -> u64 {
            0
        }

        pub fn exit(code: u8) -> ! {
            use std::io::Write;
            println!("HZEXIT:{code}");
            let _ = std::io::stdout().flush();
            unsafe { libc::_exit(3) }
        }

        pub fn finalize() {
            use std::io::Write;
            let s = st();
            assert!(!s.dry, "engine: a dry run cannot commit a journal");
            assert!(!s.finalized, "env::finalize twice");
            s.finalized = true;
            let _ = s.emit;
            let p = std::env::var("HZ_NATIVE_JOURNAL").expect("native: HZ_NATIVE_JOURNAL");
            std::fs::write(&p, &s.journal).unwrap_or_else(|e| panic!("native: {p}: {e}"));
            let _ = std::io::stdout().flush();
        }
    }
}
