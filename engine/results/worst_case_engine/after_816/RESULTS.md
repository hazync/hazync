# The worst-case block after #829 / #834 / #838: executed end to end, chunk by chunk (06-07.12.2026, hazync-coord)

The block of `../RESULTS.md` (`full_none`: one ~1 MB transaction of 24,377 inputs, each spending a 6,644-byte bare
script that makes 191 failing `SIGHASH_NONE` checks; 162 MB of prevouts; Core 28.0 accepts it). Before these fixes the
engine could not run even one chunk of it (`Maximum memory exceeded` at one input, ../RESULTS.md). Here every chunk
of the whole block was executed.

## Answer (MEASURED)

- **2,032 chunks, 2,032 `EXECUTE_OK`, every chunk journal's `all_valid` word 1.** No chunk failed.
- **Peak guest heap per chunk: 20,894,504 bytes (19.9 MiB, chunk 0); the least 18,476,412 (chunk 2,031).** The guest's
  limit is 512 MiB. Guest input per chunk: 1,264,732 to 1,445,828 bytes (the 1 MB transaction, every input's amount, its
  own 12 scripts and their pubkey hints).
- **Engine cost per 12-input chunk: 1.147e12 to 1.217e12** (the last chunk, 5 inputs: 5.07e11), all under hzengine's
  metered-cost cap of 1.61e12 (#834). Total **2,402,114,644,118,595** engine cost, **49,007,496,740,884**
  instructions, in collect mode (no signature hints: every check in libsecp). The earlier estimate for the hinted
  chunks was 2.118e15 (../RESULTS.md); collect runs cost ~11% more.
- Time: the 2,032 chunk streams written by the host in **28 s**; the executions **77,080 s wall (21.4 h)**, 8 at a
  time on a shared 16-core box (load 25-50 from other work), 488,144 s of execution summed (~240 s per chunk).

`chunks.tsv`: one row per chunk (inputs, engine cost, instructions, execute seconds, heap bytes, guest input bytes,
all_valid).

## What ran (exact)

- **Guest image: `core-regtest-meter` fd52a30a4fdb4e35be65d55e37fb24d5243f46ca63e49a6ef1076ea3ff365dc2** (the core guest
  with `regtest` and `bench-noverify`), built in the reproducible container (`reproduce/engine-ids.sh`) from a local
  combination of #829 (at 31a600f2, its last guest change), #834 (at 80aba64d) and #838 (at 08e93a7d). A container build
  of **main f253f0d1** (after all three merged) gives the **same id, fd52a30a**, next to **core f59101e1**: the image that
  ran is main's core guest in its regtest metering variant.
- **Host:** the regtest product host built from that combination, plus one scratch change that is in no PR
  (`scratch_streams_only.patch`: `HAZYNC_SCRATCH_STREAMS_ONLY` makes `engine-export` write the chunk streams without
  executing them, so the chunks could run in parallel outside the host). The streams themselves are
  `write_chunk_inputs`'s, unchanged.
- **hzengine:** built from #834 at 80aba64d (`engine/host`), CPU.
- **Chunking:** `HAZYNC_CHUNKS=2032 HAZYNC_CHUNK_PACK=count`: 12 inputs per chunk, so that every chunk stays under the
  metered-cost cap. The default packer plans this block as 16 chunks of ~1,524 inputs (its cost model misses these
  scripts by orders of magnitude, ENGINE.md); #834's re-split on the cost cap would reach the same width by halving,
  at the price of failed executions on the way, so the width was set directly.
- **Not run:** the aggregate (the scratch export stops after the streams), and proofs (execute mode only). What this
  shows is that every chunk of the block executes within the guest's memory and the engine's cost cap, and is valid.

## Files

| file | what |
|---|---|
| `run.sh` | the run: streams from the host, then `hzengine execute` on every chunk, 8 at a time, resumable |
| `memguard.sh` | paused this run's executions (SIGSTOP) below 8 GiB available memory (it never had to) |
| `mktsv.py`, `summary.py` | `chunks.tsv` and the totals above, from each chunk's hzengine output, guest log and journal |
| `scratch_streams_only.patch` | the scratch host change (streams only), in no PR |
| `chunks.tsv` | one row per chunk |
