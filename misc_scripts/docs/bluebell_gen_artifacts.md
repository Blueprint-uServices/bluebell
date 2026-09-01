
## bluebell_gen_artifacts.sh

## Usage:
   ./bluebell_gen_artifacts.sh [-s WIRING_DIR] [-r results_dir] [PEAK_THROUGHPUT]

 -s WIRING_DIR : path to the (wiring) directory that contains main.go, go.mod, specs/, abstract/, impl/ ...
                 Defaults to the directory of this script if not given.
 -r results_dir: where to store all output files (stats CSVs, logs, traces, sweep results).
                 Defaults to ./results relative to this script.

 If PEAK_THROUGHPUT is given (a positive integer), skip throughput discovery
 Otherwise, run the full discovery process (deploy, exponential + binary search)
 and then call sweep.sh with the found peak.

 Requires: go, docker, docker compose,git curl, awk, grep, date (GNU/BSD).
