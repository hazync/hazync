//! Length arithmetic of the input stream (review R4-4 L-1, 28.11.2026). Pure core: `rustc --test -O src/len.rs`
//! (optimised, i.e. without overflow checks, as the guest's release profile) runs the test on the host.

/// `n` values of T as a byte count, or a panic if that overflows usize. On rv32 without overflow checks
/// `n * size_of::<T>()` wrapped, so `env::read_slice_ref` given a prover's `n >= 2^30` lent `n mod 2^30` words.
pub(crate) fn byte_len<T>(n: usize) -> usize {
    n.checked_mul(core::mem::size_of::<T>()).expect("env::read_slice_ref: length overflows")
}

#[cfg(test)]
mod tests {
    use super::byte_len;

    #[test]
    fn byte_len_refuses_overflow() {
        let n = usize::MAX / 4 + 1;
        // the expression this replaces: it wraps to 0 when overflow checks are off
        assert_eq!(n.wrapping_mul(4), 0);
        assert!(std::panic::catch_unwind(|| byte_len::<u32>(n)).is_err(), "byte_len must panic on overflow");
        assert_eq!(byte_len::<u32>(n - 1), usize::MAX - 3);
        assert_eq!(byte_len::<u8>(usize::MAX), usize::MAX);
        assert_eq!(byte_len::<[u32; 8]>(3), 96);
    }
}
