---
trigger: always_on
---

python -m venv venv

source venv/Scripts/activate

cd /c/Project/Trading_2
source venv/Scripts/activate
python control_loop.py

cd /c/Project/Trading_2
source venv/Scripts/activate
python stream_executor.py
