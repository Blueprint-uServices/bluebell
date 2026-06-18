# Metastability Experiments

This is a Blueprint implementation of different microservice topologies for metastability testing experiments.

Different folders correspond to different microservice topologies.

## Running the experiments

You can run a parameter sweep on any experiment by going into its corresponding scripts directory:

```
cd examples/metastability_analysis/{experiment_folder}/wiring/scripts
bash sweep.sh
```

The results of the experiments would then appear in a `results` directory
