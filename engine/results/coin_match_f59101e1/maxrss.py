#!/usr/bin/env python3
"""Run a command and print its peak memory as `/usr/bin/time -v` does ("Maximum resident set size (kbytes): N").
hazync-coord has no /usr/bin/time; run_coord.sh uses this instead. Exit status is the child's."""
import resource, subprocess, sys
rc = subprocess.call(sys.argv[1:])
print(f"\tMaximum resident set size (kbytes): {resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}", file=sys.stderr)
sys.exit(rc)
