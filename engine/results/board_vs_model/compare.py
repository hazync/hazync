import sys, csv, statistics as st
sys.path.insert(0, sys.argv[1] + "/engine/bench/era")
import estimate as E
R = sys.argv[1] + "/engine/results/era_benchmark"
weights = {int(a): int(b) for a, b in (l.split() for l in open(R + "/bench_weights.tsv") if l.strip())}
chain = [(int(r["height"]), int(r["ins"]), int(r["weight"])) for r in csv.DictReader(open(R + "/chainscan.tsv"), delimiter="\t")]
runs = [E.load_run(f"{R}/runs/{d}", weights) for d in ("r-NVIDIAA40-par", "r-NVIDIAA40-rep", "r-ackwellServerEdition-rep", "r-pro6000se-1")]
se_empty = st.median(r["empty"] for r in runs if r and r["card"] == E.SE)
LO, HI, NBLK, NFOLD = 70, 43263, 25599, 39416 - 25599
rows = [c for c in chain if LO <= c[0] <= HI]
for r in runs[:2]:
    (a, b, c), r2 = E.fit(r["pts"])
    per = st.mean(max(a + b * i + c * w, 0.0) for _, i, w in rows)
    join = E.JOIN_SE_S * r["empty"] / se_empty
    print(f"{r['dir'].split('/')[-1]}: fit a={a:.2f}s b={b:.4f} c={c:.2e} R2={r2:.2f}; empty-block median {r['empty']:.1f}s; "
          f"model block {per:.2f}s, join {join:.2f}s; sample rows {len(rows)}")
    h_blocks = NBLK * per / 3600; h_join_model = NBLK * join / 3600; h_join_folds = NFOLD * join / 3600
    print(f"   model GPU-h: blocks {h_blocks:.1f} + joins(1/block) {h_join_model:.1f} = {h_blocks + h_join_model:.1f};"
          f" with the {NFOLD} folds actually done: {h_blocks + h_join_folds:.1f}")
