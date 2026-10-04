## ⚙️ Prerequisites

Ensure you have **Python 3.11 or later** installed on your machine.

## 📦 Installing Metafor

To install the required Python packages and set up your environment, run the following commands:

```bash
git clone https://github.com/mpi-sws-rse/metafor.git ~/metafor
cd ~/metafor
python3 -m venv .venv
source .venv/bin/activate
pip install .
echo 'export PYTHONPATH=~/metafor:~/metafor/metafor' >> ~/.bashrc
source ~/.bashrc
```

## Running example pipeline

To run a metastability finding pipeline on a prepared example (e.g. bbel_des):

```
cd metastability_sweep
bash run_pipeline.sh -s /home/zawyar/bluebell/examples/bbel_des/wiring -r ./result

bash run_pipeline.sh -s /home/zawyar/bluebell/examples/bbel_des/wiring -r ./result --peak-workload 100 #if you know your exact workload size.
```
## List of currently verified working examples
1. [examples/bbel_des](./examples/bbel_des)
2. [examples/bbel_des_2sv_tp](./examples/bbel_des_2sv_tp)
# TODOs
1.  remove ks_threshold, total_time,queue_type,dist config from sample config json.
2. remove the concept of pre- and post-fault comparison windows, since we're just seeing if goodput drops below a certain threshold, which is an absolute measure.
3. Note limitation to bluebell: since goodput is empirically measured, sometimes we have to run the experiment a few times to get a reliable goodput measurement.