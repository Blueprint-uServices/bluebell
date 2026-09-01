## des.sh (sweep_des.sh)

 Runs the Metafor DES data‑generation script once per (rho, rho_fault,
 fault_duration) triple, each into its own uniquely‑named subdirectory of
 $SWEEP_DIR, then runs analyse_des.py over the whole sweep.

## Usage:
  des.sh [-s source_dir] [-r results_dir]

 -s source_dir : path to the Go source tree (contains main.go, build/, etc.)
 -r results_dir: where to store the DES sweep and plots (default: $BLUEBELL_ROOT/results)

### WHY PER‑COMBO SUBDIRECTORIES
 analyse_des.py's find_experiment_dirs() treats every directory that
 contains a `data/*_exp_results.csv` as one independent "experiment". The
 DES script writes its CSVs into a `data/` folder under whatever directory
 it's invoked from, so each (rho, rho_fault, fault_duration) run needs its
 own working directory or later runs would clobber earlier ones' output.

### NOTE ON PATHS: 
 paths are resolved against this script's own location
 (SCRIPT_DIR), not the caller's working directory, so it can be placed at
 the root of the repo (e.g. ~/bluebell/des.sh) and invoked from anywhere.
