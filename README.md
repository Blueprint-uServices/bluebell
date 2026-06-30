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

