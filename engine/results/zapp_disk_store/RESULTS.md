# Coin liveness from a disk store (ROADMAP 7.7, #915), measured 23.12.2026

`zapp-liveness serve --disk <dir>` keeps the coin log after the history's last height on disk, extended from
`history.bin` as it grows, and answers at that height from it. Before, `serve` replayed the whole history in memory at
start (the v1.0.2 server: peak 92 MB at 125,000, 336 MB at 150,000, 1.25 GB at 200,000, measured 22.12.2026, ROADMAP 7.7).

On the board box (hazync-proof), the chain's history cut at block 200,000 (629,647,956 bytes, from the preparation
pass's history.bin), the branch's release build, under `systemd-run -p MemoryMax=3G`:

| | |
|---|---|
| build the store from empty, to listening | 210 s |
| process peak memory (`VmHWM`) | 85,956 kB |
| store on disk | 1,008 MB (levels 0-23, spent.bin 162 MB, blocks.bin 26 MB, starts.bin 1.6 MB) |
| a query at the tip | 0.02-0.03 s |

The proofs for three coins at 200,000 (the coinbase of block 199,000, both outputs of block 170's payment: all three
spent, at 199,103, 92,240 and 181) are byte for byte the released v1.0.2 prover's (`hazync-zapp-liveness prove` on the
same cut, which needed more than 3 GB and finished under an 8 GB cap).

The first run, before the catch-up read history.bin in 32 MiB chunks, held the whole remainder at once: 600 MB resident.
`systemd`'s MemoryPeak for the unit (1.34 GB) counts the page cache of the files written, not the process.

Tests (CI, zapps/liveness and zapps/deposit test.sh): disk == memory for every outpoint of blocks 1..200 (proof bytes);
built in steps == in one go; DIRTY and a replaced history rebuild; a tampered node a path reads is refused; the block
records == replay's; `zapp-deposit build --store` == `--history` byte for byte. The deposit WASM module is unchanged
(7b58b774...).
